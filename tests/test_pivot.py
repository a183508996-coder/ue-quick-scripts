import runpy
import json
import sys
import types
from pathlib import Path
import unittest


class V:
    def __init__(self,x=0,y=0,z=0):self.x,self.y,self.z=x,y,z


class Mesh:
    def __init__(self,path):self.path=path
    def get_path_name(self):return self.path


class Actor:
    def __init__(self,label):
        self.label=label;self.location=V(100,200,300);self.offset=V(1,2,3)
        self.mesh=Mesh('/Game/'+label);self.children=[];self.initial=None
        self.static_mesh_component=types.SimpleNamespace(static_mesh=self.mesh,modify=lambda:None,set_static_mesh=self.set_mesh,
            get_relative_transform=lambda:self.location,set_relative_transform=self.set_actor_transform)
    def set_mesh(self,mesh):self.static_mesh_component.static_mesh=mesh;return True
    def get_attached_actors(self):return self.children
    def get_path_name(self):return self.label
    def get_actor_label(self):return self.label
    def get_actor_scale3d(self):return V(1,1,1)
    def get_actor_location(self):return self.location
    def get_actor_transform(self):return self.location
    def set_actor_transform(self,t,*args):self.location=t
    def get_editor_property(self,n):
        if n=='actor_guid':return types.SimpleNamespace(to_string=lambda:self.label)
        return self.offset
    def set_editor_property(self,n,v):self.offset=v
    def modify(self):pass


