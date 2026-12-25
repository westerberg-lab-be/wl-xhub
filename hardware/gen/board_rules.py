"""The four boards' design rules, in the two files KiCad reads them from: the net classes and the
board-level minimums in `<board>.kicad_pro`, and the rules KiCad's net classes cannot state (minimum
widths, the edge, via-to-pad) in `<board>.kicad_dru`. gen_hub.py writes both beside each board, so
`gen_hub.py --check` holds them as it holds the schematics; route_pcb.py routes with them and
tests/test_layout.py runs DRC with them.

The numbers are the builder's, inside the fabricator's published minimums. The hub is six layers
(Task 15c, the PI's ruling of 2026-12-19); its figures were read from PCBWay's own pages on
2026-12-20 (https://www.pcbway.com/capabilities.html, "PCB Capabilities" and "Advanced PCB
Capabilities", the normal-process column):
- track and space: outer layers on 18 um base copper 4/5 mil (0.10/0.127 mm), inner layers on 35 um
  4/5 mil; and "Min Trace 0.1mm/4mil", "Min Spacing 0.1mm";
- drill: 0.15 mm least, "smaller than 0.2mm will be subject to extra charges";
- annular ring: "Min Width of Annular Ring 0.15mm(6mil)" (the advanced table's outer weld ring for a
  via hole on 18 um copper is 5 mil; the larger is kept);
- hole to hole: "via (<=0.45mm) >=11MIL", a component hole >=16 mil;
- an inner layer's copper to a hole ("isolation ring"), six layers: >=8 mil (0.203 mm);
- copper to the board edge (CNC milling): 0.25 mm.
The small boards keep Task 15's figures: PCBWay's four-layer 0.09 mm and drill 0.15 mm, copper
0.3 mm from the edge, from wl-touchtrain's hardware/carrier/floorplan.md, read 2026-12-07, not
re-read (they are not re-laid out). The lab's boards use 0.2 mm track and 0.2 mm clearance as their
default (wl-sync's breakout); these take 0.15 mm clearance everywhere, for the 0.4 mm pitch of the
MCU's QFN-60, whose pads leave 0.2 mm between them, and the hub 0.15 mm track for the same reason
(TRACK).

KiCad 10.0.5's DRC report has no line saying which rule file it read. The first rule below names the
file and raises one warning on the board's mounting hole, so a report that lacks the line
"Rule: <file> in force" was made without this file (tests/test_layout.py, test_drc_is_clean).
"""

from __future__ import annotations

import json

CLEARANCE = 0.15
# The Default class's track: the lab's 0.2 mm on the small boards; 0.15 on the hub, whose QFN-60 and
# LQFP-64 pads a 0.2 mm track on the router's 0.1 mm grid could not leave (Task 15's first route).
TRACK = {"hub": 0.15, "amb": 0.2, "air": 0.2, "standin": 0.2}
TRACK_MIN = 0.15
VIA = 0.6
VIA_DRILL = 0.3
# The hub's small via (Task 15c), beside fine-pitch pins and inside the MCU's pin ring: a 0.2 mm
# drill (PCBWay's least without a surcharge, above) and its 0.15 mm ring.
SMALL_VIA = (0.5, 0.2)
# Drill to drill, edge to edge, and the least annular ring, by board: the hub's are PCBWay's six-layer
# figures (above, rounded up); the small boards keep Task 15's.
HOLE_TO_HOLE = {"hub": 0.3, "amb": 0.25, "air": 0.25, "standin": 0.25}
ANNULAR = {"hub": 0.15, "amb": 0.1, "air": 0.1, "standin": 0.1}
# The least drilled hole: the parts' own thermal vias are 0.2 mm (the buck-boost's footprint);
# PCBWay drills 0.15 mm (above). The router's vias stay VIA_DRILL, but for the hub's signals:
# its signal classes route with the small via (Task 15c: the router found no room for a 0.6 mm via
# beside the RP2354A's 0.4 mm pitch pins), its supply and ground classes with the full one.
SIGNAL_VIA = {"hub": SMALL_VIA}
FULL_VIA_CLASSES = ("POWER", "RAIL", "ASUPPLY", "GROUND")
HOLE_MIN = 0.2
EDGE = 0.5  # copper to the board edge; PCBWay asks 0.3 (above)

