"""Second-process verification, only in the isolated test project."""
import json
from pathlib import Path
import unreal as u
saved=Path(u.Paths.convert_relative_path_to_full(u.Paths.project_saved_dir()))/'PivotRegression'
report=json.loads((saved/'results.json').read_text(encoding='utf8'));assert report['ok']
assert u.get_editor_subsystem(u.LevelEditorSubsystem).load_level(report['reload']['level'])
actors={a.get_name():a for a in u.get_editor_subsystem(u.EditorActorSubsystem).get_all_level_actors()}
def vec(v):return [float(v.x),float(v.y),float(v.z)]
def close(a,b):return all(abs(x-y)<.01 for x,y in zip(a,b))
for row in report['reload']['actors']:
    a=actors[row['name']];s=row['snapshot']
    assert close(vec(a.get_editor_property('pivot_offset')),row['pivot'])
    assert close(vec(a.get_actor_location()),s['location'])
    assert close(vec(a.get_actor_scale3d()),s['scale'])
    r=a.get_actor_rotation();assert close([r.pitch,r.yaw,r.roll],s['rotation'])
    o,e=a.get_actor_bounds(False);assert close(vec(o),s['origin']) and close(vec(e),s['extent'])
    world=u.MathLibrary.transform_location(a.get_actor_transform(),a.get_editor_property('pivot_offset'))
    assert close(vec(world),[o.x,o.y,o.z+(e.z if row.get('position')=='top' else -e.z)])
(saved/'reload_results.json').write_text(json.dumps({'ok':True,'actors_verified':len(report['reload']['actors']),'engine':u.SystemLibrary.get_engine_version()},indent=2),encoding='utf8')
