"""UE integration test. Uses an isolated test project; never run on production assets.

UE_TEST_FBX_DIR must point to FBX inputs. All project writes stay in the folders
created by this test. Content-browser selection alone is injected for commandlets;
all import, material, mesh, scene, parameter and slot operations use real UE APIs.
"""
import json
import os
from pathlib import Path
import runpy
import secrets
import time
import traceback
import unreal

base=Path(__file__).resolve().parents[1]
saved=Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))/'FBXRegression'
saved.mkdir(parents=True,exist_ok=True)
report={'ok':False,'engine':unreal.SystemLibrary.get_engine_version(),'checks':{},'failures':[]}
test_folder='/Game/FBXWorkflowTest/Run_'+secrets.token_hex(5)
def persist(): (saved/'workflow_results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
def finish(op):
    while True:
        try:next(op)
        except StopIteration as done:return done.value
def path(obj):return obj.get_path_name() if obj else ''
def check(label,condition):
    assert condition,label
    report['checks'][label]=True;persist()
def record(stage,result):
    report[stage]=result;persist();unreal.log('FBXWORKFLOW '+stage+' '+str(result.get('elapsed_seconds','')))

class SelectionProxy:
    def __init__(self,real,selected):self.real,self.selected,self.actors=real,selected,None
    def __getattr__(self,name):
        if name=='EditorUtilityLibrary':return type('BrowserSelection',(),{'get_selected_assets':staticmethod(lambda:self.selected)})
        if name=='get_editor_subsystem':
            def subsystem(kind):
                native=self.real.get_editor_subsystem(kind)
                if kind==self.real.EditorActorSubsystem and self.actors is not None:
                    class ActorSelection:
                        def get_selected_level_actors(inner):return self.actors
                        def __getattr__(inner,key):return getattr(native,key)
                    return ActorSelection()
                return native
            return subsystem
        return getattr(self.real,name)

try:
    E=unreal.EditorAssetLibrary;M=unreal.MaterialEditingLibrary;api=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    inputs=sorted(Path(os.environ['UE_TEST_FBX_DIR']).glob('*.fbx'))
    assert inputs,'No FBX files'
    input_folder=test_folder+'/Imported'
    started=time.perf_counter()
    for filename in inputs:
        destination=input_folder+'/'+filename.stem
        task=unreal.AssetImportTask();task.filename=str(filename);task.destination_path=destination;task.automated=True;task.save=True
        options=unreal.FbxImportUI();options.import_mesh=True;options.import_materials=True;options.import_textures=True;options.import_as_skeletal=False
        options.static_mesh_import_data.combine_meshes=True;options.static_mesh_import_data.generate_lightmap_u_vs=False;options.static_mesh_import_data.auto_generate_collision=False
        task.options=options;unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    r=unreal.AssetRegistryHelpers.get_asset_registry();r.search_all_assets(True)
    meshes=[x.get_asset() for x in r.get_assets_by_path(input_folder,recursive=True) if str(x.asset_class_path.asset_name)=='StaticMesh']
    report['inputs']={'fbx_files':len(inputs),'mesh_assets':len(meshes),'slots':sum(len(x.get_editor_property('static_materials')) for x in meshes),'import_seconds':round(time.perf_counter()-started,2)};persist()
    mother=unreal.load_asset(os.environ.get('UE_TEST_MOTHER_MATERIAL','/Game/DigitalTwin/MasterMaterials/M_DT_CustomPBR'));assert mother
    namespace=runpy.run_path(str(base/'dist/UE材质工具箱.py'),run_name='fbx_workflow_test')
    suite=namespace['MaterialSuite']();pbr=suite.children['pbr'];scene=suite.children['scene'];assets=suite.children['assets']
    p=pbr.dispatch.__globals__;a=assets.dispatch.__globals__
    p['unreal']=SelectionProxy(unreal,meshes)
    before={path(mesh):[s.copy() for s in mesh.get_editor_property('static_materials')] for mesh in meshes}
    expectations={};sources={}
    for slots in before.values():
        for slot in slots:
            material=slot.material_interface;key=path(material)
            if key in sources:continue
            sources[key]=material
            parent=p['root_material'](material)
            inspected=p['inspect_material'](material,parent)
            expectations[key]={role:inspected['pool'][v['suggested']] for role,v in inspected['channels'].items() if v['suggested']>=0}
    report['inputs']['unique_source_materials']=len(sources);persist()
    result=finish(suite.dispatch('pbr/auto',{'target':path(mother),'scope':'assets'}));record('pbr_assets',result)
    check('PBR_all_source_materials_converted',result['created']==len(sources) and not result['skipped'])
    check('PBR_all_mesh_slots_replaced',result['replaced']==report['inputs']['slots'])
    texture_checks=0
    for mesh in meshes:
        old=before[path(mesh)];current=list(mesh.get_editor_property('static_materials'))
        check('PBR_slot_names_preserved_'+mesh.get_name(),[str(x.material_slot_name) for x in old]==[str(x.material_slot_name) for x in current])
        for i,slot in enumerate(current):
            material=slot.material_interface;expected=expectations[path(old[i].material_interface)]
            assert material.get_editor_property('parent')==mother
            for role,item in expected.items():
                if item['kind']=='texture':
                    parameter=p['find_parameter'](p['names'](mother,'texture'),['T_'+role,role+'Texture',role+'Map',role])
                    assert path(M.get_material_instance_texture_parameter_value(material,parameter))==item['value']
                    texture_checks+=1
            assert bool(M.get_material_instance_static_switch_parameter_value(material,'Use_BaseColor_Texture'))==(expected['BaseColor']['kind']=='texture')
            if expected['BaseColor']['kind']=='vector':
                actual=M.get_material_instance_vector_parameter_value(material,'BaseColor_Tint')
                assert all(abs(x-y)<1e-5 for x,y in zip([actual.r,actual.g,actual.b],expected['BaseColor']['value'][:3]))
            assert not M.get_material_instance_static_switch_parameter_value(material,'Use_Normal_Map')
            assert not M.get_material_instance_static_switch_parameter_value(material,'Use_AO_Map')
    report['pbr_readback_texture_checks']=texture_checks;persist()
    repeated=finish(suite.dispatch('pbr/auto',{'target':path(mother),'scope':'assets'}));record('pbr_repeat',repeated)
    check('PBR_repeat_does_not_duplicate_instances',repeated['created']==0 and repeated['replaced']==0)
    actors=[];edited=[]
    roughness=p['find_parameter'](p['names'](mother,'scalar'),['Roughness_Base','Roughness']);assert roughness
    for index,mesh in enumerate(meshes):
        actor=api.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(index*1000,0,0));actors.append(actor)
        component=actor.get_component_by_class(unreal.StaticMeshComponent);component.set_static_mesh(mesh)
        instance=E.duplicate_asset(path(mesh.get_material(0)),test_folder+'/MI_Edited_'+str(index));assert instance
        M.set_material_instance_scalar_parameter_value(instance,roughness,.371+index*.001);M.update_material_instance(instance)
        component.set_material(0,instance);edited.append(instance)
    api.set_selected_level_actors(actors)
    scene_result=finish(suite.dispatch('scene/sync',{'scope':'level','save_materials':True}));record('scene_sync',scene_result)
    check('scene_all_meshes_synced',scene_result['updated_meshes']==len(meshes) and not scene_result['skipped'] and not scene_result.get('errors'))
    check('scene_overrides_now_asset_defaults',all(mesh.get_material(0)==edited[i] for i,mesh in enumerate(meshes)))
    for i,material in enumerate(edited):M.set_material_instance_scalar_parameter_value(material,roughness,.493+i*.001)
    scene_repeat=finish(suite.dispatch('scene/sync',{'scope':'level','save_materials':True}));record('scene_parameter_only_repeat',scene_repeat)
    check('scene_same_references_force_written',scene_repeat['updated_meshes']==len(meshes) and scene_repeat['updated_slots']==report['inputs']['slots'])
    check('scene_modified_parameters_retained',all(abs(M.get_material_instance_scalar_parameter_value(mesh.get_material(0),roughness)-(.493+i*.001))<1e-5 for i,mesh in enumerate(meshes)))
    # One dynamic scene material must become a persistent instance with the same values.
    c=actors[0].get_component_by_class(unreal.StaticMeshComponent);dynamic=c.create_dynamic_material_instance(0)
    dynamic.set_scalar_parameter_value(roughness,.659)
    dynamic_result=finish(suite.dispatch('scene/sync',{'scope':'level','save_materials':True}));record('scene_dynamic',dynamic_result)
    check('scene_dynamic_baked',len(dynamic_result['dynamic_snapshots'])==1 and isinstance(meshes[0].get_material(0),unreal.MaterialInstanceConstant))
    check('scene_dynamic_parameter_readback',abs(M.get_material_instance_scalar_parameter_value(meshes[0].get_material(0),roughness)-.659)<1e-5)
    nested_repeat=finish(suite.dispatch('pbr/auto',{'target':path(mother),'scope':'assets'}));record('pbr_after_scene_snapshot',nested_repeat)
    check('PBR_nested_scene_snapshot_not_reconverted',nested_repeat['created']==0 and not nested_repeat['skipped'])
    # The same master is already in use; scene overrides must survive another PBR click.
    p['unreal'].actors=actors
    actor_repeat=finish(suite.dispatch('pbr/auto',{'target':path(mother),'scope':'actors'}));record('pbr_scene_repeat',actor_repeat)
    check('PBR_scene_repeat_retains_custom_overrides',actor_repeat['created']==0 and actor_repeat['replaced']==0)
    sentinel=unreal.load_asset('/Engine/BasicShapes/BasicShapeMaterial');assert sentinel
    ab_totals={'models':0,'matched_slots':0,'kept_new_slots':0,'elapsed_seconds':0.}
    for index,source in enumerate(meshes):
        original=a['records'](source)
        target=E.duplicate_asset(path(source),test_folder+'/SM_Target_'+str(index));assert target
        old_slots=list(source.get_editor_property('static_materials'))
        retained=old_slots if index==0 else old_slots[1:]
        new_slots=[]
        for slot in reversed(retained):
            copied=slot.copy();copied.set_editor_property('material_interface',sentinel)
            copied.set_editor_property('material_slot_name','MI_'+str(slot.material_slot_name)+'_abcde123');new_slots.append(copied)
        if index!=1:new_slots.append(unreal.StaticMaterial(material_interface=sentinel,material_slot_name='FBX_New_Material_999999'))
        target.set_editor_property('static_materials',new_slots)
        target_names=[str(x.material_slot_name) for x in new_slots]
        copied=finish(suite.dispatch('assets/sync',{'source':path(source),'target':path(target)}))
        assert copied['updated_slots']==len(retained)
        assert len(copied['kept_slots'])==(0 if index==1 else 1)
        assert a['records'](source)==original
        assert [str(x.material_slot_name) for x in target.get_editor_property('static_materials')]==target_names
        for i,slot in enumerate(reversed(retained)):assert target.get_material(i)==slot.material_interface
        if index!=1:assert target.get_material(len(retained))==sentinel
        again=finish(suite.dispatch('assets/sync',{'source':path(source),'target':path(target)}));assert again['updated_slots']==len(retained)
        ab_totals['models']+=1;ab_totals['matched_slots']+=copied['updated_slots'];ab_totals['kept_new_slots']+=len(copied['kept_slots']);ab_totals['elapsed_seconds']+=copied['elapsed_seconds']
    record('asset_to_asset',ab_totals);check('A_B_reordered_added_removed_slots_and_repeat',ab_totals['models']==len(meshes))
    actors[0].set_actor_label('AAA_Canonical_Source')
    conflict_actor=api.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(0,1000,0));conflict_actor.set_actor_label('ZZZ_Other_Variant')
    conflict_component=conflict_actor.get_component_by_class(unreal.StaticMeshComponent);conflict_component.set_static_mesh(meshes[0]);conflict_component.set_material(0,sentinel)
    preserved={path(actor):[path(actor.get_component_by_class(unreal.StaticMeshComponent).get_material(i)) for i in range(actor.get_component_by_class(unreal.StaticMeshComponent).get_num_materials())] for actor in actors+[conflict_actor]}
    conflict=finish(suite.dispatch('scene/sync',{'scope':'level','save_materials':True}));record('scene_multiple_actor_variants',conflict)
    check('scene_variant_conflict_warned',bool(conflict['warnings']))
    check('scene_other_instances_appearance_preserved',all([path(actor.get_component_by_class(unreal.StaticMeshComponent).get_material(i)) for i in range(actor.get_component_by_class(unreal.StaticMeshComponent).get_num_materials())]==preserved[path(actor)] for actor in actors+[conflict_actor]))
    color_source=E.duplicate_asset(path(next(iter(sources.values()))),test_folder+'/MI_FBX_PureColor');assert color_source
    M.set_material_instance_scalar_parameter_value(color_source,'DiffuseColorMapWeight',0.)
    M.set_material_instance_vector_parameter_value(color_source,'DiffuseColor',unreal.LinearColor(.2,.4,.6,0.))
    M.update_material_instance(color_source)
    color_mesh=E.duplicate_asset(path(meshes[0]),test_folder+'/SM_PureColor');assert color_mesh
    for index in range(len(color_mesh.get_editor_property('static_materials'))):color_mesh.set_material(index,color_source)
    p['unreal'].selected=[color_mesh]
    color_result=finish(suite.dispatch('pbr/auto',{'target':path(mother),'scope':'assets'}));record('pbr_fbx_pure_color',color_result)
    color_instance=color_mesh.get_material(0);color_value=M.get_material_instance_vector_parameter_value(color_instance,'BaseColor_Tint')
    check('FBX_pure_color_and_no_default_texture_copied',color_result['created']==1 and color_result['textures']==0 and not color_result['skipped'] and all(abs(x-y)<1e-5 for x,y in zip([color_value.r,color_value.g,color_value.b,color_value.a],[.2,.4,.6,1.])))
    check('FBX_pure_color_map_switch_disabled',not M.get_material_instance_static_switch_parameter_value(color_instance,'Use_BaseColor_Texture'))
    # The new tab must also preserve the actual FBX geometry and material workflow.
    def actor_snapshot(actor):
        o,e=actor.get_actor_bounds(False);r=actor.get_actor_rotation()
        def xyz(v):return [v.x,v.y,v.z]
        comp=actor.get_component_by_class(unreal.StaticMeshComponent)
        return [xyz(actor.get_actor_location()),[r.pitch,r.yaw,r.roll],xyz(actor.get_actor_scale3d()),xyz(o),xyz(e),
                [path(comp.get_material(i)) for i in range(comp.get_num_materials())]]
    pivot_before={path(actor):actor_snapshot(actor) for actor in actors}
    selection=SelectionProxy(unreal,meshes);selection.actors=actors
    suite.children['pivot'].dispatch.__globals__['unreal']=selection
    pivot_result=finish(suite.dispatch('pivot/apply',{}))
    report['pivot_fbx']={k:pivot_result[k] for k in ('eligible','changed','already','skipped','warnings','elapsed_seconds')}
    check('FBX_pivot_all_selected_models_handled',pivot_result['eligible']==len(actors) and not pivot_result['skipped'])
    check('FBX_pivot_preserves_geometry_transforms_and_materials',all(actor_snapshot(actor)==pivot_before[path(actor)] for actor in actors))
    for actor in actors:
        o,e=actor.get_actor_bounds(False)
        world=unreal.MathLibrary.transform_location(actor.get_actor_transform(),actor.get_editor_property('pivot_offset'))
        assert max(abs(world.x-o.x),abs(world.y-o.y),abs(world.z-(o.z-e.z)))<.1
    check('FBX_pivot_world_bottom_verified',True)
    check('FBX_pivot_repeat_no_changes',finish(suite.dispatch('pivot/apply',{}))['changed']==0)
    E.save_loaded_assets(meshes,only_if_is_dirty=False)
    report['reload_expectations']=[{'mesh':path(mesh),'materials':[path(slot.material_interface) for slot in mesh.get_editor_property('static_materials')],'roughness':M.get_material_instance_scalar_parameter_value(mesh.get_material(0),roughness),'parameter':roughness} for mesh in meshes]
    check('all_three_engines_used_through_suite_dispatch',True)
    check('all_four_engines_used_through_suite_dispatch',True)
    report['ok']=True
    report['limits']='UE 5.8 commandlet + NullRHI; real FBX import and UE asset/scene operations. Content-browser selection injected. Does not verify live GUI or GPU appearance.'
except Exception:report['failures'].append(traceback.format_exc())
finally:persist()
assert report['ok'],report['failures']
