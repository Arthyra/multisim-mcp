from unittest import TestCase
from unittest.mock import patch

from multisim_unified_mcp.layout_workflow import placement_operations
from multisim_unified_mcp.network_routing import plan_network_trunk, planned_network_operations
from multisim_unified_mcp.prewire_layout import plan_unwired_sheet, review_reasons
from multisim_unified_mcp.sheet_layout import (
    block_proposals, compose_sheet_edits, infer_layout_blocks, plan_sheet_layout, sheet_unit_references,
)
from multisim_unified_mcp.sheet_routing import (
    compact_corridors, competing_wires, crossing_placement_candidates, rank_crossing_placements,
    routing_neighborhoods, shared_channel_options,
)
from multisim_unified_mcp.wiring import (
    compare_placements, label_move_hints, module_placement_proposals, pin_alignment_hints, plan_component_group, plan_shared_trunks,
    plan_local_placement, plan_local_routing, plan_ordered_wiring, plan_parallel_trunk, plan_shorter_wires,
    self_intersects, terminal_groups,
    crossing_cluster_issues, repeated_crossing_issues, wire_body_clearance_issues, wire_overlaps, wire_spacing_issues,
)


def wire(ref, vertices, source_id=None, target_id=None, component_pins=True):
    points = [{'x': x, 'y': y} for x, y in vertices]
    return {'id': ref, 'points': points,
            'source': {**points[0], 'id': source_id or ref + ':s', 'component_id': (source_id or ref + ':s') if component_pins else None,
                       'ref': source_id or ref + ':s', 'pin': '1'},
            'target': {**points[-1], 'id': target_id or ref + ':t', 'component_id': (target_id or ref + ':t') if component_pins else None,
                       'ref': target_id or ref + ':t', 'pin': '1'}}


def plan(*wires, selected=None, intersects=lambda *_: False, extra_routes=None):
    state = {'wires': wires, 'components': [], 'page': {'bounds': {'left': 0, 'top': 0, 'right': 100, 'bottom': 100}}}
    return plan_shorter_wires(state, intersects, selected, extra_routes)


