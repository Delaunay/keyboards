"""Design checks for a ergogen/KiCad keyboard PCB, for machines without KiCad.

Usage: python tools/check_pcb.py split/v3/pcbs/keyboard.kicad_pcb

Not a replacement for KiCad DRC. It covers: shorts, copper clearance, unrouted nets,
dangling tracks, edge clearance, hole spacing, the key matrix (socket -> diode -> row),
and which footprints end up in the fab BOM / placement files.
Rules are read from the .kicad_pro next to the board when present.
"""
import sys, math, json, os
from collections import defaultdict, Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicad_pcb import load, kid, rot, fl, pad_geom
from shapely.geometry import LineString, Point, box
from shapely import affinity
from shapely.ops import polygonize, unary_union
from shapely.strtree import STRtree

PATH = sys.argv[1] if len(sys.argv) > 1 else 'split/v3/pcbs/keyboard.kicad_pcb'
CLEAR, EDGE_CLEAR, HOLE_HOLE, HOLE_CLEAR = 0.2, 0.5, 0.25, 0.25
pro = os.path.splitext(PATH)[0] + '.kicad_pro'
if os.path.exists(pro):
    d = json.load(open(pro))
    rules = d['board']['design_settings']['rules']
    EDGE_CLEAR = rules.get('min_copper_edge_clearance', EDGE_CLEAR)
    HOLE_HOLE = rules.get('min_hole_to_hole', HOLE_HOLE)
    HOLE_CLEAR = rules.get('min_hole_clearance', HOLE_CLEAR)
    CLEAR = max([c.get('clearance', 0) for c in d['net_settings']['classes']] + [rules.get('min_clearance', 0)])
root, fps, segs, vias, edges = load(PATH)


def cu_layers(layers):
    out = set()
    for l in layers:
        if l in ('*.Cu', 'F&B.Cu'): out |= {'F.Cu', 'B.Cu'}
        elif l in ('F.Cu', 'B.Cu'): out.add(l)
    return out

# ---- copper items
items = []  # (geom, layers, net, label, is_hole_item)
for f in fps:
    for p in f.pads:
        L = cu_layers(p.layers)
        if p.kind == 'np_thru_hole':
            continue
        if L:
            items.append(dict(g=pad_geom(p), L=L, net=p.net, lab=f'{f.ref}.{p.num or "?"}', fp=f.ref, anchor=(p.x, p.y)))
for i, s in enumerate(segs):
    g = LineString([s['a'], s['b']]).buffer(s['w'] / 2, 16) if s['a'] != s['b'] else Point(s['a']).buffer(s['w'] / 2)
    items.append(dict(g=g, L={s['layer']}, net=s['net'], lab=f'track#{i}({s["layer"]} {s["a"][0]:.2f},{s["a"][1]:.2f})', fp=None, seg=s))
for v in vias:
    items.append(dict(g=Point(v['x'], v['y']).buffer(v['size'] / 2), L={'F.Cu', 'B.Cu'}, net=v['net'], lab=f'via({v["x"]},{v["y"]})', fp=None))

geoms = [it['g'] for it in items]
tree = STRtree(geoms)

# ---- connectivity + shorts + clearance
parent = list(range(len(items)))
def find(i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]; i = parent[i]
    return i
shorts, clear = [], []
for i, it in enumerate(items):
    for j in tree.query(it['g'].buffer(CLEAR)):
        j = int(j)
        if j <= i: continue
        jt = items[j]
        if not (it['L'] & jt['L']): continue
        same_fp = it['fp'] is not None and it['fp'] == jt['fp']
        d = it['g'].distance(jt['g'])
        if it['net'] is not None and it['net'] == jt['net']:
            if d < 1e-6: parent[find(i)] = find(j)
        else:
            if same_fp: continue
            if d < 1e-6: shorts.append((it['lab'], it['net'], jt['lab'], jt['net']))
            elif d < CLEAR - 1e-4: clear.append((round(d, 3), it['lab'], it['net'], jt['lab'], jt['net']))