# Net classes: name -> (track width, clearance, nets). Every other net is Default. Clearance is
# 0.15 mm in every class: the regulators' MSOP pads stand 0.15 mm apart (TPS7A49), and a wider
# class clearance fails DRC on the part's own pins. The hub's rails are 0.25 mm, to reach the
# MCU's 0.4 mm pitch without necking; a rail there carries well under an ampere.
CLASSES = {
    "hub": {
        "POWER": (0.5, 0.15, ["VBUS", "BAY_A", "BAY_B", "+5V0", "+14V", "-14V", "P5V0_SW", "P14_LP",
                             "P14_LN"]),
        # P14_VIN is the TPS65131's own supply, fed from +5V0 through R109's 100 ohms (Task 15b): at
        # 10 mA it would drop 1 V there, so it carries milliamperes, and a rail's width is its pins'.
        "RAIL": (0.25, 0.15, ["+3V3", "+1V1", "MCU_VREG_LX", "EDGE1_A", "EDGE1_K", "EDGE2_A", "EDGE2_K",
                             "AMB_5V", "LINK_VCCR", "LINK_VCCT", "P14_VIN"]),
        # The analog supplies (Task 15b): a rail's width, a class of their own so the analog area's
        # rule (below) can let them in and keep every digital rail out.
        "ASUPPLY": (0.25, 0.15, ["+12V_A", "-12V_A", "+5V_A", "+12V_PH", "MIC1_PH", "MIC2_PH",
                                "BOOTH_VIN", "BOOTH_5V"]),
        # The analog signals: the mics', the photodiodes', the joystick's, the lever's and Tilt's
        # chains from their connectors to the ADC's inputs, and the ADC's own reference and
        # regulator pins. At the Default width; tests/test_layout.py holds this list to the board's
        # nets of those names (ANALOG_SIGNAL_PATTERN there).
        "ANALOG": (TRACK["hub"], 0.15, [
            "ADC_JOYX", "ADC_JOYY", "ADC_LEVER", "ADC_MIC1", "ADC_MIC2", "ADC_PD1", "ADC_PD2", "ADC_REFCAP",
            "ADC_REFIO", "ADC_REGCAP1", "ADC_REGCAP2", "ADC_TILT", "JOYX_BUF_IN", "JOYX_IN", "JOYY_BUF_IN",
            "JOYY_IN", "LEVER_BUF_IN", "LEVER_POS",
            # the lever's windows (sheet "booth"): dividers and comparator inputs on AGND
            "BOOTH_5V_SENSE", "BOOTH_FB", "BOOTH_NR", "BOOTH_VIN_LOW", "LEVER_LEVEL", "LEVER_V93", "LEVER_V50",
            "LEVER_V07", "SUPPLY_VMAX", "SUPPLY_VMIN",
            *(f"MIC{i}_{s}" for i in (1, 2) for s in ("CG", "COLD", "COLD_C", "COLD_FEED", "HOT", "HOT_C",
                                                       "HOT_FEED", "INM", "INP", "PRE", "RF", "RG1", "RG2", "SKN",
                                                       "SKP", "TB")),
            *(f"PD{i}_{s}" for i in (1, 2) for s in ("IN", "SJ", "SKN", "SKP", "TIA")),
            "TILT_BUF", "TILT_BUF_IN", "TILT_IN"]),
        "GROUND": (0.4, 0.15, ["GND", "AGND", "CASE"]),
        # The USB pair (Task 15c, XH-053), drawn by gen_pcb.py's generator on F.Cu over In1.Cu's
        # ground: 0.18 mm lines 0.22 mm apart, about 90 ohm differential on PCBWay's six-layer
        # build (ARITH, tools/stackup_impedance.py; docs/hardware/parts.md).
        "USB": (0.18, 0.15, ["MCU_USB_DP", "MCU_USB_DM", "USB_DP", "USB_DM"]),
        # The ADC's digital lines (Task 15c, XH-052): they cross the ground split only beside the
        # star point (SPLIT_AREAS below). At the Default width.
        "ADCDIG": (TRACK["hub"], 0.15, ["CONVST", "ADC_CONVST", "ADC_RESET", "ADC_CS", "ADC_SCLK", "ADC_SCLK_A", "ADC_BUSY",
                                       "ADC_FRSTDATA", "ADC_DOUTA", "ADC_DOUTB"]),
        # The phantom feeds' current senses (Task 15e, review I-4): each INA181 stands at its jack on
        # the analog side, and its slow DC output runs to the MCU, crossing the split at the star
        # point. Not ANALOG (whose class keeps off the split's gap), but let into the analog area.
        "SENSE": (TRACK["hub"], 0.15, ["MIC1_PHI_OUT", "MIC2_PHI_OUT", "BOOTH_FAULT_N"]),
    },
    "amb": {
        "RAIL": (0.3, 0.15, ["SENS_5V", "+3V3"]),
        "GROUND": (0.4, 0.15, ["GND"]),
    },
    "air": {
        "GROUND": (0.2, 0.15, ["GND"]),  # the sensor's 0.25 mm pins, and as little copper to it as can be
    },
    "standin": {
        "RAIL": (0.3, 0.15, ["VBUS", "+3V3", "SI_VCCT", "SI_VCCR"]),
        "GROUND": (0.4, 0.15, ["GND"]),
    },
}


