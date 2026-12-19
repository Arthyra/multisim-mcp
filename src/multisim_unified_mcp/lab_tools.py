"""Gateway additions for lab drawings and measured simulation results."""
from math import isfinite
from pathlib import Path
from time import monotonic, sleep

from .drawing_review import fit_page
from .lab_signals import measure, raw_trace, render_audio, vector
from .sheet_layout import sheet_canvas, sheet_unit_references
from .wiring import terminal_groups


ALIASES = {'逻辑开关': 'INTERACTIVE_DIGITAL_CONSTANT', '逻辑探针': 'PROBE_DIG',
           '扬声器': 'SPEAKER', '喇叭': 'SPEAKER', '双向移位寄存器': '74LS194',
           '与非门': '74LS00', '可逆计数器': '74LS193', '双D触发器': '74LS74',
           '定时器': 'NE555', '电阻': 'RESISTOR', '电容': 'CAPACITOR', '接地': 'GROUND'}


def library_feedback(result):
    query = result['query'].strip().upper()
    if not result['results'] and query in ('XLV','XLV1','SPEAKER','LOUDSPEAKER','SPKR'):
        return {**result, 'instrument_hint': (
            'Library search cannot place the virtual XLV Speaker. '
            'Use native_place_instrument(kind=XLV, x=..., y=...) on a managed working copy. '
            'A fixed-tone buzzer cannot reproduce the input waveform. '
            'Verify the timer output separately and report playback as unverified if XLV is unavailable.')}
    if query.startswith('PROBE_DIG'):
        return {**result,'verification_hint':'Use PROBE_DIG_RED/GREEN/BLUE/ORANGE for live F5 readings. Plain PROBE_DIG is unsupported.'}
    if query in ('XSC','XSC1','OSCILLOSCOPE'):
        return {**result,'instrument_hint':'Use native_place_instrument(kind=XSC, x=..., y=...).'}
    if result['results'] and query in ('74LS74','74LS74N'):
        return {**result,'package_hint':'74LS_IC 74LS74N exposes both flip-flops in one symbol. Check native_pin_table.'}
    return result


def output_warnings(state):
    """Screen visible terminal groups. A high impedance input is not proof of a floating node."""
    parts = {c['id']: c['ref'] for c in state['components']}
    warnings = []
    for net in terminal_groups(state['wires']):
        pins = sorted((parts.get(key, key), pin) for key, pin in net)
        if len(pins) > 1 and any(r.startswith('C') and r[1:].isdigit() for r, _ in pins) and all(
                (r.startswith('C') and r[1:].isdigit()) or r.startswith(('XLV', 'XSC')) for r, _ in pins):
            warnings.append(dict(kind='check_dc_path', pins=pins,
                                 reason='Only capacitor/instrument references visible. Verify DC return in model.'))
    return warnings


def pin_selector(state, selector):
    ref, sep, pin = selector.partition('.')
    sheet, _ = sheet_unit_references(state)
    hits = [(part, p) for part in sheet['components'] if part['ref']==ref
            for p in part['pins'] if p['name']==pin]
    if not sep or len(hits)!=1:
        raise ValueError(f'Use an unambiguous planning_ref.pin from native_pin_table: {selector}')
    return hits[0]


def select_project(host, path):
    target = Path(path)
    if not target.is_absolute() or not target.is_file() or target.suffix.lower() != '.ms14':
        raise ValueError('Use an existing absolute .ms14 path')
    target = target.resolve()
    if host.agent and (host.isolated or host.owned):
        raise ValueError('Close the managed session before selecting another open project')
    matches = [p for p in host.list_projects()['projects'] if p.get('path') and Path(p['path']).resolve() == target]
    if len(matches) != 1:
        raise ValueError('Expected exactly one open project matching this path')
    if host.isolated or host.owned:
        raise ValueError('Only switch between user-opened projects')
    if matches[0]['selected'] and host.source == target:
        return dict(source_path=str(target), reused=True)
    if host.call('inspect').get('modified') or host.interactive_status()['state_name'] not in ('stopped', 'unprepared'):
        raise ValueError('Save pending edits and stop F5 before switching projects')
    pid = host.process.pid
    host.close()
    result = host.attach(pid, matches[0]['index'])
    if host.source != target:
        host.close()
        raise RuntimeError('The open project list changed. Detached without editing.')
    return {**result, 'handles_invalidated': True}


