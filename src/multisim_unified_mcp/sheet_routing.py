"""Find groups of competing routes and give them common lanes to search."""

from collections import defaultdict
from itertools import combinations

from .wiring import (
    contacts, crossing_cluster_issues, local_placement_candidates, normalized, parallel_crowding,
    pin_exit, preview_route_state, proper_crossing, score, wire_networks,
)


def wire_competition(wires, paths, seeds=None):
    groups = wire_networks(wires)
    for first, second in combinations(wires, 2):
        a, b = first['id'], second['id']
        if seeds is not None and (a in seeds) == (b in seeds):
            continue
        if groups[first['source']['id']] == groups[second['source']['id']]:
            continue
        hits = contacts(paths[a], first, [(second, paths[b])])
        weight = sum(1 if (x, y) == (u, v) and proper_crossing(paths[a], paths[b], x, y) else 6
                     for _, x, y, u, v in hits)
        weight += (parallel_crowding(paths[a], paths[b]) + 35) // 36
        if weight:
            yield a, b, weight


def competing_wires(state, selected):
    wires = state['wires']
    paths = {w['id']: normalized((p['x'], p['y']) for p in w['points']) for w in wires}
    burden = defaultdict(int)
    for a, b, weight in wire_competition(wires, paths, selected):
        burden[b if a in selected else a] += weight
    return set(sorted(burden, key=lambda ident: (-burden[ident], ident))[:min(4, 16 - len(selected))])


def crossing_placement_candidates(state, selected, fixed_refs):
    """Find movable endpoints and nearby junctions for a selected crossing region."""
    by_id = {wire['id']: wire for wire in state['wires']}
    if not 1 <= len(selected) <= 16 or not selected <= by_id.keys():
        raise ValueError('Select 1 to 16 existing wire IDs from one crossing region')
    components, junctions = defaultdict(set), defaultdict(set)
    for wire in state['wires']:
        for end in (wire['source'], wire['target']):
            if end.get('ref'):
                components[end['ref']].add(wire['id'])
            elif not end.get('component_id'):
                junctions[end['id']].add(wire['id'])

    scope = set(selected)
    movable = []
    # Keep high-fan-out receiving parts fixed when their feeder parts can move.
    for ref, wires in sorted(components.items(), key=lambda item: (
            len(item[1] - selected), -len(item[1] & selected), item[0])):
        if ref not in fixed_refs and wires & selected and len(scope | wires) <= 16:
            movable.append(ref)
            scope |= wires
            if len(movable) == 2:
                break
    if not movable:
        return [], [], {}
    joints = sorted((ident for ident, wires in junctions.items()
                     if wires & selected and len(scope | wires) <= 16),
                    key=lambda ident: (-len(junctions[ident] & selected), ident))[:1]
    proposals = local_placement_candidates(state, set(movable), set(joints))
    plans = {item['name']: item['moves'] for item in proposals}
    if len(movable) == 2:
        a, b = movable
        for dx, dy in ((-27, 0), (27, 0), (0, -27), (0, 27)):
            plans[f'separate_{dx}_{dy}'] = {a: (dx, dy), b: (-dx, -dy)}
    if joints:
        joint = joints[0]
        for delta in (-27, 27):
            for axis in (0, 1):
                offset = (delta, 0) if axis == 0 else (0, delta)
                # One moved feeder and its nearby junction can open a channel
                # that either edit in isolation leaves blocked.
                plans[f'channel_{axis}_{delta}'] = {joint: offset, movable[0]: offset}
    combined = [name for name in plans if len(plans[name]) > 1]
    ordered = list(dict.fromkeys([*combined, *plans]))
    return movable, joints, {name: plans[name] for name in ordered[:16]}


