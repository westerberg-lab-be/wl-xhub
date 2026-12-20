"""The three boards' design rules, in the two files KiCad reads them from: the net classes and the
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
The two small boards keep Task 15's figures: PCBWay's four-layer 0.09 mm and drill 0.15 mm, copper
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
TRACK = {"hub": 0.15, "amb": 0.2, "standin": 0.2}
TRACK_MIN = 0.15
VIA = 0.6
VIA_DRILL = 0.3
# The hub's small via (Task 15c), beside fine-pitch pins and inside the MCU's pin ring: a 0.2 mm
# drill (PCBWay's least without a surcharge, above) and its 0.15 mm ring.
SMALL_VIA = (0.5, 0.2)
# Drill to drill, edge to edge, and the least annular ring, by board: the hub's are PCBWay's six-layer
# figures (above, rounded up); the small boards keep Task 15's.
HOLE_TO_HOLE = {"hub": 0.3, "amb": 0.25, "standin": 0.25}
ANNULAR = {"hub": 0.15, "amb": 0.1, "standin": 0.1}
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
                             "BOOTH_5V", "AMB_5V", "LINK_VCCR", "LINK_VCCT", "P14_VIN"]),
        # The analog supplies (Task 15b): a rail's width, a class of their own so the analog area's
        # rule (below) can let them in and keep every digital rail out.
        "ASUPPLY": (0.25, 0.15, ["+12V_A", "-12V_A", "+5V_A", "+12V_PH", "MIC1_PH", "MIC2_PH"]),
        # The analog signals: the mics', the photodiodes', the joystick's, the lever's and the Shook's
        # chains from their connectors to the ADC's inputs, and the ADC's own reference and
        # regulator pins. At the Default width; tests/test_layout.py holds this list to the board's
        # nets of those names (ANALOG_SIGNAL_PATTERN there).
        "ANALOG": (TRACK["hub"], 0.15, [
            "ADC_JOYX", "ADC_JOYY", "ADC_LEVER", "ADC_MIC1", "ADC_MIC2", "ADC_PD1", "ADC_PD2", "ADC_REFCAP",
            "ADC_REFIO", "ADC_REGCAP1", "ADC_REGCAP2", "ADC_SHOOK", "JOYX_BUF_IN", "JOYX_IN", "JOYY_BUF_IN",
            "JOYY_IN", "LEVER_BUF_IN", "LEVER_POS",
            *(f"MIC{i}_{s}" for i in (1, 2) for s in ("CG", "COLD", "COLD_C", "HOT", "HOT_C", "INM", "INP",
                                                       "PRE", "RF", "RG1", "RG2", "SKN", "SKP", "TB")),
            *(f"PD{i}_{s}" for i in (1, 2) for s in ("IN", "SJ", "SKN", "SKP", "TIA")),
            "SHOOK_BUF", "SHOOK_BUF_IN", "SHOOK_IN"]),
        "GROUND": (0.4, 0.15, ["GND", "AGND", "CASE"]),
        # The USB pair (Task 15c, XH-053), drawn by gen_pcb.py's generator on F.Cu over In1.Cu's
        # ground: 0.18 mm lines 0.22 mm apart, about 90 ohm differential on PCBWay's six-layer
        # build (ARITH, tools/stackup_impedance.py; docs/hardware/parts.md).
        "USB": (0.18, 0.15, ["MCU_USB_DP", "MCU_USB_DM", "USB_DP", "USB_DM"]),
        # The ADC's digital lines (Task 15c, XH-052): they cross the ground split only beside the
        # star point (SPLIT_AREAS below). At the Default width.
        "ADCDIG": (TRACK["hub"], 0.15, ["CONVST", "ADC_RESET", "ADC_CS", "ADC_SCLK", "ADC_BUSY",
                                       "ADC_FRSTDATA", "ADC_DOUTA", "ADC_DOUTB"]),
    },
    "amb": {
        "RAIL": (0.3, 0.15, ["SENS_5V", "+3V3"]),
        "GROUND": (0.4, 0.15, ["GND"]),
    },
    "standin": {
        "RAIL": (0.3, 0.15, ["VBUS", "+3V3", "SI_VCCT", "SI_VCCR"]),
        "GROUND": (0.4, 0.15, ["GND"]),
    },
}


# The analog area (Task 15b): a rule area gen_pcb.py draws round the hub's analog front ends, named
# so, which no digital net's track or via may enter. Only the analog classes and the two grounds of
# the analog side may: AGND, and CASE, whose bond NT302 sits beside the star point.
ANALOG_AREA = "ANALOG"


def net_class(board: str, net: str) -> str | None:
    """The class `net` is in on `board`, or None for Default."""
    for name, (_, _, nets) in CLASSES[board].items():
        if net in nets:
            return name
    return None
ANALOG_AREA_NETS = {"hub": ("ANALOG", "ASUPPLY", ("AGND", "CASE"))}
# The strip along the ground split away from the star point (gen_pcb.py draws it, one rule area on
# each side of the corridor): no track or via of SPLIT_CLASSES or SPLIT_NETS enters it (Task 15c,
# XH-052).
SPLIT_AREAS = ("SPLIT_FRONT", "SPLIT_REAR")
# What may cross only there: the ADC's digital lines, and +3V3, its digital supply (DVDD), whose
# return would otherwise go round by the star point.
SPLIT_CLASSES = ("ADCDIG",)
SPLIT_NETS = ("+3V3",)
# The split's gap itself, its whole length (gen_pcb.py draws it): no track or via of the ANALOG class
# enters it, so every analog trace keeps In1.Cu's AGND under it (Task 15d; the analog-reference check
# in tests/test_layout.py).
ANALOG_SPLIT = "SPLIT_ANALOG"
# Layers the analog classes keep off (Task 15c): In2.Cu lies 0.175 mm from In3.Cu's supply fills and
# 0.43 mm from In1.Cu's ground (gen_pcb.HUB_STACKUP), so a trace there takes its return in the
# supply; the analog signals run on F.Cu and B.Cu, each 0.12 mm from a ground plane.
OUTER_ONLY = {"hub": ("ANALOG", "ASUPPLY")}


# The parts whose power pins a fill on F.Cu reaches by spokes (gen_pcb.switcher_fills: the switchers
# and the MCU's fingers), and the
# spoke: as wide as their narrowest pin, and one is enough (each pin's tip is its only side open).
SPOKED = {"hub": (("U103", "U104", "U201"), 0.2)}
# The parts those fills join solid (gen_pcb.switcher_fills): inductors, diodes, capacitors.
SOLID = {"hub": ("L101", "L102", "L103", "D101", "D102", "C107", "C108", "C121", "C122")}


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
    a, b, nets = ANALOG_AREA_NETS[board]
    allowed = " || ".join([f"A.NetClass == '{a}'", f"A.NetClass == '{b}'", *(f"A.NetName == '{n}'" for n in nets)])
    return f"""# No digital net's copper in the analog area (gen_pcb.py's rule area '{ANALOG_AREA}'; Task 15b).
