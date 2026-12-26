"""The four boards as laid out (the plan's Task 15; design sections 10 and 11).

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

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
HARDWARE = ROOT / "hardware"
sys.path.insert(0, str(HARDWARE / "gen"))

import board_rules  # noqa: E402
from board_schematic_diff import compare  # noqa: E402

BOARDS = ("hub", "amb", "air", "standin")

# Every board is routed (the hub since Task 15d, six layers, its power on fills).
ROUTED = ["hub", "amb", "air", "standin"]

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
    return read_board(HARDWARE / name / f"{name}.kicad_pcb")


def read_board(path: Path) -> dict:
    name = path.stem
    tree = parse_sexpr(path.read_text())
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
                         "w": float(size[1]), "h": float(size[2]), "shape": pad[3], "type": pad[2],
                         "local": (lx, ly), "layers": tuple(kid(pad, "layers")[1:]),
                         "drill": float(next((d for d in (kid(pad, "drill") or [])[1:] if d != "oval"), 0.0)),
                         "angle": float(pat[3]) if len(pat) > 3 else 0.0})  # a pad's angle is the board's
        courtyard, fab = [], []
        for tag in ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc"):
            for g in kids(fp, tag):
                layer = kid(g, "layer")
                into = {"F.CrtYd": courtyard, "B.CrtYd": courtyard, "F.Fab": fab}.get(layer[1]) if layer else None
                if into is not None and tag != "fp_circle":  # a fab drawing's circle is its pin-1 dot
                    for sub in g:
                        if isinstance(sub, list) and sub and sub[0] in ("start", "end", "center", "mid"):
                            into.append((float(sub[1]), float(sub[2])))
                        if isinstance(sub, list) and sub and sub[0] == "pts":
                            into += [(float(p[1]), float(p[2])) for p in kids(sub, "xy")]
                elif into is courtyard:
                    for sub in g:
                        if isinstance(sub, list) and sub and sub[0] in ("start", "end", "center", "mid"):
                            into.append((float(sub[1]), float(sub[2])))
        sheetfile = kid(fp, "sheetfile")
        attr = kid(fp, "attr") or []
        fps[props["Reference"]] = {
            "lib_id": fp[1], "value": props.get("Value"), "x": x, "y": y, "rot": rot % 360,
            "layer": kid(fp, "layer")[1], "pads": pads, "courtyard_local": courtyard, "fab_local": fab,
            "net_tie": kid(fp, "net_tie_pad_groups"), "sheetfile": sheetfile[1] if sheetfile else None,
            "board_only": "board_only" in attr,
        }
    edges = []
    for g in kids(tree, "gr_rect"):
        if kid(g, "layer")[1] == "Edge.Cuts":
            s, e = kid(g, "start"), kid(g, "end")
            edges.append((float(s[1]), float(s[2]), float(e[1]), float(e[2])))
    assert len(edges) == 1, f"{name}: expected one rectangular outline, found {len(edges)}"
    x0, y0, x1, y1 = edges[0]
    zones = _zones(tree)
    names = _net_table(tree)
    vias = []
    for v in kids(tree, "via"):
        at, size = kid(v, "at"), kid(v, "size")
        vias.append({"x": float(at[1]), "y": float(at[2]), "d": float(size[1]), "net": _net(v, names)})
    tracks = []  # (net, layer, width, (x0, y0), (x1, y1)); an arc as its two chords
    for t in kids(tree, "segment") + kids(tree, "arc"):
        ends = [(float(kid(t, k)[1]), float(kid(t, k)[2])) for k in ("start", "mid", "end") if kid(t, k)]
        for a, b_ in zip(ends, ends[1:]):
            tracks.append((_net(t, names), kid(t, "layer")[1], float(kid(t, "width")[1]), a, b_))
    assert fps, f"{name}: no footprints read"
    return {"outline": (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)), "fps": fps, "zones": zones,
            "vias": vias, "tracks": tracks}


def _net_table(tree) -> dict[str, str]:
    """The board's net table, number -> name, where the file has one (KiCad writes the names only in
    the newer form, `(net "NAME")`)."""
    return {n[1]: n[2] for n in kids(tree, "net") if len(n) >= 3}


def _net(node, names) -> str | None:
    n = kid(node, "net")
    if n is None:
        return None
    if len(n) >= 3:
        return n[2]
    return names.get(n[1], n[1])


def _zones(tree) -> list[dict]:
    """Each zone: its net, layers, outline, name, whether it is a rule area, and its fill (a list of
    (layer, polygon) as KiCad last filled it; a polygon's holes are joined to its outline by KiCad's
    zero-width cuts, so the even-odd rule reads it)."""
    names = _net_table(tree)
    zones = []
    for z in kids(tree, "zone"):
        net = kid(z, "net_name")
        layers = kid(z, "layer") or kid(z, "layers")
        pts = [(float(p[1]), float(p[2])) for p in kids(kid(kid(z, "polygon"), "pts"), "xy")]
        fill = [(kid(f, "layer")[1], np.array([(float(p[1]), float(p[2])) for p in kids(kid(f, "pts"), "xy")]))
                for f in kids(z, "filled_polygon")]
        zname = kid(z, "name")
        zones.append({"net": net[1] if net else (_net(z, names) or ""), "layers": layers[1:], "pts": pts,
                      "name": zname[1] if zname else "", "rule_area": kid(z, "keepout") is not None,
                      "fill": fill})
    return zones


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
    # A board-only footprint (a fiducial, Task 15e) has no symbol, and says so (its board_only attribute).
    on_board = {ref: (fp["value"], fp["lib_id"]) for ref, fp in board(name)["fps"].items() if not fp["board_only"]}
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


def test_the_footprint_library_is_found_where_ci_puts_it(tmp_path, monkeypatch):
    """KICAD10_FOOTPRINT_DIR wins over the install places, and the generators read footprints from what is found
    (CI's stands at /usr/share/kicad; until 2026-12-23 only the macOS app's was looked for)."""
    import gen_pcb
    import hub_common
    assert gen_pcb.kp.FPROOT == hub_common.footprint_dir()
    (tmp_path / "Resistor_SMD.pretty").mkdir()
    monkeypatch.setenv("KICAD10_FOOTPRINT_DIR", str(tmp_path))
    assert hub_common.footprint_dir() == tmp_path


@lru_cache(maxsize=None)
def placed_text(name: str) -> str:
    """The board as gen_pcb.py writes it, before the router: its parts and its generated copper."""
    import gen_pcb
    return gen_pcb.build(name)


@pytest.mark.parametrize("name", ROUTED)
def test_routed_from_the_current_placement(name):
    """A routed board says which placement it was routed from (route_pcb.py's route.json): any change
    to gen_pcb.py's output for it, even one moving no part, wants a re-route and a fresh DRC."""
    import gen_pcb
    stamp = json.loads((HARDWARE / name / "route.json").read_text())
    assert f'constraint: "=={stamp["router_commit"]}"' in (ROOT / "wl.yaml").read_text(), (
        "routed by a router commit other than wl.yaml's pin")
    assert stamp["placed_sha256"] == hashlib.sha256(placed_text(name).encode()).hexdigest(), (
        f"{name}: placed differently from the board routed; rerun route_pcb.py {name}")
    assert "--escalation" in stamp["router_args"] and stamp["router_args"][stamp["router_args"].index("--escalation") + 1] == "off"


def test_retext_carries_a_text_and_nothing_else():
    """route_pcb.py --retext changes a description in a routed board without a re-route, and refuses when
    anything else in the placement changed, or when the text is not in both files alike."""
    import route_pcb
    old, new = "(old lib)", "(new lib)"
    routed_from = '(descr "(old lib)")(at 1 2)'
    stamp = {"placed_sha256": hashlib.sha256(routed_from.encode()).hexdigest()}
    board = routed_from + "(segment)"
    assert route_pcb.retext(board, '(descr "(new lib)")(at 1 2)', stamp, old, new) == '(descr "(new lib)")(at 1 2)(segment)'
    def two_parts(first, second):
        return "(b" + "".join(f'\n\t(footprint "x" (property "Reference" "{r}") {t})' for r, t in (("J1", first), ("J2", second))) + ")"

    was = {"placed_sha256": hashlib.sha256(two_parts("(drill 1)", "(drill 1)").encode()).hexdigest()}
    assert route_pcb.retext_part(two_parts("(drill 1)", "(drill 1)") + "(via)", two_parts("(drill 1)", "(drill 2)"), was, "J2",
                                 "(drill 1)", "(drill 2)") == two_parts("(drill 1)", "(drill 2)") + "(via)"
    with pytest.raises(ValueError, match="route again"):  # the other part changed as well
        route_pcb.retext_part(two_parts("(drill 1)", "(drill 1)"), two_parts("(drill 2)", "(drill 2)"), was, "J2", "(drill 1)", "(drill 2)")
    two = {"placed_sha256": hashlib.sha256(b"(v a)(m b)(at 1)").hexdigest()}
    assert route_pcb.retext("(v a)(m b)(at 1)(via)", "(v c)(m d)(at 1)", two, "v a", "v c", "m b", "m d") == "(v c)(m d)(at 1)(via)"
    with pytest.raises(ValueError, match="route again"):  # a part moved too
        route_pcb.retext(board, '(descr "(new lib)")(at 1 3)', stamp, old, new)
    with pytest.raises(ValueError, match="as often"):  # the routed board holds it twice
        route_pcb.retext(board + old, '(descr "(new lib)")(at 1 2)', stamp, old, new)


def test_carry_takes_a_part_and_its_nets_and_nothing_else():
    """route_pcb.py --carry puts a changed part into a routed board in its place, takes out the track that ended on a pad
    under its old net, adds generated copper, and refuses when a pad moved or another item changed."""
    import route_pcb

    def pcb(*items):
        return "(kicad_pcb\n" + "".join(f"\t{i}\n" for i in items) + ")\n"

    def part(lib, x, *nets):
        pads = "".join(f'(pad "{n}" thru_hole circle (at {n} 0) (net "{net}"))' for n, net in enumerate(nets, 1))
        return f'(footprint "{lib}" (layer "F.Cu") (uuid "{lib}") (at {x} 5) (property "Reference" "J1" (at 0 0)) {pads})'

    def track(uid, net, x):
        return f'(segment (start {x} 5) (end {x} 9) (width 0.2) (layer "F.Cu") (net "{net}") (uuid "{uid}"))'

    other = '(footprint "r" (layer "F.Cu") (at 50 50) (property "Reference" "R1" (at 0 0)))'
    old, new = part("plain", 10, "A", "B"), part("keyed", 10, "A", "C")
    before, stub = pcb(old, other), track("n", "C", 12)
    stamp = {"placed_sha256": hashlib.sha256(before.encode()).hexdigest()}
    text, parts, copper = route_pcb.carry(pcb(old, other, track("a", "A", 11), track("b", "B", 12)), before, pcb(new, other, stub), stamp)
    assert parts == ["J1"] and text == pcb(new, other, track("a", "A", 11))
    assert route_pcb.add(text, copper) == pcb(new, other, track("a", "A", 11), stub)
    text, _, copper = route_pcb.carry(pcb(old, other, track("n", "A", 11)), before, pcb(new, other, stub), stamp)
    ids = re.findall(r'\(uuid "([^"]+)"', route_pcb.add(text, copper))
    assert len(ids) == len(set(ids)) == 3  # the generator's uuid was a routed track's already
    for placed in (pcb(part("keyed", 10.5, "A", "C"), other), pcb(new, other.replace("50 50", "50 51")), pcb(new)):
        with pytest.raises(ValueError, match="route again"):
            route_pcb.carry(before, before, placed, stamp)
    with pytest.raises(ValueError, match="not routed from"):
        route_pcb.carry(before, before + " ", pcb(new, other), stamp)


def test_the_expansion_headers_two_analog_grounds_are_apart():
    """J601's pins 10 and 12 each reach the analog ground planes by tracks and a via of their own: with either's copper gone
    the other still joins an add-on's ground. And no copper of +-12 V comes within 3 mm of the header."""
    import ground_paths
    b = board("hub")
    assert {(p["drill"], p["w"], p["h"]) for p in b["fps"]["J601"]["pads"]} == {(1.02, 1.7, 1.7)}  # its drawing's hole; 0.34 mm of ring
    pads = {p["num"]: (p["x"], p["y"]) for p in b["fps"]["J601"]["pads"]}
    tracks = [(layer, p, q) for net, layer, _, p, q in b["tracks"] if net == "AGND"]
    vias = [(v["x"], v["y"]) for v in b["vias"] if v["net"] == "AGND"]

    def reach(num):
        seen, todo = set(), [pads[num]]
        while todo:
            at = todo.pop()
            for i, (_, p, q) in enumerate(tracks):
                if i not in seen and min(math.dist(at, p), math.dist(at, q)) < 0.05:
                    seen.add(i)
                    todo += [p, q]
        ends = [e for i in seen for e in tracks[i][1:]]
        return seen, {v for v in vias if any(math.dist(v, e) < 0.05 for e in ends) and v[0] < 151.35}

    ten, twelve = reach("10"), reach("12")
    assert ten[1] and twelve[1], (ten, twelve)
    assert not ten[0] & twelve[0] and not ten[1] & twelve[1]
    for net, layer, _, p, q in b["tracks"]:
        if net in ("+12V_A", "-12V_A"):
            assert min(ground_paths._near(at, p, q)[0] for at in pads.values()) > 3.0, (net, layer, p, q)


# --------------------------------------------------------------------------------------------------
# The panel: every connector on the front edge, its mating face out
# --------------------------------------------------------------------------------------------------

# ref -> (rotation, the footprint-local coordinate of its mating face along the axis that turns to
# the board's -y, how far inside the front edge (y = 0) that face sits). Every rotation used turns that
# axis so the face lands at y_part - face. The faces are read from each footprint's own drawing
# (hardware/gen/gen_pcb.py, HUB_FRONT). The booth's two face sockets are panel-mounted, on a harness to
# J901 (review 2's N-4; test_booth_face_connector_has_its_room), so J901 is not on the edge. The BNCs' bodies end
# 0.25 mm behind it (31-5431 rev L: 7.37 mm in front of the posts); the front panel takes a shim there.
PANEL = {
    "hub": {"J701": (90, 12.7, 0), "J702": (90, 12.7, 0), "J801": (0, -12.45, 0.25), "J802": (0, -12.45, 0.25),
            "J803": (0, -12.45, 0.25), "J804": (0, -12.45, 0.25), "J805": (0, -12.45, 0.25),
            "J1001": (0, -8.0, 0), "U401": (90, 9.4, 0), "U402": (90, 9.4, 0), "U503": (90, 8.89, 0),
            "U504": (90, 8.89, 0)},
    "amb": {"J101": (0, -8.0, 0)},
    "air": {"J101": (180, 2.45, 0.8)},
    "standin": {"U102": (90, 9.4, 0), "U103": (90, 9.4, 0), "U104": (90, 8.89, 0), "U105": (90, 8.89, 0)},
}


@pytest.mark.parametrize("name", BOARDS)
def test_every_panel_connector_on_the_front_edge(name):
    b = board(name)
    fps = b["fps"]
    # The design's list (section 10) on the hub: 2 XLR, 5 BNC, the ambient cable, 2 Versatile Link and
    # 2 ST; each is in PANEL, none twice (the booth's is on the panel itself, its room tested below).
    if name == "hub":
        kinds = [fps[r]["lib_id"].split(":")[1].split("_")[0] for r in PANEL["hub"]]
        assert sorted(kinds) == sorted(["Jack", "Jack", "BNC", "BNC", "BNC", "BNC", "BNC", "RJ45",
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


def test_the_bnc_land_is_its_drawings():
    """31-5431 rev L (2012-10-02), figures entered here from the drawing: the holes take its pins and posts, in its
    places, and the body's face is drawn where the drawing has it."""
    fps = board("hub")["fps"]
    for ref in ("J801", "J802", "J803", "J804", "J805"):
        assert fps[ref]["lib_id"] == "wl-xmultitap:BNC_Amphenol_31-5431_Horizontal"
    text = (ROOT / "hardware/lib/wl-xmultitap.pretty/BNC_Amphenol_31-5431_Horizontal.kicad_mod").read_text()
    pads = re.findall(r'\(pad "(\d)" thru_hole oval\s+\(at (\S+) (\S+)\)\s+\(size \S+ \S+\)\s+\(drill (\S+)\)', text)
    got = sorted((n, float(x), float(y), float(d)) for n, x, y, d in pads)
    assert [g[:3] for g in got] == [("1", 0, 0), ("2", -5.08, -5.08), ("2", -2.54, 0), ("2", 5.08, -5.08)]
    for (_, _, y, drill), part, hole in zip(got, (0.7, 1.73, 0.72, 1.73), (0.9, 2.0, 0.9, 2.0), strict=True):
        assert part + 0.1 < drill == pytest.approx(hole, abs=0.02)
    assert f"(start 7.35 -{5.08 + 7.37:g})" in text


# --------------------------------------------------------------------------------------------------
# Grounding (design section 11)
# --------------------------------------------------------------------------------------------------

GROUND_PLANES = ("In1.Cu", "In4.Cu")  # Task 15c: F.Cu's reference is In1.Cu, B.Cu's In4.Cu
LOCAL_FILL_MM2 = 60.0  # a ground fill on F.Cu is local (a TIA's guard is 10 x 4 mm), not a plane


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
    # The ground planes (In1.Cu and In4.Cu, solid, Task 15c's six layers): on each, AGND and GND one
    # rectangle each, side by side, the split between them running through the star point; the two
    # planes split alike. No other layer carries a ground zone.
    splits = []
    for layer in GROUND_PLANES:
        zs = {z["net"]: z for z in b["zones"] if layer in z["layers"] and not z["rule_area"]}
        assert set(zs) == {"AGND", "GND"}, f"{layer}: {sorted(zs)}"
        a_x = max(x for x, _ in zs["AGND"]["pts"])
        g_x = min(x for x, _ in zs["GND"]["pts"])
        assert a_x < star["x"] < g_x, f"{layer}: the split does not pass the star point"
        assert g_x - a_x >= 0.5
        splits.append((a_x, g_x))
    assert len(set(splits)) == 1, f"the planes split in different places: {splits}"
    a_x, g_x = splits[0]
    grounds = [(z["net"], z["layers"]) for z in b["zones"] if z["net"] in ("AGND", "GND", "CASE")
               and z["layers"] != ["F.Cu"]]
    assert sorted(grounds) == sorted((n, [layer]) for n in ("AGND", "GND") for layer in GROUND_PLANES), grounds
    # On F.Cu only small local fills (Task 15e: the buck's output capacitors' returns, the TIA's guards),
    # each wholly on its own side of the split.
    for z in (z for z in b["zones"] if z["net"] in ("AGND", "GND", "CASE") and z["layers"] == ["F.Cu"]):
        xs, ys = [x for x, _ in z["pts"]], [y for _, y in z["pts"]]
        assert (max(xs) - min(xs)) * (max(ys) - min(ys)) <= LOCAL_FILL_MM2, f"{z['name']}: not a local fill"
        assert (max(xs) < a_x) if z["net"] == "AGND" else (min(xs) > g_x if z["net"] == "GND" else False), z["name"]
    # The star point's two pads stand one over each plane, so it is the one joint.
    pads = {p["net"]: p["x"] for p in star["pads"]}
    assert pads["AGND"] < a_x + 0.5 and pads["GND"] > g_x - 0.5, pads


# --------------------------------------------------------------------------------------------------
# The planes and fills as filled, and what may run over them (Task 15b; the PI's ruling 2026-12-19)
# --------------------------------------------------------------------------------------------------

# The analog signals, by name: the mics', photodiodes', joystick's, lever's and Tilt's chains and the
# ADC's inputs and reference pins (the spec of board_rules.py's ANALOG class, written out again here so
# the class cannot drift from it unseen).
ANALOG_SIGNAL = re.compile(
    r"^(MIC[12]_(CG|COLD|COLD_C|COLD_FEED|HOT|HOT_C|HOT_FEED|INM|INP|PRE|RF|RG1|RG2|SKN|SKP|TB)|PD[12]_(IN|SJ|SKN|SKP|TIA)"
    r"|JOY[XY]_(IN|BUF_IN)|LEVER_(POS|BUF_IN)|TILT_(IN|BUF_IN|BUF)"
    r"|BOOTH_(5V_SENSE|FB|NR|VIN_LOW)|LEVER_(LEVEL|V93|V50|V07)|SUPPLY_V(MAX|MIN)"  # the lever's supply and windows
    r"|ADC_(MIC[12]|PD[12]|JOYX|JOYY|LEVER|TILT|REFCAP|REFIO|REGCAP[12]))$")
ANALOG_SUPPLIES = {"+12V_A", "-12V_A", "+5V_A", "+12V_PH", "MIC1_PH", "MIC2_PH", "BOOTH_VIN", "BOOTH_5V"}
ANALOG_GROUNDS = {"AGND", "CASE"}
ANALOG_SHEETS = {"mics.kicad_sch", "analog.kicad_sch"}


def _board_nets(b) -> set[str]:
    return {p["net"] for fp in b["fps"].values() for p in fp["pads"]
            if p["net"] and not p["net"].startswith("unconnected-")}


# The phantom feeds' current senses' outputs (board_rules' SENSE class, Task 15e, review I-4): slow DC
# from each INA181 at its XLR to the MCU, let into the analog area and across the split at the star.
# The booth comparators' fault line on AGND goes the same way (design section 5.6).
SENSE = {"MIC1_PHI_OUT", "MIC2_PHI_OUT", "BOOTH_FAULT_N"}


def digital_nets(b) -> set[str]:
    """Every net of the board that is neither an analog signal, an analog supply, a phantom sense's
    output nor AGND or CASE."""
    return {n for n in _board_nets(b) if not ANALOG_SIGNAL.match(n) and n not in ANALOG_SUPPLIES | ANALOG_GROUNDS | SENSE}


def supply_nets(cls_names=("POWER", "RAIL")) -> set[str]:
    return {n for c in cls_names for n in board_rules.CLASSES["hub"][c][2]}


@lru_cache(maxsize=None)
def filled(name: str) -> list[dict]:
    """The committed board's zones as KiCad fills them now (a copy, refilled, with its own rules)."""
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix=f"xmultitap-fill-{name}-"))
    for ext in ("kicad_pcb", "kicad_pro", "kicad_dru"):
        shutil.copy(HARDWARE / name / f"{name}.{ext}", tmp / f"{name}.{ext}")
    subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board", "-o", str(tmp / "drc.rpt"),
                    str(tmp / f"{name}.kicad_pcb")], capture_output=True, text=True)
    zones = _zones(parse_sexpr((tmp / f"{name}.kicad_pcb").read_text()))
    shutil.rmtree(tmp)
    assert any(z["fill"] for z in zones), f"{name}: KiCad filled no zone"
    return zones