# The analog area (Task 15b): a rule area gen_pcb.py draws round the hub's analog front ends, named
# so, which no digital net's track or via may enter. Only the analog classes (and the phantom senses'
# outputs, SENSE) and the two grounds of the analog side may: AGND, and CASE, whose bond NT302 sits
# beside the star point.
ANALOG_AREA = "ANALOG"


def net_class(board: str, net: str) -> str | None:
    """The class `net` is in on `board`, or None for Default."""
    for name, (_, _, nets) in CLASSES[board].items():
        if net in nets:
            return name
    return None
ANALOG_AREA_NETS = {"hub": (("ANALOG", "ASUPPLY", "SENSE"), ("AGND", "CASE"))}
# The split's gap away from the star point (gen_pcb.py draws it, one keep-out on each side of the
# corridor, tracks and vias not allowed): no track or via of any net enters it, so every signal and supply that crosses the split
# crosses it within gen_pcb.CORRIDOR (CORRIDOR_REAR to the rear) of NT301 (Task 15c, XH-052, for the ADC's lines and +3V3; Task
# 15e, review I-5, for every net). The strip is the gap itself: any track from one side to the other
# must pass through it, and the booth header's pins either side of it keep their ways out.
SPLIT_AREAS = ("SPLIT_FRONT", "SPLIT_REAR")
# The split's gap itself, its whole length (gen_pcb.py draws it): no track or via of the ANALOG class
# enters it, so every analog trace keeps In1.Cu's AGND under it (Task 15d; the analog-reference check
# in tests/test_layout.py).
ANALOG_SPLIT = "SPLIT_ANALOG"
# The photodiode TIA's guards (Task 15e, review I-3): round each channel's summing junction,
# gen_pcb.py draws an AGND fill on F.Cu and a rule area of the same outline, named here, which no
# track or via enters but the channel's own nets' and AGND's.
# The switchers' F.Cu fills (gen_pcb.switcher_fills) each lie under a rule area of the same outline
# named FILL_<net>, which no other net's track or via may enter (Task 15e: the second router trial
# ran U103's enable across the switching node's fill, which then reached neither its pin nor L101).
FILL_NETS = {"hub": ("P5V0_SW", "VBUS", "+5V0", "GND", "P14_LP", "+14V", "P14_LN", "-14V")}


