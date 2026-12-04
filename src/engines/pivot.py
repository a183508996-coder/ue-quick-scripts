"""In-place real pivots: preserve visible geometry, expose the new Actor Location."""
import json
import math
import time
import unreal

STATE_TAG='UEQuickTools.InPlacePivot.v1'


def xyz(v):return [float(v.x),float(v.y),float(v.z)]
def distance(a,b):return max(abs(x-y) for x,y in zip(xyz(a),xyz(b)))
def path(obj):return obj.get_path_name() if obj else ''
def vector(values):return unreal.Vector(*values)
def quat(value):return [float(value.x),float(value.y),float(value.z),float(value.w)]
def actor_guid(actor):return actor.get_editor_property('actor_guid').to_string()


def same_parent(before,after):
    if before['path']!=after['path']:return False
    if any(abs(a-b)>1e-5 for a,b in zip(before['scale'],after['scale'])):return False
    # q and -q encode the same orientation.
    return min(max(abs(a-b) for a,b in zip(before['rotation'],after['rotation'])),
               max(abs(a+b) for a,b in zip(before['rotation'],after['rotation'])))<1e-5


def descendants(actor):
    result=[];pending=list(reversed(actor.get_attached_actors()));seen=set()
    while pending:
        child=pending.pop();key=child.get_path_name()
        if key in seen:continue
        seen.add(key);result.append(child);pending.extend(reversed(child.get_attached_actors()))
    return result


def set_world_location(component,point):
    parent=component.get_attach_parent()
    parent_transform=parent.get_socket_transform(component.get_attach_socket_name()) if parent else None
    local=unreal.MathLibrary.inverse_transform_location(parent_transform,point) if parent and not component.get_editor_property('absolute_location') else point
    # Property notifications update rendering/physics without a lossy world-rotation
    # round trip through mirrored/non-uniform parents.
    component.modify();component.set_editor_property('relative_location',local)


