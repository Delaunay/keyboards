"""Make the inner side of a split board's two halves mirror images of each other.

Usage:
    python tools/mirror_halves.py BOARD.kicad_pcb [-o OUT.kicad_pcb] [--tol 5]

Without -o it only prints what it would change. With -o it writes the result
(pass the board itself as OUT to edit in place).

What it does, on a board holding both halves as two closed Edge.Cuts outlines:
  1. Finds the mirror transform from the switches: the right half's keys are the
     left half's keys reflected about a vertical line x = a, plus a small y shift.
  2. Top edge over the MCU: the outline edge right above each half's MCU is made
     exactly horizontal, at its highest point (it only moves outward).
  3. Inner outline: every right-half outline vertex that lies within --tol of a
     mirrored left-half vertex is moved onto it. The left half is the reference.
  4. Outer edges: the outermost, near-vertical edge of each half is made exactly
     vertical, at its outermost x (it only moves outward), so the two are parallel.
     Both are then given the same span (top and bottom), the shorter one growing to
     match, so they line up when the halves are panelized (--no-match-outer to skip).
  5. Footprints that come in mirrored pairs (M3 holes, the MCU, and every --pair
     name, by default the battery connector): each right one
     within --tol of a mirrored left one is paired. The right one moves onto the
     mirror of the left one; if that would hit copper, the left one moves onto the
     mirror of the right one instead; if both would, the pair is reported and left
     alone. Rotation is kept (the right MCU is already flipped). Track ends on a
     moved footprint's pads, and every track end near its pins (the routing between
     them; the smallest --fanout reach that leaves no clash), move with it; tracks
     leaving that area stretch. Its zones
     (antenna keepout) move too. Unpaired footprints are not touched.

Edge.Cuts must be straight lines only. Check the result with tools/check_pcb.py.
"""
import argparse, math, os, re, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicad_pcb import load, kid, fl, pad_geom
from shapely.geometry import LineString, Point

ap = argparse.ArgumentParser()
ap.add_argument('board')
ap.add_argument('-o', '--out')
ap.add_argument('--tol', type=float, default=5.0, help='max distance (mm) to pair a right item with a mirrored left one')
ap.add_argument('--switch', default='PG1350', help='switch footprint name used to find the mirror')
ap.add_argument('--hole', default='M3', help='mounting hole footprint name')
ap.add_argument('--mcu', default='nice_nano', help='substring of the MCU footprint name')
ap.add_argument('--pair', action='append', default=None, help='substring of other footprint names to mirror in pairs, like the MCU (repeatable; default: Connector_JST)')
ap.add_argument('--clear', type=float, default=0.2, help='copper clearance (mm) a moved MCU must keep')
ap.add_argument('--no-match-outer', dest='match_outer', action='store_false', help='leave the two outer edges at their own lengths')
ap.add_argument('--fanout', type=float, nargs='+', default=[0, 1, 2, 3, 5], help='fan-out reaches (mm) to try, smallest first: track ends this close to a moved MCU\'s pins move with it')
ap.add_argument('--hole-clear', type=float, default=0.25, help='hole to copper clearance (mm)')
args = ap.parse_args()
args.pair = args.pair or ['Connector_JST']

text = open(args.board, encoding='utf-8', newline='').read()
root, fps, segs, vias, edges = load(args.board)

# ---- 1. mirror transform from the switches: (x, y) -> (2a - x, y + dy)
sw = [f for f in fps if f.name == args.switch]
xs = sorted(f.x for f in sw)
gap = max(range(len(xs) - 1), key=lambda i: xs[i + 1] - xs[i])  # widest x gap splits the halves
split_x = (xs[gap] + xs[gap + 1]) / 2
L = [f for f in sw if f.x < split_x]; R = [f for f in sw if f.x > split_x]
votes, exact = Counter(), {}
for l in L:
    for r in R:
        if abs(l.rot + r.rot) % 360 > 0.01: continue
        k = (round((l.x + r.x) / 2, 2), round(r.y - l.y, 2))
        votes[k] += 1; exact.setdefault(k, []).append(((l.x + r.x) / 2, r.y - l.y))
k, n = votes.most_common(1)[0]
axis = sum(a for a, _ in exact[k]) / n; dy = sum(d for _, d in exact[k]) / n
print(f'mirror: x -> {2 * axis:.4f} - x, y -> y {dy:+.3f}   ({n} of {len(L)} left keys have an exact mirror)')
if n < len(L) * 0.8:
    sys.exit('left and right keys do not look mirrored; refusing to guess')
