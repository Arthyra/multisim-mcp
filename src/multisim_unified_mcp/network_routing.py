"""Rebuild a selected native network around a shared orthogonal trunk."""

from collections import defaultdict, deque
from itertools import pairwise

from .wiring import (
    body_clearance_contacts, body_keepouts, contacts, covered_pins, direction, inside,
    normalized, pin_exit, proper_crossing, score, self_intersects, symbol_pin_keepouts, wire_networks,
)


def xy(point):
    return point['x'], point['y']


def points(path):
    return [dict(x=x, y=y) for x, y in path]


def connect(source, target, path, bind=None):
    return {'operation': 'connect_endpoints', 'arguments': {
        'source': source, 'target': target, 'points': points(normalized(path)),
    }, **({'bind': bind} if bind else {})}


def planned_network_operations(state, planned_routes):
    """Materialize shared preview paths as one native tree per planned network."""
    parts = {part['ref']: part for part in state['components']}
    by_net = defaultdict(list)
    for route in planned_routes:
        by_net[route['net']].append(route)
    edits, groups = [], set()
    for index, routes in enumerate(by_net.values()):
        graph = defaultdict(set)
        terminals = {}
        source = tuple(routes[0]['source'])
        for route in routes:
            path = [xy(p) for p in route['points']]
            for key, point in zip(('source', 'target'), (path[0], path[-1])):
                ref, name = route[key]
                part = parts[ref]
                if not any(pin['name'] == name and xy(pin) == point for pin in part['pins']):
                    raise ValueError(f'Preview no longer matches {ref}.{name}')
                terminal = (part['id'], name)
                if point in terminals and terminals[point] != terminal:
                    raise ValueError('Planned terminals occupy the same point')
                terminals[point] = terminal
            for a, b in pairwise(path):
                if a[0] != b[0] and a[1] != b[1]:
                    raise ValueError('Planned routes must be orthogonal')
                step = direction(a, b)
                while a != b:
                    nxt = (a[0] + step[0], a[1] + step[1])
                    graph[a].add(nxt)
                    graph[nxt].add(a)
                    a = nxt

        root = next(point for point, pin in terminals.items() if pin == (parts[source[0]]['id'], source[1]))
        parent = {root: None}
        pending = deque([root])
        while pending:
            point = pending.popleft()
            for neighbor in sorted(graph[point] - parent.keys()):
                parent[neighbor] = point
                pending.append(neighbor)

        def pin(ref):
            ident, name = terminals[ref]
            return {'component_ref': ident, 'pin': name}

        wired = {root: pin(root)}
        segments = []
        for n, end in enumerate(p for p in terminals if p != root):
            path = [end]
            while path[-1] not in wired and not any(path[-1] in pts for _, pts in segments):
                path.append(parent[path[-1]])
            path.reverse()
            if any(point in terminals for point in path[1:-1]):
                raise ValueError('A planned route passes through another terminal')
            tap = path[0]
            if len(path) == 1:
                raise ValueError('A planned route passes through another terminal')
            bind = f'net{index}_branch{n}'
            if tap not in wired:
                if any(coordinate % 9 for coordinate in tap):
                    raise ValueError('A shared branch requires an off-grid junction')
                pos = next(i for i, (_, pts) in enumerate(segments) if tap in pts)
                wire, pts = segments.pop(pos)
                split = pts.index(tap)
                joint = f'net{index}_tap{n}'
                edits.append({'operation': 'split_wire', 'arguments': {'wire_id': wire, 'x': tap[0], 'y': tap[1]},
                              'bind': joint})
                wired[tap] = {'junction_id': {'$ref': f'{joint}.junction_id'}}
                segments.extend([({'$ref': f'{joint}.wire_ids.0'}, pts[:split+1]),
                                 ({'$ref': f'{joint}.wire_ids.1'}, pts[split:])])
            edits.append(connect(wired[tap], pin(end), path, bind))
            wired[end] = pin(end)
            segments.append(({'$ref': f'{bind}.id'}, path))
        groups.add(frozenset(terminals.values()))
    return edits, groups


