import json
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import patch

class V:
    def __init__(self,x=0,y=0,z=0):self.x,self.y,self.z=x,y,z
class Mesh:
    def get_path_name(self):return '/Game/Mesh.Mesh'
    def get_editor_property(self,key):return [object()]
class Actor:
    def __init__(self,name):self.name=name;self.children=[]
    def get_path_name(self):return self.name
    def get_attached_actors(self):return self.children
class PivotTests(unittest.TestCase):
    def setUp(self):
        self.raw='';fake=types.ModuleType('unreal');fake.Vector=V
        fake.EditorAssetLibrary=types.SimpleNamespace(get_metadata_tag=lambda *args:self.raw)
        old=sys.modules.get('unreal');sys.modules['unreal']=fake
        self.addCleanup(lambda:sys.modules.pop('unreal',None) if old is None else sys.modules.__setitem__('unreal',old))
        self.module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
        self.mesh=Mesh()
    def record(self):return {'schema':1,'target':self.mesh.get_path_name(),'delta':[-1000.,-2000.,-450.],'expected':{},'pivots':{'actor':[3.,5.,7.]}}
    def test_metadata_roundtrip_for_inverse_translation_without_mesh_backup(self):
        state=self.record();self.raw=json.dumps(state)
        self.assertEqual(self.module['read_state'](self.mesh),state)
        self.assertNotIn('backup',self.module['read_state'](self.mesh))
    def test_corruption_and_renamed_identity_rejected(self):
        for change in [{'target':'/Game/Other.Other'},{'delta':[float('nan'),0,0]},{'pivots':{'actor':[0,0]}},{'expected':[]}]:
            record=self.record();record.update(change);self.raw=json.dumps(record)
            with self.assertRaisesRegex(RuntimeError,'记录无效'):self.module['read_state'](self.mesh)
    def test_signature_detects_geometry_or_slot_changes(self):
        check=self.module['signatures_match'];a={'points':[[0.,1.,2.]],'slots':['A','B']}
        self.assertTrue(check(a,{'points':[[.001,1.,2.]],'slots':['A','B']}))
        self.assertFalse(check(a,{'points':[[1.,1.,2.]],'slots':['A','B']}))
        self.assertFalse(check(a,{'points':[[0.,1.,2.]],'slots':['B','A']}))
    def test_parent_child_selection_is_deduplicated(self):
        a,b=Actor('A'),Actor('B');a.children=[b]
        selected,actors=self.module['selected_actors'](types.SimpleNamespace(get_selected_level_actors=lambda:[a,b]),True)
        self.assertEqual(actors,[a,b]);self.assertEqual(selected,[a,b])
    def test_conflicting_shared_mesh_targets_refused_before_writing(self):
        method=self.module['plan_mesh'];backend=types.SimpleNamespace(mesh_validation_error=lambda mesh:'')
        with patch.dict(method.__globals__,asset_signature=lambda *args:{},asset_poses=lambda *args:[],local_shift=lambda b,a,p:V(a,0,0)):
            with self.assertRaisesRegex(RuntimeError,'不同原点'):method(backend,self.mesh,[1,2],'bottom',False,{})
    def test_restore_uses_recorded_total_delta(self):
        self.raw=json.dumps(self.record());method=self.module['plan_mesh']
        backend=types.SimpleNamespace(mesh_validation_error=lambda mesh:'')
        with patch.dict(method.__globals__,asset_signature=lambda *args:{},asset_poses=lambda *args:[]):
            result=method(backend,self.mesh,[],'top',True,{})
        self.assertEqual(self.module['xyz'](result['point']),[-1000.,-2000.,-450.])
    def test_legacy_asset_mode_and_invalid_position_rejected(self):
        tool=self.module['PivotTool']()
        for data in [{'scope':'assets'},{'position':'middle'},{'include_children':'yes'}]:
            with self.assertRaises(RuntimeError):next(tool.dispatch('apply',data))
