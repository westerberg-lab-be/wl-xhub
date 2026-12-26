"""Place the four boards (the plan's Task 15): the hub, the ambient light sensor's board and the
stand-in's adapter. Every part comes from the schematic's own netlist (kicad-cli exports it), each pad
on the net the schematic gives it, so the board cannot disagree with the schematic about a net.

    python3 hardware/gen/gen_pcb.py hub --out PLACED.kicad_pcb     # one board, placed (route_pcb.py routes it)

The placement is code, as wl-xtilt's and wl-sync's are: the panel parts and the ICs at the places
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
  right, over GND. The split runs through the booth connector's header, at its spare pin 5: its
  analog pins (6 to 9, the lever's) stand over AGND, its digital pins (1 to 4) over GND, each
  ESD part beside its own pins (Task 15e, review I-5; XH-055). The lever's supply and windows (sheet
  "booth") stand on the analog side behind it, the button's on the digital side.
- The layers (the PI's ruling of 2026-12-19, Task 15b): In1.Cu is the solid ground plane, AGND and
  GND side by side, meeting only at NT301, the star point, beside the ADC; NT302 joins the case there
  too, with H301, the case stud. In2.Cu carries the supplies as fills: +12V_A under the analog half,
  +5V_A under the ADC's corner, +3V3 under the digital half. B.Cu carries -12V_A as a fill over the
  analog area. The analog area is also a rule area (ANALOG): no digital net's track or via enters
  it (board_rules.py, held by DRC and by tests/test_layout.py). Signals route on F.Cu and B.Cu only.
  Every net that crosses the split crosses it within CORRIDOR (CORRIDOR_REAR to the rear) of the star point (Task 15e, review
  I-5): a rule area over the gap elsewhere (board_rules.SPLIT_AREAS).
- The switching regulators and their inductors in the rear right corner, the farthest point from
  the mic inputs, their power pins joined by local F.Cu fills (switcher_fills); the analog linear
  regulators on the analog side, in the ADC's corner, their grounds on AGND (Task 15e, I-5): only
  their +-14 V inputs cross the split, at the star point.
- Rear edge: the NP-F bays' one connector, the USB-C port, and the status LED with its switch. No
  LED on the front edge (design section 10: none toward the animal or the sensors).
"""

from __future__ import annotations

import argparse
import contextlib
import json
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
import fanout  # noqa: E402
import hub_common  # noqa: E402
import kicad_pcb as kp  # noqa: E402

# The copied kicad_pcb.py knows only the macOS install (its header: changed from outside only). Without KiCad this
# module still imports, for the scripts that read no footprint; one that does then fails naming the place it looked.
with contextlib.suppress(FileNotFoundError):
    kp.FPROOT = hub_common.footprint_dir()

HARDWARE = HERE.parent
# Where the parts the placer chose stood on Task 15j's routed board (with five moved by up to 0.5 mm, 2026-12-23),
# all but the booth's sheet: a change to one sheet then moves no other sheet's parts.
KEPT_PLACES = HERE / "kept_places.json"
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
    in_bom: bool = True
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
            dnp="dnp" in props, fields=fields, in_bom="exclude_from_bom" not in props)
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
        self.kept: set[str] = set()

    def keep(self, places: dict[str, list]) -> None:
        """Put each part of `places` not yet placed where that table has it; a later fix(), place_near()
        or place_free() leaves it there."""
        for ref, at in places.items():
            if ref not in self.at:
                self.fix(ref, *at)
                self.kept.add(ref)

    def _cells(self, box):
        x0, y0, x1, y1 = box
        return (max(0, int(math.floor(y0 / self.RES))), max(0, int(math.floor(x0 / self.RES))),
                min(self.occ.shape[0], int(math.ceil(y1 / self.RES))), min(self.occ.shape[1], int(math.ceil(x1 / self.RES))))

    def _mark(self, ref, box):
        m = self.margins.get(ref, self.margin)
        r0, c0, r1, c1 = self._cells((box[0] - m, box[1] - m, box[2] + m, box[3] + m))
        self.occ[r0:r1, c0:c1] += 1

    def fix(self, ref: str, x: float, y: float, rot: float = 0) -> None:
        if ref in self.kept and ref in self.at:
            return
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

    def _box_of(self, ref):
        c = self.comps[ref]
        return placed_box(geometry(c.lib, c.mod)[0], *self.at[ref])

    def relax(self, ref: str, margin: float, sign: int) -> None:
        """Narrow (sign -1) or restore (sign +1) the room kept round a placed part to `margin`, so
        its own satellites may stand nearer than other parts (a decoupling capacitor at its IC)."""
        b, m = self._box_of(ref), self.margins.get(ref, self.margin)
        # (Task 15d: the signs were the other way round, so a narrowing widened the room kept and
        # each satellite stood beyond its IC's full margin, U401's 100 nF 5.3 mm from its pin.)
        for mm, s in ((m, sign), (margin, -sign)):
            r0, c0, r1, c1 = self._cells((b[0] - mm, b[1] - mm, b[2] + mm, b[3] + mm))
            self.occ[r0:r1, c0:c1] += s

    def block(self, box) -> None:
        """Keep every later part out of `box` (x0, y0, x1, y1): a run of generated copper."""
        r0, c0, r1, c1 = self._cells(box)
        self.occ[r0:r1, c0:c1] += 1

    def place_near(self, ref: str, options: list[list[tuple[str, tuple[float, float]]]], region,
                   radius: float = 8.0, penalty: float = 1.0) -> None:
        """Put `ref` where its pads lie nearest their targets: each option is a list of (pad number,
        target point), the first the one wanted, each later one costing `penalty` mm more (Task 15c: a
        decoupling capacitor at its pin, or failing room there at another pin of its supply; an ESD
        part at its connector's pins). Inside `region` and within `radius` of the option's first
        target, a little further where that is full."""
        if ref in self.kept:
            return
        x0, y0, x1, y1 = region
        for grow in (1, 1.5, 2, 3):  # a crowded pin's capacitor goes a little further out
            found = []
            for k, pulls in enumerate(options):
                tx, ty = pulls[0][1]
                g = radius * grow
                r = (max(x0, tx - g), max(y0, ty - g), min(x1, tx + g), min(y1, ty + g))
                best = self._best(ref, r, pulls)
                if best:
                    found.append((best[0] + k * penalty, k, best))
            if found:
                _, _, best = min(found, key=lambda f: (f[0], f[1]))
                self.fix(ref, best[1], best[2], best[3])
                return
        raise AssertionError(f"{ref}: no room within {3 * radius} mm of {options[0][0][1]}")

    def _connections(self, ref: str) -> int:
        return sum(1 for net in set(self.comps[ref].pads.values()) if net in self.net_pads)

    def place_free(self, regions: dict[str, tuple[float, float, float, float]]) -> None:
        """Place every part in `regions` (ref -> the rectangle it must lie inside)."""
        todo = sorted(regions)
        while todo:
            ref = max(todo, key=lambda r: (self._connections(r), len(self.comps[r].pads), -todo.index(r)))
            todo.remove(ref)
            self._place_one(ref, regions[ref])

    def _place_one(self, ref: str, region, pulls=None) -> None:
        best = self._best(ref, region, pulls)
        assert best, f"{ref}: no room in its block {region}"
        self.fix(ref, best[1], best[2], best[3])

    def _best(self, ref: str, region, pulls=None):
        """The cheapest free spot for `ref` in `region`: (cost, x, y, rotation), or None."""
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
            if pulls is not None:
                for num, (gx, gy) in pulls:
                    for lx, ly in pads.get(num, []):
                        px, py = kp.place_point(0, 0, rot, lx, ly)
                        cost += np.hypot(X + px - gx, Y + py - gy)
            for num, net in ([] if pulls is not None else c.pads.items()):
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
        return best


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


# Each board's name and revision, the one line of text on its silkscreen: (text, x, y, size), on ground
# clear of every pad and part (test_layout.py).
NAME_LINE = {
    "hub": ("wl-xmultitap rev A", 160.0, 111.0, 2.0),
    "amb": ("wl-xmultitap ambient rev B", 17.0, 42.0, 1.0),
    "air": ("air rev A", 6.0, 18.6, 0.8),
    "standin": ("wl-xmultitap stand-in rev A", 44.5, 16.0, 1.2),
}
# The small boards' other silkscreen lines: each lead's name beside its connector, and the rest of the air board's name.
SILK = {
    "amb": (("AIR", 3.4, 19.3, 1.0), ("SPARE BUS", 5.4, 40.3, 1.0), ("DOOR", 30.8, 16.5, 1.0), ("SPARE SW", 29.2, 26.6, 1.0)),
    "air": (("wl-xmultitap", 6.0, 17.2, 0.8),),
}


def write_board(name: str, comps: dict[str, Comp], at: dict, width: float, height: float, layers: int,
                stackup: str, zones: list[tuple[str, str, list, str]], copper=None) -> str:
    kp.seed_uuids(f"wl-xhub/{name}")  # the old name stays in the uuid seeds: hub_common._prefix
    # kicad_pcb.py (wl-sync's, copied unchanged) writes two- and four-layer boards; a six-layer one is
    # its four-layer file with In3.Cu and In4.Cu declared (six_layers()).
    b = kp.Board(project=name, width=width, height=height, sch_filename=f"{name}.kicad_sch",
                 copper_layers=min(layers, 4), stackup=stackup, silk_stroke_min=0.15)
    b.edge_rect(0, 0, width, height)
    for ref in sorted(comps, key=_refkey):
        c = comps[ref]
        x, y, rot = at[ref]
        b.place(c.lib, c.mod, ref, c.value, x, y, rot, pad_nets=c.pads, sch_path=c.sch_path,
                sheetname=c.sheetname, sheetfile=c.sheetfile, dnp=c.dnp)
        # The footprint's BOM flag is the symbol's, which the parity check compares: since review 3's
        # BL-1 the test pads, net ties and case stud are out of the BOM in the schematic (hub_common.
        # NOT_BOUGHT), as their library footprints already are; every other part is in it.
        if c.in_bom:
            b.footprints_text[-1] = b.footprints_text[-1].replace(" exclude_from_bom", "", 1)
        else:
            assert " exclude_from_bom" in b.footprints_text[-1], f"{ref}: out of the BOM, but its footprint is not"
        if c.fields:  # the symbol's fields, hidden on the footprint, as "update PCB" would copy them
            b.footprints_text[-1] = _with_fields(b.footprints_text[-1], c.fields)
    # The booth header's two solder tabs share one pad number and no net, one over each ground
    # (sheet_booth.py): they are one metal part, so KiCad is told so rather than asked to join them
    # with copper across the split.
    for i, t in enumerate(b.footprints_text):
        if '(property "Reference" "J901"' in t:
            assert "(duplicate_pad_numbers_are_jumpers no)" in t
            b.footprints_text[i] = t.replace("(duplicate_pad_numbers_are_jumpers no)",
                                             "(duplicate_pad_numbers_are_jumpers yes)", 1)
        # The expansion header's holes as its maker's drawing asks (1.02 mm, parts.md), not the library's 1.0: at the
        # board house's -0.08 mm that left 0.92 mm for a post 0.905 mm across its corners. The pads stay.
        if '(property "Reference" "J601"' in t:
            assert t.count("(drill 1)") == 12
            b.footprints_text[i] = t.replace("(drill 1)", "(drill 1.02)")
    for ref in sorted(set(at) - set(comps), key=_refkey):  # the board's own marks and holes: no symbol
        if ref.startswith("FID"):
            b.place(*FIDUCIAL, ref, FIDUCIAL[1], *at[ref], board_only=True)
        else:
            assert re.fullmatch(r"H\d", ref), f"{ref}: placed, but not in the schematic"
            hole = SMALL_MOUNT.get(name, MOUNT)
            b.place(*hole, ref, hole[1], *at[ref], board_only=True)
    # References go on the fabrication layer: on a board this dense, silkscreen references would
    # overlap one another and the pads (the PI: no overlapping text on anything shown).
    b.footprints_text = [t.replace('(layer "F.SilkS")\n\t\t\t(uuid', '(layer "F.Fab")\n\t\t\t(uuid', 1)
                         for t in b.footprints_text]
    for net, layer, pts, zname, priority in zones:
        if net is None:  # a rule area: a name for DRC's rules (board_rules.py), every item allowed
            b.keepout_poly(pts, zname, layers=layer, tracks=True, vias=True, pour=True)
        elif net == KEEPOUT:  # a keep-out for every net's tracks and vias; the planes still pour
            b.keepout_poly(pts, zname, layers=layer, tracks=False, vias=False, pour=True)
        elif net == NO_VIA:  # a line of silkscreen text
            b.keepout_poly(pts, zname, layers=layer, tracks=True, vias=False, pour=True)
        elif net == NO_POUR:  # a cut-out in the planes
            b.keepout_poly(pts, zname, layers=layer, tracks=True, vias=True, pour=False)
        else:
            b.zones_text.append(zone(net, b.net_code(net), layer, pts, zname, priority,
                                     *ZONE_FILL.get(name, (0.2, 0.25))))
    b.silk_text(*NAME_LINE[name])
    for line in SILK.get(name, ()):
        b.silk_text(*line)
    if copper is not None:  # the generated tracks and vias (fanout.py), before the zones
        b.graphics_text.append(copper.render(b.net_code))
    text = b.render()
    return six_layers(text) if layers == 6 else text


SIX_LAYERS = ('\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" power)\n',
              '\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" signal)\n\t\t(8 "In3.Cu" power)\n\t\t(10 "In4.Cu" power)\n')


def six_layers(text: str) -> str:
    """The four-layer file kicad_pcb.py writes, with six copper layers declared (KiCad's numbers:
    In3.Cu 8, In4.Cu 10). In2.Cu is a signal layer; the three planes' layers are "power"."""
    assert text.count(SIX_LAYERS[0]) == 1
    return text.replace(*SIX_LAYERS)


def six_layer_stackup(layers, mask: float, finish: str) -> str:
    """A KiCad `(stackup ...)` block for six copper layers. `layers` is the build from F.Cu down:
    copper thicknesses and (kind, thickness, material, epsilon_r) dielectrics, alternating."""
    names = ["F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"]
    rows, n = [], 0
    for item in layers:
        if isinstance(item, float):
            rows.append(f'\t\t\t(layer "{names[len([r for r in rows if "copper" in r])]}" (type "copper") '
                        f'(thickness {item:g}))\n')
        else:
            n += 1
            kind, th, mat, er = item
            rows.append(f'\t\t\t(layer "dielectric {n}" (type "{kind}") (thickness {th:g}) '
                        f'(material "{mat}") (epsilon_r {er:g}) (loss_tangent 0.02))\n')
    return ("\t\t(stackup\n"
            '\t\t\t(layer "F.SilkS" (type "Top Silk Screen"))\n'
            '\t\t\t(layer "F.Paste" (type "Top Solder Paste"))\n'
            f'\t\t\t(layer "F.Mask" (type "Top Solder Mask") (thickness {mask:g}))\n'
            + "".join(rows)
            + f'\t\t\t(layer "B.Mask" (type "Bottom Solder Mask") (thickness {mask:g}))\n'
            '\t\t\t(layer "B.Paste" (type "Bottom Solder Paste"))\n'
            '\t\t\t(layer "B.SilkS" (type "Bottom Silk Screen"))\n'
            f'\t\t\t(copper_finish "{finish}")\n'
            "\t\t\t(dielectric_constraints no)\n"
            "\t\t)\n")


# The hub's build (Task 15c): PCBWay's first six-layer stack-up, 1.55 mm finished, outer copper 1 oz (0.5 oz
# base plated up), inner 1 oz, for an inner-layer residual copper ratio of 70 % (four of the inner
# layers here are planes and fills), as its page lists it ("Multi-layer laminated structure",
# https://www.pcbway.com/multi-layer-laminated-structure.html, 6 Layers, entry 1, read 2026-12-20):
# L1 0.0175 mm plated to 1 oz; PP 2116 RC58% DK 4.45, 0.1195 mm after lamination; L2 1 oz; core
# DK 4.6, 0.43 mm (0.5 with its copper); L3 1 oz; PP 7628 RC46% DK 4.74, 0.175 mm after lamination;
# L4 1 oz; core DK 4.6, 0.43 mm; L5 1 oz; PP 2116 RC58% DK 4.45, 0.1195 mm; L6 0.0175 mm plated to
# 1 oz. "Thickness after lamination: 1.45mm ... Finished PCB Thickness: 1.55mm, tolerance: +-10%."
# Copper is written at its finished 0.035 mm. The layers sum to 1.484 mm, 1.504 with the masks
# (1.45 laminated, as the page says, before the outer layers' plating); the board is ordered as this
# structure, 1.55 mm finished, and every document gives that one figure (Task 15e, review M-11).
HUB_STACKUP = [0.035, ("prepreg", 0.1195, "2116 RC58%", 4.45), 0.035, ("core", 0.43, "FR4 core", 4.6),
               0.035, ("prepreg", 0.175, "7628 RC46%", 4.74), 0.035, ("core", 0.43, "FR4 core", 4.6),
               0.035, ("prepreg", 0.1195, "2116 RC58%", 4.45), 0.035]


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
# Read from each footprint's own drawing: the XLR's panel line (Dwgs.User, x = 12.7); the board's edge
# at the BNC (y = -12.7, 7.62 in front of its posts; the 31-5431's body front is 0.25 behind it); the RJ45's body front (F.Fab, y = -8; its STEP model's opening is on that
# face); the Versatile Link's housing before its nose (F.Fab, x = 9.4); the ST port's body front
# (x = 8.89, AV02-0176EN p.10: the thread leaves the face beyond pins 5 to 8). BOOTH_FACE is not a
# part on the board but the booth's room (below).
BOOTH_FACE = "BOOTH"
HUB_FRONT = [("J701", 90, 12.7), ("J702", 90, 12.7), ("J801", 0, 12.7), ("J802", 0, 12.7),
             ("J803", 0, 12.7), ("J804", 0, 12.7), ("J805", 0, 12.7), (BOOTH_FACE, None, None),
             ("J1001", 0, 8.0), ("U401", 90, 9.4), ("U402", 90, 9.4), ("U503", 90, 8.89),
             ("U504", 90, 8.89)]
