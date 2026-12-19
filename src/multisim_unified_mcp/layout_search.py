"""Time-bounded sheet search and native gate orientation trials."""
from collections import defaultdict
from math import floor
import re
from time import perf_counter


class SearchBudget:
    def __init__(self, mode, budget_ms, state, planned_nets=None):
        from .drawing_review import route_cost
        self.start = perf_counter()
        if mode not in ('auto', 'fast', 'balanced', 'quality'):
            raise ValueError('Unknown planning mode')
        self.mode = 'auto'
        self.automatic = budget_ms is None
        self.projection = None
        self.trials = 0
        self.windows = 0
        self.plateaus = 0
        self.reason = None
        self.before = route_cost(state)
        self.new_nets = planned_nets is not None
        if budget_ms is None:
            from .wiring import wire_networks
            wires = state['wires']
            nets = planned_nets or {}
            edges = len(wires) + sum(max(0, len(p)-1) for p in nets.values())
            groups = wire_networks(wires)
            branches = sum(max(0, len(n)-2) for n in {id(g):g for g in groups.values()}.values())
            branches += sum(max(0, len(p)-2) for p in nets.values())
            pins = sum(len(p['pins']) for p in state['components'])
            # Account for dense pin banks, shared trunks and existing congestion.
            work = (250 + edges*52 + pins*6 + branches*14 +
                    self.before['crossings']*32 + len(self.before['detour_ids'])*40
                    + self.before['pin_edge_links']*320)
            budget_ms = min(15000, max(500, 250*round(work/250)))
        self.ms = budget_ms
        if not 25 <= self.ms <= 30000:
            raise ValueError('budget_ms must be between 25 and 30000')

    def stage_done(self, index, limit, fraction):
        # Default stage boundaries depend on work, not processor speed.
        return index >= limit or self.expired(1 if self.automatic else fraction)

    def expired(self, fraction=1):
        return bool(self.reason) or (perf_counter() - self.start) * 1000 >= self.ms * fraction

    def report(self):
        elapsed = round((perf_counter()-self.start)*1000, 1)
        return dict(mode=self.mode, budget_ms=self.ms, elapsed_ms=elapsed,
                    budget_exhausted=elapsed >= self.ms, placement_trials=self.trials,
                    routing_windows=self.windows, plateaus=self.plateaus,
                    stop_reason=self.reason or ('budget' if elapsed >= self.ms else
                                               'converged' if self.plateaus else 'search_complete'))


def layout_review_action(result, review_image):
    """Give one consistent next step when local hints describe a sheet-wide problem."""
    blockers = result['delivery']['blockers']
    quality = result['quality']
    regions = sum(i['kind']=='crowded_crossing_region' for i in result['issues'])
    if (quality['pin_edge_links'] or quality['wrong_approaches'] >= 2) and (
            regions >= 2 or quality['crossings'] >= 3 or quality['pin_edge_links'] >= 2):
        for item in result['issues']:
            if item['kind'] in ('crowded_crossing_region','tight_parallel_wires'):
                item['suggestion'] = 'native_plan_sheet_layout'
        return dict(next_action='global_layout', next_tool='native_plan_sheet_layout',
                    next_arguments={'preview_image':True}, reason='distributed_pin_and_routing_issues')
    action = dict(next_action='inspect_issues' if blockers else 'review_image',
                  reason='geometry_blockers' if blockers else 'warnings' if result['warnings'] else 'geometry_clear')
    if not blockers and not review_image:
        action.update(next_tool='native_check_layout', next_arguments={'review_image':True})
    return action


def after_sheet_apply(candidate, *, wire_planned_nets=False, placement_only=False):
    """Only pin clearance can defer the global pass. A time limit alone never triggers a retry."""
    if wire_planned_nets:
        return dict(next_action='verify_nets', reason='planned_wiring')
    if placement_only:
        return dict(next_action='plan_wiring', reason='placement_only')
    if candidate.get('deferred_global'):
        q = candidate['quality']
        if q['crossings'] >= 3 or q.get('detour_ids'):
            return dict(next_action='global_layout', next_tool='native_plan_sheet_layout',
                        reason='remaining_crossings' if q['crossings'] >= 3 else 'remaining_detours')
    return dict(next_action='review_image', next_tool='native_check_layout',
                next_arguments={'review_image': True}, reason='layout_applied')


def sheet_feedback(result, *, wiring_requested=False):
    if result['recommended']:
        return dict(next_action='review_plan', after_apply=result['after_apply'])
    if wiring_requested:
        return dict(next_action='revise_wiring', reason='no_safe_plan')
    if result.get('existing_layout_issues'):
        return dict(next_action='inspect_issues', reason='unresolved_layout_issues')
    stop = result['search']['stop_reason']
    return dict(next_action='review_image', next_tool='native_check_layout',
                next_arguments={'review_image': True}, reason='no_improvement' if stop == 'search_complete' else stop)


