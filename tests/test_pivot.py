import runpy
import sys
import types
from pathlib import Path
import unittest


class V:
    def __init__(self,x=0,y=0,z=0):self.x,self.y,self.z=x,y,z


class Actor:
    def __init__(self,label,location=None,scale=None):
        self.label=label;self.location=location or V();self.scale=scale or V(1,1,1)
        self.offset=V();self.modified=0;self.fail=False
        self.static_mesh_component=types.SimpleNamespace(static_mesh=object())
        self.children=[]
    def get_attached_actors(self):return list(self.children)
    def get_path_name(self):return self.label
    def get_actor_label(self):return self.label
    def get_actor_scale3d(self):return self.scale
    def get_actor_transform(self):return self.location,self.scale
    def get_actor_location(self):return self.location
    def get_actor_bounds(self,only_colliding):return V(self.location.x,self.location.y,self.location.z+50),V(50,50,50)
    def get_editor_property(self,name):return self.offset
    def modify(self):self.modified+=1
    def set_editor_property(self,name,value):
        if self.fail:self.fail=False;raise RuntimeError('injected setter failure')
        self.offset=value


class Transaction:
    def __init__(self,label):self.cancelled=False
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def cancel(self):self.cancelled=True


class PivotTests(unittest.TestCase):
    def setUp(self):
        self.selection=[];self.refreshes=0
        fake=types.ModuleType('unreal');fake.Vector=V;fake.StaticMeshActor=Actor
        fake.EditorActorSubsystem=object();fake.ScopedEditorTransaction=Transaction
        fake.MathLibrary=types.SimpleNamespace(inverse_transform_location=lambda t,p:V(*[(a-b)/s for a,b,s in zip((p.x,p.y,p.z),(t[0].x,t[0].y,t[0].z),(t[1].x,t[1].y,t[1].z))]))
        self.subsystem=types.SimpleNamespace(get_selected_level_actors=lambda:list(self.selection),clear_actor_selection_set=lambda:self.selection.clear(),set_selected_level_actors=lambda actors:self.selection.extend(actors))
        fake.get_editor_subsystem=lambda cls:self.subsystem
        def refresh():self.refreshes+=1
        fake.EditorLevelLibrary=types.SimpleNamespace(editor_invalidate_viewports=refresh)
        previous=sys.modules.get('unreal');sys.modules['unreal']=fake
        self.addCleanup(lambda:sys.modules.pop('unreal',None) if previous is None else sys.modules.__setitem__('unreal',previous))
        module=runpy.run_path(str(Path(__file__).resolve().parents[1]/'src/engines/pivot.py'),init_globals={'INTERFACE':''})
        self.tool=module['PivotTool']();self.vec=module['xyz']
    def finish(self,op):
        while True:
            try:next(op)
            except StopIteration as done:return done.value
    def test_preview_has_no_side_effects(self):
        a=Actor('A');a.offset=V(1,2,3);self.selection=[a]
        result=self.finish(self.tool.dispatch('preview',{}))
        self.assertEqual(result['to_change'],1);self.assertEqual(a.modified,0)
        self.assertEqual(self.vec(a.offset),[1.,2.,3.]);self.assertEqual(self.refreshes,0)
    def test_apply_preserves_transform_and_selection_and_is_idempotent(self):
        a=Actor('A',V(100,200,300),V(2,3,-1));a.offset=V(1,2,3);self.selection=[a]
        result=self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(result['changed'],1);self.assertEqual(self.selection,[a])
        self.assertEqual(self.vec(a.location),[100.,200.,300.]);self.assertEqual(self.vec(a.scale),[2.,3.,-1.])
        again=self.finish(self.tool.dispatch('apply',{}));self.assertEqual(again['changed'],0)
        self.assertEqual(a.modified,1);self.assertEqual(self.refreshes,2)
    def test_zero_scale_and_nonmesh_are_skipped(self):
        valid=Actor('Valid');valid.offset=V(1,0,0)
        zero=Actor('Zero',scale=V(1,0,1));other=types.SimpleNamespace(get_path_name=lambda:'Light',get_actor_label=lambda:'Light')
        self.selection=[valid,zero,other,valid]
        result=self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(result['eligible'],1);self.assertEqual(len(result['skipped']),2)
        self.assertEqual(self.selection,[valid,zero,other,valid])
    def test_failure_rolls_back_all_written_offsets(self):
        a,b=Actor('A'),Actor('B');a.offset=V(1,2,3);b.offset=V(4,5,6);b.fail=True;self.selection=[a,b]
        with self.assertRaisesRegex(RuntimeError,'已恢复'):self.finish(self.tool.dispatch('apply',{}))
        self.assertEqual(self.vec(a.offset),[1.,2.,3.]);self.assertEqual(self.vec(b.offset),[4.,5.,6.])
        self.assertEqual(self.selection,[a,b])
    def test_selection_is_revalidated_after_tick(self):
        a,b=Actor('A'),Actor('B');a.offset=V(1,2,3);b.offset=V(1,2,3);self.selection=[a]
        op=self.tool.dispatch('apply',{});next(op);self.selection=[b];result=self.finish(op)
        self.assertEqual(result['changed'],1);self.assertEqual(a.modified,0);self.assertEqual(b.modified,1)
    def test_empty_selection_and_unknown_action(self):
        for action in ['apply','preview','unknown']:
            with self.assertRaises(RuntimeError):self.finish(self.tool.dispatch(action,{}))
    def test_top_preview_uses_world_top_without_writing(self):
        a=Actor('A',V(10,20,300));self.selection=[a]
        result=self.finish(self.tool.dispatch('preview',{'position':'top'}))
        self.assertEqual(result['position'],'top');self.assertEqual(result['actors'][0]['pivot_after'],[0.,0.,100.])
        self.assertEqual(a.modified,0)
    def test_top_bottom_switch_and_repeat(self):
        a=Actor('A',V(100,200,300),V(2,3,-1));self.selection=[a]
        for position,expected in [('top',-100.),('bottom',0.),('top',-100.)]:
            result=self.finish(self.tool.dispatch('apply',{'position':position}))
            self.assertEqual(result['changed'],1);self.assertEqual(a.offset.z,expected)
            again=self.finish(self.tool.dispatch('apply',{'position':position}));self.assertEqual(again['changed'],0)
        self.assertEqual(self.vec(a.location),[100.,200.,300.]);self.assertEqual(self.vec(a.scale),[2.,3.,-1.])
    def test_invalid_position_is_rejected_before_edit(self):
        a=Actor('A');self.selection=[a]
        for position in ['center','TOP',None,[]]:
            with self.assertRaisesRegex(RuntimeError,'顶部或底部'):self.finish(self.tool.dispatch('apply',{'position':position}))
        self.assertEqual(a.modified,0)
    def test_children_opt_in_deduplicates_and_retains_original_selection(self):
        parent=Actor('Parent');parent.static_mesh_component.static_mesh=None
        a,b=Actor('Child',V(123,456,789)),Actor('Grandchild',V(-111,333,555))
        a.offset=b.offset=V(1,2,3);parent.children=[a];a.children=[b];b.children=[parent]
        self.selection=[parent,a]
        result=self.finish(self.tool.dispatch('apply',{'include_children':True,'position':'top'}))
        self.assertEqual(result['eligible'],2);self.assertEqual(result['changed'],2)
        self.assertEqual(a.modified,1);self.assertEqual(b.modified,1);self.assertEqual(parent.modified,0)
        self.assertEqual(self.selection,[parent,a]);self.assertEqual(self.vec(a.location),[123.,456.,789.])
        self.assertEqual(self.vec(b.location),[-111.,333.,555.])
    def test_children_excluded_by_default(self):
        parent,child=Actor('Parent'),Actor('Child');parent.offset=child.offset=V(1,2,3)
        parent.children=[child];self.selection=[parent]
        self.finish(self.tool.dispatch('apply',{}));self.assertEqual(child.modified,0)
    def test_invalid_child_scope_does_not_edit(self):
        a=Actor('A');self.selection=[a]
        with self.assertRaisesRegex(RuntimeError,'布尔值'):self.finish(self.tool.dispatch('apply',{'include_children':'false'}))
        self.assertEqual(a.modified,0)