mirror = lambda p: (2 * axis - p[0], p[1] + dy)
unmirror = lambda p: (2 * axis - p[0], p[1] - dy)

# ---- 2-4. outline
lines = []
for kind, s in edges:
    if kind != 'gr_line':
        sys.exit(f'Edge.Cuts has a {kind}; only straight lines are supported')
    lines.append(((fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])), (fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2]))))
key = lambda p: (round(p[0], 4), round(p[1], 4))
pos = {key(p): p for ln in lines for p in ln}          # current (possibly moved) position of each vertex
orig = dict(pos)
left_v = {v for v in pos if v[0] < split_x}; right_v = {v for v in pos if v[0] > split_x}
edge_keys = [(key(a), key(b)) for a, b in lines]

mcus = sorted((f for f in fps if args.mcu in f.name), key=lambda f: f.x)

def edge_above(side_v, x, y):
    """Lowest near-horizontal outline edge spanning x above y on this half."""
    best = None
    for a, b in edge_keys:
        if a not in side_v or b not in side_v: continue
        (ax, ay), (bx, by) = pos[a], pos[b]
        if not min(ax, bx) <= x <= max(ax, bx) or abs(ay - by) > abs(ax - bx) * 0.1: continue
        ey = ay + (by - ay) * (x - ax) / (bx - ax)
        if ey < y and (best is None or ey > best[0]): best = (ey, a, b)
    return best

# 2. top edge over the left MCU (the right one follows through the mirror, checked below)
for m in mcus:
    if m.x > split_x: continue
    e = edge_above(left_v, m.x, m.y)
    if not e: sys.exit(f'no edge above the MCU at ({m.x}, {m.y})')
    _, a, b = e
    top = min(pos[a][1], pos[b][1])
    for v in (a, b): pos[v] = (pos[v][0], top)

# 3. inner side: right vertices onto mirrored left vertices
paired = set()
for rv in right_v:
    d, lv = min((math.dist(rv, mirror(orig[lv])), lv) for lv in left_v)
    if d <= args.tol:
        pos[rv] = mirror(pos[lv]); paired.add(rv)
if len({key(pos[v]) for v in paired}) != len(paired):
    sys.exit('two right vertices map to the same left vertex; lower --tol')

# 2b. right MCU top edge, if the mirror did not already make it horizontal
for m in mcus:
    if m.x < split_x: continue
    e = edge_above(right_v, m.x, m.y)
    if not e: sys.exit(f'no edge above the MCU at ({m.x}, {m.y})')
    _, a, b = e
    if abs(pos[a][1] - pos[b][1]) > 1e-6:
        if a in paired and b in paired: sys.exit('right top edge is mirrored but not horizontal; this should not happen')
        top = min(pos[a][1], pos[b][1])
        for v in (a, b): pos[v] = (pos[v][0], top)

# 4. outer edges vertical
def outer_edge(side_v, pick):
    best = None
    for a, b in edge_keys:
        if a not in side_v or b not in side_v: continue
        dx_, dy_ = abs(pos[a][0] - pos[b][0]), abs(pos[a][1] - pos[b][1])
        if dx_ > dy_ * 0.1: continue
        x = (pos[a][0] + pos[b][0]) / 2
        if best is None or pick(x, best[0]): best = (x, a, b)
    return best

outer = {}
for name, side_v, pick, extreme in (('left', left_v, lambda x, y: x < y, min), ('right', right_v, lambda x, y: x > y, max)):
    e = outer_edge(side_v, pick)
    if not e: sys.exit(f'no near-vertical outer edge on the {name} half')
    _, a, b = e
    if a in paired or b in paired:
        sys.exit(f'{name} outer edge is also part of the mirrored side; lower --tol')
    x = extreme(pos[a][0], pos[b][0])
    for v in (a, b): pos[v] = (x, pos[v][1])
    outer[name] = (a, b)

# 4b. same span for both outer edges (they meet in the panel): the shorter one is
# stretched to cover both spans, so it only grows
if args.match_outer:
    ends = [sorted(outer[n], key=lambda v: pos[v][1]) for n in ('left', 'right')]
    top = min(pos[t][1] for t, _ in ends); bottom = max(pos[b][1] for _, b in ends)
    for t, b in ends:
        pos[t] = (pos[t][0], top); pos[b] = (pos[b][0], bottom)

