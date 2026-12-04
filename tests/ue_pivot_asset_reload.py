"""Separate editor process: reload saved asset identity/metadata and restore."""
import json
from pathlib import Path
import runpy
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
saved=Path(unreal.Paths.project_saved_dir())
report={'ok':False}
try:
    original=json.loads((saved/'PivotAssetRegression.json').read_text(encoding='utf-8'))
    assert original['ok']
    assert unreal.EditorLoadingAndSavingUtils.load_map(original['map'])
    module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
    mesh=unreal.load_asset(original['mesh']);backend=module['geometry_api']()
    proxy=type('API',(),{'__getattr__':lambda self,name:getattr(unreal,name)})()
    proxy.EditorUtilityLibrary=type('Selection',(),{'get_selected_assets':staticmethod(lambda:[mesh])})
    tool=module['PivotTool']();tool.dispatch.__globals__['unreal']=proxy
    tool.dispatch.__globals__['geometry_api']=lambda:backend
    assert module['read_asset_state'](mesh)['offset']!=[0.,0.,0.]
    operation=tool.dispatch('restore',{'scope':'assets'})
    while True:
        try:next(operation)
        except StopIteration as done:result=done.value;break
    assert result['changed']==1 and not result['failed'],result
    assert module['signatures_match'](original['original'],module['asset_signature'](backend,mesh))
    for row in original['actors']:
        actor=unreal.find_object(None,row['path']);assert actor
        points=[module['xyz'](v) for v in backend.geometry_samples(actor)]
        assert len(points)==len(row['samples'])
        assert all(max(abs(a-b) for a,b in zip(p,q))<.02 for p,q in zip(points,row['samples'])),row['path']
    report.update(ok=True,actors=len(original['actors']),seconds=result['elapsed_seconds'],version=unreal.SystemLibrary.get_engine_version())
except Exception:report['error']=traceback.format_exc()
finally:(saved/'PivotAssetReload.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
assert report['ok'],report
