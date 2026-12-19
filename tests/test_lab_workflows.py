from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
import wave

from multisim_unified_mcp.drawing_review import fit_page, layered_trials, score_sheet, supply_trials
from multisim_unified_mcp.lab_signals import measure, raw_trace, render_audio, vector
from multisim_unified_mcp.lab_tools import output_warnings, package_table, sample_f5, select_project


def pin(ref, number, x, y):
    return dict(ref=ref, id=ref+number, component_id=ref, pin=number, name=number, x=x, y=y)


def wire(a, b):
    return dict(id=a['id']+b['id'], source=a, target=b, points=[a, b])


class LibraryFeedbackTests(TestCase):
    def test_instrument_and_dual_package(self):
        from multisim_unified_mcp.lab_tools import library_feedback, ALIASES
        empty = dict(query=ALIASES['喇叭'],results=[])
        self.assertIn('cannot place',library_feedback(empty)['instrument_hint'])
        for query in ('SPEAKER','74LS00N'):
            match = dict(query=query,results=[{}])
            self.assertEqual(library_feedback(match),match)
        dual = dict(query='74ls74n',results=[{}])
        self.assertIn('both flip-flops',library_feedback(dual)['package_hint'])


class DrawingTests(TestCase):
    def setUp(self):
        self.page = dict(width=960, height=720, bounds=dict(left=0, top=0, right=960, bottom=720))

    def test_off_sheet_and_crossing(self):
        lines = [wire(pin('A','1',90,90), pin('B','1',1260,90)),
                 wire(pin('C','1',180,9), pin('D','1',180,225))]
        state = dict(components=[], page=self.page, wires=lines)
        result = score_sheet(state, [])
        self.assertEqual(result['crossings'], 1)
        self.assertEqual(result['blockers'], ['off_page'])
        self.assertEqual(result['page']['paper'], 'A3')
        self.assertGreater(result['page']['canvas'][0], 1260)
        self.assertEqual(self.page['width'], 960)

    def test_negative_coordinates_need_shift(self):
        state = dict(components=[dict(bounds=dict(left=-90, top=-45, right=60, bottom=65))],
                     page=self.page, wires=[])
        self.assertEqual(fit_page(state)['shift_required'], [90,45])

    def test_no_splitting_shared_ground(self):
        g = pin('0','GND',90,450)
        parts = {'0': dict(pins=[g])}
        one = wire(g, pin('U1','GND',180,90))
        two = wire(g, pin('U2','GND',270,90))
        self.assertEqual(supply_trials(parts,[one],{'0'})['local_supply_45']['0'], (90,-315))
        self.assertFalse(supply_trials(parts,[one,two],{'0'}))
        self.assertFalse(supply_trials(parts,[one],set()))
        parts['0'] = dict(ref='0', pins=[dict(name='1')])
        self.assertIn('local_supply_45', supply_trials(parts,[one],{'0'}))

    def test_output_bank_order_and_locked_component(self):
        parts = {r: dict(body_bounds=dict(left=90, right=135, top=90, bottom=144),
                         pins=[pin(r,'IN',90,99)]) for r in ['U','X3','X2','X1']}
        links = [wire(pin('U',str(i),135,90+i*9),parts['X'+str(i)]['pins'][0]) for i in (3,1,2)]
        drafts = layered_trials(parts, links, set(parts), self.page['bounds'])
        self.assertEqual(len(drafts),2)
        for moves in drafts.values():
            self.assertLess(moves['X1'][1], moves['X2'][1])
            self.assertLess(moves['X2'][1], moves['X3'][1])
            self.assertLess(moves['U'][0], moves['X1'][0])
        self.assertFalse(layered_trials(parts,links,{'U'},self.page['bounds']))

    def test_coupling_capacitor_and_speaker(self):
        cap = pin('C3','2',81,90)
        state = dict(components=[], wires=[wire(cap,pin('XLV1','Input',162,90))])
        self.assertEqual(output_warnings(state)[0]['kind'],'check_dc_path')
        state['wires'].append(wire(cap,pin('R3','1',81,180)))
        self.assertFalse(output_warnings(state))

    def test_units(self):
        parts = [dict(ref='U1', id=letter, labels=[dict(kind='reference',text='U1'+letter)],
                      pins=[dict(name='Y', physical_number=str(n))], stock_model='74LS00N')
                 for n, letter in [(3,'A'), (6,'B')]]
        parts.append(dict(ref='U2',id='full',stock_model='74LS00N',
                          pins=[dict(name=f'{n}Y') for n in range(1,5)]))
        table = package_table(dict(components=parts, wires=[]))
        self.assertTrue(table['packages']['U2'][0]['all_gates_present'])
        self.assertEqual(table['suggested_ls00_groups'], [['U1A','U1B']])
        self.assertEqual(table['packages']['U1'][1]['visible'][0]['number'], '6')


