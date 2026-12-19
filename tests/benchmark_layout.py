"""Offline layout replay. Run in the native Python environment with PYTHONPATH=src:
python tests/benchmark_layout.py build/reg-*.json

Input is the structured result from native_get_circuit_state, one sheet per file.
Uses no editor session. Keep native captures outside version control.
"""
from glob import glob
import json
from pathlib import Path
import sys

from multisim_native_mcp.layout import check_layout, intersects, orthogonal_path
from multisim_unified_mcp.drawing_review import route_cost
from multisim_unified_mcp.layout_search import SearchBudget, orient
from multisim_unified_mcp.layout_workflow import checked_layout_issues
from multisim_unified_mcp.sheet_layout import infer_layout_blocks, plan_sheet_layout, sheet_unit_references
from multisim_unified_mcp.wiring import preview_route_state, terminal_groups


def replay(path):
    state, _ = sheet_unit_references(json.loads(path.read_text(encoding='utf-8-sig')))
    blocks, rails = infer_layout_blocks(state)
    for ref in sorted(rails):
        blocks['supply:'+ref] = [ref]
    budget = SearchBudget('auto', None, state)
    result, _ = plan_sheet_layout(state, blocks, [], None, intersects, orthogonal_path,
                                  check_layout, budget=budget)
    timing = budget.report()
    view = state
    if result['recommended']:
        plan = next(c for c in result['candidates'] if c['name']==result['recommended'])
        view = budget.projection or preview_route_state(
            orient(state, plan.get('transforms')), plan['moves'], plan.get('junction_moves', {}), plan['routes'])
    if terminal_groups(view['wires']) != terminal_groups(state['wires']):
        raise ValueError(f'{path.name}: pin connectivity changed')
    added = checked_layout_issues(view, check_layout, intersects) - checked_layout_issues(state, check_layout, intersects)
    if added:
        raise ValueError(f'{path.name}: new geometry issues: {sorted({i[0] for i in added})}')
    after = route_cost(view)
    fields = ('crossings','bends','crowded_length','pin_edge_links','wrong_approaches','length','cost')
    if result['recommended'] and any(plan['quality'][k]!=after[k] for k in fields):
        raise ValueError(f'{path.name}: metrics disagree with projection')
    return dict(sheet=path.name, elapsed_ms=timing['elapsed_ms'], stop=timing['stop_reason'],
                plan=result['recommended'], geometry={k:[budget.before[k],after[k]] for k in fields})


if __name__ == '__main__':
    paths = sorted({Path(f) for pattern in sys.argv[1:] for f in glob(pattern)})
    if not paths:
        sys.exit('Supply one or more captured sheet JSON paths')
    for path in paths:
        print(json.dumps(replay(path),ensure_ascii=False),flush=True)
