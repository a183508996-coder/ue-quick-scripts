"""Single-file Geometry Script pivot baking; no custom editor module required."""
import json
import math
import time
import uuid
import unreal

INITIAL_TAG='UEQuickTools.PivotInitial.v1'


def xyz(v):return [float(v.x),float(v.y),float(v.z)]
def distance(a,b):return max(abs(x-y) for x,y in zip(xyz(a),xyz(b)))
def path(obj):return obj.get_path_name() if obj else ''
def vector(values):return unreal.Vector(*values)
def rotation(values):return unreal.Rotator(pitch=values[0],yaw=values[1],roll=values[2])
def rpy(value):return [float(value.pitch),float(value.yaw),float(value.roll)]
def quat(value):return [float(value.x),float(value.y),float(value.z),float(value.w)]
def actor_guid(actor):return actor.get_editor_property('actor_guid').to_string()


def parent_state(component):
    parent=component.get_attach_parent()
    if not parent:return {'path':'','rotation':[0.,0.,0.,1.],'scale':[1.,1.,1.]}
    transform=parent.get_world_transform()
    return {'path':path(parent),'rotation':quat(transform.rotation),'scale':xyz(transform.scale3d)}


def same_parent(before,after):
    if before['path']!=after['path']:return False
    if any(abs(a-b)>1e-5 for a,b in zip(before['scale'],after['scale'])):return False
    # q and -q encode the same orientation.
    return min(max(abs(a-b) for a,b in zip(before['rotation'],after['rotation'])),
               max(abs(a+b) for a,b in zip(before['rotation'],after['rotation'])))<1e-5


def read_original(actor):
    raw=unreal.EditorAssetLibrary.get_metadata_tag(actor,INITIAL_TAG)
    if not raw:return None
    try:
        record=json.loads(raw)
        if record['schema']!=1:raise ValueError('schema')
        if record['guid']!=actor_guid(actor):return None
        for key,length in [('world_location',3),('relative_rotation',3),('relative_scale',3),('pivot_offset',3)]:
            if len(record[key])!=length or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in record[key]):
                raise ValueError(key)
        if not isinstance(record['mesh'],str) or not isinstance(record['parent'],dict):raise ValueError('asset')
        if not isinstance(record['parent']['path'],str):raise ValueError('parent')
        for key,length in [('rotation',4),('scale',3)]:
            values=record['parent'][key]
            if len(values)!=length or not all(isinstance(x,(int,float)) and math.isfinite(x) for x in values):raise ValueError('parent '+key)
        return record
    except Exception as error:
        raise RuntimeError('初始记录损坏，未覆盖记录：'+actor.get_actor_label()) from error


def descendants(actor):
    result=[];pending=list(reversed(actor.get_attached_actors()));seen=set()
    while pending:
        child=pending.pop();key=child.get_path_name()
        if key in seen:continue
        seen.add(key);result.append(child);pending.extend(reversed(child.get_attached_actors()))
    return result


def set_world_location(component,point):
    parent=component.get_attach_parent()
    local=unreal.MathLibrary.inverse_transform_location(parent.get_world_transform(),point) if parent else point
    # Property notifications update rendering/physics without a lossy world-rotation
    # round trip through mirrored/non-uniform parents.
    component.modify();component.set_editor_property('relative_location',local)


def replace_state(actor,mesh,relative_transform,offset):
    children=[(a,a.get_actor_location()) for a in descendants(actor)]
    component=actor.static_mesh_component
    actor.modify();component.modify()
    component.set_static_mesh(mesh)
    if component.static_mesh!=mesh:raise RuntimeError('无法恢复网格引用')
    properties={'relative_location':relative_transform.translation}
    current=component.get_relative_transform()
    if not same_parent({'path':'','rotation':quat(current.rotation),'scale':xyz(current.scale3d)},
                       {'path':'','rotation':quat(relative_transform.rotation),'scale':xyz(relative_transform.scale3d)}):
        properties.update(relative_rotation=relative_transform.rotation.rotator(),relative_scale3d=relative_transform.scale3d)
    component.set_editor_properties(properties)
    actor.set_editor_property('pivot_offset',offset)
    for child,point in children:set_world_location(child.root_component,point)


