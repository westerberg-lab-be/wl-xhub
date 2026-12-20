"""Place the three boards (the plan's Task 15): the hub, the ambient light sensor's board and the
stand-in's adapter. Every part comes from the schematic's own netlist (kicad-cli exports it), each pad
on the net the schematic gives it, so the board cannot disagree with the schematic about a net.

    python3 hardware/gen/gen_pcb.py hub --out PLACED.kicad_pcb     # one board, placed, not routed

The placement is code, as wl-shook's and wl-sync's are: the panel parts and the ICs at the places
written here (the floor plan, below), and every other part put by `Placer`, which takes the parts one
at a time, most-connected first, and puts each at the free spot of its block nearest the pads it
joins. Two runs give the same board byte for byte. route_pcb.py routes what this places and writes
the committed board; tests/test_layout.py holds the committed board's parts to this placement.

The floor plan of the hub (design sections 10 and 11; the plan's Task 15):
- Every panel connector on the front edge (y = 0), its mating face out: the two XLR, the five BNC,
  the booth connector's header, the ambient cable's RJ45, the two Versatile Link ports and the two ST
  ports, in that order from the left. Their bodies' fronts sit on the edge.
- The analog half on the left, over a solid AGND plane: the mic front ends behind the XLR, the BNC
  front ends behind the BNC, the ADC at the half's right edge. The digital and power half on the
  right, over GND. The split runs just right of the booth connector's header (whose analog pins,
  LEVER_POS and AGND, are at its right end), so the whole header stands over AGND.
- The layers (the PI's ruling of 2026-12-19, Task 15b): In1.Cu is the solid ground plane, AGND and
  GND side by side, meeting only at NT301, the star point, beside the ADC; NT302 joins the case there
  too, with H301, the case stud. In2.Cu carries the supplies as fills: +12V_A under the analog half,
  +5V_A under the ADC's corner, +3V3 under the digital half. B.Cu carries -12V_A as a fill over the
  analog area. The analog area is also a rule area (ANALOG): no digital net's track or via enters
  it (board_rules.py, held by DRC and by tests/test_layout.py). Signals route on F.Cu and B.Cu only.
- The switching regulators and their inductors in the rear right corner, the farthest point from
  the mic inputs, their power pins joined by local F.Cu fills (switcher_fills); the analog linear
  regulators just right of the split, their outputs a short way from the analog fills.
- Rear edge: the NP-F bays' one connector, the USB-C port, and the status LED with its switch. No
  LED on the front edge (design section 10: none toward the animal or the sensors).
"""

from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import board_rules  # noqa: E402
import kicad_pcb as kp  # noqa: E402

HARDWARE = HERE.parent
PLANE_NETS = {"GND", "AGND"}  # reached through the inner planes, not by placement


# -- the netlist ---------------------------------------------------------------------------------
@dataclass
class Comp:
    ref: str
    value: str
    lib: str
    mod: str
    sch_path: str
    sheetname: str
    sheetfile: str
    dnp: bool
    pads: dict[str, str] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)  # the symbol's own fields (MPN, Note, ...)


def read_netlist(board: str) -> dict[str, Comp]:
    """Every part of `board`'s schematic, from kicad-cli's own netlist export."""
    sch = HARDWARE / board / f"{board}.kicad_sch"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "net.xml"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(sch)],
                       check=True, capture_output=True)
        root = ET.parse(out).getroot()
    comps: dict[str, Comp] = {}
    for c in root.iter("comp"):
        lib, mod = c.findtext("footprint").split(":")
        sp = c.find("sheetpath")
        names = sp.get("names")
        props = {p.get("name"): p.get("value") for p in c.iter("property")}
        fields = {f.get("name"): f.text or "" for f in c.iter("field")
                  if f.get("name") not in ("Footprint", "Datasheet", "Description")}
        comps[c.get("ref")] = Comp(
            ref=c.get("ref"), value=c.findtext("value"), lib=lib, mod=mod,
            sch_path=sp.get("tstamps") + c.findtext("tstamps"),
            sheetname=names, sheetfile=props.get("Sheetfile", f"{board}.kicad_sch"),
            dnp="dnp" in props, fields=fields)
    for n in root.iter("net"):
        name = n.get("name")
        # A pin the schematic leaves unconnected still has KiCad's own net, "unconnected-(...)",
        # and the board carries it too, or the parity check reports the pad as missing its net.
        for nd in n.iter("node"):
            comps[nd.get("ref")].pads[nd.get("pin")] = name
    assert comps, f"{sch}: the netlist holds no parts"
    return comps