def validate_sequence(indicators, expected, cycles, step, delay, tolerance, timeout):
    if not indicators or len(set(indicators)) != len(indicators) or not expected or any(
            len(row) != len(indicators) or set(row)-set('01') for row in expected):
        raise ValueError('Use distinct indicators and one binary digit per indicator')
    if not all(map(isfinite, (step, delay, tolerance, timeout))) or not (
            0 <= delay and 0 < tolerance < step/2 and 0 < timeout <= 480 and 1 <= cycles <= 100
            and len(expected)*cycles <= 5000):
        raise ValueError('Invalid timing or cycle count')


def spice_voltage(state, target, deck):
    """Resolve from the actual exported SPICE nodes, never from schematic net numbers."""
    parts = {p['id']:p for p in state['components']}
    group = next((g for g in terminal_groups(state['wires']) if target in g), ())
    # Only two-terminal primitives with known node order are unambiguous.
    anchors = {}
    for ident,pin in group:
        if ident not in parts or pin not in ('1','2') or len(parts[ident]['pins'])!=2:
            continue
        key = parts[ident]['ref'].lower()
        if key and key[0] in 'rclvi':
            anchors[key[0]+key] = int(pin)
    nodes = set()
    for line in deck.splitlines():
        fields = line.lower().split()
        if not fields:
            continue
        if fields[0]=='.subckt':
            break
        idx = anchors.get(fields[0])
        if idx and len(fields)>2:
            nodes.add(fields[idx])
    if len(nodes)!=1:
        raise ValueError('No unique SPICE node from a connected two-terminal part. Specify V(node) from the RAW vectors.')
    return f'V({nodes.pop()})'


def sampled_changes(rows, selectors):
    """Only compare consecutive valid samples. Edges between samples are unknown."""
    summary = {}
    for index,name in enumerate(selectors):
        samples = [row['internal'][index] if row['valid'] else '?' for row in rows]
        changed = [i for i,(a,b) in enumerate(zip(samples,samples[1:]),2)
                   if a!=b and '?' not in (a,b)]
        summary[name] = dict(changes=len(changed),first_change_beats=changed[:12],
                             unknown=samples.count('?'),levels=sorted(set(samples)-{'?'}))
    return summary


def monitor_pins(host, selectors, run):
    """Add temporary stock probes to a private stopped drawing, restoring its exact snapshot."""
    if not 1 <= len(selectors) <= 12 or len(set(selectors))!=len(selectors):
        raise ValueError('Choose 1..12 distinct internal ref.pin signals')
    if not host.owned or host.interactive_status()['state_name'] not in ('stopped','unprepared'):
        raise ValueError('Internal probes require a stopped private copy')
    state = host.call('layoutState')
    if len(host.call('projects')['projects'])!=1:
        raise ValueError('Use a single project for temporary probes')
    names = {p['ref'] for p in state['components']}
    refs = []
    edits = []
    width = state['page']['width']
    height = max(state['page']['height'],108*len(selectors)+90)
    edits.append(dict(operation='sheetSize',arguments=dict(width=width+180,height=height)))
    targets = []
    for i,selector in enumerate(selectors):
        part,pin = pin_selector(state,selector)
        if not pin.get('connections'):
            raise ValueError(f'Cannot monitor an unwired pin: {selector}')
        ref = f'XMON{i+1}'
        if ref in names:
            raise ValueError(f'Temporary reference already in use: {ref}')
        refs.append(ref)
        targets.append((part['id'],pin['name']))
        edits.append(dict(operation='place',arguments=dict(name='PROBE_DIG_BLUE',ref=ref,
                                                           x=width+90,y=90+i*108,anchor='center')))

    checkpoint = host.checkpoint()
    undo,redo = list(host.undo_stack),list(host.redo_stack)
    host.temporary_probes = True
    try:
        host.batch(edits)
        placed = host.call('layoutState')
        probe_pins = {p['ref']:p['pins'][0] for p in placed['components'] if p['ref'] in refs}
        wires = []
        for ref,selector in zip(refs,selectors):
            part,src = pin_selector(placed,selector)
            dest = probe_pins[ref]
            points = [dict(x=src['x'],y=src['y'])]
            if src['x']!=dest['x'] and src['y']!=dest['y']:
                points.append(dict(x=dest['x'],y=src['y']))
            points.append(dict(x=dest['x'],y=dest['y']))
            wires.append(dict(operation='connect_endpoints',arguments=dict(
                source=dict(ref=part['id'],pin=src['name']),target=dict(ref=ref,pin='1'),points=points)))
        host.batch(wires)
        after = host.call('layoutState')
        ids = {p['ref']:p['id'] for p in after['components'] if p['ref'] in refs}
        groups = terminal_groups(after['wires'])
        probes = {(ids[r],'1') for r in refs}
        if ({g-probes for g in groups if g-probes}!=terminal_groups(state['wires'])
            or not all(any(t in g and (ids[r],'1') in g for g in groups) for t,r in zip(targets,refs))):
            raise RuntimeError('Temporary probe changed connectivity')
        # Freshly drawn probes can remain dark until Multisim rebuilds the model.
        host.restore(host.checkpoint())
        result = run(refs)
        result.update(watch=selectors,handles_invalidated=True,
                      sampled_changes=sampled_changes(result['rows'],selectors))
        return result
    finally:
        host.temporary_probes = False
        if host.interactive_status()['state_name'] not in ('stopped','unprepared'):
            raise RuntimeError(f"Stop F5 before restoring: {checkpoint['path']}")
        host.restore(checkpoint)
        host.undo_stack[:],host.redo_stack[:] = undo,redo


