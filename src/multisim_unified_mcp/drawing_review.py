"""Physical drawing measurements in Multisim's 96 units per inch."""
from itertools import pairwise
from math import ceil

from .wiring import distinct_wire_crossings, normalized, wire_overlaps


def extents(state):
    boxes = [item[key] for item in (*state['components'], *state.get('texts', ()))
             for key in ('bounds', 'body_bounds', 'label_bounds') if isinstance(item.get(key), dict)
             and 'left' in item[key]]
    boxes.extend(label['bounds'] for part in state['components'] for label in part.get('labels', ())
                 if label.get('bounds') and label.get('visible', True))
    points = [(box[x], box[y]) for box in boxes for x, y in [('left', 'top'), ('right', 'bottom')]]
    points.extend((p['x'], p['y']) for w in state['wires'] for p in w['points'])
    if not points:
        return None
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def fit_page(state, margin=54):
    page = state['page']
    limits = page.get('bounds', page)
    width = page.get('width', limits['right'] - limits['left'])
    height = page.get('height', limits['bottom'] - limits['top'])
    box = extents(state)
    result = dict(canvas=[width, height], paper='current', off_page=False, shift_required=[0, 0])
    if not box:
        return result
    left, top, right, bottom = box
    dx = max(0, limits['left'] - left)
    dy = max(0, limits['top'] - top)
    result.update(shift_required=[dx, dy], off_page=bool(dx or dy or right > limits['right']
                                                      or bottom > limits['bottom']))
    need = (max(width, right + margin + dx - limits['left']),
            max(height, bottom + margin + dy - limits['top']))
    if need != (width, height):
        for paper, a, b in [('A4', 210, 297), ('A3', 297, 420), ('A2', 420, 594), ('A1', 594, 841)]:
            for x, y in ((b, a), (a, b)):
                size = [ceil(mm * 96 / 25.4) for mm in (x, y)]
                if all(v >= n for v, n in zip(size, need)):
                    return {**result, 'canvas': size, 'paper': paper}
        result.update(canvas=[ceil(v / 9) * 9 for v in need], paper='custom')
    return result


def route_cost(state):
    length = bends = 0
    detours, supplies = [], []
    rails = {p['id'] for p in state['components'] if p.get('id') and p.get('pins') and rail_name(p)}
    for wire in state['wires']:
        path = normalized([(p['x'], p['y']) for p in wire['points']])
        if len(path) < 2:
            continue
        distance = sum(abs(x - u) + abs(y - v) for (x, y), (u, v) in pairwise(path))
        length += distance
        bends += len(path) - 2
        excess = distance - sum(abs(a - b) for a, b in zip(path[0], path[-1]))
        if excess >= 72:
            detours.append(wire['id'])
        if distance > 180 and any(wire[k].get('component_id') in rails or str(wire[k].get('ref')).upper() in
                                  {'GND', '0', 'VCC', 'VDD', 'VSS'} for k in ('source', 'target')):
            supplies.append(wire['id'])
    crossings = sum(len(points) for _, points in distinct_wire_crossings(state['wires']))
    # Cost in equivalent grid steps. Electrical and collision checks take precedence.
    cost = 12 * crossings + 5 * len(detours) + 4 * len(supplies) + 2 * bends + length / 36
    return dict(cost=round(cost, 2), crossings=crossings, bends=bends, length=length,
                detour_ids=detours, long_supply_ids=supplies)


def score_sheet(state, issues):
    metrics = route_cost(state)
    page = fit_page(state)
    hard = {'label_overlap', 'wire_crosses_component', 'wire_overlaps_label', 'ambiguous_wire_touch',
            'component_overlap', 'endpoint_mismatch'}
    blockers = {i['kind'] for i in issues if i['kind'] in hard or i.get('severity') == 'error'}
    if page['off_page']:
        blockers.add('off_page')
    blockers.update(i['kind'] for i in wire_overlaps(state['wires']) if not i.get('same_connector_network'))
    cost = (metrics['cost'] + 6 * len(issues)) / max(1, len(state['wires']))
    return {**metrics, 'score': 0 if blockers else round(1000 / (10 + cost), 1),
            'blockers': sorted(blockers), 'page': page}


