"""Editor-only top/bottom pivot offsets; geometry and Actor transforms stay intact."""
import math
import time
import unreal


def xyz(v):
    return [float(v.x),float(v.y),float(v.z)]


def selected_plan(position='bottom',include_children=False):
    subsystem=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    selection=list(subsystem.get_selected_level_actors())
    entries=[];skipped=[];seen=set()
    pending=list(reversed(selection))
    while pending:
        actor=pending.pop()
        key=actor.get_path_name()
        if key in seen:continue
        seen.add(key)
        if include_children:pending.extend(reversed(actor.get_attached_actors()))
        label=actor.get_actor_label()
        if not isinstance(actor,unreal.StaticMeshActor) or not actor.static_mesh_component.static_mesh:
            skipped.append({'actor':label,'reason':'不是具有网格资产的 StaticMeshActor'});continue
        transform=actor.get_actor_transform()
        scale=xyz(actor.get_actor_scale3d())
        if any(not math.isfinite(v) or abs(v)<1e-8 for v in scale):
            skipped.append({'actor':label,'reason':'缩放为零或无效，无法可靠计算局部枢轴'});continue
        origin,extent=actor.get_actor_bounds(False)
        point=unreal.Vector(origin.x,origin.y,origin.z+(extent.z if position=='top' else -extent.z))
        offset=unreal.MathLibrary.inverse_transform_location(transform,point)
        if any(not math.isfinite(v) for v in xyz(offset)):
            skipped.append({'actor':label,'reason':'包围盒或变换包含无效数值'});continue
        old=actor.get_editor_property('pivot_offset')
        entries.append({'actor':actor,'offset':offset,'old':old,'label':label,
                        'changed':any(abs(a-b)>1e-4 for a,b in zip(xyz(old),xyz(offset)))})
    return subsystem,selection,entries,skipped


def describe(selection,entries,skipped):
    return {'selected':len(selection),'eligible':len(entries),'to_change':sum(e['changed'] for e in entries),
            'already':sum(not e['changed'] for e in entries),'skipped':skipped,
            'actors':[{'actor':e['label'],'location':xyz(e['actor'].get_actor_location()),
                       'pivot_before':xyz(e['old']),'pivot_after':xyz(e['offset'])} for e in entries]}


class PivotTool:
    def __init__(self):
        self.html=INTERFACE.encode('utf-8')

    def dispatch(self,action,data):
        if action=='info':return {'ready':True}
        if action not in ('preview','apply'):raise RuntimeError('未知枢轴操作')
        position=data.get('position','bottom')
        if position not in ('bottom','top'):raise RuntimeError('枢轴位置只能选择顶部或底部')
        include_children=data.get('include_children',False)
        if not isinstance(include_children,bool):raise RuntimeError('包含子模型选项必须为布尔值')
        label='顶部' if position=='top' else '底部'
        started=time.perf_counter()
        subsystem,selection,entries,skipped=selected_plan(position,include_children)
        if not entries:raise RuntimeError('请在世界大纲选择具有网格资产的静态网格 Actor；零缩放对象不支持。')
        result=describe(selection,entries,skipped)
        result.update(position=position,include_children=include_children)
        if action=='preview':return result
        yield '正在将 '+str(len(entries))+' 个模型的操作枢轴设到'+label+'中心…'
        # Re-read after yielding: selection/transform may have changed in the editor.
        subsystem,selection,entries,skipped=selected_plan(position,include_children)
        if not entries:raise RuntimeError('当前选择已改变，请重新选择模型')
        result=describe(selection,entries,skipped)
        result.update(position=position,include_children=include_children)
        written=[]
        with unreal.ScopedEditorTransaction('Set selected Actor pivots to '+position) as transaction:
            try:
                for entry in entries:
                    if not entry['changed']:continue
                    actor=entry['actor'];actor.modify();written.append(entry)
                    actor.set_editor_property('pivot_offset',entry['offset'])
            except Exception as error:
                failures=[]
                for entry in reversed(written):
                    try:entry['actor'].set_editor_property('pivot_offset',entry['old'])
                    except Exception:failures.append(entry['label'])
                if failures:raise RuntimeError('枢轴写入失败，部分恢复失败：'+', '.join(failures)) from error
                transaction.cancel()
                raise RuntimeError('枢轴写入失败，本次枢轴修改已恢复') from error
        warnings=[]
        try:
            # The level editor caches the displayed gizmo separately from pivot_offset.
            subsystem.clear_actor_selection_set()
            subsystem.set_selected_level_actors(selection)
            unreal.EditorLevelLibrary.editor_invalidate_viewports()
        except Exception:
            warnings.append('枢轴已写入，但操作轴刷新未完成；请重新选择模型并切到选择模式 Shift+1。')
        result.update(changed=len(written),warnings=warnings,elapsed_seconds=round(time.perf_counter()-started,3),
                      message=label+'操作枢轴处理完成。模型和 Actor 变换保持原样；检查后保存关卡。可用 UE 撤销枢轴修改。')
        return result
