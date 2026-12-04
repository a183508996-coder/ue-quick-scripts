"""Disposable GUI editor: offsets only, exact TRS/reference preservation, save/reload."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
REPORT=Path(unreal.Paths.project_saved_dir())/'EditorPivotRegression.json'
unreal.EditorPythonScripting.set_keep_python_script_alive(True)
module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
tool=module['PivotTool']();sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
report={'ok':False,'count':int(os.environ.get('UE_PIVOT_TEST_COUNT','700')),'steps':[],'version':unreal.SystemLibrary.get_engine_version()}
def values(v):return [float(v.x),float(v.y),float(v.z)]
def pose(actor):
    c=actor.static_mesh_component
    r=actor.get_actor_rotation();relative=c.get_relative_transform()
    return {'location':values(actor.get_actor_location()),'rotation':[r.pitch,r.yaw,r.roll],
            'scale':values(actor.get_actor_scale3d()),'relative':values(relative.translation)+[relative.rotation.x,relative.rotation.y,relative.rotation.z,relative.rotation.w]+values(relative.scale3d),'mesh':c.static_mesh.get_path_name(),
            'materials':[c.get_material(i).get_path_name() for i in range(c.get_num_materials())]}
def finish(action,**data):
    operation=tool.dispatch(action,dict(include_children=True,**data))
    while True:
        try:next(operation)
        except StopIteration as done:return done.value
def run():
    for _ in range(60):yield
    folder='/Game/EditorPivotTest/Run_'+str(int(time.time()))
    assert unreal.EditorLevelLibrary.new_level(folder+'/Map')
    cube=unreal.load_asset('/Engine/BasicShapes/Cube')
    actors=[];baseline={}
    for i in range(report['count']):
        a=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(i*150,200,400))
        a.static_mesh_component.set_static_mesh(cube)
        a.set_actor_rotation(unreal.Rotator(pitch=(i%3)*17,yaw=(i%5)*23,roll=(i%4)*7),False)
        a.set_actor_scale3d(unreal.Vector(-1 if i%3==0 else 1,1.5,2))
        if i%5==1:a.attach_to_actor(actors[-1],'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
        a.set_editor_property('pivot_offset',unreal.Vector(3,5,7))
        actors.append(a);baseline[a.get_path_name()]=pose(a)
    sub.set_selected_level_actors(actors)
    assets_before=list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))
    preview=finish('preview');assert preview['eligible']==len(actors),preview
    assert all(module['read_initial'](a) is None for a in actors)
    for position in ('bottom','top'):
        result=finish('apply',position=position);assert result['changed']==len(actors) and not result['failed'],{'changed':result['changed'],'failed':result['failed'][:3]}
        for a in actors:
            assert pose(a)==baseline[a.get_path_name()],{k:(baseline[a.get_path_name()][k],v) for k,v in pose(a).items() if v!=baseline[a.get_path_name()][k]}
            origin,extent=a.get_actor_bounds(False,False)
            expected=unreal.Vector(origin.x,origin.y,origin.z+(extent.z if position=='top' else -extent.z))
            actual=unreal.MathLibrary.transform_location(a.get_actor_transform(),a.get_editor_property('pivot_offset'))
            assert module['difference'](expected,actual)<.02,a.get_path_name()
            assert module['read_initial'](a)==[3.,5.,7.]
        assert finish('apply',position=position)['changed']==0
        report['steps'].append({'action':position,'seconds':result['elapsed_seconds']})
        yield
    result=finish('restore');assert result['changed']==len(actors) and not result['failed'],{'changed':result['changed'],'failed':result['failed'][:3]}
    for a in actors:
        assert values(a.get_editor_property('pivot_offset'))==[3.,5.,7.]
        assert pose(a)==baseline[a.get_path_name()]
    report['steps'].append({'action':'restore','seconds':result['elapsed_seconds']})
    assert finish('apply')['changed']==len(actors)
    assert list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))==assets_before,'No new asset may be created'
    assert [a.get_path_name() for a in sub.get_selected_level_actors()]==[a.get_path_name() for a in actors]
    assert unreal.EditorLoadingAndSavingUtils.save_dirty_packages(True,True)
    report.update(ok=True,map=folder+'/Map',actors=baseline,asset_count=len(assets_before))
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
