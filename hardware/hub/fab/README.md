# wl-xmultitap main board: the files for PCBWay

Written by `python3 hardware/gen/gen_fab.py hub` from the committed board and schematic (`--check` says whether
they are current; `tests/test_fab.py` holds them). **Nothing here has been uploaded, quoted or ordered:
those steps are the lab's.**

| File | What it is |
|---|---|
| `hub-gerber.zip` | the Gerbers (6 copper layers) and drill files, the one file the quote form takes; `gerber/` is the same, unpacked |
| `hub-bom-pcbway.csv` | the turnkey BOM: every fitted part by its maker's part number, with a Substitutes column |
| `hub-cpl-pcbway.csv` | the centroid: the surface-mount parts' places, mm, from the drill origin of the Gerbers |
| `hub-pos.csv` | KiCad's own position file, every placed part, for checking |
| `hub-assembly.pdf` | the assembly drawing: every part's place, designator and pin 1 or cathode (`hardware/gen/assembly_drawing.py`) |

## The order: PCBWay, 5 boards, 1 assembled

The lab's standard order. On PCBWay's quote form:

| Setting | Value |
|---|---|
| Quantity | **5 boards** |
| Assembly | **Turnkey, top side, 1 assembled** (ask that 1 of 5 is accepted) |
| Layers, size | 6, 258 x 115 mm |
| Material, finished thickness | FR-4, 1.55 mm (PCBWay's first six-layer build, below) |
| Copper | 1 oz outer, 1 oz inner |
| Least track / space | 0.15 mm / 0.15 mm (6 mil) |
| Least hole | 0.2 mm (the TPS65131's thermal vias, its footprint's own) |
| Surface finish | Immersion gold (ENIG) |
| Via process | Tenting vias |
| Special options | **None. Never choose "Via in pad" together with "All vias filled with resin and capped"**: the form makes them exclusive. This board needs neither: no routed via stands in a pad (`tests/test_layout.py`), and the vias under the power ICs' and the MCU's exposed pads are the makers' own open thermal vias |
| Unique parts; SMD, through-hole | 122 lines; 354 SMD parts (111 lines), 26 through-hole (11 lines) |

**Stack-up**, in the order's notes: PCBWay's six-layer build, the first entry of its page "Multi-layer
laminated structure" (read 2026-12-20): F.Cu / 2116 prepreg 0.1195 mm / In1 / core 0.43 mm / In2 / 7628
prepreg 0.175 mm / In3 / core 0.43 mm / In4 / 2116 prepreg 0.1195 mm / B.Cu, 1.55 mm finished +-10 %. No
controlled impedance is asked for.

**Rails**, in the notes: *"Breakaway rails on the left and right edges only. Connectors overhang the front edge
by up to 21 mm, and others stand at the rear edge; no rail or panel neighbor there."* Three fiducials are on
the board.

**Assembly notes for the order:**

- C707, C708, C709, C720, C721 and C722 are **bipolar** electrolytics, marked BP on the drawing: no polarity.
- R812 and R817 are drawn but **not fitted**, and are on no list.
- Pin 1 or the cathode of every directional part is on `hub-assembly.pdf`. Ask for photographs of D103, D104
  and D105 before reflow: a reversed one shorts a rail.
- The five BNCs are Amphenol RF 31-5431, at DigiKey, **not 031-5431-10RFX**, which does not fit the front panel. Pack their loose nuts and washers with the boards.
- The RP2354A is Raspberry Pi's order code SC1511-A4. It arrives blank; the lab loads it. No function test.

## Substitutes

`Yes` only where the Description is the whole specification: 1 % thick-film resistors, ceramic capacitors (the
dielectric written is required; not the 4.7 uF and 10 uF 1206 of the +-14 V rails), plain pin headers and sockets. `No` everywhere else: those two capacitors (C121 to C128, C129, C133,
C137, C141), whose capacitance at 14 V the Description does not say, ICs, optics, diodes, inductors, 0.1 % resistors, electrolytics and the connectors that meet the panel or a cable. A `No` part that cannot be had
comes back to the lab as a question. The rule and each part's line: `hardware/gen/parts_bought.csv`; stock seen
on 2026-12-23: `docs/hardware/parts.md`, "What PCBWay buys".