INSIDE_CELLS = 2_000_000  # points x edges held at once: some 16 MB an array


def inside(poly: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Which of `pts` lie inside `poly` (even-odd, so a fill's cut-in holes read as holes)."""
    x1, y1 = poly[None, :, 0], poly[None, :, 1]
    x2, y2 = np.roll(poly[:, 0], -1)[None, :], np.roll(poly[:, 1], -1)[None, :]
    dy = np.where(y2 == y1, 1.0, y2 - y1)
    out = np.zeros(len(pts), dtype=bool)
    step = max(1, INSIDE_CELLS // len(poly))  # points at a time: all at once took 33 GB on the hub's fills
    for i in range(0, len(pts), step):
        x, y = pts[i:i + step, :1], pts[i:i + step, 1:2]
        crosses = (y1 > y) != (y2 > y)
        out[i:i + step] = (crosses & (x < x1 + (y - y1) * (x2 - x1) / dy)).sum(1) % 2 == 1
    return out


def samples(a, b_, step=0.1) -> np.ndarray:
    n = max(2, int(math.ceil(math.dist(a, b_) / step)) + 1)
    t = np.linspace(0.0, 1.0, n)[:, None]
    return np.asarray(a) * (1 - t) + np.asarray(b_) * t


def analog_area(b) -> np.ndarray:
    areas = [z for z in b["zones"] if z["rule_area"] and z["name"] == board_rules.ANALOG_AREA]
    assert len(areas) == 1, f"one rule area named {board_rules.ANALOG_AREA!r}, found {len(areas)}"
    return np.array(areas[0]["pts"])


def test_analog_class_is_the_analog_nets():
    """board_rules.py's ANALOG and ASUPPLY classes are this file's analog nets, no more and no fewer."""
    nets = _board_nets(board("hub"))
    assert set(board_rules.CLASSES["hub"]["ANALOG"][2]) == {n for n in nets if ANALOG_SIGNAL.match(n)}
    assert set(board_rules.CLASSES["hub"]["ASUPPLY"][2]) == ANALOG_SUPPLIES <= nets


def test_analog_supply_is_its_own_fill():
    """(a) The analog supplies are fills of their own, one island each, and no digital supply's fill lies
    anywhere over the analog area (the rule area: the AGND side less the ADC's corner, where the ADC's
    digital pins and its digital supply's own small fill stand, Task 15c)."""
    zones = filled("hub")
    analog = {}
    for z in zones:
        if z["net"] in ANALOG_SUPPLIES:
            for layer, poly in z["fill"]:
                analog.setdefault((z["net"], layer), []).append(poly)
    assert ("+12V_A", "In3.Cu") in analog, "no +12V_A fill on In3.Cu"
    for (net, layer), polys in analog.items():
        assert len(polys) == 1, f"{net} on {layer} fills as {len(polys)} islands, not one"
    area = analog_area(board("hub"))
    xs = np.arange(area[:, 0].min(), area[:, 0].max(), 0.5)
    ys = np.arange(area[:, 1].min(), area[:, 1].max(), 0.5)
    grid = np.array([(x, y) for x in xs for y in ys])
    grid = grid[inside(area, grid)]
    digital = supply_nets() - ANALOG_SUPPLIES
    over = []
    for z in zones:
        if z["net"] in digital:
            for layer, poly in z["fill"]:
                hit = grid[inside(poly, grid)]
                if len(hit):
                    over.append(f"{z['net']} on {layer} over the analog side at {tuple(hit[0])}")
    assert not over, "\n".join(over)


def _fill_under(zones, layer):
    return [(z["net"], poly) for z in zones for lyr, poly in z["fill"] if lyr == layer]


def test_analog_traces_keep_their_reference_plane():
    """(b) No analog signal's track crosses a gap or an edge of the plane under it, and none runs on
    In2.Cu (beside In3.Cu's supplies, not a ground; Task 15c): every point of a segment on F.Cu lies over
    one AGND fill on In1.Cu, and of one on B.Cu over one AGND fill on In4.Cu, each its adjacent layer.
    Task 15d's routed hub holds no analog track over the split's gap (board_rules' "analog off the
    split", after its seventh trial ran JOYY_BUF_IN along it, which this check caught).
    Sampled every 0.1 mm along the segment's centre line. The plane's
    own clearance holes round the net's vias and through-hole pads are not gaps: a point within
    0.5 mm of the edge of one of those is passed over (the clearance, 0.15 mm, and the fill's rounding)."""
    b = board("hub")
    zones = filled("hub")
    refs = {"F.Cu": ["In1.Cu"], "B.Cu": ["In4.Cu"]}
    allowed = {"In1.Cu": {"AGND"}, "In4.Cu": {"AGND"}}
    under = {layer: _fill_under(zones, layer) for layer in ("In1.Cu", "In4.Cu")}
    holes = {}  # net -> (centres, radii) of its vias and pads
    for v in b["vias"]:
        holes.setdefault(v["net"], []).append((v["x"], v["y"], v["d"] / 2))
    for fp in b["fps"].values():
        for pd in fp["pads"]:
            holes.setdefault(pd["net"], []).append((pd["x"], pd["y"], math.hypot(pd["w"], pd["h"]) / 2))
    bad, n = [], 0
    for net, layer, _, a, b_ in b["tracks"]:
        if not (net and ANALOG_SIGNAL.match(net)):
            continue
        assert layer in refs, f"{net}: an analog track on {layer}"
        n += 1
        pts = samples(a, b_)
        own = np.array(holes.get(net, [(0.0, 0.0, -1.0)]))
        dist = np.hypot(pts[:, None, 0] - own[None, :, 0], pts[:, None, 1] - own[None, :, 1]) - own[None, :, 2]
        pts = pts[(dist > 0.5).all(1)]
        if not len(pts):
            continue
        for ref in refs[layer]:
            whole = [fnet for fnet, poly in under[ref] if inside(poly, pts).all()]
            if not whole or not set(whole) <= allowed[ref]:
                bad.append(f"{net} on {layer} {a}->{b_}: not over one {'/'.join(sorted(allowed[ref]))} fill on {ref}")
    assert n, "no analog track read"
    assert not bad, f"{len(bad)} of {n} analog segments leave their plane:\n" + "\n".join(bad[:30])


def test_analog_area_holds_the_analog_front_ends():
    """(c, the area) The analog area is drawn round the analog sheets' parts: every part of the mics'
    and front ends' sheets that carries an analog signal and no digital net stands wholly inside it
    (the part of its courtyard over the board: the front connectors overhang the edge), and no pad of a
    digital net lies inside it. The phantom supply's sense resistors carry only supplies; they stand at
    their XLRs, inside it (Task 15e, review I-4)."""
    b = board("hub")
    area = analog_area(b)
    digital = digital_nets(b)
    ox0, oy0, ox1, oy1 = b["outline"]
    edge = 0.5
    outside, digital_in = [], []
    for ref, fp in b["fps"].items():
        nets = {p["net"] for p in fp["pads"] if p["net"] and not p["net"].startswith("unconnected-")}
        signal = any(ANALOG_SIGNAL.match(n) for n in nets)
        if fp["sheetfile"] in ANALOG_SHEETS and fp["courtyard_local"] and signal and not nets & digital:
            x0, y0, x1, y1 = courtyard_box(fp)
            x0, y0 = max(x0, ox0 + edge), max(y0, oy0 + edge)
            x1, y1 = min(x1, ox1 - edge), min(y1, oy1 - edge)
            if not inside(area, np.array([(x0, y0), (x1, y0), (x1, y1), (x0, y1)])).all():
                outside.append(ref)
        for p in fp["pads"]:
            if p["net"] in digital and inside(area, np.array([(p["x"], p["y"])]))[0]:
                digital_in.append(f"{ref}.{p['num']} ({p['net']})")
    assert not outside, f"analog parts outside the analog area: {sorted(outside)}"
    assert not digital_in, f"digital pads inside the analog area: {digital_in}"
    assert sum(fp["sheetfile"] in ANALOG_SHEETS for fp in b["fps"].values()) > 50


def test_no_digital_copper_in_the_analog_area():
    """(c) No digital net's track or via lies in the analog area (DRC holds the same rule from
    board_rules.py; this reads the copper itself): each track's centre line and both its edges, every
    0.1 mm, and each via's ring."""
    b = board("hub")
    area = analog_area(b)
    digital = digital_nets(b)
    found = []
    for net, layer, w, a, b_ in b["tracks"]:
        if net not in digital:
            continue
        pts = samples(a, b_)
        d = np.asarray(b_) - np.asarray(a)
        nrm = np.array([-d[1], d[0]]) / (np.hypot(*d) or 1.0) * w / 2
        if inside(area, np.vstack([pts, pts + nrm, pts - nrm])).any():
            found.append(f"{net} track on {layer} {a}->{b_}")
    ring = np.array([(math.cos(t), math.sin(t)) for t in np.linspace(0, 2 * math.pi, 16, endpoint=False)])
    for v in b["vias"]:
        if v["net"] in digital and inside(area, np.array([v["x"], v["y"]]) + ring * v["d"] / 2).any():
            found.append(f"{v['net']} via at ({v['x']}, {v['y']})")
    assert b["tracks"], "no tracks read"
    assert not found, f"{len(found)} digital items in the analog area:\n" + "\n".join(found[:30])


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
        assert hub[ref]["lib_id"] in ("OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "wl-xmultitap:HFBR_ST"), ref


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
    """Whether the via's copper reaches into the pad: its circle, or its rectangle turned by the pad's
    own angle (Task 15e: a net tie's round pads read as squares put a via clear of NT302's in it)."""
    if pad["shape"] == "circle":
        return math.dist((via["x"], via["y"]), (pad["x"], pad["y"])) < (pad["w"] + via["d"]) / 2
    a = math.radians(pad["angle"])
    dx, dy = via["x"] - pad["x"], via["y"] - pad["y"]
    lx, ly = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
    ex, ey = max(abs(lx) - pad["w"] / 2, 0.0), max(abs(ly) - pad["h"] / 2, 0.0)
    return math.hypot(ex, ey) < via["d"] / 2


@pytest.mark.parametrize("name", BOARDS)  # the hub's generated vias, routed or not (Task 15c)
def test_no_via_in_a_pad(name):
    b = board(name)
    assert b["vias"], f"{name}: no vias read"
    inside = [f"via at ({v['x']:.2f}, {v['y']:.2f}) in {ref} pad {p['num']}"
              for v in b["vias"] for ref, fp in b["fps"].items() for p in fp["pads"]
              if abs(v["x"] - p["x"]) < 5 and abs(v["y"] - p["y"]) < 5 and _via_touches_pad(v, p)]
    assert not inside, f"{len(inside)} vias in pads:\n" + "\n".join(inside[:40])



# --------------------------------------------------------------------------------------------------
# Six layers and the re-placement (Task 15c; the PI's ruling of 2026-12-19)
# --------------------------------------------------------------------------------------------------

def _stackup(tree) -> list:
    """The board's copper and dielectric layers from F.Cu down: copper as its thickness (a float),
    a dielectric as (type, thickness, material, epsilon_r)."""
    st = kid(kid(tree, "setup"), "stackup")
    out = []
    for lyr in kids(st, "layer"):
        kind = kid(lyr, "type")[1]
        th = kid(lyr, "thickness")
        if kind == "copper":
            out.append(float(th[1]))
        elif kind in ("core", "prepreg"):
            out.append((kind, float(th[1]), kid(lyr, "material")[1], float(kid(lyr, "epsilon_r")[1])))
    return out


def test_hub_is_pcbways_six_layer_build():
    """The hub's stack-up is PCBWay's six-layer build as gen_pcb.HUB_STACKUP gives it (its page, read
    2026-12-20): six copper layers, In2.Cu a signal layer and In1.Cu, In3.Cu and In4.Cu planes, and the
    board as thick as its layers."""
    import gen_pcb
    text = (HARDWARE / "hub" / "hub.kicad_pcb").read_text()
    tree = parse_sexpr(text)
    assert _stackup(tree) == gen_pcb.HUB_STACKUP
    copper = {c[1]: c[2] for c in kid(tree, "layers")[1:] if c[1].endswith(".Cu")}
    assert copper == {"F.Cu": "signal", "In1.Cu": "power", "In2.Cu": "signal", "In3.Cu": "power",
                      "In4.Cu": "power", "B.Cu": "signal"}, copper
    total = sum(x if isinstance(x, float) else x[1] for x in gen_pcb.HUB_STACKUP) + 2 * 0.01
    assert abs(float(kid(kid(tree, "general"), "thickness")[1]) - total) < 1e-6
    # PCBWay's finished thickness for this build: 1.55 mm +-10 %.
    assert 1.55 * 0.9 <= total <= 1.55 * 1.1, total


@lru_cache(maxsize=None)
def _hub_net_pads() -> dict:
    pads = {}
    for ref, fp in board("hub")["fps"].items():
        for p in fp["pads"]:
            pads.setdefault(p["net"], []).append((ref, p))
    return pads


# A decoupling capacitor's supply pad from its IC's nearest pin on that supply: each IC's nearest
# within NEAREST_MM, and every one within DECOUPLING_MM (the builder's calls). The EMC check calls a
# nearest capacitor past 5 mm "moderately far" (kicad-happy's DC-001); the Versatile Link parts' pins
# stand some 4 mm inside their own courtyard, so 5.6 mm is as near as a capacitor gets to them; and
# where an IC has several capacitors on one side, the later ones stand a little further out.
NEAREST_MM = 6.0
DECOUPLING_MM = 7.0
GROUND_VIA_MM = 2.0   # a decoupling or ESD part's ground pad from its own via to the plane


def _supplies() -> set[str]:
    return {n for c in ("POWER", "RAIL", "ASUPPLY") for n in board_rules.CLASSES["hub"][c][2]}


def _via_near(net, x, y, within) -> bool:
    return any(v["net"] == net and math.dist((v["x"], v["y"]), (x, y)) <= within for v in board("hub")["vias"])


def test_decoupling_at_its_pins():
    """(XH-050) Every decoupling capacitor outside the power sheet (a two-pad capacitor from a supply to
    a ground) stands with its supply pad within DECOUPLING_MM of a pin of an IC of its own sheet on that
    supply, each IC has one within NEAREST_MM, and each one's ground pad has its own via to the plane
    within GROUND_VIA_MM."""
    b = board("hub")
    supplies, by_net = _supplies(), _hub_net_pads()
    far, novia, n, nearest = [], [], 0, {}
    for ref, fp in sorted(b["fps"].items()):
        nets = {p["net"] for p in fp["pads"]}
        if not ref.startswith("C") or len(fp["pads"]) != 2 or fp["sheetfile"] == "power.kicad_sch":
            continue
        sup = [p for p in fp["pads"] if p["net"] in supplies]
        gnd = [p for p in fp["pads"] if p["net"] in ("GND", "AGND")]
        if len(sup) != 1 or len(gnd) != 1 or fp["lib_id"].split(":")[1].startswith("CP_"):
            continue
        # its ICs: its sheet's on that supply, but not one on the other ground only (a mic's phantom
        # filter, on AGND, is not the GND-side sense amplifier's)
        other = ({"GND", "AGND"} - {gnd[0]["net"]}).pop()
        ics = [(r, p) for r, p in by_net[sup[0]["net"]] if r.startswith("U") and b["fps"][r]["sheetfile"] == fp["sheetfile"]
               and not ({q["net"] for q in b["fps"][r]["pads"]} & {other} and gnd[0]["net"] not in {q["net"] for q in b["fps"][r]["pads"]})]
        if not ics:
            continue
        n += 1
        d = min(math.dist((sup[0]["x"], sup[0]["y"]), (p["x"], p["y"])) for _, p in ics)
        for r, p in ics:
            dd = math.dist((sup[0]["x"], sup[0]["y"]), (p["x"], p["y"]))
            nearest[r] = min(nearest.get(r, math.inf), dd)
        if d > DECOUPLING_MM:
            far.append(f"{ref} ({sup[0]['net']}) {d:.1f} mm from {sorted({r for r, _ in ics})}")
        if not _via_near(gnd[0]["net"], gnd[0]["x"], gnd[0]["y"], GROUND_VIA_MM):
            novia.append(ref)
    assert n > 40, n
    assert not far, "decoupling away from its pins:\n" + "\n".join(far)
    lonely = {r: round(d, 1) for r, d in nearest.items() if d > NEAREST_MM}
    assert not lonely, f"ICs with no decoupling capacitor within {NEAREST_MM} mm: {lonely}"
    assert not novia, f"decoupling with no ground via: {novia}"


def test_esd_at_its_connector():
    """(XH-051) Each BNC's and each XLR's ESD part stands at its connector: its protected pad within
    ESD_MM of the connector's pin on that net, and its ground pad with its own via within GROUND_VIA_MM
    (the EMC check's ES-002 asks for 3 mm)."""
    b = board("hub")
    by_net = _hub_net_pads()
    bad = []
    for j in ("J701", "J702", "J801", "J802", "J803", "J804", "J805"):
        signals = {p["net"] for p in b["fps"][j]["pads"] if p["net"] and p["net"] not in ("AGND", "GND", "CASE")}
        esd = {r for net in signals for r, _ in by_net[net] if b["fps"][r]["value"] == "ESD2CAN24"}
        assert len(esd) == 1, f"{j}: ESD parts {esd}"
        ref = esd.pop()
        for p in b["fps"][ref]["pads"]:
            if p["net"] in signals:
                d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for r, q in by_net[p["net"]] if r == j)
                if d > ESD_MM:
                    bad.append(f"{ref}.{p['num']} ({p['net']}) {d:.1f} mm from {j}")
            if p["net"] == "AGND" and not _via_near("AGND", p["x"], p["y"], GROUND_VIA_MM):
                bad.append(f"{ref}: no ground via")
    assert not bad, "\n".join(bad)


BOOTH_ESD_MM = 10.0  # the booth header's ESD parts from its pins (XH-055: 16 to 19 mm before Task 15e)


def test_booth_esd_at_its_header():
    """(XH-055; Task 15e) Each of J901's ESD parts stands at the header, its protected pads within
    BOOTH_ESD_MM of the header's pins on those nets, and on the ground of the side it stands on: the
    split runs under the header's spare pin, its analog pins and their part (AGND) to the left, its
    digital pins and theirs (GND) to the right."""
    b = board("hub")
    by_net = _hub_net_pads()
    split = b["fps"]["NT301"]["x"]
    signals = {p["net"] for p in b["fps"]["J901"]["pads"] if p["net"] and p["net"] not in ("AGND", "GND", "CASE")
               and not p["net"].startswith("unconnected")}
    esd = sorted({r for net in signals for r, _ in by_net[net] if b["fps"][r]["value"] == "ESD2CAN24"})
    assert len(esd) == 4, esd
    bad = []
    for ref in esd:
        pads = b["fps"][ref]["pads"]
        ground = {p["net"] for p in pads} & {"AGND", "GND"}
        side = "AGND" if all(p["x"] < split for p in pads) else "GND" if all(p["x"] > split for p in pads) else None
        if ground != {side}:
            bad.append(f"{ref}: grounds {sorted(ground)} on the {side} side")
        for p in pads:
            if p["net"] in signals:
                d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for r, q in by_net[p["net"]] if r == "J901")
                if d > BOOTH_ESD_MM:
                    bad.append(f"{ref}.{p['num']} ({p['net']}) {d:.1f} mm from J901")
    assert not bad, "\n".join(bad)


ESD_MM = 10.0  # an XLR's hot pin stands 8.8 mm from its ESD part, beside the cold pin (4.9 mm)
# The ambient cable's RJ45 (J1001) keeps a courtyard 8.25 mm behind its pin rows, so its ESD parts
# stand just behind it: 10.1 to 11.2 mm from the pins they guard (Task 15d), where Task 15c's stood
# 15 and 18 mm off.
AMB_ESD_MM = 11.5


def test_ambient_esd_at_its_connector():
    """(XH-051) Each of J1001's ESD parts stands just behind the RJ45: its protected pads within
    AMB_ESD_MM of J1001's pins on those nets, and its ground pad with its own via to GND within
    GROUND_VIA_MM."""
    b = board("hub")
    by_net = _hub_net_pads()
    signals = {p["net"] for p in b["fps"]["J1001"]["pads"] if p["net"] and p["net"] not in ("AGND", "GND", "CASE")}
    esd = sorted({r for net in signals for r, _ in by_net[net] if b["fps"][r]["value"] == "ESD2CAN24"})
    assert len(esd) == 3, esd
    bad = []
    for ref in esd:
        for p in b["fps"][ref]["pads"]:
            if p["net"] in signals:
                d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for r, q in by_net[p["net"]] if r == "J1001")
                if d > AMB_ESD_MM:
                    bad.append(f"{ref}.{p['num']} ({p['net']}) {d:.1f} mm from J1001")
            if p["net"] == "GND" and not _via_near("GND", p["x"], p["y"], GROUND_VIA_MM):
                bad.append(f"{ref}: no ground via")
    assert not bad, "\n".join(bad)


# (XH-050) Parts whose supply has its own capacitor at a pin the general rule above does not reach.
VBUS_CAP_MM = 3.5   # U202's pin 5 to its 100 nF's pad ("CBUS = 100nF" at the pin, DS4260 Rev 7 Figure 17)
LINK_CAP_MM = 4.0   # an AFBR's supply pin to its 100 nF: the receptacle's courtyard runs 3.05 mm behind it
LED_LOOP_MM = 8.0   # a fiber LED's pin to its 43 ohm's or its FET's pad on that net
LED_CAP_MM = 3.0    # the 43 ohm's +5V0 pad to the LED's own 100 nF


def _cap_between(b, a: str, g: str, value: str = "100n") -> list[dict]:
    return [fp for ref, fp in b["fps"].items() if ref.startswith("C") and fp["value"] == value
            and {p["net"] for p in fp["pads"]} == {a, g}]


def test_local_capacitors_at_their_pins():
    """(XH-050) U202's VBUS pin, each AFBR's supply pin and each fiber LED's switched loop have their
    own capacitor at the part: U202's 100 nF within VBUS_CAP_MM of its pin 5; each AFBR's 100 nF the
    nearest capacitor on its supply, within LINK_CAP_MM of its pin; each HFBR-1414's 43 ohm and FET
    within LED_LOOP_MM of its anode and cathode pins, and its own 100 nF within LED_CAP_MM of the
    43 ohm's +5V0 pad; each capacitor's ground pad with its own via within GROUND_VIA_MM."""
    b = board("hub")
    by_net = _hub_net_pads()
    bad = []

    def pad(ref, net):
        return [p for p in b["fps"][ref]["pads"] if p["net"] == net]

    def check_cap(fp, net, target, limit, what):
        p = pad_of(fp, net)
        d = math.dist((p["x"], p["y"]), target)
        if d > limit:
            bad.append(f"{what}: {d:.2f} mm")
        g = next(q for q in fp["pads"] if q["net"] in ("GND", "AGND"))
        if not _via_near(g["net"], g["x"], g["y"], GROUND_VIA_MM):
            bad.append(f"{what}: no ground via")

    def pad_of(fp, net):
        return next(p for p in fp["pads"] if p["net"] == net)

    vbus = _cap_between(b, "USB_VBUS", "GND")
    assert len(vbus) == 1, "U202's VBUS has no 100 nF of its own"
    p5 = pad("U202", "USB_VBUS")[0]
    check_cap(vbus[0], "USB_VBUS", (p5["x"], p5["y"]), VBUS_CAP_MM, "U202 pin 5 to its 100 nF")
    for ic, net in (("U401", "LINK_VCCR"), ("U402", "LINK_VCCT")):
        pin = pad(ic, net)[0]
        caps = [fp for r, fp in b["fps"].items() if r.startswith("C") and net in {p["net"] for p in fp["pads"]}]
        near = min(caps, key=lambda fp: math.dist((pad_of(fp, net)["x"], pad_of(fp, net)["y"]), (pin["x"], pin["y"])))
        if near["value"] != "100n":
            bad.append(f"{ic}: its nearest capacitor is {near['value']}, not the 100 nF")
        check_cap(near, net, (pin["x"], pin["y"]), LINK_CAP_MM, f"{ic} pin {pin['num']} to its capacitor")
    for led in ("U503", "U504"):
        nets = {p["net"] for p in b["fps"][led]["pads"] if p["net"] and not p["net"].startswith("unconnected")}
        anode = next(n for n in nets if n.endswith("_A"))
        cathode = next(n for n in nets if n.endswith("_K"))
        res = next(r for r, _ in by_net[anode] if r.startswith("R"))
        fet = next(r for r, _ in by_net[cathode] if r.startswith("Q"))
        for part, net in ((res, anode), (fet, cathode)):
            d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for p in pad(part, net) for q in pad(led, net))
            if d > LED_LOOP_MM:
                bad.append(f"{led}: {part} {d:.1f} mm from its {net} pin")
        feed = pad(res, "+5V0")[0]
        caps = [fp for fp in _cap_between(b, "+5V0", "GND")
                if math.dist((pad_of(fp, "+5V0")["x"], pad_of(fp, "+5V0")["y"]), (feed["x"], feed["y"])) <= LED_CAP_MM]
        if not caps:
            bad.append(f"{led}: no 100 nF within {LED_CAP_MM} mm of {res}'s +5V0 pad")
        else:
            check_cap(caps[0], "+5V0", (feed["x"], feed["y"]), LED_CAP_MM, f"{led}'s 100 nF")
    assert not bad, "\n".join(bad)


