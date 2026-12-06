


install:
	uv tool install zmk
	cd ergogen && npm i

v2:
	node src/cli.js v2/config.yaml -o v2/

v3:
	node ergogen/src/cli.js split/v3 -o split/v3 --svg
	python3 split/v3/style_outlines.py

# Design checks on the routed board (no KiCad needed). See tools/check_pcb.py.
check-v3:
	uv run --no-project --with-requirements requirements.txt python tools/check_pcb.py split/v3/pcbs/keyboard.kicad_pcb

# Mirror the inner side of the v3 halves (outline + M3 holes), outer edges vertical.
mirror-v3:
	uv run --no-project --with-requirements requirements.txt python tools/mirror_halves.py split/v3/pcbs/keyboard.kicad_pcb -o split/v3/pcbs/keyboard.kicad_pcb

# One orderable panel: halves swapped, joined on their outer edge by mouse bites.
# Regenerate after changing the board; the board file itself is not touched.
panel-v3:
	uv run --no-project --with-requirements requirements.txt python tools/panelize.py split/v3/pcbs/keyboard.kicad_pcb -o split/v3/pcbs/panel.kicad_pcb
	uv run --no-project --with-requirements requirements.txt python tools/check_pcb.py split/v3/pcbs/panel.kicad_pcb

# Keymap picture: switch positions from the routed board, labels from keymap.json.
keymap-v3:
	uv run --no-project --with-requirements requirements.txt python tools/keymap_svg.py split/v3/pcbs/keyboard.kicad_pcb split/v3/keymap.json -o split/v3/keymap.svg