class GeometryBackend:
    def __init__(self):
        self.assets=unreal.GeometryScript_AssetUtils
        self.queries=unreal.GeometryScript_MeshQueries
        self.transforms=unreal.GeometryScript_MeshTransforms
        self.collision=unreal.GeometryScript_Collision
        self.editor=unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
        if self.editor is None:raise RuntimeError('请在 UE 完整编辑器中运行归轴；当前没有 StaticMeshEditorSubsystem。')
        self.local=unreal.DynamicMesh();self.world=unreal.DynamicMesh()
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

    def has_original(self,actor):return read_original(actor) is not None

    def capture_original(self,actor):
        if read_original(actor):return ''
        component=actor.static_mesh_component
        record={'schema':1,'guid':actor_guid(actor),'mesh':path(component.static_mesh),
            'world_location':xyz(actor.get_actor_location()),'relative_rotation':rpy(component.get_editor_property('relative_rotation')),
            'relative_scale':xyz(component.get_editor_property('relative_scale3d')),
            'pivot_offset':xyz(actor.get_editor_property('pivot_offset')),'parent':parent_state(component)}
        raw=json.dumps(record,ensure_ascii=False,separators=(',',':'),allow_nan=False)
        unreal.EditorAssetLibrary.set_metadata_tag(actor,INITIAL_TAG,raw)
        if unreal.EditorAssetLibrary.get_metadata_tag(actor,INITIAL_TAG)!=raw:raise RuntimeError('初始记录写入失败，未执行归轴')
        return ''

    def restore_original(self,actor):
        record=read_original(actor)
        if not record:return '没有初始记录'
        component=actor.static_mesh_component
        if not same_parent(record['parent'],parent_state(component)):
            return '父级附加关系、旋转或缩放已改变，请先恢复父级，再重试'
        mesh=unreal.load_asset(record['mesh'])
        if not isinstance(mesh,unreal.StaticMesh):return '原网格不存在，无法恢复；请检查原资产是否被删除或移动'
        parent=component.get_attach_parent();point=vector(record['world_location'])
        local=unreal.MathLibrary.inverse_transform_location(parent.get_world_transform(),point) if parent else point
        relative=unreal.Transform(location=local,rotation=rotation(record['relative_rotation']),scale=vector(record['relative_scale']))
        with unreal.ScopedEditorTransaction('Restore initial geometry pivot'):
            replace_state(actor,mesh,relative,vector(record['pivot_offset']))
        return ''

    def restore_reference_state(self,actor,mesh,relative_transform,offset):
        replace_state(actor,mesh,relative_transform,offset)
        return ''

    def bake(self,mesh,delta):
        slots=[(path(s.material_interface),str(s.material_slot_name)) for s in mesh.get_editor_property('static_materials')]
        collision=self.collision.get_simple_collision_from_static_mesh(mesh)
        collision,success=self.collision.transform_simple_collision_shapes(collision,unreal.Transform(location=delta),unreal.GeometryScriptTransformCollisionOptions())
        if not success:raise RuntimeError('简单碰撞平移失败')
        reductions=[]
        for read,write,index in self.lods(mesh):
            self.read_lod(mesh,read)
            settings=self.editor.get_lod_build_settings(mesh,index) if index is not None else None
            if index is not None:reductions.append((index,self.editor.get_lod_reduction_settings(mesh,index)))
            options=unreal.GeometryScriptCopyMeshToAssetOptions(use_original_vertex_order=True,use_build_scale=True,
                replace_materials=False,emit_transaction=False,defer_mesh_post_edit_change=True,
                enable_recompute_normals=settings.recompute_normals if settings else False,
                enable_recompute_tangents=settings.recompute_tangents if settings else False,
                enable_remove_degenerates=settings.remove_degenerates if settings else False)
            self.transforms.translate_mesh(self.local,delta)
            result=self.assets.copy_mesh_to_static_mesh(self.local,mesh,options,write,False)
            if result[1]!=unreal.GeometryScriptOutcomePins.SUCCESS:raise RuntimeError('网格 LOD 写入失败')
        # Geometry Script resets source-LOD reduction settings. Restore them before use.
        for index,settings in reductions:self.editor.set_lod_reduction_settings(mesh,index,settings)
        self.collision.set_simple_collision_of_static_mesh(collision,mesh,unreal.GeometryScriptSetSimpleCollisionOptions(emit_transaction=False))
        after=[(path(s.material_interface),str(s.material_slot_name)) for s in mesh.get_editor_property('static_materials')]
        if after!=slots:raise RuntimeError('材质槽校验失败，未采用生成网格')

    def apply_selected_pivot(self,top):
        selection=unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors()
        if len(selection)!=1:return '执行中选择已改变'
        actor=selection[0];component=actor.static_mesh_component
        point=self.target_point(actor,top)
        shift=unreal.MathLibrary.inverse_transform_location(actor.get_actor_transform(),point)
        self.bake(component.static_mesh,unreal.Vector(-shift.x,-shift.y,-shift.z))
        children=[(a,a.get_actor_location()) for a in descendants(actor)]
        with unreal.ScopedEditorTransaction('Set real mesh pivot using Geometry Script'):
            actor.modify();set_world_location(component,point)
            actor.set_editor_property('pivot_offset',unreal.Vector())
            for child,location in children:set_world_location(child.root_component,location)
        return ''

    def begin_batch(self):
        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():return '请停止运行或模拟，再执行归轴'
        return ''

    def end_batch(self):self.local.reset();self.world.reset()


