"""Isolated project only. Commandlet selection is injected; Actor APIs are real."""
import json
from pathlib import Path
import runpy
import secrets
import time
import unreal as u

base=Path(__file__).resolve().parents[1]
saved=Path(u.Paths.convert_relative_path_to_full(u.Paths.project_saved_dir()))/'PivotRegression'
saved.mkdir(parents=True,exist_ok=True)
COUNT=700
report={'ok':False,'engine':u.SystemLibrary.get_engine_version(),'checks':{}}
def persist(): (saved/'results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
def check(name,condition):
    report['checks'][name]=bool(condition);persist();assert condition,name
def finish(op):
    while True:
        try:next(op)
        except StopIteration as done:return done.value
def vec(v):return [float(v.x),float(v.y),float(v.z)]
def close(a,b):return all(abs(x-y)<.01 for x,y in zip(a,b))
def mesh_snapshot(mesh):
    bounds=mesh.get_bounds()
    return {'origin':vec(bounds.origin),'extent':vec(bounds.box_extent),'radius':bounds.sphere_radius,
            'materials':[s.material_interface.get_path_name() if s.material_interface else '' for s in mesh.get_editor_property('static_materials')]}
def snapshot(a):
    o,e=a.get_actor_bounds(False)
    r=a.get_actor_rotation()
    return {'location':vec(a.get_actor_location()),'rotation':[r.pitch,r.yaw,r.roll],'scale':vec(a.get_actor_scale3d()),
            'origin':vec(o),'extent':vec(e),'mesh':a.static_mesh_component.static_mesh.get_path_name()}
try:
    level='/Game/PivotRegression/Run_'+secrets.token_hex(5)
    level_api=u.get_editor_subsystem(u.LevelEditorSubsystem)
    assert level_api.new_level(level)
    actor_api=u.get_editor_subsystem(u.EditorActorSubsystem)
    mesh=u.load_asset('/Engine/BasicShapes/Cube');assert mesh
    actors=[]
    for i in range(COUNT):
        a=actor_api.spawn_actor_from_class(u.StaticMeshActor,u.Vector(i*150,70 if i%2 else 0,0 if i%3 else 300),u.Rotator(15 if i%4 else 0,i%90,25 if i%3 else 0))
        a.static_mesh_component.set_static_mesh(mesh)
        a.set_actor_scale3d(u.Vector(-2 if i%5==0 else 1,1.5,2))
        a.set_editor_property('pivot_offset',u.Vector(1,2,3));actors.append(a)
    zero=actor_api.spawn_actor_from_class(u.StaticMeshActor,u.Vector(0,0,0));zero.static_mesh_component.set_static_mesh(mesh);zero.set_actor_scale3d(u.Vector(0,1,1))
    light=actor_api.spawn_actor_from_class(u.PointLight,u.Vector(0,0,0))
    selection=actors+[zero,light];actor_api.set_selected_level_actors(selection)
    before={a.get_path_name():snapshot(a) for a in actors}
    original_count=len(actor_api.get_all_level_actors());mesh_bounds=mesh_snapshot(mesh)
    suite=runpy.run_path(str(base/'dist/UE材质工具箱.py'),run_name='pivot_regression')['MaterialSuite']()
    # Commandlets have no live Outliner selection; inject only this boundary.
    class Selection:
        def __init__(self):self.items=list(selection)
        def get_selected_level_actors(self):return list(self.items)
        def clear_actor_selection_set(self):self.items=[]
        def set_selected_level_actors(self,items):self.items=list(items)
        def __getattr__(self,key):return getattr(actor_api,key)
    selected=Selection()
    class Proxy:
        def get_editor_subsystem(self,kind):return selected if kind==u.EditorActorSubsystem else u.get_editor_subsystem(kind)
        def __getattr__(self,key):return getattr(u,key)
    suite.children['pivot'].dispatch.__globals__['unreal']=Proxy()
    check('four_tabs_registered',set(suite.children)=={'pbr','scene','assets','pivot'})
    preview=finish(suite.dispatch('pivot/preview',{}))
    check('preview_no_actor_edits',all(vec(a.get_editor_property('pivot_offset'))==[1.,2.,3.] for a in actors))
    check('invalid_objects_skipped',preview['eligible']==COUNT and len(preview['skipped'])==2)
    start=time.perf_counter();result=finish(suite.dispatch('pivot/apply',{}))
    report['batch']={'actors':len(actors),'changed':result['changed'],'seconds':round(time.perf_counter()-start,3),'warnings':result['warnings']};persist()
    check('all_valid_actors_updated',result['changed']==COUNT)
    report['exact_snapshot_differences']=[{'before':before[a.get_path_name()],'after':snapshot(a)} for a in actors if snapshot(a)!=before[a.get_path_name()]][:3];persist()
    check('actor_transforms_and_world_geometry_preserved',all(snapshot(a)==before[a.get_path_name()] for a in actors))
    check('no_actor_added_or_removed',len(actor_api.get_all_level_actors())==original_count)
    check('mesh_asset_bounds_and_materials_unchanged',mesh_snapshot(mesh)==mesh_bounds)
    check('selection_preserved_injected_boundary',set(a.get_path_name() for a in selected.get_selected_level_actors())==set(a.get_path_name() for a in selection))
    def at_position(a,position='bottom'):
        o,e=a.get_actor_bounds(False)
        world=u.MathLibrary.transform_location(a.get_actor_transform(),a.get_editor_property('pivot_offset'))
        return close(vec(world),[o.x,o.y,o.z+(e.z if position=='top' else -e.z)])
    check('rotated_scaled_negative_scale_pivots_at_world_bottom',all(at_position(a) for a in actors))
    start=time.perf_counter()
    for i in range(20):
        repeated=finish(suite.dispatch('pivot/apply',{}));assert repeated['changed']==0 and repeated['already']==COUNT
    report['repeat_20_seconds']=round(time.perf_counter()-start,3)
    check('repeat_20_times_idempotent',all(at_position(a) and snapshot(a)==before[a.get_path_name()] for a in actors))
    top_preview=finish(suite.dispatch('pivot/preview',{'position':'top'}))
    check('top_preview_does_not_move_bottom_pivots',top_preview['position']=='top' and top_preview['to_change']==COUNT and all(at_position(a) for a in actors))
    top=finish(suite.dispatch('pivot/apply',{'position':'top'}))
    report['top_batch']={k:top[k] for k in ('changed','elapsed_seconds','warnings')}
    check('top_world_center_with_rotations_and_negative_scale',top['changed']==COUNT and all(at_position(a,'top') for a in actors))
    for i in range(20):
        again=finish(suite.dispatch('pivot/apply',{'position':'top'}));assert again['changed']==0
    check('top_repeat_20_times_idempotent',all(at_position(a,'top') for a in actors))
    for i in range(20):
        position='bottom' if i%2==0 else 'top'
        result=finish(suite.dispatch('pivot/apply',{'position':position}))
        assert result['changed']==COUNT and all(at_position(a,position) for a in actors)
    check('top_bottom_switch_20_times_preserves_transforms',all(snapshot(a)==before[a.get_path_name()] for a in actors))
    # Selecting a container plus a few of its children must process each model once.
    parent=actor_api.spawn_actor_from_class(u.StaticMeshActor,u.Vector(111,222,333))
    parent.set_actor_label('Batch_Container_NoMesh')
    for a in actors:
        assert a.attach_to_actor(parent,'',u.AttachmentRule.KEEP_WORLD,u.AttachmentRule.KEEP_WORLD,u.AttachmentRule.KEEP_WORLD,False)
    def relative(a):
        c=a.static_mesh_component;r=c.get_editor_property('relative_rotation')
        return [vec(c.get_editor_property('relative_location')),[r.pitch,r.yaw,r.roll],vec(c.get_editor_property('relative_scale3d'))]
    attached_before={a.get_path_name():[snapshot(a),relative(a)] for a in actors}
    selected.items=[parent]+actors[:5]
    group_preview=finish(suite.dispatch('pivot/preview',{'position':'bottom','include_children':True}))
    check('container_recursive_preview_unique_models',group_preview['selected']==6 and group_preview['eligible']==COUNT)
    grouped=finish(suite.dispatch('pivot/apply',{'position':'bottom','include_children':True}))
    report['container_batch']={k:grouped[k] for k in ('selected','eligible','changed','elapsed_seconds','warnings')}
    check('container_batch_restores_original_selection',selected.items==[parent]+actors[:5])
    check('container_batch_all_at_bottom',grouped['changed']==COUNT and all(at_position(a) for a in actors))
    check('container_batch_preserves_world_and_relative_transforms',all([snapshot(a),relative(a)]==attached_before[a.get_path_name()] for a in actors))
    finish(suite.dispatch('pivot/apply',{'position':'top','include_children':True}))
    check('container_batch_top_preserves_transforms',all(at_position(a,'top') and [snapshot(a),relative(a)]==attached_before[a.get_path_name()] for a in actors))
    # Save a mixed selection, so a second process verifies both choices.
    selected.items=list(actors[COUNT//2:])
    finish(suite.dispatch('pivot/apply',{'position':'bottom'}))
    selected.items=list(selection)
    check('zero_scale_not_modified',vec(zero.get_editor_property('pivot_offset'))==[0.,0.,0.])
    assert level_api.save_current_level()
    report['reload']={'level':level,'actors':[{'name':a.get_name(),'position':'top' if i<COUNT//2 else 'bottom','pivot':vec(a.get_editor_property('pivot_offset')),'snapshot':snapshot(a)} for i,a in enumerate(actors)]}
    report['ok']=True;persist()
except Exception:
    import traceback
    report['error']=traceback.format_exc();persist();raise
