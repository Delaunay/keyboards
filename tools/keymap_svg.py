"""Draw the keymap of a routed board: outline, keycaps at the real switch positions, labels.

Usage:
    python tools/keymap_svg.py BOARD.kicad_pcb KEYMAP.json -o OUT.svg [--cap 16]

Positions and rotations come from the board (the hotswap sockets), labels from the
keymap written by layout.html. A socket's key name is read from its diode net:
"<name>_at" (or "mirror_<name>_at" for mirrored keys on the right half); the half
comes from the socket's column net (L_... / R_...).
"""
import argparse, json, math, os, sys
from html import escape
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicad_pcb import load, kid, fl

ap = argparse.ArgumentParser()
ap.add_argument('board')
ap.add_argument('keymap')
ap.add_argument('-o', '--out', required=True)
ap.add_argument('--cap', type=float, default=16.0, help='keycap size (mm)')
ap.add_argument('--cap2u', type=float, default=35.41, help='length of a 2u keycap (mm), as in config.yaml')
ap.add_argument('--socket', default='Kailh_Choc_Hotswap')
ap.add_argument('--encoder', default='rotary_encoder')
args = ap.parse_args()

BG, EDGE, CAP, CAP_EDGE, TEXT, MISSING = '#1e1e1e', '#f5f5f5', '#2d2d2d', '#8a8a8a', '#f5f5f5', '#e06c75'

root, fps, segs, vias, edges = load(args.board)
keymap = {(k['half'], k['name']): k for k in json.load(open(args.keymap))['keys']}

keys, unknown = [], []
for f in fps:
    if f.name != args.socket: continue
    nets = {p.num: p.net for p in f.pads}
    net = nets.get('2') or ''
    if not net.endswith('_at'):
        unknown.append(f.ref); continue
    name = net[:-3]
    name = name[len('mirror_'):] if name.startswith('mirror_') else name
    col = nets.get('1') or ''           # column net says which half: L_... / R_...
    half = 'right' if col.startswith('R_') else 'left' if col.startswith('L_') else ('right' if net.startswith('mirror_') else 'left')
    k = keymap.get((half, name))
    keys.append(dict(x=f.x, y=f.y, rot=f.rot, half=half, name=name,
                     label=k['label'] if k else None, u=float(k.get('u') or 1) if k else 1.0))
missing = [k for k in keys if k['label'] is None]
unused = set(keymap) - {(k['half'], k['name']) for k in keys}

# ---- outline
outline = []
for kind, s in edges:
    if kind == 'gr_line':
        outline.append(f'M {fl(kid(s, "start")[1]):.3f} {fl(kid(s, "start")[2]):.3f} L {fl(kid(s, "end")[1]):.3f} {fl(kid(s, "end")[2]):.3f}')
    elif kind == 'gr_arc':
        a, m, b = ((fl(kid(s, t)[1]), fl(kid(s, t)[2])) for t in ('start', 'mid', 'end'))
        # radius and sweep from the three points
        d = 2 * (a[0] * (m[1] - b[1]) + m[0] * (b[1] - a[1]) + b[0] * (a[1] - m[1]))
        ux = ((a[0]**2 + a[1]**2) * (m[1] - b[1]) + (m[0]**2 + m[1]**2) * (b[1] - a[1]) + (b[0]**2 + b[1]**2) * (a[1] - m[1])) / d
        uy = ((a[0]**2 + a[1]**2) * (b[0] - m[0]) + (m[0]**2 + m[1]**2) * (a[0] - b[0]) + (b[0]**2 + b[1]**2) * (m[0] - a[0])) / d
        r = math.dist(a, (ux, uy))
        sweep = 1 if (m[0] - a[0]) * (b[1] - a[1]) - (m[1] - a[1]) * (b[0] - a[0]) < 0 else 0
        outline.append(f'M {a[0]:.3f} {a[1]:.3f} A {r:.3f} {r:.3f} 0 0 {sweep} {b[0]:.3f} {b[1]:.3f}')

pts = [(fl(kid(s, t)[1]), fl(kid(s, t)[2])) for _, s in edges for t in ('start', 'end') if kid(s, t)]
pad = 8
x0, y0 = min(p[0] for p in pts) - pad, min(p[1] for p in pts) - pad
w, h = max(p[0] for p in pts) - x0 + pad, max(p[1] for p in pts) - y0 + pad

def label_svg(text, length):
    """Legend lines and font size that fit a cap of the given length."""
    parts = text.split('/') if '/' in text and len(text) > 4 else [text]
    longest = max(len(p) for p in parts)
    size = min(5.0, (length - 3) / max(longest, 1) / 0.6, (args.cap - 4) / len(parts))
    lh = size * 1.15
    top = -(len(parts) - 1) * lh / 2
    return ''.join(f'<text x="0" y="{top + i * lh:.2f}" font-size="{size:.2f}">{escape(p)}</text>' for i, p in enumerate(parts))

out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.1f}mm" height="{h:.1f}mm" viewBox="{x0:.3f} {y0:.3f} {w:.3f} {h:.3f}">',
       f'<rect x="{x0:.3f}" y="{y0:.3f}" width="{w:.3f}" height="{h:.3f}" fill="{BG}"/>',
       f'<path d="{" ".join(outline)}" fill="none" stroke="{EDGE}" stroke-width="0.7" stroke-linecap="round" stroke-linejoin="round"/>',
       f'<g font-family="system-ui, -apple-system, Segoe UI, sans-serif" fill="{TEXT}" text-anchor="middle" dominant-baseline="central">']
for k in sorted(keys, key=lambda k: (k['half'], k['y'], k['x'])):
    length = args.cap2u if k['u'] >= 2 else args.cap
    # KiCad angles are counter-clockwise on screen; SVG rotate() is clockwise
    out.append(f'<g transform="translate({k["x"]:.3f} {k["y"]:.3f}) rotate({-k["rot"]:.2f})">'
               f'<title>{escape(k["half"])} {escape(k["name"])}</title>'
               f'<rect x="{-length / 2:.3f}" y="{-args.cap / 2:.3f}" width="{length:.3f}" height="{args.cap:.3f}" rx="1.5" '
               f'fill="{CAP}" stroke="{MISSING if k["label"] is None else CAP_EDGE}" stroke-width="0.4"/>'
               + label_svg(k['label'] if k['label'] is not None else '?', length) + '</g>')
for f in fps:
    if f.name == args.encoder:
        out.append(f'<g transform="translate({f.x:.3f} {f.y:.3f})"><title>encoder</title>'
                   f'<circle r="7" fill="{CAP}" stroke="{CAP_EDGE}" stroke-width="0.4"/>'
                   f'<circle r="5" fill="none" stroke="{CAP_EDGE}" stroke-width="0.3" stroke-dasharray="0.8 0.8"/>'
                   f'<text x="0" y="0" font-size="2.6">Enc</text></g>')
out.append('</g></svg>')
open(args.out, 'w').write('\n'.join(out) + '\n')

print(f'{len(keys)} keys drawn ({sum(k["half"] == "left" for k in keys)} left, {sum(k["half"] == "right" for k in keys)} right) -> {args.out}')
if missing: print('  no label in the keymap (drawn with a red edge):', ', '.join(f'{k["half"]} {k["name"]}' for k in missing))
if unused: print('  keymap entries with no key on the board:', ', '.join(f'{h} {n}' for h, n in sorted(unused)))
if unknown: print('  sockets whose key name could not be read:', ', '.join(unknown))