# pads with the same number+net inside one footprint are internally connected (hotswap via stub)
byfp = defaultdict(list)
for i, it in enumerate(items):
    if it['fp']: byfp[(it['fp'], it['net'])].append(i)
# only merge if they physically touch (already handled); report as-is

nets = defaultdict(list)
for i, it in enumerate(items):
    if it['net']: nets[it['net']].append(i)
unrouted = {}
for n, idx in nets.items():
    pads = [i for i in idx if items[i]['fp']]
    comps = defaultdict(list)
    for i in pads: comps[find(i)].append(items[i]['lab'])
    if len(comps) > 1: unrouted[n] = list(comps.values())
single = {n: [items[i]['lab'] for i in idx if items[i]['fp']] for n, idx in nets.items() if len([i for i in idx if items[i]['fp']]) == 1}

# dangling track ends: endpoint touching nothing else
dangling = []
for i, it in enumerate(items):
    s = it.get('seg')
    if not s: continue
    for pt in (s['a'], s['b']):
        P = Point(pt).buffer(s['w'] / 2)
        ok = False
        for j in tree.query(P):
            j = int(j)
            if j == i: continue
            if items[j]['net'] == s['net'] and (items[j]['L'] & it['L']) and items[j]['g'].intersection(P).area > 1e-4:
                ok = True; break
        if not ok: dangling.append((s['net'], s['layer'], pt))

# ---- board outline
lines = []
for kind, s in edges:
    if kind == 'gr_line':
        lines.append(LineString([(fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])), (fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2]))]))
    elif kind == 'gr_arc':
        a = (fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])); m = (fl(kid(s, 'mid')[1]), fl(kid(s, 'mid')[2])); b = (fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2]))
        # circle through 3 points
        ax, ay = a; bx, by = m; cx, cy = b
        d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        ux = ((ax*ax+ay*ay)*(by-cy)+(bx*bx+by*by)*(cy-ay)+(cx*cx+cy*cy)*(ay-by))/d
        uy = ((ax*ax+ay*ay)*(cx-bx)+(bx*bx+by*by)*(ax-cx)+(cx*cx+cy*cy)*(bx-ax))/d
        r = math.hypot(ax-ux, ay-uy)
        t0, tm, t1 = (math.atan2(p[1]-uy, p[0]-ux) for p in (a, m, b))
        def norm(t): return t % (2*math.pi)
        # choose direction that passes through mid
        span = norm(t1 - t0); midoff = norm(tm - t0)
        if midoff > span: span = span - 2*math.pi
        pts = [(ux + r*math.cos(t0 + span*k/48), uy + r*math.sin(t0 + span*k/48)) for k in range(49)]
        lines.append(LineString(pts))
merged = unary_union(lines)
polys = list(polygonize(merged))
print('== Outline: %d closed region(s)' % len(polys), [round(p.area) for p in polys])
outline = unary_union(polys)
boundary = outline.boundary

edge_viol = []
for it in items:
    if not outline.contains(it['g']):
        edge_viol.append((0, it['lab'], it['net'], 'outside board'))
    else:
        d = it['g'].distance(boundary)
        if d < EDGE_CLEAR - 1e-4: edge_viol.append((round(d, 3), it['lab'], it['net'], 'too close to edge'))
fp_out = []
for f in fps:
    for p in f.pads:
        if not outline.contains(pad_geom(p)): fp_out.append(f'{f.ref}.{p.num}')

# ---- holes
holes = []
for f in fps:
    for p in f.pads:
        if p.drill: holes.append((Point(p.x, p.y).buffer(p.drill / 2, 32), f'{f.ref}.{p.num or "np"}', f.ref, p.kind))
for v in vias: holes.append((Point(v['x'], v['y']).buffer(v['drill'] / 2), 'via', None, 'via'))
htree = STRtree([h[0] for h in holes])
hole_viol = []
for i, h in enumerate(holes):
    for j in htree.query(h[0].buffer(HOLE_HOLE)):
        j = int(j)
        if j <= i: continue
        if h[2] and h[2] == holes[j][2]: continue
        d = h[0].distance(holes[j][0])
        if d < HOLE_HOLE - 1e-4: hole_viol.append((round(d, 3), h[1], holes[j][1]))