def geometry_api():
    required=('GeometryScript_AssetUtils','GeometryScript_MeshQueries','GeometryScript_MeshTransforms','GeometryScript_Collision')
    if not all(hasattr(unreal,key) for key in required):
        raise RuntimeError('请在 UE 插件面板启用引擎自带的 Geometry Script（GeometryScripting）并重启。无需下载或安装自制插件。')
    return GeometryBackend()


def selected_actors(subsystem,include_children):
    selection=list(subsystem.get_selected_level_actors())
    pending=list(reversed(selection));actors=[];seen=set()
    while pending:
        actor=pending.pop();key=actor.get_path_name()
        if key in seen:continue
        seen.add(key);actors.append(actor)
        if include_children:pending.extend(reversed(actor.get_attached_actors()))
    return selection,actors


def selected_plan(native,position,include_children,restoring=False):
    subsystem=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    selection,actors=selected_actors(subsystem,include_children)
    entries=[];skipped=[]
    for actor in actors:
        label=actor.get_actor_label();reason=''
        if not isinstance(actor,unreal.StaticMeshActor):reason='不是静态网格 Actor'
        elif restoring:
            if not native.has_original(actor):reason='没有新版工具记录的初始状态'
        else:
            scale=xyz(actor.get_actor_scale3d())
            if any(not math.isfinite(v) or abs(v)<1e-8 for v in scale):reason='缩放为零或无效'
            else:reason=native.validation_error(actor)
        if reason:
            skipped.append({'actor':label,'reason':str(reason)});continue
        point=None if restoring else native.target_point(actor,position=='top')
        offset=actor.get_editor_property('pivot_offset')
        changed=restoring or distance(actor.get_actor_location(),point)>0.001 or any(abs(v)>1e-6 for v in xyz(offset))
        entries.append({'actor':actor,'label':label,'point':point,'changed':changed})
    return subsystem,selection,entries,skipped


def rollback(native,actor,mesh,relative_transform,offset):
    error=native.restore_reference_state(actor,mesh,relative_transform,offset)
    if error:raise RuntimeError(str(error))


