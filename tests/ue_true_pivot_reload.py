"""Separate disposable editor process: inverse translation without asset snapshots."""
import json
from pathlib import Path
import runpy
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
saved=Path(unreal.Paths.project_saved_dir());report={'ok':False}
try:
    baseline=json.loads((saved/'TruePivotRegression.json').read_text(encoding='utf-8'));assert baseline['ok']
    assert unreal.EditorLoadingAndSavingUtils.load_map(baseline['map'])
    module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
    backend=module['geometry_api']();mesh=unreal.load_asset(baseline['mesh'])
    assert module['read_state'](mesh)['delta']!=[0.,0.,0.]
    actors=[unreal.find_object(None,row['path']) for row in baseline['actors']];assert all(actors)
    # Selecting one instance restores the shared mesh and compensates all loaded references.
    unreal.get_editor_subsystem(unreal.EditorActorSubsystem).set_selected_level_actors([actors[0]])
    before=list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))
    tool=module['PivotTool']();tool.dispatch.__globals__['geometry_api']=lambda:backend
    operation=tool.dispatch('restore',{})
    while True:
        try:next(operation)
        except StopIteration as done:result=done.value;break
    assert result['changed']==1 and not result['failed'],result['failed'][:3]
    assert module['signatures_match'](baseline['original'],module['asset_signature'](backend,mesh))
    for actor,row in zip(actors,baseline['actors']):
        points=[module['xyz'](v) for v in backend.geometry_samples(actor)]
        assert len(points)==len(row['samples'])
        assert all(max(abs(a-b) for a,b in zip(p,q))<.02 for p,q in zip(points,row['samples'])),row['path']
    assert module['distance'](actors[0].get_actor_location(),unreal.Vector())<.02
    assert list(unreal.EditorAssetLibrary.list_assets('/Game',True,False))==before
    report.update(ok=True,count=len(actors),seconds=result['elapsed_seconds'],first_location=module['xyz'](actors[0].get_actor_location()))
except Exception:report['error']=traceback.format_exc()
finally:(saved/'TruePivotReload.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
assert report['ok'],report
