"""Global placement trials and obstacle-aware orthogonal rip-up on the native pin grid."""
from collections import Counter, defaultdict
from heapq import heappop, heappush
from itertools import pairwise
from statistics import median
import re

from .drawing_review import readable_change, route_cost, rail_name
from .layout_search import orient
from .layout_workflow import checked_layout_issues
from .wiring import (direction, distinct_wire_crossings, normalized, pin_exit, preview_route_state,
                     wire_networks, compare_placements)


def path(w):
    return normalized((p['x'],p['y']) for p in w['points'])


def point(p):
    return p['x'],p['y']


def grid(value):
    return round(value/9)*9


class Grid:
    """Track occupied unit edges separately from nodes so a shared tap stays usable."""
    def __init__(self, state):
        page = state['page']['bounds']
        self.width = width = (page['right']-page['left'])//9+3
        self.left,self.top = page['left'],page['top']
        self.height = height = (page['bottom']-page['top'])//9+3
        self.blocked = blocked = set(range(width))
        blocked.update(range(width*(height-1),width*height))
        blocked.update(range(0,width*height,width))
        blocked.update(range(width-1,width*height,width))
        self.leads = {}
        boxes = [n['bounds'] for n in state.get('texts',()) if n.get('bounds')]
        for part in state['components']:
            body = part['body_bounds']
            boxes.append(body)
            boxes.extend(l['bounds'] for l in part.get('labels',()) if l.get('bounds') and l.get('text'))
            for pin in part['pins']:
                side = pin_exit(pin,body)
                if side:
                    self.leads[pin['id']] = side[0]+width*side[1]
                    dx,dy = side
                    for i in range(4):
                        x,y = pin['x']-9*i*dx,pin['y']-9*i*dy
                        blocked.add(self.index(x,y))
                        if body['left'] <= x <= body['right'] and body['top'] <= y <= body['bottom']:
                            break
        for b in boxes:
            for y in range((b['top']-self.top+6)//9+1,(b['bottom']-self.top+2)//9+2):
                for x in range((b['left']-self.left+6)//9+1,(b['right']-self.left+2)//9+2):
                    blocked.add(y*width+x)
        for w in state['wires']:
            for k in ('source','target'):
                blocked.add(self.index(*point(w[k])))
        self.nets = wire_networks(state['wires'])

    def index(self,x,y):
        return (y-self.top)//9*self.width+(x-self.left)//9+self.width+1

    def route(self, wire, others):
        width = self.width
        a,b = wire['source'],wire['target']
        start,end = self.index(*point(a)),self.index(*point(b))
        first,last = self.leads.get(a['id']),self.leads.get(b['id'])
        if start == end or any((p['x']-self.left)%9 or (p['y']-self.top)%9 for p in (a,b)):
            return
        blocked = self.blocked.copy()
        tracks, edges, near = {},set(),set()
        network = self.nets[a['id']]
        for other in others:
            same = other['source']['id'] in network
            pts = path(other)
            for u,v in pairwise(pts):
                l,r = sorted((self.index(*u),self.index(*v)))
                step = width if u[0]==v[0] else 1
                cross = 1 if step==width else width
                if l in (start,end):
                    edges.add((l,l+step))
                if r in (start,end):
                    edges.add((r,r-step))
                blocked.update((l,r))
                for i in range(l+step,r,step):
                    if same or i in tracks:
                        blocked.add(i)
                    tracks[i] = cross
                    near.add((i-cross,step))
                    near.add((i+cross,step))
        blocked.discard(end)
        blocked.add(start)
        queue = [(0,0,start,0)]
        costs = {(start,0):0}
        came = {}
        tx,ty = end%width,end//width
        directions = (1,-1,width,-width)
        while queue and len(costs) < 80000:
            _,cost,i,d = heappop(queue)
            if costs[i,d] != cost:
                continue
            if i == end:
                pts = []
                while i != start:
                    pts.append(((i%width-1)*9+self.left,(i//width-1)*9+self.top))
                    i,d = came[i,d]
                return normalized([point(a),*reversed(pts)])
            for delta in ((first,) if i == start and first else (d,) if i in tracks and d else directions):
                j = i+delta
                if j < 0 or j >= width*self.height or delta == -d or j in blocked or (i,j) in edges or (j,i) in edges:
                    continue
                if j == end and last and delta != -last:
                    continue
                axis = abs(delta)
                if j in tracks and tracks[j] != axis:
                    continue
                turn = d and delta != d
                penalty = 15 if turn else 0
                if turn and (i-d == start and first or j == end and last):
                    penalty += 12
                value = cost+1+penalty+35*(j in tracks)+2*((j,axis) in near)
                if value >= costs.get((j,delta),1<<30):
                    continue
                costs[j,delta] = value
                came[j,delta] = i,d
                h = abs(tx-j%width)+abs(ty-j//width)
                heappush(queue,(value+h*1.12,value,j,delta))


def rip_up(state, ids):
    board = Grid(state)
    wires = {w['id']:w for w in state['wires']}
    removed = [wires.pop(i) for i in dict.fromkeys(ids)]
    for wire in removed:
        pts = board.route(wire,wires.values())
        if not pts:
            return
        wires[wire['id']] = dict(wire,points=[dict(x=x,y=y) for x,y in pts])
    return dict(state,wires=[wires[w['id']] for w in state['wires']])


def fanin_trials(state, movable):
    """Fold converging logic into two columns facing its downstream load."""
    parts = {p['ref']:p for p in state['components']}
    gates = {}
    for ref,p in parts.items():
        if ref not in movable or len(p['pins']) != 3:
            continue
        outputs = [t for t in p['pins'] if re.fullmatch(r'\d*(Y|OUT|Z)',(t.get('name') or '').upper())]
        if len(outputs)==1:
            gates[ref] = outputs[0]
    parents, loads = defaultdict(list), {}
    for w in state['wires']:
        a,b = w['source'],w['target']
        for src,dst in ((a,b),(b,a)):
            ref,other = src.get('ref'),dst.get('ref')
            if ref in gates and gates[ref]['id']==src['id'] and other in parts:
                parents[other].append((dst['y'],ref))
                loads[ref] = dst
    for ref,bank in parents.items():
        if ref not in gates or ref not in loads or len(bank)!=2:
            continue
        group = [r for _,r in sorted(bank)]
        if len(set([ref,*group])) != 3:
            continue
        load = loads[ref]
        face = pin_exit(load,parts[load['ref']]['body_bounds'])
        if face not in ((-1,0),(1,0)):
            continue
        sign = face[0]
        flips = {r:'horizontal' for r in [ref,*group]
                 if pin_exit(gates[r],parts[r]['body_bounds'])!=face}
        turned = orient(state,flips)
        outputs = {p['ref']:next(t for t in p['pins'] if t['id']==gates[p['ref']]['id'])
                   for p in turned['components'] if p['ref'] in [ref,*group]}
        pitch = max(126,grid(max(parts[r]['bounds']['bottom']-parts[r]['bounds']['top']
                                 for r in group)+27))
        center = grid(median(t['y'] for t in outputs.values()))
        span = grid(max(abs(t['x']-gates[ref]['x']) for t in parts[ref]['pins'])+90)
        # Mirror or rotate the receiver to exchange the two row positions
        # without changing which input is wired to each source.
        for gap,reverse in ((0,True),(0,False),(36,True),(36,False)):
            order = group[::-1] if reverse else group
            actions = dict(flips)
            if reverse:
                actions[ref] = 180 if ref in flips else 'vertical'
            for offset in (0,pitch//2):
                x,y = load['x']-sign*gap,center+grid(offset)
                targets = {ref:(x,y),order[0]:(x-sign*span,y-grid(pitch/2)),
                           order[1]:(x-sign*span,y+grid(pitch/2))}
                moves = {r:(u-outputs[r]['x'],v-outputs[r]['y']) for r,(u,v) in targets.items()}
                yield moves,actions


def pressure(state):
    counts = Counter()
    for pair, hits in distinct_wire_crossings(state['wires']):
        for wid in pair:
            counts[wid] += len(hits)
    return counts


def rail_trials(state, movable, counts):
    """Compare opposite sides of a crowded load instead of dragging a rail across the bus."""
    parts = {p['ref']:p for p in state['components']}
    use = Counter(w[k]['id'] for w in state['wires'] for k in ('source','target'))
    for w in sorted(state['wires'],key=lambda w:-counts[w['id']]):
        if not counts[w['id']]:
            continue
        for k,l in [('source','target'),('target','source')]:
            end,load = w[k],w[l]
            ref = end.get('ref')
            if ref not in movable or use[end['id']]!=1 or not rail_name(parts[ref]) or not load.get('ref'):
                continue
            side = pin_exit(load,parts[load['ref']]['body_bounds'])
            lead = pin_exit(end,parts[ref]['body_bounds'])
            if not side or not side[0] or not lead or not lead[1]:
                continue
            for sign in (lead[1],-lead[1]):
                for gap in (27,45,63,90):
                    for dy in (45,90):
                        x,y = load['x']+side[0]*gap,load['y']+sign*dy
                        if (x-end['x'])%9 or (y-end['y'])%9:
                            continue
                        moves = {ref:(x-end['x'],y-end['y'])}
                        flips = {ref:'vertical'} if sign==lead[1] else {}
                        pts = [(x,y),(x,load['y']),point(load)]
                        if k=='target':
                            pts.reverse()
                        yield moves,flips,dict(wire_id=w['id'],points=[dict(x=u,y=v) for u,v in pts])


def tap_trials(state, movable):
    """Slide a branching point into line with one of its pins and reroute all incident edges."""
    branches = defaultdict(list)
    counts = pressure(state)
    occupied = {point(pin) for part in state['components'] for pin in part['pins']}
    for w in state['wires']:
        for key,peer in [('source','target'),('target','source')]:
            end = w[key]
            if not end.get('component_id') and not end.get('ref'):
                branches[end['id']].append((end,w[peer],w))
                occupied.add(point(end))
    def burden(items):
        return sum(counts[w['id']] for _,_,w in items)
    for edges in sorted(branches.values(),key=burden,reverse=True):
        if len(edges)<3 or burden(edges)<2:
            continue
        for end,pin,w in edges:
            if pin.get('ref') not in movable or len(w['points'])<3:
                continue
            x,y = point(end)
            u,v = point(pin)
            for pos in ((x,v),(u,y)):
                dx,dy = pos[0]-x,pos[1]-y
                if pos in occupied or dx%9 or dy%9 or abs(dx)+abs(dy)>90:
                    continue
                if any(p.get('ref') and abs(p['x']-pos[0])+abs(p['y']-pos[1])<18
                       for _,p,_ in edges):
                    continue
                yield end['id'],(dx,dy),[r['id'] for _,_,r in edges]


def bank_trials(state, movable):
    """Resolve inversions by assigning occupied positions in peer-pin order."""
    parts = {p['ref']:p for p in state['components']}
    use = Counter(w[k]['id'] for w in state['wires'] for k in ('source','target'))
    banks = defaultdict(list)
    for w in state['wires']:
        for k,l in [('source','target'),('target','source')]:
            end,peer = w[k],w[l]
            ref,owner = end.get('ref'),peer.get('ref')
            if ref not in movable or owner not in parts or use[end['id']]!=1:
                continue
            part = parts[ref]
            if len(part['pins'])!=1 or rail_name(part):
                continue
            side = pin_exit(peer,parts[owner]['body_bounds'])
            if side:
                axis = int(bool(side[0]))
                banks[owner,side,end.get('pin'),pin_exit(end,part['body_bounds'])].append(
                    (point(peer)[axis],point(end)[axis],ref,w['id'],axis))
    for entries in banks.values():
        if len(entries)<2:
            continue
        moves = {}
        for (_,old,ref,_,axis),new in zip(sorted(entries),sorted(t[1] for t in entries)):
            if old!=new and (new-old)%9==0:
                moves[ref] = (0,new-old) if axis else (new-old,0)
        if moves:
            yield moves,[t[3] for t in entries]


def slide_trials(state):
    """Slide taps along a straight shared run to remove two bends in a branch."""
    edges = defaultdict(list)
    for w in state['wires']:
        for k,seq in [('source',path(w)),('target',path(w)[::-1])]:
            if not w[k].get('ref') and not w[k].get('component_id'):
                edges[w[k]['id']].append((seq,w,k))
    for ident,items in edges.items():
        if len(items)!=3:
            continue
        for seq,branch,key in items:
            if len(seq)<4:
                continue
            axis = int(seq[0][0]!=seq[1][0])
            target = seq[2][axis]
            rest = [(p,w,k) for p,w,k in items if w!=branch]
            if not all(p[0][1-axis]==p[1][1-axis] for p,_,_ in rest):
                continue
            lo,hi = sorted(p[1][axis] for p,_,_ in rest)
            if not lo+18<=target<=hi-18:
                continue
            delta = target-seq[0][axis]
            if not delta or delta%9:
                continue
            tap = (seq[0][0],target) if axis else (target,seq[0][1])
            routes = []
            for pts,w,side in items:
                changed = normalized([tap,*pts[2 if w==branch else 1:]])
                if side=='target':
                    changed.reverse()
                routes.append(dict(wire_id=w['id'],points=[dict(x=x,y=y) for x,y in changed]))
            yield ident,((0,delta) if axis else (delta,0)),routes


def feedback_trials(state, locked):
    """Take a returning branch from a downstream bend instead of looping past its driver."""
    edges = defaultdict(list)
    for w in state['wires']:
        for key in ('source','target'):
            end = w[key]
            if not end.get('component_id') and end['id'] not in locked:
                edges[end['id']].append((w,key,path(w) if key=='source' else path(w)[::-1]))
    for ident,items in edges.items():
        if len(items)!=3:
            continue
        for branch,key,seq in items:
            if len(seq)<4:
                continue
            for arm,side,track in items:
                if arm is branch or len(track)<3:
                    continue
                w,k,back = next(t for t in items if t[0] is not arm and t[0] is not branch)
                for i in range(len(track)-2,0,-1):
                    x,y = track[i]
                    dx,dy = x-seq[0][0],y-seq[0][1]
                    if dx%9 or dy%9:
                        continue
                    for bend in ((x,seq[-1][1]),(seq[-1][0],y)):
                        leg = normalized([(x,y),bend,seq[-1]])
                        if len(leg)<2 or direction(*leg[:2]) in (
                                direction(track[i],track[i-1]),direction(track[i],track[i+1])):
                            continue
                        routes = []
                        for wire,port,pts in ((branch,key,leg),(arm,side,track[i:]),
                                              (w,k,track[i:0:-1]+back)):
                            pts = normalized(pts)
                            if any(direction(a,b)==direction(c,b) for a,b,c in zip(pts,pts[1:],pts[2:])):
                                break
                            if port=='target':
                                pts.reverse()
                            routes.append(dict(wire_id=wire['id'],points=[dict(x=u,y=v) for u,v in pts]))
                        if len(routes)==3:
                            yield {ident:(dx,dy)},routes


def trunk_trials(state, locked):
    """Turn two adjacent taps into a side spine serving parallel input pins."""
    branches = defaultdict(list)
    parts = {p['id']:p for p in state['components']}
    for w in state['wires']:
        for key,peer in (('source','target'),('target','source')):
            if not w[key].get('component_id'):
                branches[w[key]['id']].append((w,w[peer],key))
    def oriented(w,key):
        return path(w) if key=='source' else path(w)[::-1]
    def route(w,key,pts):
        pts = normalized(pts)
        if key=='target':
            pts.reverse()
        return dict(wire_id=w['id'],points=[dict(x=x,y=y) for x,y in pts])
    for link in state['wires']:
        a,b = link['source'],link['target']
        ids = [a['id'],b['id']]
        if any(i in locked or len(branches.get(i,()))!=3 for i in ids):
            continue
        ends = [[t for t in branches[i] if t[0] is not link] for i in ids]
        for left in ends[0]:
            for right in ends[1]:
                pins = [left[1],right[1]]
                if any(p.get('component_id') not in parts for p in pins):
                    continue
                sides = [pin_exit(p,parts[p['component_id']]['body_bounds']) for p in pins]
                if not sides[0] or sides[0]!=sides[1]:
                    continue
                axis = int(bool(sides[0][1]))
                sign = sides[0][axis]
                p,q = map(point,pins)
                if p[axis]!=q[axis] or abs(p[1-axis]-q[1-axis])<18:
                    continue
                outer = [next(t for t in items if t is not leaf)
                         for items,leaf in zip(ends,(left,right))]
                tails = [oriented(w,k) for w,_,k in outer]
                # Reuse an existing lane before opening a new one near the pins.
                lanes = [t[1][axis] for t in tails if len(t)>2]
                lanes.extend(p[axis]+sign*gap for gap in (36,63,90))
                for lane in dict.fromkeys(lanes):
                    if (lane-p[axis])*sign<18:
                        continue
                    taps = [(u[0],lane) if axis else (lane,u[1]) for u in (p,q)]
                    shifts = {i:(x-e['x'],y-e['y']) for i,(x,y),e in zip(ids,taps,(a,b))}
                    if any(dx%9 or dy%9 for dx,dy in shifts.values()):
                        continue
                    routes = [route(link,'source',taps)]
                    for tap,leaf,ext,tail in zip(taps,(left,right),outer,tails):
                        w,pin,k = leaf
                        routes.append(route(w,k,[tap,point(pin)]))
                        w,_,k = ext
                        pivot = (tail[0][0],lane) if axis else (lane,tail[0][1])
                        if len(tail)>2 and pivot==tail[1] and tail[2][axis]==lane:
                            pts = normalized([tap,*tail[2:]])
                        else:
                            pts = normalized([tap,pivot,*tail[1:]])
                        if len(pts)<2 or any(direction(u,v)==direction(r,v) for u,v,r in zip(pts,pts[1:],pts[2:])):
                            break
                        routes.append(route(w,k,pts))
                    if len(routes)==5 and len({r['wire_id'] for r in routes})==5:
                        yield shifts,routes


def corridor_trials(state, movable, frozen, budget):
    """Spread adjacent tracks; try translating both ends for a straight short link."""
    from .wiring import wire_spacing_issues, tight_parallel_spans
    wires = {w['id']:w for w in state['wires']}
    hits = sorted(wire_spacing_issues(state['wires']),key=lambda h:-h['parallel_length'])
    joints = []
    for hit in hits[:4]:
        a,b = hit['wire_ids']
        for wid,peer in ((a,b),(b,a)):
            if wid in frozen or budget.expired():
                continue
            w = wires[wid]
            seq = path(w)
            for i,(u,v) in enumerate(pairwise(seq)):
                axis = int(u[1]==v[1])
                for c,d in pairwise(path(wires[peer])):
                    if not any(tight_parallel_spans([u,v],[c,d])):
                        continue
                    delta = 9 if u[axis]>c[axis] else -9
                    if i==0 or i+2==len(seq):
                        refs = {w[k].get('ref') for k in ('source','target')}
                        if len(refs)==2 and refs <= movable:
                            joints.append({r:((0,delta) if axis else (delta,0)) for r in sorted(refs)})
                        continue
                    if any(0 < (p[axis]-u[axis])/delta <= 1 for p in (seq[i-1],seq[i+2])):
                        continue
                    pts = [dict(x=x,y=y) for x,y in seq]
                    for p in pts[i:i+2]:
                        p['xy'[axis]] += delta
                    page = state['page']['bounds']
                    if all(page['left'] < p['x'] < page['right'] and page['top'] < p['y'] < page['bottom']
                           for p in pts[i:i+2]):
                        yield preview_route_state(state,{},{},[dict(wire_id=wid,points=pts)]),'spread',{}
                    break
    for shifts in joints[:2]:
        ids = [w['id'] for w in state['wires'] if any(w[k].get('ref') in shifts for k in ('source','target'))]
        if len(ids)<=5 and not frozen.intersection(ids) and not budget.expired():
            yield rip_up(preview_route_state(state,shifts,{},[]),ids),'cluster',shifts


def search(state, movable, budget, check_layout, intersects, orthogonal_path, existing, *, fixed_wires=frozenset()):
    """Keep a verified incumbent while exploring joint changes on disposable geometry."""
    from .wiring import inside, overlaps
    wire_order = {w['id']:i for i,w in enumerate(state['wires'])}
    original = {w['id']:w['points'] for w in state['wires']}
    best = state
    initial = quality = route_cost(state) if fixed_wires else budget.before
    frozen = {w['id']: w for w in state['wires'] if w['id'] in fixed_wires}
    movable = movable - {w[k].get('ref') for w in frozen.values() for k in ('source','target')}
    moves, flips, steps = {},{},[]
    page = state['page']['bounds']
    def accept(trial, label, offsets=None, transforms=None):
        nonlocal best,quality
        if not trial or trial['wires'] == best['wires']:
            return False
        if frozen and any(w['id'] in frozen and (w['points'] != original[w['id']] or any(
                point(w[k]) != point(frozen[w['id']][k]) for k in ('source','target'))) for w in trial['wires']):
            return False
        if offsets:
            for p in trial['components']:
                if p['ref'] in offsets:
                    if not inside(p.get('bounds') or p['body_bounds'],page):
                        return False
                    if any(p is not other and overlaps(p['body_bounds'],other['body_bounds'])
                           for other in trial['components']):
                        return False
        q = route_cost(trial)
        if not initial['crowded_length'] and q['crowded_length']:
            return False
        if label in ('spread','cluster') and (q['crowded_length'] >= quality['crowded_length']
                or q['bends'] > quality['bends'] or q['wrong_approaches'] > quality['wrong_approaches']):
            return False
        if label in ('route','bundle','tap','slide','spread','cluster','trunk','feedback') and not readable_change(quality,q):
            return False
        if label=='tap' and q['bends']>quality['bends']+1:
            return False
        if (q['crossings']>quality['crossings'] or q['cost']>=quality['cost'] or
                q['pin_edge_links']>quality['pin_edge_links']):
            return False
        if checked_layout_issues(trial,check_layout,intersects)-existing:
            return False
        best,quality = trial,q
        steps.append(label)
        moves.update(offsets or {})
        flips.update(transforms or {})
        return True

    # Each trial carries a full set of moves. Neither the intermediate positions
    # nor the temporary crossings while laying out each member need to improve.
    for index, (offsets,ids) in enumerate(bank_trials(state,movable)):
        if budget.stage_done(index,3,.15):
            break
        budget.trials += 1
        projected = preview_route_state(best,offsets,{},[])
        accept(rip_up(projected,ids),'bank',offsets)
    start = best
    bank_moves = moves.copy()
    for index, (offsets,transforms) in enumerate(fanin_trials(start,movable)):
        if budget.stage_done(index,8,.26):
            break
        projected = preview_route_state(orient(start,transforms),offsets,{},[])
        ids = [w['id'] for w in projected['wires'] if any(
            w[k].get('ref') in offsets for k in ('source','target'))]
        budget.trials += 1
        if accept(rip_up(projected,ids),'fold',offsets,transforms):
            moves,flips = {**bank_moves,**offsets},transforms.copy()
    junctions = {}
    for index, (ident,delta,routes) in enumerate(slide_trials(best)):
        if budget.stage_done(index,6,.29):
            break
        if accept(preview_route_state(best,{},{ident:delta},routes),'slide'):
            junctions[ident] = delta
            break
    for index, (ident,delta,ids) in enumerate(tap_trials(best,movable)):
        if budget.stage_done(index,3,.36):
            break
        if ident in junctions:
            continue
        shifted = preview_route_state(best,{}, {ident:delta},[])
        for order in (ids,ids[::-1]):
            budget.windows += 1
            if accept(rip_up(shifted,order),'tap'):
                junctions[ident] = delta
                break
    counts = pressure(best)
    start = best
    # Keep several locally inferior rail placements while rerouting the wires
    # they displace. Score the combined result only after the conflicts are resolved.
    from itertools import groupby
    for index, (ref, alternatives) in enumerate(groupby(rail_trials(start,movable,counts),key=lambda t:next(iter(t[0])))):
        if budget.stage_done(index,2,.63):
            break
        parent = best
        options = []
        for offsets,transforms,route in alternatives:
            if budget.expired(1 if budget.automatic else .63):
                break
            budget.trials += 1
            trial = preview_route_state(orient(parent,transforms),offsets,{},[route])
            hits = check_layout(trial['components'],trial['wires'])['issues']
            if any(h['kind'] in ('label_overlap','component_overlap') for h in hits):
                continue
            blocked = {h['wire'] for h in hits if h['kind'] in ('wire_crosses_component','wire_overlaps_label')}
            if len(blocked)>2 or route['wire_id'] in blocked:
                continue
            crossings = sum(len(c) for _,c in distinct_wire_crossings(trial['wires']))
            options.append((crossings,len(blocked),trial,offsets,transforms,blocked))
        for _,_,trial,offsets,transforms,blocked in sorted(options,key=lambda o:o[:2])[:5]:
            if budget.expired(1 if budget.automatic else .65):
                break
            if blocked:
                trial = rip_up(trial,sorted(blocked,key=wire_order.get))
            if accept(trial,'rail',offsets,transforms) and not transforms:
                flips.pop(ref,None)

    stages = ['global']
    # A tiny length improvement with no fewer crossings is not convergence.
    # Rebuild competing routes together before settling for single-wire edits.
    if quality['crossings'] >= 3 and quality['cost'] >= .98 * initial['cost']:
        counts = pressure(best)
        pairs = sorted(distinct_wire_crossings(best['wires']),
                       key=lambda item: -sum(counts[i] for i in item[0]))
        for index, (pair,_) in enumerate(pairs):
            if budget.stage_done(index,3,.82) or quality['cost'] < .98 * initial['cost']:
                break
            if fixed_wires.intersection(pair):
                continue
            for ids in (list(pair),list(reversed(pair))):
                budget.windows += 1
                if accept(rip_up(best,ids),'bundle') or budget.expired(1 if budget.automatic else .82):
                    break
    for _ in range(2):
        counts = pressure(best)
        before = len(steps)
        for w in best['wires']:
            if len(w['points'])>4:
                counts[w['id']] += len(w['points'])-4
        for wid in fixed_wires:
            counts.pop(wid,None)
        for index, wid in enumerate(sorted(counts,key=lambda i:(-counts[i],wire_order[i]))):
            if budget.stage_done(index,12,.97):
                break
            budget.windows += 1
            if 'local' not in stages:
                stages.append('local')
            accept(rip_up(best,[wid]),'route')
        if len(steps)==before or budget.expired(1 if budget.automatic else .94):
            break
    locked = {w[k]['id'] for w in frozen.values() for k in ('source','target')}
    for stage,generate in [('trunk',trunk_trials),('feedback',feedback_trials)]:
        for index,(shifts,routes) in enumerate(generate(best,locked)):
            if budget.stage_done(index,12,1):
                break
            budget.windows += 1
            if accept(preview_route_state(best,{},shifts,routes),stage):
                for ident,(dx,dy) in shifts.items():
                    u,v = junctions.get(ident,(0,0))
                    junctions[ident] = u+dx,v+dy
                stages.append(stage)
                break
    if quality['crowded_length'] and not budget.expired():
        # Each accepted trial changes the hottest corridor. Recompute once.
        for _ in range(2):
            for index,(trial,label,offsets) in enumerate(corridor_trials(
                    best, movable - moves.keys() - flips.keys(), fixed_wires, budget)):
                if budget.stage_done(index,12,1):
                    break
                budget.windows += 1
                if accept(trial,label,offsets):
                    if 'spacing' not in stages:
                        stages.append('spacing')
                    break
            else:
                break
            if budget.expired() or index >= 12:
                break
    if not steps or quality['cost'] > initial['cost'] - 0.5:
        return
    routes = [dict(wire_id=w['id'],points=w['points']) for w in best['wires'] if original[w['id']]!=w['points']]
    feeds = {w['id']:w for w in best['wires'] if 'feed_pin' in w}
    for route in routes:
        feed = feeds.get(route['wire_id'])
        if feed:
            pts = normalized([*path(feed),feed['feed_pin']])
            if feed['feed_reversed']:
                pts.reverse()
            route['points'] = [dict(x=x,y=y) for x,y in pts]
    return dict(name='global',projected=best,stages=stages,moves=moves,transforms=flips,junction_moves=junctions,quality=quality,routes=routes,
                metrics=compare_placements(best,[],intersects,orthogonal_path)['baseline'],
                improvements=dict(Counter(steps)))