# -- footprint geometry --------------------------------------------------------------------------
_GEOM: dict[tuple[str, str], tuple] = {}


def geometry(lib: str, mod: str) -> tuple[tuple[float, float, float, float], dict[str, list[tuple[float, float]]]]:
    """(courtyard box in the footprint's frame, {pad: [local positions]})."""
    key = (lib, mod)
    if key not in _GEOM:
        box = kp.footprint_courtyard_bbox(lib, mod)
        pads = {k: [(x, y) for x, y, _ in v] for k, v in kp.footprint_pads(lib, mod).items()}
        if box is None:  # a net tie draws none: its pads, and 0.25 mm round them
            xs, ys = [], []
            for child in kp._split_children(kp.extract_footprint(lib, mod)):
                if kp._child_tag(child) != "pad":
                    continue
                x, y, _ = kp._child_at(child)
                m = re.search(r"\(size ([-\d.]+) ([-\d.]+)\)", child)
                r = max(float(m.group(1)), float(m.group(2))) / 2 + 0.25
                xs += [x - r, x + r]
                ys += [y - r, y + r]
            assert xs, f"{lib}:{mod} draws no courtyard and has no pads"
            box = (min(xs), min(ys), max(xs), max(ys))
        _GEOM[key] = (box, pads)
    return _GEOM[key]


def placed_box(box, x, y, rot):
    pts = [kp.place_point(x, y, rot, bx, by) for bx in (box[0], box[2]) for by in (box[1], box[3])]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


# -- the placer ----------------------------------------------------------------------------------
class Placer:
    """Greedy placement on a raster of the board. A part is put where its pads' nets are nearest the
    pads already placed on them; the planes' nets do not count (a via reaches them anywhere)."""

    RES = 0.25  # mm a cell
    STEP = 0.5  # mm between candidate positions

    def __init__(self, comps: dict[str, Comp], width: float, height: float, margin: float, edge: float = 1.0,
                 margins: dict[str, float] | None = None):
        """`margin`: the room kept round each part for its tracks and vias; `margins` raises it for
        named parts (a fine-pitch IC, whose pads fan out through vias)."""
        self.comps, self.w, self.h, self.margin, self.edge = comps, width, height, margin, edge
        self.margins = margins or {}
        self.occ = np.zeros((int(math.ceil(height / self.RES)), int(math.ceil(width / self.RES))), np.int32)
        self.at: dict[str, tuple[float, float, float]] = {}
        self.net_pads: dict[str, list[tuple[float, float]]] = {}

    def _cells(self, box):
        x0, y0, x1, y1 = box
        return (max(0, int(math.floor(y0 / self.RES))), max(0, int(math.floor(x0 / self.RES))),
                min(self.occ.shape[0], int(math.ceil(y1 / self.RES))), min(self.occ.shape[1], int(math.ceil(x1 / self.RES))))

    def _mark(self, ref, box):
        m = self.margins.get(ref, self.margin)
        r0, c0, r1, c1 = self._cells((box[0] - m, box[1] - m, box[2] + m, box[3] + m))
        self.occ[r0:r1, c0:c1] += 1

    def fix(self, ref: str, x: float, y: float, rot: float = 0) -> None:
        assert ref not in self.at, f"{ref} placed twice"
        c = self.comps[ref]
        box, pads = geometry(c.lib, c.mod)
        self.at[ref] = (round(x, 3), round(y, 3), rot)
        self._mark(ref, placed_box(box, x, y, rot))
        for num, net in c.pads.items():
            if net in PLANE_NETS:
                continue
            for lx, ly in pads.get(num, []):
                self.net_pads.setdefault(net, []).append(kp.place_point(x, y, rot, lx, ly))

    def _connections(self, ref: str) -> int:
        return sum(1 for net in set(self.comps[ref].pads.values()) if net in self.net_pads)

    def place_free(self, regions: dict[str, tuple[float, float, float, float]]) -> None:
        """Place every part in `regions` (ref -> the rectangle it must lie inside)."""
        todo = sorted(regions)
        while todo:
            ref = max(todo, key=lambda r: (self._connections(r), len(self.comps[r].pads), -todo.index(r)))
            todo.remove(ref)
            self._place_one(ref, regions[ref])

    def _place_one(self, ref: str, region) -> None:
        c = self.comps[ref]
        box, pads = geometry(c.lib, c.mod)
        sat = np.zeros((self.occ.shape[0] + 1, self.occ.shape[1] + 1), np.int64)
        sat[1:, 1:] = self.occ.cumsum(0).cumsum(1)
        best = None
        rx0, ry0, rx1, ry1 = region
        rx0, ry0 = max(rx0, self.edge), max(ry0, self.edge)
        rx1, ry1 = min(rx1, self.w - self.edge), min(ry1, self.h - self.edge)
        for rot in (0, 90, 180, 270):
            pb = placed_box(box, 0, 0, rot)
            xs = np.arange(math.ceil((rx0 - pb[0]) / self.STEP) * self.STEP, rx1 - pb[2] + 1e-9, self.STEP)
            ys = np.arange(math.ceil((ry0 - pb[1]) / self.STEP) * self.STEP, ry1 - pb[3] + 1e-9, self.STEP)
            if not len(xs) or not len(ys):
                continue
            X, Y = np.meshgrid(xs, ys)
            X, Y = X.ravel(), Y.ravel()
            r0 = np.floor((Y + pb[1]) / self.RES).astype(int)
            c0 = np.floor((X + pb[0]) / self.RES).astype(int)
            r1 = np.ceil((Y + pb[3]) / self.RES).astype(int)
            c1 = np.ceil((X + pb[2]) / self.RES).astype(int)
            r0, c0 = np.clip(r0, 0, self.occ.shape[0]), np.clip(c0, 0, self.occ.shape[1])
            r1, c1 = np.clip(r1, 0, self.occ.shape[0]), np.clip(c1, 0, self.occ.shape[1])
            used = sat[r1, c1] - sat[r0, c1] - sat[r1, c0] + sat[r0, c0]
            ok = used == 0
            if not ok.any():
                continue
            X, Y = X[ok], Y[ok]
            cost = np.zeros(len(X))
            for num, net in c.pads.items():
                if net in PLANE_NETS or net not in self.net_pads:
                    continue
                targets = np.array(self.net_pads[net])
                for lx, ly in pads.get(num, []):
                    px, py = kp.place_point(0, 0, rot, lx, ly)
                    d = np.hypot((X + px)[:, None] - targets[None, :, 0], (Y + py)[:, None] - targets[None, :, 1])
                    cost += d.min(1)
            # Ties go to the spot nearest the region's centre line, then the first.
            cost += 1e-3 * np.hypot(X - (rx0 + rx1) / 2, Y - (ry0 + ry1) / 2)
            i = int(np.argmin(cost))
            if best is None or cost[i] < best[0] - 1e-9:
                best = (cost[i], float(X[i]), float(Y[i]), rot)
        assert best, f"{ref}: no room in its block {region}"
        self.fix(ref, best[1], best[2], best[3])