class PivotTool:
    def __init__(self):
        self.html=INTERFACE.encode('utf-8')

    def dispatch(self,action,data):
        if action=='info':return {'ready':hasattr(unreal,'GeometryScript_AssetUtils')}
        if action not in ('preview','apply','restore'):raise RuntimeError('未知枢轴操作')
        native=geometry_api();position=data.get('position','bottom')
        if position not in ('bottom','top'):raise RuntimeError('枢轴位置只能选择顶部或底部')
        include_children=data.get('include_children',False)
        if not isinstance(include_children,bool):raise RuntimeError('包含子模型选项必须为布尔值')
        restoring=action=='restore';started=time.perf_counter()
        subsystem,selection,entries,skipped=selected_plan(native,position,include_children,restoring)
        if not entries:raise RuntimeError('没有可处理的模型。'+('选中模型没有初始记录。' if restoring else '请选择可编辑的静态网格 Actor。'))
        result={'selected':len(selection),'eligible':len(entries),'to_change':sum(e['changed'] for e in entries),
                'already':sum(not e['changed'] for e in entries),'skipped':skipped,
                'position':position,'include_children':include_children,'actors':[
                    {'actor':e['label'],'location':xyz(e['actor'].get_actor_location()),
                     'pivot_after':None if restoring else xyz(e['point']),
                     'has_initial':native.has_original(e['actor'])} for e in entries]}
        if action=='preview':return result
        yield '准备'+('恢复初始状态' if restoring else '使用 UE 自带 Geometry Script 归轴')+'…'
        current_selection,_=selected_actors(subsystem,include_children)
        if [a.get_path_name() for a in current_selection]!=[a.get_path_name() for a in selection]:
            raise RuntimeError('选择已改变，请重新执行。')
        folder='/Game/_UEQuickTools/Pivots/Run_'+uuid.uuid4().hex[:12]
        changed=0;failed=[];created=[];opened=False;last_progress=time.perf_counter()
        try:
            if not restoring:
                error=native.begin_batch()
                if error:raise RuntimeError(str(error))
                opened=True
            for index,entry in enumerate(entries):
                actor=entry['actor']
                if not entry['changed']:continue
                component=actor.static_mesh_component
                old_mesh=component.static_mesh;old_transform=component.get_relative_transform()
                old_offset=actor.get_editor_property('pivot_offset');attempted=False
                try:
                    if restoring:
                        attempted=True
                        error=native.restore_original(actor)
                        if error:raise RuntimeError(str(error))
                    else:
                        samples=list(native.geometry_samples(actor))
                        point=native.target_point(actor,position=='top')
                        copy=unreal.EditorAssetLibrary.duplicate_asset(old_mesh.get_path_name(),folder+'/Pivot_'+str(index))
                        if not copy:raise RuntimeError('无法创建网格副本')
                        created.append(copy.get_path_name())
                        error=native.capture_original(actor)
                        if error:raise RuntimeError(str(error))
                        attempted=True;actor.modify();component.modify()
                        if not component.set_static_mesh(copy):raise RuntimeError('无法切换到网格副本')
                        subsystem.set_selected_level_actors([actor])
                        error=native.apply_selected_pivot(position=='top')
                        if error:raise RuntimeError(str(error))
                        after=list(native.geometry_samples(actor))
                        if len(samples)!=len(after) or any(distance(a,b)>0.02 for a,b in zip(samples,after)):
                            raise RuntimeError('世界坐标采样校验未通过，已回退当前模型')
                        if distance(actor.get_actor_location(),point)>0.02:
                            raise RuntimeError('枢轴位置校验未通过，已回退当前模型')
                    changed+=1
                except Exception as error:
                    if attempted:
                        try:rollback(native,actor,old_mesh,old_transform,old_offset)
                        except Exception as recovery:
                            raise RuntimeError('当前模型恢复失败，请停止操作并检查 '+entry['label']+'：'+str(recovery)) from error
                    failed.append({'actor':entry['label'],'reason':str(error)})
                if (index+1)%8==0 or index+1==len(entries) or time.perf_counter()-last_progress>0.12:
                    last_progress=time.perf_counter()
                    yield ('恢复' if restoring else '归轴')+'：'+str(index+1)+' / '+str(len(entries))+'，成功 '+str(changed)+'，失败 '+str(len(failed))
        finally:
            try:
                if opened:native.end_batch()
            finally:
                subsystem.set_selected_level_actors(selection)
                unreal.EditorLevelLibrary.editor_invalidate_viewports()
        result.update(changed=changed,failed=failed,created_assets=created,warnings=[],
                      elapsed_seconds=round(time.perf_counter()-started,3),
                      message=('初始网格、变换和操作轴偏移已恢复。' if restoring else '已用 UE 自带 Geometry Script 完成真实归轴；模型世界位置保持，Actor 位置数值可能改变。')+
                      '检查后保存关卡及生成的网格资产；初始记录随关卡保存。')
        return result
