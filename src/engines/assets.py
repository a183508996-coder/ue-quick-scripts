import builtins
import datetime
import difflib
import json
import os
import queue
import re
import secrets
import threading
import time
import traceback
import unicodedata
import urllib.parse
import webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unreal


def objpath(obj):
    return obj.get_path_name() if obj else ''


def normalize_name(name):
    name=unicodedata.normalize('NFKC',str(name)).casefold().strip()
    if name in ('','none'):return ''
    name=re.sub(r'^(?:mi_|m_)','',name)
    # Datasmith instance identifiers are not part of the original slot identity.
    name=re.sub(r'_((?=[0-9a-f]*[a-f])[0-9a-f]{8,32})$','',name)
    return re.sub(r'[^\w]+','_',name).strip('_')


def slot_record(slot,index):
    name=str(slot.material_slot_name)
    try:imported=str(slot.get_editor_property('imported_material_slot_name'))
    except Exception:imported=''
    aliases={normalize_name(value) for value in (name,imported)}-{''}
    return {'index':index,'name':name,'imported':imported,'aliases':sorted(aliases),
            'material':objpath(slot.material_interface)}


def records(mesh):
    return [slot_record(slot,i) for i,slot in enumerate(mesh.get_editor_property('static_materials'))]


def name_score(a,b):
    # Different material IDs must not match merely because the common SKP prefix is long.
    na=re.findall(r'\d+',a);nb=re.findall(r'\d+',b)
    if na!=nb:return 0.0
    if min(len(a),len(b))<5:return 0.0
    return difflib.SequenceMatcher(None,a,b,autojunk=False).ratio()


def match_slots(source,target):
    rows=[]
    for dest in target:
        exact=[s for s in source if set(s['aliases']) & set(dest['aliases'])]
        best=None;reason='没有可靠的名称匹配';confidence=0;candidate=[]
        if exact:
            candidate=[s['index'] for s in exact];confidence=1
            if len({s['material'] for s in exact})==1:
                best=exact[0]['index'];reason='槽位名称一致（已忽略 MI 前缀和哈希）'
            else:reason='重名槽位对应不同材质，需指定来源'
        else:
            scores=sorted([(max((name_score(a,b) for a in s['aliases'] for b in dest['aliases']),default=0),s['index']) for s in source],reverse=True)
            if scores and scores[0][0]>0:
                confidence=scores[0][0]
                candidate=[i for score,i in scores[:5] if score>=max(.65,confidence-.08)]
                if confidence>=.90 and (len(scores)==1 or confidence-scores[1][0]>=.08):
                    best=scores[0][1];reason='名称近似且数字编号一致'
                else:reason='名称相似度不足或候选接近，保留待确认'
        rows.append({'target':dest['index'],'target_name':dest['name'],'before':dest['material'],
                     'source':best,'reason':reason,'confidence':round(confidence,3),'candidates':candidate})
    return rows


def load_mesh(path):
    path=str(path).strip()
    if not path:raise RuntimeError('请选择来源和目标模型资产')
    mesh=unreal.load_asset(path)
    if not isinstance(mesh,unreal.StaticMesh):raise RuntimeError('不是静态网格资产：'+path)
    return mesh


def preview(source_path,target_path):
    source=load_mesh(source_path);target=load_mesh(target_path)
    if objpath(source)==objpath(target):raise RuntimeError('来源和目标不能是同一个资产')
    sr=records(source);tr=records(target)
    if not sr or not tr:raise RuntimeError('来源或目标没有材质槽')
    rows=match_slots(sr,tr)
    return {'source_obj':source,'target_obj':target,'source_path':objpath(source),'target_path':objpath(target),
            'source_slots':sr,'target_slots':tr,'rows':rows,'token':secrets.token_hex(12)}


def public_plan(plan):
    return {key:value for key,value in plan.items() if key not in ('source_obj','target_obj')}


def journal(report):
    path=Path(report['report_path']);tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    for attempt in range(6):
        try:
            os.replace(str(tmp),str(path))
            return
        except OSError as exc:
            if getattr(exc,'winerror',None) not in (5,32,33) or attempt==5:raise
            time.sleep(.01*(2**attempt))


