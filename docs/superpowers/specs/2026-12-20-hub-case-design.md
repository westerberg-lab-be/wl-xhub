# The hub's case and front panel — design

**Status:** APPROVED by the PI on 2026-12-20 ("Approve, add to the build"); built after the six-layer layout (Task 15c). It amends the wl-xmultitap design's §10 "Case and
placement" and settles XH-040 (BNC shells on AGND through a metal panel). Nothing is ordered.

## 1. Intent

The hub's analog inputs (two microphones, Tilt, the joystick, two photodiodes) are its reason to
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
| 2 | Enclosure | **Stock extruded aluminum, the same family for the hub and the eye box**; amended 2026-12-21 ("Keep board, wider case"): a stock case of extruded side profiles and flat covers, not a tube (§5) | Stock for the hub only; custom sheet metal for both; a 186 mm-class tube with the connectors split over two panels |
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

- **The PI's ruling (2026-12-21, on hardware review 3's IM-1): "Keep board, wider case".** No stock
  tube extrusion takes the board's 258 mm front edge (Task 15g's survey: Takachi EXP and EX 177 mm
  inside, AWN21 186.5 mm; Hammond 1455U 186.48 mm, UNVERIFIED), so the board stays 258 × 115 mm with
  every connector on the one front panel, in a stock case built from extruded side profiles and flat
  covers. The eye box uses the same family (§8).