# -- writing the board ---------------------------------------------------------------------------
# A fill's clearance to other nets' copper and its narrowest neck. The hub's are the board's own
# clearance and 0.2 mm (Task 15b): at 0.2 and 0.25 the plane between two vias 1.2 mm apart (0.6 mm
# vias, the router's tightest pair) fell away, a slot under any trace run between them.
ZONE_FILL = {"hub": (0.15, 0.2)}


def zone(net: str, code: int, layer: str, pts, name: str, priority: int = 0, clearance: float = 0.2,
         min_thickness: float = 0.25) -> str:
    body = " ".join(f"(xy {kp._fmt(x)} {kp._fmt(y)})" for x, y in pts)
    return (f'\t(zone\n\t\t(net {code})\n\t\t(net_name "{net}")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{kp.uid()}")\n\t\t(name "{name}")\n\t\t(hatch edge 0.5)\n'
            f'\t\t(priority {priority})\n\t\t(connect_pads\n\t\t\t(clearance {kp._fmt(clearance)})\n\t\t)\n'
            f'\t\t(min_thickness {kp._fmt(min_thickness)})\n\t\t(filled_areas_thickness no)\n'
            f'\t\t(fill yes\n\t\t\t(thermal_gap 0.3)\n\t\t\t(thermal_bridge_width 0.4)\n\t\t\t(island_removal_mode 0)\n\t\t)\n'
            f'\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{body}\n\t\t\t)\n\t\t)\n\t)')


