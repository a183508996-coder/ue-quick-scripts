import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

class Tests(unittest.TestCase):
    def test_all_engines_retry_transient_windows_report_locks(self):
        fake=types.ModuleType('unreal');fake.MaterialEditingLibrary=types.SimpleNamespace();fake.EditorAssetLibrary=types.SimpleNamespace()
        previous=sys.modules.get('unreal');sys.modules['unreal']=fake
        try:
            for engine in ['pbr','scene','assets']:
                with self.subTest(engine=engine),tempfile.TemporaryDirectory() as directory:
                    spec=importlib.util.spec_from_file_location('io_test_'+engine,Path(__file__).resolve().parents[1]/('src/engines/'+engine+'.py'))
                    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                    target=Path(directory)/'report.json';target.write_text('{}',encoding='utf8')
                    report={('manifest' if engine=='pbr' else 'report_path'):str(target),'status':'complete'}
                    operation=(lambda:module.Tool.persist(None,report)) if engine=='pbr' else (lambda:module.persist_report(report)) if engine=='scene' else (lambda:module.journal(report))
                    real_replace=module.os.replace;calls=[]
                    def transient(source,destination):
                        calls.append(1)
                        if len(calls)<3:
                            error=PermissionError('temporary sharing violation');error.winerror=32;raise error
                        return real_replace(source,destination)
                    with patch.object(module.os,'replace',side_effect=transient),patch.object(module.time,'sleep'):
                        operation()
                    self.assertEqual(len(calls),3)
                    self.assertEqual(json.loads(target.read_text(encoding='utf8'))['status'],'complete')
                    error=PermissionError('permanent access denied');error.winerror=5
                    with patch.object(module.os,'replace',side_effect=error) as mocked,patch.object(module.time,'sleep'):
                        with self.assertRaises(PermissionError):operation()
                        self.assertEqual(mocked.call_count,6)
        finally:
            if previous is None:sys.modules.pop('unreal',None)
            else:sys.modules['unreal']=previous