class SignalTests(TestCase):
    def setUp(self):
        self.plot = dict(digital=False, complex=False, variables=[
            dict(index=0, name='time', native_name='t', kind='time'),
            dict(index=1, name='V(4)', native_name='n2', kind='voltage')],
            rows=[[i*.001, 5 if i%6 in (1,2,3,4) else 0] for i in range(16)])

    def test_whole_cycles_only(self):
        result = measure(*vector(self.plot, 'v(4)'))
        self.assertAlmostEqual(result['period_s'], .006)
        self.assertAlmostEqual(result['high_s'], .004)
        self.assertAlmostEqual(result['duty_percent'], 200/3)
        self.assertEqual(result['cycles'], 2)

    def test_numeric_noise(self):
        with self.assertRaises(ValueError):
            measure([0,1,2,3],[3,3+1e-14,3,3+1e-14])

    def test_mismatch_and_bounds(self):
        result = raw_trace(self.plot,['n2'],2.5,0,.001,5,['0','1','1','0','1'])
        self.assertEqual([m['sample'] for m in result['mismatches']],[4])
        self.assertFalse(result['passed'])
        with self.assertRaises(ValueError):
            raw_trace(self.plot,['n2'],2.5,0,.001,17,None)

    def test_wav_and_no_overwrite(self):
        with TemporaryDirectory() as folder:
            path = str(Path(folder)/'clip.wav')
            report = render_audio(*vector(self.plot,'n2'), 8000, path)
            self.assertFalse(report['silent'])
            with wave.open(path) as f:
                self.assertEqual(f.getnframes(),120)
            with self.assertRaises(FileExistsError):
                render_audio(*vector(self.plot,'n2'),8000,path)
        self.assertTrue(render_audio([0,.001],[5,5],8000)['silent'])

    def test_late_sample_not_a_pass(self):
        host = Mock()
        host.interactive_status.return_value = {'state_name':'running'}
        host.call.side_effect = [dict(simulation_time_s=t, indicators=[dict(ref='X1',state=1)])
                                 for t in (0,.5,2)]
        result = sample_f5(host,['X1'],['1'],2,1,.5,.2,10,None)
        self.assertEqual(result['missed'],[2])
        self.assertFalse(result['passed'])
        host.control_interactive.assert_not_called()

    def test_timeout_preserves_rows_but_never_passes(self):
        from unittest.mock import patch
        for times, count in [([0,11],0),([0,1,2,11],1)]:
            host = Mock()
            host.interactive_status.return_value = {'state_name':'stopped'}
            host.control_interactive.return_value = dict(transition_confirmed=True)
            host.call.side_effect = [dict(simulation_time_s=t, indicators=[dict(ref='X1',state=1)])
                                     for t in (0,.5)]
            with patch('multisim_unified_mcp.lab_tools.monotonic',side_effect=times):
                result = sample_f5(host,['X1'],['1'],2,1,.5,.2,10,None)
            self.assertFalse(result['passed'])
            self.assertFalse(result['complete'])
            self.assertEqual(len(result['rows']),count)
            self.assertEqual(result['next_beat'],count+1)
            self.assertEqual(result['last_simulation_time_s'],.5 if count else None)
            host.control_interactive.assert_called_with('stop',10)

    def test_reset_restored_on_error(self):
        host = Mock()
        host.interactive_status.return_value = {'state_name':'stopped'}
        host.control_interactive.return_value = dict(transition_confirmed=True)
        host.call.side_effect = [dict(simulation_time_s=0,inputs={'U5':1}), {},
                                 RuntimeError('clock failed'),dict(inputs={'U5':1})]
        with self.assertRaisesRegex(RuntimeError,'clock failed'):
            sample_f5(host,['X1'],['1'],1,1,.5,.2,10,'U5')
        self.assertEqual(host.call.call_args.args[1]['changes'],{'U5':1})
        host.control_interactive.assert_called_with('stop',10)

    def test_project_switch_preserves_dirty_session(self):
        with TemporaryDirectory() as d:
            path = Path(d)/'example.ms14'
            path.touch()
            host = Mock(isolated=False,owned=False)
            host.list_projects.return_value = dict(projects=[dict(path=str(path),selected=False,index=1)])
            host.call.return_value = dict(modified=True)
            with self.assertRaises(ValueError):
                select_project(host,str(path))
            host.close.assert_not_called()