def plan_network_trunk(state, wire_id, intersects):
    wires = state['wires']
    selected = next(wire for wire in wires if wire['id'] == wire_id)
    group = wire_networks(wires)[selected['source']['id']]
    local, other_paths = [], []
    for wire in wires:
        path = normalized([xy(p) for p in wire['points']])
        (local if wire['source']['id'] in group else other_paths).append((wire, path))
    if any(wire.get('user_named') for wire, _ in local):
        return {'reason': 'The selected network contains a user-named wire'}

    ends = {end['id']: end for wire, _ in local for end in (wire['source'], wire['target'])}
    terminals = [end for end in ends.values() if end.get('component_id') and end.get('pin')]
    if len(terminals) < 3:
        return {'reason': 'Select a network with at least three visible component pins'}

    parts = state['components']
    bodies = {part['id']: part['body_bounds'] for part in parts}
    directions = [pin_exit(end, bodies[end['component_id']]) for end in terminals]
    if any(side is None for side in directions):
        return {'reason': 'The selected network includes a pin with an unknown exit direction'}
    leads = [tuple(value + 18 * step for value, step in zip(xy(end), side))
             for end, side in zip(terminals, directions)]
    keepouts = body_keepouts(bodies)
    pin_keepouts = symbol_pin_keepouts(parts, bodies)
    pin_points = {xy(pin) for part in parts for pin in part.get('pins', ())}
    labels = [label['bounds'] for part in parts for label in part.get('labels', ())
              if label.get('text') and label.get('bounds')]
    labels += [note['bounds'] for note in state.get('texts', ()) if note.get('bounds')]
    page = state['page']['bounds']
    other_by_id = {wire['id']: path for wire, path in other_paths}
    old_crossings = {(other, x, y) for wire, path in local
                     for other, x, y, right, bottom in contacts(path, wire, other_paths)
                     if (x, y) == (right, bottom) and proper_crossing(path, other_by_id[other], x, y)}
    old_bends, old_length = map(sum, zip(*(score(path) for _, path in local)))

    def segment(path, start, end):
        wire = {'id': '', 'source': start, 'target': end}
        if (len(path) < 2 or self_intersects(path)
                or not all(inside(dict(left=x, top=y, right=x, bottom=y), page) for x, y in path)
                or covered_pins(path, pin_points) - {xy(p) for p in (start, end) if p.get('component_id')}
                or body_clearance_contacts(wire, path, bodies, keepouts, intersects, pin_keepouts)
                or any(intersects(a, b, label) for a, b in pairwise(points(path)) for label in labels)):
            return None
        hits = contacts(path, wire, other_paths)
        if any((x, y) != (right, bottom) or not proper_crossing(path, other_by_id[other], x, y)
               for other, x, y, right, bottom in hits):
            return None
        return wire, path, {(other, x, y) for other, x, y, _, _ in hits}

    best = None
    for axis in (0, 1):
        rows = {point[1-axis] for point in leads}
        rows.update(a[1-axis] for _, path in local for a, b in pairwise(path) if a[1-axis] == b[1-axis])
        for row in sorted({(round(value / 9) + offset) * 9 for value in rows for offset in range(-4, 5)}):
            taps = {}
            branches = []
            for end, side, lead in zip(terminals, directions, leads):
                tap_xy = (lead[0], row) if axis == 0 else (row, lead[1])
                tap = taps.setdefault(tap_xy, {**dict(zip(('x', 'y'), tap_xy)), 'id': ('tap', tap_xy)})
                path = normalized([xy(end), lead, tap_xy])
                if (tap_xy[axis] % 9 or len(path) < 2 or direction(*path[:2]) != side
                        or (branch := segment(path, end, tap)) is None):
                    break
                branches.append(branch)
            else:
                joints = [taps[point] for point in sorted(taps)]
                if len(joints) < 2:
                    continue
                spine = [segment([xy(a), xy(b)], a, b) for a, b in pairwise(joints)]
                if any(part is None for part in spine):
                    continue
                segments = spine + branches
                if any(contacts(path, wire, [(w, p) for w, p, _ in segments[:i]])
                       for i, (wire, path, _) in enumerate(segments)):
                    continue
                crossings = set().union(*(hits for _, _, hits in segments))
                length = sum(score(path)[1] for _, path, _ in segments)
                # A shorter shared spine must also fit without adding crossings.
                if len(crossings) > len(old_crossings) or length >= old_length:
                    continue
                rank = len(crossings), length, sum(score(path)[0] for _, path, _ in branches)
                if best is None or rank < best[0]:
                    best = rank, joints, branches
    if best is None:
        return {'reason': 'No shorter shared trunk fits this network without additional conflicts'}

    (crossings, length, _), joints, branches = best
    by_tap = {tap['id']: [] for tap in joints}
    for wire, path, _ in branches:
        by_tap[wire['target']['id']].append((wire['source'], path))
    start, first = by_tap[joints[0]['id']].pop(0)
    end, last = by_tap[joints[-1]['id']].pop(0)
    trunk_path = [*first, *map(xy, joints), *reversed(last)]

    def pin(end):
        return {'component_ref': end['component_id'], 'pin': end['pin']}

    # Native removes orphaned junctions when their last attached wire is deleted.
    operations = [{'operation': 'delete_object', 'arguments': {'object_id': wire['id']}}
                  for wire, _ in local]
    operations.append(connect(pin(start), pin(end), trunk_path, 'trunk'))
    tail = {'$ref': 'trunk.id'}
    for index, tap in enumerate(joints):
        if not by_tap[tap['id']]:
            continue
        bind = f'tap{index}'
        operations.append({'operation': 'split_wire', 'arguments': {'wire_id': tail, 'x': tap['x'], 'y': tap['y']},
                           'bind': bind})
        tail = {'$ref': f'{bind}.wire_ids.1'}
        for end, path in by_tap[tap['id']]:
            operations.append(connect({'junction_id': {'$ref': f'{bind}.junction_id'}}, pin(end), path[::-1]))
    # At a tapped trunk end the turn is made at a junction, outside either wire's path.
    bends = sum(score(path)[0] for _, path, _ in branches)
    for tap, lead_path, inner in ((joints[0], first, joints[1]), (joints[-1], last, joints[-2])):
        if not by_tap[tap['id']]:
            bends += direction(*lead_path[-2:]) != direction(xy(tap), xy(inner))
    return {'wire_ids': [wire['id'] for wire, _ in local], 'terminal_count': len(terminals),
            'length_removed': old_length - length, 'bends_removed': old_bends - bends,
            'crossings_removed': len(old_crossings) - crossings, 'trunk_points': points(normalized(trunk_path)),
            'branches': [{'ref': end.get('ref'), 'pin': end['pin'], 'points': points(path)}
                         for drops in by_tap.values() for end, path in drops], 'operations': operations}
