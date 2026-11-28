"""UE material toolbox runtime. Build with scripts/build.py; no external dependencies."""
import builtins
import inspect
import json
import queue
import secrets
import sys
import threading
import traceback
import types
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unreal

ENGINE_SOURCES = {}
TOOL_SPECS = []
INTERFACE = ""
ALLOWED_ACTIONS = {spec['id']+'/'+action for spec in TOOL_SPECS for action in spec['actions']}


def load_engines():
    children={}
    for spec in TOOL_SPECS:
        key=spec['id'];name='_ue_material_suite_'+key
        module=types.ModuleType(name)
        module.__file__=__file__
        sys.modules[name]=module
        exec(compile(ENGINE_SOURCES[key],'<UE_material_suite/'+key+'>','exec'),module.__dict__)
        children[key]=module.__dict__[spec['entry_class']]()
    return children


class MaterialSuite:
    def __init__(self):
        self.html=INTERFACE.encode('utf-8')
        self.children=load_engines()
        self.pages={key:child.html for key,child in self.children.items()}
        self.token=secrets.token_urlsafe(32)
        self.requests=queue.Queue()
        self.jobs={};self.lock=threading.Lock()
        self.active=None;self.pending=False;self.in_tick=False
        self.callback=None;self.server=None

    def start(self):
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,code,data,content_type='application/json; charset=utf-8'):
                if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type',content_type)
                self.send_header('Content-Length',str(len(data)))
                self.send_header('Cache-Control','no-store')
                self.send_header('X-Content-Type-Options','nosniff')
                self.end_headers();self.wfile.write(data)
            def authenticated(self):return secrets.compare_digest(self.headers.get('X-Tool-Token',''),owner.token)
            def do_GET(self):
                path=urllib.parse.urlsplit(self.path).path
                if path=='/':self.send(200,owner.html,'text/html; charset=utf-8');return
                parts=path.strip('/').split('/')
                if len(parts)==2 and parts[0]=='tool' and parts[1] in owner.pages:
                    self.send(200,owner.pages[parts[1]],'text/html; charset=utf-8');return
                if path.startswith('/job/') and self.authenticated():
                    with owner.lock:job=dict(owner.jobs.get(path[5:],{'state':'error','error':'任务已失效，请重新操作'}))
                    self.send(200,job);return
                self.send(403,{'error':'Forbidden'})
            def do_POST(self):
                expected='http://127.0.0.1:'+str(owner.server.server_port)
                if not self.authenticated() or self.headers.get('Origin',expected)!=expected:
                    self.send(403,{'error':'Forbidden'});return
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if length<0 or length>8_000_000:raise ValueError('请求长度无效')
                    payload=json.loads(self.rfile.read(length))
                    if not isinstance(payload,dict):raise ValueError('请求内容必须为对象')
                    action=self.path.removeprefix('/api/')
                    if not self.path.startswith('/api/') or action not in ALLOWED_ACTIONS:raise ValueError('未知操作')
                    with owner.lock:
                        if owner.pending:
                            blocked=True
                        else:
                            blocked=False;owner.pending=True;job_id=secrets.token_hex(8)
                            owner.jobs[job_id]={'state':'queued'}
                            owner.requests.put((job_id,action,payload))
                    if blocked:self.send(409,{'error':'另一个功能正在执行，请等待完成后再操作'});return
                    self.send(202,{'job':job_id})
                except (ValueError,TypeError) as exc:self.send(400,{'error':str(exc)})
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.server.daemon_threads=True
        threading.Thread(target=self.server.serve_forever,daemon=True).start()
        try:self.callback=unreal.register_slate_post_tick_callback(self.tick)
        except Exception:
            self.server.shutdown();self.server.server_close();self.server=None;raise
        url='http://127.0.0.1:{}/#{}'.format(self.server.server_port,self.token)
        webbrowser.open(url)
        unreal.log('UE 材质工具箱已启动：'+url)

    def stop(self):
        if self.active is not None:raise RuntimeError('工具正在执行，请等待完成后再重新运行脚本')
        if self.callback is not None:
            unreal.unregister_slate_post_tick_callback(self.callback);self.callback=None
        if self.server:
            self.server.shutdown();self.server.server_close();self.server=None

    def status(self,job_id,**fields):
        with self.lock:self.jobs[job_id].update(fields)

    def tick(self,delta):
        if self.in_tick:return
        self.in_tick=True
        try:self.advance(delta)
        finally:self.in_tick=False

    def advance(self,delta):
        if self.active is None:
            try:job_id,action,data=self.requests.get_nowait()
            except queue.Empty:return
            self.active=(job_id,self.dispatch(action,data));self.status(job_id,state='running')
        job_id,operation=self.active
        try:self.status(job_id,message=next(operation))
        except StopIteration as done:self.complete(job_id,state='done',result=done.value)
        except Exception as exc:
            unreal.log_error(traceback.format_exc());self.complete(job_id,state='error',error=str(exc))

    def complete(self,job_id,**fields):
        with self.lock:
            self.jobs[job_id].update(fields)
            self.active=None;self.pending=False
            completed=[key for key,value in self.jobs.items() if value['state'] in ('done','error')]
            for key in completed[:-128]:del self.jobs[key]

    def dispatch(self,action,data):
        if action not in ALLOWED_ACTIONS:raise RuntimeError('未知操作')
        key,operation=action.split('/',1)
        task=self.children[key].dispatch(operation,data)
        if not inspect.isgenerator(task):raise RuntimeError('功能模块 dispatch 必须返回生成器')
        return (yield from task)


def launch():
    old=getattr(builtins,'_ue_material_suite',None)
    if old:old.stop()
    for name in ('_datasmith_material_tool','_scene_material_sync_ui','_asset_material_slot_sync_ui','_asset_material_slot_force_ui'):
        previous=getattr(builtins,name,None)
        if previous:previous.stop();delattr(builtins,name)
    tool=MaterialSuite();builtins._ue_material_suite=tool;tool.start();return tool


if __name__=='__main__':launch()