def rail_name(part):
    if len(part['pins']) != 1:
        return None
    for name in (part.get('ref'), part.get('local_ref'), part['pins'][0].get('name')):
        if name and name.upper() in {'0', 'GND', 'VCC', 'VDD', 'VSS'}:
            return 'GND' if name == '0' else name.upper()
    return None


def supply_trials(parts, wires, movable):
    """Move only single-use rail symbols. Never split or merge electrical nets."""
    usage = {}
    for wire in wires:
        for side in ('source', 'target'):
            ref = wire[side].get('ref')
            usage[ref] = usage.get(ref, 0) + 1
    trials = {}
    for wire in wires:
        for side, other in [('source', 'target'), ('target', 'source')]:
            end, load = wire[side], wire[other]
            ref = end.get('ref')
            if ref not in movable or usage[ref] != 1 or not load.get('ref') or ref not in parts:
                continue
            name = rail_name(parts[ref])
            if not name:
                continue
            if abs(load['x'] - end['x']) + abs(load['y'] - end['y']) <= 81:
                continue
            sign = 1 if name in {'GND', 'VSS'} else -1
            for gap in (45, 81):
                delta = load['x'] - end['x'], load['y'] + gap * sign - end['y']
                if all(v % 9 == 0 for v in delta) and any(delta):
                    trials.setdefault(f'local_supply_{gap}', {})[ref] = delta
    return trials


def layered_trials(parts, wires, movable, bounds):
    """Try compact and spacious driver-to-load columns for new sheets only."""
    from collections import defaultdict
    from statistics import mean

    links = [(w['source'], w['target']) for w in wires
             if not any(rail_name(parts[w[k]['ref']]) for k in ('source', 'target'))]
    remaining = {pin['ref'] for link in links for pin in link}
    if len(remaining) < 4 or not remaining <= movable:
        return {}
    parents, children = defaultdict(set), defaultdict(set)
    for a, b in links:
        if a['ref'] != b['ref']:
            parents[b['ref']].add(a['ref'])
            children[a['ref']].add(b['ref'])
    layers = []
    while remaining:
        free = {ref for ref in remaining if not parents[ref] & remaining}
        if not free:
            # Break a feedback cycle only in the ordering, not in the netlist.
            free = {min(remaining, key=lambda r: (len(parents[r] & remaining),
                                                   -len(children[r] & remaining), r))}
        layers.append(sorted(free))
        remaining -= free
    boxes = {ref: p.get('bounds') or p['body_bounds'] for ref, p in parts.items()}
    order = {}
    for layer in layers:
        def anchor(ref):
            incoming = [order[a['ref']] + a['y'] - boxes[a['ref']]['top']
                        for a, b in links if b['ref'] == ref and a['ref'] in order]
            outgoing = [b['y'] for a, b in links if a['ref'] == ref]
            return mean(incoming or outgoing or [boxes[ref]['top']]), ref
        layer.sort(key=anchor)
        for j, ref in enumerate(layer):
            order[ref] = j * 1000
    trials = {}
    for gap in (72, 126):
        widths = [max(boxes[r]['right'] - boxes[r]['left'] for r in layer) for layer in layers]
        span = sum(widths) + gap*(len(layers)-1)
        x = (bounds['left'] + bounds['right'] - span)/2
        offsets = {}
        for layer, width in zip(layers, widths):
            height = sum(boxes[r]['bottom'] - boxes[r]['top'] for r in layer) + 36*(len(layer)-1)
            y = (bounds['top'] + bounds['bottom'] - height)/2
            for ref in layer:
                b = boxes[ref]
                dx = x + (width-b['left']-b['right'])/2
                offsets[ref] = (9*round(dx/9), 9*round((y-b['top'])/9))
                y += b['bottom'] - b['top'] + 36
            x += width + gap
        trials[f'signal_flow_{gap}'] = offsets
    return trials