HUB_FRONT_GAP = 2.0
HUB_H = 115.0
# The booth's two face sockets, the button's and the lever's (the PI, 2026-12-23; parts.md, "The booth
# connector"), are mounted in the front panel above the board and wired by one short harness to J901, a
# vertical JST GH header behind them. The board keeps their room along the front edge free: BOOTH_ROOM
# wide and BOOTH_DEPTH deep, sized in Task 15f for one Switchcraft EN3 (review 2's N-4) and kept: the two,
# staggered, take 26.3 mm over their nuts and 7.6 mm behind the panel (ARITH, case design section 6).
# J901 stands behind that room, its pin 5 on the split.
BOOTH_ROOM = 28.0
BOOTH_DEPTH = 13.0
BOOTH_WINDOWS = (128.0, 30.0, 0)  # the lever's comparators (U903), in the room behind the TIA
SPLIT_IN_ROOM = 5.355  # the split, from the room's left edge: where the 8-pin header's spare pin put it
BOOTH_LDO = (-9.5, 33.0)  # the lever's regulator (U902): right of the split's x, from the front edge


def pack_front(comps, front, gap, x0=2.0):
    """x positions along the front edge, left to right, courtyards `gap` apart."""
    out, x = {}, x0
    for ref, rot, depth in front:
        if ref == BOOTH_FACE:  # the booth's room, not a part: its left edge
            out[ref] = (round(x, 3), None, None)
            x += BOOTH_ROOM + gap
            continue
        box, _ = geometry(comps[ref].lib, comps[ref].mod)
        pb = placed_box(box, 0, 0, rot)
        out[ref] = (round(x - pb[0], 3), depth, rot)
        x += (pb[2] - pb[0]) + gap
    return out, x - gap


# The TPS65131's power stage (U104 at rotation 0), each part relative to it (Task 15f). Review 2's B-1:
# TDK's B82462G4 (6.3 mm square) on its own land pattern for both inductors, so the stage is laid out
# again round them. Review 2's N-6 (I-7's residue): the inverter's switching loop is its input capacitor
# (C115, at the INN pins), the switch (INN to LN inside the part), D102 and the output capacitors (C125,
# C126); C125 and C126 now stand under the part beside C115, their ground pads 2.8 mm from C115's and
# joined to it on F.Cu (hub_plan), so the loop closes on the top layer on the digital side instead of
# through the planes 16 mm across. The boost's: L102 left of the part, its LP pad up into pins 1 and
# 24's fill, D101 above it, C121 above D101's cathode.
BOOST = {
    "U104": (0.0, 0.0, 0),
    "L102": (-6.05, -1.1, 90),    # +5V0 (1) below, LP (2) above, into the LP fill
    "D101": (-3.6, -6.2, 180),   # anode (2) on the LP fill, cathode (1) on +14V's
    "C121": (-1.2, -8.7, 0),     # +14V (1) on +14V's fill, GND (2) to its plane via
    "C114": (-6.0, 4.4, 270),    # +5V0 (1) up into the fill under L102's +5V0 pad
    "C115": (-2.9, 3.65, 0),     # +5V0 (1) on the INN pins' fill, GND (2) toward C125's
    "C125": (2.35, 4.2, 180),     # GND (2) left, beside C115's; -14V (1) right, on D102's anode fill
    "C126": (2.35, 6.7, 180),
    "D102": (6.0, 3.2, 270),    # cathode (1) up in the LN fill, anode (2) down in -14V's
    "L103": (11.1, 2.35, 0),    # LN (1) left in the LN fill, GND (2) right
}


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
        ("VBUS", rel("U103", [(0.9, -0.55), (3.7, -0.55), (3.7, 0.05), (2.0, 0.05), (2.0, -0.16), (0.9, -0.16)])),
        ("VBUS", rel("U103", rect(-1.0, -2.75, -0.55, -0.95))),
        ("+5V0", rel("U103", rect(-8.85, 0.68, -0.55, 3.0))),
        # Task 15e (review I-6): the output capacitors under it, the first (C110) with its ground pad
        # at PGND (pin 4) by its own fill, the other two (C111, C148) on a ground bar of their own.
        ("GND", rel("U103", rect(0.45, 0.6, 1.95, 3.0))),
        ("GND", rel("U103", rect(-8.85, 5.0, -2.9, 6.25))),
        # U104 (Task 15f, review 2's B-1 and N-6, BOOST): LP (pins 1 and 24) to L102's LP pad and
        # D101's anode; +5V0 (pins 5, 6) to L102's other pad, C114 and C115; +14V (pin 23's stub) to
        # D101's cathode and C121; LN (pins 13, 14) to D102's cathode and L103; -14V from D102's anode
        # to C125 and C126 (pin 15 joins it by a via, hub_plan).
        ("P14_LP", rel("U104", [(-5.65, -6.95), (-4.45, -6.95), (-4.45, -2.45), (-1.05, -2.45), (-1.05, -1.05),
                                (-4.8, -1.05), (-4.8, -3.1), (-7.2, -3.1), (-7.2, -4.6), (-5.65, -4.6)])),
        ("+5V0", rel("U104", [(-7.2, 0.9), (-4.8, 0.9), (-4.8, 0.45), (-2.05, 0.45), (-2.05, 1.55), (-3.35, 1.55),
                              (-3.35, 4.375), (-4.35, 4.375), (-4.35, 3.95), (-7.2, 3.95)])),
        ("+14V", rel("U104", [(-4.0, -9.6), (-0.55, -9.6), (-0.55, -2.05), (-0.95, -2.05), (-0.95, -3.4),
                              (-4.0, -3.4)])),
        ("P14_LN", rel("U104", [(2.1, 0.65), (9.1, 0.65), (9.1, 3.55), (5.25, 3.55), (5.25, 1.55), (2.1, 1.55)])),
        ("-14V", rel("U104", [(3.25, 3.3), (4.4, 3.3), (4.4, 4.1), (6.75, 4.1), (6.75, 7.6), (3.25, 7.6)])),
    ]
    return [(net, "F.Cu", pts, f"{net} fill F.Cu {i}", 2 + i) for i, (net, pts) in enumerate(f)]


def adc_corner(split, H, notch, ldo):
    """The ADC's corner (Task 15c; Task 15e): the AGND side's part that is not the analog area, where
    the ADC's digital pins, its digital lines' test points' way to the star point, the star point, the
    case bond and stud, and the analog linear regulators stand (their +-14 V inputs are digital
    supplies). From the ADC's courtyard (`notch`) to the split's gap and the rear edge, wider below
    the ADC (`ldo`: the regulators' block's left edge and top)."""
    e = board_rules.EDGE
    x1 = split - 0.5
    return [(notch[0], notch[1]), (x1, notch[1]), (x1, H - e), (ldo[0], H - e), (ldo[0], ldo[1]),
            (notch[0], ldo[1])]


def analog_area(split, H, notch, ldo):
    """The hub's analog area (Task 15b): the AGND side of the split, 1 mm short of its gap, less the
    ADC's corner (adc_corner). Every part of the mics' and front ends' sheets that carries only
    analog nets stands inside it (tests/test_layout.py); no digital net's copper may enter it
    (board_rules.py's rule). Task 15e: the booth header's corner is no longer cut out of it, since
    the split now runs through the header and its digital pins stand over GND."""
    e = board_rules.EDGE
    x1 = split - 1.0
    return [(e, e), (x1, e), (x1, notch[1]), (notch[0], notch[1]), (notch[0], ldo[1]), (ldo[0], ldo[1]),
            (ldo[0], H - e), (e, H - e)]


KEEPOUT = "<keep-out>"
NO_VIA = "<no-via>"  # a rule area no via may stand in; tracks and fills allowed
NO_POUR = "<no-pour>"  # a rule area no fill may pour into; tracks and vias allowed
ALL_COPPER = ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu")
GROUNDS = ("GND", "AGND")
LDOS = ("U105", "U106", "U107", "U108", "U902")  # U902: the lever's, behind J901 (BOOTH_LDO)
# The analog regulators' 10 uF input and output capacitors (Task 15f, review 2's N-3), from the
# regulator's center (rotation 0): "Place the input and output capacitors as close to the pin as
# possible, on the same side as the device; do not use vias between the capacitor and the pin"
# (TPS7A49, SBVS121E, August 2010 revised May 2015, section 9.1.3; the TPS7A30's SBVS125D, June 2015,
# asks the same), as its layout example has them (SBVS121E section 11.2, Figure 37): the input
# capacitor's pad on the input pins' bar (fanout.ldo_inputs) on the right, its ground back under pin 5
# to the exposed pad on F.Cu (LDO_CIN_GND); the output capacitor upright on the left across pin 1
# (OUT) and pin 4 (GND), the feedback pin's (2) way out between its pads. Each is joined to its pins
# by F.Cu alone (hub_plan's power joins).
LDO_CAPS = ((5.45, 0.0, 0), (-4.3, 0.0, 270))   # input, output: (dx, dy, rotation)
LDO_CIN_GND = 1.65                               # the input capacitor's ground run, below the part's center
# The noise-reduction capacitor (NR, pin 6) above the part (Task 15f's first trial: with the input
# capacitor on the input pins' bar, pins 6 and 7 are boxed in, and the router found no way out): NR
# runs in under the part between the pins and the exposed pad's copper (hub_lib.DGN_COPPER) and up past
# pin 8 to its capacitor's pad, as Task 15e's router laid it.
LDO_NR_CAP = (2.3, -2.5, 0)
LDO_NR_IN = 1.16                                 # NR's run under the part, from its center
# The buck's NR/SS capacitor, from U103's center (pin 8 at (0.25, -0.925)): its NR/SS pad over the pin
BUCK_NRSS_CAP = (0.6, -3.4, 90)


def ldo_caps(comps, ref: str) -> tuple[str, str]:
    """A regulator's input and output capacitors: the 10 uF from its output (pin 1) to AGND, and the
    one before it in the sheet's order from its input (pin 5)."""
    pads = comps[ref].pads
    out = next(r for r, c in comps.items() if r.startswith("C") and set(c.pads.values()) == {pads["1"], "AGND"}
               and c.value == "10u 25V")
    cin = f"C{_refkey(out)[1] - 1}"
    assert set(comps[cin].pads.values()) == {pads["5"], "AGND"} and comps[cin].value == "10u 25V", (ref, cin)
    assert comps[out].pads["1"] == pads["1"] and comps[cin].pads["1"] == pads["5"], (ref, out, cin)
    return cin, out


def ldo_nr(comps, ref: str) -> str:
    """A regulator's noise-reduction capacitor: from its NR pin (6) to AGND."""
    nr = comps[ref].pads["6"]
    (cap,) = [r for r, c in comps.items() if r.startswith("C") and set(c.pads.values()) == {nr, "AGND"}]
    assert comps[cap].pads["1"] == nr, cap
    return cap


# The room an IC keeps from its own decoupling capacitors: SATELLITE_GAP courtyard to courtyard, and on
# the two fine-pitch parts enough for their pins' ways out and their plane vias (fanout.py).
SATELLITE_GAP = 0.5
PD_COMPARATOR = {"U502": (156.0, 52.0, 90), "R503": (162.5, 52.0, 90), "R504": (160.0, 52.0, 270),
                 "R508": (162.0, 56.5, 0), "R509": (158.0, 56.5, 180), "R505": (160.0, 48.0, 90)}
MCU_SERIES = 7.2  # the two series resistors' centers from the RP2354A's (XH-061)
# The link's receptacles stand their pins 3 mm inside their courtyards: their capacitors may touch
# the courtyard, or they would stand 4.5 mm from the supply pin (Task 15d, XH-050).
SATELLITE_MARGIN = {"U201": 1.6, "U301": 1.2, "U401": 0.0, "U402": 0.0}
SUPPLY_CLASSES = ("POWER", "RAIL", "ASUPPLY")
HUB_USB = fanout.UsbPlan(pitch=0.4, width=board_rules.CLASSES["hub"]["USB"][0], x_res=197.6, x_turn=206.0,
                         y_esd=102.0, y_j202=HUB_H - 3.68 - 0.2, rise=0.9)
# Every net crosses the split within this of the star point (XH-052; Task 15e, review I-5): 6 mm
# either side gives the 12 mm the crossings need (about twenty nets, the +-14 V feeds at their class's
# 0.5 mm, on F.Cu and B.Cu), and keeps each crossing's return detour through NT301 under about 6 mm, a
# tenth of the 28 to 63 mm the review measured on Task 15d's board.
CORRIDOR = 6.0
# Its rear side is open 2 mm farther since the booth pass: the lever's fault line crosses as well, and no part
# stands there. The longest detour is then about 8 mm.
CORRIDOR_REAR = CORRIDOR + 2.0
# The comparator inputs' two lanes across it, from its north edge, and how far down the outer layers stay
# empty over the gap beside them (Task 15j): the second lane, half a track and most of COUPLE_MM.
CMP_LANES = (0.2, 0.65)
CMP_KEEP = 1.2
# Three fiducials (review M-6; PCBWay asks for them with fine-pitch parts): 1 mm copper in a 2 mm mask
# opening, near three corners and not symmetric, so the board cannot be read turned round.
FIDUCIAL = ("Fiducial", "Fiducial_1mm_Mask2mm")
FIDUCIAL_KEEP = 1.5  # no part within this of a fiducial's centre (its mask opening and a margin)


def FIDUCIALS(W, H):  # noqa: N802 (a table, computed from the board's size)
    return {"FID1": (3.5, H - 3.5), "FID2": (W - 3.5, 62.0), "FID3": (3.5, 24.0)}


# The board's mounting holes (Task 15h; the case design's section 5, Takachi AUPE): the board stands on
# standoffs from the case's bottom cover, its front edge held by the panel's connectors. H301, the
# case stud, is the one plated hole and the one metal standoff (the star point's bond to the case,
# design section 11); these three are unplated M3 holes on nylon standoffs, no copper of any net
# within MOUNT_KEEP of their centers on the outer layers, so a nylon screw's head (5.5 mm) and its
# standoff touch none. Placed where Task 15g's routed board had no part, track or via within 3.6 mm.
MOUNT = ("MountingHole", "MountingHole_3.2mm_M3")
MOUNT_KEEP = 3.6
# The air sensor's board is too small for M3.
SMALL_MOUNT = {"air": ("MountingHole", "MountingHole_2.2mm_M2")}


def MOUNTS(W, H):  # noqa: N802 (a table, computed from the board's size)
    return {"H1": (5.0, H - 11.0), "H2": (219.5, H - 4.5), "H3": (W - 4.5, 83.5)}


# The ADC's reference and regulator capacitors (review I-2), relative to the ADC's centre (rotation
# 90: its north pins, 33 to 48, at y -5.675, their tips at -6.45, its courtyard at -6.7): each just
# outside the courtyard, its pin's pad straight below it, joined by ADC_TRACKS on F.Cu, no via
# (ADS8588S SBAS642A section 11.1, p.52, Figure 11-1). REFCAP (pins 44, 45) and REFIO (42), the two
# 10 uF, side by side; REGCAP1 (36) beside them; REGCAP2 (39) one row out, its track between them.
# Task 15f (review 2's N-17): REGCAP2's and REGCAP1's capacitors as 0402s in the row beside REFIO's,
# each pad within 2 mm of its pin, and one of AVDD's 1 uF (C305) against pin 48, the corner pin, whose
# nearest was 5.5 mm and two vias away.
# Task 15g (hardware review 3, M-1): DVDD's 1 uF (C310) out from its pin (23, on the east row, x
# +5.675), its +3V3 pad 0.78 mm beyond the pin's tip on F.Cu, half a pin south of it, so ADC_DOUTA's
# fan-out via (pin 24, just north) keeps its place; its AGND pad beyond. The rail comes to the
# capacitor from the corridor, so the pin's decoupling is no longer 19 mm of track upstream of it.
# M-2: AVDD's pin 1 (the south row's first) its own 1 uF (C306) straight below it the same way (3.05 mm
# off before); AVDD's pins 37 and 38 keep theirs through In3.Cu (XH-076: REGCAP1's and REGCAP2's
# capacitors hold the room beyond them).
ADC_CAPS = {"C302": (-2.12, -8.4, 90), "C301": (-0.1, -8.4, 90), "C303": (2.42, -8.0, 90),
            "C304": (1.42, -8.0, 90), "C305": (-4.2, -8.2, 90), "C310": (8.475, 1.25, 0),
            "C306": (-3.75, 8.2, 270)}
