"""Score native placement against connections that have not been drawn yet."""

from collections import Counter, defaultdict
from itertools import combinations

from .layout_workflow import checked_layout_issues
from .sheet_layout import block_proposals
from .sheet_routing import routing_neighborhoods, shared_channel_options
from .wiring import (
    PLACEMENT_METRICS, compare_placements, facing_pin_moves, normalized, pin_exit, plan_local_routing,
    preview_route_state, repeated_crossing_issues,
)


def review_reasons(metrics, baseline, new_issues, *, replacing=False):
    unsafe = ('wrong_pin_approaches', 'distinct_overlap', 'body_clearance_contacts', 'label_contacts')
    reasons = [] if replacing else [key for key in unsafe if metrics[key]]
    reasons.extend(sorted({issue[0] for issue in new_issues if replacing or issue[0] in {
        'ambiguous_wire_touch', 'wire_overlaps_label', 'wire_crosses_component',
    }}))
    if baseline and metrics['parallel_crowding'] > baseline['parallel_crowding']:
        reasons.append('increased_parallel_crowding')
    if baseline and metrics.get('repeated_crossings', 0) > baseline.get('repeated_crossings', 0):
        reasons.append('increased_repeated_crossings')
    return reasons


def plan_unwired_sheet(state, planned_nets, movable, intersects, orthogonal_path, check_layout, blocks=None,
                      *, replacing=False, budget=None):
    parts = {part['ref']: part for part in state['components']}
    connected = {wire[side]['id'] for wire in state['wires'] for side in ('source', 'target')}
    seen = set(connected)
    hypothetical = []
    alignments = {}

    def resolve(ref, name):
        part = parts.get(ref)
        found = [pin for pin in part['pins'] if pin['name'] == name] if part else []
        if len(found) != 1:
            raise ValueError(f'Unknown or ambiguous planned pin: {ref}.{name}')
        pin, = found
        if pin['id'] in seen:
            raise ValueError(f'Planned pin must be free and appear in only one net: {ref}.{name}')
        seen.add(pin['id'])
        return {**pin, 'ref': ref, 'pin': name, 'component_id': part['id']}

    for name, specs in planned_nets.items():
        if len(specs) < 2:
            raise ValueError(f'Planned net {name} needs at least two pins')
        source, *targets = [resolve(*spec) for spec in specs]
        for target in targets:
            a, b = (source['x'], source['y']), (target['x'], target['y'])
            seed = normalized([a, (b[0], a[1]), b])
            hypothetical.append({'id': f'planned:{len(hypothetical)}', 'net': name,
                                 'source': source, 'target': target,
                                 'points': [dict(x=x, y=y) for x,y in seed]})
            if len(targets) != 1:
                continue
            for pin, other in ((source, target), (target, source)):
                ref = pin['ref']
                if ref not in movable or len(parts[ref]['pins']) != 1:
                    continue
                exit_side = pin_exit(pin, parts[ref]['body_bounds'])
                other_side = pin_exit(other, parts[other['ref']]['body_bounds'])
                if exit_side == (1, 0) and other_side == (-1, 0) and pin['x'] < other['x']:
                    dy = other['y'] - pin['y']
                    if dy % 9 == 0 and abs(dy) <= 144:
                        alignments[ref] = dy

    if not hypothetical:
        raise ValueError('Provide at least one planned net')

    # Compare both aligned positions and nearby staggered ones. Adjacent pin rows can
    # be closer than two switch bodies, so aligning both in one column may fail.
    moves = {'current': {}}
    for ref, dy in alignments.items():
        for dx in (0, -45, 45):
            if dx or dy:
                moves[f'{ref}:align:{dx}'] = {ref: (dx, dy)}
    multi_pin_refs = {ref for ref in movable if len(parts[ref]['pins']) > 1}
    for ref, (dx, dy) in facing_pin_moves(state['components'], hypothetical, multi_pin_refs)[:6]:
        moves[f'{ref}:align_pins:{dx}:{dy}'] = {ref: (dx, dy)}
    nearby = []
    for (first, dy), (second, other_dy) in combinations(alignments.items(), 2):
        a, b = parts[first]['pins'][0], parts[second]['pins'][0]
        gap = abs((a['y'] + dy) - (b['y'] + other_dy))
        if gap <= 36 and abs(a['x'] - b['x']) <= 144:
            nearby.append((gap, abs(a['y'] - b['y']), first, dy, second, other_dy))
    for _, _, first, dy, second, other_dy in sorted(nearby)[:4]:
        for ref, offset, neighbor, neighbor_offset in ((first, dy, second, other_dy), (second, other_dy, first, dy)):
            for step in (-45, 45):
                moves[f'{ref}+{neighbor}:stagger:{step}'] = {ref: (0, offset), neighbor: (step, 0)}
                moves[f'{ref}+{neighbor}:align:{step}'] = {ref: (0, offset), neighbor: (step, neighbor_offset)}
                for spacing in (-36, 36):
                    moves[f'{ref}+{neighbor}:space:{step}:{spacing}'] = {
                        ref: (0, offset), neighbor: (step, neighbor_offset + spacing),
                    }
    planned_ids = {wire['id']: wire for wire in hypothetical}
    combined = {**state, 'wires': [*state['wires'], *hypothetical]}
    if blocks:
        connected_refs = {wire[key]['ref'] for wire in hypothetical for key in ('source', 'target')}
        relevant_blocks = {name: refs for name, refs in blocks.items() if set(refs) & connected_refs}
        if relevant_blocks:
            proposals = block_proposals(combined, relevant_blocks, set(parts) - movable)
            group_moves = [proposal for proposal in proposals if len(proposal['moves']) >= 2]
            for proposal in group_moves[:6]:
                moves[proposal['name']] = proposal['moves']
            # Test a corridor move together with the port alignment it may enable.
            for proposal in group_moves[:3]:
                offsets = proposal['moves']
                for ref, dy in list(alignments.items())[:3]:
                    if ref not in offsets and dy:
                        moves[f"{proposal['name']} + {ref}:align"] = {**offsets, ref: (0, dy)}
    from .drawing_review import layered_trials, route_cost, supply_trials
    moves.update(supply_trials(parts, combined['wires'], movable))
    if not replacing and not state['wires']:
        moves.update(layered_trials(parts, hypothetical, movable, state['page']['bounds']))
    drafts = [{'name': name, 'moves': offsets, 'reroute': planned_ids, 'sheet_routing': True,
               'prefer_label_clearance': True}
              for name, offsets in moves.items()]
    # Try different allocation orders. The first route through a bank can decide
    # whether a later route gets a clear channel or must double back.
    feeder_ids = {wire['id'] for wire in hypothetical if len(planned_nets[wire['net']]) > 2}
    switch_ids = {wire['id'] for wire in hypothetical if wire['source']['ref'] in alignments}
    evaluated = []
    orders = (('', hypothetical), (' + reverse', hypothetical[::-1]),
                          (' + inputs_first', sorted(hypothetical, key=lambda w: w['id'] not in switch_ids)),
                          (' + feeders_first', sorted(hypothetical, key=lambda w: w['id'] not in feeder_ids)))
    from .layout_search import gate_trials, orient, routing_order
    if budget:
        drafts[0]['priority_routing'] = True
        drafts.sort(key=lambda d: (d['name'] != 'current', not d['name'].startswith('signal_flow_')))
        drafts[1:1] = [{**drafts[0], **trial, 'reroute': list(dict.fromkeys([*planned_ids, *trial['reroute']]))}
                       for trial in gate_trials(combined, movable)]
        orders = (('', routing_order(hypothetical)), (' + original', hypothetical), *orders[1:])
    visited = set()
    for index, (suffix, order) in enumerate(orders):
        if index and budget and budget.expired(.75):
            break
        signature = tuple(wire['id'] for wire in order)
        if signature in visited:
            continue
        visited.add(signature)
        state_for_order = {**state, 'wires': [*state['wires'], *order]}
        scope = drafts
        if index:
            best = sorted((candidate for candidate in evaluated[:len(drafts)] if 'metrics' in candidate), key=lambda candidate:
                          tuple(candidate['metrics'][key] for key in PLACEMENT_METRICS))
            names = {candidate['name'] for candidate in best[:12]}
            scope = [draft for draft in drafts if draft['name'] == 'current' or draft['name'] in names]
        variants = [{**draft, 'name': draft['name'] + suffix,
                     'priority_routing': not index and draft.get('priority_routing', False)} for draft in scope]
        fraction = .70 if not budget else (.5 if not index else .75)
        evaluated.extend(compare_placements(state_for_order, variants, intersects, orthogonal_path,
                                             budget=budget, fraction=fraction)['candidates'])
    def switch_bends(item):
        total = 0
        for route in item['planned_routes']:
            if route['source'][0] in alignments:
                total += len(route['points']) - 2
        return total

    def rank(item):
        metrics = item['metrics']
        return (tuple(metrics[key] for key in (*PLACEMENT_METRICS[:4], 'label_contacts', 'repeated_crossings', 'parallel_crowding',
                                               'point_contacts', 'bends', 'length')), len(item['moves']))

    # Use the same joint-routing lane search as the connected-sheet planner. A
    # receiver's power and data paths compete for space even before they exist.
    receiver_wires = defaultdict(set)
    for wire in hypothetical:
        receiver_wires[wire['target']['ref']].add(wire['id'])
    banks = {ref: [ref] for ref, ids in receiver_wires.items() if len(ids) >= 2}
    seeds = sorted((candidate for candidate in evaluated if 'metrics' in candidate), key=rank)[:3]
    for seed in seeds:
        if budget and budget.expired(.9):
            break
        initial = seed
        routes = {route['wire_id']: route for route in seed['routes']}
        drawing = preview_route_state(orient(combined, seed.get('transforms')), seed['moves'], {}, routes.values())
        covered_labels = {issue[1] for issue in checked_layout_issues(drawing, check_layout, intersects)
                          if issue[0] == 'wire_overlaps_label' and issue[1] in planned_ids}
        windows = [covered_labels] if 1 <= len(covered_labels) <= 4 else []
        windows.extend(set(issue['wire_ids']) for issue in list(repeated_crossing_issues(drawing['wires']))[:2])
        windows.extend(routing_neighborhoods(drawing, banks, limit=2))
        for neighborhood in windows:
            if budget and budget.expired(.9):
                break
            window = neighborhood & planned_ids.keys()
            if not window:
                continue
            if budget:
                budget.windows += 1
            options = plan_local_routing(drawing, intersects, window,
                                         extra_routes=shared_channel_options(drawing, window),
                                         preserve_pin_clearance=True,
                                         preserve_parallel_spacing=True)['alternatives']
            if not options:
                continue
            for option in options:
                changes = option['changes']
                trial = preview_route_state(drawing, {}, {}, changes)
                metrics = compare_placements(trial, [], intersects, orthogonal_path)['baseline']
                if rank({**seed, 'metrics': metrics}) < rank(seed):
                    routes.update((route['wire_id'], route) for route in changes)
                    seed = {**seed, 'metrics': metrics, 'routes': list(routes.values())}
                    drawing = trial
                    break
        if budget and seed is initial and budget.windows >= 3:
            budget.plateaus += 1
            break
        if seed is not initial:
            evaluated.append({**seed, 'name': seed['name'] + ' + shared_channels'})

    original_issues = checked_layout_issues(state, check_layout, intersects)
    baseline = evaluated[0].get('metrics')
    for candidate in evaluated:
        candidate['planned_routes'] = []
        routes = candidate.get('routes')
        if routes is None:
            continue
        candidate['routes'] = [route for route in routes if route['wire_id'] not in planned_ids]
        drawing = preview_route_state(orient(state, candidate.get('transforms')), candidate['moves'], {}, candidate['routes'])
        if checked_layout_issues(drawing, check_layout, intersects) - original_issues:
            candidate['reason'] = 'Placement introduces issues on the current sheet'
        preview = preview_route_state(orient(combined, candidate.get('transforms')), candidate['moves'], {}, routes)
        candidate['quality'] = route_cost(preview)
        issues = checked_layout_issues(preview, check_layout, intersects)
        candidate['review_reasons'] = review_reasons(candidate['metrics'], baseline, issues - original_issues,
                                                     replacing=replacing)
        for route in routes:
            if wire := planned_ids.get(route['wire_id']):
                candidate['planned_routes'].append({'net': wire['net'], 'points': route['points'],
                    **{key: [wire[key]['ref'], wire[key]['pin']] for key in ('source', 'target')}})

    feasible = [candidate for candidate in evaluated if 'metrics' in candidate and 'reason' not in candidate
                and not candidate['review_reasons']]
    ranked = sorted(feasible, key=lambda item: (rank(item)[0][:5], switch_bends(item), item['quality']['cost'], rank(item)))
    tradeoffs = sorted((candidate for candidate in evaluated if candidate.get('review_reasons')
                        and 'reason' not in candidate), key=rank)
    return {'baseline': baseline, 'candidates': evaluated,
            **({'existing_layout_issues': dict(Counter(issue[0] for issue in original_issues))} if replacing else {}),
            'ranked': [item['name'] for item in ranked], 'recommended': ranked[0]['name'] if ranked else None,
            'tradeoffs': [{'name': item['name'], 'reasons': item['review_reasons']} for item in tradeoffs[:3]],
            'page': state['page']['bounds']}
