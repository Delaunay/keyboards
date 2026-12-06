"""Put both halves of a split board into one panel, joined by a mouse-bite line.

Usage:
    python tools/panelize.py BOARD.kicad_pcb -o PANEL.kicad_pcb [--drill 0.5] [--pitch 0.8]

The board holds the two halves as two closed Edge.Cuts outlines, each with a
straight vertical outer edge (see mirror_halves.py). The halves are swapped so
their outer edges meet: the right half moves to where the left half started, the
left half goes right after it. Everything belonging to a half (footprints, tracks,
vias, zones, graphics) moves with it.

Along the shared edge:
  - where both edges overlap, the outline is removed and a row of non-plated holes
    (a board-only "MouseBites" footprint, kept out of BOM and placement files) is
    added, centred on the line;
  - where only one half has edge, that piece of outline is kept, so the panel has a
    single closed outline.

The design file is not touched: write the panel to its own file and regenerate it
when the design changes. Check it with tools/check_pcb.py.
"""
import argparse, math, os, re, shutil, sys, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicad_pcb import load, kid, fl
from shapely.geometry import LineString, Point
from shapely.ops import polygonize, unary_union

ap = argparse.ArgumentParser()
ap.add_argument('board')
ap.add_argument('-o', '--out', required=True)
ap.add_argument('--drill', type=float, default=0.5, help='mouse-bite hole diameter (mm)')
ap.add_argument('--pitch', type=float, default=0.8, help='mouse-bite hole spacing, centre to centre (mm)')
args = ap.parse_args()
if os.path.abspath(args.out) == os.path.abspath(args.board):
    sys.exit('write the panel to its own file; the design file stays as it is')

text = open(args.board, encoding='utf-8', newline='').read()
nl = '\r\n' if '\r\n' in text else '\n'
root, fps, segs, vias, edges = load(args.board)

# ---- the two halves
lines = []
for kind, s in edges:
    if kind != 'gr_line': sys.exit(f'Edge.Cuts has a {kind}; only straight lines are supported')
    lines.append(LineString([(fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])), (fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2]))]))
polys = sorted(polygonize(unary_union(lines)), key=lambda p: p.bounds[0])
if len(polys) != 2: sys.exit(f'expected 2 closed outlines, found {len(polys)}')
left, right = polys

def side(x, y):
    """0 for the left half, 1 for the right half (nearest outline)."""
    p = Point(x, y)
    return 0 if left.distance(p) <= right.distance(p) else 1

# right half goes where the left half started; left half goes after it
dx = [None, None]
dx[1] = left.bounds[0] - right.bounds[0]
joint_x = right.bounds[2] + dx[1]
dx[0] = joint_x - left.bounds[0]
print(f'right half moves {dx[1]:+.3f} mm, left half moves {dx[0]:+.3f} mm; joint at x = {joint_x:.4f}')

# ---- split the file into top-level blocks
def blocks(t):
    """Yield (start, end) of each top-level child of (kicad_pcb ...)."""
    depth, i, start, in_str = 0, 0, None, False
    while i < len(t):
        c = t[i]
        if in_str:
            if c == '\\': i += 1
            elif c == '"': in_str = False
        elif c == '"': in_str = True
        elif c == '(':
            depth += 1
            if depth == 2: start = i
        elif c == ')':
            if depth == 2: yield start, i + 1
            depth -= 1
        i += 1

def num(v):
    s = f'{v:.6f}'.rstrip('0').rstrip('.')
    return s if s not in ('-0', '') else '0'

def shift_pairs(s, tags, d):
    return re.sub(r'\((%s) (-?[\d.]+) (-?[\d.]+)' % tags, lambda m: f'({m.group(1)} {num(float(m.group(2)) + d)} {m.group(3)}', s)

def anchor(block):
    m = re.search(r'\((?:at|start|center|xy) (-?[\d.]+) (-?[\d.]+)', block)
    return (float(m.group(1)), float(m.group(2))) if m else None

out, last, moved = [], 0, [0, 0]
for s, e in blocks(text):
    block = text[s:e]
    kind = re.match(r'\((\w+)', block).group(1)
    if kind in ('version', 'generator', 'generator_version', 'general', 'paper', 'title_block', 'layers', 'setup', 'net', 'embedded_fonts', 'embedded_files', 'property'):
        continue
    a = anchor(block)
    if a is None: continue
    h = side(*a)
    d = dx[h]
    if kind == 'footprint':
        # its own position is the first (at ...); zones inside it are in board coordinates
        block = re.sub(r'\(at (-?[\d.]+)', lambda m: f'(at {num(float(m.group(1)) + d)}', block, count=1)
        block = re.sub(r'\n\t\t\(zone\r?\n.*?\r?\n\t\t\)', lambda m: shift_pairs(m.group(0), 'xy', d), block, flags=re.S)
    else:
        block = shift_pairs(block, 'start|end|mid|center|at|xy', d)
    out.append(text[last:s]); out.append(block); last = e
    moved[h] += 1
