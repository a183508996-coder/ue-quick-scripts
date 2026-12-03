"""UE 5.8: synchronize scene materials to mesh assets; bulk, unsaved writes."""
import builtins
import datetime
import json
import math
import hashlib
import os
from pathlib import Path
import secrets
import time
import traceback
import unreal


def object_path(obj):
    return obj.get_path_name() if obj else ''


def selected_actors_with_children():
    pending=list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())
    actors=[];seen=set()
    while pending:
        actor=pending.pop();key=object_path(actor)
        if key in seen:continue
        seen.add(key);actors.append(actor);pending.extend(actor.get_attached_actors())
    return actors


def scope_actors(scope='level'):
    if scope=='selected':return selected_actors_with_children()
    if scope=='level':return list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors())
    raise RuntimeError('未知同步范围')


def effective_materials(component, originals):
    overrides=list(component.get_editor_property('override_materials'))
    if len(overrides)>len(originals):
        raise RuntimeError('组件材质槽数量超过资产，无法完整同步')
    return [overrides[i] if i<len(overrides) and overrides[i] is not None else mat for i,mat in enumerate(originals)]


def build_plan(actors,force=True):
    try:preferred={object_path(a) for a in selected_actors_with_children()}
    except Exception:preferred=set()
    meshes={};skipped=[];valid_materials={};path_cache={};ignored=set()
    def cached_path(obj):
        if obj is None:return ''
        key=id(obj)
        if key not in path_cache:path_cache[key]=(obj,object_path(obj))
        return path_cache[key][1]
    components_scanned=0
    for actor in actors:
        for component in actor.get_components_by_class(unreal.StaticMeshComponent):
            mesh=component.get_editor_property('static_mesh')
            if not mesh:continue
            mesh_path=cached_path(mesh);components_scanned+=1
            if mesh_path.startswith(('/Engine/','/Temp/')):
                if mesh_path not in ignored:
                    ignored.add(mesh_path);skipped.append({'object':mesh_path,'reason':'内置或临时模型，请先复制为工程资产'})
                continue
            if mesh_path not in meshes:
                slots=[s.copy() for s in mesh.get_editor_property('static_materials')]
                originals=[s.material_interface for s in slots]
                meshes[mesh_path]={'mesh':mesh,'original_slots':slots,'original':originals,
                    'original_signature':tuple(cached_path(m) for m in originals),
                    'slot_names':[str(s.material_slot_name) for s in slots], 'sources':[], 'variants':{}, 'invalid':[]}
            entry=meshes[mesh_path]
            label=actor.get_actor_label()+' / '+component.get_name()
            if not entry['original']:
                entry['invalid'].append(label+'：模型没有材质槽');continue
            try:desired=effective_materials(component,entry['original'])
            except Exception as exc:
                entry['invalid'].append(label+'：'+str(exc));continue
            signature=tuple(cached_path(m) for m in desired)
            invalid=[]
            for i,material in enumerate(desired):
                key=signature[i]
                if key not in valid_materials:
                    valid_materials[key]=(not material or isinstance(material,unreal.MaterialInstanceDynamic) or unreal.EditorAssetLibrary.does_asset_exist(key))
                if not valid_materials[key]:invalid.append(str(i))
            if invalid:
                entry['invalid'].append(label+'：槽 '+','.join(invalid)+' 使用动态或临时材质');continue
            entry['sources'].append({'component':component,'label':label,'signature':signature,'rank':(0 if object_path(actor) in preferred else 1,actor.get_actor_label().casefold(),object_path(component))})
            if signature not in entry['variants']:entry['variants'][signature]={'materials':desired,'labels':[]}
            if len(entry['variants'][signature]['labels'])<8:entry['variants'][signature]['labels'].append(label)
    plans=[];unchanged=0
    for mesh_path,entry in meshes.items():
        if entry['invalid']:
            skipped.append({'object':mesh_path,'reason':'\n'.join(entry['invalid'][:16])});continue
        if not entry['sources']:continue
        if len(entry['variants'])>1 and not force:
            descriptions=['{}：{}'.format('；'.join(v['labels']), ' / '.join(s or '空' for s in sig[:8])) for sig,v in list(entry['variants'].items())[:8]]
            skipped.append({'object':mesh_path,'reason':'世界大纲中此资产存在 {} 套不同材质组合，一个资产无法同时采用多套默认材质，保留原样。\n'.format(len(entry['variants']))+'\n'.join(descriptions)})
            continue
        chosen=min(entry['sources'],key=lambda s:s['rank'])
        signature=chosen['signature'];variant=entry['variants'][signature]
        entry['chosen_source']=chosen['label'];entry['variant_count']=len(entry['variants'])
        changes=[i for i,(before,after) in enumerate(zip(entry['original_signature'],signature)) if before!=after]
        if not changes:
            unchanged+=1
            if not force:continue
        if force:changes=list(range(len(entry['original'])))
        entry['desired']=variant['materials'];entry['desired_signature']=signature;entry['changes']=changes
        plans.append(entry)
    build_plan.last_stats={'components':components_scanned,'unique_material_checks':len(valid_materials),'mesh_slot_snapshots':len(meshes)}
    return plans,skipped,unchanged,len(meshes)


