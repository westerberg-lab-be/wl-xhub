# wl-xmultitap bench stand-in's adapter: the files for PCBWay

Written by `python3 hardware/gen/gen_fab.py standin` from the committed board and schematic (`--check` says whether
they are current; `tests/test_fab.py` holds them). **Nothing here has been uploaded, quoted or ordered:
those steps are the lab's.**

| File | What it is |
|---|---|
| `standin-gerber.zip` | the Gerbers (2 copper layers) and drill files, the one file the quote form takes; `gerber/` is the same, unpacked |
| `standin-bom-pcbway.csv` | the turnkey BOM: every fitted part by its maker's part number, with a Substitutes column |
| `standin-cpl-pcbway.csv` | the centroid: the surface-mount parts' places, mm, from the drill origin of the Gerbers |
| `standin-pos.csv` | KiCad's own position file, every placed part, for checking |

## The order: PCBWay, 5 boards, 1 assembled

The lab's standard order. On PCBWay's quote form:

| Setting | Value |
|---|---|
| Quantity | **5 boards** |
| Assembly | **Turnkey, top side, 1 assembled** (ask that 1 of 5 is accepted) |
| Layers, size | 2, 64 x 80 mm |
| Material, finished thickness | FR-4, 1.6 mm |
| Copper | 1 oz outer |
| Least track / space | 0.15 mm / 0.15 mm (6 mil) |
| Least hole | 0.3 mm |
| Surface finish | Immersion gold (ENIG) |
| Via process | Tenting vias |
| Special options | **None. Never choose "Via in pad" together with "All vias filled with resin and capped"**: the form makes them exclusive. This board needs neither: no routed via stands in a pad (`tests/test_layout.py`) |
| Unique parts; SMD, through-hole | 9 lines; 11 SMD parts (5 lines), 6 through-hole (4 lines) |

**Assembly notes for the order:** U101 is a Raspberry Pi Pico 2 that the lab plugs in. **Solder two 1 x 20
sockets (PPTC201LFBN-RC) in its place**; the module itself (SC1631, with a 1 x 20 pin header, 2.54 mm, soldered to each
side) is not on this BOM. The board is a bench tool: one is enough, for test before wl-sync's board exists.

## Substitutes

`Yes` only where the Description is the whole specification: 1 % thick-film resistors, ceramic capacitors (the
dielectric written is required), plain pin headers and sockets. `No` everywhere else: ICs, optics, diodes, inductors, 0.1 %
resistors, electrolytics and the connectors that meet the panel or a cable. A `No` part that cannot be had
comes back to the lab as a question. The rule and each part's line: `hardware/gen/parts_bought.csv`; stock seen
on 2026-12-23: `docs/hardware/parts.md`, "What PCBWay buys".