def sample_f5(host, indicators, expected, cycles, step, delay, tolerance, timeout, reset, monitors=None):
    from .design_flow import sequence_diagnosis
    result = _sample_f5(host, indicators, expected, cycles, step, delay, tolerance, timeout, reset, monitors)
    if not result['passed']:
        result['diagnosis'] = sequence_diagnosis(result, expected, step)
    return result


def _sample_f5(host, indicators, expected, cycles, step, delay, tolerance, timeout, reset, monitors=None):
    validate_sequence(indicators, expected, cycles, step, delay, tolerance, timeout)
    refs = [reset] if reset else []
    def snapshot(changes=None):
        return host.call('f5LogicSnapshot', dict(input_refs=refs if changes or previous is None else [],
                                                 changes=changes or {}, indicator_refs=[] if changes else indicators + (monitors or [])))

    status = host.interactive_status()['state_name']
    if status not in ('running', 'unprepared', 'stopped'):
        raise ValueError('Use a stopped or running simulation')
    started = status != 'running'
    original = None
    rows = []
    class SampleDeadline(TimeoutError):
        pass

    base = None
    deadline = monotonic() + timeout
    previous = None
    max_gap = 0.0

    def timed():
        nonlocal previous, max_gap
        while monotonic() < deadline:
            sample = snapshot()
            now = sample.get('simulation_time_s')
            if now is not None:
                if not isfinite(now) or previous is not None and now < previous:
                    raise RuntimeError('Invalid simulation clock')
                if previous is not None:
                    max_gap = max(max_gap, now - previous)
                previous = now
                return now, sample
            sleep(.025)
        raise SampleDeadline

    try:
        if started and not host.control_interactive('start', 10).get('transition_confirmed'):
            raise RuntimeError('F5 did not start')
        base, initial = timed()
        if reset:
            original = initial['inputs'][reset]
            snapshot({reset: 0})
            held, _ = timed()
            while timed()[0] < held + min(.1, step/4):
                sleep(.02)
            released = snapshot({reset: 1})
            base = released.get('simulation_time_s')
            if base is None:
                base, _ = timed()
        max_gap = 0.0
        for i in range(len(expected)*cycles):
            due = base + delay + i*step
            now, sample = timed()
            while now < due:
                earlier = now, sample
                sleep(min(.02, (due-now)/5))
                now, sample = timed()
                if now >= due and due - earlier[0] < now - due:
                    now, sample = earlier
                    break
            bits = {s['ref']: s['state'] for s in sample['indicators']}
            actual = ''.join(str(bits[r]) if bits.get(r) in (0,1) else '?' for r in indicators)
            want = expected[i % len(expected)]
            valid = abs(now-due) <= tolerance and '?' not in actual
            rows.append(dict(beat=i+1, target_s=due, time_s=now, expected=want, actual=actual,
                             valid=valid, matched=(actual == want if valid else None)))
            if monitors:
                rows[-1]['internal'] = ''.join(str(bits[r]) if bits.get(r) in (0,1) else '?' for r in monitors)
    except SampleDeadline:
        return dict(rows=rows, indicators=indicators, baseline_s=base, max_poll_gap_s=max_gap,
                    passed=False, complete=False, reason='sample_deadline', timeout_s=timeout,
                    last_simulation_time_s=previous, requested=len(expected)*cycles,
                    next_beat=len(rows)+1, missed=[r['beat'] for r in rows if not r['valid']])
    finally:
        try:
            if original is not None and snapshot({reset: original})['inputs'][reset] != original:
                raise RuntimeError('Reset switch restoration failed')
        finally:
            if started and not host.control_interactive('stop', 10).get('transition_confirmed'):
                raise RuntimeError('F5 did not stop')
    return dict(rows=rows, indicators=indicators, baseline_s=base, max_poll_gap_s=max_gap,
                complete=True, passed=all(row['matched'] is True for row in rows),
                missed=[row['beat'] for row in rows if not row['valid']])