ADC_TRACKS = [("ADC_REFCAP", [(-1.75, -5.675), (-1.75, -7.2)]), ("ADC_REFCAP", [(-2.25, -5.675), (-2.25, -7.2)]),
              ("ADC_REFIO", [(-0.75, -5.675), (-0.75, -7.2)]), ("ADC_REGCAP1", [(2.25, -5.675), (2.25, -7.45)]),
              ("ADC_REGCAP2", [(0.75, -5.675), (0.75, -6.6), (1.42, -7.27), (1.42, -7.52)]),
              ("+5V_A", [(-3.75, -5.675), (-3.75, -6.6), (-4.2, -7.05), (-4.2, -7.425)]),
              ("+3V3", [(5.675, 0.75), (6.6, 0.75), (7.1, 1.25), (7.7, 1.25)]),
              ("+5V_A", [(-3.75, 5.675), (-3.75, 7.425)])]
ADC_TRACK_W = 0.25  # the pins are 0.3 mm wide at 0.5 mm: 0.225 mm from a 0.25 mm track to the next pin
# The photodiodes' TIA (review I-3), relative to U803 (rotation 0) at TIA_Y, midway between the two
# BNCs: each channel's feedback parts (R811, C806, R812; R816, C809, R817) upright against its own side
# of the part, its input resistor (R810, R815) at the end of the row, the summing junction a straight
# bus on F.Cu along the parts' pads (TIA_TRACKS), no via, the output a second bus. The channels' junctions
# stand 5 mm apart, U803's AGND pins (3, 5) between them; each is ringed by an AGND fill on F.Cu that no
# other net may enter (TIA_GUARDS; board_rules.GUARDS).
TIA_Y = 19.0
TIA_PARTS = {"U803": (0.0, 0.0, 0), "R811": (-4.45, -1.3, 270), "C806": (-5.95, -1.3, 270), "R812": (-7.45, -1.3, 270),
             "R810": (-9.75, -0.55, 0), "R816": (4.45, 0.0, 270), "C809": (5.95, 0.0, 270), "R817": (7.45, 0.0, 270),
             "R815": (9.75, 0.65, 180)}
TIA_TRACKS = [("PD1_SJ", [(-2.475, -0.55), (-8.925, -0.55)]), ("PD1_TIA", [(-2.475, -2.0), (-7.45, -2.0)]),
              ("PD2_SJ", [(2.475, 0.65), (8.925, 0.65)]), ("PD2_TIA", [(2.475, -0.635), (7.45, -0.635)])]
TIA_TRACK_W = 0.2
TIA_GUARDS = {"PD1": (-11.6, -3.0, -1.45, 1.3), "PD2": (1.45, -1.5, 11.6, 3.0)}


# Hardware review 4's parts, placed after every other so that none of those moves: `late_parts` finds
# them on the netlist, hub_plan places each at the pin it serves. m-5: C718 (one of the two 100 nF at
# the mics' INA181s) set at U701's supply pin (6), C705 staying at U703's (C718_AT; mic 1's nearest
# stood 4.7 mm off).
C718_AT = (25.9, 58.6, 90)


LATE_PADS = {"PG": {"1": "P5V0_EN", "2": "P5V0_PG"}, "+12V_PH backfeed": {"1": "+14V", "2": "+12V_PH"},
             "-12V_A backfeed": {"1": "-12V_A", "2": "-14V"}, "-12V_A clamp": {"1": "AGND", "2": "-12V_A"}}


def late_parts(comps) -> dict[str, str]:
    """The role of each part reviews 4 and 5 added: the feeds' clamps, U1002's 100 nF, MCU_RUN's test pad."""
    out = {}
    for m in ("MIC1", "MIC2"):
        (ref,) = [r for r, c in comps.items() if r.startswith("D") and c.pads == {"1": f"{m}_PH", "2": "AGND"}]
        out[f"{m} clamp"] = ref
    caps = sorted((r for r, c in comps.items() if r.startswith("C") and c.value == "100n"
                   and set(c.pads.values()) == {"AMB_5V", "GND"}), key=_refkey)
    assert len(caps) == 2, caps
    out["U1002"] = caps[-1]
    # Task 15j: the comparator inputs' 100 pF, the lockout's PG resistor and the three fault diodes
    for n in (1, 2):
        (out[f"PD{n}_CMP cap"],) = [r for r, c in comps.items() if r.startswith("C") and f"PD{n}_CMP" in c.pads.values()]
    for role, pads in LATE_PADS.items():
        (out[role],) = [r for r, c in comps.items() if c.pads == pads and r[0] in "RD" and c.value != "1N4004GP"]
    (out["RUN"],) = [r for r, c in comps.items() if r.startswith("TP") and c.pads == {"1": "MCU_RUN"}]
    return out


def _decouplers(comps, fixed) -> list[tuple[str, str, str, str, str]]:
    """Each decoupling capacitor not yet placed: (cap, its supply pad, the IC, that IC's pin, the net).
    A decoupling capacitor is a surface two-pad C from a supply (board_rules' POWER, RAIL and ASUPPLY
    nets) to a ground. Its IC is one of its own sheet's ICs on that supply, taken in turn so each IC,
    and each of an IC's pins (adjacent pins of the net counted as one), gets one before any gets two;
    an IC on the other ground (and not on the capacitor's) is not its IC (a mic's phantom filter, on AGND, is not
    the GND-side sense amplifier's). The power sheet's capacitors are the converters' and regulators'
    own, placed with them (the switchers' by hand, Task 15b)."""
    supplies = {n for c in SUPPLY_CLASSES for n in board_rules.CLASSES["hub"][c][2]}
    out, count = [], {}
    for ref in sorted(comps, key=_refkey):
        c = comps[ref]
        if not ref.startswith("C") or ref in fixed or len(c.pads) != 2 or c.mod.startswith("CP_"):
            continue
        if c.sheetfile == "power.kicad_sch":  # the supplies' own capacitors: their block, below
            continue
        nets = set(c.pads.values())
        sup = [n for n in nets if n in supplies]
        if len(sup) != 1 or not nets & set(GROUNDS):
            continue
        net = sup[0]
        ground = (nets & set(GROUNDS)).pop()
        other = (set(GROUNDS) - {ground}).pop()
        sites = []  # (ic, first pin of a run of adjacent pins on the net)
        for ic in sorted((r for r in comps if r.startswith("U") and comps[r].sheetfile == c.sheetfile
                          and (ground in comps[r].pads.values() or other not in comps[r].pads.values())),
                         key=_refkey):
            pins = sorted((int(k) for k, v in comps[ic].pads.items() if v == net and k.isdigit()))
            run = None
            for n in pins:
                if run is None or n != run[-1] + 1:
                    run = [n]
                    sites.append((ic, str(n)))
                else:
                    run.append(n)
        if not sites:
            continue
        ic, pin = min(sites, key=lambda s: (count.get(s[0], 0), count.get(s, 0)))
        count[ic] = count.get(ic, 0) + 1
        count[(ic, pin)] = count.get((ic, pin), 0) + 1
        pad = next(k for k, v in c.pads.items() if v == net)
        out.append((ref, pad, ic, pin, net))
    return out


def _farads(value: str) -> float:
    """A capacitor's value ("100n", "10u", "22u 10V") in farads."""
    m = re.match(r"([\d.]+)\s*([pnu]?)", value)
    return float(m.group(1)) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "": 1.0}[m.group(2)]


def _smallest_first(comps, decouplers):
    """The decouplers in their order, but at each IC's pin the smallest capacitor first, so it takes
    the spot nearest the pin (Task 15d, XH-050: U401's 10 uF had taken it from its 100 nF)."""
    first = {}
    for k, (ref, pad, ic, pin, net) in enumerate(decouplers):
        first.setdefault((ic, pin), k)
    return sorted(decouplers, key=lambda d: (first[(d[2], d[3])], _farads(comps[d[0]].value)))


def _supply_sites(ic, net) -> list[str]:
    """The first pin of each run of adjacent pins of `ic` on `net`."""
    pins, out = sorted(int(k) for k, v in ic.pads.items() if v == net and k.isdigit()), []
    for i, n in enumerate(pins):
        if not i or n != pins[i - 1] + 1:
            out.append(str(n))
    return out


def _pin_target(comps, at, ic, pin, out=1.2):
    """A point `out` mm beyond `pin`'s outer end, along the pin (fanout.pad_axis), away from the
    part's body: its courtyard's centre, which for a through-hole part (the link's AFBR receptacles,
    whose origin is pin 1) is not its origin (Task 15d, XH-050)."""
    c = comps[ic]
    x0, y0, x1, y1 = placed_box(geometry(c.lib, c.mod)[0], *at[ic])
    q = next(q for q in fanout.board_pads({ic: c}, {ic: at[ic]}) if q.num == pin)
    ux, uy = fanout.pad_axis(q, ((x0 + x1) / 2, (y0 + y1) / 2))
    reach = max(q.w, q.h) / 2
    return (q.x + ux * (reach + out), q.y + uy * (reach + out))


