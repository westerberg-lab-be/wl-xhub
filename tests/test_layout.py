"""The three boards as laid out (the plan's Task 15; design sections 10 and 11).

`kicad-cli pcb drc` is the arbiter of copper: clearances, widths, shorts, what is unconnected and
whether the board's nets are the schematic's. Every DRC run here refills the zones first and is held
to the board's own rule file, which names itself in the report (hardware/gen/board_rules.py): a run
that read KiCad's defaults instead lacks that line and fails.

The rest reads the committed board file with an s-expression reader, never a pattern over its text,
and says what DRC cannot: where the panel connectors are, where the two grounds meet, where light can
come from, how far the switching converters are from the mic inputs, and that the parts stand where
the generator put them.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HARDWARE = ROOT / "hardware"
sys.path.insert(0, str(HARDWARE / "gen"))

import board_rules  # noqa: E402
from board_schematic_diff import compare  # noqa: E402

BOARDS = ("hub", "amb", "standin")

# The hub is placed, not routed (XH-037): its committed board is gen_pcb.py's placement, which DRC
# must refuse (every connection open) and which holds no via. Strict, so the day it routes clean
# these fail until the mark comes off.
UNROUTED = pytest.mark.xfail(strict=True, reason="XH-037: the hub is placed, not routed; it is routed by hand")
ROUTED = [pytest.param("hub", marks=UNROUTED), "amb", "standin"]

pytestmark = pytest.mark.kicad


# --------------------------------------------------------------------------------------------------
# Reading a board
# --------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse_sexpr(text: str):
    stack: list[list] = [[]]
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"cannot read s-expression at {pos}: {text[pos:pos + 40]!r}")
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(re.sub(r"\\(.)", r"\1", m.group(3)))
        else:
            stack[-1].append(m.group(4))
    assert len(stack) == 1 and len(stack[0]) == 1, "unbalanced s-expression"
    return stack[0][0]


def kids(node, tag):
    return [c for c in node if isinstance(c, list) and c and c[0] == tag]


def kid(node, tag):
    found = kids(node, tag)
    return found[0] if found else None


@lru_cache(maxsize=None)
def board(name: str) -> dict:
    """The committed board: its outline, its footprints (with their pads) and its zones."""
    tree = parse_sexpr((HARDWARE / name / f"{name}.kicad_pcb").read_text())
    assert tree[0] == "kicad_pcb"
    fps = {}
    for fp in kids(tree, "footprint"):
        at = kid(fp, "at")
        x, y = float(at[1]), float(at[2])
        rot = float(at[3]) if len(at) > 3 else 0.0
        props = {p[1]: p[2] for p in kids(fp, "property")}
        pads = []
        for pad in kids(fp, "pad"):
            pat = kid(pad, "at")
            lx, ly = float(pat[1]), float(pat[2])
            c, s = round(math.cos(math.radians(rot)), 12), round(math.sin(math.radians(rot)), 12)
            ax, ay = x + lx * c + ly * s, y - lx * s + ly * c
            net = kid(pad, "net")
            size = kid(pad, "size")
            pads.append({"num": pad[1], "x": ax, "y": ay, "net": net[-1] if net else None,  # (net "NAME")
                         "w": float(size[1]), "h": float(size[2]),
                         "angle": float(pat[3]) if len(pat) > 3 else 0.0})  # a pad's angle is the board's
        courtyard = []
        for tag in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
            for g in kids(fp, tag):
                layer = kid(g, "layer")
                if layer and layer[1] in ("F.CrtYd", "B.CrtYd"):
                    for sub in g:
                        if isinstance(sub, list) and sub and sub[0] in ("start", "end", "center", "mid"):
                            courtyard.append((float(sub[1]), float(sub[2])))
                        if isinstance(sub, list) and sub and sub[0] == "pts":
                            courtyard += [(float(p[1]), float(p[2])) for p in kids(sub, "xy")]
        fps[props["Reference"]] = {
            "lib_id": fp[1], "value": props.get("Value"), "x": x, "y": y, "rot": rot % 360,
            "layer": kid(fp, "layer")[1], "pads": pads, "courtyard_local": courtyard,
            "net_tie": kid(fp, "net_tie_pad_groups"),
        }
    edges = []
    for g in kids(tree, "gr_rect"):
        if kid(g, "layer")[1] == "Edge.Cuts":
            s, e = kid(g, "start"), kid(g, "end")
            edges.append((float(s[1]), float(s[2]), float(e[1]), float(e[2])))
    assert len(edges) == 1, f"{name}: expected one rectangular outline, found {len(edges)}"
    x0, y0, x1, y1 = edges[0]
    zones = []
    for z in kids(tree, "zone"):
        net = kid(z, "net_name")
        layers = kid(z, "layer") or kid(z, "layers")
        pts = [(float(p[1]), float(p[2])) for p in kids(kid(kid(z, "polygon"), "pts"), "xy")]
        zones.append({"net": net[1] if net else "", "layers": layers[1:], "pts": pts})
    vias = []
    for v in kids(tree, "via"):
        at, size, net = kid(v, "at"), kid(v, "size"), kid(v, "net")
        vias.append({"x": float(at[1]), "y": float(at[2]), "d": float(size[1]), "net": net[-1] if net else None})
    assert fps, f"{name}: no footprints read"
    return {"outline": (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), "fps": fps, "zones": zones,
            "vias": vias}


def courtyard_box(fp):
    """The footprint's courtyard on the board (its local courtyard points turned and moved)."""
    rot = math.radians(fp["rot"])
    c, s = round(math.cos(rot), 12), round(math.sin(rot), 12)
    pts = [(fp["x"] + lx * c + ly * s, fp["y"] - lx * s + ly * c) for lx, ly in fp["courtyard_local"]]
    assert pts, "no courtyard"
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def run_drc(name: str, tmp_path: Path) -> dict:
    out = tmp_path / f"{name}-drc.json"
    run = subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--schematic-parity", "--severity-all",
                          "--format", "json", "-o", str(out), str(HARDWARE / name / f"{name}.kicad_pcb")],
                         capture_output=True, text=True)
    assert out.exists(), f"kicad-cli wrote no report: {run.stdout} {run.stderr}"
    return json.loads(out.read_text())


