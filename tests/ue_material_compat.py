"""Native, isolated material-graph compatibility checks; no user assets modified."""
import json
import runpy
import secrets
from pathlib import Path
import unreal

base=Path(__file__).resolve().parents[1]
p=runpy.run_path(str(base/'src/engines/pbr.py'),run_name='compat_test')
M=unreal.MaterialEditingLibrary
folder='/Game/MaterialCompatibility/Run_'+secrets.token_hex(5)
tools=unreal.AssetToolsHelpers.get_asset_tools()
report={'engine':unreal.SystemLibrary.get_engine_version(),'cases':{},'ok':False}
sources=[]
saved=Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))/'Compatibility'
saved.mkdir(exist_ok=True)
def inspect(material):return p['inspect_material'](material,p['root_material'](material))
def case(name,fn):
    try:report['cases'][name]={'ok':True,'result':fn()}
    except Exception as e:report['cases'][name]={'ok':False,'error':str(e)}
def template(name):
    parent=unreal.load_asset('/InterchangeAssets/Materials/'+name)
    assert parent
    mi=tools.create_asset(name,folder,unreal.MaterialInstanceConstant,unreal.MaterialInstanceConstantFactoryNew())
    M.set_material_instance_parent(mi,parent)
    M.set_material_instance_scalar_parameter_value(mi,'DiffuseColorMapWeight',0.)
    pure=inspect(mi)
    base_name='BaseColorMap' if name=='PBRSurfaceMaterial_MR' else 'DiffuseColorMap'
    for role,param in [('BaseColor',base_name),('Normal','NormalMap'),('AO','AmbientOcclusionMap')]:
        M.set_material_instance_texture_parameter_value(mi,param,unreal.load_asset('/Engine/EngineResources/DefaultTexture'))
        M.set_material_instance_scalar_parameter_value(mi,param+'Weight',1.)
    if name=='PBRSurfaceMaterial_MR':
        for param in ['MetallicMap','RoughnessMap','SpecularMap']:
            M.set_material_instance_texture_parameter_value(mi,param,unreal.load_asset('/Engine/EngineResources/DefaultTexture'))
            M.set_material_instance_scalar_parameter_value(mi,param+'Weight',1.)
    active=inspect(mi)
    expected=6 if name=='PBRSurfaceMaterial_MR' else 3
    assert sum(x['kind']=='texture' for x in active['pool'])==expected
    sources.append(mi)
    return {'pure_color':pure,'active_maps':active}
for name in ['FBXLegacyLambertSurfaceMaterial','LambertSurfaceMaterial','PhongSurfaceMaterial','PBRSurfaceMaterial_MR']:
    case(name,lambda name=name:template(name))

texture=unreal.load_asset('/Engine/EngineResources/DefaultTexture')
def graph_case(kind):
    material=tools.create_asset('M_'+kind,folder,unreal.Material,unreal.MaterialFactoryNew())
    sample=M.create_material_expression(material,unreal.MaterialExpressionTextureSampleParameter2D)
    sample.set_editor_property('parameter_name','UnrelatedName');sample.set_editor_property('texture',texture)
    final=sample
    if kind=='switch':
        final=M.create_material_expression(material,unreal.MaterialExpressionStaticSwitchParameter)
        final.set_editor_property('parameter_name','ChoosePicture');final.set_editor_property('default_value',True)
        M.connect_material_expressions(sample,'RGB',final,'True')
        c=M.create_material_expression(material,unreal.MaterialExpressionConstant3Vector)
        c.set_editor_property('constant',unreal.LinearColor(.1,.2,.3,1.))
        M.connect_material_expressions(c,'',final,'False')
    elif kind=='lerp':
        final=M.create_material_expression(material,unreal.MaterialExpressionLinearInterpolate)
        final.set_editor_property('const_alpha',1.)
        M.connect_material_expressions(sample,'RGB',final,'B')
    elif kind=='multiply':
        final=M.create_material_expression(material,unreal.MaterialExpressionMultiply)
        final.set_editor_property('const_b',.5)
        M.connect_material_expressions(sample,'RGB',final,'A')
    elif kind=='reroute':
        final=M.create_material_expression(material,unreal.MaterialExpressionReroute)
        assert M.connect_material_expressions(sample,'RGB',final,'')
    elif kind=='function':
        function=tools.create_asset('MF_'+kind,folder,unreal.MaterialFunction,unreal.MaterialFunctionFactoryNew())
        fi=M.create_material_expression_in_function(function,unreal.MaterialExpressionFunctionInput)
        fi.set_editor_property('input_name','Picture')
        fo=M.create_material_expression_in_function(function,unreal.MaterialExpressionFunctionOutput)
        fo.set_editor_property('output_name','Result')
        assert M.connect_material_expressions(fi,'',fo,'')
        M.update_material_function(function)
        final=M.create_material_expression(material,unreal.MaterialExpressionMaterialFunctionCall)
        final.set_editor_property('material_function',function)
        assert M.connect_material_expressions(sample,'RGB',final,'Picture')
    elif kind=='attributes':
        attributes=M.create_material_expression(material,unreal.MaterialExpressionMakeMaterialAttributes)
        assert M.connect_material_expressions(sample,'RGB',attributes,'BaseColor')
        final=M.create_material_expression(material,unreal.MaterialExpressionBreakMaterialAttributes)
        assert M.connect_material_expressions(attributes,'',final,'Attr')
    assert M.connect_material_property(final,'RGB' if final==sample else 'BaseColor' if kind=='attributes' else '',unreal.MaterialProperty.MP_BASE_COLOR)
    M.recompile_material(material)
    mi=tools.create_asset('MI_'+kind,folder,unreal.MaterialInstanceConstant,unreal.MaterialInstanceConstantFactoryNew())
    M.set_material_instance_parent(mi,material)
    sources.append(mi)
    result=inspect(mi);item=result['pool'][result['channels']['BaseColor']['suggested']]
    assert item['value']==texture.get_path_name(),item
    if kind=='multiply':assert item['factor']==.5
    if kind=='switch':
        M.set_material_instance_static_switch_parameter_value(mi,'ChoosePicture',False)
        M.update_material_instance(mi)
        other=inspect(mi);v=other['pool'][other['channels']['BaseColor']['suggested']]
        assert v['kind']=='vector' and abs(v['value'][0]-.1)<1e-5,v
    if kind=='multiply':
        bindings=[{'role':'BaseColor','kind':'texture','target':'T_BaseColor','value':texture.get_path_name()}]
        target=unreal.load_asset('/Game/DigitalTwin/MasterMaterials/M_DT_CustomPBR')
        params={k:p['names'](target,k) for k in ['texture','scalar','vector','static_switch']}
        writes=p['pbr_auto_bindings'](result,target,bindings,params)
        assert ('vector','BaseColor_Tint',[.5,.5,.5,1.]) in writes
    return item