def write_board(name: str, comps: dict[str, Comp], at: dict, width: float, height: float, layers: int,
                stackup: str, zones: list[tuple[str, str, list, str]]) -> str:
    kp.seed_uuids(f"wl-xhub/{name}")
    b = kp.Board(project=name, width=width, height=height, sch_filename=f"{name}.kicad_sch",
                 copper_layers=layers, stackup=stackup, silk_stroke_min=0.15)
    b.edge_rect(0, 0, width, height)
    for ref in sorted(comps, key=_refkey):
        c = comps[ref]
        x, y, rot = at[ref]
        b.place(c.lib, c.mod, ref, c.value, x, y, rot, pad_nets=c.pads, sch_path=c.sch_path,
                sheetname=c.sheetname, sheetfile=c.sheetfile, dnp=c.dnp)
        # The schematic writer puts every symbol in the BOM (kicad_sch.py, copied unchanged), and the
        # parity check wants the footprint to agree: the net ties' and the case stud's library
        # footprints say otherwise. Task 17's BOM leaves them out by reference (XH-042).
        b.footprints_text[-1] = b.footprints_text[-1].replace(" exclude_from_bom", "", 1)
        if c.fields:  # the symbol's fields, hidden on the footprint, as "update PCB" would copy them
            b.footprints_text[-1] = _with_fields(b.footprints_text[-1], c.fields)
    # References go on the fabrication layer: on a board this dense, silkscreen references would
    # overlap one another and the pads (the PI: no overlapping text on anything shown).
    b.footprints_text = [t.replace('(layer "F.SilkS")\n\t\t\t(uuid', '(layer "F.Fab")\n\t\t\t(uuid', 1)
                         for t in b.footprints_text]
    for net, layer, pts, zname, priority in zones:
        if net is None:  # a rule area: a name for DRC's rules (board_rules.py), every item allowed
            b.keepout_poly(pts, zname, layers=layer, tracks=True, vias=True, pour=True)
        else:
            b.zones_text.append(zone(net, b.net_code(net), layer, pts, zname, priority,
                                     *ZONE_FILL.get(name, (0.2, 0.25))))
    return b.render()


_DESCRIPTION = re.compile(r'\t\t\(property "Description" ".*?"\n(?:\t\t\t.*\n)*?\t\t\)')


def _with_fields(text: str, fields: dict[str, str]) -> str:
    """`text`, one footprint, with each schematic field after its Description property."""
    m = _DESCRIPTION.search(text)
    assert m, "a placed footprint without its Description property"
    extra = "".join(
        f'\n\t\t(property "{kp._escape(k)}" "{kp._escape(v)}"\n\t\t\t(at 0 0 0)\n\t\t\t(layer "F.Fab")\n'
        f'\t\t\t(hide yes)\n\t\t\t(uuid "{kp.uid()}")\n'
        f'\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n\t\t)'
        for k, v in fields.items())
    return text[:m.end()] + extra + text[m.end():]


def _refkey(ref: str):
    head = ref.rstrip("0123456789")
    return (head, int(ref[len(head):]))


# -- the hub's floor plan ------------------------------------------------------------------------
# Each panel part: (ref, rotation, the footprint-local coordinate of its front face along the axis
# that turns to the board's -y). Rotation 90 turns the footprint's +x to the board's -y; 0 keeps -y.
# Read from each footprint's own drawing: the XLR's panel line (Dwgs.User, x = 12.7); the BNC's body
# front (F.Fab, y = -12.7); the RJ45's body front (F.Fab, y = -8; its STEP model's opening is on that
# face); the Versatile Link's housing before its nose (F.Fab, x = 9.4); the ST port's body front
# (x = 8.89, AV02-0176EN p.10: the thread leaves the face beyond pins 5 to 8); the JST GH's mating
# face (y = +2.45, so turned 180, its body 0.75 mm inside the edge to keep its pads 0.5 mm in).
HUB_FRONT = [("J701", 90, 12.7), ("J702", 90, 12.7), ("J801", 0, 12.7), ("J802", 0, 12.7),
             ("J803", 0, 12.7), ("J804", 0, 12.7), ("J805", 0, 12.7), ("J901", 180, 3.7),
             ("J1001", 0, 8.0), ("U401", 90, 9.4), ("U402", 90, 9.4), ("U503", 90, 8.89),
             ("U504", 90, 8.89)]
HUB_FRONT_GAP = 2.0
HUB_H = 115.0


def pack_front(comps, front, gap, x0=2.0):
    """x positions along the front edge, left to right, courtyards `gap` apart."""
    out, x = {}, x0
    for ref, rot, depth in front:
        box, _ = geometry(comps[ref].lib, comps[ref].mod)
        pb = placed_box(box, 0, 0, rot)
        out[ref] = (round(x - pb[0], 3), depth, rot)
        x += (pb[2] - pb[0]) + gap
    return out, x - gap