# --------------------------------------------------------------------------------------------------
# DRC, with the board's own rules
# --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ROUTED)
def test_drc_is_clean(name, tmp_path):
    report = run_drc(name, tmp_path)
    assert report["source"] == f"{name}.kicad_pcb"
    canary = [v for v in report["violations"]
              if v["type"] == "assertion_failure" and f"'{board_rules.canary_rule(name)}'" in v["description"]]
    assert len(canary) == 1, (f"the report does not name {name}.kicad_dru ({len(canary)} lines): DRC ran with "
                              "rules other than the board's own")
    errors = [f"{v['type']}: {v['description']} at {[i.get('pos') for i in v['items']]}"
              for v in report["violations"] if v["severity"] == "error"]
    assert not errors, f"{len(errors)} DRC errors:\n" + "\n".join(errors[:40])
    unconnected = [f"{v['description']}: {[i['description'] for i in v['items']]}"
                   for v in report["unconnected_items"]]
    assert not unconnected, f"{len(unconnected)} unconnected:\n" + "\n".join(unconnected[:40])
    parity = [f"{v['type']}: {v['description']}" for v in report["schematic_parity"]]
    assert not parity, "the board is not the schematic:\n" + "\n".join(parity[:40])


# --------------------------------------------------------------------------------------------------
# The board is the schematic, and the generator's placement
# --------------------------------------------------------------------------------------------------

def schematic_parts(name: str, tmp_path: Path) -> dict:
    out = tmp_path / f"{name}.xml"
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", str(out),
                    str(HARDWARE / name / f"{name}.kicad_sch")], check=True, capture_output=True)
    import xml.etree.ElementTree as ET
    root = ET.parse(out).getroot()
    parts = {c.get("ref"): (c.findtext("value"), c.findtext("footprint")) for c in root.iter("comp")}
    assert parts, f"{name}: KiCad's netlist holds no parts"
    return parts


@pytest.mark.parametrize("name", BOARDS)
def test_board_matches_schematic(name, tmp_path):
    on_board = {ref: (fp["value"], fp["lib_id"]) for ref, fp in board(name)["fps"].items()}
    differ = compare(on_board, schematic_parts(name, tmp_path))
    assert not differ, "\n".join(map(str, differ))


@pytest.mark.parametrize("name", BOARDS)
def test_parts_stand_where_the_generator_put_them(name):
    import gen_pcb
    _, at, W, H, *_ = gen_pcb.placement(name)
    b = board(name)
    assert b["outline"] == (0, 0, W, H)
    moved = [f"{ref}: board {fp['x'], fp['y'], fp['rot']}, generator {at[ref]}"
             for ref, fp in sorted(b["fps"].items())
             if (abs(fp["x"] - at[ref][0]) > 1e-3 or abs(fp["y"] - at[ref][1]) > 1e-3
                 or abs((fp["rot"] - at[ref][2]) % 360) > 1e-6)]
    assert not moved, "re-route after a placement change (route_pcb.py):\n" + "\n".join(moved)