def package_table(state):
    packages = {}
    gates = []
    occupied = {}
    planning, _ = sheet_unit_references(state)
    for part, planned in zip(state['components'], planning['components']):
        ref = part['ref']
        label = next((v['text'] for v in part.get('labels', ()) if v['kind'] == 'reference'
                      and v.get('text')), ref)
        visible = [{'pin': p['name'], 'number': p.get('physical_number')} for p in part['pins']]
        packages.setdefault(ref, []).append(dict(unit=label, native_ref=ref, planning_ref=planned['ref'],
                                                visible=visible,
                                                hidden=part.get('hidden_power_pins', [])))
        if part.get('stock_model', '').upper() in ('74LS00N', '74LS00'):
            outputs = {p['name'].upper() for p in part['pins']}
            if {'1Y','2Y','3Y','4Y'} <= outputs:
                packages[ref][-1]['all_gates_present'] = True
            else:
                gates.append(label)
                occupied.setdefault(ref,set()).update(i for i in range(1,5) if f'{i}Y' in outputs)
    groups = [gates[i:i+4] for i in range(0, len(gates), 4)]
    return dict(packages=packages, suggested_ls00_groups=groups,
                free_ls00_sections={ref: sorted({2,3,4}-used) for ref,used in occupied.items() if used},
                ls00_allocation=[dict(package_index=i+1, units=dict(zip('ABCD', group)))
                                 for i, group in enumerate(groups)])


def pin_display(host, symbol_names=None, footprint_names=None):
    options = {key: value for key, value in dict(symbol_names=symbol_names,
                footprint_names=footprint_names).items() if value is not None}
    with host.lock:
        before = host.call('pinDisplay', {})
        if not options or all(before['native_preferences'][key] == int(options[name])
                              and set(before['pins'][name]) <= {str(int(options[name]))}
                              for key, name in [('Show Pin Name','symbol_names'),('Show Pin Number','footprint_names')]
                              if name in options):
            return before
        if host.interactive_status()['state_name'] not in ('stopped','unprepared'):
            raise ValueError('Stop F5 before changing pin display')
        checkpoint = host.checkpoint()
        try:
            result = host.call('pinDisplay', options)
            host.call('markModified')
        except Exception:
            host.restore(checkpoint)
            raise
        host.undo_stack.append(checkpoint)
        host.redo_stack.clear()
        return result


