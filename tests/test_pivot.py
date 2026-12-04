import contextlib
import json
from pathlib import Path
import runpy
import sys
import types
import unittest

class V:
    def __init__(self,x=0,y=0,z=0):self.x,self.y,self.z=x,y,z
class Transform:
    def equals(self,other,tolerance=0):return self is other
class Actor:
    def __init__(self,label):
        self.label=label;self.offset=V(3,5,7);self.children=[];self.transform=Transform()
        self.static_mesh_component=types.SimpleNamespace(static_mesh=object());self.fail=False
    def get_path_name(self):return self.label
    def get_actor_label(self):return self.label
    def get_actor_transform(self):return self.transform
    def get_actor_scale3d(self):return V(1,1,1)
    def get_actor_bounds(self,*args):return V(100,200,300),V(10,20,30)
    def get_attached_actors(self):return self.children
    def modify(self):pass
    def get_editor_property(self,key):return types.SimpleNamespace(to_string=lambda:self.label) if key=='actor_guid' else self.offset
    def set_editor_property(self,key,value):
        if self.fail and value.z in (270,330):raise RuntimeError('Injected failure')
        self.offset=value
class PivotTests(unittest.TestCase):
    def setUp(self):
        self.selection=[];self.metadata={};self.playing=False
        fake=types.ModuleType('unreal');fake.Vector=V;fake.StaticMeshActor=Actor
        fake.EditorActorSubsystem=object();fake.LevelEditorSubsystem=object()
        sub=types.SimpleNamespace(get_selected_level_actors=lambda:list(self.selection),set_selected_level_actors=lambda actors:None)
        fake.get_editor_subsystem=lambda kind:sub if kind is fake.EditorActorSubsystem else types.SimpleNamespace(is_in_play_in_editor=lambda:self.playing)
        fake.MathLibrary=types.SimpleNamespace(inverse_transform_location=lambda transform,point:point)
        fake.EditorAssetLibrary=types.SimpleNamespace(get_metadata_tag=lambda a,k:self.metadata.get((a.label,k),''),set_metadata_tag=lambda a,k,v:self.metadata.__setitem__((a.label,k),v))
        fake.ScopedEditorTransaction=lambda title:contextlib.nullcontext()
        fake.EditorLevelLibrary=types.SimpleNamespace(editor_invalidate_viewports=lambda:None)
        previous=sys.modules.get('unreal');sys.modules['unreal']=fake
        self.addCleanup(lambda:sys.modules.pop('unreal',None) if previous is None else sys.modules.__setitem__('unreal',previous))
        self.module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
        self.tool=self.module['PivotTool']()
    def finish(self,action,data=None):
        operation=self.tool.dispatch(action,data or {})
        while True:
            try:next(operation)
            except StopIteration as done:return done.value
    def test_preview_is_read_only(self):
        a=Actor('A');self.selection=[a]
        self.assertEqual(self.finish('preview')['to_change'],1);self.assertFalse(self.metadata)
        self.assertEqual(a.offset.z,7)
    def test_top_bottom_restore_only_offsets_and_first_baseline(self):
        a=Actor('A');self.selection=[a];mesh=a.static_mesh_component.static_mesh;transform=a.transform
        for position,z in [('bottom',270),('top',330)]:
            self.assertEqual(self.finish('apply',{'position':position})['changed'],1);self.assertEqual(a.offset.z,z)
            self.assertEqual(self.module['read_initial'](a),[3.,5.,7.]);self.assertIs(a.transform,transform)
            self.assertIs(a.static_mesh_component.static_mesh,mesh)
        self.assertEqual(self.finish('restore')['changed'],1);self.assertEqual(a.offset.z,7)
    def test_repeat_target_and_deduplicated_children(self):
        a,b=Actor('A'),Actor('B');a.children=[b];self.selection=[a,b]
        self.assertEqual(self.finish('apply',{'include_children':True})['changed'],2)
        self.assertEqual(self.finish('apply',{'include_children':True})['changed'],0)
    def test_failed_actor_restores_offset_and_record_and_continues(self):
        a,b=Actor('A'),Actor('B');a.fail=True;self.selection=[a,b]
        result=self.finish('apply');self.assertEqual(result['changed'],1);self.assertEqual(len(result['failed']),1)
        self.assertEqual(a.offset.z,7);self.assertIsNone(self.module['read_initial'](a))
    def test_no_legacy_asset_mode_or_invalid_options(self):
        self.selection=[Actor('A')]
        for data in [{'scope':'assets'},{'position':'middle'},{'include_children':'yes'}]:
            with self.assertRaises(RuntimeError):self.finish('apply',data)
        self.assertFalse(self.metadata)
    def test_play_and_stale_selection_rejected(self):
        self.selection=[Actor('A')];self.playing=True
        with self.assertRaises(RuntimeError):self.finish('apply')
        self.playing=False;operation=self.tool.dispatch('apply',{});next(operation);self.selection=[]
        with self.assertRaises(RuntimeError):next(operation)
        self.assertFalse(self.metadata)
    def test_corrupt_metadata_rejected_and_duplicate_guid_ignored(self):
        a=Actor('A');tag=self.module['INITIAL_TAG'];self.metadata[('A',tag)]='{broken'
        with self.assertRaises(RuntimeError):self.module['read_initial'](a)
        self.metadata[('A',tag)]=json.dumps({'schema':1,'guid':'Other','offset':[1,2,3]})
        self.assertIsNone(self.module['read_initial'](a))
        self.metadata[('A',tag)]=json.dumps({'schema':1,'guid':'A','offset':[float('nan'),2,3]})
        with self.assertRaises(RuntimeError):self.module['read_initial'](a)
    def test_restore_does_not_accept_legacy_or_missing_record(self):
        self.selection=[Actor('A')]
        with self.assertRaisesRegex(RuntimeError,'初始记录'):self.finish('restore')
