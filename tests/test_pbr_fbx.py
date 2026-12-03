"""FBX importer semantics: disabled defaults, per-instance values and unsafe branches."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest

class Obj:
    def __init__(self, name): self.name = name
    def get_path_name(self): return self.name

class Color:
    def __init__(self, r, g, b, a=1): self.r, self.g, self.b, self.a = r, g, b, a

class Tests(unittest.TestCase):
    def setUp(self):
        fake=types.ModuleType('unreal');fake.LinearColor=Color
        fake.MaterialEditingLibrary=types.SimpleNamespace();fake.EditorAssetLibrary=types.SimpleNamespace()
        class Instance(Obj):
            def __init__(self,name,parent):super().__init__(name);self.parent=parent
            def get_editor_property(self,name):return getattr(self,name)
        fake.MaterialInstanceConstant=Instance;self.Instance=Instance
        self.values={'DiffuseColorMap':Obj('/Game/OwnPicture'), 'NormalMap':Obj('/Engine/DefaultNormal'),
                     'AmbientOcclusionMap':Obj('/Engine/White'), 'DiffuseColor':Color(.2,.3,.4,0),
                     'DiffuseColorMapWeight':1.,'NormalMapWeight':0.,'AmbientOcclusionMapWeight':0.,
                     'SpecularColorMapWeight':0.,'ShininessMapWeight':0.,'Opacity':1.,'AmbientOcclusion':1.}
        self.original=sys.modules.get('unreal');sys.modules['unreal']=fake
        spec=importlib.util.spec_from_file_location('pbr_fbx_test',Path(__file__).resolve().parents[1]/'src/engines/pbr.py')
        self.p=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.p)
        self.p.value=lambda source, kind, name: self.values[name]
        self.source=Obj('/Game/Imported');self.root=Obj('/InterchangeAssets/Materials/FBXLegacyPhongSurfaceMaterial.FBXLegacyPhongSurfaceMaterial')
        self.graph={'profile':'interchange_fbx_legacy_phong','names':{'texture':['DiffuseColorMap','NormalMap','AmbientOcclusionMap'],
                    'scalar':[k for k,v in self.values.items() if isinstance(v,float)],'vector':['DiffuseColor']}}
    def tearDown(self):
        if self.original is None:sys.modules.pop('unreal',None)
        else:sys.modules['unreal']=self.original
    def inspect(self):return self.p.inspect_material(self.source,self.root,self.graph)
    def test_active_diffuse_and_disabled_engine_defaults(self):
        r=self.inspect();self.assertEqual(r['pool'][r['channels']['BaseColor']['suggested']]['value'],'/Game/OwnPicture')
        self.assertEqual(r['channels']['Normal']['suggested'],-1)
        self.assertFalse(any(x['kind']=='texture' and x['value'].startswith('/Engine/') for x in r['pool']))
        self.assertEqual(r['channels']['Roughness']['suggested'],-1)
    def test_one_cached_parent_keeps_each_instance_texture(self):
        first=self.inspect();self.values['DiffuseColorMap']=Obj('/Game/SecondPicture');second=self.inspect()
        self.assertNotEqual(first['pool'][0]['value'],second['pool'][0]['value'])
    def test_pure_color_is_preserved_without_alpha_becoming_opacity(self):
        self.values['DiffuseColorMapWeight']=0.;r=self.inspect()
        self.assertEqual(r['pool'][0]['value'],[.2,.3,.4,1.])
        self.assertFalse(any(x['kind']=='texture' for x in r['pool']))
    def test_enabled_normal_and_ao_are_channel_specific(self):
        self.values['NormalMapWeight']=self.values['AmbientOcclusionMapWeight']=1.
        r=self.inspect()
        self.assertEqual(r['pool'][r['channels']['Normal']['suggested']]['value'],'/Engine/DefaultNormal')
        self.assertEqual(r['pool'][r['channels']['AO']['suggested']]['value'],'/Engine/White')
    def test_shininess_texture_is_not_guessed_as_roughness(self):
        self.values['ShininessMapWeight']=1.
        with self.assertRaisesRegex(RuntimeError,'ShininessMapWeight'):self.inspect()
    def test_fractional_texture_blend_is_not_silently_flattened(self):
        self.values['DiffuseColorMapWeight']=.5
        with self.assertRaisesRegex(RuntimeError,'混合权重'):self.inspect()
    def test_nondefault_uv_is_not_silently_lost(self):
        self.values['DiffuseColorMapTilingU']=2.;self.graph['names']['scalar'].append('DiffuseColorMapTilingU')
        with self.assertRaisesRegex(RuntimeError,'UV'):self.inspect()
    def test_transparency_is_not_lost_in_six_channel_conversion(self):
        self.values['Opacity']=.5
        with self.assertRaisesRegex(RuntimeError,'透明'):self.inspect()
    def test_target_switches_follow_actual_maps(self):
        r=self.inspect();bindings=[{'role':'BaseColor','kind':'texture','target':'T_BaseColor','value':'/Game/OwnPicture'}]
        names={'texture':['T_BaseColor'],'scalar':['AO'],'vector':['BaseColor_Tint'],
               'static_switch':['Use_BaseColor_Texture','Use_Normal_Map','Use_AO_Map']}
        writes=self.p.pbr_auto_bindings(r,None,bindings,names)
        self.assertIn(('static_switch','Use_BaseColor_Texture',True),writes)
        self.assertIn(('static_switch','Use_Normal_Map',False),writes)
        self.assertIn(('static_switch','Use_AO_Map',False),writes)
    def test_nested_snapshot_is_already_using_target(self):
        child=self.Instance('/Game/Edited',self.root)
        snapshot=self.Instance('/Game/Snapshot',child)
        self.assertTrue(self.p.inherits_target(snapshot,self.root.get_path_name()))
        self.assertFalse(self.p.inherits_target(snapshot,'/Game/AnotherInstanceWithSameRoot'))
    def test_bump_is_not_reinterpreted_as_normal(self):
        self.graph['names']['static_switch']=['bHasBump'];self.values['bHasBump']=True
        with self.assertRaisesRegex(RuntimeError,'高度凹凸'):self.inspect()
    def literal(self,v):return {'op':'literal','value':v}
    def expression(self,op,inputs=None,**properties):
        node=types.SimpleNamespace(get_editor_property=lambda k:properties[k])
        return {'op':op,'node':node,'inputs':inputs or {}}
    def evaluate(self,plan):return self.p.evaluate_expression(plan,self.source,'BaseColor')
    def test_inactive_lerp_branch_is_never_evaluated(self):
        plan=self.expression('MaterialExpressionLinearInterpolate',{'A':{'op':'error','reason':'bad'},'B':self.literal(.7)},const_alpha=1.)
        self.assertEqual(self.evaluate(plan)['value'],.7)
    def test_static_switch_uses_instance_value(self):
        plan=self.expression('MaterialExpressionStaticSwitchParameter',{'True':self.literal(.8),'False':self.literal(.2)},parameter_name='Switch')
        self.values['Switch']=True;self.assertEqual(self.evaluate(plan)['value'],.8)
        self.values['Switch']=False;self.assertEqual(self.evaluate(plan)['value'],.2)
    def test_constant_arithmetic(self):
        plan=self.expression('MaterialExpressionMultiply',{'A':self.literal([.2,.4,.6]),'B':self.literal(.5)})
        self.assertEqual(self.evaluate(plan)['value'],[.1,.2,.3])
    def test_unknown_active_node_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'暂不支持'):self.evaluate({'op':'MaterialExpressionCustom'})
    def graph_record(self,item,role='BaseColor'):
        plans={r:None for r,_,_,_ in self.p.ROLES};plans[role]={'op':'test'}
        self.p.evaluate_expression=lambda plan,source,role:item if plan else None
        return self.p.inspect_material(self.source,self.root,{'expression_plans':plans})
    def test_packed_green_channel_is_not_treated_as_full_texture(self):
        with self.assertRaisesRegex(RuntimeError,'打包分量'):
            self.graph_record({'kind':'texture','value':'/Game/T','channel':'G'},'Roughness')
    def test_nondefault_uv_is_guarded_for_generic_material(self):
        with self.assertRaisesRegex(RuntimeError,'独立 UV'):
            self.graph_record({'kind':'texture','value':'/Game/T','uv':(1,1.,1.)})
    def test_basecolor_multiplier_requires_tint_parameter(self):
        r=self.graph_record({'kind':'texture','value':'/Game/T','factor':.4})
        bindings=[{'role':'BaseColor','kind':'texture','target':'Picture','value':'/Game/T'}]
        params={'texture':['Picture'],'scalar':[],'vector':[],'static_switch':[]}
        with self.assertRaisesRegex(RuntimeError,'BaseColor_Tint'):self.p.pbr_auto_bindings(r,None,bindings,params)
        params['vector']=['BaseColor_Tint']
        self.assertIn(('vector','BaseColor_Tint',[.4,.4,.4,1.]),self.p.pbr_auto_bindings(r,None,bindings,params))
    def test_nonunit_normal_multiplier_is_guarded(self):
        with self.assertRaisesRegex(RuntimeError,'额外强度'):
            self.graph_record({'kind':'texture','value':'/Game/T','factor':.4},'Normal')
    def test_zero_emissive_ignores_unused_color_alpha(self):
        plans={r:None for r,_,_,_ in self.p.ROLES}
        plans['EmissiveColor']=self.literal([0.,0.,0.,1.])
        result=self.p.inspect_material(self.source,self.root,{'expression_plans':plans})
        self.assertEqual(result['pool'],[])

if __name__=='__main__':unittest.main()
