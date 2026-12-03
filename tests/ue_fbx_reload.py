"""Run in a second UE commandlet process to verify disk persistence."""
import json
from pathlib import Path
import unreal
saved=Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))/'FBXRegression'
workflow=json.loads((saved/'workflow_results.json').read_text(encoding='utf8'))
assert workflow['ok']
verified=0
for row in workflow['reload_expectations']:
 mesh=unreal.load_asset(row['mesh']);assert mesh
 actual=[s.material_interface.get_path_name() if s.material_interface else '' for s in mesh.get_editor_property('static_materials')]
 assert actual==row['materials'],row['mesh']
 value=unreal.MaterialEditingLibrary.get_material_instance_scalar_parameter_value(mesh.get_material(0),row['parameter'])
 assert abs(value-row['roughness'])<1e-5,row['mesh']
 verified+=1
(saved/'reload_results.json').write_text(json.dumps({'ok':True,'meshes_reloaded':verified,'material_references_and_scalar_parameters_persisted':True},indent=2),encoding='utf8')