def test_mcu_escapes():
    """(Task 15d) Every RP2354A pin with a net has a locked stub on F.Cu from its pad (Task 15d's fan-out,
    fanout.mcu_escapes), and each signal whose net leaves the MCU's sheet has a via of its own net
    within MCU_VIA_MM of its pin, laid before the router ran; and no two of those vias closer than
    the board's clearance allows. Read from the board gen_pcb.py writes (placed_text): since Task 15e
    route_pcb.py deletes the escapes the router did not use (review M-4), and the routed board is held
    to that placement by test_routed_from_the_current_placement."""
    import gen_pcb
    b = board("hub")
    comps = gen_pcb.read_netlist("hub")
    sheet = comps["U201"].sheetfile
    leaves = {net for net in comps["U201"].pads.values()
              if any(net in c.pads.values() and c.sheetfile != sheet for r, c in comps.items() if r != "U201")}
    tree = parse_sexpr(placed_text("hub"))
    names = _net_table(tree)
    locked = [(_net(t, names), (float(kid(t, k)[1]), float(kid(t, k)[2])))  # each end of each locked track
              for t in kids(tree, "segment") if kid(t, "locked") and kid(t, "layer")[1] == "F.Cu" for k in ("start", "end")]
    locked_vias = [(_net(v, names), float(kid(v, "at")[1]), float(kid(v, "at")[2]))
                   for v in kids(tree, "via") if kid(v, "locked")]
    bad = []
    for p in b["fps"]["U201"]["pads"]:
        if p["num"] == "61" or not p["net"] or p["net"].startswith("unconnected"):
            continue
        if p["num"] in ROUTER_JOINS:
            assert p["net"] in ("+3V3", "GND"), p  # only a supply pin may be left to the router
            continue
        # an end on the pad, or (the supplies joined inside the ring) just past its inner end, where
        # the track's round end overlaps it
        w, h = (p["w"], p["h"]) if p["angle"] % 180 == 0 else (p["h"], p["w"])
        if p["angle"] % 90 or not any(net == p["net"] and abs(x - p["x"]) <= w / 2 + 0.06 and abs(y - p["y"]) <= h / 2 + 0.06
                                      for net, (x, y) in locked):
            bad.append(f"pin {p['num']} ({p['net']}): no stub")
        if p["net"] in leaves and p["net"] not in ("MCU_USB_DP", "MCU_USB_DM"):
            if not any(net == p["net"] and math.dist((x, y), (p["x"], p["y"])) <= MCU_VIA_MM for net, x, y in locked_vias):
                bad.append(f"pin {p['num']} ({p['net']}): no via of its own within {MCU_VIA_MM} mm")
    near = [v for v in locked_vias if math.dist(v[1:], (b["fps"]["U201"]["x"], b["fps"]["U201"]["y"])) < 7.0]
    for i, a in enumerate(near):
        for c in near[i + 1:]:
            if a[0] != c[0] and math.dist(a[1:], c[1:]) < 0.5 + board_rules.CLEARANCE - 1e-6:
                bad.append(f"vias of {a[0]} and {c[0]} {math.dist(a[1:], c[1:]):.3f} mm apart")
    assert not bad, "\n".join(bad)