def rank_crossing_placements(state, result):
    """Prefer an improvement to the drawing without adding bends elsewhere."""
    def crowded_points(wires):
        return sum(len(issue['points']) for issue in crossing_cluster_issues(wires))

    baseline = result['baseline']['sheet']
    baseline['crowded_crossing_points'] = crowded_points(state['wires'])
    keys = ('crowded_crossing_points', 'point_contacts', 'parallel_crowding', 'bends', 'length')
    guarded = ('symbol_clearance_violations', 'distinct_overlap', 'repeated_crossings', 'label_contacts', *keys[:-1])

    def quality(metrics):
        return tuple(metrics[key] for key in keys)

    feasible = []
    for item in [result['fixed'], *result['candidates']]:
        if 'metrics' not in item:
            continue
        drawing = preview_route_state(state, item.get('moves', {}), item.get('junction_moves', {}), item['routes'])
        metrics = item['metrics']['sheet']
        metrics['crowded_crossing_points'] = crowded_points(drawing['wires'])
        if all(metrics[key] <= baseline[key] for key in guarded) and quality(metrics) < quality(baseline):
            feasible.append(item)
    best = min(feasible, key=lambda item: quality(item['metrics']['sheet']), default=None)
    result['recommended'] = best.get('name') if best else None
    result['recommended_strategy'] = ('keep_current' if best is None else
                                      'fixed' if best is result['fixed'] else 'placement')


def routing_neighborhoods(state, blocks, limit=3):
    wires = state['wires']
    paths = {w['id']: normalized((p['x'], p['y']) for p in w['points']) for w in wires}
    owners = {ref: block for block, refs in blocks.items() for ref in refs}
    neighbors = defaultdict(dict)
    burden = defaultdict(int)
    by_block = defaultdict(set)
    positions = {wire['id']: index for index, wire in enumerate(wires)}
    for wire in wires:
        for end in (wire['source'], wire['target']):
            if end.get('ref') in owners:
                by_block[owners[end['ref']]].add(wire['id'])
    for a, b, weight in wire_competition(wires, paths):
        neighbors[a][b] = neighbors[b][a] = weight
        burden[a] += weight
        burden[b] += weight

    def order(ident):
        return -burden[ident], -score(paths[ident])[0], positions[ident]

    # Keep several independent regions in the budget. A crowded power rail or
    # feedback route can otherwise monopolize the candidate windows.
    seeds = sorted(by_block.values(), key=lambda group: (-sum(burden[i] for i in group),
                                                        min(positions[i] for i in group)))
    used = set()
    result = []
    for group in seeds:
        core = sorted(group, key=order)[:5]
        adjacent = {peer for ident in core for peer in neighbors[ident]} - set(core)
        nearby = sorted(adjacent, key=lambda i: (-sum(neighbors[i].get(c, 0) for c in core), order(i)))
        window = frozenset([*core, *nearby[:8 - len(core)]])
        if len(window) < 2 or any(len(window & old) >= min(len(window), len(old)) - 1 for old in used):
            continue
        used.add(window)
        result.append(window)
        if len(result) == limit:
            break
    return result