def switcher_fills(at) -> list:
    """The switchers' local fills on F.Cu (Task 15b): each power pin of the TPS62913 (U103) and the
    TPS65131 (U104) is narrower than its net's class (0.2 and 0.25 mm against 0.5), so no track of the
    class's width can enter it; a fill reaches it instead, from the pin's tip, and joins it by a
    thermal-relief spoke no wider than the pin (board_rules.py). Each fill runs from its pins to the
    part they serve (the inductor, the diode, the capacitor), drawn round the other pins so each of
    those keeps a way out. Coordinates from each part's own pins (the footprints' pads, read with
    the part at rotation 0), relative to the part. U104's VIN pins (P14_VIN, through 100 ohms) and its
    feedback pins take tracks."""
    def rel(ref, pts):
        cx, cy, rot = at[ref]
        assert rot == 0, f"{ref}: the fills are drawn for rotation 0"
        return [(round(cx + dx, 3), round(cy + dy, 3)) for dx, dy in pts]

    def rect(x0, y0, x1, y1):
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    f = [
        # U103: SW (pin 2) to L101; VIN (pins 6 and 10) to C107 and C108; VOS (pin 3) to L101's output.
        ("P5V0_SW", rel("U103", rect(-3.8, -0.05, -0.7, 0.55))),
        ("VBUS", rel("U103", rect(0.9, -0.55, 3.2, 0.05))),
        ("VBUS", rel("U103", rect(-1.0, -2.75, -0.55, -0.95))),
        ("+5V0", rel("U103", rect(-6.6, 0.68, -0.55, 2.6))),
        # U104: LP (pins 1 and 24) to L102 and D101's anode; +5V0 (pins 5, 6) to L102; +14V (pin 23)
        # to D101's cathode, C121 and C122; LN (pins 13, 14) to L103 and D102's cathode; -14V (pin 15)
        # over L103 to D102's anode.
        ("P14_LP", rel("U104", [(-4.7, -5.1), (-3.35, -5.1), (-3.35, -2.45), (-1.05, -2.45), (-1.05, -1.05),
                                (-3.35, -1.05), (-3.35, -0.7), (-4.7, -0.7)])),
        ("+5V0", rel("U104", [(-5.8, -2.0), (-4.75, -2.0), (-4.75, 0.45), (-2.05, 0.45), (-2.05, 1.55),
                              (-5.8, 1.55)])),
        ("+14V", rel("U104", [(-2.6, -9.8), (-0.55, -9.8), (-0.55, -2.05), (-0.95, -2.05), (-0.95, -3.4),
                              (-2.6, -3.4)])),
        ("P14_LN", rel("U104", [(2.1, 0.62), (4.45, 0.62), (4.45, 3.85), (5.75, 3.85), (5.75, 5.35),
                                (3.9, 5.35), (3.9, 1.55), (2.1, 1.55)])),
        ("-14V", rel("U104", [(2.1, -0.02), (8.4, -0.02), (8.4, 5.4), (6.9, 5.4), (6.9, 0.5), (2.1, 0.5)])),
    ]
    f += mcu_fingers(at)
    return [(net, "F.Cu", pts, f"{net} fill F.Cu {i}", 2 + i) for i, (net, pts) in enumerate(f)]


# The RP2354A's power pins (QFN-60, 0.2 mm pins at 0.4 mm pitch, U201 at rotation 0): pin -> (net,
# finger length in mm past the pin's tip). Adjacent power pins of other nets get staggered lengths, so
# a track of the rail's width can reach each finger's end; two adjacent pins of one net share one.
MCU_POWER = {1: ("+3V3", 1.2), 6: ("+1V1", 1.2), 11: ("+3V3", 1.2), 20: ("+3V3", 1.2), 23: ("+1V1", 1.2),
             30: ("+3V3", 1.2), 38: ("+3V3", 1.2), 39: ("+1V1", 2.2), 44: ("+3V3", 1.2), 45: ("+3V3", 1.2),
             48: ("MCU_VREG_LX", 1.2), 49: ("+3V3", 2.2), 50: ("+1V1", 1.2), 53: ("+3V3", 1.2),
             54: ("+3V3", 1.2)}


def _mcu_pin(n: int) -> tuple[float, float, float, float]:
    """Pin n's centre and its outward direction, relative to the part (QFN-60, 15 a side)."""
    side, k = divmod(n - 1, 15)
    t = -2.8 + 0.4 * k
    return [(-3.45, t, -1, 0), (t, 3.45, 0, 1), (3.45, -t, 1, 0), (-t, -3.45, 0, -1)][side]


