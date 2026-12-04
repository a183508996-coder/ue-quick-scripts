"""Disposable project: 100 distinct meshes, including nested/rotated/mirrored actors."""
import json
from pathlib import Path
import runpy
import time
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
report={'ok':False,'count':100,'steps':[]}
try:
    folder='/Game/TruePivotBatch/Run_'+str(int(time.time()))
    assert unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).new_level(folder+'/Map')
    module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
    backend=module['geometry_api']();tool=module['PivotTool']()
    tool.dispatch.__globals__['geometry_api']=lambda:backend
    sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem);actors=[];baseline={}
    def samples(a):return [module['xyz'](p) for p in backend.geometry_samples(a)]
    for i in range(report['count']):
        mesh=unreal.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/Mesh_'+str(i))
        module['MeshMemory'](backend,mesh).write(unreal.Vector(100+i*10,200,300))
        a=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector())
        a.static_mesh_component.set_static_mesh(mesh)
        a.set_actor_rotation(unreal.Rotator(pitch=(i%3)*17,yaw=(i%5)*23,roll=(i%4)*7),False)
        a.set_actor_scale3d(unreal.Vector(-1 if i%3==0 else 1,1.5,2))
        if i%4==1:a.attach_to_actor(actors[-1],'',unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,unreal.AttachmentRule.KEEP_WORLD,False)
        actors.append(a);baseline[a.get_path_name()]=samples(a)
    sub.set_selected_level_actors(actors)
    assets=list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))
    for action,position in [('apply','bottom'),('apply','top'),('restore','bottom')]:
        operation=tool.dispatch(action,{'position':position})
        while True:
            try:next(operation)
            except StopIteration as done:result=done.value;break
        assert result['changed']==len(actors) and not result['failed'] and not result['skipped'],{'changed':result['changed'],'failed':result['failed'][:3],'skipped':result['skipped'][:3]}
        for a in actors:
            current=samples(a)
            assert all(max(abs(x-y) for x,y in zip(p,q))<.02 for p,q in zip(current,baseline[a.get_path_name()])),a.get_path_name()
            if action=='apply':assert module['distance'](a.get_actor_location(),backend.target_point(a,position=='top'))<.02
        report['steps'].append({'action':action,'position':position,'seconds':result['elapsed_seconds']})
        assert list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))==assets
    report['ok']=True
except Exception:report['error']=traceback.format_exc()
finally:(Path(unreal.Paths.project_saved_dir())/'TruePivotBatch.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
assert report['ok'],report