MCU_VIA_MM = 2.5  # a pin's centre to its via: the outer row stands 5.27 mm out, the pins' centres 3.45
# The supply pins whose fan finds no room, left to the router (fanout.mcu_escapes). None since Task
# 15e: the corner's pin 30 (+3V3), past pins 26 to 29's four vias, takes its plane via past the
# corner (fanout.plane_via's `corner`), after two trials in which the router laid other nets' vias there.
ROUTER_JOINS: set[str] = set()


def _locked(name, placed=False):
    """The board's locked tracks' ends, (net, layer, (x, y)), and its locked vias, (net, x, y); with
    `placed`, those of the board gen_pcb.py writes, before the router (placed_text)."""
    tree = parse_sexpr(placed_text(name) if placed else (HARDWARE / name / f"{name}.kicad_pcb").read_text())
    names = _net_table(tree)
    ends = [(_net(t, names), kid(t, "layer")[1], (float(kid(t, k)[1]), float(kid(t, k)[2])))
            for t in kids(tree, "segment") if kid(t, "locked") for k in ("start", "end")]
    vias = [(_net(v, names), float(kid(v, "at")[1]), float(kid(v, "at")[2])) for v in kids(tree, "via") if kid(v, "locked")]
    return ends, vias


def test_adc_bus_escapes():
    """(Task 15d) The ADC's bus pins, its nets the MCU shares, each reach a locked via of their own
    within MCU_VIA_MM, laid before the router ran (fanout.bus_escapes): no router track rings them.
    Read from the board gen_pcb.py writes, as test_mcu_escapes. CONVST and ADC_SCLK reach the ADC through
    R213 and R214 (XH-061): their far sides are nets of their own, which the router lays in its second group."""
    import gen_pcb
    b = board("hub")
    comps = gen_pcb.read_netlist("hub")
    bus = set(comps["U201"].pads.values()) - gen_pcb.PLANES
    _, vias = _locked("hub", placed=True)
    pins = [p for p in b["fps"]["U301"]["pads"] if p["net"] in bus]
    assert len(pins) >= 6, [p["num"] for p in pins]
    bad = [f"U301 pin {p['num']} ({p['net']}): no via of its own within {MCU_VIA_MM} mm" for p in pins
           if not any(n == p["net"] and math.dist((x, y), (p["x"], p["y"])) <= MCU_VIA_MM for n, x, y in vias)]
    assert not bad, "\n".join(bad)


def test_star_point_pads_reach_their_planes():
    """(Task 15d) Each pad of the star point NT301 reaches its own ground plane by a locked via of its
    net within GROUND_VIA_MM of the pad's centre, laid before the router ran: the router laid one in
    pad 2 itself when the net tie's whole box closed its pads' ways out."""
    b = board("hub")
    _, vias = _locked("hub")
    bad = [f"NT301 pad {p['num']} ({p['net']}): no via of its own within {GROUND_VIA_MM} mm"
           for p in b["fps"]["NT301"]["pads"]
           if not any(n == p["net"] and math.dist((x, y), (p["x"], p["y"])) <= GROUND_VIA_MM for n, x, y in vias)]
    assert {p["net"] for p in b["fps"]["NT301"]["pads"]} == {"AGND", "GND"}
    assert not bad, "\n".join(bad)


LX_MM = 4.5  # the RP2354A's VREG_LX pin to its inductor's pad (centres): the switching node's loop


def test_vreg_lx_laid_whole():
    """(Task 15d) The core regulator's switching node runs from the RP2354A's VREG_LX pin to its
    inductor's pad as locked F.Cu laid before the router ran (fanout.core_regulator), the inductor within
    LX_MM of the pin."""
    b = board("hub")
    ends, _ = _locked("hub")
    pin = next(p for p in b["fps"]["U201"]["pads"] if p["net"] == "MCU_VREG_LX")
    ref, lx = next((r, p) for r, p in _hub_net_pads()["MCU_VREG_LX"] if r != "U201")
    assert math.dist((pin["x"], pin["y"]), (lx["x"], lx["y"])) <= LX_MM, (ref, lx["x"], lx["y"])
    on = [xy for n, layer, xy in ends if n == "MCU_VREG_LX" and layer == "F.Cu"]
    for p, what in ((pin, "U201's pin"), (lx, f"{ref}'s pad")):
        assert any(abs(x - p["x"]) <= max(p["w"], p["h"]) / 2 + 0.06 and abs(y - p["y"]) <= max(p["w"], p["h"]) / 2 + 0.06
                   for x, y in on), f"no locked track ends on {what}"
    # one chain: every locked end but the two pads' meets another end
    inner = [xy for xy in on if sum(math.dist(xy, o) < 1e-3 for o in on) == 1
             and not any(math.dist(xy, (p["x"], p["y"])) <= max(p["w"], p["h"]) for p in (pin, lx))]
    assert not inner, f"the locked track breaks at {inner}"


