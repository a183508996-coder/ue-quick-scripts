import json
import os
from pathlib import Path
import runpy
import secrets
import traceback
import unreal

base=Path(__file__).resolve().parents[1]
(base/'test-results').mkdir(exist_ok=True)
result={'ok':False};created=[];actors=[];suite=None
folder='/Game/__MaterialSuiteTest/Run_'+secrets.token_hex(4)
def finish(operation):
    while True:
        try:next(operation)
        except StopIteration as done:return done.value
try:
    ns=runpy.run_path(str(base/'dist/UE材质工具箱.py'),run_name='suite_test')
    suite=ns['MaterialSuite']();E=unreal.EditorAssetLibrary;M=unreal.MaterialEditingLibrary
    assert set(suite.children)=={'pbr','scene','assets','pivot'}
    assert len({id(child.dispatch.__globals__) for child in suite.children.values()})==4
    source_mat=unreal.load_asset(os.environ['UE_TEST_SOURCE_MATERIAL']);assert source_mat
    mother=unreal.load_asset(os.environ['UE_TEST_MOTHER_MATERIAL']);assert mother
    meshes=[]
    for name in ('SM_SceneSource','SM_AssetTarget','SM_PBR'):
        mesh=E.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/'+name);assert mesh
        created.append(mesh);meshes.append(mesh)
    source,target,pbr_mesh=meshes
    source.set_editor_property('static_materials',[unreal.StaticMaterial(material_interface=source.get_material(0),material_slot_name='SKP_Part_001')])
    target.set_editor_property('static_materials',[unreal.StaticMaterial(material_interface=target.get_material(0),material_slot_name='MI_SKP_Part_001_abcde123')])
    actor_api=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actor=actor_api.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(0,0,-100000),transient=False);actors.append(actor)
    comp=actor.get_component_by_class(unreal.StaticMeshComponent);comp.set_static_mesh(source);comp.set_material(0,source_mat)
    scene=suite.children['scene'];scene.dispatch.__globals__['scope_actors']=lambda scope:[actor]
    scene_report=finish(suite.dispatch('scene/sync',{'scope':'level','save_materials':False}))
    assert scene_report['updated_slots']==1 and not scene_report['skipped']
    assert source.get_material(0)==source_mat
    before=suite.children['assets'].dispatch.__globals__['records'](source)
    asset_report=finish(suite.dispatch('assets/sync',{'source':source.get_path_name(),'target':target.get_path_name()}))
    assert asset_report['updated_slots']==1 and target.get_material(0)==source_mat
    assert suite.children['assets'].dispatch.__globals__['records'](source)==before
    pbr=suite.children['pbr'];p=pbr.dispatch.__globals__
    # Actual channel extraction, instance creation, texture assignment and readback.
    root=p['root_material'](source_mat);record=p['inspect_material'](source_mat,root,p['compile_material_graph'](root));record['error']=''
    bindings=[]
    for role,_,_,_ in p['ROLES']:
        index=record['channels'][role]['suggested']
        item=record['pool'][index] if index>=0 else None
        if item and item['kind']=='texture':bindings.append({'role':role,'kind':'texture','target':'T_'+role,'value':item['value']})
    assert bindings,'Test source should have a recognized texture'
    pbr_mesh.set_material(0,source_mat)
    pbr.plan={'id':'suite_test','records':{source_mat.get_path_name():record},'slots':[{'kind':'mesh','owner':pbr_mesh.get_path_name(),'index':0,'source':source_mat.get_path_name()}]}
    pbr.manifest_path=lambda:base/'test-results/pbr_manifest.json'
    pbr_report=finish(pbr.apply({'scan_id':'suite_test','target':mother.get_path_name(),'output':folder,'materials':[{'source':source_mat.get_path_name(),'reviewed':True,'bindings':bindings}]}))
    converted=pbr_mesh.get_material(0);created.append(converted)
    assert converted.get_editor_property('parent')==mother
    for binding in bindings:assert M.get_material_instance_texture_parameter_value(converted,binding['target']).get_path_name()==binding['value']
    assert finish(suite.dispatch('pbr/settings',{})) is not None
    result={'ok':True,'three_engines_loaded':True,'engine_globals_isolated':True,'scene_dispatch_verified':True,'assets_one_click_dispatch_verified':True,'source_asset_unchanged_by_asset_copy':True,'pbr_channel_extraction_and_material_creation_verified':True,'pbr_textures_verified':len(bindings),'formal_assets_modified':False,'limits':'Commandlet + NullRHI. Does not verify live GUI selection or GPU shader display.'}
except Exception:result={'ok':False,'error':traceback.format_exc()}
finally:
    for actor in actors:unreal.get_editor_subsystem(unreal.EditorActorSubsystem).destroy_actor(actor)
    if suite and suite.children['pbr'].last_manifest:
        manifest=json.loads(Path(suite.children['pbr'].last_manifest).read_text(encoding='utf-8'))
        for path in manifest.get('generated',{}).values():
            assert path.startswith(folder+'/')
            obj=unreal.load_asset(path)
            if obj and obj not in created:created.append(obj)
    result['cleaned']=bool(unreal.EditorAssetLibrary.delete_loaded_assets(created)) if created else True
    (base/'test-results/ue_smoke_result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
assert result['ok'] and result['cleaned'],str(result)
