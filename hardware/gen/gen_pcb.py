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
  right, over GND. The two planes are split on both inner layers and meet only at NT301, the star
  point, beside the ADC; NT302 joins the case there too, with H301, the case stud.
- The switching regulators and their inductors in the rear right corner, the farthest point from
  the mic inputs; the linear regulators between them and the split.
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
def zone(net: str, code: int, layer: str, pts, name: str, priority: int = 0) -> str:
    body = " ".join(f"(xy {kp._fmt(x)} {kp._fmt(y)})" for x, y in pts)
    return (f'\t(zone\n\t\t(net {code})\n\t\t(net_name "{net}")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "{kp.uid()}")\n\t\t(name "{name}")\n\t\t(hatch edge 0.5)\n'
            f'\t\t(priority {priority})\n\t\t(connect_pads\n\t\t\t(clearance 0.2)\n\t\t)\n'
            f'\t\t(min_thickness 0.25)\n\t\t(filled_areas_thickness no)\n'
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
    for net, layer, pts, zname in zones:
        b.zones_text.append(zone(net, b.net_code(net), layer, pts, zname))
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


def hub_plan(comps):
    front, x_end = pack_front(comps, HUB_FRONT, HUB_FRONT_GAP)
    W = math.ceil(x_end + 2.0)
    H = HUB_H
    p = Placer(comps, W, H, margin=0.9, margins={"U201": 2.0, "U301": 2.0, "U104": 1.5, "U103": 1.5})
    for ref, (x, y, rot) in front.items():
        p.fix(ref, x, y, rot)
    xs = {r: front[r][0] for r in front}
    split = xs["J901"]  # the planes split under the booth header's centre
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
    p.fix("U103", W - 18.0, 82.0, 0)              # buck, rear right corner
    p.fix("U104", W - 18.0, 100.0, 0)             # boost/inverter, rear right corner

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
    put(phantom_sense, rect(split + 2, 62, split + 26, H - 12))
    put(["U705"], rect(mic_r - 8, 50, mic_r + 20, 80))
    put(mic1, rect(0, 21, mid, H))
    put(mic2, rect(mid, 21, mic_r, H))
    put(sheet(7), rect(0, 21, mic_r, H))
    put(sheet(8) + ["D903"], rect(mic_r, 23, split - 1, 47))
    put(sheet(3), rect(mic_r + 10, 46, split - 1, H - 14))
    put(sheet(9), rect(split + 1, 8, split + 24, 40))
    put(sheet(10), rect(xs["J1001"] - 10, 18, xs["J1001"] + 16, 44))
    put(sheet(4), rect(xs["U401"] - 6, 18, xs["U402"] + 10, 40))
    put(sheet(5), rect(split + 18, 18, W - 1, 62))
    put(sheet(2), rect(split + 24, 30, W - 26, H))
    put(sheet(6), rect(split + 10, H - 16, split + 40, H))
    put(sheet(1), rect(split + 26, 62, W, H))
    p.place_free(regions)
    missing = set(comps) - set(p.at)
    assert not missing, f"not placed: {sorted(missing)}"

    # The planes: AGND left of the split, GND right, on both inner layers, 1 mm apart.
    e = board_rules.EDGE
    agnd = [(e, e), (split - 0.5, e), (split - 0.5, H - e), (e, H - e)]
    gnd = [(split + 0.5, e), (W - e, e), (W - e, H - e), (split + 0.5, H - e)]
    zones = [(net, layer, pts, f"{net} plane {layer}") for layer in ("In1.Cu", "In2.Cu")
             for net, pts in (("AGND", agnd), ("GND", gnd))]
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
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - e), (e, H - e)], "GND B.Cu")]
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
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - e), (e, H - e)], "GND B.Cu")]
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
