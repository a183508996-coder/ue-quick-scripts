"""Run in a disposable GUI editor project; tests actual asset writes and instance compensation."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal

unreal.EditorPythonScripting.set_keep_python_script_alive(True)
ROOT=Path(__file__).resolve().parents[1]
REPORT=Path(unreal.Paths.project_saved_dir())/'PivotAssetRegression.json'
N=int(os.environ.get('UE_PIVOT_TEST_COUNT','8'))
module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
backend=module['geometry_api']()
tool=module['PivotTool']()
selection=[]
class Selected:
    @staticmethod
    def get_selected_assets():return list(selection)
# Replace only selection; asset and scene operations remain real Unreal API calls.
proxy=type('API',(),{'__getattr__':lambda self,name:getattr(unreal,name)})()
proxy.EditorUtilityLibrary=Selected
tool.dispatch.__globals__['unreal']=proxy
tool.dispatch.__globals__['geometry_api']=lambda:backend
sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
report={'version':unreal.SystemLibrary.get_engine_version(),'count':N,'steps':[]}
def finish(action,**options):
    operation=tool.dispatch(action,dict(scope='assets',**options))
    while True:
        try:next(operation)
        except StopIteration as done:return done.value
def samples(actor):return [module['xyz'](p) for p in backend.geometry_samples(actor)]
def same(a,b):return len(a)==len(b) and all(max(abs(x-y) for x,y in zip(p,q))<.02 for p,q in zip(a,b))
def run():
    for _ in range(60):yield
    folder='/Game/PivotAssetRegression/Run_'+str(int(time.time()))
    assert unreal.EditorLevelLibrary.new_level(folder+'/Map')
    mesh=unreal.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/Mesh')
    source_path=mesh.get_path_name();selection.append(mesh)
    original=module['asset_signature'](backend,mesh)
    actors=[];baseline={}
    for i in range(N):
        actor=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(i*210,300,700))
        actor.static_mesh_component.set_static_mesh(mesh)
        actor.set_actor_rotation(unreal.Rotator(pitch=(i%3)*17,yaw=(i%5)*23,roll=(i%4)*7),False)
        actor.set_actor_scale3d(unreal.Vector(-1 if i%3==0 else 1,1.5,2))
        actor.set_editor_property('pivot_offset',unreal.Vector(3,5,7))
        if i%5==1:actor.attach_to_actor(actors[-1],'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
        actors.append(actor);baseline[actor.get_path_name()]=samples(actor)
    child=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(11,33,55))
    child.static_mesh_component.set_static_mesh(unreal.load_asset('/Engine/BasicShapes/Sphere'))
    child.attach_to_actor(actors[0],'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
    child_before=samples(child)
    sub.set_selected_level_actors([]) # Asset selection is independent of Outliner selection.
    preview=finish('preview');assert preview['affected_instances']==N,preview
    assert not module['read_asset_state'](mesh)
    backup=None
    for position in ('bottom','top'):
        result=finish('apply',position=position)
        assert result['changed']==1 and not result['failed'],result
        assert result['compensated_instances']==N,result
        state=module['read_asset_state'](mesh)
        if backup:assert backup==state['backup']
        backup=state['backup']
        assert mesh.get_path_name()==source_path
        assert module['distance'](module['asset_local_point'](backend,mesh,position=='top'),unreal.Vector())<.02
        for actor in actors:
            assert actor.static_mesh_component.static_mesh==mesh
            assert same(baseline[actor.get_path_name()],samples(actor)),actor.get_actor_label()
        assert same(child_before,samples(child))
        repeated=finish('apply',position=position);assert repeated['changed']==0,repeated
        report['steps'].append({'action':position,'seconds':result['elapsed_seconds']})
        yield
    result=finish('restore');assert result['changed']==1 and not result['failed'],result
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    for actor in actors:
        assert same(baseline[actor.get_path_name()],samples(actor))
        assert module['xyz'](actor.get_editor_property('pivot_offset'))==[3.,5.,7.]
    report['steps'].append({'action':'restore','seconds':result['elapsed_seconds']})
    # A failure after real baking must recover the same UObject and all positions.
    bake=backend.bake
    def fail_after_write(*args):bake(*args);raise RuntimeError('Injected after real asset write')
    backend.bake=fail_after_write
    result=finish('apply');backend.bake=bake
    assert result['changed']==0 and len(result['failed'])==1 and 'Injected' in result['failed'][0]['reason'],result
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    for actor in actors:assert same(baseline[actor.get_path_name()],samples(actor))
    verify=tool.dispatch.__globals__['verify_asset_move']
    def fail_after_compensation(*args):verify(*args);raise RuntimeError('Injected after instance compensation')
    tool.dispatch.__globals__['verify_asset_move']=fail_after_compensation
    result=finish('apply');tool.dispatch.__globals__['verify_asset_move']=verify
    assert result['changed']==0 and len(result['failed'])==1 and 'compensation' in result['failed'][0]['reason'],result
    assert module['signatures_match'](original,module['asset_signature'](backend,mesh))
    for actor in actors:assert same(baseline[actor.get_path_name()],samples(actor))
    # Unsupported shared references block the entire asset before geometry writes.
    host=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector())
    component=unreal.new_object(unreal.InstancedStaticMeshComponent,outer=host)
    component.set_static_mesh(mesh)
    # Native transient components do not enter get_components_by_class until registered;
    # exercise the real reference validator directly without manufacturing editor ownership.
    try:module['asset_poses'](backend,mesh,[(host,component)])
    except RuntimeError as error:assert 'ISM/HISM' in str(error)
    else:raise AssertionError('Instanced reference must be rejected')
    sub.destroy_actor(host)
    assert finish('apply')['changed']==1
    # Newly placed instances must also retain their current world geometry on restore.
    new=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(333,777,999))
    new.static_mesh_component.set_static_mesh(mesh);new_before=samples(new)
    assert finish('restore')['changed']==1
    assert same(new_before,samples(new))
    assert finish('apply')['changed']==1
    assert unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True,True)
    report.update(ok=True,map=folder+'/Map',mesh=source_path,original=original,
                  actors=[{'path':a.get_path_name(),'samples':samples(a)} for a in actors+[new,child]])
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
        report.update(ok=False,error=traceback.format_exc())
        REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
        unreal.log_error(report['error'])
        unreal.unregister_slate_post_tick_callback(handle);unreal.SystemLibrary.quit_editor()
    finally:busy=False
handle=unreal.register_slate_post_tick_callback(tick)