(rule "no digital copper in the analog area"
  (condition "A.intersectsArea('{ANALOG_AREA}') && !({allowed})")
  (constraint disallow track via))

"""


CANARY_REF = {"hub": "H301", "amb": "U103", "standin": "U101"}


def _six_layers(board: str) -> str:
    if board not in OUTER_ONLY:
        return ""
    cond = " || ".join(f"A.NetClass == '{c}'" for c in OUTER_ONLY[board])
    split = " || ".join(f"A.intersectsArea('{a}')" for a in SPLIT_AREAS)
    crossing = " || ".join([f"A.NetClass == '{c}'" for c in SPLIT_CLASSES] + [f"A.NetName == '{n}'" for n in SPLIT_NETS])
    return f"""# The analog classes on the outer layers only (Task 15c): In2.Cu takes its return in In3.Cu's supply.
(rule "analog off In2.Cu"
  (layer "In2.Cu")
  (condition "{cond}")
  (constraint disallow track))

# The ADC's digital lines, and its digital supply, cross the split only beside the star point
# (Task 15c, XH-052).
(rule "ADC lines cross at the star point"
  (condition "({crossing}) && ({split})")
  (constraint disallow track via))

# No analog signal over the split, the corridor included (Task 15d).
(rule "analog off the split"
  (condition "A.NetClass == 'ANALOG' && A.intersectsArea('{ANALOG_SPLIT}')")
  (constraint disallow track via))

"""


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


OWN_HOLES = {"hub": ["J202"], "amb": [], "standin": []}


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

{_own_holes(board)}{_class_widths(board)}{_analog_area(board)}{_six_layers(board)}{_spokes(board)}
# Copper to the board edge.
(rule "edge"
  (constraint edge_clearance (min {EDGE}mm)))
"""