class WiringTest(TestCase):
    def setUp(self):
        self.detour = wire('w', [(10, 20), (20, 20), (20, 30), (40, 30), (40, 20), (70, 20)])

    def test_reports_crowded_area_even_when_no_pair_crosses_twice(self):
        wires = [
            wire('h1', [(0, 18), (108, 18)]),
            wire('h2', [(0, 27), (108, 27)]),
            wire('v1', [(36, 9), (36, 36)]),
            wire('v2', [(45, 9), (45, 36)]),
            wire('v3', [(99, 9), (99, 36)]),
        ]
        self.assertEqual(list(repeated_crossing_issues(wires)), [])
        region, = crossing_cluster_issues(wires)
        self.assertEqual(region['wire_ids'], ['h1', 'h2', 'v1', 'v2'])
        self.assertEqual(region['points'], [
            dict(x=36, y=18), dict(x=36, y=27), dict(x=45, y=18), dict(x=45, y=27),
        ])

    def test_crossing_placement_suggests_feeders_and_respects_fixed_refs(self):
        states = {'components': [
            {'ref': ref, 'body_bounds': {'left': x}}
            for ref, x in (('gate', 9), ('supply', 36), ('mux', 90))
        ], 'wires': [
            wire('signal', [(18, 27), (90, 27)], 'gate', 'mux'),
            wire('rail', [(36, 9), (36, 45)], 'supply', 'tap'),
            wire('address', [(18, 54), (90, 54)], 'input', 'mux'),
        ]}
        states['wires'][1]['target'].update(ref=None, component_id=None)
        movable, joints, candidates = crossing_placement_candidates(states, {'signal', 'rail'}, {'mux'})
        self.assertEqual(movable, ['gate', 'supply'])
        self.assertEqual(joints, ['tap'])
        self.assertTrue(any(set(moves) == {'gate', 'supply'} for moves in candidates.values()))
        self.assertTrue(any('tap' in moves for moves in candidates.values()))
        self.assertLessEqual(len(candidates), 16)

    def test_crossing_placement_rejects_a_detour_that_adds_bends(self):
        current = dict(symbol_clearance_violations=0, distinct_overlap=0, repeated_crossings=0, label_contacts=0,
                       point_contacts=5, parallel_crowding=90, bends=3, length=576)
        result = {
            'baseline': {'sheet': current},
            'fixed': {'routes': [], 'metrics': {'sheet': {**current, 'point_contacts': 3, 'bends': 8}}},
            'candidates': [
                {'name': 'separate', 'routes': [], 'metrics': {'sheet': {
                    **current, 'point_contacts': 4, 'parallel_crowding': 45, 'bends': 2}}},
            ],
        }
        rank_crossing_placements({'components': [], 'wires': []}, result)
        self.assertEqual(result['recommended_strategy'], 'placement')
        self.assertEqual(result['recommended'], 'separate')

    def test_materializes_a_bent_shared_path_as_native_junctions(self):
        pins = {'driver': (9, 9), 'far': (63, 36), 'middle': (45, 54), 'near': (27, 18)}
        state = {'components': [
            {'id': ref.lower(), 'ref': ref, 'pins': [dict(name='1', x=x, y=y)]}
            for ref, (x, y) in pins.items()
        ]}
        paths = [
            ('far', [(9, 9), (18, 9), (18, 36), (63, 36)]),
            ('middle', [(9, 9), (18, 9), (18, 36), (45, 36), (45, 54)]),
            ('near', [(9, 9), (18, 9), (18, 18), (27, 18)]),
        ]
        edits, groups = planned_network_operations(state, [
            {'net': 'signal', 'source': ['driver', '1'], 'target': [target, '1'],
             'points': [dict(x=x, y=y) for x, y in path]}
            for target, path in paths
        ])
        self.assertEqual(groups, {frozenset((ref, '1') for ref in pins)})
        self.assertEqual([edit['operation'] for edit in edits],
                         ['connect_endpoints', 'split_wire', 'connect_endpoints', 'split_wire', 'connect_endpoints'])
        self.assertEqual(edits[1]['arguments'], {'wire_id': {'$ref': 'net0_branch0.id'}, 'x': 45, 'y': 36})
        self.assertEqual(edits[2]['arguments']['source'], {'junction_id': {'$ref': 'net0_tap1.junction_id'}})
        self.assertEqual(edits[3]['arguments'], {'wire_id': {'$ref': 'net0_tap1.wire_ids.0'}, 'x': 18, 'y': 18})

    def test_expands_selection_to_long_crowded_tracks_but_not_same_net(self):
        state = {'wires': [
            wire('chosen', [(9, 45), (153, 45)], 'IN', 'IC'),
            wire('close', [(18, 54), (144, 54)]),
            wire('far', [(18, 72), (144, 72)]),
            wire('same_net', [(9, 45), (9, 36), (153, 36)], 'IN'),
        ]}
        self.assertEqual(competing_wires(state, {'chosen'}), {'close'})
        self.assertEqual(routing_neighborhoods(state, {'input': ['IN', 'IC']}), [{'chosen', 'same_net', 'close'}])

    def test_straightens_a_detour_and_keeps_existing_crossing(self):
        other = wire('crossing', [(50, 10), (50, 30)])
        result, = plan(self.detour, other)
        self.assertEqual(result['points'], [{'x': 10, 'y': 20}, {'x': 70, 'y': 20}])
        self.assertEqual((result['bends_before'], result['bends_after']), (4, 0))

    def test_parallel_spacing_prefers_more_separation_and_ignores_same_net(self):
        outer = wire('outer', [(0, 90), (18, 90), (18, 45), (90, 45), (90, 90), (99, 90)])
        inner = wire('inner', [(27, 54), (81, 54)])
        warning, = wire_spacing_issues([outer, inner])
        self.assertEqual((warning['gap'], warning['parallel_length']), (9, 54))
        change, = plan(outer, inner, selected={'outer'})
        self.assertEqual(change['parallel_crowding_after'], 0)
        bridge = wire('join', [(27, 54), (27, 90), (0, 90)], 'inner:s', 'outer:s')
        self.assertEqual(list(wire_spacing_issues([outer, inner, bridge])), [])

    def test_repeated_crossing_is_flagged_and_rerouted_without_tightening_tracks(self):
        first = wire('first', [(18,18), (63,18), (63,63), (99,63)])
        second = wire('second', [(27,36), (81,36), (81,81), (99,81)])
        state = {'wires': [first, second], 'components': [],
                 'page': {'bounds': {'left': 0, 'top': 0, 'right': 126, 'bottom': 108}}}
        issue, = repeated_crossing_issues(state['wires'])
        self.assertEqual(issue['points'], [dict(x=63, y=36), dict(x=81, y=63)])
        preview = plan_local_routing(state, lambda *_: False, {'first', 'second'}, preserve_parallel_spacing=True)
        self.assertEqual(preview['baseline']['repeated_crossings'], 1)
        clean = preview['alternatives'][0]['metrics']
        self.assertEqual(clean['repeated_crossings'], 0)
        self.assertLessEqual(clean['parallel_crowding'], preview['baseline']['parallel_crowding'])

    def test_rejects_new_crossing_or_wire_overlap(self):
        branch = wire('other', [(30, 10), (30, 24)])
        overlap = wire('other', [(28, 20), (32, 20)])
        self.assertEqual(plan(self.detour, branch), [])
        self.assertEqual(plan(self.detour, overlap), [])

    def test_allows_ends_that_are_already_the_same_junction(self):
        branch = wire('other', [(70, 20), (70, 35)], source_id=self.detour['target']['id'])
        self.assertEqual(len(plan(self.detour, branch, selected={'w'})), 1)

    def test_preserves_pin_exit_direction(self):
        existing = wire('entry', [(10, 20), (20, 20), (20, 40), (70, 40)])
        self.assertEqual(plan(existing), [])

    def test_keeps_only_the_requested_wires(self):
        self.assertEqual(plan(self.detour, selected={'elsewhere'}), [])

    def test_removes_distinct_overlap_even_if_separation_adds_bends(self):
        straight = wire('w', [(10, 20), (70, 20)])
        separate = wire('other', [(30, 20), (50, 20)])
        detour = [(10, 20), (20, 20), (20, 40), (60, 40), (60, 20), (70, 20)]
        result, = plan(straight, separate, selected={'w'}, extra_routes={'w': [detour]})
        self.assertEqual((result['distinct_overlap_before'], result['distinct_overlap_after']), (20, 0))
        self.assertEqual((result['bends_before'], result['bends_after']), (0, 4))

    def test_prefers_fewer_crossings_over_fewer_bends(self):
        straight = wire('w', [(10, 20), (70, 20)])
        cross = wire('other', [(40, 10), (40, 30)])
        detour = [(10, 20), (20, 20), (20, 40), (60, 40), (60, 20), (70, 20)]
        result, = plan(straight, cross, selected={'w'}, extra_routes={'w': [detour]})
        self.assertEqual((result['point_contacts_before'], result['point_contacts_after']), (1, 0))

    def test_does_not_route_over_an_unconnected_pin(self):
        state = {'wires': [self.detour], 'components': [{'body_bounds': {}, 'pins': [{'x': 35, 'y': 20}]}],
                 'page': {'bounds': dict(left=0, top=0, right=100, bottom=100)}}
        self.assertEqual(plan_shorter_wires(state, lambda *_: False), [])


class OrderedWiringTest(TestCase):
    def test_plans_matched_free_pins_on_separate_columns(self):
        def component(ref, ident, x, y, left, right):
            return {'ref':ref,'id':ident,'body_bounds':dict(left=left,right=right,top=y-8,bottom=y+8),
                    'pins':[dict(id=ident+'pin',name='1',x=x,y=y)]}

        state = {'components':[component('K1','k1',18,36,0,9),component('K2','k2',18,72,0,9),
                               component('D1','d1',90,18,99,108),component('D2','d2',90,54,99,108)],
                 'wires':[], 'page':{'bounds':dict(left=0,top=0,right=117,bottom=90)}}
        pairs = [(('K1','1'),('D1','1')),(('K2','1'),('D2','1'))]
        result = plan_ordered_wiring(state,pairs,lambda *_:False,[27,36])
        self.assertEqual(result['column_order'],'ascending')
        self.assertEqual([r['source'][0] for r in result['routes']],['K1','K2'])
        self.assertEqual([r['target'][0] for r in result['routes']],['D1','D2'])
        self.assertFalse({27,36}&{r['column'] for r in result['routes']})
        self.assertEqual({op['operation'] for op in result['operations']},{'connect_endpoints'})
        self.assertEqual(len(terminal_groups(result['new_links'])),2)


