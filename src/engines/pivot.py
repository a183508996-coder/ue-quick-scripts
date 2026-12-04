"""Batch the actual Modeling Mode Edit Pivot tool, with persistent initial snapshots."""
import math
import time
import uuid
import unreal


def xyz(v):
    return [float(v.x), float(v.y), float(v.z)]


def distance(a,b):
    return max(abs(x-y) for x,y in zip(xyz(a),xyz(b)))


def bridge():
    native=getattr(unreal,'UEQuickPivotLibrary',None)
    if native is None or native.bridge_version()!=1:
        raise RuntimeError('请安装并启用随工具箱提供的 UEQuickPivot 编辑器插件，然后重启 UE。其他三个材质功能不需要此插件。')
    return native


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
        if action=='info':return {'ready':getattr(unreal,'UEQuickPivotLibrary',None) is not None}
        if action not in ('preview','apply','restore'):raise RuntimeError('未知枢轴操作')
        native=bridge();position=data.get('position','bottom')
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
        yield '准备'+('恢复初始状态' if restoring else '调用建模模式编辑枢轴点')+'…'
        current_selection,_=selected_actors(subsystem,include_children)
        if [a.get_path_name() for a in current_selection]!=[a.get_path_name() for a in selection]:
            raise RuntimeError('选择已改变，请重新执行。')
        folder='/Game/_UEQuickTools/Pivots/Run_'+uuid.uuid4().hex[:12]
        changed=0;failed=[];created=[];opened=False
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
                            raise RuntimeError('原生工具枢轴位置校验未通过，已回退当前模型')
                    changed+=1
                except Exception as error:
                    if attempted:
                        try:rollback(native,actor,old_mesh,old_transform,old_offset)
                        except Exception as recovery:
                            raise RuntimeError('当前模型恢复失败，请停止操作并检查 '+entry['label']+'：'+str(recovery)) from error
                    failed.append({'actor':entry['label'],'reason':str(error)})
                yield ('恢复' if restoring else '归轴')+'：'+str(index+1)+' / '+str(len(entries))+'，成功 '+str(changed)+'，失败 '+str(len(failed))
        finally:
            try:
                if opened:native.end_batch()
            finally:
                subsystem.set_selected_level_actors(selection)
                unreal.EditorLevelLibrary.editor_invalidate_viewports()
        result.update(changed=changed,failed=failed,created_assets=created,warnings=[],
                      elapsed_seconds=round(time.perf_counter()-started,3),
                      message=('初始网格、变换和操作轴偏移已恢复。' if restoring else '已调用原生编辑枢轴点；模型世界位置保持，Actor 位置数值可能改变。')+
                      '检查后保存关卡及生成的网格资产；初始记录随关卡保存。')
        return result