def persist_report(report):
    filename=Path(report['report_path']);temporary=filename.with_suffix('.tmp')
    temporary.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    for attempt in range(6):
        try:
            os.replace(str(temporary),str(filename))
            return
        except OSError as exc:
            if getattr(exc,'winerror',None) not in (5,32,33) or attempt==5:raise
            time.sleep(.01*(2**attempt))


def persistent_parent(material):
    seen=set();current=material.get_editor_property('parent')
    while current:
        key=object_path(current)
        if key in seen:raise RuntimeError('材质父级存在循环')
        seen.add(key)
        if not isinstance(current,unreal.MaterialInstanceDynamic) and unreal.EditorAssetLibrary.does_asset_exist(key):return current
        current=current.get_editor_property('parent') if isinstance(current,unreal.MaterialInstance) else None
    raise RuntimeError('动态材质没有可保存的母材质')


def material_values_match(kind,a,b):
    if kind=='texture':return object_path(a)==object_path(b)
    if kind=='scalar':return math.isclose(a,b,rel_tol=1e-5,abs_tol=1e-6)
    return all(math.isclose(x,y,rel_tol=1e-5,abs_tol=1e-6) for x,y in zip((a.r,a.g,a.b,a.a),(b.r,b.g,b.b,b.a)))


def persistent_scene_material(material,cache,created):
    if material is None:return None
    if not isinstance(material,unreal.MaterialInstanceDynamic):return material
    key=object_path(material)
    if key in cache:return cache[key]
    parent=persistent_parent(material)
    # These editor APIs operate on global parameters. Do not silently flatten layers.
    for field in ('scalar_parameter_values','vector_parameter_values','texture_parameter_values'):
        for parameter in material.get_editor_property(field):
            if parameter.parameter_info.association!=unreal.MaterialParameterAssociation.GLOBAL_PARAMETER:
                raise RuntimeError('动态材质含材质层参数，不能按全局参数直接固化')
    values=[]
    M=unreal.MaterialEditingLibrary
    for kind in ('scalar','vector','texture'):
        for name in getattr(M,'get_'+kind+'_parameter_names')(material):
            value=getattr(material,'get_'+kind+'_parameter_value')(name)
            if kind=='texture' and value and not unreal.EditorAssetLibrary.does_asset_exist(object_path(value)):
                raise RuntimeError('动态材质使用了不可保存的临时纹理：'+str(name))
            values.append((kind,str(name),value))
    # Dynamic materials cannot edit static switches at runtime; inherit the persistent parent.
    tools=unreal.AssetToolsHelpers.get_asset_tools()
    package,name=tools.create_unique_asset_name('/Game/SceneMaterialSnapshots/MI_Scene_'+hashlib.sha1(key.encode('utf-8')).hexdigest()[:12],'')
    instance=tools.create_asset(name,package.rsplit('/',1)[0],unreal.MaterialInstanceConstant,unreal.MaterialInstanceConstantFactoryNew())
    if not instance:raise RuntimeError('无法创建动态材质的可保存实例')
    created.append(instance)
    M.set_material_instance_parent(instance,parent)
    for kind,name,value in values:
        getattr(M,'set_material_instance_'+kind+'_parameter_value')(instance,name,value)
    M.update_material_instance(instance)
    for kind,name,value in values:
        actual=getattr(M,'get_material_instance_'+kind+'_parameter_value')(instance,name)
        if not material_values_match(kind,actual,value):raise RuntimeError('动态材质参数固化校验失败：'+name)
    if not unreal.EditorAssetLibrary.save_loaded_asset(instance,only_if_is_dirty=False):raise RuntimeError('动态材质固化实例保存失败')
    cache[key]=instance
    return instance


