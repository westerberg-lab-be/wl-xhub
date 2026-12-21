# The hub's case and front panel — design

**Status:** APPROVED by the PI on 2026-12-20 ("Approve, add to the build"); built after the six-layer layout (Task 15c). It amends the wl-xhub design's §10 "Case and
placement" and settles XH-040 (BNC shells on AGND through a metal panel). Nothing is ordered.

## 1. Intent

The hub's analog inputs (two microphones, the Shook, the joystick, two photodiodes) are its reason to
exist. The case must keep them quiet, keep the hub floating (batteries and fiber only, design §11), and
let a person swap a battery mid-session without tools. It also has to be cheap and quick to make, because
the PI is not trained in enclosure or analog layout work and no specialist will check it (PI,
2026-12-19, on routing: "I am not trained for that"). So every rule below is one a script, a drawing
check or a bench test can verify.

## 2. Goals, non-goals, anti-goals

- **Goals:** quiet (electric-field shielding all round, one ground point); the hub still floats, so
  test B2 decides the earth strap; batteries swapped by feel in seconds; one enclosure family shared
  with the eye box; labels that cannot wear off.
- **Non-goals:** shielding against low-frequency magnetic fields (aluminum does not; distance does,
  §4); a sealed or washable case.
- **Anti-goals:** any second path from AGND to the case (XH-040); any light toward the animal; any
  part that needs a specialist to judge.

## 3. Decisions (the PI's, 2026-12-20, unless marked [call])

| # | Part | Decided | Alternatives weighed |
|---|---|---|---|
| 1 | Where | **Stacked on the eye box, insulated** | On the screen's VESA mount (the PI's first pick, then: "I am worried the VESA mount might not be best. Perhaps it should stack with teh eye box."); beside the eye box on its own bracket; outside the booth |
| 2 | Enclosure | **Stock extruded aluminum, the same family for the hub and the eye box** | Stock for the hub only; custom sheet metal for both |
| 3 | Front panel | **A circuit-board panel** | Aluminum with insulated-body BNCs; aluminum with insulating shoulder washers |
| 4 | Batteries | **Two slide-on NP-F plates on the outside** | Inside behind a door; a separate holder on a short cable |
| 5 | The sync box | The PI asked for circuit-board panels there too ("same for sync as well if possible"); wl-sync's owner approved them for the sync box on 2026-12-20, in its own Task 17 | — |

The PI asked "Can a stock extruded box be electrically quiet?" The answer, which this design holds the
builder to: yes, if the panels meet the body metal-to-metal all round, the board's ground meets the
case at one point, and the openings are small (§5). Being stock or custom changes none of that.

## 4. Placement

- **Where:** on top of the eye box, which sits low on the booth frame near the camera plate (wl-xeyes
  eye-box design §5.1). One bracket holds both to the frame; its shape is fixed at the first install,
  when the booth frame is known (XH-005, replaced: the size now follows the board, §6).
- **Insulated [call]:** the hub stands on insulating standoffs (G-10 or nylon) with a gap of at least
  30 mm to the eye box. The eye box is bonded to the booth's earth point; the hub floats, and its case
  stud stays open until test B2 decides (design §11). A metal-to-metal stack would settle B2 untested.
- **Away from the eye box's power entry [call]:** the hub sits over the end of the eye box farthest
  from its filtered DC feed-through. The eye box's motors are unpowered while recording (eye-box design
  §11); its lamp driver and converters still run.
- **Photodiode cables** run from the screen's patches down to the hub, about 1–1.5 m (ESTIMATE; was
  about 0.3 m on the screen). **Before the stack is final, a simulation checks it:** the FDS100's
  capacitance (about 24 pF, UNVERIFIED here) plus about 100 pF/m of coax (UNVERIFIED) at the OPA2197
  TIA's input, with the 180 kΩ ∥ 10 pF feedback: stability and noise over the band, in ngspice and
  LTspice both (XH-070). By hand (ARITH) the phase margin holds and the added noise is far below the
  2 V signal; the simulation replaces that.
- **Out of the animal's sight** in the booth's lower frame; the no-light rule (design §10) holds anyway.

## 5. The enclosure

- **One extruded-aluminum family** for the hub and the eye box [call: the family is chosen from a
  maker's catalog in the plan, Hammond- or Takachi-style, by these rules]: the same cross-section,
  different lengths, so both sit on one bracket with matching fixings.
- **The hub's board** (258 × 115 mm, six layers since Task 15c; 245 mm wide until Task 15f gave the booth's
  panel connector its room on the front edge) slides into the extrusion's rails. The
  cross-section clears the tallest part (the XLR receptacles) with margin; the length is the board plus
  the panels.
