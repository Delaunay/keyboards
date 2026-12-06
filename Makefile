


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