def fill_area(net: str) -> str:
    return "FILL_" + net.replace("+", "P").replace("-", "N")


# The case stud's room (hardware review 4, m-1): gen_pcb.py draws a rule area round H301 on the outer
# layers, STUD_KEEP from its center, which no net's track or via but CASE's enters: a washer or a
# screw's head wider than the 6.4 mm pad then meets CASE's copper or none (+12V_A and -12V_A ran
# 3.44 to 3.56 mm from the center, under a standard M3 washer's 3.5 mm radius).
CASE_STUD = "CASE_STUD"
STUD_KEEP = 4.5
GUARDS = {"PD1": ("PD1_GUARD", ("PD1_SJ", "PD1_TIA", "PD1_IN", "AGND")),
          "PD2": ("PD2_GUARD", ("PD2_SJ", "PD2_TIA", "PD2_IN", "AGND"))}
# Layers the analog classes keep off (Task 15c): In2.Cu lies 0.175 mm from In3.Cu's supply fills and
# 0.43 mm from In1.Cu's ground (gen_pcb.HUB_STACKUP), so a trace there takes its return in the
# supply; the analog signals run on F.Cu and B.Cu, each 0.12 mm from a ground plane.
OUTER_ONLY = {"hub": ("ANALOG", "ASUPPLY", "SENSE")}


# The parts whose power pins a fill on F.Cu reaches by spokes (gen_pcb.switcher_fills: the switchers
# and the MCU's fingers), and the
# spoke: as wide as their narrowest pin, and one is enough (each pin's tip is its only side open).
SPOKED = {"hub": (("U103", "U104", "U201"), 0.2)}
# The parts those fills join solid (gen_pcb.switcher_fills): inductors, diodes, capacitors.
SOLID = {"hub": ("L101", "L102", "L103", "D101", "D102", "C107", "C108", "C121",
                 # the buck's output and the boost/inverter's input and -14 V capacitors (Task 15e)
                 "C110", "C111", "C148", "C114", "C115", "C125", "C126")}


def _spokes(board: str) -> str:
    if board not in SPOKED:
        return ""
    refs, width = SPOKED[board]
    cond = " || ".join(f"A.Reference == '{r}'" for r in refs)
    solid = " || ".join(f"A.Reference == '{r}'" for r in SOLID[board])
    return f"""# The switchers' pins join their F.Cu fills by thermal-relief spokes no wider than the pins (Task 15b).
(rule "switcher pins by spokes"
  (condition "A.Type == 'Pad' && ({cond}) && B.Layer == 'F.Cu'")
  (constraint zone_connection thermal_reliefs)
  (constraint thermal_spoke_width (opt {width}mm))
  (constraint thermal_relief_gap (opt 0.2mm))
  (constraint min_resolved_spokes 1))

# The inductors', diodes' and capacitors' pads join those fills solid.
(rule "switcher parts solid"
  (condition "A.Type == 'Pad' && ({solid}) && B.Layer == 'F.Cu'")
  (constraint zone_connection solid))

"""


def _analog_area(board: str) -> str:
    if board not in ANALOG_AREA_NETS:
        return ""
    classes, nets = ANALOG_AREA_NETS[board]
    allowed = " || ".join([*(f"A.NetClass == '{c}'" for c in classes), *(f"A.NetName == '{n}'" for n in nets)])
    return f"""# No digital net's copper in the analog area (gen_pcb.py's rule area '{ANALOG_AREA}'; Task 15b).
(rule "no digital copper in the analog area"
  (condition "A.intersectsArea('{ANALOG_AREA}') && !({allowed})")
  (constraint disallow track via))

"""


CANARY_REF = {"hub": "H301", "amb": "U103", "air": "U101", "standin": "U101"}