def concise_plan(result, budget, *, supply_requested=False):
    """Return the registered plan only. Never present an unregistered trial as applicable."""
    from collections import Counter
    chosen = next((item for item in result['candidates'] if item.get('plan_id')), None)
    brief = dict(recommended=result['recommended'], search=result['search'], page=result['page'])
    for key in ('plan_scope', 'recover_source_path', 'existing_layout_issues', 'replaced_wire_ids', 'tradeoffs'):
        if result.get(key):
            brief[key] = result[key]
    brief.update(sheet_feedback(result, wiring_requested=budget.new_nets or supply_requested))
    before = budget.before
    after = before
    if chosen:
        after = chosen.get('quality', before)
        brief.update(status='planned', plan_id=chosen['plan_id'],
                     moved_refs=list(chosen['moves']), transforms=chosen.get('transforms', {}),
                     rerouted_wires=chosen.get('replaced_links', len(chosen['routes'])), planned_routes=len(chosen.get('planned_routes', [])))
        for key in ('planned_net_count', 'planned_native_junctions', 'supply', 'pin_banks'):
            if key in chosen:
                brief[key] = chosen[key]
    else:
        brief['status'] = 'no_safe_plan' if brief['next_action'] == 'revise_wiring' else 'unchanged'
        reasons = Counter()
        for item in result['candidates']:
            reason = item.get('wiring_reason') or item.get('reason') or item.get('supply', {}).get('reason')
            if reason:
                reasons[reason] += 1
            elif item.get('unrouted_wires'):
                reasons['unrouted_wires'] += 1
            elif item.get('placement_conflicts'):
                reasons['placement_conflicts'] += 1
        if reasons:
            brief['rejections'] = dict(reasons.most_common(3))
    brief['geometry'] = {key: [before[key], after[key]] for key in ('crossings','bends','length','cost')}
    if chosen and chosen.get('stages'):
        brief['stages'] = chosen['stages']
    if chosen and chosen.get('improvements'):
        brief['improvements'] = chosen['improvements']
    for key in ('wrong_approaches','short_leads','crowded_length','bank_irregularity','flow_penalty'):
        if key in after and before.get(key) != after[key]:
            brief['geometry'][key] = [before[key],after[key]]
    if before['pin_edge_links'] or after.get('pin_edge_links'):
        brief['geometry']['pin_edge_links'] = [before['pin_edge_links'], after['pin_edge_links']]
    if budget.new_nets:
        brief['geometry_scope'] = 'existing vs projected including planned nets'
    return brief


def placement_order(state, proposals):
    """Estimate total Manhattan savings before spending time on individual path searches."""
    def endpoint(pin):
        return pin.get('ref') or pin['id']

    spans = [(endpoint(a), endpoint(b), a['x']-b['x'], a['y']-b['y'])
             for wire in state['wires'] for a,b in [(wire['source'],wire['target'])]]

    def priority(proposal):
        moves = proposal['moves']
        saving = 0
        affected = len(proposal.get('reroute', ()))
        for a,b,x,y in spans:
            if a in moves or b in moves:
                dx,dy = moves.get(a,(0,0))
                u,v = moves.get(b,(0,0))
                saving += abs(x)+abs(y)-abs(x+dx-u)-abs(y+dy-v)
                affected += 1
        return -saving / max(1,affected)**.5, affected

    return sorted(proposals, key=priority)


def routing_order(wires):
    """Keep a whole fanout together, including segments separated by junctions."""
    from .wiring import wire_networks
    networks = wire_networks(wires)
    groups = defaultdict(list)
    for wire in wires:
        groups[id(networks[wire['source']['id']])].append(wire)

    def priority(group):
        pins = [w[k] for w in group for k in ('source', 'target')]
        shared = any(re.fullmatch(r'\d*(CLK|CP|CLR|RESET|RST|PRE|PR|LOAD|VCC|VDD|GND|VSS)\d*',
                                  str(p.get(key, '')).upper().strip('~/!'))
                     for p in pins for key in ('pin', 'ref'))
        span = sum(max(p[k] for p in pins)-min(p[k] for p in pins) for k in ('x', 'y'))
        return -int(shared), -len(group), -span

    return [w for group in sorted(groups.values(), key=priority) for w in group]


def reserved_tracks(wires):
    """Prefer separate vertical runs for competing nets and a common x for fanout taps."""
    from .wiring import wire_networks
    groups = wire_networks(wires)
    lanes = {}
    tracks = {}
    for wire in wires:
        a,b = wire['source'],wire['target']
        left,right = sorted((a['x'],b['x']))
        if right-left < 72 or abs(a['y']-b['y']) < 36:
            continue
        net = id(groups[a['id']])
        if len(groups[a['id']]) < 3 and not any(
                re.search('CLK|CLR|LOAD|RESET|RST|VCC|GND', str(pin.get('pin','')).upper())
                for pin in (a,b)):
            continue
        if net not in lanes:
            middle = 9*round((left+right)/18)
            slots = [middle+d for d in (0,-18,18,-36,36)]
            free = next((x for x in slots if left+18 <= x <= right-18 and
                         all(abs(x-used) >= 18 for used in lanes.values())), None)
            if free is None:
                continue
            lanes[net] = free
        if left+18 <= lanes[net] <= right-18:
            tracks[wire['id']] = lanes[net]
    return tracks


