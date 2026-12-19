"""Bind a reviewed layout plan to the native document and check the applied edit."""

from hashlib import sha256
from itertools import combinations, pairwise
import json
from pathlib import Path
from uuid import uuid4

from .wiring import (
    contacts, direction, normalized, pin_exit, proper_crossing, terminal_groups, side_entry_parts, valid_approach,
    wire_body_clearance_issues, wire_networks, wire_overlaps,
)


def layout_identity(host, state):
    document = host.call('inspect')['projectPath']
    content = json.dumps((document, state), sort_keys=True, separators=(',', ':'))
    return sha256(content.encode()).hexdigest()


def review_digest(source, source_hash, state, operations):
    """Compare regenerated edits without persisting process-local handles or executable operations."""
    names = {}
    def strip_handles(value):
        if isinstance(value, list):
            return [strip_handles(v) for v in value]
        if isinstance(value, dict):
            return {k: strip_handles(value[k]) for k in sorted(value)}
        if isinstance(value, str) and value.startswith('0x') and value in handles:
            return names.setdefault(value, len(names))
        return value
    handles = {p['id'] for p in state['components']} | {w['id'] for w in state['wires']}
    handles.update(e['id'] for w in state['wires'] for e in (w['source'],w['target']))
    for part in state['components']:
        handles.update(it['id'] for it in [*part['pins'], *part.get('labels', [])] if 'id' in it)
    handles.update(it['id'] for it in [*state.get('sheets', []), *state.get('texts', [])] if 'id' in it)
    payload = [str(source),source_hash,strip_handles(state),strip_handles(operations)]
    return sha256(json.dumps(payload,separators=(',',':')).encode()).hexdigest()


def register_layout_plan(plans, identity, operations, expected, followup=None, *, prefix=''):
    ident = prefix + uuid4().hex
    plans[ident] = (identity, operations, expected, followup)
    if len(plans) > 24:
        plans.pop(next(iter(plans)))
    return ident


def preview_wire_replacements(state, wire_ids):
    """Omit selected wires from a preview and defer their removal to apply."""
    selected = set(wire_ids)
    wires = [wire for wire in state['wires'] if wire['id'] not in selected]
    found = len(state['wires']) - len(wires)
    if found != len(selected):
        raise ValueError('Use current wire IDs from the active sheet in replace_wire_ids')
    if len(selected) != len(wire_ids):
        raise ValueError('Each replacement wire ID must appear once')
    return {**state, 'wires': wires}, [
        {'operation': 'delete_object', 'arguments': {'object_id': ident}} for ident in wire_ids
    ]


def placement_operations(state, candidate, component_ids=None):
    junctions = {wire[end]['id']: wire[end] for wire in state['wires'] for end in ('source', 'target')
                 if not wire[end].get('ref') and not wire[end].get('component_id')}
    operations = [{'operation': 'transform_component', 'arguments': {
        'component_ref': (component_ids or {}).get(ref, ref),
        **({'angle': action} if isinstance(action, int) else {'mirror_axis': action})}}
        for ref, action in candidate.get('transforms', {}).items()]
    operations += [{'operation': 'move_component_preserving_wiring',
                   'arguments': {'component_ref': (component_ids or {}).get(ref, ref), 'dx': dx, 'dy': dy}}
                  for ref, (dx, dy) in candidate['moves'].items() if dx or dy]
    operations.extend({'operation': 'move_junction', 'arguments': {
        'junction_id': ident, 'x': junctions[ident]['x'] + dx, 'y': junctions[ident]['y'] + dy}}
        for ident, (dx, dy) in candidate.get('junction_moves', {}).items() if dx or dy)
    operations.extend({'operation': 'route_wire', 'arguments': route} for route in candidate['routes'])
    return operations


def checked_layout_issues(state, check_layout, intersects):
    wires = state['wires']
    relevant = [i for i in check_layout(state['components'], wires)['issues']
                if i['severity']=='error' or i['kind'] in {
                    'wire_crosses_component', 'component_overlap', 'wire_overlaps_label', 'label_overlap',
                }]
    relevant += wire_body_clearance_issues(state['components'], wires, intersects)
    relevant += [i for i in wire_overlaps(wires) if i['kind']=='distinct_wires_overlap']
    keys = {(i['kind'],i.get('wire'),i.get('component'),tuple(i.get('components', ())),
             i.get('other_component'), i.get('label_kind'), tuple(i.get('label_kinds', ())),
             tuple(sorted(i.get('wire_ids', ()))),tuple((p['x'],p['y']) for p in i.get('points', ()))) for i in relevant}
    networks = wire_networks(wires)
    paths = [(wire, normalized([(p['x'], p['y']) for p in wire['points']])) for wire in wires]
    flexible = side_entry_parts(state['components'])
    bodies = {part['id']: part['body_bounds'] for part in state['components']}
    notes = [note for note in state.get('texts', ()) if note.get('bounds')]
    for wire, path in paths:
        for note in notes:
            if any(intersects(a, b, note['bounds']) for a, b in pairwise(wire['points'])):
                keys.add(('wire_overlaps_text', wire['id'], note['id']))
        if len(path) < 2:
            continue
        for side, start, next_point in (('source', 0, 1), ('target', -1, -2)):
            end = wire[side]
            body = bodies.get(end.get('component_id'))
            outward = pin_exit(end, body) if body else None
            if outward is not None:
                actual = direction(path[start], path[next_point])
                if not valid_approach(end, body, outward, actual, flexible):
                    keys.add(('wrong_pin_approaches', wire['id'], end['id'], actual, outward))
    for (first, a), (second, b) in combinations(paths, 2):
        if networks[first['source']['id']] == networks[second['source']['id']]:
            continue
        for _, x, y, right, bottom in contacts(a, first, [(second, b)]):
            if (x, y) == (right, bottom) and not proper_crossing(a, b, x, y):
                keys.add(('ambiguous_wire_touch', frozenset((first['id'], second['id'])), x, y))
    return keys