@pytest.mark.parametrize("name", ROUTED)
def test_routed_from_the_current_placement(name):
    """A routed board says which placement it was routed from (route_pcb.py's route.json): any change
    to gen_pcb.py's output for it, even one moving no part, wants a re-route and a fresh DRC."""
    import gen_pcb
    stamp = json.loads((HARDWARE / name / "route.json").read_text())
    assert f'constraint: "=={stamp["router_commit"]}"' in (ROOT / "wl.yaml").read_text(), (
        "routed by a router commit other than wl.yaml's pin")
    assert stamp["placed_sha256"] == hashlib.sha256(gen_pcb.build(name).encode()).hexdigest(), (
        f"{name}: placed differently from the board routed; rerun route_pcb.py {name}")
    assert "--escalation" in stamp["router_args"] and stamp["router_args"][stamp["router_args"].index("--escalation") + 1] == "off"


# --------------------------------------------------------------------------------------------------
# The panel: every connector on the front edge, its mating face out
# --------------------------------------------------------------------------------------------------

# ref -> (rotation, the footprint-local coordinate of its mating face along the axis that turns to
# the board's -y, how far inside the front edge (y = 0) that face sits). Every rotation used turns that
# axis so the face lands at y_part - face. The faces are read from each footprint's own drawing
# (hardware/gen/gen_pcb.py, HUB_FRONT); the booth header is the one inside, by 1.25 mm, to keep its
# mounting pads 0.5 mm from the edge.
PANEL = {
    "hub": {"J701": (90, 12.7, 0), "J702": (90, 12.7, 0), "J801": (0, -12.7, 0), "J802": (0, -12.7, 0),
            "J803": (0, -12.7, 0), "J804": (0, -12.7, 0), "J805": (0, -12.7, 0), "J901": (180, 2.45, 1.25),
            "J1001": (0, -8.0, 0), "U401": (90, 9.4, 0), "U402": (90, 9.4, 0), "U503": (90, 8.89, 0),
            "U504": (90, 8.89, 0)},
    "amb": {"J101": (0, -8.0, 0)},
    "standin": {"U102": (90, 9.4, 0), "U103": (90, 9.4, 0), "U104": (90, 8.89, 0), "U105": (90, 8.89, 0)},
}


@pytest.mark.parametrize("name", BOARDS)
def test_every_panel_connector_on_the_front_edge(name):
    b = board(name)
    fps = b["fps"]
    # The design's list (section 10) on the hub: 2 XLR, 5 BNC, the booth, the ambient cable, 2 Versatile
    # Link and 2 ST; each is in PANEL, none twice.
    if name == "hub":
        kinds = [fps[r]["lib_id"].split(":")[1].split("_")[0] for r in PANEL["hub"]]
        assert sorted(kinds) == sorted(["Jack", "Jack", "BNC", "BNC", "BNC", "BNC", "BNC", "JST", "RJ45",
                                        "Broadcom", "Broadcom", "HFBR", "HFBR"]), kinds
    for ref, (rot, face, inset) in PANEL[name].items():
        fp = fps[ref]
        assert fp["rot"] == rot, f"{ref} turned {fp['rot']}, its mating face is not out"
        assert fp["layer"] == "F.Cu"
        # rot 0 keeps local -y as board -y (the face's local y is negative); 90 turns local +x to -y;
        # 180 turns local +y to -y. In each, the face is at y_part - |face| on the board.
        face_y = fp["y"] - abs(face)
        assert abs(face_y - (b["outline"][1] + inset)) < 1e-6, f"{ref}: mating face at y {face_y}"
    # No other connector or fiber port on the front edge, and nothing else crosses it.
    for ref, fp in fps.items():
        if ref in PANEL[name] or not fp["courtyard_local"]:
            continue
        assert courtyard_box(fp)[1] >= b["outline"][1], f"{ref} crosses the front edge"


# --------------------------------------------------------------------------------------------------
# Grounding (design section 11)
# --------------------------------------------------------------------------------------------------

def _between(fp, a, b):
    nets = {p["net"] for p in fp["pads"]}
    return {a, b} <= nets