def test_every_crossing_at_the_star_point():
    """(XH-052; Task 15e, review I-5) Every net crosses the ground split only within gen_pcb.CORRIDOR (CORRIDOR_REAR to the rear) of
    the star point (NT301): no track crosses the split's line elsewhere, and no via's copper stands
    over the split's gap (split +- 0.5 mm) there. The gap away from the corridor is a keep-out on
    every layer (board_rules.SPLIT_AREAS) for every net's tracks and vias, which DRC and the router
    both hold."""
    import gen_pcb
    b = board("hub")
    star = b["fps"]["NT301"]
    split = star["x"]
    lo, hi = star["y"] - gen_pcb.CORRIDOR, star["y"] + gen_pcb.CORRIDOR_REAR
    bad, n = [], 0
    for net, layer, w, a, b_ in b["tracks"]:
        if (a[0] - split) * (b_[0] - split) > 0:
            continue
        n += 1
        y = a[1] if a[0] == b_[0] else a[1] + (split - a[0]) * (b_[1] - a[1]) / (b_[0] - a[0])
        if not lo <= y <= hi:
            bad.append(f"{net} on {layer} crosses at y {y:.2f}")
    for v in b["vias"]:
        if abs(v["x"] - split) < 0.5 + v["d"] / 2 and not lo <= v["y"] <= hi:
            bad.append(f"{v['net']} via at ({v['x']}, {v['y']})")
    areas = {z["name"]: z for z in b["zones"] if z["rule_area"]}
    assert set(board_rules.SPLIT_AREAS) <= set(areas), sorted(areas)
    assert n >= 10, f"only {n} tracks cross the split"
    assert not bad, "\n".join(bad)


def _usb_length(b, net_mcu, net_conn, pin, conn_pad):
    """The length of one USB line along its tracks, from the MCU's pin to the receptacle's pad, the
    resistor between counted by its pads' centres: the shortest walk over the tracks' ends."""
    import heapq
    pads = [(r, p) for net in (net_mcu, net_conn) for r, p in _hub_net_pads()[net]]
    edges = {}

    def node(pt):
        for (r, p) in pads:  # a point inside a pad is that pad
            a = math.radians(p["angle"])
            dx, dy = pt[0] - p["x"], pt[1] - p["y"]
            lx, ly = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
            if abs(lx) <= p["w"] / 2 + 1e-6 and abs(ly) <= p["h"] / 2 + 1e-6:
                return (r, p["num"])
        return (round(pt[0], 3), round(pt[1], 3))

    def link(u, v, d):
        edges.setdefault(u, []).append((v, d))
        edges.setdefault(v, []).append((u, d))

    for net, layer, w, a, b_ in b["tracks"]:
        if net in (net_mcu, net_conn):
            link(node(a), node(b_), math.dist(a, b_))
    res = [r for r, p in pads if r.startswith("R")]
    for r in set(res):
        (p1,), (p2,) = ([p for rr, p in pads if rr == r and p["num"] == k] for k in ("1", "2"))
        link((r, "1"), (r, "2"), math.dist((p1["x"], p1["y"]), (p2["x"], p2["y"])))
    start, goal = ("U201", pin), ("J202", conn_pad)
    dist, todo = {start: 0.0}, [(0.0, start)]
    while todo:
        d, u = heapq.heappop(todo)
        if u == goal:
            return d
        if d > dist.get(u, math.inf):
            continue
        for v, w in edges.get(u, []):
            if d + w < dist.get(v, math.inf):
                dist[v] = d + w
                heapq.heappush(todo, (d + w, v))
    return None


def test_usb_pair_on_one_layer_matched():
    """(XH-053) The USB pair runs on F.Cu alone, with no via, and its two lines are as long as each other
    within USB_MATCH_MM, pin to receptacle pad."""
    b = board("hub")
    nets = ("MCU_USB_DP", "USB_DP", "MCU_USB_DM", "USB_DM")
    layers = {layer for net, layer, *_ in b["tracks"] if net in nets}
    assert layers == {"F.Cu"}, layers
    assert not [v for v in b["vias"] if v["net"] in nets]
    dp = _usb_length(b, "MCU_USB_DP", "USB_DP", "52", "A6")
    dm = _usb_length(b, "MCU_USB_DM", "USB_DM", "51", "B7")
    assert dp and dm, (dp, dm)
    assert abs(dp - dm) <= USB_MATCH_MM, f"DP {dp:.3f} mm, DM {dm:.3f} mm"
    widths = {w for net, layer, w, *_ in b["tracks"] if net in nets}
    assert widths == {board_rules.CLASSES["hub"]["USB"][0]}, widths


USB_MATCH_MM = 0.1


def test_six_layer_gerbers(tmp_path):
    """export_fab.py (wl-sync's, pinned) plots every copper layer of the hub through fab_layers.py."""
    import fab_layers
    names = fab_layers.plot("hub", tmp_path)
    copper = [n for n in names if "_Cu." in n]
    assert copper == sorted(f"hub-{c}" for c in ("F_Cu.gtl", "In1_Cu.g1", "In2_Cu.g2", "In3_Cu.g3",
                                                    "In4_Cu.g4", "B_Cu.gbl")), copper
    for n in names:
        assert (tmp_path / "gerber" / n).stat().st_size > 0, n


# --------------------------------------------------------------------------------------------------
# The hardware review's findings (Task 15e; .superpowers/sdd/2026-12-19-wl-xhub/hub-review-1.md)
# --------------------------------------------------------------------------------------------------

def _pad(ref, num):
    return next(p for p in board("hub")["fps"][ref]["pads"] if p["num"] == num)


def _pads_on(ref, net):
    return [p for p in board("hub")["fps"][ref]["pads"] if p["net"] == net]


def _gap(p, q) -> float:
    """The copper gap between two pads (their rectangles, axis-aligned on this board)."""
    def half(r):
        turned = round(r["angle"]) % 180 == 90
        return (r["h"], r["w"]) if turned else (r["w"], r["h"])
    (pw, ph), (qw, qh) = half(p), half(q)
    dx = max(abs(p["x"] - q["x"]) - (pw + qw) / 2, 0.0)
    dy = max(abs(p["y"] - q["y"]) - (ph + qh) / 2, 0.0)
    return math.hypot(dx, dy)


def _net_copper(net):
    b = board("hub")
    return [t for t in b["tracks"] if t[0] == net], [v for v in b["vias"] if v["net"] == net]


# ADS8588S (SBAS642A section 11.1, p.52; Figure 11-1): REFIO's and REFCAP's 10 uF "directly connected"
# on the top layer with no via, the REGCAPs' 1 uF close, 1 uF at each AVDD pin and at DVDD.
ADC_REF_MM = 1.0     # a reference pin's pad to its capacitor's pad, copper to copper
ADC_REGCAP_MM = 1.0  # REGCAP2's capacitor, an 0402 in the row beside REFIO's since Task 15f (review 2's N-17: 5.1 mm)
ADC_SUPPLY_MM = 5.0  # an AVDD or DVDD pin's pad to a 1 uF's pad


def test_adc_capacitors_at_their_pins():
    """(Review I-1, I-2) The ADC's DB0 to DB6 (pins 16 to 22) are tied to its ground; its reference and
    regulator capacitors stand at their pins, joined on F.Cu with no via on those nets; and each AVDD
    pin and the DVDD pin has a 1 uF of its own supply within ADC_SUPPLY_MM."""
    b = board("hub")
    bad = [f"U301 pin {n} on {_pad('U301', str(n))['net']}" for n in range(16, 23) if _pad("U301", str(n))["net"] != "AGND"]
    for net, cap, limit in (("ADC_REFIO", "C301", ADC_REF_MM), ("ADC_REFCAP", "C302", ADC_REF_MM),
                            ("ADC_REGCAP1", "C303", ADC_REF_MM), ("ADC_REGCAP2", "C304", ADC_REGCAP_MM)):
        (cp,) = _pads_on(cap, net)
        for pin in _pads_on("U301", net):
            if _gap(pin, cp) > limit:
                bad.append(f"{cap} {_gap(pin, cp):.2f} mm from U301 pin {pin['num']} ({net})")
        tracks, vias = _net_copper(net)
        if vias:
            bad.append(f"{net}: {len(vias)} vias")
        if not tracks or {t[1] for t in tracks} != {"F.Cu"}:
            bad.append(f"{net}: tracks on {sorted({t[1] for t in tracks})}")
    for net, pins in (("+5V_A", ("1", "37", "38", "48")), ("+3V3", ("23",))):
        caps = [p for r, fp in b["fps"].items() if r.startswith("C") and fp["value"] == "1u"
                and {q["net"] for q in fp["pads"]} == {net, "AGND"} for p in fp["pads"] if p["net"] == net]
        for n in pins:
            pin = _pad("U301", n)
            assert pin["net"] == net, (n, pin["net"])
            d = min(_gap(pin, c) for c in caps)
            if d > ADC_SUPPLY_MM:
                bad.append(f"U301 pin {n} ({net}): nearest 1 uF {d:.2f} mm")
    assert not bad, "\n".join(bad)


SJ_TRACK_MM = 8.0  # a TIA summing junction's whole copper run (gen_pcb.TIA_TRACKS: 6.45 mm)
TIA_BNC_MM = 12.0  # a photodiode BNC's centre pin to its input resistor's pad


def test_tia_summing_junctions_short_and_guarded():
    """(Review I-3) Each photodiode channel's summing junction runs on F.Cu only, with no via, under
    SJ_TRACK_MM in all; its input resistor stands within TIA_BNC_MM of its BNC's centre pin; an AGND
    fill on F.Cu and a rule area of the same outline (board_rules.GUARDS) ring it, and no other net's
    track or via enters that outline; the two junctions lie on opposite sides of U803, its AGND pins
    between; and the comparators' resistors (R502, R507) stand clear of the split's gap."""
    b = board("hub")
    bad = []
    for ch, bnc, res in (("PD1", "J804", "R810"), ("PD2", "J805", "R815")):
        tracks, vias = _net_copper(f"{ch}_SJ")
        length = sum(math.dist(a, b_) for _, _, _, a, b_ in tracks)
        if vias or {t[1] for t in tracks} != {"F.Cu"} or length > SJ_TRACK_MM:
            bad.append(f"{ch}_SJ: {len(vias)} vias, layers {sorted({t[1] for t in tracks})}, {length:.1f} mm")
        (pin,) = _pads_on(bnc, f"{ch}_IN")
        (rp,) = _pads_on(res, f"{ch}_IN")
        if math.dist((pin["x"], pin["y"]), (rp["x"], rp["y"])) > TIA_BNC_MM:
            bad.append(f"{res} {math.dist((pin['x'], pin['y']), (rp['x'], rp['y'])):.1f} mm from {bnc}'s pin")
        area, own = board_rules.GUARDS[ch]
        zones = [z for z in b["zones"] if z["name"] == area and z["rule_area"]]
        fills = [z for z in b["zones"] if z["net"] == "AGND" and z["layers"] == ["F.Cu"] and not z["rule_area"]
                 and z["name"].startswith(ch)]
        if len(zones) != 1 or len(fills) != 1 or sorted(zones[0]["pts"]) != sorted(fills[0]["pts"]):
            bad.append(f"{ch}: guard rule area {len(zones)}, guard fill {len(fills)}")
            continue
        poly = np.array(zones[0]["pts"])
        for net, layer, w, a, b_ in b["tracks"]:
            if layer == "F.Cu" and net not in own and inside(poly, samples(a, b_)).any():
                bad.append(f"{ch} guard: {net} track {a}->{b_}")
        for v in b["vias"]:
            if v["net"] not in own and inside(poly, np.array([(v["x"], v["y"])]))[0]:
                bad.append(f"{ch} guard: {v['net']} via at ({v['x']}, {v['y']})")
        sj = [p for p in _pads_on("U803", f"{ch}_SJ")]
        assert len(sj) == 1
    s1, s2 = _pads_on("U803", "PD1_SJ")[0], _pads_on("U803", "PD2_SJ")[0]
    if math.dist((s1["x"], s1["y"]), (s2["x"], s2["y"])) < 2.0:
        bad.append("the two summing junctions' pins under 2 mm apart")
    split = b["fps"]["NT301"]["x"]
    for ref in ("R502", "R507"):
        for p in b["fps"][ref]["pads"]:
            if abs(p["x"] - split) < 0.5 + max(p["w"], p["h"]) / 2 + 0.15:
                bad.append(f"{ref} pad {p['num']} over the split")
    assert not bad, "\n".join(bad)


BUCK_OUT_MM = 1.0    # C110's pads to U103's VOS (pin 3) and PGND (pin 4), copper to copper
BUCK_CAPS_MM = 8.5   # each 22 uF's +5V0 pad to L101's +5V0 pad, centre to centre
INN_CAP_MM = 3.0     # U104's INN pins (5, 6) to a 4.7 uF's +5V0 pad, copper to copper, across the +5V0 fill they share (C115 stands 2.7 mm off, its GND pad toward PGND)
NEG_CAP_MM = 5.0     # D102's anode pad to a -14 V capacitor's pad, centre to centre