class PivotTests(unittest.TestCase):
    def setUp(self):
        self.selection=[];self.ended=0;self.copies=0;self.reject='';self.bad_actor=None
        fake=types.ModuleType('unreal');fake.StaticMeshActor=Actor;fake.Vector=V;fake.EditorActorSubsystem=object()
        self.sub=types.SimpleNamespace(get_selected_level_actors=lambda:list(self.selection),set_selected_level_actors=lambda a:setattr(self,'selection',list(a)))
        fake.get_editor_subsystem=lambda cls:self.sub
        fake.EditorLevelLibrary=types.SimpleNamespace(editor_invalidate_viewports=lambda:None)
        def duplicate(source,path):self.copies+=1;return Mesh(path)
        fake.EditorAssetLibrary=types.SimpleNamespace(duplicate_asset=duplicate,remove_metadata_tag=lambda *args:None)
        def capture(a):
            if a.initial is None:a.initial=(a.static_mesh_component.static_mesh,a.location,a.offset)
            return ''
        def apply(top):
            a=self.selection[0]
            if a is self.bad_actor:return 'Injected native failure'
            a.location=V(100,200,350 if top else 250);a.offset=V();return ''
        def restore(a):
            a.set_mesh(a.initial[0]);a.location=a.initial[1];a.offset=a.initial[2];return ''
        def end():self.ended+=1
        def rollback(a,mesh,pose,offset):a.set_mesh(mesh);a.location=pose;a.offset=offset;return ''
        self.native=types.SimpleNamespace(bridge_version=lambda:1,validation_error=lambda a:'',has_original=lambda a:a.initial is not None,
            target_point=lambda a,top:V(100,200,350 if top else 250),geometry_samples=lambda a:[V(1,2,3)],
            begin_batch=lambda:self.reject,end_batch=end,apply_selected_pivot=apply,capture_original=capture,restore_original=restore,restore_reference_state=rollback)
        self.fake=fake
        previous=sys.modules.get('unreal');sys.modules['unreal']=fake
        self.addCleanup(lambda:sys.modules.pop('unreal',None) if previous is None else sys.modules.__setitem__('unreal',previous))
        module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
        self.tool=module['PivotTool']()
        self.module=module;self.raw_metadata=''
        fake.EditorAssetLibrary.get_metadata_tag=lambda actor,tag:self.raw_metadata
        self.actual_api=module['geometry_api']
        self.tool.dispatch.__globals__['geometry_api']=lambda:self.native

    def finish(self,operation):
        while True:
            try:next(operation)
            except StopIteration as result:return result.value

    def test_preview_does_not_capture_or_duplicate(self):
        a=Actor('A');self.selection=[a]
        self.assertEqual(self.finish(self.tool.dispatch('preview',{}))['to_change'],1)
        self.assertIsNone(a.initial);self.assertEqual(self.copies,0)

    def test_top_bottom_restore_keeps_first_snapshot_and_selection(self):
        a=Actor('A');self.selection=[a];original=(a.mesh,a.location,a.offset)
        for position in ('bottom','top'):
            self.assertEqual(self.finish(self.tool.dispatch('apply',{'position':position}))['changed'],1)
            self.assertEqual(a.initial,original);self.assertEqual(self.selection,[a])
        self.assertEqual(self.finish(self.tool.dispatch('restore',{}))['changed'],1)
        self.assertIs(a.static_mesh_component.static_mesh,original[0]);self.assertIs(a.location,original[1])
        self.assertEqual(self.ended,2)

    def test_native_failure_rolls_back_one_actor_and_continues(self):
        a,b=Actor('A'),Actor('B');self.selection=[a,b];self.bad_actor=a
        result=self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(result['changed'],1);self.assertEqual(len(result['failed']),1)
        self.assertIs(a.static_mesh_component.static_mesh,a.mesh);self.assertEqual(a.location.z,300)
        self.assertEqual(b.location.z,250);self.assertEqual(self.selection,[a,b]);self.assertEqual(self.ended,1)

    def test_missing_builtin_api_and_preflight_reject_before_asset_change(self):
        self.selection=[Actor('A')];self.reject='Finish current tool'
        with self.assertRaisesRegex(RuntimeError,'Finish current tool'):self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(self.copies,0)
        self.tool.dispatch.__globals__['geometry_api']=self.actual_api
        with self.assertRaisesRegex(RuntimeError,'Geometry Script'):self.finish(self.tool.dispatch('apply',{}))

    def test_restore_without_snapshot_is_rejected(self):
        self.selection=[Actor('A')]
        with self.assertRaisesRegex(RuntimeError,'初始记录'):self.finish(self.tool.dispatch('restore',{}))

    def test_children_are_deduplicated(self):
        a,b=Actor('A'),Actor('B');a.children=[b];self.selection=[a,b]
        result=self.finish(self.tool.dispatch('apply',{'include_children':True}))
        self.assertEqual(result['eligible'],2);self.assertEqual(self.copies,2)

    def test_invalid_options_and_stale_selection_do_not_write(self):
        self.selection=[Actor('A')]
        for data in ({'position':'middle'},{'include_children':'yes'}):
            with self.assertRaises(RuntimeError):self.finish(self.tool.dispatch('apply',data))
        operation=self.tool.dispatch('apply',{});next(operation);self.selection=[]
        with self.assertRaisesRegex(RuntimeError,'选择已改变'):self.finish(operation)
        self.assertEqual(self.copies,0)

    def test_repeat_same_target_skips_mesh_copy(self):
        self.selection=[Actor('A')]
        self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(self.finish(self.tool.dispatch('apply',{}))['changed'],0)
        self.assertEqual(self.copies,1)

    def initial_record(self):
        return {'schema':1,'guid':'A','mesh':'/Game/A.A','world_location':[100,200,300],
                'relative_rotation':[17,23,7],'relative_scale':[1,1.5,2],'pivot_offset':[0,0,0],
                'parent':{'path':'','rotation':[0,0,0,1],'scale':[1,1,1]}}

    def test_initial_metadata_roundtrip_and_copied_actor_identity(self):
        record=self.initial_record();self.raw_metadata=json.dumps(record)
        self.assertEqual(self.module['read_original'](Actor('A')),record)
        self.assertIsNone(self.module['read_original'](Actor('B')))

    def test_corrupt_initial_metadata_is_not_silently_ignored(self):
        self.raw_metadata='{broken'
        with self.assertRaisesRegex(RuntimeError,'记录损坏'):self.module['read_original'](Actor('A'))

    def test_initial_metadata_rejects_nonfinite_transform(self):
        record=self.initial_record();record['world_location'][0]=float('nan');self.raw_metadata=json.dumps(record)
        with self.assertRaisesRegex(RuntimeError,'记录损坏'):self.module['read_original'](Actor('A'))

    def test_initial_metadata_rejects_incomplete_parent_state(self):
        record=self.initial_record();record['parent']={'path':''};self.raw_metadata=json.dumps(record)
        with self.assertRaisesRegex(RuntimeError,'记录损坏'):self.module['read_original'](Actor('A'))


    def test_asset_state_rejects_corruption_and_ignores_duplicate_identity(self):
        mesh=Mesh('/Game/A.A')
        record={'schema':1,'target':mesh.path,'backup':'/Game/_UEQuickTools/PivotAssetBackups/Initial_x/M.M',
                'offset':[0.,0.,50.],'expected':{},'pivots':{}}
        self.raw_metadata=json.dumps(record)
        self.assertEqual(self.module['asset_offset'](mesh),[0.,0.,50.])
        self.assertIsNone(self.module['read_asset_state'](Mesh('/Game/B.B')))
        for key,value in [('offset',[float('nan'),0,0]),('backup','/Engine/Cube'),('pivots',{'actor':[0,0]})]:
            broken=dict(record);broken[key]=value;self.raw_metadata=json.dumps(broken)
            with self.assertRaisesRegex(RuntimeError,'记录损坏'):self.module['read_asset_state'](mesh)

    def test_signature_check_detects_changed_geometry_and_slot_layout(self):
        check=self.module['signatures_match'];baseline={'points':[[0.,1.,2.]],'slots':['A','B'],'vertices':3}
        self.assertTrue(check(baseline,{'points':[[.001,1.,2.]],'slots':['A','B'],'vertices':3}))
        self.assertFalse(check(baseline,{'points':[[1.,1.,2.]],'slots':['A','B'],'vertices':3}))
        self.assertFalse(check(baseline,{'points':[[0.,1.,2.]],'slots':['B','A'],'vertices':3}))

    def test_unknown_scope_rejected_before_copy(self):
        with self.assertRaises(RuntimeError):self.finish(self.tool.dispatch('apply',{'scope':'invalid'}))
        self.assertEqual(self.copies,0)