def save_scene_material_parameters(materials):
    assets={};pending=list(materials)
    while pending:
        material=pending.pop()
        if material is None:continue
        key=object_path(material)
        if key in assets or key.startswith(('/Engine/','/Temp/')):continue
        if isinstance(material,unreal.MaterialInstanceDynamic):continue
        if not unreal.EditorAssetLibrary.does_asset_exist(key):continue
        assets[key]=material
        if isinstance(material,unreal.MaterialInstanceConstant):pending.append(material.get_editor_property('parent'))
    items=list(assets.values())
    for offset in range(0,len(items),128):
        if not unreal.EditorAssetLibrary.save_loaded_assets(items[offset:offset+128],only_if_is_dirty=True):
            raise RuntimeError('关联材质参数未能全部保存，请检查输出日志并手动保存材质')
    return len(items)


def scene_override_protections(plan,resolved_signature):
    protections=[]
    for source in plan['sources']:
        component=source['component']
        before=list(component.get_editor_property('override_materials'))
        after=list(before)
        originals=plan['variants'][source['signature']]['materials']
        for i,(old_ref,new_ref) in enumerate(zip(source['signature'],resolved_signature)):
            if old_ref!=new_ref and (i>=len(before) or before[i] is None):
                while len(after)<=i:after.append(None)
                after[i]=originals[i]
        if [object_path(m) for m in after]!=[object_path(m) for m in before]:
            protections.append({'component':component,'before':before,'after':after})
    return protections


def write_mesh_materials(mesh, original_slots, materials):
    slots=[slot.copy() for slot in original_slots]
    for slot,material in zip(slots,materials):slot.set_editor_property('material_interface',material)
    # One PostEditChange for the whole asset, instead of one per material slot.
    mesh.set_editor_property('static_materials',slots)