class NetworkTrunkTest(TestCase):
    def setUp(self):
        def part(ref, x, y):
            return {'id': ref, 'ref': ref, 'pins': [dict(id=ref, name='1', x=x, y=y)],
                    'body_bounds': dict(left=x+9, right=x+18, top=y-9, bottom=y+9)}

        self.state = {'page': {'bounds': dict(left=0, top=0, right=180, bottom=180)},
                      'components': [part('A', 117, 27), part('B', 117, 81), part('C', 117, 135)],
                      'wires': [wire('a-b', [(117,27),(27,27),(27,81),(117,81)], 'A', 'B'),
                                wire('a-c', [(117,27),(9,27),(9,135),(117,135)], 'A', 'C')]}

    @staticmethod
    def intersects(a, b, box):
        return (min(a['x'], b['x']) <= box['right'] and max(a['x'], b['x']) >= box['left']
                and min(a['y'], b['y']) <= box['bottom'] and max(a['y'], b['y']) >= box['top'])

    def test_replaces_detours_with_a_native_trunk_and_branch(self):
        plan = plan_network_trunk(self.state, 'a-b', self.intersects)
        self.assertEqual(plan['terminal_count'], 3)
        self.assertGreater(plan['length_removed'], 0)
        operations = plan['operations']
        self.assertEqual([op['operation'] for op in operations],
                         ['delete_object', 'delete_object', 'connect_endpoints', 'split_wire', 'connect_endpoints'])
        self.assertEqual(operations[3]['arguments']['wire_id'], {'$ref': 'trunk.id'})
        self.assertEqual(operations[4]['arguments']['target']['component_ref'], 'B')
        self.assertEqual(len(self.state['wires']), 2)

    def test_leaves_named_network_alone_even_when_selected_by_another_wire(self):
        self.state['wires'][1]['user_named'] = True
        plan = plan_network_trunk(self.state, 'a-b', self.intersects)
        self.assertEqual(plan, {'reason': 'The selected network contains a user-named wire'})


