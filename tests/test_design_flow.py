import unittest

from multisim_unified_mcp.design_flow import pack_gates, prepare_design, sequence_diagnosis


class DesignTests(unittest.TestCase):
    def test_packing_and_direction(self):
        parts = [dict(ref='U1', name='INTERACTIVE_DIGITAL_CONSTANT')]
        parts += [dict(ref=f'G{i}', name='74LS00N') for i in range(5)]
        nets = {'bus':[('U1','OUT')]+[(f'G{i}','A') for i in range(5)]}
        ops,size,actual,units = pack_gates(parts,nets)
        self.assertEqual(units['G3'],('U2',4))
        self.assertEqual(units['G4'],('U3',1))
        self.assertEqual(actual['bus'][-2],('G3','4A'))
        self.assertEqual(ops[2]['arguments']['package_ref'],'U2')
        self.assertLess(ops[0]['arguments']['x'],ops[1]['arguments']['x'])
        self.assertEqual(nets['bus'][-2],('G3','A'))
        self.assertGreater(size[1],ops[-1]['arguments']['y'])

    def test_reject_duplicate_before_placement(self):
        with self.assertRaisesRegex(ValueError,'repeated'):
            prepare_design([dict(ref='G',name='74LS00N')],{'bad':[('G','1A')]*2})

    def test_phase_needs_distinct_valid_beats(self):
        expected = ['00','01','11']
        rows = [dict(beat=i+1,actual=v,expected=expected[i],valid=True,matched=False)
                for i,v in enumerate(['01','11'])]
        result = dict(rows=rows,max_poll_gap_s=.01,indicators=['a','b'],complete=True,missed=[])
        diag = sequence_diagnosis(result,expected,1)
        self.assertEqual(diag['possible_phase_offset_beats'],1)
        self.assertEqual(diag['first_mismatch']['differing_outputs'],['b'])
        rows.pop()
        self.assertNotIn('possible_phase_offset_beats',sequence_diagnosis(result,expected,1))

    def test_logical_gate_ids_do_not_reserve_physical_packages(self):
        gates = [dict(ref=f'U{i}',name='74LS00N') for i in range(1,7)]
        _,_,_,units = pack_gates(gates,{'input':[(g['ref'],'A') for g in gates]})
        self.assertEqual(units['U1'],('U1',1))
        self.assertEqual(units['U6'],('U2',2))

    def test_key_reservations(self):
        from multisim_unified_mcp.design_flow import switch_keys
        switches = [dict(ref=r,name='INTERACTIVE_DIGITAL_CONSTANT') for r in ('U5','A','C')]
        self.assertEqual(switch_keys(switches),{'A':'A','C':'C','U5':'B'})


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_managed_analysis_declines_only_once(self):
        import asyncio
        from unittest.mock import Mock,patch
        from multisim_unified_mcp import native_worker
        host = Mock(owned=True,working='draft',analysis_path='before.ms14')
        event = asyncio.Event()
        async def run(*args):
            await event.wait()
        guarded = native_worker.guard_editor_tool_calls(host,run,poll_interval=.01,managed={'draft'})
        def decline(*args):
            event.set()
            return True
        with patch.object(native_worker,'blocking_editor_dialog',side_effect=[None,'Simulation Error']), \
                patch('multisim_unified_mcp.instrument_panel.decline_convergence',side_effect=decline) as answer:
            result = await asyncio.wait_for(guarded('native_run_analysis',{}),2)
        answer.assert_called_once()
        self.assertTrue(result.is_error)
        self.assertIn('before.ms14',result.content[0].text)