def hub_plan(comps):
    """The hub's floor plan (Task 15c, six layers; the module's text has the plan)."""
    front, x_end = pack_front(comps, HUB_FRONT, HUB_FRONT_GAP)
    W = math.ceil(x_end + 2.0)
    H = HUB_H
    # Room round every IC for its decoupling capacitors and its pins' ways out, more round the two
    # fine-pitch parts (Task 15c).
    margins = {r: 1.5 for r in comps if r.startswith("U")}
    margins.update({"U201": 2.6, "U301": 1.6})
    p = Placer(comps, W, H, margin=0.9, margins=margins)
    room = front.pop(BOOTH_FACE)[0]
    j9 = comps["J901"]
    j9box = geometry(j9.lib, j9.mod)[0]
    # The planes split through the booth header at its spare pin 5 (Task 15e, review I-5): its analog
    # pins (6 to 9, the lever's) at its left end stand over AGND, its digital pins (1 to 4) over GND.
    # Its pins face the room; it stands clear of J805's courtyard, which its left end reaches past.
    assert j9.pads["5"].startswith("unconnected-"), "the booth header's pin 5 is the split's spare pin"
    split = round(room + SPLIT_IN_ROOM, 2)
    j805 = placed_box(geometry(comps["J805"].lib, comps["J805"].mod)[0], *front["J805"])[3]
    front["J901"] = (round(split + geometry(j9.lib, j9.mod)[1]["5"][0][0], 3), round(j805 + 0.6 + j9box[3], 3), 180)
    for ref, (x, y, rot) in front.items():
        p.fix(ref, x, y, rot)
    p.block((room, 0, room + BOOTH_ROOM, BOOTH_DEPTH))
    xs = {r: front[r][0] for r in front}
    mic_r = (xs["J702"] + xs["J801"]) / 2 - 1.0
    e = board_rules.EDGE
    for ref, (fx, fy) in FIDUCIALS(W, H).items():  # board-only marks: nothing else stands on them
        p.block((fx - FIDUCIAL_KEEP, fy - FIDUCIAL_KEEP, fx + FIDUCIAL_KEEP, fy + FIDUCIAL_KEEP))
    for ref, (mx, my) in MOUNTS(W, H).items():  # and the unplated mounting holes, their keep-out round
        p.block((mx - MOUNT_KEEP, my - MOUNT_KEEP, mx + MOUNT_KEEP, my + MOUNT_KEEP))

    # The ADC at the analog half's right edge, inputs (pins 49-63) to the left, its digital pins
    # (9-15 on its rear face, 24-25 on its right) toward the star point; the star point on the split
    # beside them, the case bond and stud behind it.
    adc_x, adc_y = split - 11.0, 62.0
    p.fix("U301", adc_x, adc_y, 90)
    star = (split, adc_y + 3.0)
    p.fix("NT301", *star, 0)
    # NT302 turned so its CASE pad faces H301, the case stud, and its AGND pad the split, a millimetre
    # clear of the gap's keep-out (Task 15e's trials 3, 4 and 7: at split - 3 its CASE pad met the gap,
    # and facing it the router found no way to H301)
    p.fix("NT302", split - 4.0, adc_y + 9.0, 180)
    p.fix("H301", split - 9.0, adc_y + 17.0, 0)
    adc = placed_box(geometry(comps["U301"].lib, comps["U301"].mod)[0], *p.at["U301"])
    notch = (adc[0] - 1.0, adc[1] - 1.0)  # the ADC's corner: the ADC, its supplies, the star point
    ldo = (notch[0] - 14.0, adc_y + 10.0)  # and below it, wider, the analog linear regulators
    # Every crossing of the split runs within CORRIDOR of the star point (review I-5): no part stands
    # in the corridor's mouth on the digital side, where the crossings fan out.
    lo, hi = star[1] - CORRIDOR, star[1] + CORRIDOR
    p.block((split + 1.0, lo, split + 5.0, star[1] + CORRIDOR_REAR))
    # A probe pair for bring-up, AGND and GND either side of the corridor's front end (review M-7).
    p.fix("TP305", split - 2.5, hi + 3.5, 0)
    # The photodiode comparator's top divider resistors (R502, R507) at the corridor's north mouth on the
    # analog side, their divider nodes (PDn_CMP, ~6 kohm) toward the corridor, so those nodes cross it
    # short to the comparator just north of its digital mouth (Task 15f, review 2's N-7; hub_plan's put()).
    for ref, dx in (("R502", -1.25), ("R507", -2.95)):
        assert comps[ref].pads["2"].endswith("_CMP")
        p.fix(ref, split + dx, lo - 2.4, 270)  # pad 2 (the node) south, toward the corridor
    p.fix("TP106", split + 2.5, lo - 2.5, 0)
    # The ADC's reference and regulator capacitors at their pins, on F.Cu (review I-2; ADS8588S
    # SBAS642A section 11.1, p.52: REFIO and REFCAP "directly connected", no vias): adc_caps().
    assert comps["C310"].pads == {"1": "+3V3", "2": "AGND"} and comps["U301"].pads["23"] == "+3V3"
    assert comps["C306"].pads == {"1": "+5V_A", "2": "AGND"} and comps["U301"].pads["1"] == "+5V_A"
    for ref, (dx, dy, rot) in ADC_CAPS.items():
        p.fix(ref, adc_x + dx, adc_y + dy, rot)
    # The photodiodes' TIA (U803) behind the two BNCs, its summing junctions' parts against its pins
    # (review I-3): tia_parts().
    tia = ((xs["J804"] + xs["J805"]) / 2, TIA_Y)
    for ref, (dx, dy, rot) in TIA_PARTS.items():
        p.fix(ref, tia[0] + dx, tia[1] + dy, rot)
    # The MCU turned so its ADC pins (1-15) face the front and the star point, its USB pins (51, 52)
    # face right, toward the pair's run down to the receptacle on the rear edge (fanout.usb_pair).
    mcu = (190.0, 70.0, 270)
    p.fix("U201", *mcu)
    usb = fanout.usb_parts(mcu, HUB_USB)
    r_dp = next(r for r, c in comps.items() if r.startswith("R") and set(c.pads.values()) == {"MCU_USB_DP", "USB_DP"})
    r_dm = next(r for r, c in comps.items() if r.startswith("R") and set(c.pads.values()) == {"MCU_USB_DM", "USB_DM"})
    assert comps[r_dp].pads["1"] == "MCU_USB_DP" and comps[r_dm].pads["1"] == "MCU_USB_DM"
    # The two 33 ohm resistors at CONVST's and ADC_SCLK's pins (5 and 9, XH-061), upright just past the
    # fan-out's vias, in line with their pins' ways out (dx: what the fan-out moves them), and room beyond them for their other ends' vias.
    for ref, net, pin, dx in (("R213", "CONVST", "5", -0.119), ("R214", "ADC_SCLK", "9", -0.094)):
        assert comps[ref].pads["1"] == comps["U201"].pads[pin] == net, ref
        px, _ = kp.place_point(*mcu, *geometry(comps["U201"].lib, comps["U201"].mod)[1][pin][0])
        p.fix(ref, px + dx, mcu[1] - MCU_SERIES, 90)
    p.block((mcu[0] - 1.6, mcu[1] - MCU_SERIES - 2.6, mcu[0] + 2.4, mcu[1] - 4.0))
    p.fix(r_dp, *usb["R_DP"])
    p.fix(r_dm, *usb["R_DM"])
    p.fix("U202", *usb["U202"])
    p.fix("J202", *usb["J202"])
    # The core regulator (Task 15f, review 2's N-2): its five parts fixed at the RP2354A's pins as
    # Raspberry Pi's layout has them (fanout.CORE_REG), before anything else takes that room.
    mcu_sheet = comps["U201"].sheetfile
    core = {"CIN": next(r for r, c in comps.items() if r.startswith("C") and c.sheetfile == mcu_sheet
                        and set(c.pads.values()) == {"+3V3", "GND"} and c.value == "4.7u"),
            "COUT": next(r for r, c in comps.items() if r.startswith("C") and c.sheetfile == mcu_sheet
                         and set(c.pads.values()) == {"+1V1", "GND"} and c.value == "4.7u"),
            "L": next(r for r, c in comps.items() if r.startswith("L") and "MCU_VREG_LX" in c.pads.values()),
            "CFLT": next(r for r, c in comps.items() if r.startswith("C") and "MCU_VREG_AVDD" in c.pads.values()),
            "RFLT": next(r for r, c in comps.items() if r.startswith("R") and "MCU_VREG_AVDD" in c.pads.values())}
    for role, at in fanout.core_regulator_parts(mcu).items():
        p.fix(core[role], *at)
    # keep the pair's run free of parts: along it right of the MCU, then down to U202; and the
    # regulator's room below it
    yc = mcu[1] + 0.6 - HUB_USB.rise
    p.block((mcu[0] + 4.2, yc - 1.6, HUB_USB.x_turn + 1.4, yc + 1.6))
    p.block((mcu[0] + 4.2, yc + 1.6, mcu[0] + fanout.CORE_FEED[0] + 0.5, mcu[1] + 5.0))
    p.block((HUB_USB.x_turn - 1.6, yc, HUB_USB.x_turn + 1.6, HUB_USB.y_esd))
    p.fix("J101", W - 12.0, H - 6.0, 0)           # the NP-F bays' one connector, rear edge
    p.fix("SW601", 192.0, H - 4.0, 0)             # the status LED's switch, rear edge
    p.fix("D601", 182.0, H - 2.5, 0)              # the status LED, rear edge only
    # The expansion header on the digital side just behind the corridor, its analog pins (9, 10 and 12)
    # nearest it, so they reach the analog side through it (review I-5); its digital pins behind.
    p.fix("J601", split + 6.0, hi + 16.0, 180)
    # The switchers' power stages, each part at the pins it serves (Task 15b), so the switching
    # loops are short and the local fills on F.Cu join them: the buck's inductor at its SW pin,
    # its input capacitors at its VIN pins, its three output capacitors under VO and PGND (Task 15e,
    # review I-6); the boost/inverter's two inductors and two diodes at their pins, an input capacitor
    # at its INN pins and at L102, and two -14 V capacitors at D102's anode (review I-7).
    p.fix("U103", W - 18.0, 82.0, 0)              # buck, rear right corner
    p.fix("L101", W - 22.55, 82.25, 180)          # SW pad (1) at U103's pin 2
    p.fix("C107", W - 12.5, 81.75, 0)             # VBUS pad at U103's pin 6
    # and a 100 nF straight across VIN (6) and PGND (4), the input loop's smallest (Task 15f, review 2's
    # N-15; SLVSFP4B, March 2021, section 10.1: "The input capacitor or capacitors should be placed as
    # close as possible to the VIN and PGND pins of the device"), upright beside them past pin 5
    # (Task 15j: half a millimeter out, and C107 with it, so pin 5, PG, has a via's room before it)
    p.fix("C109", W - 15.5, 82.25, 270)
    # and its NR/SS capacitor straight above pin 8, its pad on the pin's line (Task 15f's first trial
    # left the pin boxed in by C109 and the pins' own joins)
    p.fix("C112", W - 18 + BUCK_NRSS_CAP[0], 82.0 + BUCK_NRSS_CAP[1], BUCK_NRSS_CAP[2])
    p.fix("C108", W - 19.5, 78.2, 90)             # VBUS pad at U103's pin 10
    p.fix("C110", W - 18.1, 84.85, 0)             # +5V0 pad under pin 3 (VOS), GND pad under pin 4 (PGND)
    p.fix("C111", W - 22.25, 86.25, 270)          # +5V0 pads up into the output fill, GND pads on a bar
    p.fix("C148", W - 25.5, 86.25, 270)
    for ref, (dx, dy, rot) in BOOST.items():      # boost/inverter, rear right corner (BOOST)
        p.fix(ref, W - 20.0 + dx, 98.5 + dy, rot)
    # The analog linear regulators in the ADC's corner, on AGND (review I-5): only their +-14 V inputs
    # (pins 5 and 8, on their right) cross the split, at the star point; their outputs (pin 1, on
    # their left) a short way from the analog fills, +5V_A's (the ADC's) first.
    ldo_x = ldo[0] + 4.0
    p.fix("U902", split + BOOTH_LDO[0], BOOTH_LDO[1], 0)
    p.fix("U107", ldo_x, ldo[1] + 4.0, 0)         # +5V_A
    p.fix("U105", ldo_x, ldo[1] + 12.0, 0)        # +12V_A
    p.fix("U108", ldo_x, ldo[1] + 20.0, 0)        # -12V_A
    p.fix("U106", ldo_x, ldo[1] + 28.0, 0)        # +12V_PH, toward the phantom feeds at the XLRs
    # Each one's input and output capacitors at its pins (Task 15f, review 2's N-3; LDO_CAPS)
    for u in LDOS:
        x, y, _ = p.at[u]
        for ref, (dx, dy, rot) in zip(ldo_caps(comps, u), LDO_CAPS):
            p.fix(ref, x + dx, y + dy, rot)
        p.fix(ldo_nr(comps, u), x + LDO_NR_CAP[0], y + LDO_NR_CAP[1], LDO_NR_CAP[2])

    def rect(x0, y0, x1, y1):
        return (x0, y0, x1, y1)

    analog_side = rect(0, 0, split - 1.0, H)
    digital_side = rect(split + 1.0, 0, W, H)
    side = lambda ref: analog_side if comps[ref].sheetfile in ("mics.kicad_sch", "analog.kicad_sch", "adc.kicad_sch") \
        and not set(comps[ref].pads.values()) & {"GND"} else digital_side

    regions = {}
    review4 = late_parts(comps)

    def put(refs, r):  # the first block a part is put in is its block
        for ref in refs:
            if ref not in p.at and ref not in regions and ref not in review4.values():
                regions[ref] = r

    sheet = lambda n: [r for r in comps if _refkey(r)[1] // 100 == n or (n == 10 and _refkey(r)[1] >= 1000)]
    mic1 = [r for r in sheet(7) if comps[r].pads and any("MIC1" in v for v in comps[r].pads.values())]
    mic2 = [r for r in sheet(7) if comps[r].pads and any("MIC2" in v for v in comps[r].pads.values())]
    # The phantom feeds' sense (review I-4): the shunts, the INA181s and their capacitors stand with
    # their mic's parts at its XLR (the mic lists below); only the INA181s' outputs (SENSE) cross the
    # split, at the star point, to their dividers and filters beside the MCU's ADC pins.
    phantom_out = ["R704", "R716", "C706", "C719", "R725", "R726"]
    mid = (xs["J701"] + xs["J702"]) / 2
    ldo_parts = ["U105", "U106", "U107", "U108", *(f"C{n}" for n in range(129, 145)),
                 *(f"R{n}" for n in range(114, 122))]
    corner_low = rect(ldo[0], ldo[1], split - 1, H - 1)
    put(ldo_parts, corner_low)
    # The photodiodes' edge comparator beside the star point (Task 15f, review 2's N-7, the I-3
    # residue): its input dividers' top resistors (R502, R507) fixed at the corridor's north mouth on
    # the analog side (above), the comparator (U502) and its dividers' and hysteresis resistors just
    # north of the corridor's digital mouth, so the dividers' ~6 kohm nodes (PDn_CMP) run only from the
    # mouth to the comparator; the TIA's outputs, low impedance, take the long way from the TIA. The
    # resistors stay on the analog side because the TIA's outputs (class ANALOG) may not cross the
    # split. Not south-east of the mouth: the raw supplies and CASE run that way to the switchers
    # (Task 15f's first trial boxed the comparator in there).
    # Fixed where Task 15j's board had them, which the inputs' lanes below are drawn for.
    for ref, at in PD_COMPARATOR.items():
        p.fix(ref, *at)
    put([f"TP{n}" for n in range(301, 305)], corner_low)  # the analog rails' test points
    # the ADC's lines' test points north of the corridor's mouth, clear of the supplies' run south-east
    # from it to J601 and the switchers (Task 15e's eighth trial: south of it, two were left open)
    put([f"TP{n}" for n in range(306, 312)], rect(split + 14.5, 45, split + 30, lo - 1.5))  # the ADC's lines'
    put(["C145", "C146", "C147"], rect(W - 32, 66, W - 18, 80))  # U109's (TPS7A2033) own capacitors
    put(phantom_out, rect(168, 46, 200, 66))
    put(["U705"], rect(mic_r - 8, 50, mic_r + 20, 80))
    # Each feed's shunt, sense amplifier and their capacitors in its mic's front third, nearer the
    # jack than the regulators that feed them (review I-4).
    for refs, x0, x1 in ((("R701", "U701", "C704", "C705"), 0, mid), (("R713", "U703", "C717", "C718"), mid, mic_r)):
        put([r for r in refs if r in comps], rect(x0, 21, x1, 66))
    put(mic1, rect(0, 21, mid, H))
    put(mic2, rect(mid, 21, mic_r, H))
    put(sheet(7), rect(0, 21, mic_r, H))
    put(sheet(8), rect(mic_r, 16, split - 1, 52))
    put(sheet(3), rect(notch[0], notch[1], split - 1, H - 1))
    # the booth's: the lever's supply and windows over AGND, the button's loop and the fault lines' parts
    # over GND
    lever = [r for r in sheet(9) if any(board_rules.net_class("hub", n) in ("ANALOG", "ASUPPLY") or n == "AGND"
                                        for n in comps[r].pads.values())]
    put(lever, rect(mic_r + 25, 16, split - 1, 52))
    put(sheet(9), rect(split + 1, 17, split + 22, 52))
    put(sheet(10), rect(split + 1, 17, xs["J1001"] + 16.8, 52))  # none over AGND
    put(sheet(4), rect(xs["U401"] - 4.6, 13, xs["U402"] + 10.2, 32))
    put(sheet(5), rect(split + 1, 26, W - 1, 60))
    put(sheet(2), rect(174, 54, 210, 90))
    put(sheet(6), rect(split + 8, H - 16, 202, H))
    put(sheet(1), rect(208, 58, W, H))
    p.keep(json.loads(KEPT_PLACES.read_text()))
    p.fix("U903", *BOOTH_WINDOWS)
    # Each ESD part at its connector first (the connectors are fixed), then the ICs, then each
    # decoupling capacitor at its IC's pin, then the rest.
    # Each ESD part at its connector's pins (XH-051): at the pads of the nets it shares with them.
    # Those whose ground is their connector's own half go first, so a part placed across the split
    # (the booth header's, XH-055) does not take their room (Task 15c's D901 and D902 pushed J1001's
    # D1002 and D1003 15 and 18 mm off; Task 15d, XH-051).
    def esd_order(ref):
        c = comps[ref]
        own = []
        for net in c.pads.values():
            for j in (r for r in front if net in comps[r].pads.values() and net not in GROUNDS):
                own.append(p.at[j][0] < split)
        ground_left = "AGND" in c.pads.values()
        return (not own or any(o != ground_left for o in own), _refkey(ref))

    for ref in sorted((r for r, c in comps.items() if c.value == "ESD2CAN24" and r not in p.at), key=esd_order):
        c = comps[ref]
        pulls = []
        for num, net in c.pads.items():
            if net in GROUNDS or net.startswith("unconnected-"):
                continue
            for j in (r for r in front if net in comps[r].pads.values()):
                jnum = next(k for k, v in comps[j].pads.items() if v == net)
                jx, jy = kp.place_point(*p.at[j], *geometry(comps[j].lib, comps[j].mod)[1][jnum][0])
                pulls.append((num, (jx, jy)))
        assert pulls, f"{ref}: no connector shares its nets"
        reg = analog_side if "AGND" in c.pads.values() else digital_side
        regions.pop(ref, None)
        # its connector's room narrowed as an IC's is for its capacitors (Task 15d, XH-051)
        conns = sorted({j for j in front if set(c.pads.values()) & set(comps[j].pads.values()) - set(GROUNDS)})
        for j in conns:
            p.relax(j, SATELLITE_GAP, -1)
        p.place_near(ref, [pulls], reg, radius=14.0)
        for j in conns:
            p.relax(j, SATELLITE_GAP, +1)

    # Each fiber LED's switched loop at the LED (Task 15d, XH-050): its 43 ohm at its anode pins, its
    # FET at its cathode pin, and its own 100 nF at the resistor's +5V0 end, in the room below the
    # LEDs; the comparator's gate line is the long one.
    for led in ("U503", "U504"):
        nets = comps[led].pads
        anode = next(n for n in nets.values() if n.endswith("_A"))
        cathode = next(n for n in nets.values() if n.endswith("_K"))
        pin = lambda net: next(kp.place_point(*p.at[led], *geometry(comps[led].lib, comps[led].mod)[1][k][0])
                               for k, v in sorted(nets.items()) if v == net)
        res = next(r for r, c in comps.items() if r.startswith("R") and anode in c.pads.values())
        fet = next(r for r, c in comps.items() if r.startswith("Q") and cathode in c.pads.values())
        box = placed_box(geometry(comps[led].lib, comps[led].mod)[0], *p.at[led])
        below = rect(box[0], box[3], box[2], box[3] + 12.0)
        for ref, pulls in ((fet, [(k, pin(cathode)) for k, v in comps[fet].pads.items() if v == cathode]),
                           (res, [(k, pin(anode)) for k, v in comps[res].pads.items() if v == anode])):
            regions.pop(ref, None)
            p.place_near(ref, [pulls], below, radius=8.0)
        feed = next(kp.place_point(*p.at[res], *geometry(comps[res].lib, comps[res].mod)[1][k][0])
                    for k, v in comps[res].pads.items() if v == "+5V0")
        cap = next(r for r in sorted(comps, key=_refkey) if r.startswith("C") and (r not in p.at or r in p.kept)
                   and comps[r].sheetfile == comps[led].sheetfile and set(comps[r].pads.values()) == {"+5V0", "GND"}
                   and comps[r].value == "100n")
        regions.pop(cap, None)
        p.place_near(cap, [[(k, feed) for k, v in comps[cap].pads.items() if v == "+5V0"]], below, radius=6.0)
    # The USB ESD part's VBUS capacitor at its pin 5 (Task 15d, XH-050), beside the pair, which
    # runs on through the part to the receptacle (fanout.usb_pair)
    jtop = placed_box(geometry(comps["J202"].lib, comps["J202"].mod)[0], *p.at["J202"])[1]
    p.block((HUB_USB.x_turn - 1.6, HUB_USB.y_esd, HUB_USB.x_turn + 1.6, jtop))
    vbus_cap = next(r for r, c in comps.items() if r.startswith("C") and set(c.pads.values()) == {"USB_VBUS", "GND"})
    q5 = next(q for q in fanout.board_pads({"U202": comps["U202"]}, {"U202": p.at["U202"]})
              if comps["U202"].pads[q.num] == "USB_VBUS")
    regions.pop(vbus_cap, None)
    p.relax("U202", SATELLITE_GAP, -1)
    p.place_near(vbus_cap, [[(k, (q5.x, q5.y)) for k, v in comps[vbus_cap].pads.items() if v == "USB_VBUS"]],
                 digital_side, radius=5.0)
    p.relax("U202", SATELLITE_GAP, +1)
    p.place_free({r: v for r, v in regions.items() if r.startswith("U") and r not in p.at})
    # Task 15g (hardware review 3, M-12): the TPS7A20's (U109) input (pin 1) and output (pin 5)
    # capacitors and the ambient load switch's (U1001) two output capacitors (pin 6) at their pins,
    # before anything else takes that room (they stood 3.9 to 12.1 mm off: C145-C147's block was
    # beside the part, not at it, and C1002 and C1004 found room only past the booth's parts).
    for ic, caps in (("U109", (("C145", "1"), ("C146", "5"))), ("U1001", (("C1004", "6"), ("C1002", "6")))):
        p.relax(ic, 0.1, -1)  # courtyard to courtyard
        for cap, pin in caps:
            net = comps[ic].pads[pin]
            pad = next(k for k, v in comps[cap].pads.items() if v == net)
            assert set(comps[cap].pads.values()) == {net, "GND"}, cap
            regions.pop(cap, None)
            p.place_near(cap, [[(pad, _pin_target(comps, p.at, ic, pin, out=0.6))]], digital_side, radius=2.5)
        p.relax(ic, 0.1, +1)
    # Each ideal-diode controller's VCAP capacitor across its VCAP (1) and EN (3) pins, EN tied to ANODE
    # (Task 15f, review 2's N-22: C101 stood 7.5 mm off). LM74700-Q1 (SNOSD17G, December 2020) section
    # 12.1: "The charge pump capacitor across VCAP and ANODE pins must be kept away from the MOSFET";
    # it stands on the controller's far side from its FET.
    for u, cap in (("U101", "C101"), ("U102", "C103")):
        assert comps[cap].pads == {"1": comps[u].pads["1"], "2": comps[u].pads["3"]}, cap
        regions.pop(cap, None)
        p.relax(u, 0.1, -1)  # courtyard to courtyard: the pins' side faces the rear edge
        p.place_near(cap, [[("1", _pin_target(comps, p.at, u, "1", out=0.6)), ("2", _pin_target(comps, p.at, u, "3", out=0.6))]],
                     digital_side, radius=3.0)
        p.relax(u, 0.1, +1)
    # Then, as the Pico 2's reference layout has them (review M-5): the crystal's series resistor at
    # XOUT, the crystal at XIN and that resistor, and each load capacitor at the crystal's pad.
    def pads_on(ref, net):
        return [k for k, v in comps[ref].pads.items() if v == net]

    def pad_at(ref, net):
        k = pads_on(ref, net)[0]
        return kp.place_point(*p.at[ref], *geometry(comps[ref].lib, comps[ref].mod)[1][k][0])

    p.relax("U201", SATELLITE_MARGIN["U201"], -1)
    # The crystal's block beyond the RP2354A's fan-out vias on its XIN/XOUT side, and within 45 degrees
    # of straight out from those pins, so each leaves its pin by a straight lane on F.Cu, no via (the
    # MCU's escapes, below: Task 15d's MCU_XIN ran 15.9 mm with 4 vias).
    # The two lanes leave 0.4 mm apart, so they part: the crystal above-out of XIN, 1.3 mm clear of
    # the fan-out's vias (3.85 to 4.3 mm out from the pins), and the series resistor straight under
    # the crystal's XTAL pad (3), so that net is the resistor's pad against the crystal's, nothing
    # between them (Task 15e, review M-5: the first trial found no way from one to the other past
    # the crystal's ground pad's via).
    xin = next(k for k, v in comps["U201"].pads.items() if v == "MCU_XIN")
    q21 = next(q for q in fanout.board_pads({"U201": comps["U201"]}, {"U201": p.at["U201"]}) if q.num == xin)
    assert fanout.pad_axis(q21, mcu[:2]) == (-1.0, 0.0) or max(abs(a - b) for a, b in
                                                               zip(fanout.pad_axis(q21, mcu[:2]), (-1.0, 0.0))) < 1e-9
    # Each load capacitor's pad against its crystal pad, its ground pad outward (RP2350 data sheet's
    # crystal layout, the load capacitors' grounds close to the crystal's): C217 above XIN's pad (1),
    # C218 left of XTAL's (3), each just outside the crystal's courtyard.
    for ref, (dx, dy, rot) in (("Y201", (-5.55, -1.8, 180)), ("R202", (-6.65, 1.05, 90)),
                               ("C217", (-4.45, -4.6, 90)), ("C218", (-8.65, -0.95, 180))):
        regions.pop(ref, None)
        p.fix(ref, q21.x + dx, q21.y + dy, rot)
    for cap, net in (("C217", "MCU_XIN"), ("C218", "MCU_XTAL")):
        assert math.dist(pad_at(cap, net), pad_at("Y201", net)) < 2.0, cap
    p.relax("U201", SATELLITE_MARGIN["U201"], +1)
    # Decoupling at its pins (XH-050): each capacitor at its IC's pin, by its own sheet's rule above.
    # The ambient cable's 5 V capacitor (C1002, at the load switch's output) first: with the booth's
    # ESD part and its capacitor beside the load switch since Task 15e, it found room only 7.3 mm out.
    for ref, pad, ic, pin, net in sorted(_smallest_first(comps, _decouplers(comps, {*p.at, *review4.values()})),
                                         key=lambda d: d[0] not in ("C1002",)):
        reg = analog_side if "AGND" in comps[ref].pads.values() and comps[ic].sheetfile != "power.kicad_sch" else digital_side
        if ic == "U301":
            reg = rect(split - 22, 46, split - 1.0, H)
        regions.pop(ref, None)
        others = [n for n in _supply_sites(comps[ic], net) if n != pin]
        p.relax(ic, SATELLITE_MARGIN.get(ic, SATELLITE_GAP), -1)
        p.place_near(ref, [[(pad, _pin_target(comps, p.at, ic, n))] for n in [pin, *others]], reg, radius=7.0)
        p.relax(ic, SATELLITE_MARGIN.get(ic, SATELLITE_GAP), +1)
    p.place_free({r: v for r, v in regions.items() if r not in p.at})
    # Hardware review 4's (LATE parts, above), in the room left.
    del p.at["C718"]
    p.fix("C718", *C718_AT)
    for m in ("MIC1", "MIC2"):  # each clamp at whichever part of its feed's node has room beside it
        node = [r for r in sorted(p.at, key=_refkey) if r[0] in "RC" and f"{m}_PH" in comps[r].pads.values()]
        p.place_near(review4[f"{m} clamp"], [[("1", pad_at(r, f"{m}_PH"))] for r in node], rect(0, 21, mic_r, H),
                     radius=5.0, penalty=0.0)
    # U1002's beside its corner pin 10, the capacitor's AMB_5V pad on the pin's line, clear of
    # AMB_DSCLP's lane above the pins (joined straight, below)
    p10 = kp.place_point(*p.at["U1002"], *geometry(comps["U1002"].lib, comps["U1002"].mod)[1]["10"][0])
    assert p.at["U1002"][2] == 90 and comps[review4["U1002"]].pads["1"] == comps["U1002"].pads["10"] == "AMB_5V"
    p.fix(review4["U1002"], p10[0] - 1.6, p10[1] + 0.775, 270)
    p.place_near(review4["RUN"], [[("1", pad_at("C219", "MCU_RUN"))]], digital_side, radius=6.0)
    # Task 15j (hardware review 5). The comparator's 100 pF at U502's inputs (rotation 90: pins 1 to 4
    # facing the rear), PD1's left of the part, PD2's below pin 3, clear of the thresholds' ways out.
    ux, uy, urot = p.at["U502"]
    assert urot == 90
    p.fix(review4["PD1_CMP cap"], ux - 2.55, uy + 1.4, 90)
    p.fix(review4["PD2_CMP cap"], ux + 1.625, uy + 3.0, 0)
    p.place_near(review4["PG"], [[("1", pad_at(q, "P5V0_EN"))] for q in ("R108", "R107")], digital_side, radius=4.0)
    for role, k_ref, k_net, a_ref, a_net in (
            ("+12V_PH backfeed", ldo_caps(comps, "U106")[0], "+14V", ldo_caps(comps, "U106")[1], "+12V_PH"),
            ("-12V_A backfeed", ldo_caps(comps, "U108")[1], "-12V_A", ldo_caps(comps, "U108")[0], "-14V")):
        p.place_near(review4[role], [[("1", pad_at(k_ref, k_net)), ("2", pad_at(a_ref, a_net))]], corner_low, radius=12.0)
    p.place_near(review4["-12V_A clamp"], [[("2", pad_at(ldo_caps(comps, "U108")[1], "-12V_A"))]], analog_side, radius=12.0)
    missing = set(comps) - set(p.at)
    assert not missing, f"not placed: {sorted(missing)}"
    for ref, (fx, fy) in (FIDUCIALS(W, H) | MOUNTS(W, H)).items():
        p.at[ref] = (fx, fy, 0)

    # The planes and fills (design section 11; Task 15c, six layers, the PI's ruling of 2026-12-19):
    # - In1.Cu and In4.Cu, ground: AGND left of the split, GND right, 1 mm apart, meeting only at
    #   NT301; F.Cu sits on In1.Cu and B.Cu on In4.Cu.
    # - In3.Cu, power: the analog supply's own island over the analog area (+12V_A, with +5V_A, the
    #   ADC's, over the ADC's corner and its reference capacitors north of it), and +3V3 over the
    #   digital side; no digital fill crosses the split.
    # - In2.Cu: a signal layer on the digital side (beside In1.Cu's ground, and In3.Cu's supply
    #   0.175 mm away), -12V_A poured over the analog area, where no signal runs on it (board_rules).
    #   No +3V3 island under the ADC's corner any more (Task 15e, review M-2: it lay 0.175 mm under
    #   +5V_A's): the ADC's DVDD pin takes a track through the corridor.
    # - F.Cu: the switchers' local fills (switcher_fills), which reach their narrow pins with
    #   thermal-relief spokes; and an AGND guard round each TIA summing junction (TIA_GUARDS).
    agnd = [(e, e), (split - 0.5, e), (split - 0.5, H - e), (e, H - e)]
    gnd = [(split + 0.5, e), (W - e, e), (W - e, H - e), (split + 0.5, H - e)]
    corner = adc_corner(split, H, notch, ldo)
    v5a = [(notch[0], notch[1] - 8.0), (split - 0.5, notch[1] - 8.0), *corner[2:]]
    area = analog_area(split, H, notch, ldo)
    zones = [("AGND", "In1.Cu", agnd, "AGND plane In1.Cu", 0), ("GND", "In1.Cu", gnd, "GND plane In1.Cu", 0),
             ("AGND", "In4.Cu", agnd, "AGND plane In4.Cu", 0), ("GND", "In4.Cu", gnd, "GND plane In4.Cu", 0),
             ("+12V_A", "In3.Cu", area, "+12V_A fill In3.Cu", 0),
             ("+5V_A", "In3.Cu", v5a, "+5V_A fill In3.Cu", 1),
             ("+3V3", "In3.Cu", gnd, "+3V3 fill In3.Cu", 0),
             ("-12V_A", "In2.Cu", area, "-12V_A fill In2.Cu", 0),
             (None, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"), area, board_rules.ANALOG_AREA, 0)]
    # Every net crosses the split only beside the star point (XH-052; Task 15e, review I-5): the gap
    # away from it is a keep-out for every net's tracks and vias, which the router reads as such.
    for name, (y0, y1) in zip(board_rules.SPLIT_AREAS, ((e, lo), (star[1] + CORRIDOR_REAR, H - e))):
        zones.append((KEEPOUT, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"),
                      [(split - 0.5, y0), (split + 0.5, y0), (split + 0.5, y1), (split - 0.5, y1)], name, 0))
    # No analog signal over the split's gap itself, the corridor included (Task 15d: the seventh trial
    # ran JOYY_BUF_IN along it, off its AGND reference): a rule area the ANALOG class may not enter.
    zones.append((None, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"),
                  [(split - 0.5, e), (split + 0.5, e), (split + 0.5, H - e), (split - 0.5, H - e)],
                  board_rules.ANALOG_SPLIT, 0))
    # Over and under the comparator inputs' crossing, where the gap leaves no plane between the layers
    # (Task 15j; hub_plan's PDn_CMP lanes): no track on the two outer layers.
    zones.append((KEEPOUT, ("F.Cu", "B.Cu"), [(split - 0.8, lo), (split + 0.8, lo), (split + 0.8, lo + CMP_KEEP),
                                              (split - 0.8, lo + CMP_KEEP)], "CMP crossing", 0))
    # Each TIA summing junction's guard (review I-3): an AGND fill on F.Cu over In1.Cu's AGND, and a
    # rule area of the same outline that only the channel's own nets and AGND may enter.
    for ch, (x0, y0, x1, y1) in TIA_GUARDS.items():
        pts = [(tia[0] + x0, tia[1] + y0), (tia[0] + x1, tia[1] + y0), (tia[0] + x1, tia[1] + y1),
               (tia[0] + x0, tia[1] + y1)]
        zones.append(("AGND", "F.Cu", pts, f"{ch} guard F.Cu", 1))
        zones.append((None, ("F.Cu",), pts, board_rules.GUARDS[ch][0], 0))
    fills = switcher_fills(p.at)
    assert {net for net, *_ in fills} == set(board_rules.FILL_NETS["hub"]), {net for net, *_ in fills}
    zones += fills
    # Each fill's outline again as a rule area only its own net may enter (board_rules.FILL_NETS).
    zones += [(None, ("F.Cu",), pts, board_rules.fill_area(net), 0) for net, _, pts, _, _ in fills]
    # The net ties' copper between their pads is drawn, not a pad, and the router does not see it
    # (trial 3 laid a +3V3 via on NT302's): no track or via of any net over it.
    for ref in ("NT301", "NT302"):
        x, y, rot = p.at[ref]
        assert rot in (0, 180)
        zones.append((KEEPOUT, ALL_COPPER, [(x - 1.0, y - 1.0), (x + 1.0, y - 1.0), (x + 1.0, y + 1.0), (x - 1.0, y + 1.0)],
                      f"{ref} bridge", 0))
    # The unplated mounting holes' keep-out (MOUNTS): no track or via on the outer layers, and no fill.
    for ref, (mx, my) in MOUNTS(W, H).items():
        k = MOUNT_KEEP
        zones.append((KEEPOUT, ("F.Cu", "B.Cu"), [(mx - k, my - k), (mx + k, my - k), (mx + k, my + k), (mx - k, my + k)],
                      f"{ref} mount", 0))
        zones.append((NO_POUR, ("F.Cu", "B.Cu"), [(mx - k, my - k), (mx + k, my - k), (mx + k, my + k), (mx - k, my + k)],
                      f"{ref} mount no-pour", 0))
    # The case stud's room on the outer layers, CASE's alone (board_rules.CASE_STUD): an octagon whose
    # sides stand STUD_KEEP from its center.
    hx, hy, _ = p.at["H301"]
    k, t = board_rules.STUD_KEEP, board_rules.STUD_KEEP * math.tan(math.pi / 8)
    zones.append((None, ("F.Cu", "B.Cu"), [(hx + dx, hy + dy) for dx, dy in
                                           ((-t, -k), (t, -k), (k, -t), (k, t), (t, k), (-t, k), (-k, t), (-k, -t))],
                  board_rules.CASE_STUD, 0))
    # No ground under the core regulator's switching node on In1.Cu (RP2350 data sheet section 6.3.8.1
    # and its Figure 27; fanout.CORE_LX_KEEPOUT).
    zones.append((NO_POUR, ("In1.Cu",), [(mcu[0] + dx, mcu[1] + dy) for dx, dy in fanout.CORE_LX_KEEPOUT],
                  "U201 LX cut-out In1.Cu", 0))

    # The generated copper (fanout.py): the USB pair, the MCU's supply pins, then a via for every
    # surface pad on a plane's net where its plane lies under it.
    pads = fanout.board_pads(comps, p.at)
    for ref in (r for r in comps if r.startswith("NT")):  # a net tie's copper is a drawn shape
        # between its two pads: the bridge, not its pads, so each pad can still reach its own plane
        # by a via (Task 15d: the whole footprint's box closed both pads' stubs, the router laid
        # NT301's GND via in its pad 2)
        a, b = (q for q in pads if q.ref == ref)
        assert abs(a.y - b.y) < 1e-6, ref
        x0, x1 = sorted((a.x, b.x))
        x0, x1 = x0 + a.w / 2, x1 - b.w / 2
        pads.append(fanout.Pad(ref, "tie", None, (x0 + x1) / 2, a.y, x1 - x0, max(a.h, b.h), 0.0, True, 0.0))
    cu = fanout.Copper(fanout.PadField(pads))
    # The ADC's reference and regulator pins to their capacitors, and the TIA's summing junctions and
    # outputs along their parts, laid first, on F.Cu (reviews I-2, I-3).
    fanout.power_joins(cu, [(net, [(adc_x + dx, adc_y + dy) for dx, dy in pts], ADC_TRACK_W) for net, pts in ADC_TRACKS]
                       + [(net, [(tia[0] + dx, tia[1] + dy) for dx, dy in pts], TIA_TRACK_W) for net, pts in TIA_TRACKS])
    fanout.usb_pair(cu, mcu, HUB_USB, {"R_DP": r_dp, "R_DM": r_dm})
    fb = next(k for k, v in comps["U201"].pads.items() if v == "+1V1" and k == "50")
    joined = fanout.mcu_power(cu, comps["U201"].pads, mcu,
                              (int(fb), (mcu[0] + fanout.CORE_FEED[0], mcu[1] + fanout.CORE_FEED[1])))
    # the core regulator's copper whole (fanout.core_regulator), before the escapes take its pins' room
    pad = {(q.ref, q.num): (q.x, q.y) for q in pads}

    def on(ref, net):
        return pad[ref, next(k for k, v in comps[ref].pads.items() if v == net)]

    fanout.core_regulator(cu, mcu, {role: {net: on(ref, net) for net in set(comps[ref].pads.values())}
                                    for role, ref in core.items()},
                          board_rules.CLASSES["hub"]["RAIL"][0], board_rules.NECKS["hub"][("RAIL", "U201")],
                          board_rules.TRACK["hub"])
    for n, net in comps["U201"].pads.items():
        if net in ("MCU_VREG_AVDD", "MCU_VREG_LX") or (n == "47" and net == "GND"):
            joined[int(n)] = "core regulator"
    fanout.boost_pins(cu, p.at["U104"])

    def ldo_cap_joins(u, cin, cout):
        """A regulator's capacitors to its pins (LDO_CAPS): OUT and GND across to the output capacitor
        at the class's least width (0.35 mm: pin 2 stands 0.65 mm from pin 1); the input capacitor's
        ground under pin 5 to the exposed pad, at the ground class's width."""
        x, y, _ = p.at[u]
        gw = board_rules.CLASSES["hub"]["GROUND"][0]
        g = on(cin, "AGND")
        return [(comps[u].pads["1"], [pad[u, "1"], (on(cout, comps[u].pads["1"])[0], pad[u, "1"][1])], 0.35),
                ("AGND", [pad[u, "4"], (on(cout, "AGND")[0], pad[u, "4"][1])], 0.35),
                ("AGND", [(x + 0.5, y + 1.4), (x + 0.5, y + LDO_CIN_GND), (g[0], y + LDO_CIN_GND), (g[0], y + 0.5)], gw)]
    wide = board_rules.CLASSES["hub"]["POWER"][0]

    def ldo_widths(u):
        """A regulator's input bar: its pins' neck and its class's width (the lever's is an ASUPPLY's)."""
        cls = board_rules.net_class("hub", comps[u].pads["5"])
        w = board_rules.CLASSES["hub"][cls][0]
        return board_rules.NECKS["hub"].get((cls, u), w), w

    fanout.power_joins(cu, [
        ("P14_LN", [pad["L103", "1"], (pad["L103", "1"][0], pad["D102", "1"][1]), pad["D102", "1"]], wide),
        ("+14V", [(pad["U104", "23"][0], p.at["U104"][1] - 3.0), pad["D101", "1"]], wide),  # pin 23's stub on
        ("+14V", [pad["D101", "1"], (pad["D101", "1"][0], pad["C121", "1"][1]), pad["C121", "1"]], wide),
        ("P14_LP", [pad["L102", "2"], (pad["D101", "2"][0], pad["L102", "2"][1]), pad["D101", "2"]], wide),
        ("-14V", [pad["D102", "2"], (pad["C125", "1"][0], pad["D102", "2"][1]), pad["C125", "1"],
                  pad["C126", "1"]], wide),
        *(j for r in LDOS for j in fanout.ldo_inputs(pads, r, *ldo_widths(r))),
        *(j for r in LDOS for j in ldo_cap_joins(r, *ldo_caps(comps, r))),
    ])
    # The buck's pins whose fills KiCad could not join by a spoke (Task 15e's trials: VIN at pins 6 and
    # 10, SW at pin 2): each laid at the part's neck out of its pin, then at the class's width to its
    # capacitor's or the inductor's pad, as it stands (rotation 0, gen_pcb's fixed placement).
    neck = board_rules.NECKS["hub"][("POWER", "U103")]
    pgnd = pad["U103", "4"]
    sw, vin, vin10 = pad["U103", "2"], pad["U103", "6"], pad["U103", "10"]
    assert p.at["U103"][2] == 0 and pad["L101", "1"][0] < sw[0] and pad["C107", "1"][0] > vin[0] \
        and pad["C108", "1"][1] < vin10[1]
    fanout.power_joins(cu, [
        ("P5V0_SW", [sw, (sw[0] - 1.0, sw[1])], neck), ("P5V0_SW", [(sw[0] - 1.0, sw[1]), pad["L101", "1"]], wide),
        ("VBUS", [vin, (vin[0] + 0.3, vin[1] - 0.06), (vin[0] + 1.4, vin[1] - 0.06)], neck),
        ("VBUS", [(vin[0] + 1.4, vin[1] - 0.06), pad["C107", "1"]], wide),
        ("VBUS", [vin10, (vin10[0], pad["C108", "1"][1])], neck),
        ("GND", [pgnd, (pgnd[0] + 0.3, pgnd[1] + 0.06), (pad["C109", "2"][0], pgnd[1] + 0.06)], neck),
    ])
    # The lockout's hysteresis (Task 15j): PG, pin 5, boxed in by the input loop, to a via midway between
    # its neighbors' joins, the router's from there to its resistor beside EN's.
    pg = pad["U103", "5"]
    assert comps["U103"].pads["5"] == "P5V0_PG"
    vg = (pg[0] + 0.69, pg[1])
    assert cu.via_ok("P5V0_PG", *vg, *fanout.SMALL_VIA), "U103: no via for PG"
    cu.add_seg("P5V0_PG", "F.Cu", 0.2, pg, vg)
    cu.add_via("P5V0_PG", *vg, *fanout.SMALL_VIA)
    # Pins boxed in by the capacitors now at their pins (Task 15f's first trial left each open), each
    # laid on F.Cu at the Default width, or the class's, clear by fanout.REG_CLEAR:
    # - each analog regulator's NR pin (6) in under the part and up past pin 8 to its capacitor
    #   (LDO_NR_CAP, LDO_NR_IN);
    # - the buck's NR/SS pin (8) straight up to its capacitor (BUCK_NRSS_CAP), between FB's pin and
    #   PGND's via;
    # - each ideal-diode controller's anode pins, 6 and 3, joined under its body between the rows, so the
    #   bay's way from J101 to its FET does not have to go round the VCAP capacitor (N-22) at pins 1 and 3.
    tw = board_rules.TRACK["hub"]
    late = []
    for u in LDOS:
        x, y, _ = p.at[u]
        p6 = pad[u, "6"]
        nr = on(ldo_nr(comps, u), comps[u].pads["6"])
        late.append((comps[u].pads["6"], [p6, (x + LDO_NR_IN, p6[1]), (x + LDO_NR_IN, y - 1.75),
                                          (nr[0], nr[1] + 0.375)], tw))
    p8, cap = pad["U103", "8"], on("C112", "P5V0_NRSS")
    assert comps["U103"].pads["8"] == "P5V0_NRSS" and abs(cap[0] - p8[0]) < 0.45, cap
    late.append(("P5V0_NRSS", [p8, (p8[0], cap[1])], tw))
    for u in ("U101", "U102"):
        a6, a3 = pad[u, "6"], pad[u, "3"]
        assert p.at[u][2] == 90 and comps[u].pads["6"] == comps[u].pads["3"], u
        mid = (a6[1] + a3[1]) / 2
        late.append((comps[u].pads["6"], [a6, (a6[0], mid), (a3[0], mid), a3], wide))
    fanout.power_joins(cu, late, fanout.REG_CLEAR)
    # Short joins between neighbouring pads the router left open in Task 15e's trials, each an L or a
    # straight track on F.Cu at its class's width: U104's -14 V pin (15) into its fill (trials 4 to 6),
    # MCU_RUN's capacitor C219 to R203 (trials 4 and 6), NT302's CASE pad to H301 (trials 3, 4 and 7),
    # U1001's +5V0 pin to C1001 (trial 7), and MIC2's phantom sense amplifier's IN+ (pin
    # 4) to its feed's capacitor and shunt (trials 2 and 6; MIC1's, its pin on the far side, has no
    # straight way and the router has joined it in every trial).
    def join(net, pts, width):
        for a, b in zip(pts, pts[1:]):
            legs = [[a, b], [a, (a[0], b[1]), b], [a, (b[0], a[1]), b]]
            leg = next((leg for leg in legs if all(cu.seg_ok(net, "F.Cu", width, s0, s1)
                                                   for s0, s1 in zip(leg, leg[1:]) if math.dist(s0, s1) > 1e-6)), None)
            assert leg, f"{net}: no straight or L-shaped way from {a} to {b}"
            for s0, s1 in zip(leg, leg[1:]):
                if math.dist(s0, s1) > 1e-6:
                    cu.add_seg(net, "F.Cu", width, s0, s1)

    join("MCU_RUN", [pad["C219", "1"], pad["R203", "2"]], board_rules.TRACK["hub"])
    join("CASE", [pad["NT302", "2"], pad["H301", "1"]], board_rules.CLASSES["hub"]["GROUND"][0])
    # CASE's crossing of the split, from NT302's CASE pad to the digital side, where the connector
    # shells' half of CASE begins (Task 15h: the first trial, its placement moved by four more feed
    # resistors and the mounting holes, left the two halves apart; this is the way Task 15g's router
    # found, on F.Cu to a via, along In2.Cu through the star point's corridor, to a via east of it).
    gw = board_rules.CLASSES["hub"]["GROUND"][0]
    nt = pad["NT302", "2"]
    v0, v1 = (nt[0] + 0.95, star[1] + 3.4), (split + 7.1, star[1] + 3.55)
    case_path = [("F.Cu", [nt, (nt[0], v0[1]), v0]),
                 ("In2.Cu", [v0, (v0[0] + 2.05, v0[1]), (v0[0] + 4.0, star[1] + 1.45),
                             (v1[0] - 1.6, star[1] + 1.45), (v1[0], star[1] + 3.05), v1])]
    for x, y in (v0, v1):
        assert cu.via_ok("CASE", x, y, board_rules.VIA, board_rules.VIA_DRILL), f"CASE via at {(x, y)}"
        cu.add_via("CASE", x, y, board_rules.VIA, board_rules.VIA_DRILL)
    for layer, pts in case_path:
        for s0, s1 in zip(pts, pts[1:]):
            if math.dist(s0, s1) > 1e-6:
                assert cu.seg_ok("CASE", layer, gw, s0, s1), f"CASE on {layer} from {s0} to {s1}"
                cu.add_seg("CASE", layer, gw, s0, s1)
    join("+5V0", [pad["C1001", "1"], pad["U1001", "1"]], wide)
    # The comparator's inputs (PDn_CMP), from their dividers' top resistors at the corridor's north mouth
    # to U502 across the split, laid before anything else (Task 15h: +14V, routed first, had taken the
    # mouth). Task 15j (hardware review 5, I-1: CONVST lay 0.15 mm from PD1's, ADC_FRSTDATA from PD2's):
    # both on In2.Cu along the corridor's north edge, PD1's outermost, so that every other crossing keeps
    # board_rules.COUPLE_MM to the south; and over the gap, where no plane lies between the layers, a
    # keep-out over and under them (CMP_KEEP, below the zones).
    sv, sd = board_rules.SIGNAL_VIA["hub"]
    tw = board_rules.TRACK["hub"]
    r5, r7, u1, u3 = pad["R502", "2"], pad["R507", "2"], pad["U502", "1"], pad["U502", "3"]
    c1, c2 = on(review4["PD1_CMP cap"], "PD1_CMP"), on(review4["PD2_CMP cap"], "PD2_CMP")
    assert comps["U502"].pads["1"] == "PD1_CMP" and comps["U502"].pads["3"] == "PD2_CMP"
    y1, y2 = lo + CMP_LANES[0], lo + CMP_LANES[1]
    va, vb = (r5[0], r5[1] + 1.0), (u1[0] - 0.025, u1[1] + 1.262)
    wa, wb = (r7[0], r7[1] + 1.0), (u3[0] - 0.25, u3[1] + 3.35)
    for net, vias, path in (
            ("PD1_CMP", (va, vb), [("F.Cu", [r5, va]),
                                   ("In2.Cu", [va, (va[0], y1 - 0.3), (va[0] + 0.3, y1), (vb[0] - 1.6, y1),
                                               (vb[0] - 0.8, y1 - 0.8), (vb[0] - 0.8, vb[1] + 0.8), vb]),
                                   ("F.Cu", [vb, (vb[0], u1[1] + 0.062), u1]), ("F.Cu", [vb, (c1[0], vb[1])])]),
            ("PD2_CMP", (wa, wb), [("F.Cu", [r7, wa]),
                                   ("In2.Cu", [wa, (wa[0], y2 - 0.6), (wa[0] + 0.6, y2), (wb[0] - 0.8, y2),
                                               (wb[0], y2 - 0.8), wb]),
                                   ("F.Cu", [wb, (wb[0], c2[1] + 0.25), (u3[0], c2[1]), u3]), ("F.Cu", [(u3[0], c2[1]), c2])])):
        for x, y in vias:
            assert cu.via_ok(net, x, y, sv, sd), f"{net} via at {(x, y)}"
            cu.add_via(net, x, y, sv, sd)
        for layer, pts in path:
            for s0, s1 in zip(pts, pts[1:]):
                if math.dist(s0, s1) > 1e-6:
                    assert cu.seg_ok(net, layer, tw, s0, s1), f"{net} on {layer} from {s0} to {s1}"
                    cu.add_seg(net, layer, tw, s0, s1)
    # Three joins the first trial of Task 15j left open, laid here so nothing is routed through them: PD1's
    # divider's lower resistor to its hysteresis resistor; PD2's hysteresis and pull-down resistors to the
    # comparator's output, under PD1's input on In2.Cu; and the inverter's compensation, pin 18 to C120.
    e6, e9, e10 = pad["U502", "6"], pad["R509", "1"], pad["R510", "1"]
    ea, eb = (e9[0] + 0.775, e9[1] - 0.55), (e6[0] + 0.625, e6[1] - 1.5)
    k4, k3 = pad["R504", "2"], pad["R503", "1"]
    n18, n1 = pad["U104", "18"], pad["C120", "1"]
    for net, vias, path in (
            ("PD1_CMP", (), [("F.Cu", [k4, k3])]),
            ("EDGE2_GATE", (ea, eb), [("F.Cu", [e10, (e9[0], e10[1] - 0.6), e9]), ("F.Cu", [e9, (ea[0] - 0.3, e9[1]), ea]),
                                      ("In2.Cu", [ea, (ea[0], eb[1] + 2.05), (ea[0] - 2.05, eb[1]), eb]),
                                      ("F.Cu", [eb, (e6[0], eb[1] + 0.625), e6])]),
            ("P14_CN", (), [("F.Cu", [n18, (n18[0] + 3.75, n18[1] - 3.75), (n1[0] - 1.725, n18[1] - 3.75), n1])])):
        for x, y in vias:
            assert cu.via_ok(net, x, y, sv, sd), f"{net} via at {(x, y)}"
            cu.add_via(net, x, y, sv, sd)
        for layer, pts in path:
            for s0, s1 in zip(pts, pts[1:]):
                assert cu.seg_ok(net, layer, tw, s0, s1), f"{net} on {layer} from {s0} to {s1}"
                cu.add_seg(net, layer, tw, s0, s1)
    # MIC2's phantom sense output's divider (R716 to R726) and filter capacitor (C719), side by side
    # and stacked (Task 15g's trials left one or the other join open three times in four)
    assert comps["C719"].pads["1"] == comps["R726"].pads["1"] == comps["R716"].pads["2"] == "MIC2_PH_I"
    join("MIC2_PH_I", [pad["R726", "1"], pad["C719", "1"], pad["R716", "2"]], board_rules.TRACK["hub"])
    asupply = board_rules.CLASSES["hub"]["ASUPPLY"][0]
    for net, ina, cap, shunt in (("MIC2_PH", "U703", "C717", "R713"),):
        ends = [pad[ref, next(k for k, v in comps[ref].pads.items() if v == net)] for ref in (ina, cap, shunt)]
        join(net, ends, asupply)
    # The -12V_A regulator's feedback divider (R120 to R121): Task 15f's second trial left it open.
    assert comps["R120"].pads["2"] == comps["R121"].pads["1"] == "P12VN_FB"
    join("P12VN_FB", [pad["R120", "2"], pad["R121", "1"]], board_rules.TRACK["hub"])
    # The ambient cable's clock line (AMB_DSCLP) from its ESD part's pin (D1002 pin 1) to the buffer's
    # pin 7 (U1002): from the pad's lower end down at 45 degrees under D1001, along above the buffer's
    # pins and straight into pin 7 (Task 15f's fourth trial left it open; its second routed it so).
    d, u7 = pad["D1002", "1"], pad["U1002", "7"]
    assert comps["D1002"].pads["1"] == comps["U1002"].pads["7"] == "AMB_DSCLP" and u7[0] > d[0] + 3.0
    d0, y1 = (d[0], d[1] + 0.45), u7[1] - 1.25
    fanout.power_joins(cu, [("AMB_DSCLP", [d, d0, (d0[0] + y1 - d0[1], y1), (u7[0], y1), u7], board_rules.TRACK["hub"])])
    join("AMB_5V", [pad["U1002", "10"], pad[review4["U1002"], "1"]], board_rules.CLASSES["hub"]["RAIL"][0])
    # Each ideal-diode controller's second anode pin (3, beside VOUT's pin 4) out toward the bays'
    # connector J101, so VBUS cannot wrap round it (Task 15e's trials 4 and 5 boxed U102's in).
    for ref, bay in (("U101", "BAY_A"), ("U102", "BAY_B")):
        p3 = pad[ref, "3"]
        assert p.at[ref][2] == 90 and comps[ref].pads["3"] == bay and pad["J101", "1"][0] > p3[0] + 3.0
        fanout.power_joins(cu, [(bay, [p3, (p3[0] + 1.6, p3[1])], wide)])
    # The TPS65131's own supply at pin 4 (P14_VIN), between its GND pins and the +5V0 fill at its INN
    # pins, to pins 8 and 10's bar (fanout.boost_pins) by a via each and B.Cu under the part (Task
    # 15e's trials 2 to 4: with C115 at the INN pins, review I-7, the router found no way round).
    def clear_of_fills(net, x, y, r):
        return all(net == fnet or not _inside(np.array(pts), x, y, r + board_rules.CLEARANCE)
                   for fnet, _, pts, _, _ in fills)

    dia, drill = fanout.SMALL_VIA
    v4, bar = pad["U104", "4"], (pad["U104", "8"][0] + 0.5, pad["U104", "8"][1] + 0.8875)
    vin_net, vin_w = "P14_VIN", board_rules.NECKS["hub"][("POWER", "U104")]
    found = None
    for ax, ay in sorted(((v4[0] - dx, v4[1] - dy) for dx in np.arange(0.6, 1.6, 0.05) for dy in np.arange(0.0, 0.8, 0.05)),
                         key=lambda q: math.dist(q, v4)):
        if not (cu.via_ok(vin_net, ax, ay, dia, drill) and clear_of_fills(vin_net, ax, ay, dia / 2)
                and cu.seg_ok(vin_net, "F.Cu", vin_w, v4, (v4[0] - 0.4, v4[1]))
                and cu.seg_ok(vin_net, "F.Cu", vin_w, (v4[0] - 0.4, v4[1]), (ax, ay))):
            continue
        for by in np.arange(bar[1] + 0.55, bar[1] + 1.5, 0.05):
            b = (bar[0], by)
            legs = [[(ax, ay), b], [(ax, ay), (ax, by), b], [(ax, ay), (b[0], ay), b]]
            if not (cu.via_ok(vin_net, *b, dia, drill) and clear_of_fills(vin_net, *b, dia / 2)
                    and cu.seg_ok(vin_net, "F.Cu", vin_w, bar, b)):
                continue
            leg = next((leg for leg in legs if all(cu.seg_ok(vin_net, "B.Cu", vin_w, s0, s1)
                                                   for s0, s1 in zip(leg, leg[1:]) if math.dist(s0, s1) > 1e-6)), None)
            if leg:
                found = (ax, ay), b, leg
                break
        if found:
            break
    assert found, "U104: pin 4 finds no via to pins 8 and 10"
    (ax, ay), b, leg = found
    for s0, s1 in ((v4, (v4[0] - 0.4, v4[1])), ((v4[0] - 0.4, v4[1]), (ax, ay)), (bar, b)):
        cu.add_seg(vin_net, "F.Cu", vin_w, s0, s1)
    for s0, s1 in zip(leg, leg[1:]):
        if math.dist(s0, s1) > 1e-6:
            cu.add_seg(vin_net, "B.Cu", vin_w, s0, s1)
    cu.add_via(vin_net, ax, ay, dia, drill)
    cu.add_via(vin_net, *b, dia, drill)
    # Its reference (pin 17, P14_VREF) to R112 by a via each end and B.Cu: on F.Cu, C118 and the
    # -14V trunk stand between (Task 15e's ninth and eleventh trials left it open). C117 the router's.
    # Its via a little above the pin's line, so the feedback pin below it (16, FBN) has a way out
    # between it and pin 15's via (Task 15f's first trial left 0.125 mm there, and FBN open).
    v17, r112 = pad["U104", "17"], pad["R112", "1"]
    assert comps["U104"].pads["17"] == comps["R112"].pads["1"] == "P14_VREF"
    tw = board_rules.TRACK["hub"]
    found = None
    for a in sorted(((v17[0] + dx, v17[1] + dy) for dx in np.arange(1.0, 1.6, 0.05) for dy in np.arange(-0.6, -0.29, 0.05)),
                    key=lambda q: math.dist(q, v17)):
        stub_a = [v17, (v17[0] + 0.4, v17[1]), a]
        if not (cu.via_ok("P14_VREF", *a, dia, drill) and clear_of_fills("P14_VREF", *a, dia / 2)
                and all(cu.seg_ok("P14_VREF", "F.Cu", tw, s0, s1) for s0, s1 in zip(stub_a, stub_a[1:]))):
            continue
        for b in sorted(((r112[0] + dx, r112[1] + dy) for dx in np.arange(-1.2, 1.21, 0.05) for dy in np.arange(-1.2, 1.21, 0.05)
                         if math.hypot(dx, dy) >= 0.9), key=lambda q: math.dist(q, r112)):
            if not (cu.via_ok("P14_VREF", *b, dia, drill) and clear_of_fills("P14_VREF", *b, dia / 2)
                    and cu.seg_ok("P14_VREF", "F.Cu", tw, b, r112)):
                continue
            legs = [[a, b], [a, (a[0], b[1]), b], [a, (b[0], a[1]), b]]
            leg = next((leg for leg in legs if all(cu.seg_ok("P14_VREF", "B.Cu", tw, s0, s1)
                                                   for s0, s1 in zip(leg, leg[1:]) if math.dist(s0, s1) > 1e-6)), None)
            if leg:
                found = stub_a, b, leg
                break
        if found:
            break
    assert found, "U104: pin 17 finds no via to R112"
    stub_a, b, leg = found
    for s0, s1 in [*zip(stub_a, stub_a[1:]), (b, r112)]:
        if math.dist(s0, s1) > 1e-6:
            cu.add_seg("P14_VREF", "F.Cu", tw, s0, s1)
    for s0, s1 in zip(leg, leg[1:]):
        if math.dist(s0, s1) > 1e-6:
            cu.add_seg("P14_VREF", "B.Cu", tw, s0, s1)
    cu.add_via("P14_VREF", *stub_a[-1], dia, drill)
    cu.add_via("P14_VREF", *b, dia, drill)
    # FBN's way out: off pin 16, a step up and on past the vias, the router's from there.
    f16 = pad["U104", "16"]
    assert comps["U104"].pads["16"] == "P14_FBN"
    fanout.power_joins(cu, [("P14_FBN", [f16, (f16[0] + 0.55, f16[1]), (f16[0] + 0.8, f16[1] - 0.25),
                                         (f16[0] + 1.6, f16[1] - 0.25)], tw)], fanout.REG_CLEAR)
    # Task 15f (review 2, N-6): the inverter's input and output capacitors' grounds joined on F.Cu,
    # C115's to C125's to C126's, so its switching loop closes on the top layer.
    gw = board_rules.CLASSES["hub"]["GROUND"][0]
    g115, g125, g126 = pad["C115", "2"], pad["C125", "2"], pad["C126", "2"]
    assert {comps[r].pads["2"] for r in ("C115", "C125", "C126")} == {"GND"}
    join("GND", [g115, (g115[0], g125[1]), g125, g126], gw)
    # U104's -14V pin (15), a sense pin, to the -14V fill under C125 and C126 by a via each end and
    # B.Cu: the LN fill stands between them on F.Cu.
    p15 = pad["U104", "15"]
    assert comps["U104"].pads["15"] == "-14V"
    neck = board_rules.NECKS["hub"][("POWER", "U104")]
    ux, uy = p.at["U104"][:2]
    found = None
    for a in sorted(((p15[0] + dx, p15[1] + dy) for dx in np.arange(0.9, 1.6, 0.05) for dy in np.arange(-0.6, 0.01, 0.05)),
                    key=lambda q: math.dist(q, p15)):
        stub_a = [p15, (p15[0] + 0.75, p15[1]), a]
        if not (cu.via_ok("-14V", *a, dia, drill) and clear_of_fills("-14V", *a, dia / 2)
                and all(cu.seg_ok("-14V", "F.Cu", w_, s0, s1) for s0, s1, w_ in zip(stub_a, stub_a[1:], (neck, wide)))):
            continue
        for b in sorted(((ux + dx, uy + dy) for dx in np.arange(4.55, 6.45, 0.05) for dy in np.arange(5.6, 7.3, 0.05)),
                        key=lambda q: math.dist(q, a)):
            if not cu.via_ok("-14V", *b, dia, drill):
                continue
            legs = [[a, (a[0], b[1]), b], [a, b], [a, (b[0], a[1]), b]]
            leg = next((leg for leg in legs if all(cu.seg_ok("-14V", "B.Cu", wide, s0, s1)
                                                   for s0, s1 in zip(leg, leg[1:]) if math.dist(s0, s1) > 1e-6)), None)
            if leg:
                found = stub_a, b, leg
                break
        if found:
            break
    assert found, "U104: pin 15 finds no via to the -14V fill"
    stub_a, b, leg = found
    for s0, s1, w_ in zip(stub_a, stub_a[1:], (neck, wide)):
        cu.add_seg("-14V", "F.Cu", w_, s0, s1)
    for s0, s1 in zip(leg, leg[1:]):
        if math.dist(s0, s1) > 1e-6:
            cu.add_seg("-14V", "B.Cu", wide, s0, s1)
    cu.add_via("-14V", *stub_a[-1], dia, drill)
    cu.add_via("-14V", *b, dia, drill)
    # The RP2354A's escapes (Task 15d): a net that leaves the MCU's own sheet leaves the top layer by a
    # via of the fan-out, one that stays on it keeps the top layer (fanout.mcu_escapes).
    mcu_sheet = comps["U201"].sheetfile
    leaves = {net for net in comps["U201"].pads.values()
              if any(net in c.pads.values() and c.sheetfile != mcu_sheet for r, c in comps.items() if r != "U201")}
    # and one whose other end does not lie ahead of its pin's side (within 45 degrees of straight out)
    # leaves it too: a top-layer track to it would have to cross that side's escapes (Task 15d's third
    # trial: USB_PRESENT, from the RP2354A's left side to R210 above it, was left open).
    def ahead(pin, net):
        q0 = next(q for q in pads if q.ref == "U201" and q.num == pin)
        ux, uy = fanout.pad_axis(q0, mcu[:2])
        return all((q.x - q0.x) * ux + (q.y - q0.y) * uy >= abs((q.x - q0.x) * uy - (q.y - q0.y) * ux)
                   for q in pads if q.net == net and q.ref != "U201")
    leaves |= {net for pin, net in comps["U201"].pads.items() if pin.isdigit() and net not in leaves
               and net not in PLANES and not net.startswith("unconnected-") and not ahead(pin, net)}
    escaped = fanout.mcu_escapes(cu, comps["U201"].pads, mcu, leaves, joined, frozenset({"CONVST", "ADC_SCLK"}))
    for ref, net in (("R213", "CONVST"), ("R214", "ADC_SCLK")):
        end = min((e for n, _, _, a, b in cu.segs if n == net for e in (a, b)), key=lambda e: e[1])
        assert abs(end[0] - pad[ref, "1"][0]) < 0.2, (ref, end)
        join(net, [end, pad[ref, "1"]], board_rules.TRACK["hub"])
    # The RP2354A's +1V1 decoupler below its bottom row (C213) to In2.Cu's ring under the part by a via
    # beside its pad and a straight run on In2.Cu (Task 15f's second trial: the fan-out vias below the
    # part left the router no way in). The nearest via that clears the fan-out, its run straight up to
    # the ring's lower side, or straight to that side's left corner (since the booth pass three more
    # pins leave by the bottom row, and no straight way up is left between their vias).
    c213 = pad["C213", "1"]
    assert comps["C213"].pads["1"] == "+1V1" and comps["C213"].sheetfile == comps["U201"].sheetfile
    rail = board_rules.CLASSES["hub"]["RAIL"][0]
    rx0, rx1, ry = mcu[0] - fanout.MCU_RING, mcu[0] + fanout.MCU_RING, mcu[1] + fanout.MCU_RING
    sv = fanout.SMALL_VIA
    def fcu_legs(v):
        legs = [[v, c213], [v, (c213[0], v[1]), c213], [v, (v[0], c213[1]), c213]]
        return next((leg for leg in legs if all(cu.seg_ok("+1V1", "F.Cu", rail, s0, s1)
                                                for s0, s1 in zip(leg, leg[1:]) if math.dist(s0, s1) > 1e-6)), None)

    def ring_end(x, y):
        ends = [(x, ry)] if rx0 <= x <= rx1 else []
        return next((r for r in [*ends, (rx0, ry)] if cu.seg_ok("+1V1", "In2.Cu", rail, r, (x, y))), None)

    v13 = next(((x, y) for x, y in sorted(((c213[0] + dx, c213[1] + dy) for dx in np.arange(-2.0, 2.01, 0.05)
                                           for dy in np.arange(-2.0, -0.49, 0.05)), key=lambda q: math.dist(q, c213))
                if cu.via_ok("+1V1", x, y, *sv) and ring_end(x, y) and fcu_legs((x, y))), None)
    assert v13, "C213: no via to the +1V1 ring"
    leg13 = fcu_legs(v13)
    cu.add_via("+1V1", *v13, *sv)
    cu.add_seg("+1V1", "In2.Cu", rail, ring_end(*v13), v13)
    for s0, s1 in zip(leg13, leg13[1:]):
        if math.dist(s0, s1) > 1e-6:
            cu.add_seg("+1V1", "F.Cu", rail, s0, s1)
    # The crystal's nets laid whole on F.Cu (review M-5; Task 15e's seventh trial ran MCU_XIN through
    # two vias): XIN from its pin's escape (fanout.mcu_escapes) to the crystal's pad 1 and C217, XOUT's
    # to R202, R202 to the crystal's pad 3 and C218.
    def lane_end(net):
        q = on("U201", net)
        return max((e for n, layer, _, a, b in cu.segs if n == net and layer == "F.Cu" for e in (a, b)),
                   key=lambda e: math.dist(e, q))

    for net, pts in (("MCU_XIN", [lane_end("MCU_XIN"), on("Y201", "MCU_XIN"), on("C217", "MCU_XIN")]),
                     ("MCU_XOUT", [lane_end("MCU_XOUT"), on("R202", "MCU_XOUT")]),
                     ("MCU_XTAL", [on("R202", "MCU_XTAL"), on("Y201", "MCU_XTAL"), on("C218", "MCU_XTAL")])):
        join(net, pts, board_rules.TRACK["hub"])
    fine = {"U201", "U301"}
    fanout.signal_rays(cu, [q for q in pads if q.ref == "U301" and q.net not in PLANES], p.at["U301"][:2])
    # the ADC's bus (its nets the MCU shares) to vias of its own, as the MCU's (fanout.bus_escapes)
    bus = set(comps["U201"].pads.values()) - PLANES
    fanout.bus_escapes(cu, [q for q in pads if q.ref == "U301" and q.net in bus], p.at["U301"][:2])
    # the booth's comparators' signal pins, each to a via under the body (fanout.body_escapes)
    for ref in ("U901", "U903"):
        fanout.body_escapes(cu, [q for q in pads if q.ref == ref and q.net not in PLANES | {"+5V_A"}], p.at[ref][:2])
    # the booth header's signal pins too: trial 4's router ringed pin 7 with the header's own GND
    fanout.signal_rays(cu, [q for q in pads if q.ref == "J901" and q.net not in PLANES], p.at["J901"][:2], 1.6)
    planes = {"AGND": [agnd], "GND": [gnd], "+3V3": [gnd], "+12V_A": [area], "+5V_A": [v5a], "-12V_A": [area]}
    area_np = np.array(area)

    def region_ok(net, x, y, dia):
        r = dia / 2 + 0.5
        if not (e + r <= x <= W - e - r and e + r <= y <= H - e - r):
            return False
        digital = net in ("GND", "+3V3")
        if digital and _inside(area_np, x, y, r):
            return False
        if abs(x - split) < 0.5 + dia / 2 + 0.15:  # the split's gap (and the rule areas over it)
            return False
        # nor in another net's switcher fill, a rule area only its own net may enter (Task 15f: the
        # TPS65131's new stage put a ground via of pins 2 and 3 in the LP fill)
        if any(fnet != net and _inside(np.array(pts), x, y, dia / 2 + board_rules.CLEARANCE) for fnet, _, pts, _, _ in fills):
            return False
        return True

    # a fill a higher-priority one on its layer covers: +12V_A's via under +5V_A's fill stood in a ring
    # of +12V_A of its own (Task 15e's eighth trial, C802's)
    under = {"+12V_A": [v5a]}

    def where_for(net):
        polys = [np.array(q) for q in planes[net]]
        over = [np.array(q) for q in under.get(net, [])]
        return lambda x, y: (any(_inside(q, x, y, 0.8, whole=True) for q in polys)
                             and not any(_inside(q, x, y, 0.8) for q in over))

    done = {}
    for q in sorted(pads, key=lambda q: (q.ref not in fine, _refkey(q.ref), q.num)):
        if not q.smd or q.net not in planes or q.ref == "U201" and q.num in ("61",):
            continue
        if (q.ref, q.num) in done:
            continue
        if q.ref == "U201" and (joined.get(int(q.num), "").startswith("via inside") or int(q.num) in escaped):
            continue  # joined inside the ring, or by the fan-out
        done[(q.ref, q.num)] = fanout.plane_via(cu, q, q.net, where_for(q.net), q.ref in fine,
                                                p.at[q.ref][:2], region_ok)
        if not done[(q.ref, q.num)] and q.ref == "U301":
            # the ADC has no pad under its body: a supply pin whose neighbours' vias fill its way out
            # takes its via inside its pin ring (trial 7's 0.15 mm +3V3 track at pin 34)
            done[(q.ref, q.num)] = fanout.plane_via(cu, q, q.net, where_for(q.net), True, p.at[q.ref][:2],
                                                    region_ok, inward=True)
        if not done[(q.ref, q.num)] and q.ref == "U201":
            done[(q.ref, q.num)] = fanout.plane_via(cu, q, q.net, where_for(q.net), True, p.at[q.ref][:2],
                                                    region_ok, corner=True)
    # I2C_SDA's fan-out via, in the outer row between I2C_SCL's and +3V3's and with C201 beyond them,
    # led out on B.Cu past C201's vias (Task 15e's trials 3 to 5 left it boxed, the lane between those
    # vias taken by I2C_SCL and TICK_RX).
    sda = next((x, y) for net, x, y, _, _ in cu.vias if net == "I2C_SDA" and math.dist((x, y), mcu[:2]) < 7.0)
    out = (0.0, -1.0)  # the top row faces -y at the RP2354A's rotation (270)
    assert mcu[2] == 270 and sda[1] < mcu[1] - 4.0, sda
    for lx in np.arange(0.0, 0.45, 0.05):
        for sgn in (-1, 1):
            leg = [sda, (sda[0] + sgn * lx, sda[1] - 0.3), (sda[0] + sgn * lx, sda[1] - 2.6)]
            if all(cu.seg_ok("I2C_SDA", "B.Cu", 0.15, a, b) for a, b in zip(leg, leg[1:])):
                break
        else:
            continue
        break
    else:
        raise AssertionError(f"U201: no B.Cu lane out from I2C_SDA's via at {sda}")
    for a, b in zip(leg, leg[1:]):
        cu.add_seg("I2C_SDA", "B.Cu", 0.15, a, b)
    # The expansion header's second analog ground contact, pin 12: from a via of its own to the ground planes beside
    # NT302, through the corridor, apart from pin 10's track (the router's), so neither one's break opens both.
    assert comps["J601"].pads["10"] == comps["J601"].pads["12"] == "AGND"
    own = (149.2, 73.1)
    assert cu.via_ok("AGND", *own, board_rules.VIA, board_rules.VIA_DRILL)
    cu.add_via("AGND", *own, board_rules.VIA, board_rules.VIA_DRILL)
    leg = [own, (149.7, 72.6), (153.6, 72.6), pad["J601", "12"]]
    for a, b in zip(leg, leg[1:]):
        assert cu.seg_ok("AGND", "B.Cu", 0.4, a, b), (a, b)
        cu.add_seg("AGND", "B.Cu", 0.4, a, b)
    # each of the booth header's signal pins its own straight way out, laid before the router runs (the
    # RP2354A's too in Task 15c's trial 5 left 11 of its connections open: its fan-out is the router's)
    boxed = fanout.escapes(cu, [q for q in pads if q.ref == "J901"])
    assert not boxed, f"no escape for {boxed}"
    cu.rays = []
    stack = six_layer_stackup(HUB_STACKUP, mask=0.01, finish="ENIG")
    return p.at, W, H, 6, stack, zones, cu


PLANES = {"AGND", "GND", "+3V3", "+12V_A", "+5V_A", "-12V_A"}



def _inside(poly: np.ndarray, x: float, y: float, r: float, whole: bool = False) -> bool:
    """Whether a circle of radius r at (x, y) touches `poly` (or, with `whole`, lies inside it)."""
    a = _RING
    px = np.concatenate([[x], x + r * np.cos(a)])[:, None]
    py = np.concatenate([[y], y + r * np.sin(a)])[:, None]
    x1, y1 = poly[None, :, 0], poly[None, :, 1]
    x2, y2 = np.roll(x1, -1, 1), np.roll(y1, -1, 1)
    cross = (y1 > py) != (y2 > py)
    dy = np.where(y2 == y1, 1.0, y2 - y1)
    hits = (cross & (px < x1 + (py - y1) * (x2 - x1) / dy)).sum(1) % 2 == 1
    return bool(hits.all()) if whole else bool(hits.any())


_RING = np.linspace(0, 2 * math.pi, 12, endpoint=False)


def _disc(x, y, r, n=24):
    """A polygon round (x, y) whose every side is at least r away."""
    k = r / math.cos(math.pi / n)
    return [(round(x + k * math.cos(2 * math.pi * (i + 0.5) / n), 4), round(y + k * math.sin(2 * math.pi * (i + 0.5) / n), 4)) for i in range(n)]


def _bare_holes(p, holes: dict, keep: float) -> list:
    """Mounting holes, and round each a rule area with no track, via or fill on either layer: the cable's ground
    floats, and a screw or standoff on the booth's metal must not ground it."""
    zones = []
    for ref, (x, y) in holes.items():
        p.block((x - keep, y - keep, x + keep, y + keep))
        for kind in (KEEPOUT, NO_POUR):
            zones.append((kind, ("F.Cu", "B.Cu"), _disc(x, y, keep + 0.02), f"{ref} {'tracks' if kind == KEEPOUT else 'pour'}", 0))
    return zones


def _no_via(x0, y0, x1, y1, name: str) -> tuple:
    """A rule area keeping every via's copper out of the box: silkscreen stands there."""
    x0, y0, x1, y1 = x0 - VIA_R, y0 - VIA_R, x1 + VIA_R, y1 + VIA_R
    return (NO_VIA, ("F.Cu", "B.Cu"), [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], name, 0)


# The ambient board (revision B, 34 x 50 mm): the cable at the front edge, the light sensor alone at the far end, the
# leads out of the two long edges between them. A GH footprint's tabs reach 2.7 mm past its origin toward the
# mating face, an SH's 2.775, so 3.25 and 3.3 mm from the edge keep them board_rules.EDGE inside it.
AMB_HOLES = {"H1": (3.75, 3.75), "H2": (30.25, 3.75), "H3": (3.75, 46.25), "H4": (30.25, 46.25)}
AMB_HOLE_KEEP = 3.6
VIA_R = board_rules.VIA / 2
AMB_FID = {"FID1": (8.6, 47.5), "FID2": (25.4, 47.5), "FID3": (5.0, 9.6)}


def amb_plan(comps):
    W, H = 34.0, 50.0
    p = Placer(comps, W, H, margin=0.4, margins={"U104": 0.9, "U105": 1.2})
    holes = _bare_holes(p, AMB_HOLES, AMB_HOLE_KEEP)
    for x, y in AMB_FID.values():
        p.block((x - FIDUCIAL_KEEP, y - FIDUCIAL_KEEP, x + FIDUCIAL_KEEP, y + FIDUCIAL_KEEP))
    for text, x, y, size in (NAME_LINE["amb"], *SILK["amb"]):
        w, h = size * len(text) / 2, size / 2 + 0.2
        p.block((x - w, y - h, x + w, y + h))
        holes.append(_no_via(x - w, y - h, x + w, y + h, f"text {text}"))
    p.fix("J101", W / 2 - 3.56, 8.0, 0)   # RJ45 in the middle of the front edge (y = 0), opening out
    p.fix("U103", W / 2, H - 4.0, 0)  # OPT4001, the board's far end, facing up
    p.fix("J102", 3.25, 25.0, 270)    # the air sensor's lead, out to the left
    p.fix("J105", 3.3, 35.5, 270)     # the spare bus's
    p.fix("J103", W - 3.25, 21.2, 90)  # the door's, out to the right
    p.fix("J104", W - 3.25, 31.8, 90)  # the spare switch's

    def pin(ref, num):
        return kp.place_point(*p.at[ref], *geometry(comps[ref].lib, comps[ref].mod)[1][num][0])

    def pad(ref, net):
        return pin(ref, next(n for n, m in comps[ref].pads.items() if m == net))

    def part(value, *nets):
        found = [r for r, c in comps.items() if c.value == value and set(nets) <= set(c.pads.values()) and r not in p.at]
        return min(found, key=_refkey)

    def own_caps(rows):
        """Each supply pin's own capacitor at it, before anything else takes the place."""
        for cap, u, net, where in rows:
            assert set(comps[cap].pads.values()) == {net, "GND"}, cap
            num = next(n for n, m in comps[cap].pads.items() if m == net)
            p.relax(u, 0.15, -1)
            p.place_near(cap, [[(num, pad(u, net))]], where, radius=4.0)
            p.relax(u, 0.15, 1)

    room = (1.0, 16.5, W - 1.0, H - 1.0)
    p.fix("U101", 17.0, 22.5, 90)     # the buffer, its cable side toward the cable
    p.fix("U105", 13.5, 30.3, 0)      # the climate's converter toward the air sensor, the door's toward the door
    p.fix("U104", 23.0, 30.3, 180)
    p.fix("C107", 16.7, 30.05, 0)     # their 100 nF between them, each straight across from its supply pin
    p.fix("C106", 19.9, 30.55, 180)
    p.fix("U102", 29.8, 11.4, 90)     # the regulator and its 1 uF pair beside the cable's connector, off the sensors
    p.fix("C103", 29.65, 14.45, 0)
    p.fix("C104", 29.65, 8.35, 0)
    p.fix("D105", 25.2, 21.2, 180)    # the two switches' clamps at their connectors
    p.fix("D106", 25.2, 33.4, 180)
    own_caps((("C101", "U101", "+3V3", room), ("C102", "U101", "SENS_5V", room)))
    left, right = (6.5, 16.5, 15.5, 25.0), (18.5, 16.5, 27.5, 27.0)  # the two pairs' ends, either side of the buffer
    for where, refs in ((left, ("D102", "R105", "R104", "R106")), (right, ("D101", "R102", "R101", "R103"))):
        for ref in refs:
            p.place_free({ref: where})
    for j, value, nets in (("J102", "ESD2CAN24", ("AIR_RH", "AIR_T")), ("J102", "ESD2CAN24", ("AIR_VDD",)),
                           ("J105", "USBLC6-2SC6", ("BUS_SDA", "BUS_SCL"))):
        ref = part(value, *nets)
        p.place_near(ref, [[(n, pad(j, m)) for n, m in comps[ref].pads.items() if m in nets]], room)
    own_caps((("C105", "U103", "+3V3", room),))
    # The rest by circuit, each in its own ground, or where there is room. The order in each row, the margins and the
    # converters' height are one of a few dozen tried: the first the router finished whole.
    air, door, spare = (6.5, 24.5, 19.5, 39.0), (22.0, 23.0, 33.5, 32.0), (19.0, 30.5, W - 0.5, 41.0)
    bus, low = (0.5, 33.0, 15.0, 42.5), (10.0, 32.0, 24.0, H - 1.0)
    for where, refs in ((air, ("C108", "R112", "R111", "C109", "C110", "R113", "R115", "R114", "R110")),
                        (door, ("C111", "R117", "R116")), (spare, ("R118", "R119", "C112")),
                        (bus, ("C113", "R121", "R122", "R120")), (low, ("R107", "R108", "R109"))):
        for ref in refs:
            p.place_free({ref: where if p._best(ref, where) else room})
    assert not set(comps) - set(p.at)
    p.at.update({r: (x, y, 0) for r, (x, y) in {**AMB_HOLES, **AMB_FID}.items()})
    e = board_rules.EDGE
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - e), (e, H - e)], "GND B.Cu", 0), *holes]
    # Each converter's supply pin to its capacitor, drawn here: the router, coming last to a pin between two others,
    # found no way in.
    copper = fanout.Copper(fanout.PadField([]))
    for u, cap in (("U104", "C106"), ("U105", "C107")):
        copper.segs.append(("+3V3", "F.Cu", board_rules.CLASSES["amb"]["RAIL"][0], pin(u, "8"), pad(cap, "+3V3")))
    # The regulator's and the buffer's enables to their supply pins, under each part's own body.
    for u, net, y in (("U102", "SENS_5V", p.at["U102"][1]), ("U101", "+3V3", p.at["U101"][1] + 0.9)):
        (x1, y1), (x3, y3) = pin(u, "1"), pin(u, "3")
        for a, b in (((x1, y1), (x1, y)), ((x1, y), (x3, y)), ((x3, y), (x3, y3))):
            copper.segs.append((net, "F.Cu", board_rules.CLASSES["amb"]["RAIL"][0], a, b))
    return p.at, W, H, 2, "", zones, copper