class SheetLayoutTest(TestCase):
    def setUp(self):
        self.state = {'page': {'width': 162, 'height': 108,
                               'bounds': dict(left=0, top=0, right=162, bottom=108)},
                      'components': [
                          {'id': 'A', 'ref': 'A', 'body_bounds': dict(left=9, top=9, right=18, bottom=27),
                           'pins': [dict(id='A', x=27, y=18)]},
                          {'id': 'B', 'ref': 'B', 'body_bounds': dict(left=108, top=27, right=126, bottom=45),
                           'pins': [dict(id='B', x=90, y=36)]},
                          {'id': 'C', 'ref': 'C', 'body_bounds': dict(left=9, top=60, right=18, bottom=78),
                           'pins': [dict(id='C', x=27, y=69)]},
                      ],
                      'wires': [wire('a-b', [(27,18), (63,18), (63,36), (90,36)], 'A', 'B')]}

    def test_moves_a_block_together_except_for_user_locked_parts(self):
        proposals = block_proposals(self.state, {'input': ['A', 'C'], 'output': ['B']}, ['B'])
        moved = [p for p in proposals if p['moves']]
        self.assertTrue(moved)
        for plan in moved:
            self.assertEqual(plan['moves']['A'], plan['moves']['C'])
            self.assertNotIn('B', plan['moves'])

    def test_proposes_aligning_switch_to_the_first_junction(self):
        self.state['wires'][0]['target'].update(id='tap', component_id=None, ref=None)
        result, _ = plan_sheet_layout(self.state, {'input': ['A']}, ['B'], None,
                                      lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []})
        candidate = next(c for c in result['candidates'] if c['name'] == 'A:align_lead')
        self.assertEqual(candidate['moves'], {'A': (0, 18)})
        self.assertEqual(candidate['metrics']['bends'], 0)
        local = plan_local_placement(self.state, lambda *_: False, lambda a, b, _: [a, b],
                                     ['A'], candidates={'align': {'A': (0, 18)}})
        self.assertEqual(local['recommended'], 'align')
        self.assertEqual(local['candidates'][0]['metrics']['local']['bends'], 0)

    def test_plans_an_unwired_switch_alignment_without_creating_native_wire_edits(self):
        self.state['wires'] = []
        for part in self.state['components']:
            part['pins'][0]['name'] = '1'
        result = plan_unwired_sheet(self.state, {'address': [('A', '1'), ('B', '1')]}, {'A'},
                                   lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []})
        self.assertEqual(result['baseline']['bends'], 2)
        best = next(c for c in result['candidates'] if c['name'] == result['recommended'])
        self.assertEqual(best['moves'], {'A': (45, 18)})
        self.assertEqual(best['metrics']['bends'], 0)
        self.assertEqual(best['routes'], [])
        self.assertEqual(best['planned_routes'], [{'net': 'address', 'source': ['A', '1'], 'target': ['B', '1'],
                                                  'points': [{'x': 72, 'y': 36}, {'x': 90, 'y': 36}]}])

    def test_unwired_alignment_also_moves_a_multi_pin_part(self):
        self.state['wires'] = []
        a, b, *_ = self.state['components']
        a['pins'][0]['name'] = '1'
        b['pins'][0]['name'] = '1'
        a['pins'].append({'name': '2', 'id': 'a2', 'x': 27, 'y': 9})
        result = plan_unwired_sheet(self.state, {'data': [('A', '1'), ('B', '1')]}, {'A'},
                                   lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []})
        best = next(candidate for candidate in result['candidates'] if candidate['name'] == result['recommended'])
        self.assertEqual(best['moves'], {'A': (0, 18)})
        self.assertEqual(best['metrics']['bends'], 0)

    def test_rejects_planned_pins_shared_across_nets(self):
        self.state['wires'] = []
        for part in self.state['components']:
            part['pins'][0]['name'] = '1'
        with self.assertRaisesRegex(ValueError, r'only one net: A\.1'):
            plan_unwired_sheet(self.state, {'one': [('A', '1'), ('B', '1')], 'two': [('A', '1'), ('C', '1')]},
                               {'A'}, lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []})

    def test_candidate_requires_review_even_when_bends_improve(self):
        previous = dict(wrong_pin_approaches=0, distinct_overlap=0, body_clearance_contacts=0,
                        label_contacts=0, parallel_crowding=36, bends=4)
        candidate = {**previous, 'parallel_crowding': 54, 'label_contacts': 1, 'bends': 2}
        self.assertEqual(review_reasons(candidate, previous, {('ambiguous_wire_touch',)}),
                         ['label_contacts', 'ambiguous_wire_touch', 'increased_parallel_crowding'])
        self.assertEqual(review_reasons({**previous, 'bends': 2}, previous, set()), [])

    def test_replacement_keeps_existing_bad_approach_visible_without_blocking_new_net(self):
        a, b, c = self.state['components']
        for part in (a, b, c):
            part['pins'][0]['name'] = '1'
        self.state['wires'] = [wire('old', [(27, 69), (27, 87), (63, 87)], 'C', 'tap')]
        self.state['wires'][0]['target'].update(component_id=None, ref=None)
        result = plan_unwired_sheet(self.state, {'new': [('A', '1'), ('B', '1')]}, set(),
                                   lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []},
                                   replacing=True)
        self.assertEqual(result['existing_layout_issues']['wrong_pin_approaches'], 1)
        self.assertIsNotNone(result['recommended'])
        self.assertEqual(review_reasons(result['baseline'], None,
                                       {('wrong_pin_approaches', 'planned:0', 'A')}, replacing=True),
                         ['wrong_pin_approaches'])

    def test_unwired_planner_tries_block_moves_and_reports_blocked_recommendations(self):
        self.state['wires'] = []
        for part in self.state['components']:
            part['pins'][0]['name'] = '1'

        def label_collision(_parts, wires):
            return {'issues': [{'kind': 'wire_overlaps_label', 'severity': 'warning', 'wire': w['id']}
                               for w in wires if w['id'].startswith('planned:')]}

        result = plan_unwired_sheet(self.state, {'bus': [('B', '1'), ('A', '1'), ('C', '1')]},
                                   {'A', 'C'}, lambda *_: False, lambda a, b, _: [a, b], label_collision,
                                   blocks={'inputs': ['A', 'C'], 'target': ['B']})
        self.assertTrue(any(len(c['moves']) == 2 for c in result['candidates']))
        self.assertIsNone(result['recommended'])
        self.assertTrue(result['tradeoffs'])
        self.assertTrue(all('wire_overlaps_label' in c['reasons'] for c in result['tradeoffs']))

    def test_shared_package_units_are_planned_by_label_and_moved_by_native_id(self):
        a, b, c = self.state['components']
        for part, label in ((a, 'U1A'), (c, 'U1B')):
            part.update(ref='U1', labels=[{'kind': 'reference', 'text': label}])
            part['pins'][0]['name'] = 'OUT'
        b['pins'][0]['name'] = 'IN'
        self.state['wires'][0]['source']['ref'] = 'U1'
        state, identifiers = sheet_unit_references(self.state)
        self.assertEqual([part['ref'] for part in state['components']], ['U1A', 'B', 'U1B'])
        self.assertEqual(state['wires'][0]['source']['ref'], 'U1A')
        self.assertEqual(self.state['wires'][0]['source']['ref'], 'U1')
        plan, _ = plan_sheet_layout(state, {'gate': ['U1B']}, ['U1A'], None,
                                    lambda *_: False, lambda a, b, _: [a, b], lambda *_: {'issues': []})
        self.assertIn('baseline', plan)
        edits = placement_operations(state, {'moves': {'U1B': (9, 0)}, 'routes': []}, identifiers)
        self.assertEqual(edits[0]['arguments']['component_ref'], 'C')

    def test_recommends_better_routing_without_editing_original_state(self):
        result, canvas = plan_sheet_layout(
            self.state, {'output': ['B']}, [], (180, 108), lambda *_: False,
            lambda a, b, _: [a, b], lambda *_: {'issues': []})
        selected = next(c for c in result['candidates'] if c['name'] == result['recommended'])
        self.assertEqual(selected['moves'], {'B': (-27, -18)})
        self.assertEqual(selected['metrics']['bends'], 0)
        self.assertEqual(canvas['arguments'], {'width': 180, 'height': 108})
        self.assertEqual(self.state['page']['width'], 162)
        self.assertEqual(self.state['wires'][0]['target']['y'], 36)

    def test_infers_a_bank_from_native_ids_and_shared_peers(self):
        a, b, c = self.state['components']
        a.update(ref='SW1')
        c.update(ref='SW2')
        a['pins'][0]['name'] = c['pins'][0]['name'] = 'OUT'
        b.update(ref='MUX')
        b['pins'][0]['name'] = 'D0'
        original = self.state['wires'][0]
        original['source'].update(ref='SW1', pin='OUT')
        original['target'].update(ref='MUX', pin='D0')
        second = wire('c-b', [(27, 69), (90, 69)], 'C', 'B')
        second['source'].update(ref='SW2', pin='OUT')
        second['target'].update(ref='MUX', pin='D1', id='B:D1')
        self.state['wires'].append(second)
        self.state['components'].append({'id': 'power', 'ref': '0', 'pins': [{'name': '1'}]})
        blocks, locked = infer_layout_blocks(self.state)
        self.assertEqual(blocks, {'SW1': ['SW1', 'SW2'], 'MUX': ['MUX']})
        self.assertEqual(locked, ['0'])

    def test_routing_window_contains_a_competing_wire_from_another_block(self):
        self.state['components'] = []
        self.state['wires'] = [
            wire('signal', [(18, 54), (108, 54)], 'IN', 'IC'),
            wire('feedback', [(72, 18), (72, 90)], 'OUT', 'RESET'),
        ]
        window, = routing_neighborhoods(self.state, {'input': ['IN', 'IC']})
        self.assertEqual(window, {'signal', 'feedback'})
        channels = shared_channel_options(self.state, window)
        for ident, options in channels.items():
            self.assertTrue(options)
            self.assertTrue(all(x0 == x1 or y0 == y1 for path in options for
                                (x0, y0), (x1, y1) in zip(path, path[1:])), ident)

    def test_compacts_empty_bus_space_without_moving_a_locked_component(self):
        self.state['wires'] = [wire('bus', [(27, 18), (135, 18)], 'A', 'B')]
        self.state['components'][1]['body_bounds'] = dict(left=144, top=9, right=153, bottom=27)
        options = compact_corridors(self.state, {'A', 'C'})
        best = options[0]
        self.assertEqual(best['moves'], {'A': (54, 0), 'C': (54, 0)})
        self.assertEqual(best['routes'][0]['points'], [dict(x=81, y=18), dict(x=135, y=18)])
        self.state['texts'] = [{'bounds': dict(left=15, top=36, right=66, bottom=45)}]
        self.assertEqual(compact_corridors(self.state, {'A', 'C'}), [])

    def test_composes_final_routes_with_moves_relative_to_the_original(self):
        first = {'moves': {'B': (9, -18)}, 'junction_moves': {'j': (9, 0)},
                 'routes': [{'wire_id': 'wire', 'points': [dict(x=9, y=18)]}]}
        final_route = {'wire_id': 'wire', 'points': [dict(x=27, y=18)]}
        second = {'moves': {'B': (18, 0), 'C': (9, 0)}, 'junction_moves': {'j': (18, 0)},
                  'routes': [final_route]}
        self.assertEqual(compose_sheet_edits(first, second), {
            'moves': {'B': (27, -18), 'C': (9, 0)},
            'junction_moves': {'j': (27, 0)},
            'routes': [final_route],
        })