class RecoveryTests(TestCase):
    def test_destroyed_script_never_probes_live_editor(self):
        from subprocess import TimeoutExpired
        from threading import RLock
        from multisim_unified_mcp.native_worker import protected_analysis

        host = Mock(lock=RLock(), owned=True, isolated=True)
        host.process.poll.return_value = None
        host.process.wait.side_effect = TimeoutExpired('multisim', 10)
        host.checkpoint.return_value = {'path': 'backup.ms14', 'document': {}}
        run = Mock(side_effect=RuntimeError('script has been destroyed'))
        with self.assertRaisesRegex(RuntimeError, 'script has been destroyed.*backup.ms14'):
            protected_analysis(host, run)
        run.assert_called_once()
        host.call.assert_not_called()
        host.close.assert_not_called()
        host.open_recovery.assert_not_called()

    def test_destroyed_script_waits_for_exit_before_recovery(self):
        from threading import RLock
        from multisim_unified_mcp.native_worker import protected_analysis

        host = Mock(lock=RLock(), owned=True, isolated=True, handle_generation=1)
        host.process.poll.side_effect = [None, 1]
        host.process.wait.return_value = 1
        host.checkpoint.return_value = {'path': 'backup.ms14', 'document': {}}
        run = Mock(side_effect=RuntimeError('script has been destroyed'))
        with self.assertRaisesRegex(RuntimeError, 'Reopened pre-analysis'):
            protected_analysis(host, run)
        host.process.wait.assert_called_once_with(timeout=10)
        host.call.assert_not_called()
        run.assert_called_once()
        host.open_recovery.assert_called_once_with(host.checkpoint.return_value, {})

    def test_crash_reopens_once_without_retry(self):
        from threading import RLock
        from multisim_unified_mcp.native_worker import protected_analysis
        host = Mock(lock=RLock(), isolated=True, owned=True, handle_generation=42)
        host.process.poll.side_effect = [None, 1]
        host.checkpoint.return_value = dict(path='backup.ms14', document={'isolated': True})
        run = Mock(side_effect=RuntimeError('process exited'))
        with self.assertRaisesRegex(RuntimeError,'Reopened pre-analysis'):
            protected_analysis(host,run)
        run.assert_called_once()
        host.open_recovery.assert_called_once_with(host.checkpoint.return_value, {'isolated': True})
        self.assertEqual(host.handle_generation,43)

    def test_do_not_close_user_editor(self):
        from threading import RLock
        from multisim_unified_mcp.native_worker import protected_analysis, ensure_scratch_stopped
        host = Mock(lock=RLock(), owned=False, numeric_session_used=True)
        host.interactive_status.return_value = dict(state_name='running')
        with self.assertRaises(ValueError):
            ensure_scratch_stopped(host, True)
        host.control_interactive.assert_not_called()
        self.assertEqual(protected_analysis(host,lambda: 7),7)
        host.close.assert_not_called()
        host.checkpoint.assert_not_called()

    def test_numeric_cleanup_requires_confirmation(self):
        from multisim_unified_mcp.native_worker import ensure_scratch_stopped
        host = Mock(owned=True, numeric_session_used=True)
        host.interactive_status.return_value = dict(state_name='paused')
        host.control_interactive.return_value = dict(transition_confirmed=False)
        with self.assertRaises(ValueError):
            ensure_scratch_stopped(host,True)
        host.control_interactive.return_value = dict(transition_confirmed=True)
        ensure_scratch_stopped(host,True)
        host.control_interactive.assert_called_with('stop',10)


