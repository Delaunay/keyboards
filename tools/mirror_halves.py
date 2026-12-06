"""Make the inner side of a split board's two halves mirror images of each other.

Usage:
    python tools/mirror_halves.py BOARD.kicad_pcb [-o OUT.kicad_pcb] [--tol 5]

Without -o it only prints what it would change. With -o it writes the result
(pass the board itself as OUT to edit in place).

What it does, on a board holding both halves as two closed Edge.Cuts outlines:
  1. Finds the mirror transform from the switches: the right half's keys are the
     left half's keys reflected about a vertical line x = a, plus a small y shift.
  2. Inner outline: every right-half outline vertex that lies within --tol of a
     mirrored left-half vertex is moved onto it. The left half is the reference.
  3. Outer edges: the outermost, near-vertical edge of each half is made exactly
     vertical, at its outermost x (it only moves outward), so the two are parallel.
  4. M3 holes: each right-half M3 within --tol of a mirrored left-half M3 is paired.
     The right hole moves onto the mirror of the left one; if that spot would hit
     copper, the left hole moves onto the mirror of the right one instead; if both
     would, the pair is reported and left alone. Unpaired holes are not touched.

Edge.Cuts must be straight lines only. Check the result with tools/check_pcb.py:
moved holes and edges can land on existing tracks.
"""
import argparse, math, os, re, sys
from collections import Counter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicad_pcb import load, kid, fl, pad_geom

ap = argparse.ArgumentParser()
ap.add_argument('board')
ap.add_argument('-o', '--out')
ap.add_argument('--tol', type=float, default=5.0, help='max distance (mm) to pair a right item with a mirrored left one')
ap.add_argument('--switch', default='PG1350', help='switch footprint name used to find the mirror')
ap.add_argument('--hole', default='M3', help='mounting hole footprint name')
args = ap.parse_args()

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

# ---- 2/3. outline
lines = []
for kind, s in edges:
    if kind != 'gr_line':
        sys.exit(f'Edge.Cuts has a {kind}; only straight lines are supported')
    lines.append(((fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])), (fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2]))))
key = lambda p: (round(p[0], 4), round(p[1], 4))
exact_pt = {key(p): p for ln in lines for p in ln}
verts = set(exact_pt)
left_v = [v for v in verts if v[0] < split_x]; right_v = [v for v in verts if v[0] > split_x]

moves = {}  # old vertex -> new vertex
for rv in right_v:
    cands = [(math.dist(rv, mirror(lv)), lv) for lv in left_v]
    d, lv = min(cands)
    if d <= args.tol:
        moves[rv] = mirror(exact_pt[lv])
paired = set(moves)
if len({key(v) for v in moves.values()}) != len(moves):
    sys.exit('two right vertices map to the same left vertex; lower --tol')

def outer_edge(side_v, pick):
    """Near-vertical edge whose two ends are both at the extreme x of this half."""
    best = None
    for a, b in lines:
        a, b = key(a), key(b)
        if a not in side_v or b not in side_v: continue
        dx, dy_ = abs(a[0] - b[0]), abs(a[1] - b[1])
        if dx > dy_ * 0.1: continue
        x = (a[0] + b[0]) / 2
        if best is None or pick(x, best[0]): best = (x, a, b)
    return best

for name, side_v, pick, extreme in (('left', set(left_v), lambda x, y: x < y, min), ('right', set(right_v), lambda x, y: x > y, max)):
    e = outer_edge(side_v, pick)
    if not e: sys.exit(f'no near-vertical outer edge on the {name} half')
    _, a, b = e
    if a in paired or b in paired:
        sys.exit(f'{name} outer edge is also part of the mirrored side; lower --tol')
    x = extreme(a[0], b[0])
    for v in (a, b):
        if abs(exact_pt[v][0] - x) > 1e-6:
            moves[v] = (x, exact_pt[v][1])

print('\noutline vertices:')
for old, new in sorted(moves.items()):
    if math.dist(old, new) > 1e-4:
        print(f'  ({old[0]:9.4f}, {old[1]:9.4f}) -> ({new[0]:9.4f}, {new[1]:9.4f})   moved {math.dist(old, new):.3f} mm')