def _six_layers(board: str) -> str:
    if board not in OUTER_ONLY:
        return ""
    cond = " || ".join(f"A.NetClass == '{c}'" for c in OUTER_ONLY[board])
    return f"""# The analog classes on the outer layers only (Task 15c): In2.Cu takes its return in In3.Cu's supply.
(rule "analog off In2.Cu"
  (layer "In2.Cu")
  (condition "{cond}")
  (constraint disallow track))

# No analog signal over the split, the corridor included (Task 15d).
(rule "analog off the split"
  (condition "A.NetClass == 'ANALOG' && A.intersectsArea('{ANALOG_SPLIT}')")
  (constraint disallow track via))

""" + "".join(f"""# Only its own channel's nets and AGND inside a TIA's guard (Task 15e, review I-3).
(rule "{area} only its own nets"
  (condition "A.intersectsArea('{area}') && {' && '.join(f"A.NetName != '{n}'" for n in nets)}")
  (constraint disallow track via))

""" for area, nets in GUARDS.values()) + "".join(f"""# No other net's copper in the switchers' {net} fills (Task 15e).
(rule "{fill_area(net)} only its own net"
  (condition "A.intersectsArea('{fill_area(net)}') && A.NetName != '{net}'")
  (constraint disallow track via))

""" for net in FILL_NETS.get(board, ())) + f"""# Only CASE's copper round the case stud (hardware review 4, m-1).
(rule "{CASE_STUD} only its own net"
  (condition "A.intersectsArea('{CASE_STUD}') && A.NetName != 'CASE'")
  (constraint disallow track via))

"""


# Spacing between tracks of nets that must not run close (Task 15g, hardware review 3): rule name ->
# (the nets on one side, the nets on the other, the least spacing in mm). Tracks and vias only: the parts' own
# pads stand as their makers drew them (the TPS7A49's input and output pins are 0.15 mm apart).
SPACING = {"hub": {
    # M-4: the switchers' raw +-14 V beside the analog rails and the ADC's conversion start (not CASE:
    # with it, Task 15g's first two trials left CASE's way from H301 to NT302 closed; XH-059 moves
    # the case bond to the panel)
    "raw rails apart": (("+14V", "-14V"), ("+5V_A", "+12V_A", "-12V_A", "+12V_PH", "CONVST", "ADC_CONVST"), 0.5),
    # M-9: each photodiode TIA's output beside the other channel's nets and the lever's (its own
    # channel's filter stands against it by design)
    "PD1 TIA apart": (("PD1_TIA",), (*(n for n in CLASSES["hub"]["ANALOG"][2] if n.startswith("PD2_")),
                                    "LEVER_POS", "LEVER_BUF_IN", "ADC_LEVER", "ADC_PD2"), 0.5),
    "PD2 TIA apart": (("PD2_TIA",), (*(n for n in CLASSES["hub"]["ANALOG"][2] if n.startswith("PD1_")),
                                    "LEVER_POS", "LEVER_BUF_IN", "ADC_LEVER", "ADC_PD1"), 0.5),
    # M-8: each mic channel's nets beside the other channel's
    "mic channels apart": (tuple(n for n in CLASSES["hub"]["ANALOG"][2] if n.startswith("MIC1_")),
                           tuple(n for n in CLASSES["hub"]["ANALOG"][2] if n.startswith("MIC2_")), 0.5),
}}


def _spacing(board: str) -> str:
    out = []
    for name, (a, b, mm) in SPACING.get(board, {}).items():
        mine = " || ".join(f"A.NetName == '{n}'" for n in a)
        theirs = " || ".join(f"B.NetName == '{n}'" for n in b)
        out.append(f"""# Task 15g (hardware review 3): {name}, {mm} mm.
(rule "{name}"
  (condition "A.Type == 'Track' && (B.Type == 'Track' || B.Type == 'Via') && ({mine}) && ({theirs})")
  (constraint clearance (min {mm}mm)))

""")
    return "".join(out)

