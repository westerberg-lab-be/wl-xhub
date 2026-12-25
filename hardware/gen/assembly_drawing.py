#!/usr/bin/env python3
"""The boards' assembly drawings for PCBWay (XH-080): every fitted part's place, designator and polarity.

    python3 hardware/gen/assembly_drawing.py [--check]

Reads hardware/hub/hub.kicad_pcb and writes hardware/hub/fab/hub-assembly.pdf, A3: a first page with the
whole board, the notes and the list of parts that have a direction, then six pages at 3.5:1. Each part
is its body from F.Fab with its designator inside it, so no two texts can meet; pin 1 (a diode's or an
LED's cathode, an electrolytic's +) is the filled pad; the bipolar electrolytics are marked BP. The ambient
board and the air sensor's (SMALL) get one sheet each, hardware/<board>/fab/<board>-assembly.pdf. A plain
PDF written here, with no date in it, so the same board gives the same bytes.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "spice"))

from netlist import parse_sexpr  # noqa: E402




@dataclass(frozen=True)
class Small:
    title: str
    scale: float
    notes: tuple


SMALL = {
    "amb": Small("wl-xmultitap ambient board", 4.6, (
        "Every part is on the top side, seen from above.",
        "Filled pad: pin 1.",
        "A crossed body in gray is not fitted: R121 and R122 stay empty.",
        "U103 (OPT4001) looks up through its clear package: no coating,",
        "label or flux residue on it.",
        "J101 to J105 are five different sockets: seat each flat, its",
        "mouth to the board's edge.",
        "H1 to H4: 3.2 mm holes for M3 screws.")),
    "air": Small("wl-xmultitap air sensor board", 8.0, (
        "Every part is on the top side, seen from above.",
        "Filled pad: pin 1.",
        "U101 (HDC3120) has an open humidity sensor in its top:",
        "nozzle of 0.915 to 1.875 mm inside diameter only.",
        "No-clean flux only. No board wash, no ultrasonic cleaning,",
        "no coating, no solvent near it, nothing over its opening.",
        "Leave the opening uncovered and unpainted.",
        "H1, H2: 2.2 mm holes for M2 screws.")),
}
NOTES_X = 250.0  # a small board's sheet: the notes' left edge, mm


def board_path(name: str) -> Path:
    return HERE.parent / name / f"{name}.kicad_pcb"


def out_path(name: str) -> Path:
    return HERE.parent / name / "fab" / f"{name}-assembly.pdf"


BOARD, OUT = board_path("hub"), out_path("hub")
PT = 72 / 25.4
PAGE = (420.0, 297.0)  # A3 landscape, mm
INK, GRAY, HAIR, ACCENT = ("0.086 0.125 0.180", "0.333 0.376 0.435", "0.533 0.580 0.651", "0.788 0.094 0.482")
SCALE, TILES, SPILL = 3.5, (3, 2), 8.0  # the detail pages: scale, columns and rows, mm drawn past a tile
OVERVIEW = 1.45
LABEL_MAX = 2.0  # mm on the board, a designator's height at the most
NOTHING_FITTED = re.compile(r"^(TP|NT|FID|H)\d")
# Helvetica's advance widths (Adobe's AFM, per 1000 em) for what designators and the notes use.
WIDTHS = {**dict.fromkeys("0123456789", 556), **dict.fromkeys("BEKPSVXY", 667), **dict.fromkeys("CDHNRUw", 722),
          "A": 667, "F": 611, "L": 556, "T": 611, "Z": 611, "J": 500, "M": 833, "W": 944, "G": 778, "O": 778,
          "Q": 778, "I": 278, " ": 278, ".": 278, ",": 278, ":": 278, "-": 333, "(": 333, ")": 333, "/": 278,
          "+": 584, "i": 222, "l": 222, "j": 222, "f": 278, "t": 278, "r": 333, "m": 833, "s": 500, "c": 500,
          "k": 500, "v": 500, "x": 500, "y": 500, "z": 500, "w": 722}
CAP = 0.718  # a capital's height, of the font size


def width(text: str, size: float) -> float:
    return sum(WIDTHS.get(ch, 556) for ch in text) / 1000 * size


@dataclass
class Part:
    ref: str
    value: str
    lib: str
    lines: list = field(default_factory=list)  # board mm
    circles: list = field(default_factory=list)
    box: tuple = ()
    pin1: tuple | None = None  # the marked pad's box
    dnp: bool = False
    label: tuple = ()  # (box of the text on the board, vertical?)

    @property
    def bipolar(self) -> bool:
        return self.ref.startswith("C") and ("WCAP-ASNP" in self.lib or "C_Radial" in self.lib.replace("CP_Radial", ""))

    @property
    def mark(self) -> str | None:
        """What the filled pad is, for a part with a direction."""
        if self.ref[0] == "D":
            return "cathode" if self.two_pin else "pin 1"
        if self.ref[0] == "C":
            return "+" if "CP_" in self.lib else None
        return "pin 1" if self.ref[0] in "UQJ" or self.ref.startswith("SW") else None

    two_pin: bool = False


def kids(node, tag):
    return [k for k in node[1:] if isinstance(k, list) and k and k[0] == tag]


def kid(node, tag):
    return next(iter(kids(node, tag)), None)


def _xy(node, tag):
    k = kid(node, tag)
    return float(k[1]), float(k[2])


def parts(name: str = "hub") -> tuple[list[Part], tuple, list]:
    """Every fitted part, the board's outline, and the mounting holes (x, y, diameter)."""
    tree = parse_sexpr(board_path(name).read_text())
    out, holes = [], []
    for fp in kids(tree, "footprint"):
        at = [float(v) for v in kid(fp, "at")[1:]]
        rot = math.radians(at[2] if len(at) > 2 else 0.0)
        c, s = math.cos(rot), math.sin(rot)

        def turn(p):
            return at[0] + p[0] * c + p[1] * s, at[1] - p[0] * s + p[1] * c

        props = {p[1]: p[2] for p in kids(fp, "property")}
        ref = props["Reference"]
        if ref.startswith("H"):
            holes.append((at[0], at[1], 3.2 if name != "air" else 2.2))
        if NOTHING_FITTED.match(ref):
            continue
        part = Part(ref, props.get("Value", ""), fp[1], dnp="dnp" in (kid(fp, "attr") or []))
        pads = kids(fp, "pad")
        part.two_pin = len({p[1] for p in pads if p[1]}) == 2
        for g in fp[1:]:
            if not (isinstance(g, list) and g and g[0].startswith("fp_") and kid(g, "layer")
                    and kid(g, "layer")[1] == "F.Fab"):
                continue
            if g[0] == "fp_line":
                part.lines.append([_xy(g, "start"), _xy(g, "end")])
            elif g[0] == "fp_rect":
                (x0, y0), (x1, y1) = _xy(g, "start"), _xy(g, "end")
                part.lines.append([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)])
            elif g[0] == "fp_poly":
                pts = [(float(p[1]), float(p[2])) for p in kids(kid(g, "pts"), "xy")]
                part.lines.append(pts + pts[:1])
            elif g[0] == "fp_arc":
                part.lines.append([_xy(g, "start"), _xy(g, "mid"), _xy(g, "end")])
            elif g[0] == "fp_circle":
                (x, y), (ex, ey) = _xy(g, "center"), _xy(g, "end")
                part.circles.append((x, y, math.hypot(ex - x, ey - y)))
        pts = [p for line in part.lines for p in line]
        pts += [(x + dx * r, y + dy * r) for x, y, r in part.circles for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
        assert pts, f"{ref}: no body on F.Fab"
        lo = (min(p[0] for p in pts), min(p[1] for p in pts))
        hi = (max(p[0] for p in pts), max(p[1] for p in pts))
        if part.two_pin and not part.circles or ref[0] == "D":  # a plain body, without its symbol
            part.lines = [[lo, (hi[0], lo[1]), hi, (lo[0], hi[1]), lo]]
            part.circles = []
        part.circles = [q for q in part.circles if q[2] > 1.0]  # not a drawing's own pin-1 dot
        if part.two_pin and ref[0] == "C" and part.circles:  # a can: its circle alone
            part.lines = [line for line in part.lines if len(line) > 2 or math.dist(*line) > 2.0]
        part.lines = [[turn(p) for p in line] for line in part.lines]
        part.circles = [(*turn(q[:2]), q[2]) for q in part.circles]
        a, b = turn(lo), turn(hi)
        part.box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        first = next((p for p in pads if p[1] in ("1", "A1")), None)
        if part.mark:
            assert first is not None, f"{ref}: has a direction and no pad 1"
            x, y = turn(_xy(first, "at"))
            w, h = _xy(first, "size")
            turned = float(kid(first, "at")[3]) if len(kid(first, "at")) > 3 else 0.0
            if round(turned / 90) % 2:
                w, h = h, w
            part.pin1 = (x - w / 2, y - h / 2, x + w / 2, y + h / 2)
        part.label = _label(part)
        out.append(part)
    edge = next(g for g in kids(tree, "gr_rect") if kid(g, "layer")[1] == "Edge.Cuts")
    return sorted(out, key=lambda p: p.ref), (*_xy(edge, "start"), *_xy(edge, "end")), sorted(holes)


def text_of(part: Part) -> str:
    return part.ref + (" BP" if part.bipolar else "")


def _crosses(box, a, b) -> bool:
    """Whether the segment a to b enters `box` (Liang and Barsky's clip)."""
    t0, t1 = 0.0, 1.0
    for p0, d, lo, hi in ((a[0], b[0] - a[0], box[0], box[2]), (a[1], b[1] - a[1], box[1], box[3])):
        if abs(d) < 1e-9:
            if not lo < p0 < hi:
                return False
            continue
        u, v = sorted(((lo - p0) / d, (hi - p0) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return t0 < t1


def _clear(part: Part, box) -> bool:
    """Whether `box` lies in the body, off its marked pad and every line of its drawing."""
    x0, y0, x1, y1 = part.box
    if box[0] < x0 or box[1] < y0 or box[2] > x1 or box[3] > y1:
        return False
    if part.pin1 and box[0] < part.pin1[2] and box[2] > part.pin1[0] and box[1] < part.pin1[3] and box[3] > part.pin1[1]:
        return False
    rings = [[(x + r * math.cos(k * math.pi / 12), y + r * math.sin(k * math.pi / 12)) for k in range(25)]
             for x, y, r in part.circles]
    return not any(_crosses(box, p, q) for line in part.lines + rings for p, q in zip(line, line[1:]))


def _label(part: Part) -> tuple:
    """The largest place for the designator inside the body, off its marked pad and its drawing's
    lines, the nearest to the body's middle: (x, y of its middle, font size in board mm, vertical)."""
    x0, y0, x1, y1 = part.box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    steps = [(x0 + (x1 - x0) * i / 24, y0 + (y1 - y0) * j / 24) for i in range(1, 24) for j in range(1, 24)]
    steps.sort(key=lambda p: (round(math.hypot(p[0] - cx, p[1] - cy), 6), p))
    size = LABEL_MAX / CAP
    while size > 0.2:
        w, h = width(text_of(part), size) / 2 + 0.1 * size, CAP * size / 2 + 0.1 * size
        for x, y in steps:
            for vertical in (False, True) if x1 - x0 >= y1 - y0 else (True, False):
                hx, hy = (h, w) if vertical else (w, h)
                if _clear(part, (x - hx, y - hy, x + hx, y + hy)):
                    return x, y, size, vertical
        size *= 0.93
    raise AssertionError(f"{part.ref}: no room for its designator")


def label_box(part: Part) -> tuple:
    x, y, size, vertical = part.label
    w, h = width(text_of(part), size) / 2, CAP * size / 2
    return (x - h, y - w, x + h, y + w) if vertical else (x - w, y - h, x + w, y + h)


class Page:
    def __init__(self):
        self.ops: list[str] = []

    def text(self, x, y, s, size=9.0, color=INK, bold=False, vertical=False):
        """`s` from (x, y), mm from the page's top left, `size` in points."""
        t = s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
        m = "0 1 -1 0" if vertical else "1 0 0 1"
        self.ops.append(f"BT {color} rg /F{2 if bold else 1} {size:.3f} Tf {m} {x * PT:.3f} {(PAGE[1] - y) * PT:.3f} Tm ({t}) Tj ET")

    def path(self, pts, w=0.2, color=INK):
        p = [f"{x * PT:.3f} {(PAGE[1] - y) * PT:.3f}" for x, y in pts]
        self.ops.append(f"{color} RG {w * PT:.3f} w {p[0]} m " + " ".join(f"{q} l" for q in p[1:]) + " S")

    def fill(self, box, color):
        x0, y0, x1, y1 = box
        self.ops.append(f"{color} rg {x0 * PT:.3f} {(PAGE[1] - y1) * PT:.3f} {(x1 - x0) * PT:.3f} {(y1 - y0) * PT:.3f} re f")

    def circle(self, x, y, r, w=0.2, color=INK):
        self.path([(x + r * math.cos(k * math.pi / 24), y + r * math.sin(k * math.pi / 24)) for k in range(49)], w, color)


def draw(page: Page, items, outline, holes, origin, at, k, labeled, clip):
    """The board's part `clip` (board mm) at scale k, its corner `origin` at the page's `at`."""
    def m(p):
        return at[0] + (p[0] - origin[0]) * k, at[1] + (p[1] - origin[1]) * k

    (cx0, cy0), (cx1, cy1) = m(clip[:2]), m(clip[2:])
    page.ops.append(f"q {cx0 * PT:.3f} {(PAGE[1] - cy1) * PT:.3f} {(cx1 - cx0) * PT:.3f} {(cy1 - cy0) * PT:.3f} re W n")
    x0, y0, x1, y1 = outline
    page.path([m(p) for p in ((x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0))], 0.35)
    for x, y, d in holes:
        page.circle(*m((x, y)), d / 2 * k, 0.15, HAIR)
    for part in items:
        b = part.box
        if b[0] > clip[2] or b[2] < clip[0] or b[1] > clip[3] or b[3] < clip[1]:
            continue
        mine = part.ref in labeled
        color = INK if mine and not part.dnp else HAIR
        if part.dnp:
            page.path([m(b[:2]), m(b[2:])], 0.13, HAIR)
            page.path([m((b[0], b[3])), m((b[2], b[1]))], 0.13, HAIR)
        if part.pin1 and mine:
            page.fill((*m(part.pin1[:2]), *m(part.pin1[2:])), ACCENT)
        for line in part.lines:
            page.path([m(p) for p in line], 0.13, color)
        for x, y, r in part.circles:
            page.circle(*m((x, y)), r * k, 0.13, color)
        if mine:
            lb = label_box(part)
            page.fill((*m(lb[:2]), *m(lb[2:])), "1 1 1")
            x, y, size, vertical = part.label
            tx, ty = m((x, y))
            w, h = width(text_of(part), size) / 2 * k, CAP * size / 2 * k
            page.text(*((tx + h, ty + w) if vertical else (tx - w, ty + h)), text_of(part), size * k * PT,
                      GRAY if part.dnp else INK, vertical=vertical)
    page.ops.append("Q")


NOTES = (
    "Every part is on the top side. The drawing is seen from above.",
    "Filled pad: a diode's or an LED's cathode, an electrolytic capacitor's +, pin 1 of every other part.",
    "BP: a bipolar electrolytic capacitor. It has no polarity; fit it either way round.",
    "A crossed body in gray is not fitted (listed below). Test pads, net ties, fiducials and mounting holes carry no part and no designator here.",
    "The connectors along the top edge pass the front panel: seat each flat on the board and square to the edge.",
)


def pages(items, outline, holes) -> tuple[list[Page], list[dict[str, tuple]]]:
    """The pages, and for each the designators lettered on it with their boxes on the page, mm."""
    x0, y0, x1, y1 = outline
    tw, th = (x1 - x0) / TILES[0], (y1 - y0) / TILES[1]
    out, lettered = [], []
    first = Page()
    first.text(18, 18, "wl-xmultitap main board: assembly drawing", 17, bold=True)
    first.text(18, 25, "Drawn from hardware/hub/hub.kicad_pcb by hardware/gen/assembly_drawing.py. "
               f"Board {x1 - x0:g} x {y1 - y0:g} mm. Every designator is on sheets 2 to {1 + TILES[0] * TILES[1]}, divided at the ticks.", 9, GRAY)
    at = ((PAGE[0] - (x1 - x0) * OVERVIEW) / 2, 38.0)
    ends = (at[0], at[0] + (x1 - x0) * OVERVIEW, at[1] + (y1 - y0) * OVERVIEW)
    for i in range(1, TILES[0]):  # ticks where the detail sheets divide, off the board
        x = at[0] + i * tw * OVERVIEW
        first.path([(x, ends[2] + 1), (x, ends[2] + 5)], 0.25, GRAY)
    for x, way in ((ends[0], -1), (ends[1], 1)):
        first.path([(x + way, at[1] + th * OVERVIEW), (x + 5 * way, at[1] + th * OVERVIEW)], 0.25, GRAY)
    draw(first, items, outline, holes, (x0, y0), at, OVERVIEW, {p.ref for p in items if p.label[2] * OVERVIEW * PT >= 6.0},
         (x0 - 9, y0 - 9 / OVERVIEW, x1 + 9, y1 + 3))
    for part in items:  # the marked pads of the parts too small to letter here
        if part.pin1 and part.label[2] * OVERVIEW * PT < 6.0:
            a = [(v - o) * OVERVIEW + s for v, o, s in zip(part.pin1, (x0, y0) * 2, at * 2)]
            first.fill(a, ACCENT)
    y = at[1] + (y1 - y0) * OVERVIEW + 11
    for n, line in enumerate(NOTES, 1):
        first.text(18, y, f"{n}.  {line}", 8.5)
        y += 5
    y += 3
    groups = [("Cathode at the filled pad", [p for p in items if p.mark == "cathode"]),
              ("+ at the filled pad", [p for p in items if p.mark == "+"]),
              ("Bipolar, no polarity", [p for p in items if p.bipolar]),
              ("Not fitted", [p for p in items if p.dnp])]
    for title, group in groups:
        first.text(18, y, title, 8.5, bold=True)
        first.text(66, y, ", ".join(p.ref for p in group) or "none", 8.5)
        y += 5
    assert y < PAGE[1] - 8, "the first sheet's notes run off it"
    out.append(first)
    lettered.append({})
    for row in range(TILES[1]):
        for col in range(TILES[0]):
            tx, ty = x0 + col * tw, y0 + row * th
            mine = [p for p in items if tx <= _mid(p, outline)[0] < tx + tw and ty <= _mid(p, outline)[1] < ty + th]
            clip = (tx - SPILL, ty - SPILL, tx + tw + SPILL, ty + th + SPILL)
            page = Page()
            at = ((PAGE[0] - (tw + 2 * SPILL) * SCALE) / 2, 27.0)
            n = 2 + row * TILES[0] + col
            page.text(18, 17, f"wl-xmultitap main board, sheet {n} of {1 + TILES[0] * TILES[1]}: "
                      f"{('top', 'bottom')[row]} {('left', 'middle', 'right')[col]}", 12, bold=True)
            page.text(210, 17, "Filled pad: cathode, + or pin 1.  BP: bipolar.  Gray: lettered on a neighboring sheet.  Crossed: not fitted.", 9, GRAY)
            draw(page, items, outline, holes, clip[:2], at, SCALE, {p.ref for p in mine}, clip)
            out.append(page)
            lettered.append({p.ref: tuple(a + (v - o) * SCALE for v, o, a in zip(label_box(p), clip[:2] * 2, at * 2))
                             for p in mine})
    return out, lettered


def small_sheet(name: str, items, outline, holes) -> tuple[Page, dict[str, tuple]]:
    """A small board's one sheet, and each designator's box on it, mm."""
    small, page = SMALL[name], Page()
    x0, y0, x1, y1 = outline
    page.text(18, 18, f"{small.title}: assembly drawing", 17, bold=True)
    page.text(18, 25, f"Drawn from hardware/{name}/{name}.kicad_pcb by hardware/gen/assembly_drawing.py. "
              f"Board {x1 - x0:g} x {y1 - y0:g} mm, drawn at {small.scale:g}:1.", 9, GRAY)
    at = (NOTES_X / 2 - (x1 - x0) * small.scale / 2, 38.0)
    draw(page, items, outline, holes, (x0, y0), at, small.scale, {p.ref for p in items}, (x0 - 1.5, y0 - 1.5, x1 + 1.5, y1 + 1.5))
    for n, line in enumerate(small.notes):
        page.text(NOTES_X, 48 + 6 * n, line, 11)
    y = 48 + 6 * len(small.notes) + 6
    page.text(NOTES_X, y, "Not fitted", 11, bold=True)
    page.text(NOTES_X + 28, y, ", ".join(p.ref for p in items if p.dnp) or "none", 11)
    return page, {p.ref: tuple(a + (v - o) * small.scale for v, o, a in zip(label_box(p), (x0, y0) * 2, at * 2)) for p in items}


def _mid(part: Part, outline) -> tuple[float, float]:
    """The label's middle, held on the board."""
    x0, y0, x1, y1 = outline
    return min(max(part.label[0], x0), x1 - 1e-6), min(max(part.label[1], y0), y1 - 1e-6)


def pdf(sheets: list[Page]) -> bytes:
    n = len(sheets)
    objs = ["<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Count {n} /Kids [{' '.join(f'{5 + 2 * i} 0 R' for i in range(n))}] >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"]
    for i, page in enumerate(sheets):
        body = "\n".join(["1 J 1 j", *page.ops])
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE[0] * PT:.2f} {PAGE[1] * PT:.2f}] "
                    f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> /Contents {6 + 2 * i} 0 R >>")
        objs.append(f"<< /Length {len(body)} >>\nstream\n{body}\nendstream")
    out, offsets = "%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return out.encode("ascii")


def build(name: str = "hub") -> bytes:
    if name in SMALL:
        return pdf([small_sheet(name, *parts(name))[0]])
    return pdf(pages(*parts())[0])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 if a drawing is not its board's")
    a = ap.parse_args(argv)
    code = 0
    for name in ("hub", *SMALL):
        out, data = out_path(name), build(name)
        current = out.exists() and out.read_bytes() == data
        if a.check:
            print("current" if current else f"not current: {out.name}")
            code |= not current
        elif not current:
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(data)
            print(f"wrote {out.relative_to(HERE.parents[1])}")
    return code


if __name__ == "__main__":
    sys.exit(main())