class InitialLayoutRegression(TestCase):
    def test_first_plan_orders_scrambled_lights_before_wiring(self):
        from multisim_unified_mcp.prewire_layout import plan_unwired_sheet

        def component(ref, x, y, outputs=False):
            pins = [dict(name=f'Q{i}' if outputs else 'IN', id=f'{ref}_{i}',
                         x=x+90 if outputs else x-18, y=y+18+i*18) for i in range(4 if outputs else 1)]
            return dict(id=ref, ref=ref, pins=pins, labels=[],
                        body_bounds=dict(left=x, top=y, right=x+(72 if outputs else 36),
                                         bottom=y+(90 if outputs else 36)))

        parts = [component('U1',180,270,True)]
        parts.extend(component(f'X{i}',630,y) for i,y in enumerate([495,225,405,135],1))
        draft = dict(components=parts, wires=[], page=dict(bounds=dict(left=0,top=0,right=960,bottom=720)))
        nets = {f'Y{i}':[('U1',f'Q{i}'),(f'X{i+1}','IN')] for i in range(4)}
        result = plan_unwired_sheet(draft,nets,{p['ref'] for p in parts},lambda *_: False,
                                    lambda a,b,_: [a,b],lambda *_: {'issues':[]})
        choices = {c['name']:c for c in result['candidates']}
        best = choices[result['recommended']]['quality']
        self.assertEqual(best['crossings'],0)
        self.assertLess(best['length'],choices['current']['quality']['length'])
        self.assertEqual(draft['wires'],[])


class LabReleaseTests(TestCase):
    def setUp(self):
        from threading import RLock
        from multisim_unified_mcp.lab_tools import install_lab_tools
        self.host = Mock(lock=RLock(), undo_stack=[], redo_stack=[])
        self.host.interactive_status.return_value = dict(state_name='stopped')
        self.host.control_interactive.return_value = dict(transition_confirmed=True)
        server = Mock(host=self.host, checked=lambda fn: fn)
        self.tools = {}

        def register(fn):
            self.tools[fn.__name__] = fn
            return fn

        server.server.tool.return_value = register
        install_lab_tools(server, Mock(), {}, Mock(), Mock(), {})

    def test_pin_display_mixed_to_on_and_idempotent(self):
        def flags(value):
            return dict(native_preferences={'Show Pin Name': value, 'Show Pin Number': value},
                        pins=dict(symbol_names={'1': 3}, footprint_names={'1': 3}))
        self.host.call.side_effect = [flags(2), flags(1), None, flags(1)]
        for _ in range(2):
            self.tools['native_pin_display'](True, True)
        self.host.checkpoint.assert_called_once()
        self.assertEqual(len(self.host.undo_stack), 1)
        self.host.call.assert_any_call('pinDisplay', dict(symbol_names=True, footprint_names=True))

    def test_invalid_comparison_does_not_start_f5(self):
        with self.assertRaises(ValueError):
            self.tools['native_compare_startup'](['X1'], ['10'], 'U5')
        self.host.control_interactive.assert_not_called()

    def test_restore_switch_on_failed_comparison(self):
        from unittest.mock import patch
        self.host.call.return_value = dict(previous=0)
        with patch('multisim_unified_mcp.lab_tools.sample_f5', side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.tools['native_compare_startup'](['X1'], ['1'], 'U5')
        self.host.call.assert_called_with('setLogicInput', dict(ref='U5', state=0))
        self.host.control_interactive.assert_called_with('stop', 10)

    def test_ground_preview_preserves_direct_drop_and_rejects_named_wire(self):
        ground = pin('0', '1', 360, 360)
        cap = pin('C1', '2', 90, 180)
        chip = pin('U1', 'GND', 360, 180)
        junction = dict(id='j', x=90, y=360)
        parts = [dict(id=t['ref'], ref=t['ref'], pins=[t],
                      body_bounds=dict(left=t['x']-9, right=t['x']+9, top=t['y']-36, bottom=t['y']-9))
                 for t in (cap, chip, ground)]
        wires = [wire(chip, ground), wire(cap, junction), wire(junction, ground)]
        self.host.call.return_value = dict(components=parts, wires=wires, page=dict(bounds=dict(right=960, bottom=720)))
        preview = self.tools['native_distribute_ground']
        self.assertEqual(preview()['drops'], [dict(ref='C1', pin='2', x=90, y=207)])
        wires[1]['user_named'] = True
        with self.assertRaises(ValueError):
            preview(apply=True)
        self.host.edit_sequence.assert_not_called()


class ProbeSweepTests(TestCase):
    def test_busy_or_invalid_sweep_never_replaces_open_document(self):
        import runpy
        import sys
        from unittest.mock import patch
        server = Mock(__version__='1.3.1')
        server.mcp.tool.return_value = lambda fn: fn
        modules = {'multisim_mcp': Mock(server=server), 'multisim_mcp.schematic_builder': Mock(),
                   'multisim_mcp.native_xml': Mock()}
        with patch.dict(sys.modules, modules), TemporaryDirectory() as tmp:
            sweep = runpy.run_module('multisim_unified_mcp.com_worker')['probe_sweep']
            path = Path(tmp)/'sample.ms14'
            path.touch()
            for cases in ([{}], [{'R2': 4700}, {'C1': 1e-8}], [{'R2': float('nan')}]):
                with self.assertRaises(ValueError):
                    sweep(str(path), 9, 9, cases)
            server.client.circuit_info.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'already open'):
                sweep(str(path), 9, 9, [{'R2': 4700}])
            server.codec.decode.assert_not_called()
            server.client.open_circuit.assert_not_called()
            server.client.disconnect.assert_not_called()


