"""Editor Actor pivot offsets only: no mesh writes, copies or transform changes."""
import json
import math
import time
import unreal

INITIAL_TAG='UEQuickTools.EditorPivotInitial.v1'


def xyz(v):return [float(v.x),float(v.y),float(v.z)]
def path(actor):return actor.get_path_name()
def guid(actor):return actor.get_editor_property('actor_guid').to_string()
def finite(values):return len(values)==3 and all(isinstance(x,(int,float)) and math.isfinite(x) for x in values)
def difference(a,b):return max(abs(x-y) for x,y in zip(xyz(a),xyz(b)))


def read_initial(actor):
    raw=unreal.EditorAssetLibrary.get_metadata_tag(actor,INITIAL_TAG)
    if not raw:return None
    try:
        record=json.loads(raw)
        if record['schema']!=1 or not finite(record['offset']):raise ValueError('offset')
        if record['guid']!=guid(actor):return None
        return record['offset']
    except Exception as error:raise RuntimeError('初始操作轴记录损坏，未覆盖：'+actor.get_actor_label()) from error


def selection(subsystem,children):
    selected=list(subsystem.get_selected_level_actors());pending=list(reversed(selected));actors=[];seen=set()
    while pending:
        actor=pending.pop()
        if path(actor) in seen:continue
        seen.add(path(actor));actors.append(actor)
        if children:pending.extend(reversed(actor.get_attached_actors()))
    return selected,actors


def target_offset(actor,position):
    scale=xyz(actor.get_actor_scale3d())
    if not finite(scale) or any(abs(v)<1e-8 for v in scale):raise RuntimeError('缩放为零或无效')
    origin,extent=actor.get_actor_bounds(False,False)
    if not finite(xyz(origin)) or not finite(xyz(extent)) or max(xyz(extent))<1e-8:raise RuntimeError('没有有效模型包围盒')
    point=unreal.Vector(origin.x,origin.y,origin.z+(extent.z if position=='top' else -extent.z))
    offset=unreal.MathLibrary.inverse_transform_location(actor.get_actor_transform(),point)
    if not finite(xyz(offset)):raise RuntimeError('枢轴偏移无效')
    return offset,point


def plan(actor,position,restoring):
    if not isinstance(actor,unreal.StaticMeshActor):raise RuntimeError('不是普通静态网格 Actor')
    initial=read_initial(actor)
    if restoring:
        if initial is None:raise RuntimeError('没有本版操作轴初始记录')
        offset=unreal.Vector(*initial);point=None
    else:
        if not actor.static_mesh_component.static_mesh:raise RuntimeError('没有静态网格')
        offset,point=target_offset(actor,position)
    old=actor.get_editor_property('pivot_offset')
    if not finite(xyz(old)):raise RuntimeError('当前操作轴偏移无效')
    return {'actor':actor,'offset':offset,'point':point,'initial':initial,'changed':difference(old,offset)>1e-5}


def write_offset(entry):
    actor=entry['actor'];before=actor.get_actor_transform()
    old=actor.get_editor_property('pivot_offset');raw=unreal.EditorAssetLibrary.get_metadata_tag(actor,INITIAL_TAG)
    try:
        actor.modify()
        if entry['initial'] is None:
            record=json.dumps({'schema':1,'guid':guid(actor),'offset':xyz(old)},separators=(',',':'),allow_nan=False)
            unreal.EditorAssetLibrary.set_metadata_tag(actor,INITIAL_TAG,record)
            if unreal.EditorAssetLibrary.get_metadata_tag(actor,INITIAL_TAG)!=record:raise RuntimeError('初始记录保存失败')
        actor.set_editor_property('pivot_offset',entry['offset'])
        if difference(actor.get_editor_property('pivot_offset'),entry['offset'])>1e-5:raise RuntimeError('操作轴写入校验失败')
        if not actor.get_actor_transform().equals(before):raise RuntimeError('Actor 变换意外变化')
    except Exception:
        actor.set_editor_property('pivot_offset',old)
        unreal.EditorAssetLibrary.set_metadata_tag(actor,INITIAL_TAG,raw)
        raise


class PivotTool:
    def __init__(self):self.html=INTERFACE.encode('utf-8')

    def dispatch(self,action,data):
        if action=='info':return {'ready':True}
        if action not in ('preview','apply','restore'):raise RuntimeError('未知操作轴操作')
        # Reject obsolete asset-mode requests; never silently change an asset or mode.
        if data.get('scope','scene')!='scene':raise RuntimeError('本版只处理世界大纲 Actor，不处理资产')
        position=data.get('position','bottom');children=data.get('include_children',False)
        if position not in ('top','bottom') or not isinstance(children,bool):raise RuntimeError('顶部/底部或子模型选项无效')
        if unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).is_in_play_in_editor():raise RuntimeError('请先停止运行或模拟')
        subsystem=unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        selected,actors=selection(subsystem,children);entries=[];skipped=[];restoring=action=='restore'
        for actor in actors:
            try:entries.append(plan(actor,position,restoring))
            except Exception as error:skipped.append({'actor':actor.get_actor_label(),'reason':str(error)})
        if not entries:raise RuntimeError('没有可处理的模型。'+('没有本版初始记录。' if restoring else '请在世界大纲选择普通静态网格 Actor。'))
        result={'selected':len(selected),'eligible':len(entries),'to_change':sum(e['changed'] for e in entries),
                'already':sum(not e['changed'] for e in entries),'skipped':skipped,'position':position,
                'actors':[{'actor':e['actor'].get_actor_label(),'offset_after':xyz(e['offset']),
                           'pivot_world':xyz(e['point']) if e['point'] else None,'has_initial':e['initial'] is not None} for e in entries]}
        if action=='preview':return result
        started=time.perf_counter();changed=0;failed=[]
        yield '准备'+('恢复初始操作轴' if restoring else '设置操作轴，保留所有变换数值')+'…'
        current,_=selection(subsystem,children)
        if [path(a) for a in current]!=[path(a) for a in selected]:raise RuntimeError('选择已改变，请重新执行')
        for start in range(0,len(entries),32):
            # A transaction ends before yielding; no cross-frame open transactions.
            with unreal.ScopedEditorTransaction('Restore Actor pivot offset' if restoring else 'Set Actor pivot offset'):
                for entry in entries[start:start+32]:
                    try:
                        fresh=plan(entry['actor'],position,restoring)
                        if not fresh['changed']:continue
                        write_offset(fresh);changed+=1
                    except Exception as error:failed.append({'actor':entry['actor'].get_actor_label(),'reason':str(error)})
            yield '操作轴：'+str(min(start+32,len(entries)))+' / '+str(len(entries))+'，成功 '+str(changed)+'，失败 '+str(len(failed))
        subsystem.set_selected_level_actors(selected)
        unreal.EditorLevelLibrary.editor_invalidate_viewports()
        result.update(changed=changed,failed=failed,elapsed_seconds=round(time.perf_counter()-started,3),
                      message='已'+('恢复初始操作轴。' if restoring else '设置 Actor 编辑器操作轴。')+'Location、Rotation、Scale 保留；没有创建副本或修改模型资产。检查后保存关卡。')
        return result