- **The family is not yet chosen: no stock tube extrusion surveyed takes the board (Task 15g, hardware
  review 3's IM-1; the PI's decision, asked).** The board slides along the extrusion, so its front edge,
  258 mm of connectors, must fit the extrusion's inside width between the rails. The widest found:

  | Maker, series | Widest inside (board) width | Source, date read |
  |---|---|---|
  | Takachi EXP | 177 mm inside ("a"), 244 mm outside | Takachi extruded aluminium enclosures catalog (2021), takachi-enclosure.com, read 2026-12-21 |
  | Takachi EX | 177 mm inside | the same catalog |
  | Takachi AWN21 | 186.5 mm inside | the same catalog |
  | Hammond 1455U / 1457U | 186.48 mm, the widest PCB | UNVERIFIED: a search engine's extract of hammfg.com; Hammond's site refused the fetch (HTTP 403, 2026-12-21) |
  | Bopla Alu-Topline | 233 mm outside | UNVERIFIED: not read from Bopla's own catalog |

  The front edge holds about 252 mm of connectors side by side (two XLRs at 26 mm, five BNCs at
  15.7 mm, the booth's 28 mm room, the RJ45 at 19.6 mm, two Versatile Link ports at 12.2 mm, two ST
  ports at 13.7 mm, 2 mm between; the board's courtyards, ARITH), so no narrower board carries them
  all on one panel. The ways open: **(a)** a board about 180 mm wide in a 186 mm-class extrusion
  (Takachi AWN21 or Hammond 1455U), the analog connectors (XLRs, BNCs, booth, about 172 mm) on the
  front panel and the digital ones (RJ45, the four fiber ports, about 79 mm) on the rear, which re-lays
  the board and changes §6's one-panel front; **(b)** a wide instrument case built from extruded side
  profiles and flat covers instead of a tube, which keeps the board as it is but is not the "stock
  extruded tube" of decision 2. Until the PI rules, the board stays 258 × 115 mm.
- **Rail clearance, whichever family:** a rail slot takes the board's edge some 1 to 2 mm deep
  (UNVERIFIED until the family's drawing is read), so nothing may stand nearer the side edges than the
  slot's depth plus its lip. On the board routed in Task 15g the nearest parts' courtyards stand
  J701 2.0 mm from the left edge (the review's 1.96 mm is its body), and at the right edge J101
  1.55 mm, TP104 1.75 mm and U504 2.14 mm; the measured list is in the Task 15g report. The board's
  side edges keep a part-free strip as deep as the chosen family's rail when the family is chosen.
- **Quiet, by construction [call, each checked]:**
  1. Every panel meets the body all round. Anodizing insulates, so the contact faces are bare or
     chromate-treated, or a conductive gasket is fitted; screws at about 25 mm pitch along the panel's
     edge (Sync's figure for its panels, 2026-12-20).
  2. The board's ground meets the case at exactly one point, the star point (design §11), through the
     case stud's internal side.
  3. Openings are the connectors and small fiber holes only. No vents (fanless, design §10).
  4. **An assembly test** measures the panel-to-body bond (below about 10 mΩ [call]) and AGND-to-case
     isolation with the star strap lifted (open circuit), so a cut bond or a stray contact cannot pass
     unseen (XH-071).
- **The rear panel** is plain aluminum: the case stud (open by default), the status light (rear,
  switchable off, design §10) and the covered USB-C port for firmware.

## 6. The front panel: a circuit board

- **What it is:** a 2.4 mm FR4 board [call; Sync's figure, which also fits ST fiber nuts' 2.8 mm wall
  limit], made in the same order as the hub's boards.
- **Inside face:** solid copper, bonded to the case all round through plated, mask-free edge lands
  under the panel screws, with washers or plated lands under each screw (FR4 creeps under constant
  clamp load).
- **Every connector shell sits in a copper-free ring** on both faces: the five BNCs, the two XLRs, the
  two locking sensor connectors and the four fiber ports. So no shell touches the panel's copper, and
  each shell's ground reaches the board only through the connector's own pins, as the schematic draws
  it. **This settles XH-040.**
- **Cut-outs** (Task 15f; each from its maker's drawing, the panel 2.4 mm against each one's limit):

  | Connector | Board position | Panel cut-out | Panel limit | Source |
  |---|---|---|---|---|
  | BNC J801-J805, Amphenol B6252HB | body's front face at the board's edge (y = 0) | Ø12.83 mm with a flat at 11.7 mm; 1/2-28 UNEF, 8.7 mm of thread | 3.2 mm max | Amphenol drawing B6252HB-NPP3G-75T, issue A, 10-11-01 (the 75 Ω part on the same HB body; the 50 Ω part's own drawing was not obtained, so its fit is UNVERIFIED, XH-031). Amphenol's catalog page (Farnell 2006) gives the same body but a 11.95 mm flat and a 5 mm limit; the panel takes the drawing's 11.7 mm and 3.2 mm. |
  | XLR J701-J702, Neutrik NC3FAAH2 | panel's rear face 12.7 mm forward of pin 1 (y = 0) | Ø22 mm with two Ø3.2 mm screw holes at 19.8 mm | per Neutrik's data sheet | Neutrik NC3FAAH2 data sheet (read 2026-12-20) |
  | Booth, Switchcraft EN3P9F26X | on the panel itself, in a room 28 mm wide and 13 mm deep behind it that no board part enters (`gen_pcb.BOOTH_ROOM`, `BOOTH_DEPTH`), its solder cups on a short harness to J901, the board's JST GH header, pin n to pin n | Ø15.5 mm with a flat at 14.8 mm | 4.8 mm (0.188 in) max | Switchcraft EN3 new product bulletin 602 (2023-03-23): 600 mating cycles minimum, bayonet lock; mate EN3C9M26X. Its nut's size was not read (UNVERIFIED). |

  | RJ45 J1001, Amphenol RJHSE5380 | body 19.6 mm wide (176.5 to 196.1 mm on the board), its courtyard 0.5 mm proud of the edge, into the panel | body-sized rectangle, from Amphenol's drawing | UNVERIFIED | Amphenol's drawing refused every fetch (XH-039); the footprint's courtyard (Task 15g, hardware review 3's M-15) |
  | Versatile Link U401-U402, Broadcom AFBR-2624Z, AFBR-1624Z | ports 12.2 mm wide each (198.1 to 210.3 and 212.3 to 224.5 mm), 5.7 mm proud of the edge | the port's outline, from Broadcom's drawing | UNVERIFIED | AV02-4369EN's package drawing, not yet read for a cut-out (M-15) |
  | ST U503-U504, Broadcom HFBR ST | ports 13.7 mm wide each (226.5 to 240.2 and 242.2 to 255.9 mm), the threaded barrel through the panel | the barrel's thread clearance, from Broadcom's drawing | 2.8 mm (the ST nut's wall limit, §6's call) | the ST port's thread and nut not yet read (M-15) |

  The booth connector is a 9-position EN3 (Switchcraft makes no 8-position female panel part); pin 9 is
  unused. Hardware review 2's N-4 asked for a locking, high-cycle face connector: the board's JST GH
  header, which stood 1.25 mm behind the edge, could not serve through a 2.4 mm panel.
- **Outside face:** silkscreen labels, one per connector, in the names the console uses; no light
  sources.
- **Checks [call]:** the panel is generated from the board's connector positions, so the holes cannot
  drift from the board; a script test checks each ring's clearance to its shell's outline and the
  edge lands' continuity in the panel's own copper (XH-072).

## 7. Batteries

- **Two standard NP-F slide-on battery plates** fixed on the hub's top face [call: top, because the hub
  is the top of the stack], each wired to the board's J101 through a short cable and a sealed
  grommet. No door and no tools: a pack slides off and on by feel, the other pack carrying the hub
  (design §9).
- **The plates' metal [call]:** plates whose contacts are insulated from their mounting; the case does
  not join either pack's negative (the hub floats).
- **The plates and the cable** are bought parts chosen in the plan (XH-073); their pinout is checked
  against J101 before wiring.

## 8. What other repositories must do

- **wl-xeyes, the eye box:** adopt the same extrusion family and a matching fixing pattern for the
  shared bracket, and keep its DC feed-through at the end the hub does not sit over (XH-074, an ask; its
  enclosure was left to its builder, eye-box design §16). **Which family (Task 15g):** none is chosen
  yet; the eye box adopts the one the PI picks for the hub (§5: a 186 mm-class tube, Takachi AWN21 or
  Hammond 1455U, if the hub's connectors split over two panels; otherwise a side-profile case), and
  waits for that choice before its own enclosure drawing.
- **wl-sync:** nothing; its circuit-board panels are its own (approved 2026-12-20).

## 9. Left to the builder

The catalog family and length; the bracket's drawing once the booth frame is known; standoff parts;
gasket or bare-face finish; the panel's screw pattern; the plates' part numbers.

## 10. Backlog

XH-070 (the photodiode cable simulation), XH-071 (the assembly bond and isolation test), XH-072 (the
panel generator and its checks), XH-073 (the battery plates and cable), XH-074 (the ask to wl-xeyes).
XH-040 closes when the panel is built; XH-005 is replaced by §4 and §5.