def gate_trials(state, movable):
    """Only transform recognizable single-output gates. Follow junctions to the actual loads."""
    from .wiring import wire_networks
    wires = state['wires']
    networks = wire_networks(wires)
    ends = {w[k]['id']: w[k] for w in wires for k in ('source', 'target')}
    # Planned nets are driver-first. Existing native wire direction is arbitrary.
    graph = defaultdict(set)
    for w in wires:
        for end in (w['source'], w['target']):
            driver = (str(w['id']).startswith('planned:') and end is w['source'] or
                      re.fullmatch(r'\d*(Y|OUT|Z|Q[A-D0-9]?)', str(end.get('pin','')).upper()))
            if driver and end.get('ref'):
                graph[end['ref']].update(ends[k]['ref'] for k in networks[end['id']]
                                         if ends[k].get('ref') and ends[k]['ref'] != end['ref'])

    def returns_to_gate(loads, inputs):
        pending, seen = set(loads), set()
        while pending:
            ref = pending.pop()
            if ref in inputs:
                return True
            seen.add(ref)
            pending.update(graph[ref] - seen)
        return False

    trials = []
    for part in state['components']:
        ref, pins = part['ref'], part['pins']
        if ref not in movable or not 2 <= len(pins) <= 5:
            continue
        outputs = [p for p in pins if re.fullmatch(r'\d*(Y|OUT|Z)', p.get('name','').upper())]
        if len(outputs) != 1 or not all(re.fullmatch(r'\d*[ABCD]\d*', p['name'].upper())
                                        for p in pins if p not in outputs):
            continue
        out = outputs[0]
        peers = [(pin, ends[key]) for pin in pins for key in sorted(networks.get(pin['id'], ()))
                 if ends[key].get('ref') and ends[key]['ref'] != ref]
        loads = {p['ref'] for pin, p in peers if pin == out}
        inputs = {p['ref'] for pin, p in peers if pin != out}
        if not loads or not inputs:
            continue
        feedback = returns_to_gate(loads, inputs)
        # Mirror about the native pin centroid, or rotate a gate to face a vertical bank.
        def score(action):
            project = projector(pins, action)
            return sum(abs(x-p['x'])+abs(y-p['y']) for pin,p in peers
                       for x,y in [project(pin['x'],pin['y'])])
        actions = ['horizontal','vertical',90,270,180]
        action = min(actions, key=score)
        gain = score(None)-score(action)
        if gain >= 18:
            trials.append((not feedback, -gain, ref, action))
    return [dict(name=('orient:' if normal else 'feedback:')+ref, moves={}, transforms={ref: action},
                 sheet_routing=True, reroute=[w['id'] for w in wires if any(
                     w[k].get('ref') == ref for k in ('source','target'))])
            for normal, _, ref, action in sorted(trials)[:4]]


def projector(pins, action):
    a,b,c,d = {None:(1,0,0,1),'horizontal':(-1,0,0,1),'vertical':(1,0,0,-1),
               90:(0,-1,1,0),270:(0,1,-1,0),180:(-1,0,0,-1)}[action]
    x,y = (sum(p[k] for p in pins)/len(pins) for k in ('x','y'))
    dx,dy = (9*floor(value/9+.5) for value in (x-a*x-b*y, y-c*x-d*y))
    return lambda u,v: (a*u+b*v+dx, c*u+d*v+dy)


def orient(state, transforms):
    if not transforms:
        return state
    pins, parts = {}, []
    for part in state['components']:
        if part['ref'] not in transforms:
            parts.append(part)
            continue
        project = projector(part['pins'], transforms[part['ref']])

        def box(bounds):
            x,y = project(bounds['left'], bounds['top'])
            u,v = project(bounds['right'], bounds['bottom'])
            return dict(left=min(x,u), right=max(x,u), top=min(y,v), bottom=max(y,v))

        rotated = []
        for pin in part['pins']:
            x,y = project(pin['x'],pin['y'])
            pins[pin['id']] = dict(x=x,y=y,graphic_position=dict(x=x,y=y))
            rotated.append({**pin, **pins[pin['id']]})
        parts.append({**part, 'pins': rotated, 'body_bounds': box(part['body_bounds']),
                      **({'bounds': box(part['bounds'])} if part.get('bounds') else {}),
                      'labels': [{**label,'bounds':box(label['bounds'])} if label.get('bounds') else label
                                 for label in part.get('labels',())]})
    wires = [{**w, **{k:{**w[k],**pins[w[k]['id']]} for k in ('source','target') if w[k]['id'] in pins}}
             for w in state['wires']]
    return {**state, 'components':parts, 'wires':wires}
