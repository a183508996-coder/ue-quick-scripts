import importlib.util
from pathlib import Path
import sys
import tempfile
import types
import unittest

fake=types.ModuleType('unreal');sys.modules['unreal']=fake
base=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('slot_sync',base/'src/engines/assets.py')
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);m.INTERFACE=""
class Obj:
    def __init__(self,name):self.name=name
    def get_path_name(self):return self.name
class Slot:
    def __init__(self,name,mat,imported='None'):self.material_slot_name=name;self.material_interface=mat;self.imported=imported
    def get_editor_property(self,key):assert key=='imported_material_slot_name';return self.imported
    def copy(self):return Slot(self.material_slot_name,self.material_interface,self.imported)
    def set_editor_property(self,key,value):setattr(self,key,value)
class Mesh(Obj):
    def __init__(self,name,slots):super().__init__(name);self.slots=slots;self.writes=0
    def get_editor_property(self,key):assert key=='static_materials';return self.slots
    def set_editor_property(self,key,value):assert key=='static_materials';self.slots=value;self.writes+=1
    def modify(self):pass
class Transaction:
    def __init__(self,*args):pass
    def __enter__(self):return self
    def __exit__(self,*args):pass
fake.StaticMesh=Mesh;fake.MaterialInstanceDynamic=type('MID',(Obj,),{})
fake.ScopedEditorTransaction=Transaction

class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        fake.Paths=types.SimpleNamespace(project_saved_dir=lambda:temp.name,convert_relative_path_to_full=lambda p:p)
        fake.EditorAssetLibrary=types.SimpleNamespace(does_asset_exist=lambda p:True)
        self.a=Obj('/Game/A');self.b=Obj('/Game/B');self.old=Obj('/Game/Old')
        self.src=Mesh('/Game/Source',[Slot('SKP_2_028',self.a),Slot('SKP_Mat_014',self.b)])
        self.dst=Mesh('/Game/Target',[Slot('MI_SKP_Mat_014_dce7557f',self.old),Slot('MI_SKP_2_028_7e799394',self.old),Slot('SKP_Added_999',self.old)])
        fake.load_asset=lambda p:{self.src.name:self.src,self.dst.name:self.dst}.get(p)
    def plan(self):return m.preview(self.src.name,self.dst.name)
    def test_reordered_extra_slot_and_single_bulk_write(self):
        before=m.records(self.src);names=[s.material_slot_name for s in self.dst.slots]
        report=m.apply_plan(self.plan(),{})
        self.assertEqual([s.material_interface for s in self.dst.slots],[self.b,self.a,self.old])
        self.assertEqual(report['updated_slots'],2);self.assertEqual(report['kept_slots'],[2])
        self.assertEqual(self.dst.writes,1);self.assertEqual(self.src.writes,0);self.assertEqual(m.records(self.src),before)
        self.assertEqual(names,[s.material_slot_name for s in self.dst.slots])
    def test_duplicate_different_material_is_not_guessed(self):
        self.src.slots=[Slot('SKP_JianE_Mtl_2022615111922',self.a),Slot('SKP_JianE_Mtl_2022615111922',self.b)]
        self.dst.slots=[Slot('MI_SKP_JianE_Mtl_2022615111922',self.old)]
        p=self.plan();self.assertIsNone(p['rows'][0]['source'])
        self.assertEqual(m.apply_plan(p,{'0':'1'})['updated_slots'],1)
        self.assertIs(self.dst.slots[0].material_interface,self.b)
    def test_duplicate_same_material_many_to_one_is_safe(self):
        self.src.slots=[Slot('SKP_Same',self.a),Slot('SKP_Same',self.a)]
        self.dst.slots=[Slot('SKP_Same',self.old)]*2
        self.assertEqual([r['source'] for r in self.plan()['rows']],[0,0])
    def test_different_numeric_ids_and_numeric_timestamp_are_preserved(self):
        self.assertEqual(m.normalize_name('MI_SKP_JianE_Mtl_2022615111922'),'skp_jiane_mtl_2022615111922')
        self.assertEqual(m.name_score('skp_21_004','skp_2_028'),0)
        self.assertEqual(m.name_score('skp_10000001','skp_10000002'),0)
    def test_fuzzy_same_id_with_minor_name_variation(self):
        self.src.slots=[Slot('SKP_LongPlasticMaterial_014',self.a)]
        self.dst.slots=[Slot('SKP_LongPlastikMaterial_014',self.old)]
        self.assertEqual(self.plan()['rows'][0]['source'],0)
    def test_stale_plan_does_not_write(self):
        p=self.plan();self.src.slots[0].material_interface=self.b
        with self.assertRaisesRegex(RuntimeError,'发生变化'):m.apply_plan(p,{})
        self.assertEqual(self.dst.writes,0)
    def test_readback_failure_restores_original(self):
        p=self.plan();original=self.dst.set_editor_property;calls=[]
        def broken(key,value):
            original(key,value);calls.append(1)
            if len(calls)==1:self.dst.slots[0].material_slot_name='Corrupt'
        self.dst.set_editor_property=broken
        with self.assertRaisesRegex(RuntimeError,'failed_restored'):m.apply_plan(p,{})
        self.assertEqual(m.records(self.dst),p['target_slots'])
    def test_700_slots(self):
        self.src.slots=[Slot('SKP_Part_'+str(i),self.a if i%2 else self.b) for i in range(700)]
        self.dst.slots=[Slot('MI_SKP_Part_'+str(i)+'_abcde123',self.old) for i in reversed(range(700))]
        report=m.apply_plan(self.plan(),{})
        self.assertEqual(report['updated_slots'],700);self.assertEqual(self.dst.writes,1)
    def test_same_asset_rejected(self):
        with self.assertRaisesRegex(RuntimeError,'同一个'):m.preview(self.src.name,self.src.name)
    def test_imported_name_and_empty_material(self):
        self.src.slots=[Slot('Changed',None,'SKP_2_028')]
        self.dst.slots=[Slot('SKP_2_028',self.old)]
        self.assertEqual(m.apply_plan(self.plan(),{})['updated_slots'],1)
        self.assertIsNone(self.dst.slots[0].material_interface)

    def test_identical_references_still_force_write(self):
        m.apply_plan(self.plan(),{})
        report=m.apply_plan(self.plan(),{})
        self.assertEqual(self.dst.writes,2)
        self.assertEqual(report['updated_slots'],2)
        self.assertTrue(all(change['same_reference'] for change in report['changes']))
    def test_one_click_without_preview(self):
        ui=m.SyncUI();operation=ui.dispatch('sync',{'source':self.src.name,'target':self.dst.name})
        next(operation)
        with self.assertRaises(StopIteration) as result:next(operation)
        self.assertEqual(result.exception.value['updated_slots'],2)
        self.assertEqual(self.dst.writes,1)
        self.assertEqual(self.src.writes,0)

if __name__=='__main__':unittest.main(verbosity=2)