print('\noutline vertices:')
for v in sorted(pos):
    if math.dist(orig[v], pos[v]) > 1e-6:
        (ox, oy), (nx, ny) = orig[v], pos[v]
        print(f'  ({ox:9.4f}, {oy:9.4f}) -> ({nx:9.4f}, {ny:9.4f})   moved {math.dist(orig[v], pos[v]):.3f} mm')

# ---- 5. mirrored footprint pairs
from shapely import affinity
from shapely.geometry import MultiPoint

def cu(layers):
    out = set()
    for l in layers:
        if l in ('*.Cu', 'F&B.Cu'): out |= {'F.Cu', 'B.Cu'}
        elif l in ('F.Cu', 'B.Cu'): out.add(l)
    return out

copper = []   # (footprint uuid or None, net, layers, geometry, segment index or None)
for f in fps:
    for p in f.pads:
        if p.kind != 'np_thru_hole' and cu(p.layers):
            copper.append((f.uuid, p.net, cu(p.layers), pad_geom(p), None))
for i, t in enumerate(segs):
    copper.append((None, t['net'], {t['layer']}, LineString([t['a'], t['b']]).buffer(t['w'] / 2), i))

def fanout(fp, reach):
    """(segment index, 'a'|'b') for track ends that move with the footprint: ends on its
    pads (same net), plus, for footprints with tracks, every end within `reach` mm of
    its pins (the routing between them) - like dragging it in KiCad with its fan-out."""
    out = set()
    for p in fp.pads:
        if not p.net: continue
        g = pad_geom(p)
        for i, t in enumerate(segs):
            if t['net'] != p.net: continue
            for end in ('a', 'b'):
                if g.contains(Point(t[end])): out.add((i, end))
    if out and reach > 0:
        area = MultiPoint([(p.x, p.y) for p in fp.pads]).convex_hull.buffer(reach)
        for i, t in enumerate(segs):
            for end in ('a', 'b'):
                if area.contains(Point(t[end])): out.add((i, end))
    return sorted(out)

def conflicts(fp, ddx, ddy, drag):
    """Copper clashes after moving fp by (ddx, ddy) and its dragged track ends with it.
    Every changed item is checked against the final state of everything else."""
    seg_new = {}
    for i, end in drag:
        t = seg_new.setdefault(i, dict(segs[i]))
        t[end] = (segs[i][end][0] + ddx, segs[i][end][1] + ddy)
    after, changed = [], []
    for owner, net, layers, g, si in copper:
        if owner == fp.uuid:
            g = affinity.translate(g, ddx, ddy); changed.append(len(after))
        elif si in seg_new:
            t = seg_new[si]; g = LineString([t['a'], t['b']]).buffer(t['w'] / 2); changed.append(len(after))
        after.append((owner, net, layers, g))
    holes = [affinity.translate(pad_geom(p), ddx, ddy) for p in fp.pads if p.kind == 'np_thru_hole']
    bad = set()
    for k in changed:
        owner, net, layers, g = after[k]
        for j, (o2, n2, l2, g2) in enumerate(after):
            if j == k or not (layers & l2) or (net and net == n2) or (owner and owner == o2): continue
            if g.distance(g2) < args.clear - 1e-4: bad.add(f'{net} x {n2 or "pad"}')
    for h in holes:
        for o2, n2, l2, g2 in after:
            if o2 != fp.uuid and h.distance(g2) < args.hole_clear - 1e-4: bad.add(f'hole x {n2 or "pad"}')
    return sorted(bad)

def plan(fp, nx, ny):
    """Move fp to (nx, ny), trying fan-out reaches from small to large.
    Returns (dragged track ends, clashes of the best attempt)."""
    ddx, ddy = nx - fp.x, ny - fp.y
    best = None
    for reach in args.fanout:
        drag = fanout(fp, reach)
        bad = conflicts(fp, ddx, ddy, drag)
        if not bad: return drag, []
        if best is None or len(bad) < len(best[1]): best = (drag, bad)
        if not drag: break   # nothing attached: a bigger reach changes nothing
    return best

