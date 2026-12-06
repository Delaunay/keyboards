"""Minimal KiCad .kicad_pcb loader: footprints, pads (board coords), tracks, edge cuts.

Pad (x, y) is the hole position. The copper shape sits at (x, y) + offset, with the
offset given in the pad's own rotated frame (see pad_geom).
"""
import math, re


def parse(text):
    toks = re.findall(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()]+', text)
    stack = [[]]
    for t in toks:
        if t == '(':
            stack.append([])
        elif t == ')':
            x = stack.pop(); stack[-1].append(x)
        else:
            stack[-1].append(t[1:-1] if t.startswith('"') else t)
    return stack[0][0]

def kids(n, name):
    return [c for c in n if isinstance(c, list) and c and c[0] == name]

def kid(n, name):
    k = kids(n, name); return k[0] if k else None

def fl(v): return float(v)

def rot(x, y, deg):
    # KiCad: y down, positive angle = counter-clockwise on screen
    a = math.radians(-deg)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)

class Pad: pass
class FP: pass

def load(path):
    root = parse(open(path, encoding='utf-8').read())
    fps = []
    for f in kids(root, 'footprint'):
        fp = FP()
        fp.name = f[1]
        fp.layer = kid(f, 'layer')[1]
        fp.uuid = kid(f, 'uuid')[1] if kid(f, 'uuid') else None
        at = kid(f, 'at'); fp.x, fp.y = fl(at[1]), fl(at[2]); fp.rot = fl(at[3]) if len(at) > 3 else 0.0
        fp.props = {p[1]: p[2] for p in kids(f, 'property')}
        fp.ref = fp.props.get('Reference', '?')
        a = kid(f, 'attr'); fp.attr = a[1:] if a else []
        fp.pads = []
        for p in kids(f, 'pad'):
            pd = Pad(); pd.fp = fp
            pd.num, pd.kind, pd.shape = p[1], p[2], p[3]
            pat = kid(p, 'at'); lx, ly = fl(pat[1]), fl(pat[2]); pd.rot = fl(pat[3]) if len(pat) > 3 else fp.rot
            dx, dy = rot(lx, ly, fp.rot); pd.x, pd.y = fp.x + dx, fp.y + dy
            sz = kid(p, 'size'); pd.w, pd.h = fl(sz[1]), fl(sz[2])
            dr = kid(p, 'drill'); pd.drill = None; pd.offset = (0.0, 0.0)
            if dr:
                vals = [v for v in dr[1:] if not isinstance(v, list) and v != 'oval']
                pd.drill = fl(vals[0]) if vals else None
                off = kid(dr, 'offset')
                if off: pd.offset = (fl(off[1]), fl(off[2]))
            pd.layers = kid(p, 'layers')[1:]
            n = kid(p, 'net'); pd.net = (n[2] if len(n) > 2 else n[1]) if n else None
            rr = kid(p, 'roundrect_rratio'); pd.rratio = fl(rr[1]) if rr else 0
            pd.prim = kid(p, 'primitives')
            fp.pads.append(pd)
        fp.shapes = []
        for kind in ('fp_line', 'fp_rect', 'fp_circle', 'fp_poly', 'fp_arc'):
            for s in kids(f, kind):
                fp.shapes.append((kind, kid(s, 'layer')[1], s))
        fp.zones = kids(f, 'zone')
        fps.append(fp)
    segs = []
    for s in kids(root, 'segment'):
        n = kid(s, 'net')
        segs.append(dict(a=(fl(kid(s, 'start')[1]), fl(kid(s, 'start')[2])),
                         b=(fl(kid(s, 'end')[1]), fl(kid(s, 'end')[2])),
                         w=fl(kid(s, 'width')[1]), layer=kid(s, 'layer')[1],
                         net=(n[2] if len(n) > 2 else n[1]) if n else None,
                         uuid=kid(s, 'uuid')[1] if kid(s, 'uuid') else None))
    vias = []
    for v in kids(root, 'via'):
        n = kid(v, 'net')
        vias.append(dict(x=fl(kid(v, 'at')[1]), y=fl(kid(v, 'at')[2]), size=fl(kid(v, 'size')[1]),
                         drill=fl(kid(v, 'drill')[1]), net=(n[2] if len(n) > 2 else n[1]) if n else None))
    edges = []
    for kind in ('gr_line', 'gr_arc', 'gr_rect', 'gr_circle', 'gr_poly'):
        for s in kids(root, kind):
            if kid(s, 'layer')[1] == 'Edge.Cuts':
                edges.append((kind, s))
    return root, fps, segs, vias, edges


def pad_geom(p):
    """Copper shape of a pad in board coordinates (shapely polygon)."""
    from shapely.geometry import LineString, Point, box
    from shapely import affinity
    w, h = p.w, p.h
    if p.shape == 'circle':
        g = Point(0, 0).buffer(w / 2, 32)
    elif p.shape == 'oval':
        r = min(w, h) / 2
        g = LineString([(-(w / 2 - r), 0), (w / 2 - r, 0)] if w >= h else [(0, -(h / 2 - r)), (0, h / 2 - r)]).buffer(r, 32) if w != h else Point(0, 0).buffer(r, 32)
    elif p.shape == 'roundrect' and p.rratio:
        r = p.rratio * min(w, h)
        g = box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r).buffer(r, 16)
    else:
        g = box(-w / 2, -h / 2, w / 2, h / 2)
    g = affinity.translate(g, *p.offset)          # copper is offset from the hole
    g = affinity.rotate(g, -p.rot, origin=(0, 0))
    return affinity.translate(g, p.x, p.y)