# NPTH hole to foreign copper
hc_viol = []
for h in holes:
    if h[3] != 'np_thru_hole': continue
    for j in tree.query(h[0].buffer(HOLE_CLEAR)):
        it = items[int(j)]
        if it['fp'] == h[2]: continue
        d = h[0].distance(it['g'])
        if d < HOLE_CLEAR - 1e-4: hc_viol.append((round(d, 3), h[1], it['lab'], it['net']))

def show(title, rows, n=40):
    print(f'\n== {title}: {len(rows)}')
    for r in list(rows)[:n]: print('  ', r)

show('Shorts (different nets touching)', shorts)
show('Clearance < %.2f mm' % CLEAR, sorted(clear))
show('Unrouted nets (pads not all connected)', [(n, c) for n, c in sorted(unrouted.items())], 60)
show('Nets with a single pad', sorted(single.items()), 60)
show('Dangling track ends (end cap touches no other copper of its net)', dangling)
show('Copper outside board / edge clearance < %.2f' % EDGE_CLEAR, sorted(edge_viol))
show('Pads outside outline', fp_out)
show('Hole-to-hole < %.2f (different footprints)' % HOLE_HOLE, sorted(hole_viol))
show('NPTH to foreign copper < %.2f' % HOLE_CLEAR, sorted(hc_viol))

# ---- unconnected pads
nonet = [(f.ref, p.num) for f in fps for p in f.pads if p.kind != 'np_thru_hole' and p.net is None and f.name not in ('PCM_marbastlib-xp-promicroish:nice_nano_AH_Reversible',)]
show('Pads with no net (excluding MCU)', nonet)

# ---- matrix logic
pad_by_net = defaultdict(list)
for f in fps:
    for p in f.pads:
        if p.net: pad_by_net[p.net].append((f, p))
keys = []
for f in fps:
    if f.name != 'Kailh_Choc_Hotswap': continue
    col = {p.net for p in f.pads if p.num == '1'}; mid = {p.net for p in f.pads if p.num == '2'}
    col = col.pop() if len(col) == 1 else col; mid = mid.pop() if len(mid) == 1 else mid
    ds = [(g, q) for g, q in pad_by_net.get(mid, []) if g.name == 'Diode_SMD_B']
    if len(ds) != 1:
        keys.append((f.ref, col, mid, None, None, 'diode count %d' % len(ds))); continue
    d, dp = ds[0]
    other = [q for q in d.pads if q is not dp]
    keys.append((f.ref, col, mid, d.ref, other[0].net, f'socket->diode pad {dp.num}, row on pad {other[0].num}'))
pairs = Counter((k[1], k[4]) for k in keys)
show('Key matrix: duplicate (col,row) positions', [(k, v) for k, v in pairs.items() if v > 1])
show('Key matrix: diode orientation', Counter(k[5] for k in keys).items())
for side in 'LR':
    cols = sorted({k[1] for k in keys if str(k[1]).startswith(side + '_')}); rows = sorted({k[4] for k in keys if str(k[4]).startswith(side + '_')})
    print(f'\n== {side} half: {sum(1 for k in keys if str(k[1]).startswith(side+"_"))} keys, cols {cols}, rows {rows}')
bad = [k for k in keys if not (str(k[1])[:2] in ('L_', 'R_') and str(k[4])[:2] == str(k[1])[:2])]
show('Keys with odd nets', bad)
# other diodes (not driven by a socket)
used = {k[3] for k in keys}
show('Diodes not attached to a socket', [(f.ref, [(p.num, p.net) for p in f.pads]) for f in fps if f.name == 'Diode_SMD_B' and f.ref not in used])

# ---- attributes / BOM
print('\n== Footprints that will be in BOM / placement files:')
for k, v in Counter((f.name, f.layer) for f in fps if 'exclude_from_bom' not in f.attr or 'exclude_from_pos_files' not in f.attr).items(): print('  ', v, k)
print('\n== Duplicate references:', [r for r, c in Counter(f.ref for f in fps).items() if c > 1])
