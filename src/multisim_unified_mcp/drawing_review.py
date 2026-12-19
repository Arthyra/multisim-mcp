"""Physical drawing measurements in Multisim's 96 units per inch."""
from itertools import pairwise
import re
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


def bank_irregularity(state):
    # Compare pitch only within a bank of identical one-pin loads on the same device.
    from collections import defaultdict
    parts = {p['id']: p for p in state['components'] if p.get('id') and len(p.get('pins', ())) == 1
             and not rail_name(p)}
    banks = defaultdict(set)
    for wire in state['wires']:
        a, b = wire['source'], wire['target']
        for end, peer in ((a,b),(b,a)):
            part = parts.get(end.get('component_id'))
            if part and peer.get('component_id') and peer['component_id'] not in parts:
                box = part['body_bounds']
                banks[peer['component_id'], end.get('pin'), box['right']-box['left'],
                      box['bottom']-box['top']].add((end['x'], end['y']))
    penalty = 0
    for bank in banks.values():
        if len(bank) >= 3:
            a,b = sorted(zip(*bank), key=lambda axis: max(axis)-min(axis))
            gaps = [v-u for u,v in pairwise(sorted(b))]
            penalty += min(8, (max(a)-min(a)+max(gaps)-min(gaps))/18)
    return penalty


def readable_change(before, after):
    """A pin-direction fix alone cannot justify an extra zigzag."""
    removed = before['crossings'] - after['crossings']
    return (removed >= 0 and after['cost'] < before['cost']
            and after['pin_edge_links'] <= before['pin_edge_links']
            and after['bends'] <= before['bends'] + 2 * removed
            and after['short_leads'] <= before['short_leads'] + removed)


def flow_penalty(state):
    """Weak preferences only for identifiable drivers, rail symbols and feedback."""
    rails = {p.get('id'): rail_name(p) for p in state['components'] if p.get('pins') and p.get('id')}
    siblings = {}
    penalty = 0
    for w in state['wires']:
        a,b = w['source'],w['target']
        if not all('x' in end and 'y' in end for end in (a,b)):
            continue
        for driver,load in ((a,b),(b,a)):
            rail = rails.get(driver.get('component_id'))
            if rail:
                dy = driver['y']-load['y']
                if dy and (dy > 0) != (rail in ('GND','VSS')):
                    penalty += 2
                break
            name = str(driver.get('pin') or '').upper()
            if not re.fullmatch(r'~?[0-9]*(?:Y|OUT|Z|Q[A-D]?)',name):
                continue
            dx = load['x']-driver['x']
            if dx < -36:
                control = str(load.get('pin') or '').upper().lstrip('~0123456789')
                if control in ('CLR','RESET','LOAD','PRE','D','RST','SR','SL'):
                    ys = [driver['y'],load['y']]
                    if not any(p['y'] < min(ys)-18 or p['y'] > max(ys)+18 for p in w['points']):
                        penalty += 1
                else:
                    penalty += 2
            if dx and load.get('component_id') and name.endswith(('Y','OUT','Z')):
                siblings.setdefault(load['component_id'],set()).add(dx>0)
            break
    return penalty + 3*sum(len(s)>1 for s in siblings.values())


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
    from .wiring import wire_spacing_issues, pin_exit, direction, side_entry_parts, valid_approach
    flexible = side_entry_parts(state["components"])
    bodies = {p['id']: p['body_bounds'] for p in state['components'] if p.get('body_bounds')}
    approaches = short_leads = 0
    for wire in state['wires']:
        pts = normalized((p['x'],p['y']) for p in wire['points'])
        if len(pts) < 2:
            continue
        for k,i,j in (('source',0,1),('target',-1,-2)):
            pin = wire[k]
            box = bodies.get(pin.get('component_id'))
            if not box or 'x' not in pin or 'y' not in pin:
                continue
            side = pin_exit(pin,box)
            if side:
                if not valid_approach(pin, box, side, direction(pts[i],pts[j]), flexible):
                    approaches += 1
                elif len(pts)>2 and sum(abs(a-b) for a,b in zip(pts[i],pts[j])) < 18:
                    short_leads += 1
    crowded = sum(hit['parallel_length'] for hit in wire_spacing_issues(state['wires']))
    cost = (16 * crossings + 6 * len(detours) + 4 * len(supplies) + 3 * bends + length / 72
            + 8 * approaches + 4 * short_leads + crowded/54)
    from .network_routing import pin_edge_links
    straps = sum(1 for _ in pin_edge_links(state))
    # A legible pin stub is worth an extra bend and two grid steps.
    flow = flow_penalty(state)
    cost += 4 * straps + flow
    irregularity = bank_irregularity(state)
    return dict(flow_penalty=flow, pin_edge_links=straps, wrong_approaches=approaches, short_leads=short_leads,
                crowded_length=crowded, cost=round(cost + irregularity, 2), bank_irregularity=round(irregularity, 2), crossings=crossings, bends=bends, length=length,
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
