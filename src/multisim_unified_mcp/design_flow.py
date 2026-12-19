"""Whole-design preparation and feedback for new Multisim sheets."""
from collections import defaultdict


def sequence_diagnosis(result, expected, step):
    rows = result['rows']
    wrong = [r for r in rows if r['matched'] is False]
    diagnostic = dict(valid_samples=sum(r['valid'] for r in rows),
                      max_poll_fraction=round(result['max_poll_gap_s']/step,3))
    if not result['complete'] or result['missed']:
        diagnostic['sampling'] = 'Timeout or missed samples. Check interactive speed, step and polling gap before changing logic.'
    if wrong:
        row = wrong[0]
        index = (row['beat']-1)%len(expected)
        diagnostic['first_mismatch'] = dict(row, differing_outputs=[
            name for name,a,b in zip(result['indicators'],row['actual'],row['expected']) if a!=b])
        # Only suggest a phase offset on multiple distinct, consecutive observations.
        run = []
        for r in rows[row['beat']-1:]:
            if not r['valid'] or r['matched']:
                break
            run.append(r['actual'])
        offsets = [delta for delta in (-1,1) if len(set(run))>=2 and
                   all(value==expected[(index+i+delta)%len(expected)] for i,value in enumerate(run))]
        if len(offsets)==1:
            diagnostic['possible_phase_offset_beats'] = offsets[0]
        diagnostic['check'] = ('Compare power-on and reset startup; check active levels and clock phase.'
                               if row['beat']==1 else 'Compare mode select and feedback signals immediately before the first differing clock edge.')
    return diagnostic


def prepare_design(parts, nets):
    """Place drivers before loads. Ignore cycle edges already assigned to a layer."""
    if not parts or not nets:
        raise ValueError('Provide parts and nets')
    by_ref = {}
    for part in parts:
        ref = part['ref']
        if not ref or ref in by_ref:
            raise ValueError(f'Duplicate or empty reference: {ref}')
        by_ref[ref] = dict(part)
    peers = defaultdict(set)
    inputs = defaultdict(set)
    seen = set()
    rails = {r for r,p in by_ref.items() if p['name'].upper() in ('VCC','GROUND','GND','VDD','VSS')}
    for name,pins in nets.items():
        if len(pins)<2:
            raise ValueError(f'{name} needs at least two terminals')
        for ref,pin in pins:
            if ref not in by_ref or (ref,pin) in seen:
                raise ValueError(f'Unknown part or repeated pin: {ref}.{pin}')
            seen.add((ref,pin))
        driver = pins[0][0]
        for target,_ in pins[1:]:
            if driver!=target and driver not in rails and target not in rails:
                peers[driver].add(target)
                inputs[target].add(driver)
    levels = {}
    pending = [r for r in by_ref if r not in rails]
    while pending:
        ready = [r for r in pending if inputs[r] <= levels.keys()]
        if not ready:
            ready = [max(pending,key=lambda r:(len(inputs[r]&levels.keys()),len(peers[r])))]
        for ref in ready:
            levels[ref] = min(6,1+max((levels[p] for p in inputs[ref] if p in levels),default=-1))
            pending.remove(ref)
    last = max(levels.values(),default=0)
    columns = defaultdict(list)
    for ref in levels:
        if by_ref[ref]['name'].startswith('PROBE_DIG'):
            levels[ref] = last
        columns[levels[ref]].append(ref)
    rows = max(map(len,columns.values()),default=1)
    positions = {}
    for col,group in sorted(columns.items()):
        group.sort(key=lambda r: sum(positions.get(p,(0,0))[1] for p in inputs[r])/max(1,len(inputs[r])))
        for i,ref in enumerate(group):
            positions[ref] = (144+col*252, 216+i*180+(rows-len(group))*90)
    counts = defaultdict(int)
    for ref in by_ref:
        if ref in rails:
            low = by_ref[ref]['name'].upper() in ('GND','GROUND','VSS')
            positions[ref] = (216+144*counts[low], 216+rows*180 if low else 81)
            counts[low]+=1
    width,height = [max(pt[i] for pt in positions.values())+180 for i in range(2)]
    operations = []
    for ref,p in by_ref.items():
        name = p['name'].upper()
        if name in ('74LS00N','74LS74N','74LS194N'):
            p.setdefault('family','74LS_IC')
            p.setdefault('group','TTL')
        elif name=='74LS193N':
            p.setdefault('family','74LS')
            p.setdefault('group','TTL')
        x,y = positions[ref]
        p.update(x=x,y=y,anchor='center')
        if ref in rails:
            p.pop('ref')
        operations.append(dict(operation='place',arguments=p))
    return operations,(width,height)


