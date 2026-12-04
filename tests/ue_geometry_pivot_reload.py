"""Separate GUI-editor process: verify persisted snapshots, then restore all test actors."""
import json
from pathlib import Path
import runpy
import traceback
import unreal

unreal.EditorPythonScripting.set_keep_python_script_alive(True)
REPORT=Path(unreal.Paths.project_saved_dir())/'QuickPivotGeometryRegression.json'
record=json.loads(REPORT.read_text(encoding='utf-8'));assert record['ok']
sub=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
root=Path(__file__).resolve().parents[1]
module=runpy.run_path(str(root/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
native=module['geometry_api']()
tool=module['PivotTool']();tool.dispatch.__globals__['geometry_api']=lambda:native
result={}


def vector(v):return [v.x,v.y,v.z]
def close(a,b):return max(abs(x-y) for x,y in zip(a,b))<.02


def run():
    for _ in range(60):yield
    assert unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).load_level(record['map'])
    actors={a.get_path_name():a for a in sub.get_all_level_actors()}
    selected=[]
    for row in record['actors']:
        actor=actors[row['path']];selected.append(actor)
        assert native.has_original(actor),row['path']
        assert close(vector(actor.get_actor_location()),vector(native.target_point(actor,False)))
        assert all(close(a,vector(b)) for a,b in zip(row['samples'],native.geometry_samples(actor)))
    sub.set_selected_level_actors(selected)
    op=tool.dispatch('restore',{})
    while True:
        try:next(op);yield
        except StopIteration as done:restored=done.value;break
    assert not restored['failed'] and restored['changed']==len(selected),restored
    for row,actor in zip(record['actors'],selected):
        assert actor.static_mesh_component.static_mesh.get_path_name()==record.get('source_mesh','/Engine/BasicShapes/Cube.Cube')
        assert close(vector(actor.get_actor_location()),row['initial_location'])
        assert all(close(a,vector(b)) for a,b in zip(row['samples'],native.geometry_samples(actor)))
    result.update(ok=True,count=len(selected),restore_seconds=restored['elapsed_seconds'])


operation=run();busy=False
def tick(delta):
    global busy
    if busy:return
    busy=True
    try:next(operation)
    except StopIteration:
        finish()
    except Exception:
        result.update(ok=False,error=traceback.format_exc());unreal.log_error(result['error']);finish()
    finally:busy=False


def finish():
    (REPORT.parent/'QuickPivotGeometryReload.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    unreal.unregister_slate_post_tick_callback(handle)
    unreal.SystemLibrary.quit_editor()
handle=unreal.register_slate_post_tick_callback(tick)