# ---- 4. mounting holes
from shapely.geometry import LineString, Point
HOLE_CLEAR = 0.25   # hole to copper, same default as KiCad's min_hole_clearance here
copper = [(f.ref, pad_geom(p)) for f in fps for p in f.pads if p.kind != 'np_thru_hole' and any('Cu' in l for l in p.layers)]
copper += [(None, LineString([t['a'], t['b']]).buffer(t['w'] / 2)) for t in segs]

def hits(hole, x, y):
    """Copper (outside the hole's own footprint) that a hole at (x, y) would cut or crowd."""
    g = Point(x, y).buffer(max(p.drill or p.w for p in hole.pads) / 2)
    return [ref or 'track' for ref, c in copper if ref != hole.ref and g.distance(c) < HOLE_CLEAR]

holes = [f for f in fps if f.name == args.hole]
hl = [f for f in holes if f.x < split_x]; hr = [f for f in holes if f.x > split_x]
unmirror = lambda p: (2 * axis - p[0], p[1] - dy)
hole_moves = []
print('\nmounting holes:')
for h in hr:
    d, l = min(((math.dist((h.x, h.y), mirror((l.x, l.y))), l) for l in hl), key=lambda t: t[0])
    if d <= args.tol:
        if d < 1e-3:
            print(f'  {h.ref} already mirrors {l.ref}'); continue
        nx, ny = mirror((l.x, l.y))
        bad = hits(h, nx, ny)
        if not bad:
            hole_moves.append((h, nx, ny))
            print(f'  {h.ref} ({h.x}, {h.y}) -> ({nx:.4f}, {ny:.4f})   mirror of left {l.ref}, moved {d:.3f} mm')
            continue
        lx, ly = unmirror((h.x, h.y))
        bad_l = hits(l, lx, ly)
        if not bad_l:
            hole_moves.append((l, lx, ly))
            print(f'  {l.ref} ({l.x}, {l.y}) -> ({lx:.4f}, {ly:.4f})   mirror of right {h.ref} (the other way hits {", ".join(sorted(set(bad)))}), moved {d:.3f} mm')
            continue
        print(f'  {h.ref}/{l.ref} NOT moved: right spot hits {", ".join(sorted(set(bad)))}, left spot hits {", ".join(sorted(set(bad_l)))}')
    else:
        print(f'  {h.ref} ({h.x}, {h.y}) left alone: no left hole within {args.tol} mm of its mirror')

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
        if p in moves and math.dist(moves[p], (float(mm.group(2)), float(mm.group(3)))) > 1e-6:
            q = moves[p]; return f'({mm.group(1)} {num(q[0])} {num(q[1])})'
        return mm.group(0)
    return re.sub(r'\((start|end) (\S+) (\S+)\)', pt, block)
text = re.sub(r'\t\(gr_line\r?\n.*?\r?\n\t\)', fix_gr_line, text, flags=re.S)

for h, nx, ny in hole_moves:
    uuid = None
    # footprint header: (footprint "M3" (layer ..) (uuid ..) (at x y [rot]) ... (property "Reference" "<ref>" — match by position
    pat = re.compile(r'(\t\(footprint "%s"\r?\n\t\t\(layer "[^"]+"\)\r?\n\t\t\(uuid "[^"]+"\)\r?\n\t\t\(at )(\S+) (\S+)([ )])' % re.escape(args.hole))
    def mv(m, h=h, nx=nx, ny=ny):
        if abs(float(m.group(2)) - h.x) < 1e-4 and abs(float(m.group(3)) - h.y) < 1e-4:
            return f'{m.group(1)}{num(nx)} {num(ny)}{m.group(4)}'
        return m.group(0)
    new = pat.sub(mv, text)
    if new == text: sys.exit(f'could not find hole {h.ref} at ({h.x}, {h.y}) in the file')
    text = new

open(args.out, 'w', encoding='utf-8', newline='').write(text)
print(f'\nwrote {args.out}')