class LocalRoutingTest(TestCase):
    def test_finds_compatible_pair_when_either_edited_route_alone_would_overlap(self):
        def intersects(a, b, box):
            if a['x'] == b['x']:
                return (box['left'] < a['x'] < box['right'] and
                        max(min(a['y'],b['y']),box['top']) < min(max(a['y'],b['y']),box['bottom']))
            return (box['top'] < a['y'] < box['bottom'] and
                    max(min(a['x'],b['x']),box['left']) < min(max(a['x'],b['x']),box['right']))

        a = wire('a', [(9,27),(18,27),(18,72),(27,72),(27,27),(99,27)])
        b = wire('b', [(9,63),(36,63),(36,54),(90,54),(90,63),(99,63)])
        options = {'a': [[(9,27),(36,27),(36,54),(81,54),(81,27),(99,27)]],
                   'b': [[(9,63),(18,63),(18,72),(27,72),(27,63),(99,63)]]}
        state = {'wires':[a,b], 'components':[{'id':'obstacle','body_bounds':dict(left=54,right=63,top=18,bottom=36)}],
                 'page':{'bounds':dict(left=0,top=0,right=108,bottom=90)}}
        with patch('multisim_unified_mcp.wiring.local_channel_paths', return_value=()):
            result = plan_local_routing(state,intersects,{'a','b'},options)
        best, = result['alternatives']
        self.assertEqual({edit['wire_id'] for edit in best['changes']}, {'a','b'})
        self.assertEqual(best['metrics']['distinct_overlap'], 0)
        self.assertEqual(best['metrics']['symbol_clearance_violations'], 0)
        self.assertGreater(result['baseline']['symbol_clearance_violations'], 0)

    def test_joint_preview_compares_with_fixed_route_and_leaves_locked_parts_alone(self):
        from copy import deepcopy

        a = wire('a', [(18,27),(36,27),(36,45),(81,45)], 'U1','U2')
        b = wire('b', [(18,81),(81,81)])
        state = {'wires':[a,b], 'components':[
            {'id':'U1','ref':'U1','body_bounds':dict(left=0,top=18,right=9,bottom=36)},
            {'id':'U2','ref':'U2','body_bounds':dict(left=90,top=36,right=99,bottom=54)},
        ], 'page':{'bounds':dict(left=0,top=0,right=108,bottom=99)}}
        before = deepcopy(state)

        def no_route(*_):
            raise ValueError('No extra route')

        result = plan_local_placement(state,lambda *_: False,no_route,['U2'],extra_wire_ids=['b'],
                                      candidates={'align':{'U2':(0,-18)}})
        self.assertEqual(result['recommended'],'align')
        self.assertEqual(result['fixed']['metrics']['local']['bends'],2)
        candidate, = result['candidates']
        self.assertEqual(candidate['metrics']['local']['bends'],0)
        self.assertEqual(candidate['routes'],[{'wire_id':'a','points':[{'x':18,'y':27},{'x':81,'y':27}]}])
        self.assertEqual(state,before)
        def check_labels(parts, _wires):
            part = next(part for part in parts if part['ref'] == 'U2')
            return {'issues': [{'kind': 'label_overlap', 'label_id': 'U2-label', 'other_component': 'U1'}]
                    if part['body_bounds']['top'] == 18 else []}

        collision = plan_local_placement(
            state, lambda *_: False, no_route, ['U2'], extra_wire_ids=['b'],
            candidates={'align': {'U2': (0, -18)}}, check_layout=check_labels,
        )
        self.assertIsNone(collision['recommended'])
        candidate, = collision['candidates']
        self.assertEqual(candidate['reason'], 'Placement would introduce a label overlap')
        self.assertNotIn('routes', candidate)
        with self.assertRaisesRegex(ValueError,'explicitly unlocked'):
            plan_local_placement(state,lambda *_: False,no_route,['U2'],extra_wire_ids=['b'],
                                 candidates={'move_locked':{'U1':(9,0)}})

    def test_large_placement_scores_all_routes_without_combinatorial_search(self):
        a = wire('a', [(18,27),(36,27),(36,45),(81,45)], 'U1','U2')
        neighbors = [wire(str(i), [(18,81+i*18),(81,81+i*18)]) for i in range(16)]
        state = {'wires': [a, *neighbors], 'components': [
            {'id':'U1','ref':'U1','body_bounds':dict(left=0,top=18,right=9,bottom=36)},
            {'id':'U2','ref':'U2','body_bounds':dict(left=90,top=36,right=99,bottom=54)},
        ], 'page': {'bounds': dict(left=0,top=0,right=108,bottom=384)}}
        result = plan_local_placement(state, lambda *_: False, lambda a, b, _: [a, b], ['U2'],
                                      extra_wire_ids=[w['id'] for w in neighbors],
                                      candidates={'align': {'U2': (0,-18)}})
        self.assertEqual(len(result['selected_wire_ids']), 17)
        self.assertFalse(result['fixed']['rerouting_searched'])
        self.assertEqual(result['recommended'], 'align')
        self.assertEqual(result['candidates'][0]['metrics']['local']['bends'], 0)