def mcu_fingers(at) -> list:
    """F.Cu fingers from the MCU's power pins outward (Task 15b): each pin is 0.2 mm wide, under its
    rail's 0.25 mm, so a finger as wide as the pin carries it out of the pin row, joined to the pin by
    a spoke (board_rules.SPOKED), and the router reaches the finger's end at the rail's width."""
    cx, cy, rot = at["U201"]
    assert rot == 0, "U201: the fingers are drawn for rotation 0"
    out, done = [], set()
    for n, (net, length) in sorted(MCU_POWER.items()):
        if n in done:
            continue
        group = [n]
        while group[-1] + 1 in MCU_POWER and MCU_POWER[group[-1] + 1][0] == net and (group[-1]) % 15:
            group.append(group[-1] + 1)
        done.update(group)
        ends = [_mcu_pin(m) for m in group]
        dx, dy = ends[0][2], ends[0][3]
        tip = 3.85  # the pin's outer end, from the part's centre
        along = [e[1] if dx else e[0] for e in ends]
        lo, hi = min(along) - 0.1, max(along) + 0.1
        a, b = tip - 0.05, tip + length
        if dx:
            x0, x1 = sorted((dx * a, dx * b))
            pts = [(x0, lo), (x1, lo), (x1, hi), (x0, hi)]
        else:
            y0, y1 = sorted((dy * a, dy * b))
            pts = [(lo, y0), (hi, y0), (hi, y1), (lo, y1)]
        out.append((net, [(round(cx + x, 3), round(cy + y, 3)) for x, y in pts]))
    return out


def analog_area(comps, at, split, H, notch):
    """The hub's analog area (Task 15b): the AGND side of the split, less the ADC's corner (from the
    ADC's courtyard to the split and the rear edge: the ADC's digital pins, J601 and the star point)
    and the booth header's corner at the front (its button and supply pins are digital). Every
    part of the mics' and front ends' sheets that carries only analog nets stands inside it
    (tests/test_layout.py); no digital net's copper may enter it (board_rules.py's rule)."""
    e = board_rules.EDGE
    j = placed_box(geometry(comps["J901"].lib, comps["J901"].mod)[0], *at["J901"])
    x1 = split - 1.0
    jx, jy = j[0] - 1.0, j[3] + 1.0
    return [(e, e), (jx, e), (jx, jy), (x1, jy), (x1, notch[1]), (notch[0], notch[1]), (notch[0], H - e), (e, H - e)]