def test_switcher_capacitors_in_their_loops():
    """(Review I-6, I-7) The buck (U103) has three 22 uF on +5V0, the first (C110) against VOS and
    PGND, each within BUCK_CAPS_MM of L101's output pad; the boost/inverter (U104) has a 4.7 uF at its
    INN pins and two -14 V capacitors at D102's anode, each capacitor's ground pad with its own via."""
    b = board("hub")
    bad = []
    caps = [r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"].startswith("22u")
            and {p["net"] for p in fp["pads"]} == {"+5V0", "GND"}]
    if len(caps) < 3:
        bad.append(f"buck output capacitors: {caps}")
    if _gap(_pads_on("C110", "+5V0")[0], _pad("U103", "3")) > BUCK_OUT_MM or \
            _gap(_pads_on("C110", "GND")[0], _pad("U103", "4")) > BUCK_OUT_MM:
        bad.append("C110 not against VOS and PGND")
    lp = _pads_on("L101", "+5V0")[0]
    for r in caps:
        p = _pads_on(r, "+5V0")[0]
        if math.dist((p["x"], p["y"]), (lp["x"], lp["y"])) > BUCK_CAPS_MM:
            bad.append(f"{r} {math.dist((p['x'], p['y']), (lp['x'], lp['y'])):.1f} mm from L101's output")
    inn = [_pad("U104", n) for n in ("5", "6")]
    near = [r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"].startswith("4.7u")
            and {p["net"] for p in fp["pads"]} == {"+5V0", "GND"}
            and min(_gap(_pads_on(r, "+5V0")[0], q) for q in inn) <= INN_CAP_MM]
    if not near:
        bad.append("no 4.7 uF at U104's INN pins")
    an = _pads_on("D102", "-14V")[0]
    neg = [r for r, fp in b["fps"].items() if r.startswith("C") and {p["net"] for p in fp["pads"]} == {"-14V", "GND"}
           and math.dist((_pads_on(r, "-14V")[0]["x"], _pads_on(r, "-14V")[0]["y"]), (an["x"], an["y"])) <= NEG_CAP_MM]
    if len(neg) < 2:
        bad.append(f"-14 V capacitors at D102: {neg}")
    for r in caps + near + neg:
        g = _pads_on(r, "GND")[0]
        if not _via_near("GND", g["x"], g["y"], GROUND_VIA_MM):
            bad.append(f"{r}: no ground via")
    assert not bad, "\n".join(bad)


# A phantom feed's shunt and sense amplifier from its XLR's pins: the mic's own front end (its RF
# network, protection, blocking capacitors and feed resistors) fills the first 30 to 40 mm behind its
# jack, and the sense block stands next (gen_pcb.hub_plan: its mic's front third, y 21 to 66).
PHANTOM_MM = 50.0


def test_analog_regulators_and_phantom_sense_on_the_analog_side():
    """(Review I-4, I-5) The analog linear regulators (U105 to U108, the lever's U902) stand on the analog side with
    their grounds on AGND; each phantom feed's shunt and INA181 stand on the analog side within
    PHANTOM_MM of its XLR, their outputs' dividers on the digital side."""
    b = board("hub")
    split = b["fps"]["NT301"]["x"]
    bad = []
    for ref in ("U105", "U106", "U107", "U108", "U902"):
        fp = b["fps"][ref]
        if any(p["x"] >= split - 0.5 for p in fp["pads"]):
            bad.append(f"{ref} not on the analog side")
        if {p["net"] for p in fp["pads"] if p["num"] in ("4", "9")} != {"AGND"}:
            bad.append(f"{ref}'s ground pins not on AGND")
    for xlr, refs, out in (("J701", ("R701", "U701"), ("R704", "R725", "C706")),
                           ("J702", ("R713", "U703"), ("R716", "R726", "C719"))):
        pins = b["fps"][xlr]["pads"]
        for ref in refs:
            d = min(math.dist((p["x"], p["y"]), (q["x"], q["y"])) for p in b["fps"][ref]["pads"] for q in pins)
            if d > PHANTOM_MM or any(p["x"] >= split for p in b["fps"][ref]["pads"]):
                bad.append(f"{ref} {d:.1f} mm from {xlr}")
        for ref in out:
            if any(p["x"] <= split for p in b["fps"][ref]["pads"]):
                bad.append(f"{ref} not on the digital side")
    assert not bad, "\n".join(bad)


XTAL_MM = 7.0       # the RP2354A's XIN or XOUT pin to the crystal's or its resistor's pad
XTAL_CAP_MM = 3.0   # a crystal pad to its load capacitor's pad, copper to copper
CORE_CAP_MM = 6.0   # VREG_FB (pin 50) to the core supply's 4.7 uF (C215), centre to centre


def test_crystal_and_core_regulator_at_their_pins():
    """(Review M-1, M-5) The crystal and its series resistor stand at XIN and XOUT, each load
    capacitor at its crystal pad, with no via on the crystal's nets; the core regulator's output
    capacitor stands at VREG_FB and its inductor."""
    b = board("hub")
    bad = []
    pin = {p["net"]: p for p in b["fps"]["U201"]["pads"] if p["net"] in ("MCU_XIN", "MCU_XOUT")}
    for ref, net in (("Y201", "MCU_XIN"), ("R202", "MCU_XOUT")):
        p = _pads_on(ref, net)[0]
        if math.dist((p["x"], p["y"]), (pin[net]["x"], pin[net]["y"])) > XTAL_MM:
            bad.append(f"{ref} far from its pin")
    for cap, net in (("C217", "MCU_XIN"), ("C218", "MCU_XTAL")):
        if _gap(_pads_on(cap, net)[0], _pads_on("Y201", net)[0]) > XTAL_CAP_MM:
            bad.append(f"{cap} far from Y201")
    for net in ("MCU_XIN", "MCU_XOUT", "MCU_XTAL"):
        if _net_copper(net)[1]:
            bad.append(f"{net} has vias")
    fb = _pad("U201", "50")
    c = _pads_on("C215", "+1V1")[0]
    if fb["net"] != "+1V1" or math.dist((fb["x"], fb["y"]), (c["x"], c["y"])) > CORE_CAP_MM:
        bad.append(f"C215 {math.dist((fb['x'], fb['y']), (c['x'], c['y'])):.1f} mm from VREG_FB")
    assert not bad, "\n".join(bad)


TEST_POINT_NETS = {"VBUS", "+5V0", "+14V", "-14V", "+12V_A", "-12V_A", "+12V_PH", "+5V_A", "+3V3", "+1V1",
                   "AGND", "GND", "ADC_CONVST", "ADC_CS", "ADC_SCLK_A", "ADC_BUSY", "ADC_RESET", "ADC_DOUTA",
                   "TICK_RX", "LINK_TX", "PD1_TIA", "PD2_TIA", "BOOTH_5V", "BUTTON_LEVEL", "AMB_5V",
                   "MCU_RUN"}
# The AGND and GND test points from the star point: a pair either side of the split just past the
# corridor's front end (gen_pcb.hub_plan), 8.9 mm from NT301, so a probe's clip and tip reach both.
PROBE_PAIR_MM = 10.0


def test_test_points_and_fiducials():
    """(Review M-6, M-7) A test point on every rail, the ADC's control lines, the link and the TIA's
    outputs (TEST_POINT_NETS), an AGND and GND pair within PROBE_PAIR_MM of the star point; and at
    least three board-only fiducials, not in a line."""
    b = board("hub")
    tps = {fp["pads"][0]["net"]: fp for r, fp in b["fps"].items() if r.startswith("TP")}
    assert TEST_POINT_NETS <= set(tps), sorted(TEST_POINT_NETS - set(tps))
    star = b["fps"]["NT301"]
    for net in ("AGND", "GND"):
        assert math.dist((tps[net]["x"], tps[net]["y"]), (star["x"], star["y"])) <= PROBE_PAIR_MM, net
    fids = [fp for fp in b["fps"].values() if fp["lib_id"].startswith("Fiducial:")]
    assert len(fids) >= 3 and all(fp["board_only"] for fp in fids), len(fids)
    (x0, y0), (x1, y1), (x2, y2) = [(fp["x"], fp["y"]) for fp in fids[:3]]
    assert abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)) / 2 > 1000.0, "the fiducials stand in a line"


@pytest.mark.parametrize("name", ROUTED)
def test_no_dangling_copper(name, tmp_path):
    """(Review M-4) No dangling via or track stub: DRC's via_dangling and track_dangling warnings, which
    route_pcb.py prunes after the router runs."""
    report = run_drc(name, tmp_path)
    dangling = [f"{v['type']}: {[i['description'] for i in v['items']]}" for v in report["violations"]
                if v["type"] in ("via_dangling", "track_dangling")]
    assert not dangling, "\n".join(dangling)



# --------------------------------------------------------------------------------------------------
# The second hardware review's findings (Task 15f; .superpowers/sdd/2026-12-19-wl-xhub/hub-review-2.md)
# --------------------------------------------------------------------------------------------------

def _local_box(pts):
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _mpn(ref) -> str:
    import gen_pcb
    return gen_pcb.read_netlist("hub")[ref].fields.get("MPN", "")


# Each inductor's body, length by width in mm, from its maker's data sheet: the part its MPN names, which
# PCBWay's turnkey assembly buys (review 2's B-1: a 6.3 mm part on a 2.0 mm land).
INDUCTOR_BODY = {
    "B82462G4": (6.3, 6.3),      # TDK B82462G4 data sheet (June 2026) p.3, "Size 6.3 x 6.3 x 3.0"
    "AOTA-B201610": (2.0, 1.6),  # Abracon AOTA-B201610S3R3-101-T, revision A (2024-09-13), p.4
    "SRP3212A": (3.2, 2.5),      # Bourns SRP3212A data sheet, REV. 10/26, p.2
    "LQM21PN": (2.0, 1.25),      # Murata LQM21PN_C0 reference specification JELF243B_0014R-01, p.2
}


# Connectors whose maker's land KiCad's footprint carries under another name (Task 15g, hardware review
# 3's BL-1, a part number for each): MPN -> the footprint it stands on, and why that is its land.
CONNECTOR_LAND = {
    # Adam Tech BHR-XX-VUA, its drawing of 2004-11-16 read 2026-12-25 (parts.md, "The expansion header, J601"):
    # KiCad's generic 2 x 6 box header, key slot by pin 1's row.
    "BHR-12-VUA": "Connector_IDC:IDC-Header_2x06_P2.54mm_Vertical",
    # GCT USB4105-GF-A: KiCad's footprint is drawn for the USB4105 family and lists this part in its tags.
    "USB4105-GF-A": "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal",
}