class GeometryBackend:
    def __init__(self):
        self.assets=unreal.GeometryScript_AssetUtils
        self.queries=unreal.GeometryScript_MeshQueries
        self.transforms=unreal.GeometryScript_MeshTransforms
        self.collision=unreal.GeometryScript_Collision
        self.editor=unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
        if self.editor is None:raise RuntimeError('请在 UE 完整编辑器中运行归轴；当前没有 StaticMeshEditorSubsystem。')
        self.local=unreal.DynamicMesh();self.world=unreal.DynamicMesh();self.inspector=unreal.StaticMeshComponent()
        self.read_options=unreal.GeometryScriptCopyMeshFromAssetOptions(apply_build_settings=True,request_tangents=True,use_build_scale=True)

    def read_lod(self,mesh,lod=None):
        lod=lod or unreal.GeometryScriptMeshReadLOD(lod_type=unreal.GeometryScriptLODType.SOURCE_MODEL,lod_index=0)
        result=self.assets.copy_mesh_from_static_mesh_v2(mesh,self.local,self.read_options,lod,False)
        if result[1]!=unreal.GeometryScriptOutcomePins.SUCCESS:raise RuntimeError('无法读取源网格 LOD')
        return self.local

    def lods(self,mesh):
        result=[]
        for index in range(self.assets.get_num_static_mesh_lods_of_type(mesh,unreal.GeometryScriptLODType.SOURCE_MODEL)):
            read=unreal.GeometryScriptMeshReadLOD(lod_type=unreal.GeometryScriptLODType.SOURCE_MODEL,lod_index=index)
            if self.assets.check_static_mesh_has_available_lod(mesh,read)==unreal.GeometryScriptSearchOutcomePins.FOUND:
                result.append((read,unreal.GeometryScriptMeshWriteLOD(lod_index=index),index))
        high=unreal.GeometryScriptMeshReadLOD(lod_type=unreal.GeometryScriptLODType.HI_RES_SOURCE_MODEL)
        if self.assets.check_static_mesh_has_available_lod(mesh,high)==unreal.GeometryScriptSearchOutcomePins.FOUND:
            result.append((high,unreal.GeometryScriptMeshWriteLOD(write_hi_res_source=True),None))
        return result

    def validation_error(self,actor):
        component=actor.static_mesh_component;mesh=component.static_mesh
        if not mesh:return '没有静态网格'
        if len(actor.get_components_by_class(unreal.SceneComponent))!=1 or actor.root_component!=component:
            return '仅支持单个根静态网格组件，已跳过多组件对象'
        if any(component.get_editor_property(key) for key in ('absolute_location','absolute_rotation','absolute_scale')):
            return '不支持绝对变换标记'
        if str(component.get_attach_socket_name()) not in ('','None') or component.get_all_socket_names():return '带插槽或插槽附加，需要单独迁移'
        return self.mesh_validation_error(mesh)

    def mesh_validation_error(self,mesh):
        self.inspector.set_static_mesh(mesh)
        if self.inspector.get_all_socket_names():return '带网格插槽，需要单独迁移'
        if mesh.get_editor_property('complex_collision_mesh'):return '带自定义复杂碰撞网格，需要单独迁移'
        available=self.lods(mesh)
        if not any(index==0 for read,write,index in available):return '没有可编辑的 LOD0 源网格'
        for read,write,index in available:
            if index is not None:
                settings=self.editor.get_lod_build_settings(mesh,index)
                if any(abs(v)<1e-8 or not math.isfinite(v) for v in xyz(settings.build_scale3d)):
                    return '网格 Build Scale 为零或无效'
                if settings.distance_field_replacement_mesh:return '带自定义距离场替代网格，需要单独迁移'
        return ''

    def target_point(self,actor,top):
        self.read_lod(actor.static_mesh_component.static_mesh)
        unreal.GeometryScript_MeshDecomposition.copy_mesh_to_mesh(self.local,self.world)
        self.transforms.transform_mesh(self.world,actor.get_actor_transform(),False)
        box=self.queries.get_mesh_bounding_box(self.world)
        if not box.is_valid:raise RuntimeError('网格包围盒无效')
        return unreal.Vector((box.min.x+box.max.x)/2,(box.min.y+box.max.y)/2,box.max.z if top else box.min.z)

    def geometry_samples(self,actor):
        self.read_lod(actor.static_mesh_component.static_mesh)
        positions=self.queries.get_all_vertex_positions(self.local,True)[1]
        count=unreal.GeometryScript_List.get_vector_list_length(positions)
        transform=actor.get_actor_transform()
        return [unreal.MathLibrary.transform_location(transform,unreal.GeometryScript_List.get_vector_list_item(positions,i)[0])
                for i in range(0,count,max(1,count//32))]

    def begin_batch(self):
        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():return '请停止运行或模拟'
        return ''
    def end_batch(self):self.local.reset();self.world.reset();self.inspector.set_static_mesh(None)


def geometry_api():
    required=('GeometryScript_AssetUtils','GeometryScript_MeshQueries','GeometryScript_MeshTransforms','GeometryScript_Collision')
    if not all(hasattr(unreal,key) for key in required):
        raise RuntimeError('请在 UE 插件面板启用引擎自带的 Geometry Script（GeometryScripting）并重启。无需下载或安装自制插件。')
    return GeometryBackend()


def signatures_match(a,b,tolerance=.02):
    if type(a)!=type(b):return False
    if isinstance(a,dict):return a.keys()==b.keys() and all(signatures_match(a[k],b[k],tolerance) for k in a)
    if isinstance(a,list):return len(a)==len(b) and all(signatures_match(x,y,tolerance) for x,y in zip(a,b))
    if isinstance(a,float):return math.isfinite(a) and math.isfinite(b) and abs(a-b)<=tolerance
    return a==b


def asset_signature(backend,mesh):
    lods=[]
    for read,write,index in backend.lods(mesh):
        dm=backend.read_lod(mesh,read)
        positions=backend.queries.get_all_vertex_positions(dm,True)[1]
        count=unreal.GeometryScript_List.get_vector_list_length(positions)
        points=[xyz(unreal.GeometryScript_List.get_vector_list_item(positions,i)[0]) for i in range(0,count,max(1,count//32))]
        if not all(math.isfinite(value) for p in points for value in p):raise RuntimeError('网格包含无效顶点坐标')
        lods.append({'index':index,'vertices':count,'triangles':dm.get_triangle_count(),'uvs':backend.queries.get_num_uv_sets(dm),'points':points})
    return {'lods':lods,'slots':[str(s.material_slot_name) for s in mesh.get_editor_property('static_materials')],
            'collision_count':backend.collision.get_simple_collision_shape_count(backend.collision.get_simple_collision_from_static_mesh(mesh))}


def actor_record_key(actor):return path(actor).split(':',1)[0]+'|'+actor_guid(actor)


def scene_mesh_references(subsystem):
    refs={}
    for actor in subsystem.get_all_level_actors():
        for component in actor.get_components_by_class(unreal.StaticMeshComponent):
            if component.static_mesh:refs.setdefault(path(component.static_mesh),[]).append((actor,component))
    return refs


def attachment_depth(actor):
    depth=0;seen=set();component=actor.root_component
    while component and component.get_attach_parent():
        component=component.get_attach_parent();key=path(component)
        if key in seen:raise RuntimeError('附加关系包含循环')
        seen.add(key);depth+=1
    return depth


def asset_poses(backend,mesh,references):
    affected={};related={}
    for actor,component in references:
        if isinstance(component,unreal.InstancedStaticMeshComponent) or not isinstance(actor,unreal.StaticMeshActor) or actor.static_mesh_component!=component:
            raise RuntimeError('存在蓝图、多组件或 ISM/HISM 等不支持的引用，整项资产跳过：'+actor.get_actor_label())
        reason=backend.validation_error(actor)
        if reason:raise RuntimeError(actor.get_actor_label()+'：'+reason)
        scale=xyz(actor.get_actor_scale3d())
        if any(not math.isfinite(v) or abs(v)<1e-8 for v in scale):raise RuntimeError('场景实例缩放无效：'+actor.get_actor_label())
        affected[path(actor)]=actor
        for item in [actor]+descendants(actor):related[path(item)]=item
    result=[]
    for actor in sorted(related.values(),key=lambda a:(attachment_depth(a),path(a))):
        root=actor.root_component
        if not root:continue
        if isinstance(actor.get_class(),unreal.BlueprintGeneratedClass):raise RuntimeError('附加蓝图可能重建组件，整项资产跳过：'+actor.get_actor_label())
        world=actor.get_actor_transform();relative=root.get_relative_transform()
        if not all(math.isfinite(v) for v in xyz(world.translation)+xyz(world.scale3d)+quat(world.rotation)):raise RuntimeError('场景变换无效')
        result.append({'actor':actor,'world':world,'relative':relative,'pivot':vector(xyz(actor.get_editor_property('pivot_offset'))),
                       'affected':path(actor) in affected,'key':actor_record_key(actor)})
    return result


def restore_asset_poses(poses):
    for pose in poses:
        actor=pose['actor'];component=actor.root_component;relative=pose['relative']
        actor.modify();component.modify();properties={'relative_location':relative.translation}
        current=component.get_relative_transform()
        if not same_parent({'path':'','rotation':quat(current.rotation),'scale':xyz(current.scale3d)},
                           {'path':'','rotation':quat(relative.rotation),'scale':xyz(relative.scale3d)}):
            properties.update(relative_rotation=relative.rotation.rotator(),relative_scale3d=relative.scale3d)
        component.set_editor_properties(properties);actor.set_editor_property('pivot_offset',pose['pivot'])


def place_asset_instances(poses,point,pivots,restoring):
    for pose in poses:
        actor=pose['actor']
        desired=unreal.MathLibrary.transform_location(pose['world'],point) if pose['affected'] else pose['world'].translation
        if distance(actor.get_actor_location(),desired)>1e-8:actor.modify();set_world_location(actor.root_component,desired)
        if pose['affected']:
            actor.modify()
            actor.set_editor_property('pivot_offset',vector(pivots.get(pose['key'],xyz(pose['pivot']))) if restoring else unreal.Vector())


def verify_asset_move(before,after,delta,poses):
    expected=json.loads(json.dumps(before))
    for lod in expected['lods']:
        lod['points']=[[p[i]+xyz(delta)[i] for i in range(3)] for p in lod['points']]
    if not signatures_match(expected,after):raise RuntimeError('LOD、材质槽或顶点平移校验未通过')
    old_points=next(lod['points'] for lod in before['lods'] if lod['index']==0)
    new_points=next(lod['points'] for lod in after['lods'] if lod['index']==0)
    for pose in poses:
        actor=pose['actor'];current=actor.get_actor_transform()
        if not same_parent({'path':'','rotation':quat(pose['world'].rotation),'scale':xyz(pose['world'].scale3d)},
                           {'path':'','rotation':quat(current.rotation),'scale':xyz(current.scale3d)}):raise RuntimeError('场景实例旋转/缩放发生变化：'+actor.get_actor_label())
        if pose['affected']:
            for a,b in zip(old_points,new_points):
                if distance(unreal.MathLibrary.transform_location(pose['world'],vector(a)),unreal.MathLibrary.transform_location(current,vector(b)))>.02:
                    raise RuntimeError('场景实例世界几何校验失败：'+actor.get_actor_label())
        elif distance(current.translation,pose['world'].translation)>.02:raise RuntimeError('附加子对象位置校验失败：'+actor.get_actor_label())


def selected_actors(subsystem,include_children):
    selection=list(subsystem.get_selected_level_actors())
    pending=list(reversed(selection));actors=[];seen=set()
    while pending:
        actor=pending.pop();key=actor.get_path_name()
        if key in seen:continue
        seen.add(key);actors.append(actor)
        if include_children:pending.extend(reversed(actor.get_attached_actors()))
    return selection,actors


def read_state(mesh):
    raw=unreal.EditorAssetLibrary.get_metadata_tag(mesh,STATE_TAG)
    if not raw:return None
    try:
        state=json.loads(raw)
        if state['schema']!=1 or state['target']!=path(mesh):raise ValueError('identity')
        values=state['delta']
        if len(values)!=3 or not all(isinstance(v,(float,int)) and math.isfinite(v) for v in values):raise ValueError('delta')
        if not isinstance(state['expected'],dict) or not isinstance(state['pivots'],dict):raise ValueError('state')
        for key,values in state['pivots'].items():
            if not isinstance(key,str) or len(values)!=3 or not all(isinstance(v,(float,int)) and math.isfinite(v) for v in values):raise ValueError('pivot')
        return state
    except Exception as error:raise RuntimeError('真实枢轴初始记录无效，未修改：'+path(mesh)) from error


class MeshMemory:
    """Temporary RAM meshes for all-or-rollback; never creates a UStaticMesh asset."""
    def __init__(self,backend,mesh):
        self.backend=backend;self.mesh=mesh;self.lods=[]
        self.signature=asset_signature(backend,mesh)
        self.slots=[(str(s.material_slot_name),path(s.material_interface)) for s in mesh.get_editor_property('static_materials')]
        self.collision=backend.collision.get_simple_collision_from_static_mesh(mesh)
        self.raw=unreal.EditorAssetLibrary.get_metadata_tag(mesh,STATE_TAG)
        for read,write,index in backend.lods(mesh):
            dm=unreal.DynamicMesh()
            result=backend.assets.copy_mesh_from_static_mesh_v2(mesh,dm,backend.read_options,read,False)
            if result[1]!=unreal.GeometryScriptOutcomePins.SUCCESS:raise RuntimeError('无法缓存全部源 LOD，未写入')
            settings=backend.editor.get_lod_build_settings(mesh,index) if index is not None else None
            reduction=backend.editor.get_lod_reduction_settings(mesh,index) if index is not None else None
            self.lods.append((dm,write,index,settings,reduction))

    def release(self):
        for dm,*rest in self.lods:dm.reset()
        self.lods=[];self.collision=None

    def write(self,delta):
        b=self.backend;self.mesh.modify()
        for source,write,index,settings,reduction in self.lods:
            unreal.GeometryScript_MeshDecomposition.copy_mesh_to_mesh(source,b.local)
            b.transforms.translate_mesh(b.local,delta)
            options=unreal.GeometryScriptCopyMeshToAssetOptions(use_original_vertex_order=True,use_build_scale=True,
                replace_materials=False,emit_transaction=False,defer_mesh_post_edit_change=True,
                enable_recompute_normals=settings.recompute_normals if settings else False,
                enable_recompute_tangents=settings.recompute_tangents if settings else False,
                enable_remove_degenerates=settings.remove_degenerates if settings else False)
            result=b.assets.copy_mesh_to_static_mesh(b.local,self.mesh,options,write,False)
            if result[1]!=unreal.GeometryScriptOutcomePins.SUCCESS:raise RuntimeError('源 LOD 写入失败')
        for source,write,index,settings,reduction in self.lods:
            if index is not None:b.editor.set_lod_reduction_settings(self.mesh,index,reduction)
        collision,ok=b.collision.transform_simple_collision_shapes(self.collision,unreal.Transform(location=delta),unreal.GeometryScriptTransformCollisionOptions())
        if not ok:raise RuntimeError('简单碰撞平移失败')
        b.collision.set_simple_collision_of_static_mesh(collision,self.mesh,unreal.GeometryScriptSetSimpleCollisionOptions(emit_transaction=False))
        after=[(str(s.material_slot_name),path(s.material_interface)) for s in self.mesh.get_editor_property('static_materials')]
        if after!=self.slots:raise RuntimeError('材质槽引用校验失败')


def local_shift(backend,actor,position):
    point=backend.target_point(actor,position=='top')
    return unreal.MathLibrary.inverse_transform_location(actor.get_actor_transform(),point)


def plan_mesh(backend,mesh,actors,position,restoring,references):
    if not path(mesh).startswith('/Game/') or '/_UEQuickTools/PivotAsset' in path(mesh):
        raise RuntimeError('只修改 /Game 项目网格；引擎资产或旧备份跳过')
    reason=backend.mesh_validation_error(mesh)
    if reason:raise RuntimeError(reason)
    if not mesh.get_editor_property('static_materials'):raise RuntimeError('没有材质槽的特殊网格跳过')
    signature=asset_signature(backend,mesh);state=read_state(mesh)
    if state and not signatures_match(signature,state['expected']):raise RuntimeError('网格已重导或另行修改，无法安全还原初始原点')
    poses=asset_poses(backend,mesh,references.get(path(mesh),[]))
    if restoring:
        if not state:raise RuntimeError('没有本版真实枢轴记录')
        point=vector(state['delta'])
    else:
        shifts=[local_shift(backend,a,position) for a in actors]
        point=shifts[0]
        if any(distance(point,p)>.001 for p in shifts[1:]):
            raise RuntimeError('同一网格的所选实例要求不同原点，不能在不创建副本的同时满足；整项跳过')
    return {'mesh':mesh,'state':state,'point':point,'poses':poses,'signature':signature,
            'changed':any(abs(v)>.001 for v in xyz(point)) or any(p['affected'] and distance(p['pivot'],vector(state['pivots'].get(p['key'],xyz(p['pivot']))) if restoring else unreal.Vector())>.001 for p in poses)}


class PivotTool:
    def __init__(self):self.html=INTERFACE.encode('utf-8');self.failed_recovery=None

    def dispatch(self,action,data):
        if action=='info':return {'ready':hasattr(unreal,'GeometryScript_AssetUtils')}
        if action not in ('preview','apply','restore'):raise RuntimeError('未知枢轴操作')
        if data.get('scope','scene')!='scene':raise RuntimeError('请在世界大纲选择模型')
        if self.failed_recovery:raise RuntimeError('上次内存回退异常，请保留编辑器并检查；暂不执行下一项')
        position=data.get('position','bottom');children=data.get('include_children',False)
        if position not in ('top','bottom') or not isinstance(children,bool):raise RuntimeError('顶部/底部或子模型选项无效')
        backend=geometry_api();error=backend.begin_batch()
        if error:raise RuntimeError(str(error))
        subsystem=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        selected,actors=selected_actors(subsystem,children);groups={};skipped=[]
        for actor in actors:
            if not isinstance(actor,unreal.StaticMeshActor) or not actor.static_mesh_component.static_mesh:
                skipped.append({'actor':actor.get_actor_label(),'reason':'不是有效静态网格 Actor'});continue
            mesh=actor.static_mesh_component.static_mesh
            groups.setdefault(path(mesh),{'mesh':mesh,'actors':[]})['actors'].append(actor)
        restoring=action=='restore';entries=[];started=time.perf_counter()
        try:
            references=scene_mesh_references(subsystem)
            for group in groups.values():
                try:entries.append(plan_mesh(backend,group['mesh'],group['actors'],position,restoring,references))
                except Exception as error:skipped.append({'asset':path(group['mesh']),'reason':str(error)})
            result={'position':position,'selected':len(selected),'eligible':len(entries),'to_change':sum(e['changed'] for e in entries),
                    'already':sum(not e['changed'] for e in entries),'skipped':skipped,
                    'actors':[{'asset':path(e['mesh']),'instances':sum(p['affected'] for p in e['poses']),
                        'models':[{'actor':p['actor'].get_actor_label(),'location_before':xyz(p['world'].translation),
                            'world_location_after':xyz(unreal.MathLibrary.transform_location(p['world'],e['point']))} for p in e['poses'] if p['affected']]} for e in entries]}
            if action=='preview':return result
            if not entries:raise RuntimeError('没有可处理网格：'+json.dumps(skipped,ensure_ascii=False))
            yield '准备原地修改真实网格原点，不创建网格资产副本…'
            current,_=selected_actors(subsystem,children)
            if [path(a) for a in current]!=[path(a) for a in selected]:raise RuntimeError('选择已改变，请重试')
            changed=0;failed=[];compensated=0
            for index,entry in enumerate(entries):
                mesh=entry['mesh'];memory=None;mutated=False;poses=[]
                try:
                    group=groups[path(mesh)]
                    fresh=plan_mesh(backend,mesh,group['actors'],position,restoring,scene_mesh_references(subsystem))
                    if not fresh['changed']:continue
                    memory=MeshMemory(backend,mesh);poses=fresh['poses'];point=fresh['point']
                    state=fresh['state'] or {'schema':1,'target':path(mesh),'delta':[0.,0.,0.],'pivots':{},'expected':fresh['signature']}
                    for pose in poses:
                        if pose['affected']:state['pivots'].setdefault(pose['key'],xyz(pose['pivot']))
                    delta=unreal.Vector(-point.x,-point.y,-point.z)
                    mutated=True;memory.write(delta)
                    place_asset_instances(poses,point,state['pivots'],restoring)
                    after=asset_signature(backend,mesh);verify_asset_move(fresh['signature'],after,delta,poses)
                    state['delta']=[a+b for a,b in zip(state['delta'],xyz(delta))];state['expected']=after
                    raw=json.dumps(state,separators=(',',':'),allow_nan=False)
                    unreal.EditorAssetLibrary.set_metadata_tag(mesh,STATE_TAG,raw)
                    if unreal.EditorAssetLibrary.get_metadata_tag(mesh,STATE_TAG)!=raw:raise RuntimeError('原点记录写入失败')
                    changed+=1;compensated+=sum(p['affected'] for p in poses)
                except Exception as error:
                    if mutated:
                        try:
                            memory.write(unreal.Vector());restore_asset_poses(poses)
                            unreal.EditorAssetLibrary.set_metadata_tag(mesh,STATE_TAG,memory.raw)
                            if not signatures_match(memory.signature,asset_signature(backend,mesh)):raise RuntimeError('回退校验失败')
                        except Exception as rollback:
                            self.failed_recovery=(memory,poses)
                            raise RuntimeError('内存回退异常，已停止；不要保存，保留编辑器并检查 '+path(mesh)+'：'+str(rollback)) from error
                    failed.append({'asset':path(mesh),'reason':str(error)})
                if memory:memory.release()
                yield '真实归轴：'+str(index+1)+' / '+str(len(entries))+'，成功 '+str(changed)+'，失败 '+str(len(failed))
            result.update(changed=changed,failed=failed,compensated_instances=compensated,elapsed_seconds=round(time.perf_counter()-started,3),
                message='真实网格原点已更新，Actor 位置数值跟随新轴；模型世界几何保持，不创建资产副本。检查后同时保存网格资产和关卡。')
            return result
        finally:
            backend.end_batch();subsystem.set_selected_level_actors(selected);unreal.EditorLevelLibrary.editor_invalidate_viewports()