for kind in ['direct','switch','lerp','multiply','reroute','function','attributes']:case(kind,lambda kind=kind:graph_case(kind))
def end_to_end():
    expectations={s.get_path_name():inspect(s) for s in sources}
    meshes=[]
    for i,s in enumerate(sources):
        mesh=unreal.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/Mesh_'+str(i))
        mesh.set_material(0,s);meshes.append(mesh)
    namespace=runpy.run_path(str(base/'dist/UE材质工具箱.py'),run_name='compat_suite_test')
    suite=namespace['MaterialSuite']();engine=suite.children['pbr']
    class Proxy:
        def __getattr__(self,key):
            if key=='EditorUtilityLibrary':return type('Selected',(),{'get_selected_assets':staticmethod(lambda:meshes)})
            return getattr(unreal,key)
    engine.dispatch.__globals__['unreal']=Proxy()
    mother=unreal.load_asset('/Game/DigitalTwin/MasterMaterials/M_DT_CustomPBR')
    op=suite.dispatch('pbr/auto',{'target':mother.get_path_name(),'scope':'assets'})
    while True:
        try:next(op)
        except StopIteration as done:result=done.value;break
    assert result['created']==len(sources) and result['replaced']==len(meshes) and not result['skipped'],result
    for mesh,source in zip(meshes,sources):
        mi=mesh.get_material(0);record=expectations[source.get_path_name()]
        assert mi.get_editor_property('parent')==mother
        for role,channel in record['channels'].items():
            if channel['suggested']<0:continue
            item=record['pool'][channel['suggested']]
            if item['kind']=='texture':
                assert M.get_material_instance_texture_parameter_value(mi,'T_'+role).get_path_name()==item['value']
                if role=='BaseColor' and item.get('factor')==.5:
                    tint=M.get_material_instance_vector_parameter_value(mi,'BaseColor_Tint')
                    assert abs(tint.r-.5)<1e-5 and abs(tint.g-.5)<1e-5 and abs(tint.b-.5)<1e-5
    return {'created':result['created'],'replaced':result['replaced'],'textures':result['textures']}
case('end_to_end',end_to_end)
def guarded(kind):
    material=tools.create_asset('Guard_'+kind,folder,unreal.Material,unreal.MaterialFactoryNew())
    if kind=='masked':material.set_editor_property('blend_mode',unreal.BlendMode.BLEND_MASKED)
    elif kind=='clearcoat':material.set_editor_property('shading_model',unreal.MaterialShadingModel.MSM_CLEAR_COAT)
    elif kind=='emissive':
        node=M.create_material_expression(material,unreal.MaterialExpressionConstant)
        node.set_editor_property('r',1.)
        assert M.connect_material_property(node,'',unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    elif kind=='packed_green':
        node=M.create_material_expression(material,unreal.MaterialExpressionTextureSampleParameter2D)
        node.set_editor_property('parameter_name','Random');node.set_editor_property('texture',texture)
        assert M.connect_material_property(node,'G',unreal.MaterialProperty.MP_ROUGHNESS)
    M.recompile_material(material)
    try:inspect(material)
    except RuntimeError:return 'original material retained'
    raise AssertionError('Unsupported material was accepted: '+kind)
for kind in ['masked','clearcoat','emissive','packed_green']:case('guard_'+kind,lambda kind=kind:guarded(kind))
report['ok']=all(x['ok'] for x in report['cases'].values())
(saved/'compatibility_results.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf8')
assert report['ok'],str({k:v for k,v in report['cases'].items() if not v['ok']})
