"""Disposable GUI project: distinct assets in one selection, including unused assets."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
report={'ok':False,'count':int(os.environ.get('UE_PIVOT_ASSET_COUNT','100')),'steps':[]}
try:
    folder='/Game/PivotAssetBatch/Run_'+str(int(time.time()))
    assert unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).new_level(folder+'/Map')
    module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
    backend=module['geometry_api']();sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    meshes=[];actors=[]
    for i in range(report['count']):
        mesh=unreal.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'/Mesh_'+str(i))
        meshes.append(mesh)
        if i%2:
            actor=sub.spawn_actor_from_class(unreal.StaticMeshActor,unreal.Vector(i*150,100,200))
            actor.static_mesh_component.set_static_mesh(mesh)
            actors.append((actor,mesh,[module['xyz'](v) for v in backend.geometry_samples(actor)]))
    proxy=type('API',(),{'__getattr__':lambda self,name:getattr(unreal,name)})()
    proxy.EditorUtilityLibrary=type('Selection',(),{'get_selected_assets':staticmethod(lambda:meshes)})
    tool=module['PivotTool']();tool.dispatch.__globals__['unreal']=proxy
    tool.dispatch.__globals__['geometry_api']=lambda:backend
    for action in ('apply','restore'):
        operation=tool.dispatch(action,{'scope':'assets'})
        while True:
            try:next(operation)
            except StopIteration as done:result=done.value;break
        assert result['changed']==len(meshes) and not result['failed'] and not result['skipped'],result
        for actor,mesh,baseline in actors:
            assert actor.static_mesh_component.static_mesh==mesh
            current=[module['xyz'](v) for v in backend.geometry_samples(actor)]
            assert all(max(abs(a-b) for a,b in zip(p,q))<.02 for p,q in zip(current,baseline))
        report['steps'].append({'action':action,'seconds':result['elapsed_seconds']})
    report['ok']=True
except Exception:report['error']=traceback.format_exc()
finally:(Path(unreal.Paths.project_saved_dir())/'PivotAssetBatch.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
assert report['ok'],report