# -- noise beside a sensitive trace (Task 15j, hardware review 5's I-1) -----------------------------
# The one place these limits are stated: `coupling.py` measures the routed board against them
# (tests/test_coupling.py) and `_coupling` below writes the same spacings as DRC rules, which the
# router reads. DRC knows no length, so its rules hold the spacing from the first tenth of a
# millimeter; the check allows the short run a pin's way out needs, and it alone sees two layers with
# no plane between them.
#
# The numbers (CALC, the review's 2D field solution on HUB_STACKUP, 0.15 mm tracks on In2.Cu): the
# coupling capacitance per millimeter of parallel run is 0.030 pF at 0.15 mm of spacing, 0.012 at 0.3 and
# 0.0042 at 0.5 over the planes, and 0.050, 0.031 and 0.020 pF where the split leaves no plane.
# - A comparator input (~6 kohm; the threshold DAC's output is slow, so as high at an edge's speed): review
#   5 found 2.3 mm at 0.15 to 0.2 mm giving a 42 mV kick, and 2.1 mm giving 12 mV, against 9.9 mV of hysteresis
#   and the chip's own 6. With 100 pF at the pin, 0.5 mm of run at the worst 0.05 pF/mm is 0.9 mV.
# - Every other sensitive net is driven or filtered: 1 mm at 0.05 pF/mm puts 0.17 pC on it an edge.
# - The phantom senses are DC lines (100 nF at the MCU), a way for noise into the mics' area more than
#   victims: 2 mm, the length of the MCU's own fan-out beside their pins.
COUPLE_MM = 0.5
NOISY = {"hub": {
    "ADC lines": ("CONVST", "ADC_CONVST", "ADC_SCLK", "ADC_SCLK_A", "ADC_CS", "ADC_DOUTA", "ADC_DOUTB", "ADC_FRSTDATA", "ADC_BUSY", "ADC_RESET"),
    "SPI and I2C": ("EXP_SCLK", "EXP_MOSI", "EXP_MISO", "EXP_CS", "EXP_CONVST", "I2C_SCL", "I2C_SDA"),
    "link data": ("TICK_RX", "LINK_TX"),
    "comparator outputs and LED drives": ("EDGE1_GATE", "EDGE2_GATE", "EDGE1_K", "EDGE2_K", "EDGE1_A", "EDGE2_A"),
    "switch nodes": ("P5V0_SW", "P14_LP", "P14_LN", "MCU_VREG_LX"),
    "raw rails": ("+14V", "-14V", "P14_VIN", "VBUS", "+5V0"),
}}
_MIC_IN = ("CG", "COLD", "COLD_C", "COLD_FEED", "HOT", "HOT_C", "HOT_FEED", "INM", "INP", "PRE", "RF", "RG1", "RG2",
           "SKN", "SKP", "TB")
# group -> (nets, the longest run allowed closer than COUPLE_MM, in mm, summed over each pair of nets)
SENSITIVE = {"hub": {
    "comparator inputs": (("PD1_CMP", "PD2_CMP", "PD1_THR", "PD2_THR"), 0.5),
    "photodiode amplifiers": (tuple(f"PD{i}_{s}" for i in (1, 2) for s in ("IN", "SJ", "TIA", "SKN", "SKP")), 1.0),
    "mic pairs and filters": (tuple(f"MIC{i}_{s}" for i in (1, 2) for s in _MIC_IN), 1.0),
    "phantom sense": (tuple(f"MIC{i}_{s}" for i in (1, 2) for s in ("PHI_OUT", "PH_I")), 2.0),
    "ADC inputs and reference": (("ADC_MIC1", "ADC_MIC2", "ADC_PD1", "ADC_PD2", "ADC_JOYX", "ADC_JOYY", "ADC_LEVER",
                                  "ADC_TILT", "ADC_REFCAP", "ADC_REFIO", "ADC_REGCAP1", "ADC_REGCAP2"), 1.0),
    "sensor inputs": (("TILT_IN", "TILT_BUF_IN", "TILT_BUF", "JOYX_IN", "JOYX_BUF_IN", "JOYY_IN", "JOYY_BUF_IN",
                       "LEVER_POS", "LEVER_BUF_IN"), 1.0),
}}
# A comparator's own output beside its own signal input is its hysteresis (the 2 Mohm joins them): not a
# fault. Beside its threshold input it is the opposite, and counts.
# The senses' MCU halves end at the RP2354A's own 0.4 mm pins, beside its fan-out: no DRC spacing there,
# the check's length limit alone.
COUPLE_NO_DRC = ("MIC1_PH_I", "MIC2_PH_I")
COUPLE_ALLOWED = {("PD1_CMP", "EDGE1_GATE"), ("PD2_CMP", "EDGE2_GATE")}


