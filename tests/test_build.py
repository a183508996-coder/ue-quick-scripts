import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('suite_builder',ROOT/'scripts/build.py')
builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)


class BuildTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name);shutil.copytree(ROOT/'src',self.root/'src')
        old=builder.ROOT;builder.ROOT=self.root;self.addCleanup(setattr,builder,'ROOT',old)
        self.config=self.root/'src/tools.json'
        self.specs=json.loads(self.config.read_text(encoding='utf-8'))
    def save(self):self.config.write_text(json.dumps(self.specs),encoding='utf-8')
    def test_deterministic_build(self):self.assertEqual(builder.build_source(),builder.build_source())
    def test_fourth_tool_needs_only_registration_and_files(self):
        self.specs.append({'id':'fourth','title':'第四个功能','description':'扩展测试','engine':'engines/fourth.py','interface':'ui/fourth.html','entry_class':'Fourth','actions':['info']});self.save()
        (self.root/'src/engines/fourth.py').write_text('class Fourth:\n    pass\n',encoding='utf-8')
        (self.root/'src/ui/fourth.html').write_text("<script>fetch('/api/'+action)</script>",encoding='utf-8')
        output=builder.build_source()
        self.assertIn('/api/fourth/',output);self.assertIn('Fourth',output);self.assertIn('第四个功能',output)
    def test_duplicate_ids_rejected(self):
        self.specs.append(self.specs[0]);self.save()
        with self.assertRaisesRegex(ValueError,'duplicate'):builder.build_source()
    def test_path_escape_rejected(self):
        self.specs[0]['engine']='../README.md';self.save()
        with self.assertRaisesRegex(ValueError,'escapes'):builder.build_source()
    def test_missing_entry_class_rejected(self):
        self.specs[0]['entry_class']='Missing';self.save()
        with self.assertRaisesRegex(ValueError,'entry class'):builder.build_source()


if __name__=='__main__':unittest.main()