def local_change_ok(before, after, check_layout, intersects):
    """Keep clearances and the whole sheet readable when repairing a small region."""
    from .drawing_review import readable_change, route_cost
    if terminal_groups(before['wires']) != terminal_groups(after['wires']):
        return False
    old = checked_layout_issues(before,check_layout,intersects)
    new = checked_layout_issues(after,check_layout,intersects)
    if new - old:
        return False
    # Real collisions take precedence over bend count. Pin direction alone does not.
    return (any(issue[0] != 'wrong_pin_approaches' for issue in old-new)
            or readable_change(route_cost(before),route_cost(after)))


def pin_approach_hints(wires, checks):
    """Locate pin-entry blockers that are absent from the native issue list."""
    wrong = {(item[1], item[2]): item[4] for item in checks if item[0] == 'wrong_pin_approaches'}
    return [dict(wire_id=w['id'], ref=end.get('ref'), pin=end.get('pin'), outward=wrong[key])
            for w in wires for end in (w['source'], w['target'])
            if (key := (w['id'], end['id'])) in wrong]


def apply_reviewed_layout(host, plan, check_layout, intersects, rollback_error, image_prefix=None, region=None):
    from time import perf_counter
    start = perf_counter()
    identity, operations, expected, followup = plan
    before = host.call('layoutState')
    if layout_identity(host, before) != identity:
        raise ValueError('The active schematic changed after preview. Generate a fresh plan.')
    existing = checked_layout_issues(before, check_layout, intersects)
    images = {}
    if image_prefix:
        prefix = Path(image_prefix)
        if not prefix.is_absolute():
            raise ValueError('The image prefix must be an absolute path')
        images = {stage: str(prefix.with_name(f'{prefix.name}-{stage}.png')) for stage in ('before','after')}
        if any(Path(path).exists() for path in images.values()):
            raise FileExistsError('Choose an unused prefix for the comparison images')

    def export(stage):
        if images:
            host.export_image(images[stage],False,96,1.0,region,False,18,False,False)

    sheet_edits = [operation['arguments'] for operation in operations if operation['operation'] == 'sheetSize']
    if images and region is None and sheet_edits:
        page = before['page']['bounds']
        region = {**page, 'right': page['left'] + sheet_edits[0]['width'],
                  'bottom': page['top'] + sheet_edits[0]['height']}
    export('before')
    if not operations:
        export('after')
        return {'applied':False,'terminal_groups_verified':True,'images':images,
                'next_action':'review_image','reason':'no_edits'}
    projected_pins = {}
    transforms = [op['arguments'] for op in operations if op['operation'] == 'transform_component']
    if transforms:
        from .layout_search import projector
        for args in transforms:
            ref = args['component_ref']
            part, = [p for p in before['components'] if ref in (p['id'], p['ref'])]
            project = projector(part['pins'], args.get('angle', args.get('mirror_axis')))
            offsets = [op['arguments'] for op in operations
                       if op['operation'] == 'move_component_preserving_wiring'
                       and op['arguments']['component_ref'] == ref]
            dx,dy = (sum(move[k] for move in offsets) for k in ('dx','dy'))
            for pin in part['pins']:
                x,y = project(pin['x'], pin['y'])
                projected_pins[pin['id']] = (x+dx, y+dy)
    # Keep preserving moves in the native sequence with transforms and routes.
    edits = [dict(operation='move_component', arguments=dict(op['arguments'], preserve_geometry=True))
             if op['operation'] == 'move_component_preserving_wiring' else op for op in operations]
    edits.append({'operation':'repair_wire_geometry'})
    edit = perf_counter()
    result = host.edit_sequence(edits,{})
    verify = perf_counter()
    try:
        after = host.call('layoutState')
        if projected_pins:
            actual = {pin['id']: (pin['x'],pin['y']) for p in after['components'] for pin in p['pins']}
            if any(actual.get(key) != xy for key,xy in projected_pins.items()):
                raise RuntimeError('Native pin positions differ from the orientation preview')
        if terminal_groups(after['wires']) != expected:
            raise RuntimeError('Terminal groups differ from the reviewed plan')
        if sheet_edits and any(after['page'][key] != value for key, value in sheet_edits[0].items()):
            raise RuntimeError('Canvas dimensions differ from the reviewed plan')
        introduced = checked_layout_issues(after,check_layout,intersects) - existing
        if introduced:
            raise RuntimeError('New layout issues: ' + ', '.join(sorted({i[0] for i in introduced})))
        export('after')
    except Exception as exc:
        recovery = host.history('undo')
        raise rollback_error(f'Layout plan was undone: {exc}',recovery) from exc
    if followup is None:
        followup = {'next_action': 'verify_nets' if expected != terminal_groups(before['wires']) else 'review_image'}
    return {**followup, 'applied':True,'terminal_groups_verified':True,'new_layout_issues':0,
            'timing_ms': dict(prepare=round(1000*(edit-start)), native_edit=round(1000*(verify-edit)),
                              verify=round(1000*(perf_counter()-verify))),
            'undo_depth':result['undo_depth'],'images':images}