def noisy_nets(board: str) -> tuple[str, ...]:
    return tuple(n for nets in NOISY.get(board, {}).values() for n in nets)


def _coupling(board: str) -> str:
    """The spacing rules of the table above, a rule a group (COUPLE_NO_DRC's nets apart)."""
    out = []
    for group, (nets, _) in SENSITIVE.get(board, {}).items():
        allowed = {}
        for n in (n for n in nets if n not in COUPLE_NO_DRC):
            allowed.setdefault(tuple(m for m in noisy_nets(board) if (n, m) not in COUPLE_ALLOWED), []).append(n)
        for k, (noisy, mine) in enumerate(allowed.items(), 1):
            a = " || ".join(f"A.NetName == '{n}'" for n in mine)
            b = " || ".join(f"B.NetName == '{n}'" for n in noisy)
            name = f"noise off the {group}" + (f" {k}" if len(allowed) > 1 else "")
            out.append(f"""# Task 15j (hardware review 5, I-1): {name}, {COUPLE_MM} mm (coupling.py holds the lengths).
(rule "{name}"
  (condition "(A.Type == 'Track' || A.Type == 'Via') && (B.Type == 'Track' || B.Type == 'Via') && ({a}) && ({b})")
  (constraint clearance (min {COUPLE_MM}mm)))

""")
    return "".join(out)



def canary_rule(board: str) -> str:
    return f"{board}.kicad_dru in force"