- **The family [call, Task 15h]: Takachi AUPE, "EMC shielded enclosure with detachable panels"**, for
  the hub **AUPE66-36-16** (H 66, W 360, D 160 mm). Its product number is AUPE, H-W-D, then feet (R
  rubber, A aluminum), screws (P Phillips, H hexagon socket) and color (SS silver, SB black corners),
  for example AUPE66-36-16RP-SS. Sources, all read 2026-12-21 from takachi-enclosure.com: the AUPE
  catalog pages (catalog pp. 255-260, the file dated 2025-12-02) and the drawing AUPE66-36-16 (7
  sheets: assembly 2023-11-16, sections 2023-11-24, side frame 2023-11-27, panel support frame
  2022-11-16, panel H66-W360 2025-04-25, top cover 2023-12-13, bottom cover 2023-12-14); for
  comparison, AUPE66-36-20, AUPE66-30-20 and AUPE88-36-20.
  - **Construction** (the drawing's parts list): four die-cast ADC12 corner blocks and two extruded
    A6063S-T5 side frames and four panel support frames, each "Painted (Unfinished inside)"; the two
    panels and the top and bottom covers A1100P aluminum, "Painted (Conductive inside)"; 16 EMC
    shielding gaskets of conductive fiber (UL94V-0); the panels held by eight captive M2.5 screws.
  - **Inside (sheet 2):** 353 mm wide, 59 mm high, 146 mm deep between the panels; 313 × 113 mm clear
    between the corner blocks. The panel support frames run along each panel's top and bottom edges.
  - **The stock panel (sheet 5):** 309.5 × 53 mm, 2 mm thick, standing 3.5 mm off the frames on four
    metal sleeves for its M2.5 screws, at 286 × 45.5 mm. Its usable face, "Max dim. 302 ± 0.5 × 32.6
    ± 0.3", is centered on it, and is the opening between the two frames: each frame's upright arm ends
    6.5 mm past its screw holes (sheet 4), so 45.5 − 2 × 6.5 = 32.5 mm (ARITH).
  - **The covers (sheets 6 and 7):** 349.4 × 149.4 mm, 2 mm; the bottom cover's four M4 foot holes at
    301.4 × 101.4 mm; usable inside "Max. 313 × 113".
  - **Why not the others:** W300 (AUPE66-30-20) leaves 253 mm between the corner blocks and a
    242 mm usable panel, less than the board. D200 (inside 186 mm) only lengthens the reach to the
    rear panel. H88 (AUPE88-36-20, its panel usable 302 × 54.6 mm) is the step up if a taller part
    is ever added. Takachi HY (anodized heat-sink sides, flanged 3 mm panels: hy_catalog, 2026-07-29)
    fails rule 1 below as bought; Fischer's SGP side profiles with guide slots stop at 250.6 mm wide
    (Fischer's catalog page, read 2026-12-21); Metcase and Schroff were seen only in search extracts
    (UNVERIFIED) and not chosen.
- **The front panel in the case:** §6's 2.4 mm circuit board takes the stock front panel's place
  (309.5 × 53 mm), screwed to the panel support frames through 3.5 mm sleeves as the stock panel is.
  Every connector body must pass the 302 × 32.6 ± 0.3 mm opening. Its center is the case's, 29.5 mm
  above the bottom cover's inside, so at its smallest it runs from 13.35 to 45.65 mm (ARITH).
  The tallest body is the XLR receptacle's, which stands on the board: its axis is 12.5 mm above the
  board's face and its top 25 mm above it; the 3.6 mm in the same view is the length of its pins under
  the board (Neutrik drawing ST-NC3FAAH2 index B, 17.11.08, read again 2026-12-23; an earlier text took
  the pins' length for the axis's height, hardware review 4's B-1). **So the board stands on 17 mm
  standoffs** [call], a stock length: its face at 18.55 mm (1.55 mm board), the XLRs from 18.55 to
  43.55 mm, **2.1 mm clear above**; the board's underside 3.65 mm and the XLR's pins 1.6 mm above the
  opening's lower edge (ARITH). One length longer (18 mm) leaves 1.1 mm above, one shorter (16 mm)
  0.6 mm under the pins. §6 gives every connector's height, from `hardware/gen/case_fit.py`;
  `tests/test_case.py` holds each to its drawing. The bulk capacitors, the tallest other part (16 mm),
  end 24 mm under the top cover (ARITH). The board, 258 mm, sits centered in the 302 mm, 22 mm to spare
  at each end (ARITH). If 2.1 mm proves tight, AUPE88-36-16 has the same plan and an opening of 54.6 mm
  (the H88 panel, sheet 5 of AUPE88-36-20); its own drawing was not read.
- **The front datum:** sheet 2's section A-A draws the 146 mm between the outer faces of the two panel
  support frames' arms, 7 mm inside the case's outer faces, not between the panels (measured on the
  drawing's own lines, 1:5: 6.99 and 153.04 mm of the 160; read 2026-12-23). The panel stands 3.5 mm off
  those arms on its sleeves, so its rear face, the board's front edge, is **3.5 mm behind the case's
  outer front face**, and our 2.4 mm panel's front is 1.1 mm inside it (ARITH). Measured from the case's
  outer front, the standoff holes are therefore 3.5 mm deeper than their places on the board.
  **Confirm on the received case before the panel is cut or the cover drilled** (XH-084): this datum,
  the 13.2 to 45.8 mm opening and its center, and the 59 mm inside height.
- **How the board is held [call]:** no rails: the AUPE has no PCB slot, so the board stands on four
  17 mm standoffs from the bottom cover and its front edge on the panel, through the connectors' nuts
  and screws. H301, the case stud (142.85, 79), is the one metal standoff and the one plated hole: the
  star point's bond to the case (design §11, rule 2), Würth 970170321 (WA-SSTII, zinc-plated steel, M3
  inside both ends, 5.5 mm across flats). **Its screw has a head of 6 mm or less and no washer**
  (hardware review 4's m-1): analog rails run near its pad. H1 (5, 104), H2 (219.5, 110.5) and H3 (253.5,
  83.5) are unplated M3 holes on Würth 970170365 (WA-SPAII, polyamide, M3 inside both ends, 6 mm across
  flats; both data sheets read 2026-12-23), each with no copper within 3.2 mm of its center on
  the outer layers (`gen_pcb.MOUNTS`; `tests/test_layout.py::test_mounting_holes_fit_the_case`). All
  four stand inside the bottom cover's usable 313 × 113 mm (ARITH, the board centered and its front
  edge at the panel: 82.5 to 114 mm behind the outer front, the clear depth 23.5 to 136.5). The bottom
  cover is drilled for them (XH-084).
- **The side edges:** centered in the 353 mm, the board's side edges stand 47.5 mm from the side
  frames and 27.5 mm from the corner blocks (ARITH), and nothing of the case runs along them, so they
  need no part-free strip: the parts Task 15g measured nearest them (J701's courtyard 2.0 mm from the
  left edge; J101 1.55 mm, TP104 1.75 mm, U504 2.14 mm from the right) stay where they are, measured
  again on Task 15h's board in its report.
- **The rear:** the board's rear edge stands 38 mm in front of the rear panel (146 + 2 × 3.5 - 115,
  ARITH, the front datum above), so
  the USB-C port and the status light reach the rear panel by a short cable and a light pipe
  (XH-081, XH-084).
- **Quiet, by construction [call, each checked]:**
  1. Every panel meets the body all round. Anodizing insulates, so the contact faces are bare or
     chromate-treated, or a conductive gasket is fitted; screws at about 25 mm pitch along the panel's
     edge (Sync's figure for its panels, 2026-12-20). **In the AUPE:** the
     frames' and corner blocks' inside faces are unfinished and the panels' and covers' inside faces
     conductive, with conductive-fiber gaskets between them (the drawing's parts list). The frames are
     tapped for extra M2.5 screws at about 24 mm pitch (286 mm between the stock holes, in twelve steps
     of 23.8 mm, ARITH), each with a 3.5 mm metal sleeve (XH-084). The panel's 53 mm ends have no frame
     to tap: they keep the corner screws, 45.5 mm apart (a deviation from the 25 mm call, checked by
     test 4's bond measurement, XH-085).
  2. The board's ground meets the case at exactly one point, the star point (design §11), through
     H301's metal standoff and the case stud's internal side.
  3. Openings are the connectors and small fiber holes only. No vents (fanless, design §10).
  4. **An assembly test** measures the panel-to-body bond (below about 10 mΩ [call]) and AGND-to-case
     isolation with the star strap lifted (open circuit), so a cut bond or a stray contact cannot pass
     unseen (XH-071).
- **The rear panel** is the stock aluminum panel: the case stud (open by default), the status light
  (rear, switchable off, design §10) and the covered USB-C port for firmware.

## 6. The front panel: a circuit board

- **What it is:** a 2.4 mm FR4 board [call; Sync's figure, which also fits ST fiber nuts' 2.8 mm wall
  limit], made by the same process as the hub's boards but **in an order of its own, later** (the PI,
  2026-12-23: "Boards first (Recommended)"). The boards do not wait for it. Nothing on them depends on the panel's cut-outs: the booth's
  sockets hang on a harness, and the other connectors' places are fixed by the board. **The panel is ordered when** its connectors are in hand and
  measured, the case has been received and checked (XH-084), and the panel is generated and its script test passes (XH-072). Until then
  the boards are brought up on the bench without a case (`docs/bring-up.md`).
- **Inside face:** solid copper, bonded to the case all round through plated, mask-free edge lands
  under the panel screws, with washers or plated lands under each screw (FR4 creeps under constant
  clamp load). Its outline is the AUPE's stock panel's, 309.5 × 53 mm, screwed at about 24 mm pitch
  to the panel support frames (§5).
- **Every connector shell sits in a copper-free ring** on both faces: the five BNCs, the two XLRs, the
  booth's two sockets, the ambient sensor's RJ45 and the four fiber ports. So no shell touches the panel's copper, and
  each shell's ground reaches the board only through the connector's own pins, as the schematic draws
  it. **This settles XH-040.**
- **Cut-outs** (Task 15f; each from its maker's drawing, the panel 2.4 mm against each one's limit):

  | Connector | Board position | Panel cut-out | Panel limit | Source |
  |---|---|---|---|---|
  | BNC J801-J805, Amphenol B6252HB | body's front face at the board's edge (y = 0) | Ø12.83 mm with a flat at 11.7 mm; 1/2-28 UNEF, 8.7 mm of thread | 3.2 mm max | Amphenol drawing B6252HB-NPP3G-75T, issue A, 10-11-01 (the 75 Ω part on the same HB body; the 50 Ω part's own drawing was not obtained, so its fit is UNVERIFIED, XH-031). Amphenol's catalog page (Farnell 2006) gives the same body but a 11.95 mm flat and a 5 mm limit; the panel takes the drawing's 11.7 mm and 3.2 mm. |
  | XLR J701-J702, Neutrik NC3FAAH2 | panel's rear face 12.7 mm forward of pin 1 (y = 0) | Ø22 mm, with a notch 12 mm wide above it for the PUSH tab (below), and two Ø3.2 mm screw holes at 19.8 mm | per Neutrik's data sheet | Neutrik NC3FAAH2 data sheet (read 2026-12-20) |
  | Button, Tensility 54-00296 (M8, 3 sockets) | on the panel itself, its cups on the harness to J901, the board's JST GH header (`docs/hardware/parts.md`, "One header feeds both") | Ø8.1 mm with two flats 7.2 mm apart (+0.1) | 4 mm max | Tensility drawing 54-00296 rev A, read 2026-12-23: 1000 mating cycles, IP67, rear nut 10 mm |
  | Lever, Hirose HR30-8R-12S(31) (12 sockets) | on the panel itself, on the same harness. Both sockets stand in a room 28 mm wide and 13 mm deep behind the panel that no board part enters (`gen_pcb.BOOTH_ROOM`, `BOOTH_DEPTH`) | Ø11.05 mm, 9.25 mm between flats, a key slot 1.35 mm wide to 5.45 mm above the center (+0.05) | 0.7 to 3 mm | Hirose HR30 catalog (2004-06), p.4 and p.9, read 2026-12-23: 1000 cycles, IP67, rear nut 13 mm |
  | RJ45 J1001, Amphenol RJHSE5380 | body 19.6 mm wide (176.5 to 196.1 mm on the board), its courtyard 0.5 mm proud of the edge, into the panel | body-sized rectangle, from Amphenol's drawing | UNVERIFIED | Amphenol's drawing refused every fetch (XH-039); the footprint's courtyard (Task 15g, hardware review 3's M-15) |
  | Versatile Link U401-U402, Broadcom AFBR-2624Z, AFBR-1624Z | ports 12.2 mm wide each (198.1 to 210.3 and 212.3 to 224.5 mm), 5.7 mm proud of the edge | the port's outline: 10.2 mm wide and 2.0 more at the latch side, 7.6 high (as the drawing prints them) | UNVERIFIED | AV02-4369EN p.3, read 2026-12-23 |
  | ST U503-U504, Broadcom HFBR ST | ports 13.7 mm wide each (226.5 to 240.2 and 242.2 to 255.9 mm), the threaded barrel through the panel | the clearance of its 3/8-32 UNEF-2A barrel, 5.1 mm of thread | 2.8 mm (the ST nut's wall limit, §6's call) | AV02-0176EN p.10, read 2026-12-23; the nut not read |

- **Heights** (`python3 hardware/gen/case_fit.py`, mm above the bottom cover's inside, on 17 mm
  standoffs, ARITH; to be confirmed on the received case with the front datum, §5). The panel's
  cut-outs are centered on these axes:

  | Connector | Axis | Body, bottom to top | Cut-out | Drawing |
  |---|---|---|---|---|
  | NC3FAAH2 | 31.05 | 18.55 to 43.55 | Ø22 with the PUSH tab's notch, two Ø3.2 at ±9.9 mm | Neutrik ST-NC3FAAH2 index B, 17.11.08 |
  | B6252HB-NPP3G-50 | 26.73 | 18.55 to 34.15 | Ø12.83, flat 11.7 | Amphenol RF 31-5431 rev L, 2012-10-02, the drawn equivalent (XH-031) |
  | RJHSE5380 | 25.28 | 18.55 to 34.05 | body-sized (XH-039) | KiCad's STEP model: 13.46 body, its springs to 15.5; no drawing read, UNVERIFIED |
  | AFBR-2624Z | 22.75 | 18.55 to 26.15 | the port's outline | Broadcom AV02-4369EN p.3 |
  | AFBR-1624Z | 22.75 | 18.55 to 26.15 | the port's outline | Broadcom AV02-4369EN p.3 |
  | HFBR-1414TZ | 23.65 | 18.55 to 28.75 | 3/8-32 UNEF barrel | Broadcom AV02-0176EN p.10 |

  **The booth's two sockets** are on the panel, not the board, staggered so that both fit the room [call]. From the board's left edge (x) and above the cover's inside (axis):
  the lever's at x = 154.9 mm, axis 28.0 mm; the button's at x = 167.9 mm, axis 39.0 mm. That is 17 mm between centers. All ARITH:
  - behind the panel, over the nuts' corners, they take x = 147.4 to 173.7 mm of the room's 146.5 to 174.5, and 7.6 mm of its 13 mm depth;
  - the lever's nut stands 1.9 mm above the board's face (18.55 mm); the button's ends 1.0 mm under the opening's upper edge (45.8 mm);
  - in front, the two plugs (Ø15.5 and Ø14.0 mm) leave 2.3 mm between them, and each is reached from its free side. Try both plugs, with a BNC beside them, on a printed panel
    before the real one is ordered.
  **The XLRs' PUSH tabs** (hardware review 5's I-3; Neutrik's drawing gives no dimension, so scaled from
  its own 19.5 mm, UNVERIFIED on a part): each stands in front of the panel, 6.8 mm before its rear face,
  10.0 mm wide, its top 16.6 mm above the axis, where the Ø22 hole reaches 11 mm. The five BNCs' barrels,
  20.9 mm long, are in their holes before the tabs reach the panel, so the panel can only go on
  straight. **Requirement for the panel's drawing: above each XLR hole, joined to it, a notch 12 mm wide,
  its top 17.5 mm above the axis** (`case_fit.py`; `tests/test_case.py`): 1.0 mm clear each side of the
  tab and 0.9 mm over it, 7.4 mm of panel left above, 2.3 mm to the XLR's screw hole (ARITH). The
  copper-free ring follows the notch's edge. **And the tab meets the case's own frame:** as the board goes
  in from behind, let down until the XLR's pins touch the opening's lower edge, the tab is still 0.4 mm too high for
  the opening at its smallest (ARITH), so the board goes in with its rear lifted (a tilt
  of about 1.5 degrees, 3 mm at the rear edge), top cover off, before the panel; or the upper support
  frame goes on after it. Try both on the received case and a real XLR before the panel is cut (XH-084).

  Hardware review 2's N-4 asked for a locking, high-cycle face connector: the board's JST GH
  header, which stood 1.25 mm behind the edge, could not serve through a 2.4 mm panel. One 9-position Switchcraft EN3 did until 2026-12-23; the PI then
  chose two sockets, so that the two inputs unplug apart and water in a plug cannot join their wires. A harness made to the old 8-pin
  header must not be used.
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
- **A fuse and a resistor in each bay's + lead [call]** (hardware review 4's I-3), both at the plate, so
  the whole lead is behind them, and the resistor in a heat-shrink sleeve:

  | Part | Chosen | Figures (read 2026-12-23) |
  |---|---|---|
  | Fuse | Littelfuse 0287003.PXCN, ATOF blade, 3 A | 32 V DC, 1000 A; cold 31.1 mΩ, melting I²t 7.4 A²s, both typical (ATOF data sheet, revised 2024-09-27) |
  | Holder | Littelfuse 0FHA0001SXJ, in-line, ATO blades | 20 A, 32 V DC, 16 AWG leads, 4 in (FHA series sheet) |
  | Resistor | Vishay AC03000003907JAC00, 0.39 Ω ± 5 %, axial cemented wirewound | 3 W at 40 °C, 2.5 W at 70 °C; single pulse about 15 J per ohm at 0.39 Ω, 6 J (read off the AC03 curve); non-flammable cement (document 28730, 27-Aug-10, a distributor's copy: the maker's page refused every fetch, so a newer issue is UNVERIFIED) |

  - **Why:** the first pack into an empty hub charges C105 and C106, 940 µF, through the body diode of
    Q101 or Q102 (IRLML0030, 21 A pulsed at the most, PD-96278B). With 0.25 Ω in the loop that is about
    30 A (ARITH). Nothing but the pack's own protection stood behind a shorted board or a pinched lead.
  - **Peak:** a full pack, 8.4 V, less 0.6 V of diode, over the resistor at −5 % and the fuse alone,
    0.402 Ω: **19.4 A, under 21 A even with a pack and wires of no resistance**; 13 A with 0.2 Ω more
    (ARITH). 0.33 Ω would leave 22.6 A in the first case.
  - **The pulse:** at most ½ × 940 µF × 8.4² = 33 mJ in the resistor, 0.6 % of its 6 J, and 0.08 A²s in the
    fuse, 1.1 % of its 7.4 (ARITH).
  - **A dead short:** 8.4 V / 0.62 Ω = 13.5 A, 4.5 times the fuse's rating: it opens within 0.5 s (its
    350 % row, 0.08 to 0.5 s). At its typical 7.4 A²s the resistor takes 2.9 J; at the slowest, up to
    36 J, over its pulse curve: replace the resistor whenever the fuse has blown.
  - **Steady loss:** 0.42 Ω nominal. At the typical 2 W from 7.2 V, 0.28 A: 0.12 V and 0.03 W. At every part's maximum at once,
    5.96 W, 0.89 A from a 7.2 V pack: 0.37 V, 0.33 W, 5 % (ARITH). **Run time** falls by about 2 % at the
    typical load, under half an hour of design §9's 20.
  - **The lowest battery:** at 5.96 W and a 6.60 V pack the bus stands at 5.94 V and the buck's enable at
    1.009 V against its 0.930 V maximum turn-off (simulated, `hardware/spice/benches/swap_*.cir`), 8 % to
    spare since Task 15j's divider. That load is far above the typical, where the bus stands about 0.2 V
    under the pack. When the hub stops and what starts it again: `docs/hardware/parts.md`, "The rails".
  - **The warnings:** the board reads each bay behind the resistor, so the supplying pack reads low by
    0.12 V at the typical load and 0.37 V at the greatest. "Low" (7.00 V) and "critical" (6.60 V) come
    that much early, never late, and a pack's reading rises when the other takes over. Both are
    placeholders (XH-010); test P2 sets them with this cable in place.
  - The fuse is replaced without tools, so each holder is outside the case, under its plate.
