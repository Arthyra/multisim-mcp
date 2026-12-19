from unittest import TestCase
from unittest.mock import Mock, patch

from multisim_unified_mcp.layout_search import SearchBudget, concise_plan, gate_trials, orient, reserved_tracks, routing_order
from multisim_unified_mcp.layout_workflow import apply_reviewed_layout, layout_identity, placement_operations
from multisim_unified_mcp.prewire_layout import plan_unwired_sheet
from multisim_unified_mcp.wiring import terminal_groups


def pin(ref, name, x, y):
    return dict(id=ref+name, component_id=ref, ref=ref, name=name, pin=name, x=x, y=y)


def wire(name, a, b):
    return dict(id=name, source=a, target=b, points=[dict(x=p['x'], y=p['y']) for p in (a,b)])


class LayoutSearchTests(TestCase):
    def test_distributed_issues_give_one_action_and_stop_after_correction(self):
        from multisim_unified_mcp.layout_search import layout_review_action
        quality = dict(crossings=35,wrong_approaches=10,pin_edge_links=5)
        result = dict(quality=quality,delivery=dict(blockers=['wrong_pin_approaches']),
                      warnings=2,issues=[dict(kind='crowded_crossing_region',suggestion='plan_local_placement'),
                                         dict(kind='tight_parallel_wires',suggestion='plan_local_routing')])
        action = layout_review_action(result,True)
        self.assertEqual(action['next_tool'],'native_plan_sheet_layout')
        self.assertTrue(all(i['suggestion']==action['next_tool'] for i in result['issues']))
        quality.update(wrong_approaches=0,pin_edge_links=0)
        result['delivery']['blockers'] = []
        self.assertNotIn('next_tool',layout_review_action(result,True))
        self.assertEqual(layout_review_action(result,False)['next_tool'],'native_check_layout')

    def test_auto_modes_and_invalid_limit(self):
        state = dict(components=[], wires=[])
        small = SearchBudget('auto',None,state)
        large = SearchBudget('auto',None,state,{'bus': list(range(51))})
        self.assertLess(small.ms, large.ms)
        self.assertEqual(SearchBudget('auto', 700, state).ms, 700)
        for legacy in ('fast','balanced','quality'):
            budget = SearchBudget(legacy,None,state)
            self.assertEqual((budget.mode,budget.ms),('auto',small.ms))
            self.assertEqual(SearchBudget(legacy,30000,state).ms,30000)
        with self.assertRaises(ValueError):
            SearchBudget('quality',0,state)

    def test_concise_reply_only_exposes_registered_plan(self):
        budget = SearchBudget('auto',None,dict(components=[],wires=[]))
        raw = dict(page={}, recommended='safe', search=budget.report(), after_apply={'next_action':'review_image'}, candidates=[
            dict(name='failed',wiring_reason='no trunk'),
            dict(name='safe',plan_id='ok',moves={},routes=[{}],quality=dict(budget.before,length=99))])
        result = concise_plan(raw,budget)
        self.assertEqual(result['next_action'],'review_plan')
        self.assertEqual(result['after_apply']['next_action'],'review_image')
        self.assertEqual(result['plan_id'],'ok')
        self.assertEqual(result['geometry']['length'],[0,99])
        self.assertNotIn('candidates',result)
        raw.update(recommended=None,candidates=raw['candidates'][:1])
        self.assertEqual(concise_plan(raw,budget)['next_action'],'review_image')
        self.assertEqual(concise_plan(raw,budget,supply_requested=True)['next_action'],'revise_wiring')
        budget.new_nets = True
        result = concise_plan(raw,budget)
        self.assertEqual(result['status'],'no_safe_plan')
        self.assertNotIn('plan_id',result)

    def test_only_unfinished_clearance_suggests_another_pass(self):
        from multisim_unified_mcp.layout_search import after_sheet_apply, sheet_feedback
        bank = dict(name='expand_pin_banks',quality={'crossings':35})
        self.assertEqual(after_sheet_apply(bank)['next_action'],'review_image')
        bank['deferred_global'] = True
        self.assertEqual(after_sheet_apply(bank)['next_action'],'global_layout')
        bank['quality']['crossings'] = 0
        self.assertEqual(after_sheet_apply(bank)['next_action'],'review_image')
        finished = dict(name='global',quality={'crossings':21})
        self.assertEqual(after_sheet_apply(finished)['next_action'],'review_image')
        self.assertEqual(after_sheet_apply(finished,wire_planned_nets=True)['next_action'],'verify_nets')
        self.assertEqual(after_sheet_apply(finished,placement_only=True)['next_action'],'plan_wiring')
        unchanged = dict(recommended=None,search={'stop_reason':'budget'})
        self.assertEqual(sheet_feedback(unchanged)['next_action'],'review_image')
        self.assertEqual(sheet_feedback(dict(unchanged,existing_layout_issues=['label_overlap']))['next_action'],'inspect_issues')

    def test_shortening_and_compaction_respect_locked_bank(self):
        from multisim_unified_mcp.layout_search import placement_order
        from multisim_unified_mcp.sheet_routing import compact_corridors
        a,b = pin('A','Q',54,90),pin('B','D',108,90)
        state = dict(components=[dict(ref='A',body_bounds=dict(left=18,right=36,top=72,bottom=108)),
                                 dict(ref='B',body_bounds=dict(left=126,right=144,top=72,bottom=108))],
                     wires=[wire('ab',a,b)])
        options = [dict(moves={'B':(dx,0)}) for dx in (18,-18)]
        self.assertEqual(placement_order(state,options)[0],options[1])
        self.assertFalse(compact_corridors(state,{'B'}))
        trial, = compact_corridors(state,{'B'},margin=36)
        self.assertEqual(trial['moves'],{'B':(-18,0)})
        self.assertEqual(trial['routes'][0]['points'],[dict(x=54,y=90),dict(x=90,y=90)])

    def test_pin_banks_get_separate_external_taps_even_when_longer(self):
        from multisim_unified_mcp.network_routing import expand_pin_banks
        from multisim_unified_mcp.drawing_review import route_cost
        pins = [pin('U',name,108,36+9*i) for i,name in enumerate('ABCD')]
        part = dict(id='U',ref='U',pins=pins,body_bounds=dict(left=126,right=198,top=18,bottom=90))
        state = dict(components=[part],wires=[
            wire('high',pin('V','1',36,36),pins[0]),wire('ab',pins[0],pins[1]),
            wire('low',pin('G','1',36,54),pins[2]),wire('cd',pins[2],pins[3])])
        def plan():
            return expand_pin_banks(state,{'U'},lambda *_:{'issues':[]},lambda *_:False)
        before = route_cost(state)
        result = plan()
        self.assertEqual(result['pin_banks'],[['U.A','U.B'],['U.C','U.D']])
        self.assertEqual(result['quality']['pin_edge_links'],0)
        self.assertGreater(result['quality']['length'],before['length'])
        self.assertLess(result['quality']['cost'],before['cost'])
        self.assertEqual([op['arguments']['x'] for op in result['bank_edits']
                          if op['operation']=='split_wire'],[90,90])
        # A blocked 18-unit spine should push only the affected bank outward.
        def obstacle(_, wires):
            blocked = any(w['source']['x']==90 and w['source']['y']==36 for w in wires)
            return {'issues':[dict(kind='wire_crosses_component',wire='high',severity='error')] if blocked else []}
        wide = expand_pin_banks(state,{'U'},obstacle,lambda *_:False)
        self.assertEqual([op['arguments']['x'] for op in wide['bank_edits']
                          if op['operation']=='split_wire'],[81,90])
        state['wires'][0]['user_named'] = True
        self.assertEqual(plan()['pin_banks'],[['U.C','U.D']])

    def test_four_pins_share_a_tapped_spine_at_the_feed_bend(self):
        from multisim_unified_mcp.network_routing import expand_pin_banks
        pins = [pin('U',name,108,36+9*i) for i,name in enumerate('ABCD')]
        part = dict(id='U',ref='U',pins=pins,body_bounds=dict(left=126,right=198,top=18,bottom=90))
        feed = wire('feed',pin('V','1',90,9),pins[0])
        feed['points'].insert(1,dict(x=90,y=36))
        state = dict(components=[part],wires=[feed]+[wire(str(i),p,q)
                    for i,(p,q) in enumerate(zip(pins,pins[1:]))])
        result = expand_pin_banks(state,{'U'},lambda *_:{'issues':[]},lambda *_:False)
        self.assertEqual(result['planned_native_junctions'],3)
        self.assertEqual(result['pin_banks'],[['U.A','U.B','U.C','U.D']])
        self.assertEqual([op['arguments']['y'] for op in result['bank_edits']
                          if op['operation']=='split_wire'],[36,45,54])
        self.assertIsNone(expand_pin_banks(state,set(),lambda *_:{'issues':[]},lambda *_:False))

    def test_clean_layout_and_diminishing_returns(self):
        from multisim_unified_mcp.sheet_layout import plan_sheet_layout
        from multisim_unified_mcp.wiring import compare_placements
        parts = [dict(id=ref, ref=ref, pins=[pin(ref,'1',x,90)], labels=[],
                      body_bounds=dict(left=l,top=81,right=l+18,bottom=99))
                 for ref,x,l in [('A',54,18),('B',198,216)]]
        state = dict(page=dict(bounds=dict(left=0,top=0,right=360,bottom=270)),
                     components=parts,wires=[wire('ab',parts[0]['pins'][0],parts[1]['pins'][0])])
        budget = SearchBudget('auto',None,state)
        result,_ = plan_sheet_layout(state,{'left':['A']},[],None,lambda *_:False,
                                     lambda a,b,_:[a,b],lambda *_:{'issues':[]},budget=budget)
        self.assertEqual(budget.report()['stop_reason'],'clean_layout')
        self.assertIsNone(result['recommended'])
        budget = SearchBudget('auto',None,state)
        drafts = [dict(name=str(i),moves={}) for i in range(30)]
        compare_placements(state,drafts,lambda *_:False,lambda a,b,_:[a,b],budget=budget)
        self.assertEqual(budget.trials,11)
        self.assertEqual(budget.plateaus,1)

    def test_expired_budget_finishes_first_network(self):
        parts = [dict(id=ref, ref=ref, pins=[pin(ref,'1',x,90)], labels=[],
                      body_bounds=dict(left=l,top=81,right=l+18,bottom=99))
                 for ref,x,l in [('A',54,18),('B',198,216)]]
        draft = dict(page=dict(bounds=dict(left=0,top=0,right=360,bottom=270)),components=parts,wires=[])
        budget = SearchBudget('auto',25,draft,{'D':[1,2]})
        with patch.object(budget,'expired',return_value=True):
            result = plan_unwired_sheet(draft,{'D':[('A','1'),('B','1')]},{'A','B'},
                                        lambda *_:False,lambda a,b,_:[a,b],lambda *_:{'issues':[]},budget=budget)
        self.assertEqual(result['recommended'],'current')
        self.assertEqual(budget.trials,1)
        self.assertEqual(len(result['candidates'][0]['planned_routes']),1)
        self.assertEqual(draft['wires'],[])

    def test_feedback_gate_mirrors_and_respects_lock(self):
        pins = [pin('G','1A',729,522),pin('G','1B',729,504),pin('G','1Y',801,513)]
        gate = dict(id='G',ref='G',pins=pins,body_bounds=dict(left=747,top=495,right=784,bottom=531))
        state = dict(components=[gate], wires=[wire('a',pin('U','QA',900,522),pins[0]),
                                                wire('b',pins[2],pin('U','CLR',540,513))])
        self.assertFalse(gate_trials(state,set()))
        trial, = gate_trials(state,{'G'})
        self.assertEqual(trial['name'],'feedback:G')
        turned = orient(state,trial['transforms'])
        self.assertEqual(turned['wires'][1]['source']['x'],702)
        self.assertEqual(terminal_groups(state['wires']),terminal_groups(turned['wires']))
        self.assertEqual(pins[2]['x'],801)
        operation, = placement_operations(state,dict(trial,routes=[]),{'G':'native-id'})
        self.assertEqual(operation['arguments'],dict(component_ref='native-id',mirror_axis='horizontal'))

    def test_native_orientation_mismatch_undoes_the_edit(self):
        gate = dict(id='G',ref='G',pins=[pin('G','A',36,54),pin('G','Y',108,54)],
                    body_bounds=dict(left=54,top=36,right=90,bottom=72))
        state = dict(components=[gate], wires=[])
        host = Mock()
        host.call.side_effect = lambda method: state if method == 'layoutState' else {'projectPath':'scratch'}
        operations = placement_operations(state,dict(transforms={'G':90},moves={},routes=[]))
        plan = layout_identity(host,state),operations,set(),None
        # Simulate a native editor that did not rotate the symbol.
        with self.assertRaisesRegex(RuntimeError,'pin positions'):
            apply_reviewed_layout(host,plan,lambda *_:{'issues':[]},lambda *_:False,RuntimeError)
        host.history.assert_called_once_with('undo')

    def test_clock_fanout_has_shared_lane_before_data(self):
        clk = pin('C','OUT',18,18)
        wires = [wire('data',pin('A','Q',9,9),pin('B','D',360,216)),
                 wire('c1',clk,pin('B','1CLK',198,90)),
                 wire('c2',clk,pin('B','2CLK',198,162))]
        order = routing_order(wires)
        self.assertEqual([w['id'] for w in order],['c1','c2','data'])
        self.assertEqual(reserved_tracks(order),dict(c1=108,c2=108))