def hub_plan(comps):
    front, x_end = pack_front(comps, HUB_FRONT, HUB_FRONT_GAP)
    W = math.ceil(x_end + 2.0)
    H = HUB_H
    p = Placer(comps, W, H, margin=0.9, margins={"U201": 2.0, "U301": 2.0, "U104": 1.5, "U103": 1.5})
    for ref, (x, y, rot) in front.items():
        p.fix(ref, x, y, rot)
    xs = {r: front[r][0] for r in front}
    # The planes split just right of the booth header (Task 15b): its lever input (pin 2) and that
    # input's AGND (pin 3) lie at its right end, the digital pins to their left, so the header stands
    # wholly over AGND and only its slow digital lines (button, presence, 5 V) cross to GND.
    j901 = placed_box(geometry(comps["J901"].lib, comps["J901"].mod)[0], *front["J901"])
    split = round(j901[2] + 0.5, 2)
    mic_r = (xs["J702"] + xs["J801"]) / 2 - 1.0
    # ICs and the rest of the fixed parts.
    adc_x, adc_y = split - 11.0, 62.0             # its courtyard ends 4.3 mm short of the split
    p.fix("U301", adc_x, adc_y, 90)              # ADS8588S: inputs (pins 49-63) to the left, data down and right
    p.fix("NT301", split, adc_y + 10.0, 0)       # star point, on the split, at the ADC's corner
    p.fix("NT302", split - 7.0, adc_y + 10.0, 0) # the case bond beside it
    p.fix("H301", split - 7.0, adc_y + 18.0, 0)  # the case stud
    mcu_x = (split + W) / 2 + 2
    p.fix("U201", mcu_x, 50.0, 0)
    p.fix("J202", mcu_x + 2.0, H - 3.68 - 0.2, 0)  # USB-C on the rear edge, opening out (+y)
    p.fix("J101", W - 12.0, H - 6.0, 0)           # the NP-F bays' one connector, rear edge
    p.fix("D601", split + 20.0, H - 2.5, 0)       # status LED, rear edge only
    p.fix("SW601", split + 30.0, H - 4.0, 0)
    p.fix("J601", split - 3.0, H - 15.0, 0)       # expansion header (2x6, pins run +y), ADC half, rear
    # The switchers' power stages, each part at the pins it serves (Task 15b), so the switching
    # loops are short and the local fills on F.Cu join them: the buck's inductor at its SW pin,
    # its input capacitors at its VIN pins; the boost/inverter's two inductors and two diodes at
    # their pins.
    p.fix("U103", W - 18.0, 82.0, 0)              # buck, rear right corner
    p.fix("L101", W - 22.7, 82.25, 180)           # SW pad (1) at U103's pin 2
    p.fix("C107", W - 13.8, 81.75, 0)             # VBUS pad at U103's pin 6
    p.fix("C108", W - 19.5, 78.2, 90)             # VBUS pad at U103's pin 10
    p.fix("U104", W - 18.0, 97.0, 0)              # boost/inverter, rear right corner
    p.fix("L102", W - 22.4, 95.75, 0)             # +5V0 to LP: LP pad at U104's pin 1
    p.fix("D101", W - 20.6, 92.7, 180)            # LP to +14V: anode at L102, cathode toward pin 23
    p.fix("L103", W - 13.4, 99.0, 0)              # LN pad at U104's pins 13 and 14
    p.fix("D102", W - 12.0, 101.6, 0)             # LN to -14V
    p.fix("C121", W - 18.6, 90.2, 0)              # +14V out, beside D101's cathode
    p.fix("C122", W - 18.6, 87.8, 0)
    # The analog LDOs beside the split, next to the star point (Task 15b): their outputs reach the
    # analog side's fills within a few millimetres, and only the pre-regulated +-14 V crosses the
    # digital side to them. Inputs (pins 5-8) face right, outputs (pin 1) face the split.
    ldo_x = split + 9.0
    p.fix("U105", ldo_x, 79.0, 0)                 # +12V_A
    p.fix("U108", ldo_x, 87.0, 0)                 # -12V_A
    p.fix("U107", ldo_x, 95.0, 0)                 # +5V_A
    p.fix("U106", ldo_x + 14.0, 79.0, 0)          # +12V_PH, beside the phantom sense
    # The photodiodes' edge comparators (sheet edges) sit on the digital side; each TIA output reaches
    # one through a 14.7k resistor, which stands across the split (pin 1, PDn_TIA, over AGND; pin 2,
    # PDn_CMP, over GND), so the analog trace never crosses the gap and nothing routes over it.
    p.fix("R502", split, 42.0, 0)
    p.fix("R507", split, 45.0, 0)

    def rect(x0, y0, x1, y1):
        return (x0, y0, x1, y1)

    regions = {}

    def put(refs, r):  # the first block a part is put in is its block
        for ref in refs:
            if ref not in p.at and ref not in regions:
                regions[ref] = r

    sheet = lambda n: [r for r in comps if _refkey(r)[1] // 100 == n or (n == 10 and _refkey(r)[1] >= 1000)]
    mic1 = [r for r in sheet(7) if comps[r].pads and any("MIC1" in v for v in comps[r].pads.values())]
    mic2 = [r for r in sheet(7) if comps[r].pads and any("MIC2" in v for v in comps[r].pads.values())]
    phantom_sense = ["R701", "R713", "U701", "U703", "C705", "C718", "C706", "C719", "R704", "R716"]
    mid = (xs["J701"] + xs["J702"]) / 2
    ldo_parts = ["U105", "U106", "U107", "U108", *(f"C{n}" for n in range(129, 145)),
                 *(f"R{n}" for n in range(114, 122))]
    put(ldo_parts, rect(split + 1, 73, split + 30, H - 10))
    put(["C145", "C146", "C147"], rect(W - 32, 66, W - 18, 80))  # U109's (TPS7A2033) own capacitors
    put(phantom_sense, rect(split + 30, 62, split + 48, H - 10))
    put(["U705"], rect(mic_r - 8, 50, mic_r + 20, 80))
    put(mic1, rect(0, 21, mid, H))
    put(mic2, rect(mid, 21, mic_r, H))
    put(sheet(7), rect(0, 21, mic_r, H))
    put(sheet(8) + ["D903"], rect(mic_r, 23, split - 1, 47))
    put(sheet(3), rect(mic_r + 10, 46, split - 1, H - 14))
    put(sheet(9), rect(split + 1, 8, split + 24, 46))
    put(sheet(10), rect(max(xs["J1001"] - 10, split + 1), 18, xs["J1001"] + 16, 50))  # none over AGND
    put(sheet(4), rect(xs["U401"] - 6, 18, xs["U402"] + 10, 40))
    put(sheet(5), rect(split + 18, 18, W - 1, 62))
    put(sheet(2), rect(split + 24, 30, W - 26, H))
    put(sheet(6), rect(split + 10, H - 16, split + 40, H))
    put(sheet(1), rect(split + 26, 62, W, H))
    p.place_free(regions)
    missing = set(comps) - set(p.at)
    assert not missing, f"not placed: {sorted(missing)}"

    # The planes and fills (design section 11; Task 15b, the PI's ruling of 2026-12-19):
    # - In1.Cu, ground: AGND left of the split, GND right, 1 mm apart, meeting only at NT301.
    # - In2.Cu, power: the analog supply's own island over the analog side (+12V_A, with +5V_A, the
    #   ADC's, over the ADC's corner), and +3V3 over the digital side; no digital fill crosses the
    #   split.
    # - B.Cu: -12V_A poured over the analog area, round the signals the router lays there.
    # - F.Cu: the switchers' local fills (SWITCHER_FILLS), which reach their narrow pins with
    #   thermal-relief spokes.
    e = board_rules.EDGE
    agnd = [(e, e), (split - 0.5, e), (split - 0.5, H - e), (e, H - e)]
    gnd = [(split + 0.5, e), (W - e, e), (W - e, H - e), (split + 0.5, H - e)]
    adc = placed_box(geometry(comps["U301"].lib, comps["U301"].mod)[0], *p.at["U301"])
    notch = (adc[0] - 1.0, adc[1] - 1.0)  # the ADC's corner: the ADC, its supplies, J601, the star point
    adc_corner = [(notch[0], notch[1]), (split - 0.5, notch[1]), (split - 0.5, H - e), (notch[0], H - e)]
    area = analog_area(comps, p.at, split, H, notch)
    zones = [("AGND", "In1.Cu", agnd, "AGND plane In1.Cu", 0), ("GND", "In1.Cu", gnd, "GND plane In1.Cu", 0),
             ("+12V_A", "In2.Cu", area, "+12V_A fill In2.Cu", 0),
             ("+5V_A", "In2.Cu", adc_corner, "+5V_A fill In2.Cu", 1),
             ("+3V3", "In2.Cu", gnd, "+3V3 fill In2.Cu", 0),
             ("-12V_A", "B.Cu", area, "-12V_A fill B.Cu", 0),
             (None, ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), area, board_rules.ANALOG_AREA, 0)]
    zones += switcher_fills(p.at)
    stack = kp.four_layer_stackup(outer_cu=0.035, inner_cu=0.035, prepreg=0.1855, core=1.03,
                                  prepreg_material="7628 RC46%", core_material="FR4", epsilon_r=4.74,
                                  loss_tangent=0.02, mask=0.01, finish="ENIG")
    return p.at, W, H, 4, stack, zones