def synchronize(actors=None,scope='level',force=True,save_materials=True):
    started=time.perf_counter()
    actors=scope_actors(scope) if actors is None else list(actors)
    if not actors:raise RuntimeError('当前范围没有物体；请加载关卡或选择模型')
    plans,skipped,unchanged,total=build_plan(actors,force=force)
    if not total and not skipped:raise RuntimeError('当前范围没有可同步的静态网格模型')
    directory=Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))/'SceneMaterialSync'
    directory.mkdir(parents=True,exist_ok=True)
    report={'version':2,'direction':'scene_to_static_mesh_asset','scope':scope,'actor_count':len(actors),
        'force':force,'save_materials':save_materials,'protected_scene_components':0,'material_assets_submitted':0,'dynamic_snapshots':[],'warnings':[],'updated_meshes':0,'updated_slots':0,'unchanged_meshes':unchanged,'scanned_meshes':total,
        'skipped':skipped,'assets':[],'status':'prepared','bulk_asset_writes':0,
        'scan_stats':dict(build_plan.last_stats),
        'report_path':str(directory/(datetime.datetime.now().strftime('%Y%m%d_%H%M%S_')+secrets.token_hex(3)+'.json'))}
    for p in plans:
        report['assets'].append({'mesh':object_path(p['mesh']),'status':'pending','source_count':len(p['sources']),
            'chosen_source':p['chosen_source'],'variant_count':p['variant_count'],'sources':[s['label'] for s in p['sources'][:16]],'slots':[{'index':i,'slot_name':p['slot_names'][i],
             'before':p['original_signature'][i],'after':p['desired_signature'][i]} for i in p['changes']]})
    # Full write-ahead plan: even a crash during a later asset has all old/new refs recorded.
    for p in plans:
        if p['variant_count']>1:report['warnings'].append({'object':object_path(p['mesh']),'reason':'强制采用：'+p['chosen_source']+'；此网格存在 '+str(p['variant_count'])+' 套场景材质，其他物体的覆盖保留。'})
    baked_cache={};created=[];parameter_materials=[material for p in plans for variant in p['variants'].values() for material in variant['materials']]
    persist_report(report)
    with unreal.ScopedEditorTransaction('Sync scene materials to mesh assets (bulk)'):
        for index,(p,item) in enumerate(zip(plans,report['assets'])):
            attempted=False;protections=[];mesh=p['mesh']
            try:
                current=list(mesh.get_editor_property('static_materials'))
                if len(current)!=len(p['original']) or tuple(object_path(s.material_interface) for s in current)!=p['original_signature'] or [str(s.material_slot_name) for s in current]!=p['slot_names']:
                    raise RuntimeError('模型资产读取后已发生变化，跳过以免覆盖后续修改')
                for source in p['sources']:
                    component=source['component']
                    if object_path(component.get_editor_property('static_mesh'))!=object_path(mesh):raise RuntimeError('场景物体的模型引用已变化')
                    if tuple(object_path(m) for m in effective_materials(component,p['original']))!=source['signature']:
                        raise RuntimeError('场景材质读取后已变化，跳过以免使用过期数据')
                resolved=[persistent_scene_material(material,baked_cache,created) for material in p['desired']]
                resolved_signature=tuple(object_path(material) for material in resolved)
                for slot in item['slots']:slot['after']=resolved_signature[slot['index']]
                protections=scene_override_protections(p,resolved_signature)
                item['protected_components']=[{'component':object_path(v['component']),'before':[object_path(m) for m in v['before']],'after':[object_path(m) for m in v['after']]} for v in protections]
                if created or protections:
                    report['dynamic_snapshots']=[object_path(instance) for instance in created]
                    persist_report(report)
                item['status']='writing';mesh.modify();attempted=True
                for protection in protections:
                    protection['component'].modify()
                    protection['component'].set_editor_property('override_materials',protection['after'])
                write_mesh_materials(mesh,p['original_slots'],resolved);report['bulk_asset_writes']+=1
                updated=list(mesh.get_editor_property('static_materials'))
                if len(updated)!=len(p['original']) or tuple(object_path(s.material_interface) for s in updated)!=resolved_signature or [str(s.material_slot_name) for s in updated]!=p['slot_names']:
                    raise RuntimeError('模型材质写入后回读不一致')
                for source in p['sources']:
                    if tuple(object_path(m) for m in effective_materials(source['component'],resolved))!=source['signature']:
                        raise RuntimeError('场景材质保护校验失败：'+source['label'])
                report['protected_scene_components']+=len(protections)
                parameter_materials.extend(resolved)
                item['status']='done_unsaved';report['updated_meshes']+=1;report['updated_slots']+=len(p['changes'])
            except Exception as exc:
                rollback_error=None
                if attempted:
                    try:
                        mesh.set_editor_property('static_materials',p['original_slots'])
                        for protection in protections:
                            protection['component'].set_editor_property('override_materials',protection['before'])
                        restored=list(mesh.get_editor_property('static_materials'))
                        if tuple(object_path(s.material_interface) for s in restored)!=p['original_signature'] or [str(s.material_slot_name) for s in restored]!=p['slot_names']:
                            raise RuntimeError('恢复后的资产与原始快照不同')
                    except Exception as rollback:rollback_error=str(rollback)
                item['status']='rollback_failed' if rollback_error else 'failed_restored' if attempted else 'skipped_stale'
                item['error']=str(exc)
                if rollback_error:item['rollback_error']=rollback_error
                report['skipped'].append({'object':object_path(mesh),'reason':str(exc)+('；恢复失败：'+rollback_error if rollback_error else '')})
                unreal.log_error(object_path(mesh)+'：'+str(exc))
            if (index+1)%16==0:persist_report(report)
    report['dynamic_snapshots']=[object_path(instance) for instance in created]
    if save_materials:
        try:report['material_assets_submitted']=save_scene_material_parameters(parameter_materials)
        except Exception as exc:report['skipped'].append({'object':'材质参数保存','reason':str(exc)})
    report['status']='completed_with_issues' if report['skipped'] else 'completed_unsaved'
    report['elapsed_seconds']=round(time.perf_counter()-started,3)
    persist_report(report)
    return report


def main():
    if getattr(builtins,'_scene_material_sync_running',False):return
    builtins._scene_material_sync_running=True
    try:
        report=synchronize(scope='level')
        unreal.EditorDialog.show_message('场景 → 模型资产','已同步 {} 个资产、{} 个材质槽，耗时 {} 秒。\n跳过 {} 项。\n资产尚未保存。\n报告：{}'.format(report['updated_meshes'],report['updated_slots'],report['elapsed_seconds'],len(report['skipped']),report['report_path']),unreal.AppMsgType.OK)
    finally:builtins._scene_material_sync_running=False



import queue
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