def shared_channel_options(state, wire_ids):
    """Generate common tracks and perimeter detours for a neighborhood of wires."""
    wires = [wire for wire in state['wires'] if wire['id'] in wire_ids]
    bodies = {part['id']: part['body_bounds'] for part in state['components']}
    ends = [w[key] for w in wires for key in ('source', 'target')]
    page = state['page']['bounds']
    bounds = [(min(p[key] for p in ends), max(p[key] for p in ends)) for key in ('x', 'y')]
    axes = [('left', 'right'), ('top', 'bottom')]
    lanes = []
    for (near, far), (edge1, edge2) in zip(bounds, axes):
        slots = {round((near + (far - near) * ratio / 8) / 9) * 9 for ratio in range(1, 8)}
        # Route outside the signals in this window, without reaching for the
        # page edge when there is a nearer open corridor.
        slots.update((near - distance) // 9 * 9 for distance in (18, 36, 54))
        slots.update((far + distance + 8) // 9 * 9 for distance in (18, 36, 54))
        lanes.append(sorted(slot for slot in slots if page[edge1] < slot < page[edge2]))
    result = {}
    for wire in wires:
        terminals = [wire[key] for key in ('source', 'target')]
        start, end = [(terminal['x'], terminal['y']) for terminal in terminals]
        leads = []
        for location, terminal in zip((start, end), terminals):
            body = bodies.get(terminal.get('component_id'))
            dx, dy = (pin_exit(terminal, body) if body else None) or (0, 0)
            leads.append((location[0] + 18 * dx, location[1] + 18 * dy))
        first, last = leads
        options = []
        for axis, tracks in enumerate(lanes):
            for track in tracks:
                left, right = [tuple(track if i == axis else v for i, v in enumerate(p)) for p in leads]
                options.append(normalized([start, first, left, right, last, end]))
                # A second leg around the window gives feedback a route when
                # the one-turn shortcut would run through the component bank.
                if bounds[axis][0] <= track <= bounds[axis][1]:
                    continue
                a, b = (1 - axis), axis
                for baseline in (min(first[a], last[a]) - 18, max(first[a], last[a]) + 18):
                    via = [(p[b], baseline) if axis == 0 else (baseline, p[b]) for p in leads]
                    corner = (track, baseline) if axis == 0 else (baseline, track)
                    options.extend((normalized([start, first, left, corner, via[1], last, end]),
                                    normalized([start, first, via[0], corner, right, last, end])))
        result[wire['id']] = options
    return result


def compact_corridors(state, movable_refs, *, margin=54):
    """Close unused space with a monotone translation on one side of a clear strip."""
    parts = state['components']
    wires = state['wires']
    notes = [note['bounds'] for note in state.get('texts', ()) if note.get('bounds')]
    paths = [[(p['x'], p['y']) for p in wire['points']] for wire in wires]
    junctions = {point['id']: (point['x'], point['y']) for wire in wires for point in (wire['source'], wire['target'])
                 if not point.get('ref') and not point.get('component_id')}
    result = []
    for axis, (low, high) in enumerate((('left', 'right'), ('top', 'bottom'))):
        boxes = {part['ref']: part.get('bounds', part['body_bounds']) for part in parts}
        intervals = [(box[low], box[high]) for box in [*boxes.values(), *notes]]
        intervals.extend((point[axis], point[axis]) for path in paths for point in path)
        if not intervals:
            continue
        intervals.sort()
        edge = intervals[0][1]
        for start, end in intervals[1:]:
            shift = int((start - edge - margin) // 9) * 9
            if shift >= 18:
                crossing = sum((a[axis] <= edge and b[axis] >= start) or
                               (b[axis] <= edge and a[axis] >= start)
                               for path in paths for a, b in zip(path, path[1:]))
                for side in (-1, 1):
                    def selected(value):
                        return value <= edge if side < 0 else value >= start
                    moved = {ref for ref, box in boxes.items()
                             if selected(box[high] if side < 0 else box[low])}
                    if (crossing and moved and moved <= movable_refs
                            and not any(selected(box[high] if side < 0 else box[low]) for box in notes)):
                        delta = tuple(-side * shift if index == axis else 0 for index in (0, 1))
                        shift_routes = []
                        for wire, path in zip(wires, paths):
                            points = [(x + delta[0], y + delta[1]) if selected((x, y)[axis]) else (x, y)
                                      for x, y in path]
                            if points != path:
                                shift_routes.append({'wire_id': wire['id'], 'points': [
                                    dict(x=x, y=y) for x, y in normalized(points)]})
                        result.append((crossing * shift, {
                            'moves': {ref: delta for ref in sorted(moved)}, 'routes': shift_routes,
                            'junction_moves': {ident: delta for ident, point in junctions.items() if selected(point[axis])},
                        }))
            edge = max(edge, end)
    return [option for _, option in sorted(result, key=lambda item: -item[0])[:4]]
