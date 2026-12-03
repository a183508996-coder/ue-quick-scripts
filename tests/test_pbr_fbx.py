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

if __name__=='__main__':unittest.main()