def _plain(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


# The case (case design section 5, Takachi AUPE, Task 15h): the board stands on standoffs from the
# bottom cover. H301, the case stud, is the one plated hole, on CASE: its metal standoff is the star
# point's one bond to the case (design section 11). Every other mounting hole is unplated, on a nylon
# standoff, with no copper of any net within MOUNT_CLEAR of its center on either outer layer: an M3
# standoff's 5.5 mm hex measures 6.35 mm across its corners (ARITH), inside 6.4 mm.
MOUNT_CLEAR = 3.2


def test_mounting_holes_fit_the_case():
    b = board("hub")
    holes = {r: fp for r, fp in b["fps"].items() if fp["lib_id"].startswith("MountingHole:")}
    plated = sorted(r for r, fp in holes.items() if any(p["type"] != "np_thru_hole" for p in fp["pads"]))
    assert plated == ["H301"], f"plated mounting holes: {plated}"
    assert {p["net"] for p in holes["H301"]["pads"]} == {"CASE"}
    free = sorted(set(holes) - {"H301"})
    assert len(free) >= 3, f"unplated mounting holes: {free}"
    x0, y0, x1, y1 = b["outline"]
    bad = []
    for r in free:
        fp = holes[r]
        c = (fp["x"], fp["y"])
        if not fp["board_only"] or not fp["pads"] or any(p["net"] for p in fp["pads"]):
            bad.append(f"{r}: not a board-only hole without a net")
        if min(c[0] - x0, x1 - c[0], c[1] - y0, y1 - c[1]) < MOUNT_CLEAR:
            bad.append(f"{r}: its standoff overhangs the board's edge")
        for net, layer, w, a, b_ in b["tracks"]:
            if layer in ("F.Cu", "B.Cu") and _on_seg(c, a, b_, MOUNT_CLEAR + w / 2):
                bad.append(f"{r}: {net} track on {layer}")
        for v in b["vias"]:
            if math.dist(c, (v["x"], v["y"])) < MOUNT_CLEAR + v["d"] / 2:
                bad.append(f"{r}: {v['net']} via")
        for ref, other in b["fps"].items():
            for p in other["pads"]:
                if ref != r and p["net"] and math.dist(c, (p["x"], p["y"])) < MOUNT_CLEAR + max(p["w"], p["h"]) / 2:
                    bad.append(f"{r}: {ref} pad {p['num']}")
        for z in b["zones"]:
            for layer, poly in z["fill"]:
                if layer in ("F.Cu", "B.Cu") and len(poly) and \
                        (np.hypot(poly[:, 0] - c[0], poly[:, 1] - c[1]) < MOUNT_CLEAR).any():
                    bad.append(f"{r}: {z['net']} fill on {layer}")
    assert not bad, "\n".join(bad)


def test_lands_fit_the_parts_ordered():
    """(Review 2's B-1) Every inductor's MPN is one whose body INDUCTOR_BODY gives from its data sheet,
    and its courtyard holds that body; every connector with an MPN stands on a footprint named for that
    part (or on the land CONNECTOR_LAND gives it), and each inductor's and connector's courtyard holds its own drawn body (F.Fab)."""
    b = board("hub")
    bad = []
    for ref, fp in sorted(b["fps"].items()):
        if not re.match(r"^[LJ]\d", ref):
            continue
        cx0, cy0, cx1, cy1 = _local_box(fp["courtyard_local"])
        if fp["fab_local"]:
            fx0, fy0, fx1, fy1 = _local_box(fp["fab_local"])
            if fx0 < cx0 - 1e-6 or fy0 < cy0 - 1e-6 or fx1 > cx1 + 1e-6 or fy1 > cy1 + 1e-6:
                bad.append(f"{ref}: its drawn body overhangs its courtyard")
        mpn = _mpn(ref).split(" ")[0]
        if ref.startswith("L"):
            body = next((v for k, v in INDUCTOR_BODY.items() if mpn.startswith(k)), None)
            if body is None:
                bad.append(f"{ref}: MPN {mpn!r} has no body from its data sheet (INDUCTOR_BODY)")
                continue
            court = sorted((cx1 - cx0, cy1 - cy0))
            if court[0] < min(body) or court[1] < max(body):
                bad.append(f"{ref}: courtyard {court[1]:.2f} x {court[0]:.2f} mm for a {body[0]} x {body[1]} mm {mpn}")
        elif mpn in CONNECTOR_LAND:
            if fp["lib_id"] != CONNECTOR_LAND[mpn]:
                bad.append(f"{ref}: MPN {mpn} on {fp['lib_id']}, its land is {CONNECTOR_LAND[mpn]}")
        elif mpn and _plain(mpn) not in _plain(fp["lib_id"]):
            bad.append(f"{ref}: MPN {mpn} on {fp['lib_id']}")
    assert not bad, "\n".join(bad)


# Each exposed pad's vias, by footprint: the RP2354A's 3 x 3 (review 2's N-1; hub_lib.RP2350_VIAS), the
# TPS7A49/TPS7A30's six (hub_lib.DGN_VIAS), the TPS65131's 3 x 3 at 0.975 mm (TI's RGE land pattern
# example 4219013/A, SLVS493E, April 2022: KiCad's ThermalVias footprint's, hub_lib.RGE_VIAS since
# Task 15g, with its paste windows off them).
EP_VIA_COUNT = {"QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm_RP2350Vias": 9,
                "HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm_TIVias": 6,
                "VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm_PasteOffVias": 9}


def test_exposed_pads_have_their_vias():
    """(Review 2's N-1, N-23) Every IC's exposed pad (a pad at least 1 mm square at the part's center)
    has the number of through vias EP_VIA_COUNT states for its footprint, each on its net and inside
    the pad or the copper area of the same number round it (TI's DGN land: two in the pad, four in
    the area beyond it)."""
    b = board("hub")
    bad, seen = [], set()
    for ref, fp in sorted(b["fps"].items()):
        eps = [p for p in fp["pads"] if p["type"] == "smd" and len(fp["pads"]) > 4 and min(p["w"], p["h"]) >= 1.0
               and math.hypot(*p["local"]) < 0.6]
        for ep in eps:
            name = fp["lib_id"].split(":")[1]
            seen.add(name)
            want = EP_VIA_COUNT.get(name)
            copper = [c for c in fp["pads"] if c["type"] == "smd" and c["num"] == ep["num"]]
            vias = [q for q in fp["pads"] if q["type"] == "thru_hole" and q["num"] == ep["num"]
                    and any(abs(q["local"][0] - c["local"][0]) <= c["w"] / 2 and abs(q["local"][1] - c["local"][1]) <= c["h"] / 2
                            for c in copper)]
            if want is None or len(vias) != want or any(q["net"] != ep["net"] for q in vias):
                bad.append(f"{ref} ({name}): {len(vias)} vias in its exposed pad, {want} stated")
    assert {"QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm_RP2350Vias", "HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm_TIVias"} <= seen, seen
    assert not bad, "\n".join(bad)


PASTE_HOLE_MM = 0.1  # a paste window's edge from a via's hole (the builder's call)


def test_paste_windows_off_vias():
    """(Review 3's M-11) No paste window of any part's land lies over or beside a via's hole in that
    land: solder printed on an open via wicks down it and leaves voids under the pad (the TPS65131's
    stock footprint had nine 0.61 mm windows on its nine vias). A window keeps PASTE_HOLE_MM off the
    hole's edge; it may print on the via's ring (Raspberry Pi's RP2350A land does, by 0.02 mm)."""
    b = board("hub")
    bad, windows = [], 0
    for ref, fp in sorted(b["fps"].items()):
        vias = [q for q in fp["pads"] if q["type"] == "thru_hole" and q["w"] < 1.0]
        for w in (q for q in fp["pads"] if q["type"] == "smd" and q["layers"] == ("F.Paste",)):
            windows += 1
            (wx, wy), hw, hh = w["local"], w["w"] / 2, w["h"] / 2
            for v in vias:
                vx, vy = v["local"]
                dx, dy = max(abs(vx - wx) - hw, 0.0), max(abs(vy - wy) - hh, 0.0)
                if math.hypot(dx, dy) < v["drill"] / 2 + PASTE_HOLE_MM - 1e-6:
                    bad.append(f"{ref}: paste window at {w['local']} over its via at {v['local']}")
    assert windows >= 30, windows
    assert not bad, "\n".join(bad)


def _within(pad, pt, slack=1e-3) -> bool:
    turned = round(pad["angle"]) % 180 == 90
    hw, hh = ((pad["h"], pad["w"]) if turned else (pad["w"], pad["h"]))
    return abs(pt[0] - pad["x"]) <= hw / 2 + slack and abs(pt[1] - pad["y"]) <= hh / 2 + slack


def _on_seg(pt, a, b_, r) -> bool:
    ax, ay, bx, by = *a, *b_
    L2 = (bx - ax) ** 2 + (by - ay) ** 2
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((pt[0] - ax) * (bx - ax) + (pt[1] - ay) * (by - ay)) / L2))
    return math.dist(pt, (ax + t * (bx - ax), ay + t * (by - ay))) <= r


def _touches(pad, seg) -> bool:
    """Whether a track (p0, p1, width) reaches into a pad's copper: its nearest point to the pad's center
    within the pad, widened by half the track's width."""
    (ax, ay), (bx, by), w = seg
    L2 = (bx - ax) ** 2 + (by - ay) ** 2
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((pad["x"] - ax) * (bx - ax) + (pad["y"] - ay) * (by - ay)) / L2))
    return _within(pad, (ax + t * (bx - ax), ay + t * (by - ay)), w / 2)


def _fcu_joined(net, a, z) -> bool:
    """Whether pads `a` and `z` are joined by F.Cu tracks of `net` alone: no via, no other pad, between."""
    segs = [(p0, p1, w) for n, layer, w, p0, p1 in board("hub")["tracks"] if n == net and layer == "F.Cu"]
    todo = [i for i, s in enumerate(segs) if _touches(a, s)]
    seen = set(todo)
    while todo:
        i = todo.pop()
        p0, p1, w = segs[i]
        if _touches(z, segs[i]):
            return True
        for j, (q0, q1, v) in enumerate(segs):
            if j not in seen and any(_on_seg(e, *other, max(w, v) / 2 + 1e-3)
                                     for e, other in ((p0, (q0, q1)), (p1, (q0, q1)), (q0, (p0, p1)), (q1, (p0, p1)))):
                seen.add(j)
                todo.append(j)
    return False


def _core_parts():
    """The RP2354A's core regulator, by role: CIN and COUT (4.7 uF on +3V3 and on +1V1), the inductor."""
    fps = board("hub")["fps"]
    nets = {r: {p["net"] for p in fp["pads"]} for r, fp in fps.items() if fp["sheetfile"] == "mcu.kicad_sch"}
    cin = next(r for r, n in nets.items() if r.startswith("C") and fps[r]["value"] == "4.7u" and n == {"+3V3", "GND"})
    cout = next(r for r, n in nets.items() if r.startswith("C") and fps[r]["value"] == "4.7u" and n == {"+1V1", "GND"})
    ind = next(r for r, n in nets.items() if r.startswith("L") and "MCU_VREG_LX" in n)
    return cin, cout, ind


CORE_PIN_MM = 1.0  # CIN's pads to VREG_VIN (49) and PGND (47), copper to copper; COUT's to the inductor's


def test_core_regulator_as_its_reference_layout():
    """(Review 2's N-2; RP2350 data sheet section 6.3.8, Figure 26) CIN against VREG_VIN and its PGND,
    the switching node on F.Cu alone, COUT against the inductor's output, VREG_FB taken from COUT's pad,
    each of those joins F.Cu with no via, and no In1.Cu copper under the switching node."""
    import gen_pcb
    b = board("hub")
    cin, cout, ind = _core_parts()
    pin = {n: _pad("U201", n) for n in ("47", "48", "49", "50")}
    assert (pin["47"]["net"], pin["48"]["net"], pin["49"]["net"], pin["50"]["net"]) == ("GND", "MCU_VREG_LX", "+3V3", "+1V1")
    lx = _pads_on(ind, "MCU_VREG_LX")[0]
    bad = []
    for a, z, what in ((pin["49"], _pads_on(cin, "+3V3")[0], "CIN to VREG_VIN"),
                       (pin["47"], _pads_on(cin, "GND")[0], "CIN to PGND"),
                       (_pads_on(ind, "+1V1")[0], _pads_on(cout, "+1V1")[0], "COUT to the inductor")):
        if _gap(a, z) > CORE_PIN_MM:
            bad.append(f"{what}: {_gap(a, z):.2f} mm")
    for net, a, z, what in (("+3V3", pin["49"], _pads_on(cin, "+3V3")[0], "VREG_VIN"),
                            ("GND", pin["47"], _pads_on(cin, "GND")[0], "PGND"),
                            ("GND", _pads_on(cin, "GND")[0], _pads_on(cout, "GND")[0], "CIN's and COUT's grounds"),
                            ("MCU_VREG_LX", pin["48"], lx, "VREG_LX"),
                            ("+1V1", _pads_on(ind, "+1V1")[0], _pads_on(cout, "+1V1")[0], "the inductor's output"),
                            ("+1V1", pin["50"], _pads_on(cout, "+1V1")[0], "VREG_FB")):
        if not _fcu_joined(net, a, z):
            bad.append(f"{what} not joined on F.Cu alone")
    if _net_copper("MCU_VREG_LX")[1]:
        bad.append("a via on the switching node")
    # the switching node beyond the pin: the inductor's LX pad and every end of its track outside pin 48
    node = [(lx["x"], lx["y"])] + [e for t_ in _net_copper("MCU_VREG_LX")[0] if t_[1] == "F.Cu"
                                   for e in (t_[3], t_[4]) if not _within(pin["48"], e)]
    cut = [z for z in b["zones"] if z["rule_area"] and "In1.Cu" in z["layers"]
           and all(gen_pcb._inside(np.array(z["pts"]), x, y, 0.0) for x, y in node)]
    if not cut:
        bad.append("no In1.Cu cut-out under the switching node")
    under = [net for net, poly in _fill_under(b["zones"], "In1.Cu") if gen_pcb._inside(poly, lx["x"], lx["y"], 0.0)]
    if under:
        bad.append(f"In1.Cu fill under {ind}'s switching pad: {under}")
    assert not bad, "\n".join(bad)


LDO_CAP_MM = 1.0  # a TPS7A49/TPS7A30's IN (8) and OUT (1) pins to their capacitors' pads, copper to copper


def test_ldo_capacitors_at_their_pins():
    """(Review 2's N-3; SBVS121E section 9.1.3: "as close to the pin as possible, on the same side as the
    device; do not use vias") Each analog regulator's 10 uF input and output capacitors stand within
    LDO_CAP_MM of pins 8 and 1, joined on F.Cu alone, the output capacitor's ground to pin 4 the same."""
    import gen_pcb
    comps = gen_pcb.read_netlist("hub")
    bad = []
    for u in ("U105", "U106", "U107", "U108", "U902"):
        cin, cout = gen_pcb.ldo_caps(comps, u)
        vin, vout = _pad(u, "8")["net"], _pad(u, "1")["net"]
        for pin, cap, net in ((_pad(u, "8"), cin, vin), (_pad(u, "1"), cout, vout), (_pad(u, "4"), cout, "AGND")):
            (cp,) = _pads_on(cap, net)
            if _gap(pin, cp) > LDO_CAP_MM:
                bad.append(f"{u} pin {pin['num']}: {cap} {_gap(pin, cp):.2f} mm")
            if not _fcu_joined(net, pin, cp):
                bad.append(f"{u} pin {pin['num']} to {cap} not on F.Cu alone")
    assert not bad, "\n".join(bad)


# The TPS65131's input capacitor's ground pad to the nearest -14 V capacitor's, and to each one's, center
# to center (review 2's N-6: 16 mm, through the planes)
INVERTER_GROUND_MM = (3.5, 4.5)


def test_inverter_loop_closes_on_top():
    """(Review 2's N-6, I-7's residue) The inverter's hot loop closes on F.Cu: the 4.7 uF at its INN pins
    and the -14 V output capacitors at D102 have their ground pads within INVERTER_GROUND_MM (the
    nearest, then each), joined by F.Cu, not through the planes 16 mm apart."""
    b = board("hub")
    inn = [_pad("U104", n) for n in ("5", "6")]
    cin = min((r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"].startswith("4.7u")
               and {p["net"] for p in fp["pads"]} == {"+5V0", "GND"}),
              key=lambda r: min(_gap(_pads_on(r, "+5V0")[0], q) for q in inn))
    an = _pads_on("D102", "-14V")[0]
    outs = [r for r, fp in b["fps"].items() if r.startswith("C") and {p["net"] for p in fp["pads"]} == {"-14V", "GND"}
            and math.dist((_pads_on(r, "-14V")[0]["x"], _pads_on(r, "-14V")[0]["y"]), (an["x"], an["y"])) <= NEG_CAP_MM]
    assert len(outs) >= 2, outs
    g = _pads_on(cin, "GND")[0]
    far = {r: math.dist((g["x"], g["y"]), (_pads_on(r, "GND")[0]["x"], _pads_on(r, "GND")[0]["y"])) for r in outs}
    bad = []
    if min(far.values()) > INVERTER_GROUND_MM[0]:
        bad.append(f"the nearest -14 V capacitor's ground {min(far.values()):.1f} mm from {cin}'s")
    for r in outs:
        q = _pads_on(r, "GND")[0]
        if far[r] > INVERTER_GROUND_MM[1]:
            bad.append(f"{r}'s ground {far[r]:.1f} mm from {cin}'s")
        if not _fcu_joined("GND", g, q):
            bad.append(f"{r}'s ground not joined to {cin}'s on F.Cu")
    assert not bad, "\n".join(bad)


CMP_NODE_MM = 30.0  # a photodiode comparator's divider node's whole track (review 2's N-7: 87 and 70 mm)
ADC_CORNER_MM = 2.0  # the ADC's corner AVDD pin (48) to its own 1 uF, copper to copper (review 2's N-17)
SMALL_CAP_MM = 2.0   # the buck's 100 nF across VIN and PGND (N-15); an LM74700's VCAP capacitor (N-22)