def apply_plan(plan,choices,force=True):
    started=time.perf_counter();source=plan['source_obj'];target=plan['target_obj']
    if records(source)!=plan['source_slots'] or records(target)!=plan['target_slots']:
        raise RuntimeError('预览后资产的槽位或材质发生变化，请重新匹配')
    original=list(target.get_editor_property('static_materials'))
    source_slots=list(source.get_editor_property('static_materials'))
    desired=[slot.copy() for slot in original];changes=[];skipped=[]
    for row in plan['rows']:
        i=row['target'];choice=choices.get(str(i),row['source'])
        if choice is None or choice=='keep':skipped.append(i);continue
        if isinstance(choice,bool):raise RuntimeError('无效来源槽位')
        try:j=int(choice)
        except (ValueError,TypeError):raise RuntimeError('无效来源槽位')
        if j<0 or j>=len(source_slots):raise RuntimeError('来源槽位越界')
        mat=source_slots[j].material_interface
        if mat and (isinstance(mat,unreal.MaterialInstanceDynamic) or not unreal.EditorAssetLibrary.does_asset_exist(objpath(mat))):
            raise RuntimeError('来源不是可保存的材质资产：'+objpath(mat))
        if force or objpath(mat)!=objpath(original[i].material_interface):
            desired[i].set_editor_property('material_interface',mat)
            changes.append({'target_index':i,'target_slot':row['target_name'],'source_index':j,
                            'before':objpath(original[i].material_interface),'after':objpath(mat),'same_reference':objpath(mat)==objpath(original[i].material_interface)})
    directory=Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()))/'AssetMaterialSlotSync'
    directory.mkdir(parents=True,exist_ok=True)
    report={'source':objpath(source),'target':objpath(target),'changes':changes,'kept_slots':skipped,
            'updated_slots':0,'status':'prepared','report_path':str(directory/(datetime.datetime.now().strftime('%Y%m%d_%H%M%S_')+secrets.token_hex(3)+'.json'))}
    journal(report)
    if changes:
        with unreal.ScopedEditorTransaction('Match materials between mesh assets'):
            target.modify()
            try:
                target.set_editor_property('static_materials',desired)
                expected=[dict(slot) for slot in plan['target_slots']]
                for change in changes:expected[change['target_index']]['material']=change['after']
                if records(target)!=expected:raise RuntimeError('写入后回读不一致')
                if records(source)!=plan['source_slots']:raise RuntimeError('来源资产发生意外变化')
            except Exception as exc:
                try:
                    target.set_editor_property('static_materials',original)
                    if records(target)!=plan['target_slots']:raise RuntimeError('恢复校验失败')
                    report['status']='failed_restored'
                except Exception as rollback:
                    report['status']='rollback_failed';report['rollback_error']=str(rollback)
                report['error']=str(exc);journal(report)
                raise RuntimeError('同步失败：'+str(exc)+'；恢复状态：'+report['status'])
    report.update(updated_slots=len(changes),status='completed_unsaved',elapsed_seconds=round(time.perf_counter()-started,3))
    journal(report)
    return report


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
                    if action not in ("preview", "sync", "info", "select_source", "select_target"):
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
        unreal.log("双资产材质匹配界面已启动：" + url)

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

    def dispatch(self,action,data):
        yield '正在读取 UE 资产…'
        if action=='info':return {}
        if action in ('select_source','select_target'):
            selected=[obj for obj in unreal.EditorUtilityLibrary.get_selected_assets() if isinstance(obj,unreal.StaticMesh)]
            if len(selected)!=1:raise RuntimeError('请在内容浏览器中只选中一个静态网格资产，再点读取')
            return {'path':objpath(selected[0])}
        if action=='preview':
            self.plan=preview(data.get('source',''),data.get('target',''))
            return public_plan(self.plan)
        if action=='sync':
            if data.get('token'):
                if not self.plan or data['token']!=self.plan['token']:raise RuntimeError('预览已失效，请重新预览')
            else:
                self.plan=preview(data.get('source',''),data.get('target',''))
            result=apply_plan(self.plan,data.get('choices',{}));self.plan=None;return result
        raise RuntimeError('未知操作')


def launch():
    old=getattr(builtins,'_asset_material_slot_force_ui',None)
    if old:old.stop()
    tool=SyncUI();builtins._asset_material_slot_force_ui=tool;tool.start();return tool