class GroupLayoutTest(TestCase):
    def test_preview_first_aligns_bodies_then_uses_uniform_label_offsets(self):
        def part(ref, x, y):
            return {'id': ref, 'ref': ref, 'body_bounds': dict(left=x, right=x+9, top=y, bottom=y+9),
                    'labels': [{'id': ref+'-ref', 'kind': 'reference', 'text': ref,
                                'bounds': dict(left=x, right=x+10, top=y-10, bottom=y-4)}]}

        state = {'page': {'bounds': dict(left=0, top=0, right=100, bottom=180)}, 'wires': [],
                 'components': [part('K1', 36, 18), part('K2', 36, 54), part('K3', 45, 99)]}
        refs = {'K1', 'K2', 'K3'}
        first = plan_component_group(state, refs, 'column', lambda *_: False, spacing=36)
        self.assertEqual(first['component_moves'], [{'component_ref': 'K3', 'ref': 'K3', 'dx': -9, 'dy': -9}])
        self.assertEqual(first['label_moves'], [])
        state['components'][-1] = part('K3', 36, 90)
        final = plan_component_group(state, refs, 'column', lambda *_: False, spacing=36)
        coordinates = [(item['x'], item['y']) for item in final['label_moves']]
        self.assertEqual(len(set(x for x, _ in coordinates)), 1)
        self.assertEqual([b[1]-a[1] for a,b in zip(coordinates, coordinates[1:])], [36, 36])