fp_moves = []   # (footprint, nx, ny, dragged ends)
def pair_up(group, label):
    gl = [f for f in group if f.x < split_x]; gr = [f for f in group if f.x > split_x]
    print(f'\n{label}:')
    for h in gr:
        if not gl: break
        d, l = min(((math.dist((h.x, h.y), mirror((l.x, l.y))), l) for l in gl), key=lambda t: t[0])
        if d > args.tol:
            print(f'  {h.ref} ({h.x}, {h.y}) left alone: nothing on the left within {args.tol} mm of its mirror'); continue
        if d < 1e-3:
            print(f'  {h.ref} already mirrors {l.ref}'); continue
        nx, ny = mirror((l.x, l.y))
        drag, bad = plan(h, nx, ny)
        if not bad:
            fp_moves.append((h, nx, ny, drag))
            print(f'  right {h.ref} ({h.x}, {h.y}) -> ({nx:.4f}, {ny:.4f})   mirror of left {l.ref}, moved {d:.3f} mm' + (f', {len(drag)} track ends dragged' if drag else ''))
            continue
        lx, ly = unmirror((h.x, h.y))
        drag_l, bad_l = plan(l, lx, ly)
        if not bad_l:
            fp_moves.append((l, lx, ly, drag_l))
            print(f'  left {l.ref} ({l.x}, {l.y}) -> ({lx:.4f}, {ly:.4f})   mirror of right {h.ref} (moving the right one hits {", ".join(bad)}), moved {d:.3f} mm' + (f', {len(drag_l)} track ends dragged' if drag_l else ''))
            continue
        print(f'  {h.ref}/{l.ref} NOT moved: moving right hits {", ".join(bad)}; moving left hits {", ".join(bad_l)}')

pair_up([f for f in fps if f.name == args.hole], 'mounting holes')
pair_up(mcus, 'MCU')
for sub in args.pair:
    pair_up([f for f in fps if sub in f.name], sub)

if not args.out:
    print('\ndry run: pass -o OUT to write'); sys.exit()

# ---- rewrite text
def num(v):
    s = f'{v:.6f}'.rstrip('0').rstrip('.')
    return s if s not in ('-0', '') else '0'

def fix_gr_line(m):
    block = m.group(0)
    if '(layer "Edge.Cuts")' not in block: return block
    def pt(mm):
        p = key((float(mm.group(2)), float(mm.group(3))))
        if p in pos and math.dist(pos[p], orig[p]) > 1e-6:
            q = pos[p]; return f'({mm.group(1)} {num(q[0])} {num(q[1])})'
        return mm.group(0)
    return re.sub(r'\((start|end) (\S+) (\S+)\)', pt, block)
text = re.sub(r'\t\(gr_line\r?\n.*?\r?\n\t\)', fix_gr_line, text, flags=re.S)

def edit_block(kind, uuid, fn):
    """Apply fn to the top-level (kind ...) block holding (uuid "<uuid>")."""
    global text
    i = text.find(f'(uuid "{uuid}")')
    s = text.rfind(f'\t({kind}', 0, i)
    e = re.compile(r'\r?\n\t\)').search(text, i).end()
    if s < 0: sys.exit(f'could not find {kind} {uuid}')
    text = text[:s] + fn(text[s:e]) + text[e:]

for fp, nx, ny, drag in fp_moves:
    ddx, ddy = nx - fp.x, ny - fp.y
    def move_fp(block, nx=nx, ny=ny, ddx=ddx, ddy=ddy):
        # the footprint's own position is the first (at ...) in the block
        block = re.sub(r'\(at \S+ \S+', f'(at {num(nx)} {num(ny)}', block, count=1)
        # zones inside a footprint are stored in board coordinates
        def zone(zm):
            return re.sub(r'\(xy (\S+) (\S+)\)', lambda p: f'(xy {num(float(p.group(1)) + ddx)} {num(float(p.group(2)) + ddy)})', zm.group(0))
        return re.sub(r'\n\t\t\(zone\r?\n.*?\r?\n\t\t\)', zone, block, flags=re.S)
    edit_block('footprint', fp.uuid, move_fp)
    for i, end in drag:
        t = segs[i]; tag = 'start' if end == 'a' else 'end'
        x, y = t[end]
        def move_end(block, tag=tag, x=x, y=y):
            return re.sub(r'\(%s \S+ \S+\)' % tag, f'({tag} {num(x + ddx)} {num(y + ddy)})', block, count=1)
        edit_block('segment', t['uuid'], move_end)

open(args.out, 'w', encoding='utf-8', newline='').write(text)
print(f'\nwrote {args.out}')
