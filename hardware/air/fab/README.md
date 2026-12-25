# wl-xmultitap air sensor's board: the files for PCBWay

Written by `python3 hardware/gen/gen_fab.py air` from the committed board and schematic (`--check` says whether
they are current; `tests/test_fab.py` holds them). **Nothing here has been uploaded, quoted or ordered:
those steps are the lab's.**

| File | What it is |
|---|---|
| `air-gerber.zip` | the Gerbers (2 copper layers) and drill files, the one file the quote form takes; `gerber/` is the same, unpacked |
| `air-bom-pcbway.csv` | the turnkey BOM: every fitted part by its maker's part number, with a Substitutes column |
| `air-cpl-pcbway.csv` | the centroid: the surface-mount parts' places, mm, from the drill origin of the Gerbers |
| `air-pos.csv` | KiCad's own position file, every placed part, for checking |
| `air-assembly.pdf` | the assembly drawing: every part's place, designator and pin 1 (`hardware/gen/assembly_drawing.py`) |

## The order: PCBWay, 5 boards, 1 assembled

The lab's standard order. On PCBWay's quote form:

| Setting | Value |
|---|---|
| Quantity | **5 boards** |
| Assembly | **Turnkey, top side, 1 assembled** (ask that 1 of 5 is accepted) |
| Layers, size | 2, 12 x 26 mm |
| Material, finished thickness | FR-4, 1.6 mm |
| Copper | 1 oz outer |
| Least track / space | 0.15 mm / 0.15 mm (6 mil) |
| Least hole | 0.3 mm |
| Surface finish | Immersion gold (ENIG) |
| Via process | Tenting vias |
| Special options | **None. Never choose "Via in pad" together with "All vias filled with resin and capped"**: the form makes them exclusive. This board needs neither: no routed via stands in a pad (`tests/test_layout.py`) |
| Unique parts; SMD, through-hole | 3 lines; 3 SMD parts (3 lines), 0 through-hole (0 lines) |

An order line of its own, not a panel with the ambient board: a plain rectangle, so nothing has to be broken off beside the
sensor. PCBWay may add rails, on the two long edges only.

**Assembly notes for the order:**

- U101 (HDC3120) has an **open humidity sensor** in its top. *"No-clean solder paste only. Do not wash this board, no ultrasonic
  cleaning, no conformal coating, nothing on the sensor's opening. One reflow. Pack in a metallic anti-static bag, not polyethylene."*
- No fiducials: the board has three parts, the finest at 0.5 mm pitch. If the line needs marks, put them on the rails.
- DigiKey had 406 of the HDC3120DEFR on 2026-12-25, and the factory takes 39 weeks. There is no substitute.
- One of these goes with each ambient board of revision B.

## Substitutes

`Yes` only where the Description is the whole specification: 1 % thick-film resistors, ceramic capacitors (the
dielectric written is required), plain pin headers and sockets. `No` everywhere else: ICs, optics, diodes, inductors, 0.1 %
resistors, electrolytics and the connectors that meet the panel or a cable. A `No` part that cannot be had
comes back to the lab as a question. The rule and each part's line: `hardware/gen/parts_bought.csv`; stock seen
on 2026-12-23 and 2026-12-25: `docs/hardware/parts.md`, "What PCBWay buys".