class PlacementComparisonTest(TestCase):
    def test_generates_distinct_module_placements_from_parallel_native_branches(self):
        def part(ref, left, top, right, bottom):
            return {'id': ref, 'ref': ref, 'body_bounds': dict(left=left, top=top, right=right, bottom=bottom)}

        parts = [part('DRIVE', 27, 99, 63, 144), part('SENSE', 198, 90, 234, 135),
                 part('TAP_B', 108, 36, 135, 54), part('TAP_A', 72, 36, 99, 54)]
        wires = []
        for index, (tap, x, y) in enumerate((('TAP_B', 117, 108), ('TAP_A', 81, 126))):
            joint = f'j{index}'
            out = wire(f'out{index}', [(72,y), (144,y)], 'DRIVE', joint)
            receive = wire(f'in{index}', [(144,y), (189,y)], joint, 'SENSE')
            branch = wire(f'tap{index}', [(144,y), (x,y), (x,63)], joint, tap)
            for item, end in ((out, 'target'), (receive, 'source'), (branch, 'source')):
                item[end].update(ref=None, component_id=None)
            out['source'].update(id=f'op{index}', pin=f'out{index}')
            receive['target'].update(id=f'ip{index}', pin=f'in{index}')
            wires.extend((out, receive, branch))

        state = {'components': parts, 'wires': wires}
        refs = {p['ref'] for p in parts}
        proposals, lanes = module_placement_proposals(state, refs)
        self.assertEqual([lane['tap'] for lane in lanes], ['TAP_B', 'TAP_A'])
        ordered = next(item for item in proposals if item['name'] == 'ordered_indicator_bank')
        reversed_order = next(item for item in proposals if item['name'] == 'ordered_indicator_bank_reversed')
        self.assertLess(ordered['tracks']['tap0'], ordered['tracks']['tap1'])
        self.assertGreater(reversed_order['tracks']['tap0'], reversed_order['tracks']['tap1'])
        self.assertTrue(all(joint in ordered['moves'] for joint in ('j0', 'j1')))

        extra = wire('extra', [(144,108),(252,108)], 'j0', 'OUTSIDE')
        extra['source'].update(ref=None, component_id=None)
        state['wires'].append(extra)
        self.assertEqual(module_placement_proposals(state, refs), ([], []))

    def test_uses_symbol_pin_side_when_old_route_approaches_from_the_wrong_side(self):
        state = {'page': {'bounds': dict(left=0, top=0, right=108, bottom=108)}, 'components': [
            {'id': 'U1', 'ref': 'U1', 'body_bounds': dict(left=0, top=9, right=9, bottom=27)},
            {'id': 'U2', 'ref': 'U2', 'body_bounds': dict(left=81, top=27, right=99, bottom=45)},
        ], 'wires': [wire('out', [(18,18),(72,18),(72,36),(63,36)], 'U1', 'U2')]}
        result = compare_placements(state, [{'name': 'aligned', 'moves': {'U2': (0, -18)}}],
                                    lambda *_: False, lambda start, end, _: [start, end])
        self.assertEqual(result['baseline']['wrong_pin_approaches'], 1)
        self.assertEqual(result['candidates'][0]['metrics']['wrong_pin_approaches'], 0)
        self.assertEqual(result['candidates'][0]['routes'][0]['points'], [{'x': 18, 'y': 18}, {'x': 63, 'y': 18}])

    def test_moves_a_junction_and_keeps_both_incident_routes_attached(self):
        left = wire('left', [(9, 18), (45, 18)], target_id='joint')
        right = wire('right', [(45, 18), (90, 18)], source_id='joint')
        left['target'].update(ref=None, component_id=None)
        right['source'].update(ref=None, component_id=None)
        state = {'page': {'bounds': dict(left=0, top=0, right=108, bottom=108)},
                 'components': [], 'wires': [left, right]}
        result = compare_placements(state, [{'name': 'shift', 'moves': {'joint': (9, 0)}}],
                                    lambda *_: False, lambda start, end, _: [start, end])
        candidate, = result['candidates']
        self.assertEqual(candidate['junction_moves'], {'joint': (9, 0)})
        self.assertEqual(candidate['routes'][0]['points'][-1], {'x': 54, 'y': 18})
        self.assertEqual(candidate['routes'][1]['points'][0], {'x': 54, 'y': 18})

    def test_ranks_moves_against_baseline_and_rejects_body_overlap_without_mutating_state(self):
        from copy import deepcopy

        def part(ref, left, top):
            return {'id': ref, 'ref': ref, 'body_bounds': dict(left=left, top=top, right=left+9, bottom=top+9)}

        state = {'page': {'bounds': dict(left=0, top=0, right=100, bottom=100)},
                 'components': [part('U1', 9, 18), part('U2', 63, 36)],
                 'wires': [wire('out', [(18, 18), (36, 18), (36, 36), (63, 36)], 'U1', 'U2')]}
        original = deepcopy(state)
        proposals = [dict(name='aligned', moves={'U2': (0, -18)}),
                     dict(name='away', moves={'U2': (0, 18)}),
                     dict(name='collision', moves={'U2': (-54, -18)})]

        def no_extra_route(*_):
            raise ValueError('No upstream route found')

        result = compare_placements(state, proposals, lambda *_: False, no_extra_route)
        self.assertEqual(result['recommended'], 'aligned')
        self.assertEqual(result['ranked'], ['aligned', 'away'])
        self.assertEqual(result['baseline']['bends'], 2)
        self.assertEqual(result['candidates'][0]['routes'][0]['points'], [{'x': 18, 'y': 18}, {'x': 63, 'y': 18}])
        self.assertEqual(result['candidates'][2]['placement_conflicts'], ['U1 / U2'])
        self.assertEqual(state, original)

    def test_rejects_self_crossing_and_backtracking_routes(self):
        self.assertFalse(self_intersects([(9, 9), (18, 9), (18, 18), (27, 18)]))
        self.assertTrue(self_intersects([(9, 9), (18, 9), (9, 9)]))
        self.assertTrue(self_intersects([(9, 9), (18, 9), (18, 18), (9, 18), (9, 0)]))

    def test_external_route_uses_same_endpoint_and_contact_rules(self):
        old = wire('w', [(10,20),(20,20),(20,15),(35,15),(35,40),(70,40)])
        chosen = [(10,20),(50,20),(50,40),(70,40)]
        def blocked(a, b, _box):
            return a['x'] == b['x'] != 50 and a['y'] < 25 < b['y']

        state = {'wires': [old], 'components': [{'body_bounds': {}}],
                 'page': {'bounds': dict(left=0, top=0, right=100, bottom=100)}}
        wrong = [(10,20),(50,20),(50,40),(69,40)]
        self.assertEqual(plan_shorter_wires(state, blocked, extra_routes={'w': [wrong]}), [])
        result, = plan_shorter_wires(state, blocked, extra_routes={'w': [chosen]})
        self.assertEqual(result['points'], [{'x': x, 'y': y} for x,y in chosen])

    def test_rejects_hugging_its_own_symbol_and_clears_the_preset_lead(self):
        def intersects(a, b, box):
            if a['x'] == b['x']:
                return (box['left'] < a['x'] < box['right'] and
                        max(min(a['y'],b['y']),box['top']) < min(max(a['y'],b['y']),box['bottom']))
            return (box['top'] < a['y'] < box['bottom'] and
                    max(min(a['x'],b['x']),box['left']) < min(max(a['x'],b['x']),box['right']))

        feedback = wire('feedback', [(90,63),(108,63),(108,36),(18,36),(18,54),(36,54)])
        feedback['source']['component_id'] = feedback['target']['component_id'] = 'U1'
        component = {'id':'U1', 'ref':'U1', 'body_bounds':dict(left=45,top=36,right=81,bottom=81),
                     'pins':[{'id':'preset','x':63,'y':18}]}
        state = {'wires':[feedback], 'components':[component],
                 'page':{'bounds':dict(left=0,top=0,right=117,bottom=99)}}
        warning, = wire_body_clearance_issues([component], [feedback], intersects)
        self.assertEqual((warning['kind'],warning['component']), ('wire_symbol_clearance','U1'))
        plan, = plan_shorter_wires(state, intersects)
        self.assertLess(min(p['y'] for p in plan['points']), component['pins'][0]['y'])
        self.assertEqual((plan['clearance_violations_before'],plan['clearance_violations_after']), (1,0))
        self.assertEqual(wire_body_clearance_issues([component],[{**feedback,'points':plan['points']}],intersects), [])
        edge_pin = wire('edge_pin', [(18,54),(45,54)])
        edge_pin['target']['component_id'] = 'U1'
        self.assertEqual(wire_body_clearance_issues([component],[edge_pin],intersects), [])


class LabelHintsTest(TestCase):
    def test_suggests_clear_in_page_location_for_reported_label_only(self):
        def box(left, top, right, bottom):
            return dict(left=left, top=top, right=right, bottom=bottom)

        state = {'page': {'bounds': box(0, 0, 100, 100)}, 'wires': [], 'components': [
            {'id': 'u1', 'ref': 'U1', 'body_bounds': box(15, 25, 40, 50), 'labels': [
                {'id': 'ref', 'text': 'U1', 'kind': 'reference', 'bounds': box(20, 20, 30, 28)},
                {'id': 'value', 'text': 'IC', 'kind': 'value', 'bounds': box(20, 10, 30, 18)},
            ]},
        ]}
        hint, = label_move_hints(state, [{'kind': 'label_overlap', 'label_id': 'ref'}], lambda *_: False)
        self.assertEqual((hint['kind'], hint['x'], hint['y']), ('reference', 13, 18))