def install_lab_tools(server, require_profile, plans, identity, register, managed_copies):
    host = server.host

    @server.server.tool()
    @server.checked
    def native_auto_fit_page(margin: int = 54) -> dict:
        """Preview an expand-only ISO sheet. Apply the plan_id via native_apply_layout_plan. Negative coordinates require moving parts first."""
        if not 0 <= margin <= 500:
            raise ValueError('Use a margin of 0..500 sheet units')
        with host.lock:
            state = host.call('layoutState')
            result = fit_page(state, margin)
            _, op = sheet_canvas(state, result['canvas'])
            if op and not any(result['shift_required']):
                result['plan_id'] = register(plans, identity(host, state), [op], terminal_groups(state['wires']))
            return result

    @server.server.tool()
    @server.checked
    def native_select_project(source_path: str) -> dict:
        """Select a unique already open saved file by absolute path. Reject managed sessions, active F5 and unsaved current edits. Refresh handles afterwards."""
        with host.lock:
            if host.working and Path(host.working) in managed_copies:
                raise ValueError('Close the managed working copy first')
            result = select_project(host, source_path)
            plans.clear()
            return result

    @server.server.tool()
    @server.checked
    def native_diagnose_simulation() -> dict:
        """Read F5 status, visible DC path risks and native diagnostics. Does not restart the simulator or modify settings."""
        with host.lock:
            status = host.interactive_status()
            state = host.call('circuitStateWithPower', {'include_parameters': False})
            return dict(project=host.call('inspect')['projectPath'], interactive=status,
                        warnings=output_warnings(state), analysis=host.analysis_status(),
                        netlist=host.agent.exports_sync.diagnostics(),
                        missing_supplies=[(c['ref'], p) for c in state['components']
                                          for p in c.get('hidden_power_pins', []) if p['net'] is None])

    @server.server.tool()
    @server.checked
    def native_verify_sequence(indicators: list[str], expected: list[str], step_s: float = 1,
                               cycles: int = 1, first_sample_s: float = .5, tolerance_s: float = .2,
                               timeout_s: float = 90, reset_ref: str | None = None,
                               watch: list[str] | None = None) -> dict:
        """Check F5 indicators by beat. Optional active-low reset. watch=['U1.CLK','U2.QA'] samples temporary internal probes in order on a stopped managed copy, then restores the sheet and invalidates handles."""
        require_profile()
        with host.lock:
            args = (host, indicators, expected, cycles, step_s, first_sample_s, tolerance_s, timeout_s, reset_ref)
            if watch:
                if host.working not in managed_copies:
                    raise ValueError('Use native_open_copy without output_path for temporary probes')
                validate_sequence(indicators, expected, cycles, step_s, first_sample_s, tolerance_s, timeout_s)
                return monitor_pins(host,watch,lambda refs: sample_f5(*args,monitors=refs))
            result = sample_f5(*args)
            if not result['passed'] and host.working in managed_copies:
                sheet,_ = sheet_unit_references(host.call('layoutState'))
                control_pins = {'CLK','1CLK','2CLK','UP','DOWN','S1','S0','~LOAD','~CLR','CLR','~1CLR','~2CLR'}
                candidates = [f"{p['ref']}.{q['name']}" for p in sheet['components'] for q in p['pins']
                              if q['name'] in control_pins and q.get('connections')]
                if candidates:
                    result['diagnosis']['suggested_watch'] = candidates[:12]
            return result

    @server.server.tool()
    @server.checked
    def native_compare_startup(indicators: list[str], expected: list[str], reset_ref: str,
                               step_s: float = 1, cycles: int = 1, tolerance_s: float = .32,
                               timeout_s: float = 90) -> dict:
        """Compare F5 starting high against an active-low reset pulse. Use a stopped working copy with real-time pacing. Sample at half-step from startup or three quarters of a step from release. Restore initial switch."""
        require_profile()
        with host.lock:
            if not reset_ref or host.interactive_status()['state_name'] not in ('unprepared','stopped'):
                raise ValueError('Stop F5 and supply the reset switch reference')

            def switch(value):
                if not host.control_interactive('start',10).get('transition_confirmed'):
                    raise RuntimeError('Could not start F5')
                try:
                    return host.call('setLogicInput', dict(ref=reset_ref, state=value))['previous']
                finally:
                    if not host.control_interactive('stop',10).get('transition_confirmed'):
                        raise RuntimeError('Could not stop F5')

            validate_sequence(indicators, expected, cycles, step_s, step_s*.75, tolerance_s, timeout_s)
            original = switch(1)
            try:
                direct = sample_f5(host, indicators, expected, cycles, step_s, step_s*.5, tolerance_s, timeout_s, None)
                reset = sample_f5(host, indicators, expected, cycles, step_s, step_s*.75, tolerance_s, timeout_s, reset_ref)
                return dict(direct=direct, reset=reset,
                            corrected_beats=[a['beat'] for a,b in zip(direct['rows'],reset['rows'])
                                             if a['matched'] is False and b['matched'] is True])
            finally:
                if original != 1:
                    switch(original)

    @server.server.tool()
    @server.checked
    def native_distribute_ground(apply: bool = False) -> dict:
        """Preview replacing a shared analog 0 rail with local GROUND symbols below downward pins. Retain direct drops. Reject named wires, ambiguous grounds or blocked sites. One undoable edit."""
        from .wiring import ground_plan, grounded_groups
        require_profile()
        with host.lock:
            state = host.call('branchState')
            drops, edits = ground_plan(state)
            if apply and edits:
                before = grounded_groups(state)
                host.edit_sequence(edits, {})
                try:
                    after = host.call('circuitState')
                    if grounded_groups(after) != before or len(after['components']) != len(state['components'])+len(drops):
                        raise RuntimeError('Ground connectivity check failed')
                except Exception:
                    host.history('undo')
                    raise
            return dict(drops=drops, applied=bool(apply and edits))

    @server.server.tool()
    @server.checked
    def native_pin_table() -> dict:
        """List physical numbers, named pins, hidden power and actual units grouped by package. Suggested LS00 grouping is read-only, never rename gates to imitate packaging."""
        with host.lock:
            return package_table(host.call('circuitStateWithPower', {'include_parameters': False, 'stock_models': True}))

    @server.server.tool()
    @server.checked
    def native_pin_display(symbol_names: bool | None = None, footprint_names: bool | None = None) -> dict:
        """Read or set symbol pin names and footprint pin names on the current sheet. Native values 0/1/2 mean off/on/mixed. Save to persist."""
        return pin_display(host, symbol_names, footprint_names)

    def plot(raw_path):
        return host.read_waveform(raw_path, 0, 2**31-1)

    @server.server.tool()
    @server.checked
    def native_measure_oscillation(signal: str, period_hint_s: float, use_initial_conditions: bool = True,
                                   threshold: float | None = None) -> dict:
        """Run a self-starting oscillator transient and measure T, f and high duty. signal is ref.pin (U1.OUT) or V(node). Uses 12 estimated periods, skips first two. UIC bypasses the DC operating point for this run only."""
        if not isfinite(period_hint_s) or not 0 < period_hint_s < 1e6:
            raise ValueError('Provide a positive finite period estimate in seconds below 1e6')
        with host.lock:
            if host.interactive_status()['state_name'] not in ('unprepared','stopped'):
                raise ValueError('Stop F5 before transient analysis')
            state = host.call('circuitStateWithPower', {})
            name = signal
            if not (signal.upper().startswith('V(') and signal.endswith(')')):
                part, pin = pin_selector(state,signal)
                target = (part['id'],pin['name'])
                name = None
            step, stop = max(period_hint_s/5000, min(period_hint_s/200, 1e-6)), 12*period_hint_s
            run = host.run_analysis(analysis='tran',step=step,stop=stop,
                                    use_initial_conditions=use_initial_conditions)
            path = run['raw_path']
            if name is None:
                deck = Path(run['netlist_path']).read_text(encoding='utf-8',errors='replace')
                try:
                    name = spice_voltage(state,target,deck)
                except ValueError as exc:
                    return dict(measured=False,raw_path=path,reason=str(exc),next_tool='native_measure_signal',
                                voltage_vectors=[v['name'] for v in run['vectors'] if v['kind']=='voltage'][:40])
            result = dict(signal=signal, vector=name, raw_path=path, step_s=step, stop_s=stop,
                          use_initial_conditions=use_initial_conditions, warnings=output_warnings(state))
            try:
                values = measure(*vector(plot(path),name,2*period_hint_s),threshold)
            except ValueError as exc:
                return dict(result, measured=False, reason=str(exc), next_tool='native_measure_signal',
                            voltage_vectors=[v['name'] for v in run['vectors'] if v['kind']=='voltage'][:40])
            return dict(result, measured=True, **values)

    @server.server.tool()
    @server.checked
    def native_measure_signal(raw_path: str, signal: str, start_s: float = 0,
                              stop_s: float | None = None, threshold: float | None = None) -> dict:
        """Compute T, f, high/low width, duty percent and peak-to-peak from complete cycles of a saved transient vector."""
        return measure(*vector(plot(raw_path), signal, start_s, stop_s), threshold)

    @server.server.tool()
    @server.checked
    def native_capture_digital_trace(raw_path: str, signals: list[str], start_s: float, step_s: float,
                                     count: int, threshold: float = 2.5, expected: list[str] | None = None) -> dict:
        """Threshold real transient voltage vectors. Return interpolated transitions and compare against repeating bit strings. For pure F5 indicators use native_verify_sequence."""
        return raw_trace(plot(raw_path), signals, threshold, start_s, step_s, count, expected)

    @server.server.tool()
    @server.checked
    def native_waveform_audio(raw_path: str, signal: str, start_s: float = 0, stop_s: float | None = None,
                              sample_rate: int = 44100, output_path: str | None = None, play: bool = False) -> dict:
        """Analyze AC RMS/silence, optionally export a new WAV or play via Windows only on explicit request. Uses transient voltage, not XLV1's private buffer. No volume changes."""
        return render_audio(*vector(plot(raw_path), signal, start_s, stop_s), sample_rate, output_path, play)

    @server.server.tool()
    @server.checked
    def native_speaker_panel(component_ref: str, play: bool = False, duration_s: float | None = None,
                             sample_rate: int | None = None) -> dict:
        """Inspect an open Speaker-XLV panel in the attached editor. Request settings or playback only with explicit user intent. Standard Windows controls only. No system volume changes."""
        from .instrument_panel import speaker
        with host.lock:
            if not host.agent:
                raise RuntimeError('Attach or open the target project first')
            if len(host.list_projects()['projects']) != 1:
                raise RuntimeError('Cannot disambiguate Speaker windows across multiple open documents')
            if (play or duration_s is not None or sample_rate is not None) and host.interactive_status()['state_name'] not in ('stopped', 'unprepared'):
                raise ValueError('Stop F5 before setting or playing the Speaker')
            return speaker(host.process.pid, component_ref, play, duration_s, sample_rate)

    @server.server.tool()
    @server.checked
    def native_capture_speaker(duration_s: float, timeout_s: float = 90, component_ref: str = "XLV1") -> dict:
        """Open the Speaker panel first. Start F5 from stopped, wait for a configured Speaker acquisition interval in simulated seconds and stop. Does not assert that XLV1 recorded sound."""
        if not 0 < duration_s <= 30 or not 0 < timeout_s <= 480:
            raise ValueError('Invalid duration or deadline')
        with host.lock:
            if host.interactive_status()['state_name'] not in ('stopped', 'unprepared'):
                raise ValueError('F5 must be stopped')
            from .instrument_panel import speaker
            if len(host.list_projects()['projects']) != 1:
                raise ValueError('Use a single open document')
            speaker(host.process.pid, component_ref)
            deadline = monotonic() + timeout_s
            try:
                if not host.control_interactive('start', 10).get('transition_confirmed'):
                    raise RuntimeError('Start was not confirmed')
                while monotonic() < deadline:
                    status = host.interactive_status()
                    if status.get('error_count') or status['state_name'] != 'running':
                        raise RuntimeError(str(status.get('errors') or status['state_name']))
                    now = status.get('simulation_time_s')
                    if now is not None and now >= duration_s:
                        return dict(simulation_time_s=now, recording_verified=False)
                    sleep(.05)
                raise TimeoutError('F5 did not reach the acquisition interval')
            finally:
                if host.interactive_status()['state_name'] == 'running':
                    if not host.control_interactive('stop', 10).get('transition_confirmed'):
                        raise RuntimeError('F5 stop not confirmed')

    @server.server.tool()
    @server.checked
    def native_recovery_checkpoint() -> dict:
        """Create a native snapshot before simulation. After a crash open its path with native_open_copy. This never overwrites the source."""
        with host.lock:
            if host.interactive_status()['state_name'] not in ('stopped', 'unprepared'):
                raise ValueError('Stop F5 before taking a checkpoint')
            return host.checkpoint()

    server.server.remove_tool('native_search_library')

    @server.server.tool()
    @server.checked
    def native_search_library(query: str, limit: int | None = 20, family: str = '', group: str = '') -> dict:
        """Search the native database by name or Chinese lab alias such as 逻辑开关, 与非门, 双向移位寄存器. A speaker part need not be an XLV instrument."""
        if limit is not None and limit < 1:
            raise ValueError('Invalid search size')
        result = host.call('librarySearch', dict(query=ALIASES.get(query.strip(), query), limit=limit,
                                                 family=family, group=group))
        return library_feedback(result)
