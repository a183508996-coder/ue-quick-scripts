"""Disposable GUI project: initial Location=0, offset geometry, real pivots, no new assets."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
REPORT=Path(unreal.Paths.project_saved_dir())/'TruePivotRegression.json'
unreal.EditorPythonScripting.set_keep_python_script_alive(True)
module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
tool=module['PivotTool']();backend=module['geometry_api']();tool.dispatch.__globals__['geometry_api']=lambda:backend
sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
N=int(os.environ.get('UE_PIVOT_TEST_COUNT','8'))
report={'ok':False,'count':N,'steps':[],'version':unreal.SystemLibrary.get_engine_version()}
def finish(action,**data):
    operation=tool.dispatch(action,data)
    while True:
        try:next(operation)
        except StopIteration as done:return done.value
def samples(actor):return [module['xyz'](p) for p in backend.geometry_samples(actor)]
def close(a,b):return len(a)==len(b) and all(max(abs(x-y) for x,y in zip(p,q))<.02 for p,q in zip(a,b))
def rotation_scale(actor):
    t=actor.get_actor_transform();return [t.rotation.x,t.rotation.y,t.rotation.z,t.rotation.w]+module['xyz'](t.scale3d)
def check(result,changed):
    assert result['changed']==changed and not result['failed'],{'changed':result['changed'],'failed':result['failed'][:3]}
def run():
    for _ in range(60):yield
    folder='/Game/TruePivotTest/Run_'+str(int(time.time()))
    assert unreal.EditorLevelLibrary.new_level(folder+'/Map')
    mesh=unreal.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/OffsetMesh')
    module['MeshMemory'](backend,mesh).write(unreal.Vector(1000,2000,500))
    original=module['asset_signature'](backend,mesh)
    actors=[];baseline={};initial_pose={}
    for i in range(N):
        a=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(i*200,0,0))
        a.static_mesh_component.set_static_mesh(mesh)
        a.set_actor_scale3d(unreal.Vector(1,1.5,2))
        a.set_editor_property('pivot_offset',unreal.Vector(3,5,7))
        actors.append(a);baseline[a.get_path_name()]=samples(a);initial_pose[a.get_path_name()]=a.get_actor_transform()
    # Unselected shared instance is also compensated, but not required to share requested top/bottom.
    outsider=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(-333,44,55))
    outsider.static_mesh_component.set_static_mesh(mesh)
    outsider.set_actor_rotation(unreal.Rotator(pitch=17,yaw=23,roll=7),False)
    outsider.set_actor_scale3d(unreal.Vector(-1,1.5,2))
    outsider_before=samples(outsider)
    child=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(123,456,789))
    child.static_mesh_component.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Sphere'))
    child.attach_to_actor(actors[0],'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
    child_before=samples(child)
    sub.set_selected_level_actors(actors)
    assets=list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))
    references={a.get_path_name():a.static_mesh_component.static_mesh for a in actors+[outsider,child]}
    rs={a.get_path_name():rotation_scale(a) for a in actors+[outsider,child]}
    assert module['xyz'](actors[0].get_actor_location())==[0.,0.,0.]
    assert finish('preview')['to_change']==1
    assert module['read_state'](mesh) is None
    for position in ('bottom','top'):
        result=finish('apply',position=position);check(result,1)
        for a in actors:
            assert close(baseline[a.get_path_name()],samples(a))
            assert module['distance'](a.get_actor_location(),backend.target_point(a,position=='top'))<.02
            assert a.static_mesh_component.static_mesh==references[a.get_path_name()]
            assert max(abs(x-y) for x,y in zip(rs[a.get_path_name()],rotation_scale(a)))<1e-5
            assert module['xyz'](a.get_editor_property('pivot_offset'))==[0.,0.,0.]
        assert module['xyz'](actors[0].get_actor_location())!=[0.,0.,0.]
        report['steps'].append({'action':position,'seconds':result['elapsed_seconds'],'first_location':module['xyz'](actors[0].get_actor_location())})
        assert close(outsider_before,samples(outsider));assert close(child_before,samples(child))
        check(finish('apply',position=position),0)
        yield
    result=finish('restore');check(result,1)
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    for a in actors:
        assert close(baseline[a.get_path_name()],samples(a))
        assert module['distance'](a.get_actor_location(),initial_pose[a.get_path_name()].translation)<.02
        assert module['xyz'](a.get_editor_property('pivot_offset'))==[3.,5.,7.]
    report['steps'].append({'action':'restore','seconds':result['elapsed_seconds']})
    check(finish('restore'),0)
    # Reject contradictory world-space targets for a shared asset before writing.
    sub.set_selected_level_actors([actors[0],outsider])
    preview=finish('preview');assert preview['eligible']==0 and len(preview['skipped'])==1,preview
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    sub.set_selected_level_actors(actors)
    # Real partial writes and real completed compensation must both roll back from RAM.
    write=module['MeshMemory'].write
    armed=[True]
    def injected(self,delta):
        write(self,delta)
        if armed[0]:armed[0]=False;raise RuntimeError('Injected after real mesh write')
    module['MeshMemory'].write=injected
    failed=finish('apply');module['MeshMemory'].write=write
    assert failed['changed']==0 and len(failed['failed'])==1 and 'Injected' in failed['failed'][0]['reason'],failed['failed'][:1]
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    verify=tool.dispatch.__globals__['verify_asset_move']
    def fail_after_compensation(*args):verify(*args);raise RuntimeError('Injected after compensation')
    tool.dispatch.__globals__['verify_asset_move']=fail_after_compensation
    failed=finish('apply');tool.dispatch.__globals__['verify_asset_move']=verify
    assert failed['changed']==0 and len(failed['failed'])==1 and 'Injected' in failed['failed'][0]['reason'],failed['failed'][:1]
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    for a in actors:assert close(baseline[a.get_path_name()],samples(a))
    assert close(outsider_before,samples(outsider));assert close(child_before,samples(child))
    check(finish('apply'),1)
    assert list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))==assets,'No asset copies'
    assert unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True,True)
    report.update(ok=True,map=folder+'/Map',mesh=mesh.get_path_name(),original=original,
        actors=[{'path':a.get_path_name(),'samples':samples(a),'location':module['xyz'](a.get_actor_location())} for a in actors+[outsider,child]])
    REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
operation=run();busy=False
def tick(delta):
    global busy
    if busy:return
    busy=True
    try:next(operation)
    except StopIteration:
        unreal.unregister_slate_post_tick_callback(handle);unreal.SystemLibrary.quit_editor()
    except Exception:
        report['error']=traceback.format_exc();REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
        unreal.log_error(report['error']);unreal.unregister_slate_post_tick_callback(handle);unreal.SystemLibrary.quit_editor()
    finally:busy=False
handle=unreal.register_slate_post_tick_callback(tick)