class SyncUI:
    def __init__(self):
        self.html = INTERFACE.encode("utf-8")
        self.token = secrets.token_urlsafe(32)
        self.requests = queue.Queue()
        self.jobs = {}
        self.lock = threading.Lock()
        self.active = None
        self.plan = None
        self.last_manifest = None
        self.callback = None
        self.server = None
        self.in_tick = False

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def send(self, code, data, content_type="application/json; charset=utf-8"):
                if not isinstance(data, bytes):
                    data = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(data)

            def authenticated(self):
                return secrets.compare_digest(self.headers.get("X-Tool-Token", ""), owner.token)

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                if url.path == "/":
                    self.send(200, owner.html, "text/html; charset=utf-8")
                elif url.path.startswith("/job/") and self.authenticated():
                    with owner.lock:
                        job = dict(owner.jobs.get(url.path[5:], {"state": "error", "error": "任务不存在"}))
                    self.send(200, job)
                else:
                    self.send(403, {"error": "Forbidden"})

            def do_POST(self):
                expected = "http://127.0.0.1:" + str(owner.server.server_port)
                if not self.authenticated() or self.headers.get("Origin", expected) != expected:
                    self.send(403, {"error": "Forbidden"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length > 8_000_000:
                        raise ValueError("请求过大")
                    payload = json.loads(self.rfile.read(length))
                    action = self.path.removeprefix("/api/")
                    if action not in ("preview", "sync", "info"):
                        raise ValueError("未知操作")
                    job_id = secrets.token_hex(8)
                    with owner.lock:
                        owner.jobs[job_id] = {"state": "queued"}
                    owner.requests.put((job_id, action, payload))
                    self.send(202, {"job": job_id})
                except Exception as exc:
                    self.send(400, {"error": str(exc)})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.callback = unreal.register_slate_post_tick_callback(self.tick)
        url = "http://127.0.0.1:{}/#{}".format(self.server.server_port, self.token)
        webbrowser.open(url)
        unreal.log("场景材质同步界面已启动：" + url)

    def stop(self):
        if self.callback is not None:
            unreal.unregister_slate_post_tick_callback(self.callback)
            self.callback = None
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None

    def status(self, job_id, **fields):
        with self.lock:
            self.jobs[job_id].update(fields)

    def tick(self, delta):
        # UE may pump Slate again while SaveAsset / modal dialogs are active.
        # Keep the generator exclusively owned until this invocation returns.
        if self.in_tick:
            return
        self.in_tick = True
        try:
            self.advance(delta)
        finally:
            self.in_tick = False

    def advance(self, delta):
        if self.active is None:
            try:
                job_id, action, data = self.requests.get_nowait()
            except queue.Empty:
                return
            self.active = (job_id, self.dispatch(action, data))
            self.status(job_id, state="running")
        job_id, operation = self.active
        try:
            message = next(operation)
            self.status(job_id, message=message)
        except StopIteration as result:
            self.status(job_id, state="done", result=result.value)
            self.active = None
        except Exception as exc:
            unreal.log_error(traceback.format_exc())
            self.status(job_id, state="error", error=str(exc))
            self.active = None

    def dispatch(self, action, data):
        if action == 'info':
            return {'test': getattr(builtins, '_scene_sync_force_native_test', None)}
        scope=data.get('scope','level')
        if action == 'sync':
            yield '正在扫描世界大纲，并以场景当前材质为准批量写回资产…'
            return synchronize(scope=scope,force=True,save_materials=data.get('save_materials',True))
        if action == 'preview':
            actors=scope_actors(scope)
            if not actors:raise RuntimeError('当前范围没有物体，请加载关卡或选择模型')
            started=time.perf_counter()
            plans,skipped,unchanged,total=build_plan(actors,force=force)
            assets=[{'mesh':object_path(p['mesh']),'chosen_source':p['chosen_source'],'variant_count':p['variant_count'],'slots':[{'index':i,'slot_name':p['slot_names'][i],
                'before':p['original_signature'][i],'after':p['desired_signature'][i]} for i in p['changes']]} for p in plans]
            return {'actor_count':len(actors),'scanned_meshes':total,'pending_meshes':len(plans),
                'changed_slots':sum(len(p['changes']) for p in plans),'force':True,'unchanged_meshes':unchanged,
                'skipped':skipped,'assets':assets,'elapsed_seconds':round(time.perf_counter()-started,3)}
        raise RuntimeError('未知操作')


def launch():
    old=getattr(builtins,'_scene_material_sync_ui',None)
    if old:old.stop()
    tool=SyncUI();builtins._scene_material_sync_ui=tool;tool.start();return tool