def test_second_review_minors_at_their_pins():
    """(Review 2's N-7, N-15, N-17, N-22) The comparator dividers' nodes short, their long runs the TIA's
    low-impedance outputs; the ADC's REGCAP2 capacitor against its pin and a 1 uF at its corner AVDD
    pin; a 100 nF straight across the buck's VIN and PGND; each ideal-diode controller's VCAP
    capacitor across its VCAP (1) and EN (3, tied to its anode) pins."""
    b = board("hub")
    bad = []
    for net in ("PD1_CMP", "PD2_CMP"):
        tracks, vias = _net_copper(net)
        length = sum(math.dist(t[3], t[4]) for t in tracks)
        if length > CMP_NODE_MM:
            bad.append(f"{net}: {length:.1f} mm of track, {len(vias)} vias")
    pin48 = _pad("U301", "48")
    caps = [r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"] == "1u"
            and {p["net"] for p in fp["pads"]} == {"+5V_A", "AGND"}]
    near = min(caps, key=lambda r: _gap(pin48, _pads_on(r, "+5V_A")[0]))
    if _gap(pin48, _pads_on(near, "+5V_A")[0]) > ADC_CORNER_MM or not _fcu_joined("+5V_A", pin48, _pads_on(near, "+5V_A")[0]):
        bad.append(f"U301 pin 48: {near} {_gap(pin48, _pads_on(near, '+5V_A')[0]):.2f} mm")
    small = [r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"] == "100n"
             and {p["net"] for p in fp["pads"]} == {"VBUS", "GND"}
             and _gap(_pads_on(r, "VBUS")[0], _pad("U103", "6")) <= SMALL_CAP_MM
             and _gap(_pads_on(r, "GND")[0], _pad("U103", "4")) <= SMALL_CAP_MM]
    if not small:
        bad.append("no 100 nF across U103's VIN (6) and PGND (4)")
    for u in ("U101", "U102"):
        cap = next(r for r, fp in b["fps"].items() if r.startswith("C")
                   and {p["net"] for p in fp["pads"]} == {_pad(u, "1")["net"], _pad(u, "3")["net"]})
        for n in ("1", "3"):
            q = _pads_on(cap, _pad(u, n)["net"])[0]
            if _gap(_pad(u, n), q) > SMALL_CAP_MM:
                bad.append(f"{u} pin {n}: {cap} {_gap(_pad(u, n), q):.2f} mm")
    assert not bad, "\n".join(bad)


THIRD_REVIEW_CAP_MM = 2.0  # review 3's M-1, M-2 and M-12: a supply pin's capacitor, copper to copper
LINK_INPUT_CAP_MM = 6.0   # M-13: the fiber parts' supply-side 10 uF from its inductor's pad (the builder's call)


def test_third_review_minors_at_their_pins():
    """(Review 3's M-1, M-2, M-12, M-13) The ADC's DVDD pin (23) and its corner AVDD pin (1) each with
    a 1 uF of its own supply within THIRD_REVIEW_CAP_MM, joined to the pin on F.Cu alone (DVDD's was
    19.2 mm of track away); the TPS7A20's (U109) input (1) and output (5) and the ambient load switch's
    (U1001) output (6, both capacitors) within THIRD_REVIEW_CAP_MM; and each fiber part's supply a
    10 uF on each side of its 1 uH (AV02-4369EN Figure 2), the new one within LINK_INPUT_CAP_MM of
    the inductor's supply-side pad."""
    b = board("hub")
    bad = []
    for pin, net in (("23", "+3V3"), ("1", "+5V_A")):
        p = _pad("U301", pin)
        assert p["net"] == net
        caps = [r for r, fp in b["fps"].items() if r.startswith("C") and fp["value"] == "1u"
                and {q["net"] for q in fp["pads"]} == {net, "AGND"}]
        near = min(caps, key=lambda r: _gap(p, _pads_on(r, net)[0]))
        q = _pads_on(near, net)[0]
        if _gap(p, q) > THIRD_REVIEW_CAP_MM or not _fcu_joined(net, p, q):
            bad.append(f"U301 pin {pin} ({net}): {near} {_gap(p, q):.2f} mm, F.Cu {_fcu_joined(net, p, q)}")
    by_net = _hub_net_pads()
    for ic, pin, want in (("U109", "1", 1), ("U109", "5", 1), ("U1001", "6", 2)):
        p = _pad(ic, pin)
        caps = sorted(_gap(p, q) for r, q in by_net[p["net"]] if r.startswith("C")
                      and {x["net"] for x in b["fps"][r]["pads"]} == {p["net"], "GND"})
        if len(caps) < want or caps[want - 1] > THIRD_REVIEW_CAP_MM:
            bad.append(f"{ic} pin {pin} ({p['net']}): capacitors at {[round(c, 2) for c in caps]} mm")
    for local in ("LINK_VCCR", "LINK_VCCT"):
        ind = next(r for r, q in by_net[local] if r.startswith("L"))
        feed = next(q for q in b["fps"][ind]["pads"] if q["net"] == f"{local}_IN")
        for net in (local, f"{local}_IN"):
            caps = [q for r, q in by_net[net] if r.startswith("C") and b["fps"][r]["value"] == "10u"
                    and {x["net"] for x in b["fps"][r]["pads"]} == {net, "GND"}]
            if len(caps) != 1:
                bad.append(f"{net}: {len(caps)} 10 uF to GND")
            elif net.endswith("_IN") and _gap(feed, caps[0]) > LINK_INPUT_CAP_MM:
                bad.append(f"{net}: its 10 uF {_gap(feed, caps[0]):.2f} mm from {ind}")
    assert not bad, "\n".join(bad)


CLAMP_MM = 6.0  # a phantom feed's clamp to the nearest part on its node, copper to copper


def test_fourth_review_minors():
    """(Review 4's m-1, m-3, m-5, I-1) Only CASE's copper within board_rules.STUD_KEEP of the case stud
    on the outer layers; the PCA9615's cable-side supply (U1002 pin 10) and each mic's INA181 supply
    (U701, U703 pin 6) with a 100 nF of its own within THIRD_REVIEW_CAP_MM, no capacitor counted
    twice; and each phantom feed's clamp on the analog side, its cathode within CLAMP_MM of the shunt
    or the sense amplifier."""
    b = board("hub")
    stud = b["fps"]["H301"]
    c = (stud["x"], stud["y"])
    keep = board_rules.STUD_KEEP
    bad = [f"{net} track on {layer} by H301" for net, layer, w, a, b_ in b["tracks"]
           if net != "CASE" and layer in ("F.Cu", "B.Cu") and _on_seg(c, a, b_, keep + w / 2 - 0.01)]
    bad += [f"{v['net']} via by H301" for v in b["vias"]
            if v["net"] != "CASE" and math.dist(c, (v["x"], v["y"])) < keep + v["d"] / 2 - 0.01]
    used = set()
    for ic, pin, net, ground in (("U1002", "10", "AMB_5V", "GND"), ("U701", "6", "+5V_A", "AGND"),
                                 ("U703", "6", "+5V_A", "AGND")):
        p = _pad(ic, pin)
        assert p["net"] == net, (ic, p)
        near = min((r for r, fp in b["fps"].items() if r.startswith("C") and r not in used and fp["value"] == "100n"
                    and {q["net"] for q in fp["pads"]} == {net, ground}), key=lambda r: _gap(p, _pads_on(r, net)[0]))
        used.add(near)
        d = _gap(p, _pads_on(near, net)[0])
        if d > THIRD_REVIEW_CAP_MM:
            bad.append(f"{ic} pin {pin}: {near} {d:.2f} mm")
    split = b["fps"]["NT301"]["x"]
    for mic, ina in (("MIC1", "U701"), ("MIC2", "U703")):
        node = f"{mic}_PH"
        clamps = [r for r, fp in b["fps"].items() if r.startswith("D") and {q["net"] for q in fp["pads"]} == {node, "AGND"}]
        assert len(clamps) == 1, (node, clamps)
        k = _pads_on(clamps[0], node)[0]
        d = min(_gap(k, q) for r in b["fps"] if r[0] in "RU" for q in _pads_on(r, node))
        if d > CLAMP_MM or any(q["x"] >= split for q in b["fps"][clamps[0]]["pads"]):
            bad.append(f"{node}: {clamps[0]} {d:.1f} mm from its feed")
    assert not bad, "\n".join(bad)


def test_booth_face_connector_has_its_room():
    """(Review 2's N-4) The booth's face sockets, panel-mounted (gen_pcb.BOOTH_FACE), have a room
    BOOTH_ROOM wide and BOOTH_DEPTH deep behind the front edge that no part reaches, between the panel
    connectors either side, and its harness header J901 stands just behind that room, every pin inside
    its width (the header's body may reach behind J805, whose courtyard it clears)."""
    import gen_pcb
    b = board("hub")
    y0 = b["outline"][1]
    front = sorted(bx for bx in (courtyard_box(fp) for fp in b["fps"].values() if fp["courtyard_local"])
                   if bx[1] < y0 + gen_pcb.BOOTH_DEPTH)
    gaps, right = [], front[0][2]
    for bx in front[1:]:
        if bx[0] - right >= gen_pcb.BOOTH_ROOM - 1e-6:
            gaps.append((right, bx[0]))
        right = max(right, bx[2])
    j = courtyard_box(b["fps"]["J901"])
    pins = [p["x"] for p in b["fps"]["J901"]["pads"] if p["num"].isdigit()]
    assert len(pins) == 9
    rooms = [(x0, x1) for x0, x1 in gaps if x0 <= min(pins) and max(pins) <= x1]
    assert rooms, f"no {gen_pcb.BOOTH_ROOM} mm room at the front with J901 behind it: {gaps}"
    # behind J805's courtyard too, since the 9-pin header's body reaches behind it: 3 mm, not the 8-pin one's 2
    assert y0 + gen_pcb.BOOTH_DEPTH <= j[1] <= y0 + gen_pcb.BOOTH_DEPTH + 3.0, j


# --------------------------------------------------------------------------------------------------
# The booth pass before the order (design section 5.6; XH-061, XH-062)
# --------------------------------------------------------------------------------------------------

RELIEF_MM = 0.25     # the widest track that joins an 0402's pad on a plane
SMALL_PAD_MM = 0.75  # an 0402's pad at most, either way
PLANES = {"GND", "+3V3"}


def test_small_parts_at_the_mcu_keep_thermal_relief():
    """(XH-062) No pad of the 0402s round the RP2354A is tied to a plane by wide copper: each track that
    ends in one on GND or +3V3 is RELIEF_MM wide at most, and no fill on its own layer covers it."""
    b = board("hub")
    refs = [r for r, fp in b["fps"].items() if re.fullmatch(r"C2(0\d|1[0-8])|R201|R213|R214", r)
            and all(max(p["w"], p["h"]) <= SMALL_PAD_MM for p in fp["pads"])]
    assert len(refs) >= 15, refs
    bad = set()
    for r in refs:
        for p in (p for p in b["fps"][r]["pads"] if p["net"] in PLANES):
            bad |= {f"{r}.{p['num']} ({net}): a {w} mm track" for net, layer, w, p0, p1 in b["tracks"]
                    if layer == "F.Cu" and net == p["net"] and w > RELIEF_MM + 1e-6 and _touches(p, (p0, p1, w))}
            bad |= {f"{r}.{p['num']} ({p['net']}): under a solid fill" for z in filled("hub") if z["net"] == p["net"]
                    for layer, poly in z["fill"] if layer == "F.Cu" and inside(poly, np.array([[p["x"], p["y"]]])).any()}
    assert not bad, "\n".join(sorted(bad))


SERIES_MM = 8.0  # a source resistor's MCU-side pad from its pin, centre to centre


def test_the_series_resistors_stand_at_the_mcu():
    """(XH-061) R213 and R214, in CONVST and the ADC's clock, stand within SERIES_MM of the pins that drive
    them: a source resistor far down the line would damp nothing."""
    by_net = _hub_net_pads()
    for ref, net in (("R213", "CONVST"), ("R214", "ADC_SCLK")):
        at = {r: p for r, p in by_net[net]}
        assert {"U201", ref} <= set(at), (net, sorted(at))
        d = math.dist((at["U201"]["x"], at["U201"]["y"]), (at[ref]["x"], at[ref]["y"]))
        assert d <= SERIES_MM, f"{ref} {d:.1f} mm from the MCU's {net} pin"


# The air sensor's board is 12 mm wide: its name is two lines, the first beside it (test_small_boards.py).
NAMES = {"hub": "wl-xmultitap rev A", "amb": "wl-xmultitap ambient rev B", "air": "air rev A", "standin": "wl-xmultitap stand-in rev A"}


@pytest.mark.parametrize("name", BOARDS)
def test_each_board_carries_its_name(name):
    """One front silkscreen line with the board's name and revision, inside the outline, clear of every part
    and via."""
    tree = parse_sexpr((HARDWARE / name / f"{name}.kicad_pcb").read_text())
    lines = [g for g in kids(tree, "gr_text") if kid(g, "layer")[1] == "F.SilkS" and re.search(r"rev [A-Z]$", g[1])]
    assert [g[1] for g in lines] == [NAMES[name]]
    x, y = (float(v) for v in kid(lines[0], "at")[1:3])
    size = float(kid(kid(kid(lines[0], "effects"), "font"), "size")[1])
    w, h = size * len(NAMES[name]) / 2, size / 2 + 0.2  # KiCad's stroke letters are at most their size wide
    box = (x - w, y - h, x + w, y + h)
    b = board(name)
    x0, y0, x1, y1 = b["outline"]
    assert x0 <= box[0] and y0 <= box[1] and box[2] <= x1 and box[3] <= y1, box
    hit = [r for r, fp in b["fps"].items() if fp["courtyard_local"] for c in [courtyard_box(fp)]
           if c[0] < box[2] and c[2] > box[0] and c[1] < box[3] and c[3] > box[1]]
    hit += [f"via {v['x']}, {v['y']}" for v in b["vias"] if box[0] < v["x"] < box[2] and box[1] < v["y"] < box[3]]
    assert not hit, hit
