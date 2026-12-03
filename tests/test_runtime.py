import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
import urllib.error
import urllib.request

fake=types.ModuleType('unreal')
fake.MaterialEditingLibrary=types.SimpleNamespace();fake.EditorAssetLibrary=types.SimpleNamespace()
fake.log=lambda text:None;fake.log_error=lambda text:None
callbacks={}
def register(fn):callbacks[1]=fn;return 1
fake.register_slate_post_tick_callback=register
fake.unregister_slate_post_tick_callback=lambda key:callbacks.pop(key)
sys.modules['unreal']=fake
base=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('suite',base/'dist/UE材质工具箱.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Echo:
    def __init__(self,key,suite):self.key=key;self.suite=suite
    def dispatch(self,action,data):
        self.suite.tick(0) # Editor reentrancy must not advance the same generator.
        yield 'working'
        return {'engine':self.key,'operation':action,'data':data}

class Tests(unittest.TestCase):
    def setUp(self):
        self.suite=m.MaterialSuite();self.original_children=self.suite.children
        self.suite.children={key:Echo(key,self.suite) for key in self.suite.children}
        # start reads the prebuilt pages; does not need the mock children html.
        for key,child in self.suite.children.items():child.html=self.suite.pages[key]
        m.webbrowser.open=lambda url:True
        self.suite.start();self.addCleanup(self.suite.stop)
        self.root='http://127.0.0.1:'+str(self.suite.server.server_port)
    def request(self,path,body=None,token=None,origin=None):
        headers={'X-Tool-Token':token if token is not None else self.suite.token}
        if origin:headers['Origin']=origin
        request=urllib.request.Request(self.root+path,data=json.dumps(body or {}).encode() if body is not None else None,headers=headers)
        try:
            with urllib.request.urlopen(request,timeout=3) as response:return response.status,response.read().decode()
        except urllib.error.HTTPError as response:return response.code,response.read().decode()
    def test_single_listener_and_all_pages(self):
        self.assertEqual(len(callbacks),1)
        self.assertIn('role="tablist"',self.request('/')[1])
        for key in ('pbr','scene','assets','pivot'):
            status,html=self.request('/tool/'+key+'/')
            self.assertEqual(status,200);self.assertIn('/api/'+key+'/',html)
    def test_dispatch_namespaces_and_reentrancy(self):
        for key,action in [('pbr','auto'),('scene','sync'),('assets','sync'),('pivot','apply')]:
            status,raw=self.request('/api/'+key+'/'+action,{'marker':key})
            self.assertEqual(status,202);job=json.loads(raw)['job']
            self.suite.tick(0);self.suite.tick(0)
            result=json.loads(self.request('/job/'+job)[1])
            self.assertEqual(result['state'],'done');self.assertEqual(result['result']['engine'],key)
            self.assertEqual(result['result']['data']['marker'],key)
    def test_concurrent_task_rejected_not_misrouted(self):
        self.assertEqual(self.request('/api/pbr/auto',{})[0],202)
        self.assertEqual(self.request('/api/scene/sync',{})[0],409)
        self.assertEqual(self.request('/api/pivot/apply',{})[0],409)
        self.suite.tick(0)
        self.assertEqual(self.request('/api/assets/sync',{})[0],409)
        self.suite.tick(0)
        self.assertEqual(self.request('/api/scene/info',{})[0],202)
    def test_token_origin_and_invalid_action(self):
        self.assertEqual(self.request('/api/assets/sync',{},token='bad')[0],403)
        self.assertEqual(self.request('/api/assets/sync',{},origin='https://example.com')[0],403)
        self.assertEqual(self.request('/api/pbr/sync',{})[0],400)
        self.assertEqual(self.request('/job/anything',token='bad')[0],403)
    def test_active_operation_cannot_be_stopped_mid_write(self):
        self.request('/api/pbr/auto',{})
        self.suite.tick(0)
        with self.assertRaisesRegex(RuntimeError,'正在执行'):self.suite.stop()
        self.suite.tick(0)
        self.assertFalse(self.suite.pending)
    def test_failed_operation_releases_task_slot(self):
        def fail(action,data):
            yield 'begin'
            raise RuntimeError('injected failure')
        self.suite.children['pbr'].dispatch=fail
        _,raw=self.request('/api/pbr/auto',{});job=json.loads(raw)['job']
        self.suite.tick(0);self.suite.tick(0)
        self.assertEqual(json.loads(self.request('/job/'+job)[1])['state'],'error')
        self.assertFalse(self.suite.pending)
        self.assertEqual(self.request('/api/scene/info',{})[0],202)
    def test_engine_logic_identical_and_independent(self):
        originals={key:'engines/'+key+'.py' for key in ('pbr','scene','assets','pivot')}
        for key,path in originals.items():
            original=(base/'src'/path).read_text(encoding='utf-8')
            self.assertEqual(m.ENGINE_SOURCES[key].split('INTERFACE = ')[0].rstrip(),original.rstrip())
        self.assertEqual(len({id(child.dispatch.__globals__) for child in self.original_children.values()}),4)
        self.assertTrue(all(getattr(child,'server',None) is None and getattr(child,'callback',None) is None for child in self.original_children.values()))

if __name__=='__main__':unittest.main(verbosity=2)
