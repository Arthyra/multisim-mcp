"""Synthetic circuits only. Do not depend on native file IDs or Multisim libraries."""
from unittest import TestCase

from multisim_unified_mcp.global_layout import bank_trials, fanin_trials, rip_up, pressure
from multisim_unified_mcp.wiring import terminal_groups
from multisim_unified_mcp.drawing_review import route_cost


def terminal(ref, name, x, y):
    return dict(id=ref+name, ref=ref, component_id=ref, pin=name, name=name, x=x,y=y)


def edge(a,b):
    return dict(id=a['id']+'-'+b['id'],source=a,target=b,
                points=[dict(x=p['x'],y=p['y']) for p in (a,b)])


def gate(ref,x,y):
    bounds = dict(left=x+18,top=y-18,right=x+54,bottom=y+18)
    return dict(ref=ref,id=ref,body_bounds=bounds,bounds=bounds,
                pins=[terminal(ref,'A',x,y-9),terminal(ref,'B',x,y+9),terminal(ref,'Y',x+72,y)])


class GlobalLayoutTests(TestCase):
    def test_rip_up_escapes_crossings_without_changing_nets(self):
        wires = [edge(terminal('L','Q',18,99),terminal('R','D',306,99))]
        for i in range(3):
            x = 90+54*i
            wires.append(edge(terminal(str(i),'Q',x,54),terminal(str(i),'D',x,144)))
        state = dict(components=[],wires=wires,page=dict(bounds=dict(left=0,top=0,right=360,bottom=198)))
        wid = wires[0]['id']
        self.assertEqual(pressure(state)[wid],3)
        trial = rip_up(state,[wid])
        self.assertEqual(route_cost(trial)['crossings'],0)
        self.assertEqual(terminal_groups(wires),terminal_groups(trial['wires']))
        self.assertEqual(len(state['wires'][0]['points']),2)

    def test_joint_fold_includes_all_members_and_obeys_locks(self):
        a,b,c,load = parts = [gate(ref,72+i*135,216) for i,ref in enumerate('ABCD')]
        wires = [edge(a['pins'][2],c['pins'][0]),edge(b['pins'][2],c['pins'][1]),
                 edge(c['pins'][2],load['pins'][0])]
        state = dict(components=parts,wires=wires)
        self.assertFalse(list(fanin_trials(state,set('ACD'))))
        trials = list(fanin_trials(state,set('ABC')))
        self.assertGreater(len(trials),1)
        self.assertTrue(all(set(moves)==set('ABC') for moves,_ in trials))
        self.assertTrue(any(moves['A'][1]<moves['B'][1] for moves,_ in trials))
        self.assertTrue(any(moves['A'][1]>moves['B'][1] for moves,_ in trials))

    def test_pin_fix_cannot_pay_for_a_zigzag(self):
        from multisim_unified_mcp.drawing_review import readable_change
        before = dict(crossings=5,bends=3,cost=100,pin_edge_links=0,short_leads=0)
        cheaper = dict(before,cost=98,bends=5)
        self.assertFalse(readable_change(before,cheaper))
        self.assertFalse(readable_change(before,dict(before,cost=94,short_leads=1)))
        self.assertTrue(readable_change(before,dict(cheaper,crossings=4)))

    def test_preserve_new_taps_during_global_search(self):
        from multisim_unified_mcp.global_layout import search
        from multisim_unified_mcp.layout_search import SearchBudget
        wires = [edge(terminal('L','Q',18,99),terminal('R','D',306,99))]
        for i in range(3):
            x = 90+54*i
            wires.append(edge(terminal(str(i),'Q',x,54),terminal(str(i),'D',x,144)))
        state = dict(components=[],wires=wires,page=dict(bounds=dict(left=0,top=0,right=360,bottom=198)))
        result = search(state,set(),SearchBudget('quality',2000,state),lambda *_:{'issues':[]},
                        lambda *_:False,None,set(),fixed_wires={w['id'] for w in wires})
        self.assertIsNone(result)

    def test_port_order_swaps_occupied_slots_atomically(self):
        target = gate('U',270,180)
        ports = [dict(ref=r, id=r, pins=[terminal(r,'P',90,y)],
                      body_bounds=dict(left=54,right=81,top=y-8,bottom=y+8))
                 for r,y in [('X',234), ('Y',126)]]
        wires = [edge(p['pins'][0],t) for p,t in zip(ports,target['pins'])]
        state = dict(components=[target,*ports],wires=wires)
        self.assertFalse(list(bank_trials(state,{'X'})))
        moves,ids = next(bank_trials(state,{'X','Y'}))
        self.assertEqual(moves,{'X':(0,-108),'Y':(0,108)})
        self.assertCountEqual(ids,[w['id'] for w in wires])

    def test_shared_trunk_and_feedback_preserve_terminals(self):
        from multisim_unified_mcp.global_layout import trunk_trials, feedback_trials
        from multisim_unified_mcp.wiring import preview_route_state
        def tap(name,x,y):
            return dict(id=name,x=x,y=y)
        def line(a,b,*points):
            w = edge(a,b)
            w['points'][1:1] = [dict(x=x,y=y) for x,y in points]
            return w
        a,b = tap('a',180,270),tap('b',225,270)
        low,high = gate('L',72,198),gate('H',72,90)
        wires = [line(a,b),line(a,low['pins'][2],(180,198)),line(b,high['pins'][2],(225,90)),
                 line(a,terminal('D','1',27,270)),line(b,terminal('E','1',351,36),(306,270),(306,36))]
        state = dict(components=[low,high],wires=wires)
        moves,routes = next(trunk_trials(state,set()))
        view = preview_route_state(state,{},moves,routes)
        self.assertEqual(route_cost(view)['bends'],2)
        self.assertEqual(terminal_groups(view['wires']),terminal_groups(wires))
        self.assertFalse(list(trunk_trials(state,{'a'})))
        wires = [line(a,terminal('A','Q',90,270)),
                 line(a,terminal('B','D',405,324),(180,234),(360,234),(360,324)),
                 line(a,terminal('C','D',252,450),(180,396),(306,396),(306,450))]
        state = dict(components=[],wires=wires)
        moves,routes = next(feedback_trials(state,set()))
        view = preview_route_state(state,{},moves,routes)
        self.assertEqual(terminal_groups(view['wires']),terminal_groups(wires))
        self.assertLess(route_cost(view)['bends'],route_cost(state)['bends'])
        self.assertFalse(list(feedback_trials(state,{'a'})))

    def test_fixed_work_before_clock_cutoff(self):
        from unittest.mock import patch
        from multisim_unified_mcp.layout_search import SearchBudget
        state = dict(components=[],wires=[])
        with patch('multisim_unified_mcp.layout_search.perf_counter',return_value=0):
            auto = SearchBudget('auto',None,state)
            timed = SearchBudget('auto',500,state)
        with patch('multisim_unified_mcp.layout_search.perf_counter',return_value=.25):
            self.assertFalse(auto.stage_done(2,3,.25))
            self.assertTrue(auto.stage_done(3,3,.25))
            self.assertTrue(timed.stage_done(2,3,.25))

    def test_timer_opamp_and_feedback_flow(self):
        from multisim_unified_mcp.drawing_review import flow_penalty
        def score(driver,load,points=()):
            wire = edge(driver,load)
            wire['points'][1:1] = [dict(x=x,y=y) for x,y in points]
            return flow_penalty(dict(components=[],wires=[wire]))
        driver = terminal('555','OUT',90,90)
        self.assertLess(score(driver,terminal('SPK','1',180,90)),
                        score(driver,terminal('SPK','1',18,90)))
        amp = terminal('AMP','OUT',180,90)
        reset = terminal('FF','~CLR',18,90)
        self.assertLess(score(amp,reset,[(180,18),(18,18)]),score(amp,reset))
        load = terminal('SUM','A',135,90)
        for ref,above in [('GND',False),('VCC',True)]:
            penalties = []
            for y in (18,162):
                pin = terminal(ref,'P',135,y)
                penalties.append(flow_penalty(dict(components=[dict(id=ref,ref=ref,pins=[pin])],
                                                   wires=[edge(pin,load)])))
            self.assertEqual(penalties[0]<penalties[1],above)

    def test_spread_tracks_without_moving_pins(self):
        from multisim_unified_mcp.global_layout import corridor_trials
        from multisim_unified_mcp.layout_search import SearchBudget
        a = edge(terminal('A','Q',36,36),terminal('B','D',216,36))
        a['points'][1:1] = [dict(x=x,y=90) for x in (36,216)]
        b = edge(terminal('C','Q',18,99),terminal('D','D',234,99))
        state = dict(components=[],wires=[a,b],page=dict(bounds=dict(left=0,top=0,right=270,bottom=180)))
        budget = SearchBudget('auto',None,state)
        trial,label,_ = next(corridor_trials(state,set(),set(),budget))
        self.assertEqual(label,'spread')
        self.assertEqual(route_cost(trial)['crowded_length'],0)
        self.assertEqual(terminal_groups(trial['wires']),terminal_groups(state['wires']))
        self.assertFalse(list(corridor_trials(state,set(),{a['id']},budget)))

    def test_cluster_moves_both_ends_or_neither(self):
        from multisim_unified_mcp.global_layout import corridor_trials
        from multisim_unified_mcp.layout_search import SearchBudget
        a,b = gate('A',36,90),gate('B',270,99)
        link = edge(a['pins'][2],b['pins'][0])
        nearby = edge(terminal('C','Q',144,99),terminal('D','D',216,99))
        state = dict(components=[a,b],wires=[link,nearby],
                     page=dict(bounds=dict(left=0,top=0,right=405,bottom=225)))
        budget = SearchBudget('auto',None,state)
        trial,label,moves = next(corridor_trials(state,{'A','B'},set(),budget))
        self.assertEqual((label,moves),('cluster',{'A':(0,-9),'B':(0,-9)}))
        self.assertEqual(route_cost(trial)['crowded_length'],0)
        self.assertFalse(list(corridor_trials(state,{'A'},set(),budget)))
