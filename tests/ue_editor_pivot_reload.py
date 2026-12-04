"""Separate disposable GUI editor process: saved offsets/baselines and exact TRS."""
import json
from pathlib import Path
import runpy
import traceback
import unreal

ROOT=Path(__file__).resolve().parents[1]
saved=Path(unreal.Paths.project_saved_dir());result={'ok':False}
try:
    original=json.loads((saved/'EditorPivotRegression.json').read_text(encoding='utf-8'));assert original['ok']
    assert unreal.EditorLoadingAndSavingUtils.load_map(original['map'])
    module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
    actors=[unreal.find_object(None,p) for p in original['actors']];assert all(actors)
    for actor in actors:assert module['read_initial'](actor)==[3.,5.,7.]
    poses={a.get_path_name():[a.get_actor_location(),a.get_actor_rotation(),a.get_actor_scale3d()] for a in actors}
    sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem);sub.set_selected_level_actors(actors)
    operation=module['PivotTool']().dispatch('restore',{})
    while True:
        try:next(operation)
        except StopIteration as done:restored=done.value;break
    assert restored['changed']==len(actors) and not restored['failed'],restored
    for actor in actors:
        assert module['xyz'](actor.get_editor_property('pivot_offset'))==[3.,5.,7.]
        baseline=original['actors'][actor.get_path_name()]
        assert module['xyz'](actor.get_actor_location())==baseline['location']
        assert module['xyz'](actor.get_actor_scale3d())==baseline['scale']
        rotation=actor.get_actor_rotation();angles=[rotation.pitch,rotation.yaw,rotation.roll]
        assert all(abs(a-b)<1e-6 for a,b in zip(angles,baseline['rotation'])),(angles,baseline['rotation'])
        before=poses[actor.get_path_name()]
        assert module['xyz'](before[0])==module['xyz'](actor.get_actor_location())
        assert [before[1].pitch,before[1].yaw,before[1].roll]==angles
        assert module['xyz'](before[2])==module['xyz'](actor.get_actor_scale3d())
        assert actor.static_mesh_component.static_mesh.get_path_name()==baseline['mesh']
    result.update(ok=True,count=len(actors),seconds=restored['elapsed_seconds'])
except Exception:result['error']=traceback.format_exc()
finally:(saved/'EditorPivotReload.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
assert result['ok'],result
