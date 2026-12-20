"""The three boards' design rules, in the two files KiCad reads them from: the net classes and the
board-level minimums in `<board>.kicad_pro`, and the rules KiCad's net classes cannot state (minimum
widths, the edge, via-to-pad) in `<board>.kicad_dru`. gen_hub.py writes both beside each board, so
`gen_hub.py --check` holds them as it holds the schematics; route_pcb.py routes with them and
tests/test_layout.py runs DRC with them.

The numbers are the builder's (Task 15), inside the fabricator's published minimums as the lab last
read them: PCBWay's four-layer track and space 0.09 mm and drill 0.15 mm, and copper at least 0.3 mm
from the edge (wl-touchtrain's hardware/carrier/floorplan.md, read 2026-12-07; not re-read here). The
lab's boards use 0.2 mm track and 0.2 mm clearance as their default (wl-sync's breakout); these take
0.15 mm clearance everywhere, for the 0.4 mm pitch of the MCU's QFN-60, whose pads leave 0.2 mm
between them, and the hub 0.15 mm track for the same reason (TRACK).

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
# The least drilled hole: the parts' own thermal vias are 0.2 mm (the buck-boost's footprint);
# PCBWay drills 0.15 mm (above). The router's vias stay VIA_DRILL.
HOLE_MIN = 0.2
EDGE = 0.5  # copper to the board edge; PCBWay asks 0.3 (above)

# Net classes: name -> (track width, clearance, nets). Every other net is Default. Clearance is
# 0.15 mm in every class: the regulators' MSOP pads stand 0.15 mm apart (TPS7A49), and a wider
# class clearance fails DRC on the part's own pins. The hub's rails are 0.25 mm, to reach the
# MCU's 0.4 mm pitch without necking; a rail there carries well under an ampere.
CLASSES = {
    "hub": {
        "POWER": (0.5, 0.15, ["VBUS", "BAY_A", "BAY_B", "+5V0", "+14V", "-14V", "P5V0_SW", "P14_LP",
                             "P14_LN", "P14_VIN"]),
        "RAIL": (0.25, 0.15, ["+3V3", "+1V1", "MCU_VREG_LX", "+12V_A", "-12V_A", "+5V_A", "+12V_PH",
                             "EDGE1_A", "EDGE1_K", "EDGE2_A", "EDGE2_K", "BOOTH_5V", "AMB_5V",
                             "LINK_VCCR", "LINK_VCCT", "MIC1_PH", "MIC2_PH"]),
        "GROUND": (0.4, 0.15, ["GND", "AGND", "CASE"]),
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


CANARY_REF = {"hub": "H301", "amb": "U103", "standin": "U101"}


def canary_rule(board: str) -> str:
    return f"{board}.kicad_dru in force"


def project_json(board: str) -> str:
    """The .kicad_pro: KiCad fills every setting not named here with its own default."""
    classes = [{"name": "Default", "clearance": CLEARANCE, "track_width": TRACK[board], "via_diameter": VIA,
                "via_drill": VIA_DRILL, "microvia_diameter": 0.3, "microvia_drill": 0.1,
                "diff_pair_width": TRACK[board], "diff_pair_gap": 0.2, "diff_pair_via_gap": 0.25,
                "bus_width": 12, "wire_width": 6, "line_style": 0, "priority": 2147483647,
                "pcb_color": "rgba(0, 0, 0, 0.000)", "schematic_color": "rgba(0, 0, 0, 0.000)"}]
    patterns = []
    for i, (name, (width, clearance, nets)) in enumerate(sorted(CLASSES[board].items())):
        classes.append({**classes[0], "name": name, "clearance": clearance, "track_width": width,
                        "priority": i})
        patterns += [{"netclass": name, "pattern": net} for net in nets]
    project = {
        "board": {
            "design_settings": {
                "defaults": {"copper_line_width": 0.2, "silk_line_width": 0.15, "silk_text_size_h": 1.0,
                             "silk_text_size_v": 1.0, "silk_text_thickness": 0.15},
                "rules": {"min_clearance": CLEARANCE, "min_track_width": TRACK_MIN,
                          "min_copper_edge_clearance": EDGE, "min_via_diameter": 0.45,
                          "min_through_hole_diameter": HOLE_MIN, "min_via_annular_width": 0.1,
                          "min_hole_clearance": 0.25, "min_hole_to_hole": 0.25,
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
    "hub": {("POWER", "U103"): 0.2, ("POWER", "U104"): 0.25, ("RAIL", "U201"): 0.2},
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

{_own_holes(board)}{_class_widths(board)}
# Copper to the board edge.
(rule "edge"
  (constraint edge_clearance (min {EDGE}mm)))
"""