def resolve_design(parts, nets, placed, state):
    from .sheet_layout import sheet_unit_references
    sheet,_ = sheet_unit_references(state)
    actual = {c['id']:c for c in sheet['components']}
    refs = {p['ref']:actual[item['component']['id']] for p,item in zip(parts,placed,strict=True)}
    mapped = {}
    for name,ends in nets.items():
        mapped[name] = []
        for ref,pin in ends:
            part = refs[ref]
            match = [q for q in part['pins'] if q['name']==pin]
            if len(match)!=1:
                raise ValueError(f"Check {ref}.{pin}. Available: {[q['name'] for q in part['pins']]}")
            mapped[name].append((part['ref'],pin))
    return mapped


def pack_gates(parts,nets):
    """Logical NAND symbols A/B/Y share a package; explicit physical symbols stay intact."""
    pins = defaultdict(set)
    for ends in nets.values():
        for ref,pin in ends:
            pins[ref].add(pin)
    units = {}
    result = []
    # Logical gate IDs never enter the native reference namespace.
    taken = {p['ref'] for p in parts if not (p['name'].upper()=='74LS00N'
             and pins[p['ref']] and pins[p['ref']]<={'A','B','Y'})}
    for original in parts:
        p = dict(original)
        result.append(p)
        ref = p['ref']
        if p['name'].upper()!='74LS00N' or not pins[ref] or not pins[ref]<={'A','B','Y'}:
            continue
        index = len(units)%4+1
        if index==1:
            package = next('U'+str(i) for i in range(1,len(taken)+2) if 'U'+str(i) not in taken)
            taken.add(package)
        units[ref] = (package,index)
        p.update(family='74LS',group='TTL',gate_index=index)
    mapped = {name:[(ref,str(units[ref][1])+pin if ref in units else pin) for ref,pin in ends]
              for name,ends in nets.items()}
    ops,size = prepare_design(result,mapped)
    for op in ops:
        args = op['arguments']
        if args.get('ref') in units:
            package,index = units[args.pop('ref')]
            args['ref' if index==1 else 'package_ref'] = package
    return ops,size,mapped,units


def switch_keys(parts):
    refs = [p['ref'] for p in parts if p['name'].upper()=='INTERACTIVE_DIGITAL_CONSTANT']
    choices = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
    keys = {r:r.upper() for r in refs if len(r)==1 and r.upper() in choices}
    if len(refs)>len(choices) or len(set(keys.values()))!=len(keys):
        raise ValueError('Switch references need distinct single keys')
    free = iter(k for k in choices if k not in keys.values())
    for r in refs:
        if r not in keys:
            keys[r] = next(free)
    return keys


def build_design(host,parts,nets,plan,apply,stage):
    from .sheet_layout import sheet_canvas
    from .wiring import terminal_groups
    state = host.call('layoutState')
    if state['components'] or state['wires']:
        raise ValueError('Requires a blank sheet. Continue existing drafts with native_edit_batch.')
    ops,size,nets,units = pack_gates(parts,nets)
    _,resize = sheet_canvas(state,tuple(max(state['page'][k],v) for k,v in zip(('width','height'),size)))
    from .instrument_panel import assign_switch_key
    keys = switch_keys(parts)
    placed = []
    if resize:
        # Multisim caches the original border even after UpdateSheetSize.
        # Reload the blank page before obtaining any component handles.
        host.batch([resize])
        host.restore(host.checkpoint())
    pending = []
    for part,op in zip(parts,ops):
        ref = part['ref']
        if ref in keys:
            if pending:
                placed.extend(host.batch(pending)['results'])
                pending = []
            placed.extend(host.batch([op])['results'])
            assign_switch_key(host,ref,keys[ref])
        else:
            pending.append(op)
    if pending:
        placed.extend(host.batch(pending)['results'])
    placed = placed[-len(parts):]
    labels = [dict(id=item['component']['id'],section=units.get(p['ref'],(None,None))[1])
              for p,item,op in zip(parts,placed,ops)
              if p['ref'] in units or ('ref' in op['arguments'] and p.get('family')!='74LS')]
    host.call('designLabels',dict(units=labels))
    snapshot = stage('placed')
    try:
        state = host.call('layoutState')
        mapped = resolve_design(parts,nets,placed,state)
        ids = {p['ref']:r['component']['id'] for p,r in zip(parts,placed)}
        expected = {frozenset((ids[r],pin) for r,pin in ends) for ends in nets.values()}
        preview = plan(planned_nets=mapped,wire_planned_nets=True)
        if not isinstance(preview,dict) or not preview.get('plan_id'):
            return dict(wired=False,stage_path=snapshot,planned_nets=mapped,review=preview,
                        next_action='Use native_edit_batch on these placed parts. Do not place twice.')
        before = host.checkpoint()
        result = apply(preview['plan_id'])
        if terminal_groups(host.call('layoutState')['wires'])!=expected:
            host.restore(before)
            raise RuntimeError('Pin groups differ from requested nets. Restored placement.')
        return dict(wired=True,verified_nets=len(expected),packages=units,switch_keys=keys,layout=result,
                    stage_path=stage('wired'))
    except Exception as e:
        raise RuntimeError(f'{e}. Placement checkpoint: {snapshot}. Inspect native_pin_table before continuing.') from e