- **The plates and the cable** are bought parts chosen in the plan (XH-073); their pinout is checked
  against J101 before wiring.

## 8. What other repositories must do

- **wl-xeyes, the eye box:** adopt the same family, Takachi AUPE, at the hub's width (W 360) with
  its own height and depth, so both share one bracket and one fixing pattern: the hub stands on four
  insulating standoffs (§4) from its bottom cover's M4 foot holes, 301.4 × 101.4 mm on the D 160 case
  (AUPE66-36-16, sheet 7), to the same pattern drilled in the eye box's top cover (usable 313 mm wide
  and, at D 160 or more, at least 113 mm deep). Keep its DC feed-through at the end the hub does not
  sit over (XH-074, an ask; its enclosure was left to its builder, eye-box design §16).
- **wl-sync:** nothing; its circuit-board panels are its own (approved 2026-12-20).

## 9. Left to the builder

The bracket's drawing once the booth frame is known; the case's drilling and tapping (XH-084); the plates' part numbers. The family
and its size are chosen (§5, Task 15h).

## 10. Backlog

XH-070 (the photodiode cable simulation), XH-071 (the assembly bond and isolation test), XH-072 (the
panel generator and its checks), XH-073 (the battery plates and cable), XH-074 (the ask to wl-xeyes),
XH-084 (the case's drawing for the hub), XH-085 (the case's figures to check on the first one).
XH-040 closes when the panel is built; XH-005 is replaced by §4 and §5.
