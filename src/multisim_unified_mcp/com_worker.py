"""Expose multi-output measurements and isolated voltage probe sweeps."""

from multisim_mcp import server


if server.__version__ == "1.3.1":
    @server.mcp.tool()
    def run_transient_outputs(
        output_names: list[str], sample_rate: float, num_samples: int, duration: float,
        timeout: float = 30.0, max_points: int = 2000,
    ) -> dict:
        """Collect all requested output channels from one upstream transient run."""
        return server.client.run_transient_outputs(
            output_names, sample_rate, num_samples, duration, timeout, max_points,
        )


    @server.mcp.tool()
    def probe_sweep(source_path: str, x: int, y: int, cases: list[dict], sample_rate: float = 1000000,
                    duration: float = .01, start_s: float = 0, max_step_s: float = 1e-6) -> dict:
        """Measure a real Multisim voltage at an unambiguous wire interior in a disposable single-sheet copy. Cases are RLC reference to SI value dictionaries. Requires an idle dedicated COM session. No changes to the source."""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from math import isclose, isfinite
        import sys
        import re
        from multisim_mcp.schematic_builder import _find_main_diagram, _add_probes, IdAllocator
        from multisim_mcp.native_xml import parse_native_xml, write_native_xml
        package_root = str(Path(__file__).resolve().parent.parent)
        if package_root not in sys.path:
            sys.path.append(package_root)
        from multisim_unified_mcp.lab_signals import measure

        path = Path(source_path)
        if not path.is_absolute() or not path.is_file() or path.suffix.lower() != '.ms14':
            raise ValueError('Expected an existing absolute ms14 path')
        if not (0 < sample_rate <= 1e8 and 0 <= start_s < duration and 10 <= duration*sample_rate <= 100000):
            raise ValueError('Use 10..100000 samples per case')
        if not 1 <= len(cases) <= 24 or any(not isinstance(row,dict) or not row or row.keys()!=cases[0].keys()
                or any(not re.fullmatch('[RLC][0-9]+',r) or type(v) not in (int,float)
                       or not isfinite(v) or v<=0 for r,v in row.items()) for row in cases):
            raise ValueError('Use 1..24 cases with identical RLC references and positive SI values')
        client = server.client
        try:
            client.circuit_info()
        except RuntimeError as exc:
            if str(exc) != 'No circuit is open':
                raise
        else:
            raise ValueError('A COM circuit is already open. Use a separate idle session for this sweep.')
        with TemporaryDirectory(prefix='mcp-measure-') as folder:
            xml = Path(folder)/'capture.xml'
            design = xml.with_suffix('.ms14')
            server.codec.decode(str(path),str(xml))
            data = xml.read_bytes()
            if not 1e-10 <= max_step_s <= duration or duration/max_step_s > 200000:
                raise ValueError('Choose a positive maximum time step within the integration budget')
            if b'TMAX:string{calculate}' not in data:
                raise ValueError('Expected automatic transient time step in the source')
            xml.write_bytes(data.replace(b'TMAX:string{calculate}',f'TMAX:double{{{max_step_s}}}'.encode()))
            tree = parse_native_xml(xml)
            root = tree.getroot()
            diagram, composite, elements, circuit = _find_main_diagram(root)
            if list(root.iter('CiProbeExtComp')) or len(list(root.iter('CIITDiagram'))) != 1:
                raise ValueError('Requires one sheet with no existing probes')
            hits = []
            for link in composite.iter('CIITLinkComp'):
                points = [(float(p.get('X')),float(p.get('Y'))) for p in link.findall('./Points/Item')]
                for (a,b),(c,d) in zip(points,points[1:]):
                    if min(a,c)<=x<=max(a,c) and min(b,d)<=y<=max(b,d) and (x-a)*(d-b)==(y-b)*(c-a):
                        hits.append(((a,b),(c,d)))
            if len(hits)!=1 or (x,y) in hits[0]:
                raise ValueError('Select an interior point on exactly one wire')
            probes = _add_probes(root,composite,elements,circuit,circuit.get('CiID'),IdAllocator(),
                                 {'point':[[(x,y),hits[0][1]]]},['point'],str(design),{'point':[(x,y)]})
            if len(probes)!=1:
                raise RuntimeError('Cannot register voltage probe')
            write_native_xml(tree,xml)
            server.codec.encode(str(xml),str(design))
            rows = []
            try:
                client.open_circuit(str(design))
                outputs = client.enum_outputs()
                if 'V(OutProbe)' not in outputs:
                    raise RuntimeError(f'Voltage output unavailable: {outputs}')
                n = int(sample_rate*duration)
                for case in cases:
                    for ref,value in case.items():
                        client.set_rlc_value(ref,value)
                        actual = client.get_rlc_value(ref)['value']
                        if not isclose(actual,value,rel_tol=1e-6):
                            raise RuntimeError(f'Value mismatch for {ref}: {actual}')
                    raw = client.run_transient('V(OutProbe)',sample_rate=sample_rate,num_samples=n,
                                               duration=duration,timeout=15,max_points=n)
                    if not raw.get('ready') or not raw.get('rows'):
                        raise RuntimeError(str(raw.get('last_error') or 'No trace returned'))
                    if len(raw['rows']) != 2:
                        raise RuntimeError('Expected a time axis and one voltage trace')
                    times, values = raw['rows']
                    if (not times or len(times) != len(values)
                            or not all(map(isfinite, times)) or not all(map(isfinite, values))
                            or any(b<a for a,b in zip(times,times[1:]))):
                        raise RuntimeError('Invalid transient trace')
                    from bisect import bisect_left
                    skip = bisect_left(times, start_s)
                    if len(times)-skip < 3 or times[-1] < duration*.98:
                        raise RuntimeError(f'Incomplete transient for {case} (point count, last time): {len(times)}, {times[-1]}')
                    rows.append(dict(parameters=case, samples=len(times), end_s=times[-1],
                                     **measure(times[skip:], values[skip:])))
                return dict(rows=rows, point=[x,y], sample_rate=sample_rate, max_step_s=max_step_s)
            finally:
                client.disconnect()


if __name__ == "__main__":
    server.main()
