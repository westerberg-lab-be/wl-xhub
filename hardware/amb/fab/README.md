# wl-xmultitap ambient sensor's board, revision B: the files for PCBWay

Written by `python3 hardware/gen/gen_fab.py amb` from the committed board and schematic (`--check` says whether
they are current; `tests/test_fab.py` holds them). **Nothing here has been uploaded, quoted or ordered:
those steps are the lab's.**

| File | What it is |
|---|---|
| `amb-gerber.zip` | the Gerbers (2 copper layers) and drill files, the one file the quote form takes; `gerber/` is the same, unpacked |
| `amb-bom-pcbway.csv` | the turnkey BOM: every fitted part by its maker's part number, with a Substitutes column |
| `amb-cpl-pcbway.csv` | the centroid: the surface-mount parts' places, mm, from the drill origin of the Gerbers |
| `amb-pos.csv` | KiCad's own position file, every placed part, for checking |
| `amb-assembly.pdf` | the assembly drawing: every part's place, designator and pin 1 (`hardware/gen/assembly_drawing.py`) |

## The order: PCBWay, 5 boards, 1 assembled

The lab's standard order. On PCBWay's quote form:

| Setting | Value |
|---|---|
| Quantity | **5 boards** |
| Assembly | **Turnkey, top side, 1 assembled** (ask that 1 of 5 is accepted) |
| Layers, size | 2, 34 x 50 mm |
| Material, finished thickness | FR-4, 1.6 mm |
| Copper | 1 oz outer |
| Least track / space | 0.15 mm / 0.15 mm (6 mil) |
| Least hole | 0.3 mm |
| Surface finish | Immersion gold (ENIG) |
| Via process | Tenting vias |
| Special options | **None. Never choose "Via in pad" together with "All vias filled with resin and capped"**: the form makes them exclusive. This board needs neither: no routed via stands in a pad (`tests/test_layout.py`) |
| Unique parts; SMD, through-hole | 21 lines; 49 SMD parts (20 lines), 1 through-hole (1 lines) |

**Rails**, in the notes: *"Breakaway rails on the two short edges only, or none; sockets open at both long edges and the RJ45 at one short edge."*

**Assembly notes for the order:**

- The light sensor U103 (OPT4001, 0.5 mm pitch) looks up through its clear package: no coating, label or flux residue on it.
- U104 and U105 (TLA2024, X2QFN, 0.5 mm pitch, no leads to see): ask for an X-ray or a photograph from the side.
- R121 and R122 are drawn but **not fitted**, and are on no list.
- One of these goes with each hub, with one air sensor's board (`hardware/air/fab/`), an order line of its own.

## Substitutes

`Yes` only where the Description is the whole specification: 1 % thick-film resistors, ceramic capacitors (the
dielectric written is required), plain pin headers and sockets. `No` everywhere else: ICs, optics, diodes, inductors, 0.1 %
resistors, electrolytics and the connectors that meet the panel or a cable. A `No` part that cannot be had
comes back to the lab as a question. The rule and each part's line: `hardware/gen/parts_bought.csv`; stock seen
on 2026-12-23 and 2026-12-25: `docs/hardware/parts.md`, "What PCBWay buys".
