"""Place the three boards (the plan's Task 15): the hub, the ambient light sensor's board and the
stand-in's adapter. Every part comes from the schematic's own netlist (kicad-cli exports it), each pad
on the net the schematic gives it, so the board cannot disagree with the schematic about a net.

    python3 hardware/gen/gen_pcb.py hub --out PLACED.kicad_pcb     # one board, placed (route_pcb.py routes it)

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
import fanout  # noqa: E402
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


def write_board(name: str, comps: dict[str, Comp], at: dict, width: float, height: float, layers: int,
                stackup: str, zones: list[tuple[str, str, list, str]], copper=None) -> str:
    kp.seed_uuids(f"wl-xhub/{name}")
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
        elif net == KEEPOUT:  # a keep-out for every net's tracks and vias; the planes still pour
            b.keepout_poly(pts, zname, layers=layer, tracks=False, vias=False, pour=True)
        else:
            b.zones_text.append(zone(net, b.net_code(net), layer, pts, zname, priority,
                                     *ZONE_FILL.get(name, (0.2, 0.25))))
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


# The hub's build (Task 15c): PCBWay's first six-layer stack-up, 1.6 mm, outer copper 1 oz (0.5 oz
# base plated up), inner 1 oz, for an inner-layer residual copper ratio of 70 % (four of the inner
# layers here are planes and fills), as its page lists it ("Multi-layer laminated structure",
# https://www.pcbway.com/multi-layer-laminated-structure.html, 6 Layers, entry 1, read 2026-12-20):
# L1 0.0175 mm plated to 1 oz; PP 2116 RC58% DK 4.45, 0.1195 mm after lamination; L2 1 oz; core
# DK 4.6, 0.43 mm (0.5 with its copper); L3 1 oz; PP 7628 RC46% DK 4.74, 0.175 mm after lamination;
# L4 1 oz; core DK 4.6, 0.43 mm; L5 1 oz; PP 2116 RC58% DK 4.45, 0.1195 mm; L6 0.0175 mm plated to
# 1 oz. "Thickness after lamination: 1.45mm ... Finished PCB Thickness: 1.55mm, tolerance: +-10%."
# Copper is written at its finished 0.035 mm.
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
    return [(net, "F.Cu", pts, f"{net} fill F.Cu {i}", 2 + i) for i, (net, pts) in enumerate(f)]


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


KEEPOUT = "<keep-out>"
ALL_COPPER = ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu")
GROUNDS = ("GND", "AGND")
LDOS = ("U105", "U106", "U107", "U108")
# The room an IC keeps from its own decoupling capacitors: SATELLITE_GAP courtyard to courtyard, and on
# the two fine-pitch parts enough for their pins' ways out and their plane vias (fanout.py).
SATELLITE_GAP = 0.5
# The link's receptacles stand their pins 3 mm inside their courtyards: their capacitors may touch
# the courtyard, or they would stand 4.5 mm from the supply pin (Task 15d, XH-050).
SATELLITE_MARGIN = {"U201": 1.6, "U301": 1.2, "U401": 0.0, "U402": 0.0}
SUPPLY_CLASSES = ("POWER", "RAIL", "ASUPPLY")
HUB_USB = fanout.UsbPlan(pitch=0.4, width=board_rules.CLASSES["hub"]["USB"][0], x_res=197.6, x_turn=206.0,
                         y_esd=102.0, y_j202=HUB_H - 3.68 - 0.2)
CORRIDOR = 6.0  # the ADC's digital lines cross the split within this of the star point (XH-052)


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
    for ref, (x, y, rot) in front.items():
        p.fix(ref, x, y, rot)
    xs = {r: front[r][0] for r in front}
    # The planes split just right of the booth header (Task 15b): its lever input (pin 2) and that
    # input's AGND (pin 3) lie at its right end, the digital pins to their left, so the header stands
    # wholly over AGND and only its slow digital lines (button, presence, 5 V) cross to GND.
    j901 = placed_box(geometry(comps["J901"].lib, comps["J901"].mod)[0], *front["J901"])
    split = round(j901[2] + 0.5, 2)
    mic_r = (xs["J702"] + xs["J801"]) / 2 - 1.0
    e = board_rules.EDGE

    # The ADC at the analog half's right edge, inputs (pins 49-63) to the left, its digital pins
    # (9-15 on its rear face, 24-25 on its right) toward the star point; the star point on the split
    # beside them, the case bond and stud behind it.
    adc_x, adc_y = split - 11.0, 62.0
    p.fix("U301", adc_x, adc_y, 90)
    star = (split, adc_y + 3.0)
    p.fix("NT301", *star, 0)
    p.fix("NT302", split - 3.0, adc_y + 9.5, 0)
    p.fix("H301", split - 9.0, adc_y + 17.0, 0)
    # The MCU turned so its ADC pins (1-15) face the front and the star point, its USB pins (51, 52)
    # face right, toward the pair's run down to the receptacle on the rear edge (fanout.usb_pair).
    mcu = (190.0, 70.0, 270)
    p.fix("U201", *mcu)
    usb = fanout.usb_parts(mcu, HUB_USB)
    r_dp = next(r for r, c in comps.items() if r.startswith("R") and set(c.pads.values()) == {"MCU_USB_DP", "USB_DP"})
    r_dm = next(r for r, c in comps.items() if r.startswith("R") and set(c.pads.values()) == {"MCU_USB_DM", "USB_DM"})
    assert comps[r_dp].pads["1"] == "MCU_USB_DP" and comps[r_dm].pads["1"] == "MCU_USB_DM"
    p.fix(r_dp, *usb["R_DP"])
    p.fix(r_dm, *usb["R_DM"])
    p.fix("U202", *usb["U202"])
    p.fix("J202", *usb["J202"])
    # keep the pair's run free of parts: along it right of the MCU, then down to U202
    yc = mcu[1] + 0.6
    p.block((mcu[0] + 4.2, yc - 1.6, HUB_USB.x_turn + 1.4, yc + 1.6))
    p.block((HUB_USB.x_turn - 1.6, yc, HUB_USB.x_turn + 1.6, HUB_USB.y_esd))
    p.fix("J101", W - 12.0, H - 6.0, 0)           # the NP-F bays' one connector, rear edge
    p.fix("SW601", 192.0, H - 4.0, 0)             # the status LED's switch, rear edge
    p.fix("D601", 182.0, H - 2.5, 0)              # the status LED, rear edge only
    p.fix("J601", split + 2.5, H - 15.5, 0)       # expansion header (2x6, pins run +y), digital side, rear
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
    # The analog LDOs behind the star point, on the digital side (their grounds are GND): only the
    # pre-regulated +-14 V reaches them, and their outputs cross the split to the analog fills a
    # short way off. Inputs (pins 5-8) face right, outputs (pin 1) face the split.
    ldo_x = split + 12.0
    p.fix("U105", ldo_x, 84.0, 0)                 # +12V_A
    p.fix("U108", ldo_x, 92.0, 0)                 # -12V_A
    p.fix("U107", ldo_x, 100.0, 0)                # +5V_A
    p.fix("U106", ldo_x + 13.0, 88.0, 0)          # +12V_PH, toward the phantom sense
    # The photodiodes' edge comparators (sheet edges) sit on the digital side; each TIA output reaches
    # one through a 14.7k resistor, which stands across the split (pin 1, PDn_TIA, over AGND; pin 2,
    # PDn_CMP, over GND), so the analog trace never crosses the gap and nothing routes over it.
    p.fix("R502", split, 42.0, 0)
    p.fix("R507", split, 45.0, 0)

    def rect(x0, y0, x1, y1):
        return (x0, y0, x1, y1)

    analog_side = rect(0, 0, split - 1.0, H)
    digital_side = rect(split + 1.0, 0, W, H)
    side = lambda ref: analog_side if comps[ref].sheetfile in ("mics.kicad_sch", "analog.kicad_sch", "adc.kicad_sch") \
        and not set(comps[ref].pads.values()) & {"GND"} else digital_side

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
    put(ldo_parts, rect(split + 7, 78, 203, H - 8))
    put(["C145", "C146", "C147"], rect(W - 32, 66, W - 18, 80))  # U109's (TPS7A2033) own capacitors
    put(phantom_sense, rect(194, 76, 203.5, H - 8))
    put(["U705"], rect(mic_r - 8, 50, mic_r + 20, 80))
    put(mic1, rect(0, 21, mid, H))
    put(mic2, rect(mid, 21, mic_r, H))
    put(sheet(7), rect(0, 21, mic_r, H))
    put(sheet(8) + ["D903"], rect(mic_r, 16, split - 1, 52))
    put(sheet(3), rect(mic_r + 10, 46, split - 1, H - 1))
    put(sheet(9), rect(split + 1, 17, split + 22, 52))
    put(sheet(10), rect(split + 1, 17, 186, 52))  # none over AGND
    put(sheet(4), rect(183, 13, 212, 32))
    put(sheet(5), rect(split + 1, 26, W - 1, 60))
    put(sheet(2), rect(174, 54, 210, 90))
    put(sheet(6), rect(split + 8, H - 16, 202, H))
    put(sheet(1), rect(208, 58, W, H))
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
        cap = next(r for r in sorted(comps, key=_refkey) if r.startswith("C") and r not in p.at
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
    # The RP2354A's core regulator's inductor at its switching pin, VREG_LX (pin 48), before the
    # decoupling takes the room there (Task 15d: from 9.5 mm away the router could not reach it at the
    # rail's width; the switching node wants the short loop anyway).
    lx = next(r for r, c in comps.items() if r.startswith("L") and "MCU_VREG_LX" in c.pads.values())
    lx_pin = next(k for k, v in comps["U201"].pads.items() if v == "MCU_VREG_LX")
    regions.pop(lx, None)
    p.relax("U201", SATELLITE_MARGIN["U201"], -1)
    p.place_near(lx, [[(k, _pin_target(comps, p.at, "U201", lx_pin, out=2.0))
                       for k, v in comps[lx].pads.items() if v == "MCU_VREG_LX"]], digital_side, radius=6.0)
    p.relax("U201", SATELLITE_MARGIN["U201"], +1)
    # Decoupling at its pins (XH-050): each capacitor at its IC's pin, by its own sheet's rule above.
    for ref, pad, ic, pin, net in _smallest_first(comps, _decouplers(comps, p.at)):
        reg = analog_side if "AGND" in comps[ref].pads.values() and comps[ic].sheetfile != "power.kicad_sch" else digital_side
        if ic == "U301":
            reg = rect(split - 22, 46, split - 1.0, H)
        regions.pop(ref, None)
        others = [n for n in _supply_sites(comps[ic], net) if n != pin]
        p.relax(ic, SATELLITE_MARGIN.get(ic, SATELLITE_GAP), -1)
        p.place_near(ref, [[(pad, _pin_target(comps, p.at, ic, n))] for n in [pin, *others]], reg, radius=7.0)
        p.relax(ic, SATELLITE_MARGIN.get(ic, SATELLITE_GAP), +1)
    p.place_free({r: v for r, v in regions.items() if r not in p.at})
    missing = set(comps) - set(p.at)
    assert not missing, f"not placed: {sorted(missing)}"

    # The planes and fills (design section 11; Task 15c, six layers, the PI's ruling of 2026-12-19):
    # - In1.Cu and In4.Cu, ground: AGND left of the split, GND right, 1 mm apart, meeting only at
    #   NT301; F.Cu sits on In1.Cu and B.Cu on In4.Cu.
    # - In3.Cu, power: the analog supply's own island over the analog area (+12V_A, with +5V_A, the
    #   ADC's, over the ADC's corner), and +3V3 over the digital side; no digital fill crosses the
    #   split.
    # - In2.Cu: a signal layer on the digital side (beside In1.Cu's ground, and In3.Cu's supply
    #   0.175 mm away), -12V_A poured over the analog area, where no signal runs on it (board_rules).
    # - F.Cu: the switchers' local fills (switcher_fills), which reach their narrow pins with
    #   thermal-relief spokes.
    agnd = [(e, e), (split - 0.5, e), (split - 0.5, H - e), (e, H - e)]
    gnd = [(split + 0.5, e), (W - e, e), (W - e, H - e), (split + 0.5, H - e)]
    adc = placed_box(geometry(comps["U301"].lib, comps["U301"].mod)[0], *p.at["U301"])
    notch = (adc[0] - 1.0, adc[1] - 1.0)  # the ADC's corner: the ADC, its supplies, the star point
    adc_corner = [(notch[0], notch[1]), (split - 0.5, notch[1]), (split - 0.5, H - e), (notch[0], H - e)]
    area = analog_area(comps, p.at, split, H, notch)
    zones = [("AGND", "In1.Cu", agnd, "AGND plane In1.Cu", 0), ("GND", "In1.Cu", gnd, "GND plane In1.Cu", 0),
             ("AGND", "In4.Cu", agnd, "AGND plane In4.Cu", 0), ("GND", "In4.Cu", gnd, "GND plane In4.Cu", 0),
             ("+12V_A", "In3.Cu", area, "+12V_A fill In3.Cu", 0),
             ("+5V_A", "In3.Cu", adc_corner, "+5V_A fill In3.Cu", 1),
             ("+3V3", "In3.Cu", gnd, "+3V3 fill In3.Cu", 0),
             ("-12V_A", "In2.Cu", area, "-12V_A fill In2.Cu", 0),
             # the ADC's digital supply under its corner, beside its DVDD pins (over AGND, decoupled
             # to AGND there); joined to the digital side's +3V3 through the star point's corridor
             ("+3V3", "In2.Cu", adc_corner, "+3V3 fill In2.Cu", 0),
             (None, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"), area, board_rules.ANALOG_AREA, 0)]
    # The ADC's digital lines cross the split only beside the star point (XH-052): the split's strip
    # away from it is a rule area they may not enter (board_rules.py).
    lo, hi = star[1] - CORRIDOR, star[1] + CORRIDOR
    for name, (y0, y1) in zip(board_rules.SPLIT_AREAS, ((e, lo), (hi, H - e))):
        zones.append((None, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"),
                      [(split - 1.5, y0), (split + 1.5, y0), (split + 1.5, y1), (split - 1.5, y1)], name, 0))
    # No analog signal over the split's gap itself, the corridor included (Task 15d: the seventh trial
    # ran JOYY_BUF_IN along it, off its AGND reference): a rule area the ANALOG class may not enter,
    # as wide as the gap, so the photodiodes' resistors across it (R502, R507) are still reached.
    zones.append((None, ("F.Cu", "In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu", "B.Cu"),
                  [(split - 0.5, e), (split + 0.5, e), (split + 0.5, H - e), (split - 0.5, H - e)],
                  board_rules.ANALOG_SPLIT, 0))
    zones += switcher_fills(p.at)
    # The net ties' copper between their pads is drawn, not a pad, and the router does not see it
    # (trial 3 laid a +3V3 via on NT302's): no track or via of any net over it.
    for ref in ("NT301", "NT302"):
        x, y, rot = p.at[ref]
        assert rot == 0
        zones.append((KEEPOUT, ALL_COPPER, [(x - 1.0, y - 1.0), (x + 1.0, y - 1.0), (x + 1.0, y + 1.0), (x - 1.0, y + 1.0)],
                      f"{ref} bridge", 0))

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
    fanout.usb_pair(cu, mcu, HUB_USB, {"R_DP": r_dp, "R_DM": r_dm})
    joined = fanout.mcu_power(cu, comps["U201"].pads, mcu)
    fanout.boost_pins(cu, p.at["U104"])
    pad = {(q.ref, q.num): (q.x, q.y) for q in pads}
    wide = board_rules.CLASSES["hub"]["POWER"][0]
    fanout.power_joins(cu, [
        ("P14_LN", [pad["L103", "1"], pad["D102", "1"]], wide),      # the inverter's inductor to its diode
        ("-14V", [pad["D102", "2"], pad["R113", "2"]], wide),        # the diode's anode to the divider
        ("+14V", [(pad["U104", "23"][0], p.at["U104"][1] - 3.0), pad["D101", "1"]], wide),  # pin 23's stub on
        *(j for r in LDOS for j in fanout.ldo_inputs(pads, r, board_rules.NECKS["hub"][("POWER", r)], wide)),
    ])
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
    escaped = fanout.mcu_escapes(cu, comps["U201"].pads, mcu, leaves, joined)
    lx_pad = next(k for k, v in comps[lx].pads.items() if v == "MCU_VREG_LX")
    fanout.vreg_lx(cu, mcu, pad["U201", lx_pin], pad["U201", str(int(lx_pin) - 1)], pad[lx, lx_pad],
                   board_rules.CLASSES["hub"]["RAIL"][0], board_rules.NECKS["hub"][("RAIL", "U201")])
    fine = {"U201", "U301"}
    fanout.signal_rays(cu, [q for q in pads if q.ref == "U301" and q.net not in PLANES], p.at["U301"][:2])
    # the ADC's bus (its nets the MCU shares) to vias of its own, as the MCU's (fanout.bus_escapes)
    bus = set(comps["U201"].pads.values()) - PLANES
    fanout.bus_escapes(cu, [q for q in pads if q.ref == "U301" and q.net in bus], p.at["U301"][:2])
    # the booth header's signal pins too: trial 4's router ringed pin 7 with the header's own GND
    fanout.signal_rays(cu, [q for q in pads if q.ref == "J901" and q.net not in PLANES], p.at["J901"][:2], 1.6)
    planes = {"AGND": [agnd], "GND": [gnd], "+3V3": [gnd, adc_corner], "+12V_A": [area], "+5V_A": [adc_corner],
              "-12V_A": [area]}
    area_np = np.array(area)

    def region_ok(net, x, y, dia):
        r = dia / 2 + 0.5
        if not (e + r <= x <= W - e - r and e + r <= y <= H - e - r):
            return False
        digital = net in ("GND", "+3V3")
        if digital and _inside(area_np, x, y, r):
            return False
        if abs(x - split) < 1.5 + dia / 2 + 0.05:  # the split, and the corridor's rule areas beside it
            return False
        return True

    def where_for(net):
        polys = [np.array(q) for q in planes[net]]
        return lambda x, y: any(_inside(q, x, y, 0.8, whole=True) for q in polys)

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