class OscillatorTests(TestCase):
    def test_spice_nodes_are_not_sheet_numbers(self):
        from multisim_unified_mcp.lab_tools import spice_voltage
        a, b = pin('U1','OUT',0,0), pin('C1','1',9,0)
        state = dict(components=[dict(id='U1',ref='U1',pins=[a]),
                                 dict(id='C1',ref='C1',pins=[b,pin('C1','2',18,0)])],
                     wires=[wire(a,b)])
        deck = 'cC1 5 0 1e-8\n.subckt test a b\ncC1 7 8 1e-6\n.ends'
        self.assertEqual(spice_voltage(state,('U1','OUT'),deck),'V(5)')
        with self.assertRaisesRegex(ValueError,'unique'):
            spice_voltage(state,('U1','OUT'),'cC1 5 0 1e-8\ncC1 6 0 1e-7')
        with self.assertRaisesRegex(ValueError,'unique'):
            spice_voltage(state,('U1','OUT'),'xU1 1 2 3 4 model')

    def test_disallow_unwired_taps_before_edit(self):
        from multisim_unified_mcp.lab_tools import monitor_pins
        host = Mock(owned=True)
        host.interactive_status.return_value = dict(state_name='stopped')
        host.call.side_effect = [dict(components=[dict(ref='A',id='a',pins=[dict(name='OUT',connections=0)])],
                                      page=dict(width=960,height=720)),dict(projects=[{}])]
        with self.assertRaisesRegex(ValueError,'unwired'):
            monitor_pins(host,['A.OUT'],Mock())
        host.batch.assert_not_called()

    def test_changes_exclude_gaps(self):
        from multisim_unified_mcp.lab_tools import sampled_changes
        rows = [dict(internal=bits,valid=valid) for bits,valid in
                [('00',True),('10',True),('11',False),('01',True),('?1',True)]]
        out = sampled_changes(rows,['Q','EN'])
        self.assertEqual(out['Q']['first_change_beats'],[2])
        self.assertEqual(out['Q']['unknown'],2)
        self.assertEqual(out['EN']['changes'],0)