def test_ground_nets_meet_once():
    b = board("hub")
    fps = b["fps"]
    ties = {ref: fp for ref, fp in fps.items() if fp["net_tie"]}
    # Copper of two nets touches only inside a net tie (DRC's shorts, test_drc_is_clean, see the rest).
    assert sorted(r for r, fp in ties.items() if _between(fp, "AGND", "GND")) == ["NT301"]
    assert sorted(r for r, fp in ties.items() if _between(fp, "AGND", "CASE")) == ["NT302"]
    assert not [r for r, fp in ties.items() if _between(fp, "GND", "CASE")]
    assert sorted(ties) == ["NT301", "NT302"]
    # The star point is at the ADC, and the case bond beside it (section 11).
    adc, star, case = fps["U301"], fps["NT301"], fps["NT302"]
    box = courtyard_box(adc)
    gap = math.hypot(max(box[0] - star["x"], 0, star["x"] - box[2]), max(box[1] - star["y"], 0, star["y"] - box[3]))
    assert gap <= 8.0, f"the star point is {gap:.1f} mm from the ADC's courtyard"
    assert math.dist((star["x"], star["y"]), (case["x"], case["y"])) <= 8.0
    # The planes: on each inner layer AGND and GND are each one rectangle, side by side, the split
    # between them running through the star point.
    for layer in ("In1.Cu", "In2.Cu"):
        zs = {z["net"]: z for z in b["zones"] if layer in z["layers"]}
        assert set(zs) == {"AGND", "GND"}, f"{layer}: {sorted(zs)}"
        a_x = max(x for x, _ in zs["AGND"]["pts"])
        g_x = min(x for x, _ in zs["GND"]["pts"])
        assert a_x < star["x"] < g_x, f"{layer}: the split does not pass the star point"
        assert g_x - a_x >= 0.5
    # Nothing else carries a ground zone, and the outer layers pour none.
    assert all(set(z["layers"]) <= {"In1.Cu", "In2.Cu"} for z in b["zones"])


# --------------------------------------------------------------------------------------------------
# Light (design section 10)
# --------------------------------------------------------------------------------------------------

def test_no_front_led():
    for name in BOARDS:
        b = board(name)
        leds = [r for r, fp in b["fps"].items() if fp["lib_id"].split(":")[0].startswith("LED")]
        if name == "hub":
            assert leds == ["D601"], leds
        for ref in leds:
            box = courtyard_box(b["fps"][ref])
            assert box[3] >= b["outline"][3] - 6.0, f"{name} {ref}: not on the rear edge"
            assert box[1] > b["outline"][1] + 20.0, f"{name} {ref}: near the front"
    # The status LED is switched off by SW601, beside it on the rear edge.
    hub = board("hub")["fps"]
    assert math.dist((hub["D601"]["x"], hub["D601"]["y"]), (hub["SW601"]["x"], hub["SW601"]["y"])) <= 15.0
    # The fiber transmitters are housed parts (their light leaves only into the fiber).
    for ref in ("U402", "U503", "U504"):
        assert hub[ref]["lib_id"] in ("OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "wl-xhub:HFBR_ST"), ref


# --------------------------------------------------------------------------------------------------
# Power (design section 9; the plan's Task 15)
# --------------------------------------------------------------------------------------------------

SWITCHERS = ("U103", "U104", "L101", "L102", "L103")  # the buck, the boost/inverter and their inductors
MIC_INPUTS = ("J701", "J702")
SWITCHER_DISTANCE_MM = 120.0  # the builder's floor; the board's width lets them sit farther


def test_switching_regulators_away_from_the_mic_inputs():
    fps = board("hub")["fps"]
    for s in SWITCHERS + ("L201",):  # L201: the MCU's own core regulator
        for m in MIC_INPUTS:
            d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for p in fps[s]["pads"] for q in fps[m]["pads"])
            floor = SWITCHER_DISTANCE_MM if s in SWITCHERS else 60.0
            assert d >= floor, f"{s} is {d:.1f} mm from {m}'s pins (at least {floor})"


def test_the_np_f_bays_wired_to_one_connector():
    b = board("hub")
    holders = {ref for ref, fp in b["fps"].items() for p in fp["pads"]
               if p["net"] in ("BAY_A", "BAY_B") and ref.startswith("J")}
    assert holders == {"J101"}, holders
    j = b["fps"]["J101"]
    assert courtyard_box(j)[3] >= b["outline"][3] - 8.0, "J101 is not at the rear edge"


# --------------------------------------------------------------------------------------------------
# Assembly: no via in a pad or its paste opening (solder wicks down it)
# --------------------------------------------------------------------------------------------------

def _via_touches_pad(via, pad) -> bool:
    """Whether the via's copper reaches into the pad's rectangle (turned by the pad's own angle)."""
    a = math.radians(pad["angle"])
    dx, dy = via["x"] - pad["x"], via["y"] - pad["y"]
    lx, ly = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
    ex, ey = max(abs(lx) - pad["w"] / 2, 0.0), max(abs(ly) - pad["h"] / 2, 0.0)
    return math.hypot(ex, ey) < via["d"] / 2


@pytest.mark.parametrize("name", ROUTED)
def test_no_via_in_a_pad(name):
    b = board(name)
    assert b["vias"], f"{name}: no vias read"
    inside = [f"via at ({v['x']:.2f}, {v['y']:.2f}) in {ref} pad {p['num']}"
              for v in b["vias"] for ref, fp in b["fps"].items() for p in fp["pads"]
              if abs(v["x"] - p["x"]) < 5 and abs(v["y"] - p["y"]) < 5 and _via_touches_pad(v, p)]
    assert not inside, f"{len(inside)} vias in pads:\n" + "\n".join(inside[:40])

