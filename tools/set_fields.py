"""Set fields (MPN, LCSC, ...) on every footprint with a given name.

Usage:
    python tools/set_fields.py BOARD.kicad_pcb FOOTPRINT KEY=VALUE [KEY=VALUE ...]

Example:
    python tools/set_fields.py split/v3/pcbs/keyboard.kicad_pcb Diode_SMD_B MPN=1N4148W LCSC=C54934196

An existing field is updated, a missing one is added as a hidden field on the
footprint's fab layer (as KiCad does when you add a field by hand). Re-running is
harmless. Close the board in KiCad first, or reload it afterwards.
"""
import re, sys, uuid

if len(sys.argv) < 4:
    sys.exit(__doc__)
path, name, pairs = sys.argv[1], sys.argv[2], [a.split('=', 1) for a in sys.argv[3:]]
text = open(path, encoding='utf-8', newline='').read()
nl = '\r\n' if '\r\n' in text else '\n'

def esc(v): return v.replace('\\', '\\\\').replace('"', '\\"')

def field(key, value, back):
    t = '\t'
    return (f'{t*2}(property "{esc(key)}" "{esc(value)}"{nl}{t*3}(at 0 0 0){nl}{t*3}(unlocked yes){nl}'
            f'{t*3}(layer "{"B" if back else "F"}.Fab"){nl}{t*3}(hide yes){nl}{t*3}(uuid "{uuid.uuid4()}"){nl}'
            f'{t*3}(effects{nl}{t*4}(font{nl}{t*5}(size 1 1){nl}{t*5}(thickness 0.15){nl}{t*4}){nl}'
            + (f'{t*4}(justify mirror){nl}' if back else '') + f'{t*3}){nl}{t*2}){nl}')

parts = re.split(r'(?=\n\t\(footprint ")', text)
count = {'updated': 0, 'added': 0, 'footprints': 0}
for i, b in enumerate(parts):
    if not b.startswith(f'\n\t(footprint "{name}"'): continue
    count['footprints'] += 1
    back = '\n\t\t(layer "B.Cu")' in b[:300]
    for key, value in pairs:
        m = re.search(r'(\n\t\t\(property "%s" )"((?:[^"\\]|\\.)*)"' % re.escape(key), b)
        if m:
            b = b[:m.start()] + m.group(1) + f'"{esc(value)}"' + b[m.end():]; count['updated'] += 1
            continue
        # after the last property block (they all sit at the top of the footprint)
        props = list(re.finditer(r'\n\t\t\(property .*?\n\t\t\)', b, flags=re.S))
        at = props[-1].end() + 1 if props else b.index('\n\t\t(', 1) + 1
        b = b[:at] + field(key, value, back) + b[at:]; count['added'] += 1
    parts[i] = b
if not count['footprints']:
    sys.exit(f'no footprint named {name!r}')
open(path, 'w', encoding='utf-8', newline='').write(''.join(parts))
print(f'{name}: {count["footprints"]} footprints, {count["added"]} fields added, {count["updated"]} updated')