# The air sensor's board, 12 x 26 mm: its lead at one end, the sensor alone at the other with no copper about it but
# its own thin tracks (SNAS758A section 8.4.1), two M2 holes between.
AIR_HOLES = {"H1": (2.6, 12.0), "H2": (9.4, 12.0)}
AIR_HOLE_KEEP = 2.45


def air_plan(comps):
    W, H = 12.0, 26.0
    p = Placer(comps, W, H, margin=0.4)
    p.fix("J101", W / 2, 3.25, 180)
    p.fix("U101", W / 2, H - 3.0, 0)
    p.fix("C101", 9.2, H - 2.7, 90)
    holes = _bare_holes(p, AIR_HOLES, AIR_HOLE_KEEP)
    holes += [_no_via(x - s * len(t) / 2, y - s / 2 - 0.2, x + s * len(t) / 2, y + s / 2 + 0.2, f"text {t}")
              for t, x, y, s in (NAME_LINE["air"], *SILK["air"])]
    p.at.update({r: (x, y, 0) for r, (x, y) in AIR_HOLES.items()})
    e = board_rules.EDGE
    zones = [("GND", "B.Cu", [(e, e), (W - e, e), (W - e, H - 8.5), (e, H - 8.5)], "GND B.Cu", 0), *holes]
    # Every track is drawn here, thin and with no crossing: three lines between the holes, and each ground its own via off
    # the sensor. The router finds nothing left to do.
    copper = fanout.Copper(fanout.PadField([]))
    for net, layer, pts in (
            ("AIR_T", "F.Cu", [(4.125, 5.1), (4.125, 8.1), (5.5, 9.475), (5.5, 14.4), (3.6, 16.3), (3.6, 23.75), (4.85, 23.75)]),
            ("AIR_RH", "F.Cu", [(6.625, 5.1), (6.625, 8.0), (6.0, 8.625), (6.0, 14.6), (4.2, 16.4), (4.2, 22.25), (4.85, 22.25)]),
            ("AIR_VDD", "F.Cu", [(7.875, 5.1), (7.875, 8.0), (6.5, 9.375), (6.5, 14.4), (8.1, 16.0), (8.1, 23.75), (7.15, 23.75)]),
            ("AIR_VDD", "F.Cu", [(7.15, 23.75), (7.15, 23.25)]), ("AIR_VDD", "F.Cu", [(8.1, 23.75), (8.45, 24.1), (9.2, 24.075)]),
            ("GND", "F.Cu", [(5.375, 5.1), (5.375, 6.9)]),
            ("GND", "F.Cu", [(4.85, 22.75), (6.0, 22.75)]), ("GND", "F.Cu", [(4.85, 23.25), (6.0, 23.25)]),
            ("GND", "F.Cu", [(7.15, 22.75), (6.0, 22.75)]), ("GND", "F.Cu", [(7.15, 22.25), (6.65, 22.75)]),
            ("GND", "F.Cu", [(6.0, 23.0), (6.0, 19.95)]), ("GND", "B.Cu", [(6.0, 19.95), (6.0, 17.0)]),
            ("GND", "F.Cu", [(9.2, 22.525), (9.2, 21.1)]), ("GND", "B.Cu", [(9.2, 21.1), (9.2, 17.0)])):
        copper.segs += [(net, layer, 0.2, a, b) for a, b in zip(pts, pts[1:])]
    copper.vias += [("GND", x, y, board_rules.VIA, board_rules.VIA_DRILL) for x, y in ((5.375, 6.9), (6.0, 19.95), (9.2, 21.1))]
    return p.at, W, H, 2, "", zones, copper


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


PLANS = {"hub": hub_plan, "amb": amb_plan, "air": air_plan, "standin": standin_plan}


def placement(board: str):
    """(parts, places, width, height, copper layers, stack-up, zones, generated copper or None)."""
    comps = read_netlist(board)
    at, W, H, layers, stack, zones, *copper = PLANS[board](comps)
    return comps, at, W, H, layers, stack, zones, (copper[0] if copper else None)


def build(board: str) -> str:
    comps, at, W, H, layers, stack, zones, copper = placement(board)
    return write_board(board, comps, at, W, H, layers, stack, zones, copper)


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