out.append(text[last:])
text = ''.join(out)
print(f'moved {moved[0]} items of the left half, {moved[1]} of the right half')

# ---- joint: drop both outer edges, keep the parts only one half has
def vertical_edges_at(t, x):
    found = []
    for s, e in blocks(t):
        b = t[s:e]
        if not b.startswith('(gr_line') or '(layer "Edge.Cuts")' not in b: continue
        (x1, y1), (x2, y2) = [(float(m.group(1)), float(m.group(2))) for m in re.finditer(r'\((?:start|end) (-?[\d.]+) (-?[\d.]+)\)', b)]
        if abs(x1 - x) < 1e-4 and abs(x2 - x) < 1e-4: found.append((s, e, min(y1, y2), max(y1, y2)))
    return found

ve = vertical_edges_at(text, joint_x)
if len(ve) != 2: sys.exit(f'expected one vertical outer edge per half at x = {joint_x:.4f}, found {len(ve)}')
(a0, a1), (b0, b1) = (v[2:] for v in ve)
lo, hi = max(a0, b0), min(a1, b1)
if hi - lo < 5: sys.exit('the outer edges barely overlap; nothing to join')
keep = [(y0, y1) for y0, y1 in ((min(a0, b0), lo), (hi, max(a1, b1))) if y1 - y0 > 1e-6]

for s, e, _, _ in sorted(ve, reverse=True):
    # remove the block with its leading tab and trailing newline
    s2 = text.rfind('\n', 0, s) + 1
    e2 = e + len(nl) if text.startswith(nl, e) else e
    text = text[:s2] + text[e2:]

T = '\t'
def gr_line(y0, y1):
    return (f'{T}(gr_line{nl}{T*2}(start {num(joint_x)} {num(y0)}){nl}{T*2}(end {num(joint_x)} {num(y1)}){nl}'
            f'{T*2}(stroke{nl}{T*3}(width 0.05){nl}{T*3}(type default){nl}{T*2}){nl}'
            f'{T*2}(layer "Edge.Cuts"){nl}{T*2}(uuid "{uuid.uuid4()}"){nl}{T})')

n = int((hi - lo) // args.pitch)
first = lo + ((hi - lo) - (n - 1) * args.pitch) / 2
mid = (lo + hi) / 2
pads = ''.join(
    f'{T*2}(pad "" np_thru_hole circle{nl}{T*3}(at 0 {num(first + k * args.pitch - mid)}){nl}{T*3}(size {num(args.drill)} {num(args.drill)}){nl}'
    f'{T*3}(drill {num(args.drill)}){nl}{T*3}(layers "*.Cu" "*.Mask"){nl}{T*3}(uuid "{uuid.uuid4()}"){nl}{T*2}){nl}'
    for k in range(n))
prop = lambda name, val: (f'{T*2}(property "{name}" "{val}"{nl}{T*3}(at 0 0 0){nl}{T*3}(layer "F.Fab"){nl}{T*3}(hide yes){nl}'
                          f'{T*3}(uuid "{uuid.uuid4()}"){nl}{T*3}(effects{nl}{T*4}(font{nl}{T*5}(size 1 1){nl}{T*5}(thickness 0.15){nl}{T*4}){nl}{T*3}){nl}{T*2}){nl}')
bites = (f'{T}(footprint "MouseBites"{nl}{T*2}(layer "F.Cu"){nl}{T*2}(uuid "{uuid.uuid4()}"){nl}{T*2}(at {num(joint_x)} {num(mid)}){nl}'
         + prop('Reference', 'MB1') + prop('Value', 'MouseBites')
         + f'{T*2}(attr board_only exclude_from_pos_files exclude_from_bom){nl}' + pads + f'{T})')

new = [gr_line(y0, y1) for y0, y1 in keep] + [bites]
end = text.rstrip().rfind(')')
text = text[:end].rstrip() + nl + nl.join(new) + nl + text[end:]

open(args.out, 'w', encoding='utf-8', newline='').write(text)
pro_in, pro_out = os.path.splitext(args.board)[0] + '.kicad_pro', os.path.splitext(args.out)[0] + '.kicad_pro'
if os.path.exists(pro_in): shutil.copyfile(pro_in, pro_out)   # same design rules for KiCad and check_pcb
print(f'joint: {n} holes of {args.drill} mm every {args.pitch} mm over y {lo:.3f}..{hi:.3f} ({hi - lo:.1f} mm); '
      f'outline kept over {", ".join(f"{a:.3f}..{b:.3f}" for a, b in keep) or "nothing"}')
print(f'wrote {args.out}')