class ParallelTrunkTest(TestCase):
    def setUp(self):
        parts = []
        for ref, x in (('R1', 45), ('R2', 81), ('R3', 117)):
            parts.append({'ref': ref, 'body_bounds': dict(left=x-4, right=x+4, top=90, bottom=108),
                          'pins': [dict(id=ref+'pin', name='1', x=x, y=81)]})
        wires = [wire('feed', [(9,27),(27,27)], 'feed_joint','j1',False),
                 wire('spine', [(27,27),(63,27)], 'j1','j2',False),
                 wire('a', [(27,27),(27,45),(45,45),(45,81)], 'j1','R1pin',False),
                 wire('b', [(63,27),(63,54),(81,54),(81,81)], 'j2','R2pin',False),
                 wire('c', [(63,27),(63,18),(117,18),(117,81)], 'j2','R3pin',False)]
        for w in wires:
            for end in (w['source'], w['target']):
                end['ref'] = next((part['ref'] for part in parts if end['id'] == part['ref']+'pin'), None)
        self.state = {'wires': wires, 'components': parts,
                      'page': {'bounds': dict(left=0, top=0, right=135, bottom=117)}}
        self.loads = {'R1':'1','R2':'1','R3':'1'}

    def test_rebuilds_staggered_routes_as_one_trunk_without_reconnecting_endpoints(self):
        result = plan_parallel_trunk(self.state, self.loads, lambda *_: False)
        self.assertEqual(result['trunk_y'], 27)
        self.assertEqual((result['bends_before'], result['bends_after']), (6,1))
        self.assertEqual(result['junction_moves'], [dict(junction_id='j1', x=45, y=27), dict(junction_id='j2', x=81, y=27)])
        routes = {r['wire_id']: r['points'] for r in result['routes']}
        self.assertEqual(routes['a'], [{'x':45, 'y':27}, {'x':45, 'y':81}])
        self.assertEqual(routes['c'], [{'x':81, 'y':27}, {'x':117, 'y':27}, {'x':117, 'y':81}])
        self.assertLess(result['length_after'], result['length_before'])

    def test_rejects_separate_networks_and_trunk_blocked_by_another_pin(self):
        blocker = {'id':'unrelated', 'name':'1', 'x':54, 'y':27}
        self.state['components'].append({'ref':'X', 'body_bounds':dict(left=50,right=58,top=4,bottom=18), 'pins':[blocker]})
        blocked = plan_parallel_trunk(self.state, self.loads, lambda *_: False, trunk_y=27)
        self.assertIn('reason', blocked)
        self.state['wires'].pop()
        rejected = plan_parallel_trunk(self.state, self.loads, lambda *_: False)
        self.assertIn('not on the same', rejected['reason'])

    def test_rehomes_loads_on_retained_same_net_main_and_rejects_foreign_main(self):
        main = wire('main', [(9,27),(9,9),(126,9)], 'feed_joint','upstream',False)
        for value in (main['source'],main['target']):
            value['ref'] = None
        self.state['wires'].append(main)
        result = plan_parallel_trunk(self.state, self.loads, lambda *_: False, reuse_existing=True)
        self.assertEqual(result['trunk_wire_id'], 'main')
        self.assertEqual((result['trunk_y'],result['bends_after']), (9,0))
        edits = result['operations']
        self.assertEqual({e['arguments']['object_id'] for e in edits if e['operation']=='delete_object'},
                         {'feed','spine','a','b','c'})
        splits = [e['arguments']['wire_id'] for e in edits if e['operation']=='split_wire']
        self.assertEqual(splits, ['main', {'$ref':'tap0.wire_ids.1'}, {'$ref':'tap1.wire_ids.1'}])
        main['source']['id'] = 'unrelated'
        self.assertIn('reason', plan_parallel_trunk(self.state, self.loads, lambda *_: False, reuse_existing=True))


class SharedTrunkTest(TestCase):
    def setUp(self):
        self.wires = [
            wire('a', [(9,9),(9,27),(54,27)], source_id='root'),
            wire('b', [(63,54),(9,54),(9,9)], target_id='root'),
            wire('c', [(9,9),(9,72),(81,72)], source_id='root'),
        ]

    def test_factors_nested_fanout_and_supports_reverse_wires(self):
        changes, edits = plan_shared_trunks({'components': [], 'wires': self.wires})
        self.assertEqual([c['junction'] for c in changes], [{'x': 9, 'y': 27}, {'x': 9, 'y': 54}])
        self.assertEqual(sum(c['length_removed'] for c in changes), 63)
        self.assertEqual(edits[0]['operation'], 'split_wire')
        self.assertEqual(edits[1]['operation'], 'delete_object')
        self.assertEqual(edits[2]['arguments']['target']['pin'], '1')

    def test_does_not_place_a_junction_on_an_unrelated_wire(self):
        stranger = wire('other', [(0,27),(8,27),(9,27),(9,45)])
        result = plan_shared_trunks({'components': [], 'wires': [*self.wires, stranger]})
        self.assertEqual(result, ([], []))

    def test_ignores_user_named_wires_and_off_grid_corners(self):
        named = [{**w, 'user_named': True} for w in self.wires[:2]]
        self.assertEqual(plan_shared_trunks({'components': [], 'wires': [*named, self.wires[2]]}), ([], []))
        off_grid = wire('d', [(9,9),(9,22),(81,22)], source_id='root')
        self.assertEqual(plan_shared_trunks({'components': [], 'wires': [self.wires[0], off_grid]}), ([], []))

    def test_overlap_diagnostics_use_connector_membership(self):
        separate = wire('other', [(9,15),(9,23)])
        issues = wire_overlaps([self.wires[0],self.wires[1],separate])
        self.assertEqual({i['kind'] for i in issues}, {'shared_wire_segment', 'distinct_wires_overlap'})
        self.assertEqual(len(terminal_groups([self.wires[0],self.wires[1],separate])), 2)


class AlignmentTest(TestCase):
    def test_aligns_a_part_only_if_the_other_attached_routes_allow_it(self):
        state = {
            'components': [{'id': 'part', 'ref': 'U2', 'body_bounds': {'left': 0, 'top': 9, 'right': 8, 'bottom': 27}}],
            'page': {'bounds': {'left': 0, 'top': 0, 'right': 100, 'bottom': 100}},
            'wires': [wire('logic', [(9,18),(27,18),(27,36),(63,36)], source_id='part')],
        }
        hint, = pin_alignment_hints(state, {'U2'})
        self.assertEqual((hint['dx'], hint['dy'], hint['estimated_bends_removed']), (0,18,2))
        state['wires'].append(wire('already_straight', [(9,18),(81,18)], source_id='part'))
        self.assertEqual(pin_alignment_hints(state, {'U2'}), [])
