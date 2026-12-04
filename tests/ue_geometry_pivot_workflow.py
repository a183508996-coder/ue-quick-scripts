"""Geometry Script-only integration in a disposable GUI editor project; no custom plugin."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal

unreal.EditorPythonScripting.set_keep_python_script_alive(True)
ROOT=Path(__file__).resolve().parents[1]
REPORT=Path(unreal.Paths.project_saved_dir())/'QuickPivotGeometryRegression.json'
N=int(os.environ.get('UE_PIVOT_TEST_COUNT','8'))
sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
native=module['geometry_api']()
assert not hasattr(unreal,'UEQuickPivotLibrary'),'Custom plugin must not be loaded in this project'
tool=module['PivotTool']();tool.dispatch.__globals__['geometry_api']=lambda:native
report={'count':N,'version':unreal.SystemLibrary.get_engine_version(),'steps':[]}

if os.environ.get('UE_GEOMETRY_DEBUG'):
    restore_method=native.restore_original
    restores=[]
    def debug_restore(actor):
        before=module['parent_state'](actor.static_mesh_component)
        original=module['read_original'](actor)
        result=restore_method(actor)
        restores.append({'actor':actor.get_actor_label(),'record':original,'parent_now':before,'result':str(result),'actor_after':str(actor.get_actor_transform())})
        (REPORT.parent/'GeometryRestoreDebug.json').write_text(json.dumps(restores,indent=2),encoding='utf-8')
        return result
    native.restore_original=debug_restore


if os.environ.get('UE_PIVOT_DEBUG'):
    debug=[]
    class DebugNative:
        def __getattr__(self,name):return getattr(native,name)
        def apply_selected_pivot(self,top):
            actor=sub.get_selected_level_actors()[0]
            row={'actor':actor.get_actor_label(),'before':str(actor.get_actor_transform()),
                 'relative_before':str(actor.static_mesh_component.get_relative_transform()),
                 'samples_before':[[v.x,v.y,v.z] for v in native.geometry_samples(actor)]}
            error=native.apply_selected_pivot(top)
            row.update(after=str(actor.get_actor_transform()),relative_after=str(actor.static_mesh_component.get_relative_transform()),
                       samples_after=[[v.x,v.y,v.z] for v in native.geometry_samples(actor)],error=str(error))
            debug.append(row)
            (REPORT.parent/'NativePivotDebug.json').write_text(json.dumps(debug,indent=2),encoding='utf-8')
            return error
    tool.dispatch.__globals__['geometry_api']=lambda:DebugNative()


def vector(v):return [v.x,v.y,v.z]
def samples(actor):return [vector(v) for v in native.geometry_samples(actor)]
def close(a,b,tol=.02):return max(abs(x-y) for x,y in zip(a,b))<tol
def same_samples(a,b):return len(a)==len(b) and all(close(x,y) for x,y in zip(a,b))


def run():
    # Wait until Modeling Mode has a viewport and a valid level editor host.
    for _ in range(60):yield
    mesh=unreal.load_asset('/Engine/BasicShapes/Cube')
    map_path='/Game/GeometryPivotRegression/Test_'+str(int(time.time()))
    assert unreal.EditorLevelLibrary.new_level(map_path)
    if os.environ.get('UE_PIVOT_TEST_FBX_FILE'):
        task=unreal.AssetImportTask();task.filename=os.environ['UE_PIVOT_TEST_FBX_FILE']
        task.destination_path=map_path+'_Import';task.automated=True;task.save=False
        options=unreal.FbxImportUI();options.import_mesh=True;options.import_materials=False;options.import_textures=False
        options.import_as_skeletal=False;options.static_mesh_import_data.combine_meshes=True
        options.static_mesh_import_data.auto_generate_collision=True
        task.options=options
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        meshes=[unreal.load_asset(path) for path in task.imported_object_paths]
        mesh=next(m for m in meshes if isinstance(m,unreal.StaticMesh))
    report['source_mesh']=mesh.get_path_name()
    parent=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(100,200,300))
    parent.set_actor_label('BatchParent')
    actors=[];baseline={}
    for i in range(N):
        actor=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(1000+i*220,350+(i%7)*300,650))
        actor.static_mesh_component.set_static_mesh(mesh)
        actor.set_actor_label('PivotTest_'+str(i))
        actor.set_actor_rotation(unreal.Rotator(17*(i%3),23*(i%5),7*(i%4)),False)
        actor.set_actor_scale3d(unreal.Vector(-1 if i%3==0 else 1,1.5,2))
        actor.set_editor_property('pivot_offset',unreal.Vector(3,5,7))
        attach_parent=actors[-1] if i%5==1 else parent
        actor.attach_to_actor(attach_parent,'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
        actors.append(actor)
        baseline[actor.get_path_name()]={'samples':samples(actor),'transform':actor.get_actor_transform(),
                                          'offset':vector(actor.get_editor_property('pivot_offset')),
                                          'materials':[actor.static_mesh_component.get_material(i) for i in range(actor.static_mesh_component.get_num_materials())]}
        if i%50==0:yield
    # An unselected shared-asset instance must stay unchanged, even when its parent is modified.
    outsider=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(-900,200,400))
    outsider.static_mesh_component.set_static_mesh(mesh)
    outsider_before=samples(outsider)
    sub.set_selected_level_actors([parent,actors[0]])
    if os.environ.get('UE_PIVOT_TEST_FAULT'):
        class FailAfterBake:
            def __getattr__(self,name):return getattr(native,name)
            def apply_selected_pivot(self,top):
                error=native.apply_selected_pivot(top)
                assert not error,error
                return 'Injected failure after geometry mesh bake'
        tool.dispatch.__globals__['geometry_api']=lambda:FailAfterBake()
        sub.set_selected_level_actors([actors[0]])
        op=tool.dispatch('apply',{'position':'bottom'})
        while True:
            try:next(op);yield
            except StopIteration as done:fault_result=done.value;break
        assert fault_result['changed']==0 and len(fault_result['failed'])==1,fault_result
        assert 'Injected failure after geometry mesh bake' in fault_result['failed'][0]['reason'],fault_result
        for actor in actors:
            assert same_samples(baseline[actor.get_path_name()]['samples'],samples(actor)),actor.get_actor_label()
            assert actor.static_mesh_component.static_mesh==mesh
        tool.dispatch.__globals__['geometry_api']=lambda:native
        sub.set_selected_level_actors([parent,actors[0]])
        report['fault_rollback_verified']=True
    for position in ('bottom','top'):
        op=tool.dispatch('apply',{'position':position,'include_children':True})
        while True:
            try:next(op);yield
            except StopIteration as done:result=done.value;break
        assert not result['failed'],result['failed']
        assert result['changed']==N,result
        assert len(sub.get_selected_level_actors())==2
        for actor in actors:
            assert same_samples(baseline[actor.get_path_name()]['samples'],samples(actor)),actor.get_actor_label()
            assert close(vector(actor.get_actor_location()),vector(native.target_point(actor,position=='top')))
            assert native.has_original(actor)
            assert actor.static_mesh_component.static_mesh!=mesh
            assert [actor.static_mesh_component.get_material(i) for i in range(actor.static_mesh_component.get_num_materials())]==baseline[actor.get_path_name()]['materials']
        assert outsider.static_mesh_component.static_mesh==mesh and same_samples(outsider_before,samples(outsider))
        report['steps'].append({'operation':position,'changed':result['changed'],'seconds':result['elapsed_seconds']})
        unreal.log('GEOMETRY_PIVOT_TEST '+json.dumps(report['steps'][-1]))
    op=tool.dispatch('restore',{'include_children':True})
    while True:
        try:next(op);yield
        except StopIteration as done:result=done.value;break
    assert not result['failed'] and result['changed']==N,result
    for actor in actors:
        state=baseline[actor.get_path_name()]
        assert actor.static_mesh_component.static_mesh==mesh
        assert same_samples(state['samples'],samples(actor))
        assert close(vector(actor.get_editor_property('pivot_offset')),state['offset'])
        assert actor.get_actor_transform().equals(state['transform'])
    report['steps'].append({'operation':'restore','changed':result['changed'],'seconds':result['elapsed_seconds']})
    # Keep a baked state on disk, then verify and restore in a separate editor process.
    op=tool.dispatch('apply',{'position':'bottom','include_children':True})
    while True:
        try:next(op);yield
        except StopIteration as done:result=done.value;break
    assert not result['failed'],result
    assert unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True,True)
    report.update(ok=True,map=map_path,actors=[{'path':a.get_path_name(),'samples':baseline[a.get_path_name()]['samples'],
                  'initial_location':vector(baseline[a.get_path_name()]['transform'].translation)} for a in actors])
    REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
    unreal.log('GEOMETRY_PIVOT_TEST_SUCCESS '+str(REPORT))


operation=run()
busy=False
def tick(delta):
    global busy
    if busy:return
    busy=True
    try:next(operation)
    except StopIteration:
        unreal.unregister_slate_post_tick_callback(handle)
        unreal.SystemLibrary.quit_editor()
    except Exception:
        report.update(ok=False,error=traceback.format_exc())
        REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
        unreal.log_error(report['error'])
        unreal.unregister_slate_post_tick_callback(handle)
        unreal.SystemLibrary.quit_editor()
    finally:busy=False
handle=unreal.register_slate_post_tick_callback(tick)