def amb_plan(comps):
    W, H = 34.0, 34.0
    p = Placer(comps, W, H, margin=0.5)
    p.fix("J101", 8.0, 8.0, 0)   # RJ45 on the front edge (y = 0), opening out
    p.fix("U103", W / 2, H - 4.0, 0)  # OPT4001, the board's far end, facing up
    regions = {r: (0, 0, W, H) for r in comps if r not in p.at}
    p.place_free(regions)
    e = board_rules.EDGE
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - e), (e, H - e)], "GND B.Cu", 0)]
    return p.at, W, H, 2, "", zones


STANDIN_FRONT = [("U102", 90, 9.4), ("U103", 90, 9.4), ("U104", 90, 8.89), ("U105", 90, 8.89)]


def standin_plan(comps):
    front, x_end = pack_front(comps, STANDIN_FRONT, 2.0, x0=3.0)
    W, H = math.ceil(max(x_end + 3.0, 60.0)), 80.0
    p = Placer(comps, W, H, margin=0.5)
    for ref, (x, y, rot) in front.items():
        p.fix(ref, x, y, rot)
    p.fix("U101", W / 2 + 8.89, H - 3.67, 180)  # Pico 2 turned so its USB port is on the rear edge
    regions = {r: (0, 14, W, H) for r in comps if r not in p.at}
    p.place_free(regions)
    e = board_rules.EDGE
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - e), (e, H - e)], "GND B.Cu", 0)]
    return p.at, W, H, 2, "", zones


PLANS = {"hub": hub_plan, "amb": amb_plan, "standin": standin_plan}


def placement(board: str):
    comps = read_netlist(board)
    at, W, H, layers, stack, zones = PLANS[board](comps)
    return comps, at, W, H, layers, stack, zones


def build(board: str) -> str:
    comps, at, W, H, layers, stack, zones = placement(board)
    return write_board(board, comps, at, W, H, layers, stack, zones)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("board", choices=sorted(PLANS))
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    a.out.write_text(build(a.board))
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