def project_json(board: str) -> str:
    """The .kicad_pro: KiCad fills every setting not named here with its own default."""
    via, drill = SIGNAL_VIA.get(board, (VIA, VIA_DRILL))
    classes = [{"name": "Default", "clearance": CLEARANCE, "track_width": TRACK[board], "via_diameter": via,
                "via_drill": drill, "microvia_diameter": 0.3, "microvia_drill": 0.1,
                "diff_pair_width": TRACK[board], "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25,
                "bus_width": 12, "wire_width": 6, "line_style": 0, "priority": 2147483647,
                "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}]
    patterns = []
    for i, (name, (width, clearance, nets)) in enumerate(sorted(CLASSES[board].items())):
        full = {"via_diameter": VIA, "via_drill": VIA_DRILL} if name in FULL_VIA_CLASSES else {}
        classes.append({**classes[0], "name": name, "clearance": clearance, "track_width": width,
                        "priority": i, **full})
        patterns += [{"netclass": name, "pattern": net} for net in nets]
    project = {
        "board": {
            "design_settings": {
                "defaults": {"copper_line_width": 0.2, "silk_line_width": 0.15, "silk_text_size_h": 1.0,
                             "silk_text_size_v": 1.0, "silk_text_thickness": 0.15},
                "rules": {"min_clearance": CLEARANCE, "min_track_width": TRACK_MIN,
                          "min_copper_edge_clearance": EDGE, "min_via_diameter": 0.45,
                          "min_through_hole_diameter": HOLE_MIN, "min_via_annular_width": ANNULAR[board],
                          "min_hole_clearance": 0.25, "min_hole_to_hole": HOLE_TO_HOLE[board],
                          "min_silk_clearance": 0.0, "min_text_height": 0.8,
                          "min_text_thickness": 0.08},
                "track_widths": [0.0, 0.15, 0.2, 0.3, 0.4, 0.5],
                "via_dimensions": [{"diameter": 0.0, "drill": 0.0}, {"diameter": VIA, "drill": VIA_DRILL}],
            },
        },
        "meta": {"filename": f"{board}.kicad_pro", "version": 3},
        "net_settings": {"classes": classes, "meta": {"version": 4}, "netclass_patterns": patterns},
        "schematic": {},
    }
    return json.dumps(project, indent=2, sort_keys=True) + "\n"


OWN_HOLES = {"hub": ["J202"], "amb": [], "air": [], "standin": []}


def _own_holes(board: str) -> str:
    return "".join(f"""# {ref}'s own pads stand 0.19 mm from its own locating holes (the maker's land pattern, a
# USB-C receptacle); the board's 0.25 mm hole clearance holds everywhere else.
(rule "{ref}'s own holes"
  (condition "A.Reference == '{ref}' && B.Reference == '{ref}'")
  (constraint hole_clearance (min 0.15mm)))
""" for ref in OWN_HOLES[board])


# Where a class may narrow, and to what: a power or rail pin of a fine-pitch part is narrower than
# its class (the TPS62913's 0.2 mm pins, the TPS65131's 0.25 mm, the RP2354A's 0.2 mm at 0.4 mm pitch), and
# a track enters a pad no wider than the pad. Each is the narrowest such pad of that part (Task 15).
NECKS = {
    "hub": {("POWER", "U103"): 0.2, ("POWER", "U104"): 0.25, ("RAIL", "U201"): 0.2,
            # the LDOs' input pins, 0.5 mm wide and 0.14 mm apart (Task 15c, fanout.ldo_inputs)
            **{("POWER", r): 0.35 for r in ("U105", "U106", "U107", "U108")}},
    "amb": {},
    "air": {},
    "standin": {},
}


def _class_widths(board: str) -> str:
    """A rule per power and rail class holding its track width: the router may otherwise neck a rail
    down to the 0.15 mm floor where a part's pads crowd it, and DRC would pass it (Task 15's first
    route). GROUND is left out: its nets reach the planes through short taps from pads narrower
    than 0.4 mm, and its width is the router's aim, not a floor."""
    return "".join(f"""# {name}: no track narrower than the class's {width} mm.
(rule "{name} width"
  (condition "A.Type == 'Track' && A.NetClass == '{name}'")
  (constraint track_width (min {width}mm)))
""" for name, (width, _, _) in CLASSES[board].items() if name != "GROUND") + "".join(
        f"""# {name} at {ref}: the part's own pads are {neck} mm wide, so its tracks narrow to that inside its
# courtyard only.
(rule "{name} neck at {ref}"
  (condition "A.Type == 'Track' && A.NetClass == '{name}' && A.intersectsCourtyard('{ref}')")
  (constraint track_width (min {neck}mm)))
""" for (name, ref), neck in NECKS[board].items())


def dru_text(board: str) -> str:
    canary_ref = CANARY_REF[board]
    return f"""(version 1)
# Generated by hardware/gen/gen_hub.py from hardware/gen/board_rules.py; edit that, never this.

# Names this file in every DRC report made with it: one warning, on {canary_ref}.
(rule "{canary_rule(board)}"
  (severity warning)
  (condition "A.Type == 'Footprint' && A.Reference == '{canary_ref}'")
  (constraint assertion "A.Reference != '{canary_ref}'"))

# The least track anywhere ({TRACK_MIN} mm); a net class's width is what the router draws.
(rule "track floor"
  (condition "A.Type == 'Track'")
  (constraint track_width (min {TRACK_MIN}mm)))

{_own_holes(board)}{_class_widths(board)}{_analog_area(board)}{_six_layers(board)}{_spacing(board)}{_coupling(board)}{_spokes(board)}
# Copper to the board edge.
(rule "edge"
  (constraint edge_clearance (min {EDGE}mm)))
"""
