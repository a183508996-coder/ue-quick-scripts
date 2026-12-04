"""Isolated GUI editor: In-place true pivot data fidelity, no custom plugin."""
import json
import os
from pathlib import Path
import runpy
import time
import traceback
import unreal as u

ROOT=Path(__file__).resolve().parents[1]
REPORT=Path(u.Paths.project_saved_dir())/'TruePivotData.json'
report={'ok':False,'engine':u.SystemLibrary.get_engine_version(),'checks':[]}
module=runpy.run_path(str(ROOT/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
assert not hasattr(u,'UEQuickPivotLibrary')
native=module['geometry_api']()
actors_api=u.get_editor_subsystem(u.EditorActorSubsystem)
selection=[]


class Selection:
    def get_selected_level_actors(self):return list(selection)
    def set_selected_level_actors(self,actors):selection[:]=actors
    def __getattr__(self,key):return getattr(actors_api,key)


class AssetSelection:
    @staticmethod
    def get_selected_assets():return [a.static_mesh_component.static_mesh for a in selection]


class Proxy:
    EditorUtilityLibrary=AssetSelection
    def get_editor_subsystem(self,kind):return Selection() if kind==u.EditorActorSubsystem else u.get_editor_subsystem(kind)
    def __getattr__(self,key):return getattr(u,key)


module['PivotTool'].dispatch.__globals__['unreal']=Proxy()
tool=module['PivotTool']()
tool.dispatch.__globals__['geometry_api']=lambda:native


def finish(operation):
    while True:
        try:next(operation)
        except StopIteration as done:return done.value


def vec(v):return [v.x,v.y,v.z]
def close(a,b,tolerance=.0002):return len(a)==len(b) and all(abs(x-y)<tolerance for x,y in zip(a,b))
def attrs(mesh,read):
    dm=native.read_lod(mesh,read);q=u.GeometryScript_MeshQueries
    result=[dm.get_triangle_count(),q.get_vertex_count(dm),q.get_num_uv_sets(dm)]
    for tri in range(0,dm.get_triangle_count(),max(1,dm.get_triangle_count()//16)):
        result.append(u.GeometryScript_Materials.get_triangle_material_id(dm,tri)[0])
        for channel in range(q.get_num_uv_sets(dm)):
            uv=q.get_triangle_u_vs(dm,channel,tri)
            result.extend([coordinate for item in uv[:3] for coordinate in [item.x,item.y]])
        basis=q.get_triangle_normal_tangents(dm,tri)
        result.append(int(basis[1]))
        if basis[1]:
            result.extend(coordinate for triangle in basis[2:] for vertex in [triangle.vector0,triangle.vector1,triangle.vector2] for coordinate in vec(vertex))
    return result


def collision_box(actor):
    collision=u.GeometryScript_Collision.get_simple_collision_from_static_mesh(actor.static_mesh_component.static_mesh)
    count=u.GeometryScript_Collision.get_simple_collision_shape_count(collision)
    if not count:return [0]
    dm=u.DynamicMesh()
    u.GeometryScript_Primitives.append_simple_collision_shapes(dm,u.GeometryScriptPrimitiveOptions(),actor.get_actor_transform(),
        collision,u.GeometryScriptSimpleCollisionTriangulationOptions())
    box=u.GeometryScript_MeshQueries.get_mesh_bounding_box(dm)
    return [count]+vec(box.min)+vec(box.max)


try:
    folder='/Game/GeometryPivotData/Test_'+str(int(time.time()))
    assert u.get_editor_subsystem(u.LevelEditorSubsystem).new_level(folder)
    advanced=u.EditorAssetLibrary.duplicate_asset('/Engine/BasicShapes/Cube',folder+'_Advanced')
    editor=u.get_editor_subsystem(u.StaticMeshEditorSubsystem)
    reductions=u.StaticMeshReductionOptions(reduction_settings=[u.StaticMeshReductionSettings(percent_triangles=1.,screen_size=1.),
        u.StaticMeshReductionSettings(percent_triangles=.5,screen_size=.5)])
    assert editor.set_lods(advanced,reductions)==2
    settings=editor.get_lod_build_settings(advanced,0);settings.build_scale3d=u.Vector(1.25,.75,1.5)
    editor.set_lod_build_settings(advanced,0,settings)
    native.read_lod(advanced)
    out=native.assets.copy_mesh_to_static_mesh(native.local,advanced,u.GeometryScriptCopyMeshToAssetOptions(),
        u.GeometryScriptMeshWriteLOD(write_hi_res_source=True),False)
    assert out[1]==u.GeometryScriptOutcomePins.SUCCESS
    nanite=advanced.get_editor_property('nanite_settings');nanite.enabled=True;advanced.set_editor_property('nanite_settings',nanite)
    meshes=[advanced]
    if os.environ.get('UE_PIVOT_TEST_FBX_FILE'):
        task=u.AssetImportTask();task.filename=os.environ['UE_PIVOT_TEST_FBX_FILE'];task.destination_path=folder+'_Import'
        task.automated=True;task.save=False
        options=u.FbxImportUI();options.import_mesh=True;options.import_materials=True;options.import_textures=False
        options.static_mesh_import_data.combine_meshes=True;options.static_mesh_import_data.auto_generate_collision=True;task.options=options
        u.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        meshes.extend(obj for obj in map(u.load_asset,task.imported_object_paths) if isinstance(obj,u.StaticMesh))
    parent=actors_api.spawn_actor_from_class(u.StaticMeshActor,u.Vector(50,75,100))
    parent.static_mesh_component.set_static_mesh(u.load_asset('/Engine/BasicShapes/Cube'))
    parent.set_actor_rotation(u.Rotator(pitch=7,yaw=13,roll=19),False)
    parent.set_actor_scale3d(u.Vector(-1,1.25,1.5))
    for index,mesh in enumerate(meshes):
        actor=actors_api.spawn_actor_from_class(u.StaticMeshActor,u.Vector(500+index*800,200,650))
        actor.static_mesh_component.set_static_mesh(mesh)
        actor.set_actor_scale3d(u.Vector(-1,1.5,2))
        actor.set_actor_rotation(u.Rotator(pitch=17,yaw=23,roll=7),False)
        actor.attach_to_actor(parent,'',u.AttachmentRule.KEEP_WORLD,u.AttachmentRule.KEEP_WORLD,u.AttachmentRule.KEEP_WORLD,False)
        lods=native.lods(mesh)
        before=[attrs(mesh,read) for read,write,lod_index in lods]
        collision_before=collision_box(actor)
        nanite_before=mesh.get_editor_property('nanite_settings').enabled
        reduction_before=[editor.get_lod_reduction_settings(mesh,i).percent_triangles for i in range(editor.get_lod_count(mesh))]
        if index==0:
            original_api=native.assets;armed=[True]
            class PartialFailure:
                def __getattr__(self,name):return getattr(original_api,name)
                def copy_mesh_to_static_mesh(self,*args):
                    result=original_api.copy_mesh_to_static_mesh(*args)
                    if armed[0]:armed[0]=False;raise RuntimeError('Injected after first LOD write')
                    return result
            native.assets=PartialFailure();selection[:]=[actor]
            failed=finish(tool.dispatch('apply',{'position':'bottom'}));native.assets=original_api
            assert failed['changed']==0 and len(failed['failed'])==1 and 'Injected' in failed['failed'][0]['reason'],failed['failed'][:1]
            for original,(read,write,lod_index) in zip(before,lods):assert close(original,attrs(mesh,read)),(mesh.get_name(),lod_index,'partial rollback')
            assert close(collision_before,collision_box(actor),.03)
        for position in ('bottom','top'):
            selection[:]=[actor]
            result=finish(tool.dispatch('apply',{'position':position}))
            assert result['changed']==1 and not result['failed'],result
            changed=actor.static_mesh_component.static_mesh
            for original,(read,write,lod_index) in zip(before,lods):assert close(original,attrs(changed,read)),(mesh.get_name(),lod_index,'UV/normal/material/tangent')
            assert close(collision_before,collision_box(actor),.03),(mesh.get_name(),'collision')
            assert editor.get_lod_count(changed)==len(reduction_before)
            assert all(abs(editor.get_lod_reduction_settings(changed,i).percent_triangles-value)<1e-5 for i,value in enumerate(reduction_before))
            assert changed.get_editor_property('nanite_settings').enabled==nanite_before
        result=finish(tool.dispatch('restore',{}));assert result['changed']==1 and not result['failed'],result
        assert actor.static_mesh_component.static_mesh==mesh
        report['checks'].append({'mesh':mesh.get_name(),'lod_sources':len(lods),'uv_normals_tangents_materials':True,'collision':True,'restore':True})
    report['ok']=True
except Exception:report['error']=traceback.format_exc()
finally:REPORT.write_text(json.dumps(report,indent=2),encoding='utf-8')
assert report['ok'],report
