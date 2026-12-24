"""The hub's generated copper (Task 15c): what gen_pcb.py lays before the router runs, because the
router cannot be trusted with it or because the placement already decides it.

- A via beside every surface pad whose net is a plane at that spot (the grounds on In1.Cu and In4.Cu,
  the supplies' fills on In2.Cu and In3.Cu), joined to its pad by a short track: each decoupling
  capacitor and each ESD part gets its own vias (XH-050, XH-051), and the router is left the signals.
- The RP2354A's supply pins: +1V1's four pins join through vias inside the pin ring and a ring on
  In2.Cu under the part; +3V3's pins reach In3.Cu through vias inside the ring where they fit and
  outside it where they do not; the exposed pad (GND) joins pin 47, the one way out of it that the
  no-via-in-a-pad rule leaves (tests/test_layout.py, test_no_via_in_a_pad).
- The USB pair (XH-053), drawn whole on F.Cu from the MCU's pins through its series resistors and its
  ESD part to the receptacle, the two lines mirror images where they can be and their lengths
  matched (usb_pair()).
- Two of the TPS65131's pins that Task 15b's routers left open (boost_pins()).
- The RP2354A's whole fan-out (Task 15d, mcu_escapes()): a stub on F.Cu from every pin with a net,
  and a via for each signal that leaves the MCU's sheet or whose far pads lie outside the wedge its
  pin faces, the vias fanned out in staggered rows. A supply pin whose fan finds no room is left to
  plane_via() and then the router (the corner's pin 30).
- The core regulator's switching node (vreg_lx()): pin 48 to L201, laid whole, a neck in the pin
  ring and full width beyond it.
- The ADC's bus to the MCU (bus_escapes()): each AD7606C pin on a net the MCU shares gets its own
  via in a fan below its side, so no bus line boxes another in at the ADC's pins.

The exposed pad has no via of its own (none may stand in a pad), so the MCU's heat leaves by pin 47's
stub and the pins: a thermal-via pattern in the pad, the usual practice, waits on XH-054.

Every item is written locked, so the router keeps it. Each is checked here against every pad and
every item already laid, at the board's clearance plus a margin, before it is kept: a spot that does
not clear is skipped, and a pad that finds no spot is left to the router. DRC is the arbiter.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from dataclasses import dataclass, field

import numpy as np

import board_rules
import kicad_pcb as kp

MARGIN = 0.05  # kept beyond the board's clearance by everything generated here
CLEAR = board_rules.CLEARANCE + MARGIN
HOLE_GAP = board_rules.HOLE_TO_HOLE["hub"] + MARGIN  # drill to drill, edge to edge
EPS = 1e-6  # a gap exactly at its least passes
SAME_NET_PAD = 0.1  # a via's copper this far off its own net's pads at least (route_pcb.ROUTER_ARGS)


# -- pads ------------------------------------------------------------------------------------------
@dataclass
class Pad:
    ref: str
    num: str
    net: str | None
    x: float
    y: float
    w: float
    h: float
    ang: float  # degrees, the pad's own turn on the board (footprint rotation + pad angle)
    smd: bool
    hole: float  # drill diameter, 0 for a surface pad


_PAD_RE = re.compile(r'^\(pad\s+"([^"]*)"\s+(\w+)\s+(\w+)')
_SIZE_RE = re.compile(r"\(size ([-\d.]+) ([-\d.]+)\)")
_DRILL_RE = re.compile(r"\(drill (?:oval )?([-\d.]+)")


@lru_cache(maxsize=None)
def footprint_pad_shapes(lib: str, mod: str) -> list[tuple[str, str, float, float, float, float, float, float]]:
    """(number, type, local x, local y, local angle, width, height, drill) for each pad with copper
    (a paste-only pad, such as the windows over an exposed pad, has none) or a hole."""
    out = []
    for child in kp._split_children(kp.extract_footprint(lib, mod)):
        if kp._child_tag(child) != "pad":
            continue
        if ".Cu" not in child and "np_thru_hole" not in child:
            continue
        m = _PAD_RE.match(child.strip())
        x, y, a = kp._child_at(child)
        s = _SIZE_RE.search(child)
        d = _DRILL_RE.search(child)
        out.append((m.group(1), m.group(2), x, y, a, float(s.group(1)), float(s.group(2)),
                    float(d.group(1)) if d else 0.0))
    return out


def board_pads(comps, at) -> list[Pad]:
    pads = []
    for ref, c in comps.items():
        x, y, rot = at[ref]
        for num, kind, lx, ly, la, w, h, drill in footprint_pad_shapes(c.lib, c.mod):
            px, py = kp.place_point(x, y, rot, lx, ly)
            pads.append(Pad(ref, num, c.pads.get(num) if kind != "np_thru_hole" else None,
                            px, py, w, h, (rot + la) % 360, kind == "smd", drill))
    return pads


class PadField:
    """Every pad as arrays, for distances from many points at once."""

    def __init__(self, pads: list[Pad]):
        self.pads = pads
        self.x = np.array([p.x for p in pads])
        self.y = np.array([p.y for p in pads])
        self.hw = np.array([p.w / 2 for p in pads])
        self.hh = np.array([p.h / 2 for p in pads])
        a = np.radians([p.ang for p in pads])
        self.c, self.s = np.cos(a), np.sin(a)
        self.net = [p.net for p in pads]
        self.smd = np.array([p.smd for p in pads])
        self.hole = np.array([p.hole for p in pads])

    def dist(self, pts: np.ndarray) -> np.ndarray:
        """(points x pads) distance from each point to each pad's rectangle (0 inside)."""
        dx = pts[:, None, 0] - self.x[None, :]
        dy = pts[:, None, 1] - self.y[None, :]
        lx = dx * self.c - dy * self.s
        ly = dx * self.s + dy * self.c
        ex = np.maximum(np.abs(lx) - self.hw, 0.0)
        ey = np.maximum(np.abs(ly) - self.hh, 0.0)
        return np.hypot(ex, ey)


def seg_dist(pts: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """(points x segments) distance from each point to each segment's centre line."""
    ab = b - a
    L2 = np.maximum((ab ** 2).sum(1), 1e-12)
    ap = pts[:, None, :] - a[None, :, :]
    t = np.clip((ap * ab[None]).sum(2) / L2[None], 0.0, 1.0)
    q = a[None] + t[..., None] * ab[None]
    return np.hypot(pts[:, None, 0] - q[..., 0], pts[:, None, 1] - q[..., 1])


def samples(a, b, step=0.05) -> np.ndarray:
    n = max(2, int(math.ceil(math.dist(a, b) / step)) + 1)
    t = np.linspace(0.0, 1.0, n)[:, None]
    return np.asarray(a, float) * (1 - t) + np.asarray(b, float) * t


# -- the copper ------------------------------------------------------------------------------------
@dataclass
class Copper:
    """Tracks and vias, each checked against the pads and against each other as it is added."""
    field: PadField
    segs: list = field(default_factory=list)  # (net, layer, width, (x0, y0), (x1, y1))
    vias: list = field(default_factory=list)  # (net, x, y, diameter, drill)
    # The way out of each signal pin of a fine-pitch part, straight out from its pin, held clear of
    # the vias laid here at the board's bare clearance, so the router can still leave the pin;
    # never written to the board.
    rays: list = field(default_factory=list)

    # A spot is free for `net` if its copper keeps CLEAR from every other net's pad, track and via,
    # SAME_NET_PAD from its own net's pads (vias only), and its drill HOLE_GAP from every drill.
    def _pads_ok(self, net, pts, reach, layer, via: bool, clear: float = CLEAR) -> bool:
        d = self.field.dist(pts).min(0) - reach  # per pad, the nearest approach of the copper
        for i in np.nonzero(d < clear - EPS)[0]:
            p = self.field.pads[i]
            on_layer = (not p.smd) or layer in (None, "F.Cu")
            if not on_layer:
                continue
            if p.net != net or p.net is None:
                return False
            if via and d[i] < SAME_NET_PAD:
                return False
        return True

    def _items_ok(self, net, pts, reach, layer, hole=0.0, hx=None, hy=None, clear: float = CLEAR) -> bool:
        lo, hi = pts.min(0) - reach - 1.0, pts.max(0) + reach + 1.0  # only what lies near
        for vnet, x, y, dia, drill in self.vias:
            if vnet == net and not hole or not (lo[0] - dia <= x <= hi[0] + dia and lo[1] - dia <= y <= hi[1] + dia):
                continue
            dd = np.hypot(pts[:, 0] - x, pts[:, 1] - y).min()
            if vnet != net and dd - reach - dia / 2 < clear - EPS:
                return False
            if hole and math.hypot(hx - x, hy - y) - hole / 2 - drill / 2 < HOLE_GAP:
                return False
        for items, need in ((self.segs, clear), (self.rays, board_rules.CLEARANCE)):
            near = [s for s in items if s[0] != net and (layer is None or s[1] == layer)
                    and min(s[3][0], s[4][0]) - s[2] <= hi[0] and max(s[3][0], s[4][0]) + s[2] >= lo[0]
                    and min(s[3][1], s[4][1]) - s[2] <= hi[1] and max(s[3][1], s[4][1]) + s[2] >= lo[1]]
            if not near:
                continue
            a = np.array([s[3] for s in near], float)
            b = np.array([s[4] for s in near], float)
            w = np.array([s[2] for s in near], float)
            d = seg_dist(pts, a, b)  # points x segments
            if (d.min(0) - reach - w / 2 < need - EPS).any():
                return False
        if hole:  # drill to the pads' own drills
            dh = np.hypot(self.field.x - hx, self.field.y - hy) - self.field.hole / 2 - hole / 2
            if (dh[self.field.hole > 0] < HOLE_GAP).any():
                return False
        return True

    def via_ok(self, net, x, y, dia, drill, clear: float = CLEAR) -> bool:
        pts = np.array([[x, y]])
        return (self._pads_ok(net, pts, dia / 2, None, True, clear)
                and self._items_ok(net, pts, dia / 2, None, drill, x, y, clear))

    def seg_ok(self, net, layer, w, a, b, clear: float = CLEAR) -> bool:
        pts = samples(a, b)
        return (self._pads_ok(net, pts, w / 2, layer, False, clear)
                and self._items_ok(net, pts, w / 2, layer, clear=clear))

    def add_seg(self, net, layer, w, a, b):
        self.segs.append((net, layer, round(w, 4), (round(a[0], 4), round(a[1], 4)), (round(b[0], 4), round(b[1], 4))))

    def add_via(self, net, x, y, dia, drill):
        self.vias.append((net, round(x, 4), round(y, 4), dia, drill))

    def render(self, net_code) -> str:
        out = []
        for net, layer, w, a, b in self.segs:
            out.append(f'\t(segment\n\t\t(start {kp._fmt(a[0])} {kp._fmt(a[1])})\n\t\t(end {kp._fmt(b[0])} {kp._fmt(b[1])})\n'
                       f'\t\t(width {kp._fmt(w)})\n\t\t(locked yes)\n\t\t(layer "{layer}")\n'
                       f'\t\t(net {net_code(net)})\n\t\t(uuid "{kp.uid()}")\n\t)')
        for net, x, y, dia, drill in self.vias:
            out.append(f'\t(via\n\t\t(at {kp._fmt(x)} {kp._fmt(y)})\n\t\t(size {kp._fmt(dia)})\n'
                       f'\t\t(drill {kp._fmt(drill)})\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(locked yes)\n'
                       f'\t\t(net {net_code(net)})\n\t\t(uuid "{kp.uid()}")\n\t)')
        return "\n".join(out)


# -- plane vias ------------------------------------------------------------------------------------
VIA = (board_rules.VIA, board_rules.VIA_DRILL)
SMALL_PAD, RELIEF = 0.7, 0.25  # an 0402's pad at most (mm); the widest track that joins one (XH-062)
SMALL_VIA = board_rules.SMALL_VIA  # (diameter, drill): beside fine-pitch pins


def stub_width(net: str, pad: Pad) -> float:
    """A stub as wide as its net's class, or as its pad where the pad is narrower (the class's neck
    at that part, board_rules.NECKS, must allow it)."""
    cls = board_rules.net_class("hub", net)
    width = board_rules.CLASSES["hub"][cls][0] if cls else board_rules.TRACK["hub"]
    width = min(width, 0.4)
    short = min(pad.w, pad.h)
    # XH-062: an 0402's pad on a plane keeps thermal relief: its one way to the plane is a track no
    # wider than the one on its other pad, so both ends melt together. (Its via stays where it stood.)
    if pad.smd and max(pad.w, pad.h) <= SMALL_PAD:
        width = min(width, RELIEF)
    if short < width:
        assert cls is None or (cls, pad.ref) in board_rules.NECKS["hub"] or cls == "GROUND", (
            f"{pad.ref}.{pad.num} ({net}) is {short} mm wide, under its class {cls}: add a neck")
        width = max(short, board_rules.TRACK_MIN)
    return round(width, 3)


def pad_axis(pad: Pad, centre) -> tuple[float, float]:
    """The pad's outward direction: along its long side, away from its part's centre."""
    a = math.radians(pad.ang)
    # the pad's local x axis on the board (the convention of PadField.dist, inverted)
    ux, uy = math.cos(a), -math.sin(a)
    if pad.h > pad.w:
        ux, uy = -uy, ux
    if (pad.x - centre[0]) * ux + (pad.y - centre[1]) * uy < 0:
        ux, uy = -ux, -uy
    return ux, uy


def plane_via(cu: Copper, pad: Pad, net: str, where, fine: bool, centre, region_ok, inward: bool = False,
              corner: bool = False) -> bool:
    """Lay one via for `pad` to its plane and the track that joins them; False if none fits.
    `where(x, y)` says whether the net's plane lies under that spot; `fine` keeps the via on the
    pad's outward axis (a fine-pitch part, whose neighbours escape the same way), or with `inward` on
    the same axis turned in, under the part's body; with `corner`, a fine part's last pin of a side
    takes the small via past the part's corner, out of the pins' way (the RP2354A's pin 30, Task
    15e's trials: the fan-out filled its own axis and the router laid two other nets' vias there)."""
    dia, drill = SMALL_VIA if fine else VIA
    w = stub_width(net, pad)
    reach = max(pad.w, pad.h) / 2
    if corner:
        ux, uy = pad_axis(pad, centre)
        side = 1.0 if (pad.x - centre[0]) * -uy + (pad.y - centre[1]) * ux > 0 else -1.0
        dirs = [(-uy * side, ux * side), ((ux - uy * side) / math.sqrt(2), (uy + ux * side) / math.sqrt(2))]
    elif fine:
        ux, uy = pad_axis(pad, centre)
        dirs = [(ux, uy)]
        if inward:  # under the part's body, past the pin's inner end, when the outside has no room
            dirs = [(-ux, -uy)]
    else:
        dirs = [(math.cos(math.radians(t)), math.sin(math.radians(t))) for t in range(0, 360, 45)]
    best = None
    for ux, uy in dirs:
        # how far the pad reaches along this direction (its rectangle, turned)
        a = math.radians(pad.ang)
        lx, ly = ux * math.cos(a) - uy * math.sin(a), ux * math.sin(a) + uy * math.cos(a)
        ext = min(pad.w / 2 / abs(lx) if abs(lx) > 1e-9 else 1e9, pad.h / 2 / abs(ly) if abs(ly) > 1e-9 else 1e9)
        for k in range(0, 13):
            r = ext + SAME_NET_PAD + MARGIN + dia / 2 + 0.25 * k
            x, y = pad.x + ux * r, pad.y + uy * r
            if not (where(x, y) and region_ok(net, x, y, dia)):
                continue
            if not cu.via_ok(net, x, y, dia, drill):
                continue
            tip = (pad.x + ux * max(ext - w / 2, 0.0), pad.y + uy * max(ext - w / 2, 0.0))
            if not cu.seg_ok(net, "F.Cu", w, tip, (x, y)):  # inside its pad, a stub is the pad
                continue
            cost = r - reach + (0.0 if k == 0 else 0.05)
            if best is None or cost < best[0]:
                best = (cost, x, y)
            break
    if best is None:
        return False
    _, x, y = best
    cu.add_seg(net, "F.Cu", w, (pad.x, pad.y), (x, y))
    cu.add_via(net, x, y, dia, drill)
    return True


def signal_rays(cu: Copper, pads: list[Pad], centre, length: float = 1.6) -> None:
    """Hold clear the straight way out of every signal pin of one fine-pitch part (Copper.rays)."""
    for p in pads:
        if p.net is None or p.net.startswith("unconnected-"):
            continue
        ux, uy = pad_axis(p, centre)
        cls = board_rules.net_class("hub", p.net)
        w = min(board_rules.CLASSES["hub"][cls][0], min(p.w, p.h)) if cls and cls != "GROUND" else board_rules.TRACK["hub"]
        cu.rays.append((p.net, "F.Cu", w, (p.x, p.y), (p.x + ux * length, p.y + uy * length)))


# -- the RP2354A -----------------------------------------------------------------------------------
QFN_TIP = 3.85  # the QFN-60's pins run from 3.05 to 3.85 from its centre; their centres at 3.45
QFN_IN = 3.0    # a stub's start, 0.05 mm inside a pin's inner end: its round end overlaps the pin


def qfn_pin(n: int) -> tuple[float, float, float, float]:
    """Pin n of the QFN-60 (15 a side, pin 1 at the top of the left side), in the footprint's frame:
    its centre and its outward direction."""
    side, k = divmod(n - 1, 15)
    t = -2.8 + 0.4 * k
    return [(-3.45, t, -1, 0), (t, 3.45, 0, 1), (3.45, -t, 1, 0), (-t, -3.45, 0, -1)][side]


# +1V1's ring on In2.Cu under the RP2354A, its sides this far from the part's center (mcu_power())
MCU_RING = 1.85


def mcu_power(cu: Copper, mcu_nets: dict, at3, core: tuple[int, tuple[float, float]] | None = None) -> dict:
    """The RP2354A's supply pins (see the module's text). Returns {pin: how it was joined}. `core`,
    (VREG_FB's pin, the core regulator's +1V1 via): that pin takes no via of its own (core_regulator()
    feeds it from COUT on F.Cu, as the RP2350 data sheet's section 6.3.8.1 asks), and the ring on
    In2.Cu reaches out along its line to the via, the regulator's one way to the core's other pins."""
    cx, cy, rot = at3

    def B(lx, ly):
        return kp.place_point(cx, cy, rot, lx, ly)

    done = {}
    dia, drill = SMALL_VIA
    # Stubs leave a pin from just inside its inner end (QFN_IN from the centre): beside the pins,
    # 0.2 mm apart, a stub would stand at the bare clearance from its neighbours.
    def start(n):
        x, y, dx, dy = qfn_pin(n)
        return (dx * QFN_IN, y) if dx else (x, dy * QFN_IN)

    # The exposed pad joins pin 47 (GND): a stub from the pin straight in past the pad's corner, then
    # across into the pad, along the corner's far side from the pins beside 47 that want the ring.
    x, y, _, _ = qfn_pin(47)
    pts = [B(*start(47)), B(x, -1.4), B(1.5, -1.4)]
    assert mcu_nets["47"] == "GND" and all(cu.seg_ok("GND", "F.Cu", 0.2, a, b) for a, b in zip(pts, pts[1:])), \
        "U201: pin 47 cannot reach the pad"
    for a, b in zip(pts, pts[1:]):
        cu.add_seg("GND", "F.Cu", 0.2, a, b)
    done[47] = "joined to the exposed pad"

    def inner(pins: list[int], net: str, radii) -> tuple[float, float] | None:
        """A via inside the ring for `pins` (adjacent, one net): each pin's stub runs straight in to
        the via's depth, then along to it. The nearest spot to the pins' middle that clears."""
        px = [qfn_pin(n) for n in pins]
        lat = sum((p[1] if p[2] else p[0]) for p in px) / len(px)
        dx, dy = px[0][2], px[0][3]
        tries = sorted(((r, s) for r in radii for s in np.arange(-0.6, 0.601, 0.05)),
                       key=lambda rs: (abs(rs[1]) + 0.5 * abs(rs[0] - radii[0]), rs))
        for r, shift in tries:
            l = lat + shift
            loc = (lambda a, b: (dx * a, b)) if dx else (lambda a, b: (b, dy * a))
            v = B(*loc(r, l))
            paths = []
            for n, p_ in zip(pins, px):
                pl = p_[1] if dx else p_[0]
                paths.append([B(*start(n)), B(*loc(r, pl)), v])
            if not cu.via_ok(net, *v, dia, drill):
                continue
            if all(cu.seg_ok(net, "F.Cu", 0.2, a, b) for path in paths for a, b in zip(path, path[1:])
                   if math.dist(a, b) > 1e-6):
                for path in paths:
                    for a, b in zip(path, path[1:]):
                        if math.dist(a, b) > 1e-6:
                            cu.add_seg(net, "F.Cu", 0.2, a, b)
                cu.add_via(net, *v, dia, drill)
                for n in pins:
                    done[n] = "via inside the ring"
                return loc(r, l)
        return None

    # +1V1: a via inside the ring at each pin, and a ring on In2.Cu under the part joining them,
    # outside the exposed pad's nine ground vias (Task 15f, review 2's N-1: their pads reach 1.5 mm
    # from the center, hub_lib.RP2350_VIAS).
    ring = MCU_RING
    ends = []
    for n in sorted(n for n, net in ((int(k), v) for k, v in mcu_nets.items() if k.isdigit()) if net == "+1V1"):
        if core and n == core[0]:
            done[n] = "core regulator"
            continue
        v = inner([n], "+1V1", (2.15, 2.3, 2.45, 2.6))
        assert v, f"U201: no room inside the ring for +1V1 pin {n}"
        ends.append(v)
    w = board_rules.CLASSES["hub"]["RAIL"][0]
    corners = [(-ring, -ring), (ring, -ring), (ring, ring), (-ring, ring)]
    for i in range(4):
        cu.add_seg("+1V1", "In2.Cu", w, B(*corners[i]), B(*corners[(i + 1) % 4]))
    for vx, vy in ends:
        tx = max(-ring, min(ring, vx))
        ty = max(-ring, min(ring, vy))
        cu.add_seg("+1V1", "In2.Cu", w, B(vx, vy), B(tx, ty))
    if core:
        fx, fy = core[1]
        assert rot == 270 and fx > cx + QFN_TIP and abs(fy - cy) < ring, "the core feed is drawn on U201's right"
        a = (cx + ring, fy)
        assert cu.seg_ok("+1V1", "In2.Cu", w, a, (fx, fy)) and cu.via_ok("+1V1", fx, fy, dia, drill), \
            "U201: the ring finds no way out to the core regulator's via"
        cu.add_seg("+1V1", "In2.Cu", w, a, (fx, fy))
        cu.add_via("+1V1", fx, fy, dia, drill)
    # +3V3: inside the ring where a via fits (adjacent pins of the net share one), else left to the
    # plane vias outside it.
    pins = sorted(int(k) for k, v in mcu_nets.items() if k.isdigit() and v == "+3V3")
    groups, g = [], []
    for n in pins:
        if g and n == g[-1] + 1 and (n - 1) % 15:
            g.append(n)
        else:
            if g:
                groups.append(g)
            g = [n]
    groups.append(g)
    for g in groups:
        inner(g, "+3V3", (2.55, 2.45, 2.35, 2.25, 2.15))
    return done


# -- the RP2354A's fan-out (Task 15d) -------------------------------------------------------------
# Each pin's escape, laid before the router runs (Task 15c's trials left 1 to 11 of the RP2354A's
# connections open, the set moving between runs: the router fanned the 0.4 mm pitch out itself and
# boxed a different pin in each time). Every outward escape of one side runs in that side's frame: r
# out from the part's centre, l along the side.
#
# - A pin whose net leaves the MCU's own sheet (the ADC's bus, the link, the booth's and the power's
#   lines) leaves the top layer: a stub fans out from its pin to a via in one of two staggered rows.
#   0.4 mm pitch holds no via between pins: the stubs spread to FAN_PITCH first, so a stub to the
#   outer row passes an inner-row via with the board's clearance and MARGIN (0.525 - 0.25 - 0.075 =
#   0.2 mm), and two vias in neighbouring rows stand ROW_STEP apart radially (their centres 0.7 mm
#   apart, their copper 0.2).
# - A supply pin that cannot reach its plane inside the pin ring (mcu_power) fans out the same way,
#   to its plane's via; adjacent pins of one supply share it.
# - A pin whose net stays on the MCU's sheet (the crystal, SWD, RUN, the regulator's pins) keeps the
#   top layer: a straight stub out past the vias, where it fits, else a short one past its pin.
FAN_START = 3.95   # where a stub turns out of its lane: 0.1 mm past the pins' tips (QFN_TIP)
FAN_PITCH = 0.525  # the stubs' spacing once fanned, where a via stands among them
LANE_GAP = 0.4     # two lanes that stay on the top layer keep the pins' own pitch
ROW_STEP = 0.47    # the outer row's vias beyond the inner row's
FAN_SPAN = 3.3     # no escape further along its side than this from the side's middle (the corner)
SHORT_STUB = QFN_TIP + 0.15  # a top-layer stub that finds no room past the vias stops here


def _spread(items: list[tuple[float, bool]], gaps: list[float], lo: float, hi: float) -> list[float] | None:
    """Positions along a side for escapes at `items` ((position, fixed), in order): each free one moved
    as little as it may (least squares) so that item k and k + 1 stand at least gaps[k] apart, the
    fixed ones not moved, all within [lo, hi]; None if no such positions exist. Between two fixed
    escapes the free ones form a chain; shifting each by the gaps before it makes the chain's
    constraint monotone, so pooling adjacent violators gives the least-squares answer, which the
    anchors on either side bound."""
    out = [p for p, _ in items]
    n = len(items)
    i = 0
    while i < n:
        if items[i][1]:
            i += 1
            continue
        j = i
        while j < n and not items[j][1]:
            j += 1
        chain = list(range(i, j))
        offs = [0.0]
        for k in chain[1:]:
            offs.append(offs[-1] + gaps[k - 1])
        blocks = []  # [sum, count], z non-decreasing
        for k, o in zip(chain, offs):
            blocks.append([items[k][0] - o, 1])
            while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
                s_, c = blocks.pop()
                blocks[-1][0] += s_
                blocks[-1][1] += c
        zs = [b[0] / b[1] for b in blocks for _ in range(b[1])]
        low = items[i - 1][0] + gaps[i - 1] if i > 0 else lo
        high = (items[j][0] - gaps[j - 1] if j < n else hi) - offs[-1]
        if low > high + 1e-9:
            return None
        for k, o, z in zip(chain, offs, zs):
            out[k] = min(max(z, low), high) + o
        i = j
    if any(out[k + 1] - out[k] < gaps[k] - 1e-9 for k in range(n - 1)):
        return None
    return out


def mcu_escapes(cu: Copper, mcu_nets: dict, at3, leaves: set[str], joined: dict,
                jogs: frozenset[str] = frozenset()) -> dict:
    """The RP2354A's escapes (see above). `leaves` are the nets that leave the MCU's sheet, `joined`
    the supply pins mcu_power() joined inside the ring, `jogs` the nets that spread among the vias as
    a via does but stay on the top layer, out past both rows (to a series resistor, XH-061). Returns {pin: how it escapes}."""
    cx, cy, rot = at3

    def B(lx, ly):
        return kp.place_point(cx, cy, rot, lx, ly)

    out = {}
    dia, drill = SMALL_VIA
    for side in range(4):
        pins = list(range(side * 15 + 1, side * 15 + 16))
        _, _, dx, dy = qfn_pin(pins[0])

        def P(r, l):  # the side's frame to the footprint's
            return B(dx * r, l) if dx else B(l, dy * r)

        def lat(n):
            x, y, _, _ = qfn_pin(n)
            return y if dx else x

        def pad_at(n):
            x, y, _, _ = qfn_pin(n)
            return B(x, y)

        # what each pin wants outward, in order along the side: a via (its net leaves the sheet), a
        # plane's via (a supply pin not joined inside the ring), or a lane on the top layer
        want = []  # [kind, net, [pins]]
        for n in sorted(pins, key=lat):
            net = mcu_nets.get(str(n))
            if net is None or net.startswith("unconnected-") or joined.get(n, "").startswith(("via inside", "core")):
                continue  # joined inside the ring, or laid whole by core_regulator()
            if net in ("MCU_USB_DP", "MCU_USB_DM"):
                continue  # drawn whole by usb_pair()
            if net in ("+3V3", "GND"):
                if want and want[-1][:2] == ["plane", net] and abs(lat(want[-1][2][-1]) - lat(n)) < 0.41:
                    want[-1][2].append(n)  # adjacent pins of one supply share a via
                else:
                    want.append(["plane", net, [n]])
            else:
                want.append(["jog" if net in jogs else "via" if net in leaves else "lane", net, [n]])
        if not want:
            continue
        pos0 = [sum(lat(n) for n in g) / len(g) for _, _, g in want]
        # Lanes stay put and the vias spread among them. A lane passes a via FAN_PITCH from it; one
        # that cannot (a via between two lanes 0.8 mm apart) becomes a short stub, which ends before
        # the vias and so needs only its pitch beside them, and the spread runs again.
        while True:
            kinds = [w[0] for w in want]
            gaps = [LANE_GAP if "short" in (a, b) or (a == b == "lane") else FAN_PITCH
                    for a, b in zip(kinds, kinds[1:])]
            fixed = [k in ("lane", "short") for k in kinds]
            pos = _spread(list(zip(pos0, fixed)), gaps, -FAN_SPAN, FAN_SPAN)
            if pos is not None:
                break
            lanes = [k for k, w in enumerate(want) if w[0] == "lane"
                     and any(0 <= m < len(want) and want[m][0] in ("via", "plane") for m in (k - 1, k + 1))]
            assert lanes, f"U201 side {side}: its escapes cannot be spread"
            want[lanes[-1]][0] = "short"
        pos = [math.floor(p * 1e4 + 1e-3) / 1e4 for p in pos]  # on add_seg()'s grid, every pitch kept
        spread = max([abs(p - p0) for p, p0, w in zip(pos, pos0, want) if w[0] != "lane"] + [0.0])
        fan_end = round(FAN_START + max(0.1, math.ceil(2 * spread / 0.05) * 0.05), 3)
        row1 = fan_end + dia / 2
        # every lane's stub out of its pin first, so the vias clear it
        lanes = []
        for kind, net, group in want:
            if kind not in ("lane", "short"):
                continue
            (n,) = group
            cls = board_rules.net_class("hub", net)
            # a rail narrows to its neck inside the courtyard only: its stub stays short
            w = board_rules.NECKS["hub"][(cls, "U201")] if cls else board_rules.TRACK["hub"]
            a, b = pad_at(n), P(SHORT_STUB, lat(n))
            assert cu.seg_ok(net, "F.Cu", w, a, b), f"U201 pin {n} ({net}): no stub clears"
            cu.add_seg(net, "F.Cu", w, a, b)
            out[n] = f"top layer, a stub to {SHORT_STUB:.2f} mm"
            if kind == "lane" and not cls:
                lanes.append((n, net, w))
        for k, (kind, net, group) in enumerate(want):
            if kind != "jog":
                continue
            (n,) = group
            far = row1 + ROW_STEP + dia / 2 + CLEAR + 0.1
            path = [pad_at(n), P(FAN_START, lat(n)), P(fan_end, pos[k]), P(far, pos[k])]
            for a, b in zip(path, path[1:]):
                assert cu.seg_ok(net, "F.Cu", board_rules.TRACK["hub"], a, b), f"U201 pin {n} ({net}): its way out does not clear"
                cu.add_seg(net, "F.Cu", board_rules.TRACK["hub"], a, b)
            out[n] = "top layer, past both rows"
        prev = None  # (index, row) of the last escape with a via
        for k, (kind, net, group) in enumerate(want):
            if kind not in ("via", "plane"):
                continue
            row = 1 if prev is None or prev[1] == 2 or pos[k] - pos[prev[0]] >= dia + CLEAR else 2
            prev = (k, row)
            if kind == "plane":
                # a supply's stub at the part's neck (its pins' 0.2 mm), so each of its segments
                # crosses the courtyard (board_rules' neck rule): one straight run to the via
                w = board_rules.NECKS["hub"][("RAIL", "U201")]
            else:
                w = board_rules.TRACK["hub"]
            # the row's radius, or the nearest beyond it that clears (beside a short stub)
            found = None
            for step in range(0, 41):
                v = P(row1 + (row - 1) * ROW_STEP + 0.05 * step, pos[k])
                paths = [[pad_at(n), P(FAN_START, lat(n))] + ([P(fan_end, pos[k])] if kind == "via" else []) + [v]
                         for n in group]
                segs = [(a, b) for path in paths for a, b in zip(path, path[1:]) if math.dist(a, b) > 1e-6]
                if cu.via_ok(net, *v, dia, drill) and all(cu.seg_ok(net, "F.Cu", w, a, b) for a, b in segs):
                    found = (step, v, segs)
                    break
            if found is None:
                # a supply pin whose fan finds no room is left to plane_via(), and failing that to the
                # router (Task 15d: the corner's pin 30, past four escapes)
                assert kind == "plane", f"U201 pins {group} ({net}): no room for its fan-out via"
                continue
            step, v, segs = found
            for a, b in segs:
                cu.add_seg(net, "F.Cu", w, a, b)
            cu.add_via(net, *v, dia, drill)
            for n in group:
                out[n] = f"via, row {row}" + (f" (+{0.05 * step:.2f} mm)" if step else "")
        # then each lane on, straight out past the outer row where it clears, else past the fan
        far = row1 + ROW_STEP + dia / 2 + CLEAR + 0.1
        for n, net, w in lanes:
            for r in (far, fan_end):
                a, b = P(SHORT_STUB, lat(n)), P(r, lat(n))
                if r > SHORT_STUB and cu.seg_ok(net, "F.Cu", w, a, b):
                    cu.add_seg(net, "F.Cu", w, a, b)
                    out[n] = "top layer" if r == far else f"top layer, a stub to {r:.2f} mm"
                    break
    return out


def bus_escapes(cu: Copper, pads: list[Pad], centre) -> dict:
    """A fine-pitch part's bus pins (`pads`, the ADC's lines to the MCU) each fanned out to a via of its
    own, as the RP2354A's are (mcu_escapes(): FAN_PITCH, two staggered rows; adjacent pins of one net
    share a via), so no track the router lays first can ring a pin before its turn (Task 15d's third
    trial: ADC_CS ran round the tips of the ADC's pins 14 and 15). The pins' rays (signal_rays()) give
    way to their escapes. Returns {REF.PIN: how it escapes}."""
    dia, drill = SMALL_VIA
    w = board_rules.TRACK["hub"]
    at = {(round(q.x, 4), round(q.y, 4)) for q in pads}
    cu.rays[:] = [r for r in cu.rays if (round(r[3][0], 4), round(r[3][1], 4)) not in at]
    sides = {}
    for q in pads:
        u = pad_axis(q, centre)
        sides.setdefault((round(u[0]), round(u[1])), []).append(q)
    out = {}
    for (ux, uy), side in sides.items():
        vx, vy = -uy, ux  # along the side

        def rl(x, y):
            return (x - centre[0]) * ux + (y - centre[1]) * uy, (x - centre[0]) * vx + (y - centre[1]) * vy

        def P(r, l):
            return centre[0] + ux * r + vx * l, centre[1] + uy * r + vy * l

        side.sort(key=lambda q: rl(q.x, q.y)[1])
        groups = []
        for q in side:
            if groups and groups[-1][-1].net == q.net and abs(rl(q.x, q.y)[1] - rl(groups[-1][-1].x, groups[-1][-1].y)[1]) < 0.6:
                groups[-1].append(q)
            else:
                groups.append([q])
        tip = max(rl(q.x, q.y)[0] + max(q.w, q.h) / 2 for q in side)
        pos0 = [sum(rl(q.x, q.y)[1] for q in g) / len(g) for g in groups]
        pos = _spread([(p0, False) for p0 in pos0], [FAN_PITCH] * (len(groups) - 1), pos0[0] - 1.0, pos0[-1] + 1.0)
        assert pos is not None, f"{side[0].ref}: its bus pins cannot be spread"
        spread = max(abs(a - b) for a, b in zip(pos, pos0))
        turn = tip + 0.1
        fan_end = round(turn + max(0.1, math.ceil(2 * spread / 0.05) * 0.05), 3)
        row1 = fan_end + dia / 2
        prev = None
        for k, g in enumerate(groups):
            row = 1 if prev is None or prev[1] == 2 or pos[k] - pos[prev[0]] >= dia + CLEAR else 2
            prev = (k, row)
            net = g[0].net
            for step in range(0, 21):
                v = P(row1 + (row - 1) * ROW_STEP + 0.05 * step, pos[k])
                paths = [[(q.x, q.y), P(turn, rl(q.x, q.y)[1]), P(fan_end, pos[k]), v] for q in g]
                segs = [(a, b) for path in paths for a, b in zip(path, path[1:]) if math.dist(a, b) > 1e-6]
                if cu.via_ok(net, *v, dia, drill) and all(cu.seg_ok(net, "F.Cu", w, a, b) for a, b in segs):
                    break
            else:
                raise AssertionError(f"{g[0].ref} pins {[q.num for q in g]} ({net}): no room for its fan-out via")
            for a, b in segs:
                cu.add_seg(net, "F.Cu", w, a, b)
            cu.add_via(net, *v, dia, drill)
            for q in g:
                out[f"{q.ref}.{q.num}"] = f"via, row {row}" + (f" (+{0.05 * step:.2f} mm)" if step else "")
    return out


BODY_ROWS = (0.45, 1.15)  # a pin's via under the body, its centre this far in from the pin's inner end: two rows


def body_escapes(cu: Copper, pads: list[Pad], centre) -> dict:
    """A two-sided part's signal pins (`pads`: the booth's TLV9024s in TSSOP-14) each led in under the
    body to a via, in two staggered rows a side, so no track laid first can box a pin in (the booth
    pass's second trial left five such pins open, and a trial of those nets alone four). Two facing
    pins on one net are joined straight across instead, and a pin beside one of its own net needs no
    via of its own. The pins' outer ends stay free. Returns {REF.PIN: how it escapes}."""
    dia, drill = SMALL_VIA
    out, sides = {}, {}
    for q in pads:
        ux, uy = pad_axis(q, centre)
        sides.setdefault((round(ux), round(uy)), []).append(q)
    assert len(sides) == 2, f"{pads[0].ref}: not a two-sided part"

    def width(net):
        cls = board_rules.net_class("hub", net)
        return board_rules.CLASSES["hub"][cls][0] if cls else board_rules.TRACK["hub"]

    for (ux, uy), side in sides.items():
        along = lambda q: q.x * -uy + q.y * ux
        for q in side:
            facing = next((r for s in sides.values() if s is not side for r in s if r.net == q.net
                           and math.hypot((r.x - q.x) * uy, (r.y - q.y) * ux) < 0.01), None)
            if facing:
                out[f"{q.ref}.{q.num}"] = f"across to {facing.num}"
                a, b = sorted(((q.x, q.y), (facing.x, facing.y)))
                if (q.x, q.y) == a:
                    assert cu.seg_ok(q.net, "F.Cu", width(q.net), a, b), f"{q.ref}.{q.num}: not straight across"
                    cu.add_seg(q.net, "F.Cu", width(q.net), a, b)
        last = None  # the pin before, if it has a via
        for k, q in enumerate(sorted(side, key=along)):
            if f"{q.ref}.{q.num}" in out:
                last = None
                continue
            if last is not None and last.net == q.net:
                out[f"{q.ref}.{q.num}"] = f"beside {last.num}"
                continue
            # the row by the pin's place, so neighbours alternate
            inner = max(q.w, q.h) / 2
            for row in ((0, 1) if round(along(q) / 0.65 - along(min(side, key=along)) / 0.65) % 2 == 0 else (1, 0)):
                v = (q.x - ux * (inner + BODY_ROWS[row]), q.y - uy * (inner + BODY_ROWS[row]))
                if cu.via_ok(q.net, *v, dia, drill) and cu.seg_ok(q.net, "F.Cu", width(q.net), (q.x, q.y), v):
                    break
            else:
                raise AssertionError(f"{q.ref}.{q.num} ({q.net}): no room for its via under the body")
            cu.add_seg(q.net, "F.Cu", width(q.net), (q.x, q.y), v)
            cu.add_via(q.net, *v, dia, drill)
            out[f"{q.ref}.{q.num}"] = f"via, row {row + 1}"
            last = q
    return out


# -- the RP2354A's core regulator (Task 15f, review 2's N-2) ---------------------------------------
# Raspberry Pi's layout: the RP2350 data sheet (build 2026-11-19) section 6.3.8 asks for its Figure 26
# (the Pico 2's) "as closely as possible", and their RP2350A minimal design R4 (2026-07-03) lays the
# same QFN-60 the same way; here it is turned to U201's right face (U201 at rotation 270), each part
# where that design has it relative to the pins, CIN 0.34 mm farther out (and COUT and the inductor
# with it) to let VREG_FB pass over CIN to COUT at this board's clearance:
# - CIN (4.7 uF) across VREG_VIN (49) and VREG_PGND (47), COUT beyond it the same way, each on
#   Raspberry Pi's wide 0402 land (hub_lib.RPI_CAP_PAD), the switching node's track running out
#   from VREG_LX (48) between each capacitor's two pads to the inductor beyond them, pad 1 (+1V1, its
#   polarity dot) toward the pair, pad 2 (LX) away;
# - COUT's +1V1 pad joined to the inductor's; VREG_FB (50) fed from COUT's pad on F.Cu, over CIN
#   ("The VREG_FB pin should be fed from the output of COUT, avoiding routing directly underneath LX");
# - CIN's and COUT's grounds joined and taken down by two adjacent vias ("from the high-current GND at
#   one single point (using 2 adjacent vias...)"), and PGND straight to CIN's ground pad;
# - VREG_AVDD (46) to its filter, CFILT then RFILT, below them, CFILT on its own ground via (the
#   plane vias', gen_pcb.hub_plan): "don't share any GND vias with the CIN/COUT high current GND";
# - +1V1 to the core's other pins by one via beside the inductor and In2.Cu's ring (mcu_power());
# - on In1.Cu, no copper under the switching node (CORE_LX_KEEPOUT; "cut away any copper immediately
#   underneath LX/VREG_LX node", Figure 27).
# Offsets from U201's center (board axes); each part's rotation puts its pad 1 up (-y) or, for the
# filter's two, its VREG_AVDD pad toward the other.
CORE_REG = {"CIN": (4.95, 2.0, 270), "COUT": (5.89, 2.0, 270), "L": (7.54, 2.0, 270),
            "CFLT": (5.55, 4.35, 180), "RFLT": (7.45, 4.35, 180)}
CORE_GND_VIAS = ((5.05, 3.2), (5.65, 3.2))
CORE_FEED = (8.9, 1.2)            # +1V1's via, on VREG_FB's line
CORE_FB = (4.29, 0.25)            # VREG_FB steps up at 45 degrees from here, this far
CORE_AVDD = (0.95, 5.43)           # VREG_AVDD's 45-degree step down, and where it runs along to CFLT
# Raspberry Pi's land leaves the switching node 0.18 mm from each capacitor's pads: the regulator's
# copper keeps the board's clearance with 0.025 mm to spare, not the usual MARGIN.
REG_CLEAR = board_rules.CLEARANCE + 0.025
# In1.Cu's cut-out under the switching node: its track from the pins out (0.25 mm either side), and the
# inductor's LX pad (0.2 mm round it); board axes, from U201's center.
CORE_LX_KEEPOUT = [(4.1, 1.75), (8.6, 1.75), (8.6, 3.25), (6.55, 3.25), (6.55, 2.25), (4.1, 2.25)]


def core_regulator_parts(at3) -> dict:
    cx, cy, rot = at3
    assert rot == 270, "the core regulator is drawn for U201 at rotation 270"
    return {k: (round(cx + dx, 3), round(cy + dy, 3), r) for k, (dx, dy, r) in CORE_REG.items()}


def core_regulator(cu: Copper, at3, on: dict, w: float, neck: float, avdd_w: float) -> dict:
    """Lay the core regulator's copper (above). `on[role][net]` is each part's pad on that net; `w`
    the RAIL class's width and `neck` its width at U201, held on every track that starts at a pin
    (board_rules' neck rule: the track crosses U201's courtyard). Returns each net's points."""
    cx, cy, rot = at3
    assert rot == 270
    pin = {n: kp.place_point(cx, cy, rot, *qfn_pin(n)[:2]) for n in range(46, 51)}
    assert all(abs(x - (cx + 3.45)) < 1e-6 for x, _ in pin.values()), pin
    tip = cx + QFN_TIP
    cin, cout, lx, cflt, rflt = (on[k] for k in ("CIN", "COUT", "L", "CFLT", "RFLT"))
    fx, fy = cx + CORE_FB[0], pin[50][1]
    ax, ay = tip + CORE_AVDD[0], pin[46][1] + CORE_AVDD[0]
    feed = (cx + CORE_FEED[0], cy + CORE_FEED[1])
    vias = [(cx + dx, cy + dy) for dx, dy in CORE_GND_VIAS]
    gw = RELIEF  # the two 0402s' ground pads (XH-062): two vias, 0.25 mm tracks
    lay = [
        # the input loop: VREG_VIN to CIN, CIN to VREG_PGND
        ("+3V3", [pin[49], (cin["+3V3"][0] - 0.15, pin[49][1])], neck),
        ("GND", [pin[47], (cin["GND"][0] - 0.15, pin[47][1])], neck),
        # the switching node, out between the capacitors' pads to the inductor's LX pad
        ("MCU_VREG_LX", [pin[48], (lx["MCU_VREG_LX"][0], pin[48][1])], neck),
        ("MCU_VREG_LX", [(lx["MCU_VREG_LX"][0], pin[48][1]), lx["MCU_VREG_LX"]], w),
        # the output: COUT to the inductor, the inductor to the ring's via; VREG_FB from COUT
        ("+1V1", [cout["+1V1"], (lx["+1V1"][0], cout["+1V1"][1])], w),
        ("+1V1", [(lx["+1V1"][0], feed[1]), feed], w),
        ("+1V1", [pin[50], (fx, fy)], neck),
        ("+1V1", [(fx, fy), (fx + CORE_FB[1], fy - CORE_FB[1]), (cout["+1V1"][0], fy - CORE_FB[1]), cout["+1V1"]], w),
        # the capacitors' grounds together, and down to their two vias
        ("GND", [cin["GND"], cout["GND"]], gw),
        *(("GND", [(vx, cin["GND"][1]), (vx, vy)], gw) for vx, vy in vias),
        # VREG_AVDD out of the corner, down, along under the ground vias, and to CFILT and RFILT
        ("MCU_VREG_AVDD", [pin[46], (tip, pin[46][1]), (ax, ay), (cx + CORE_AVDD[1], ay),
                           (cflt["MCU_VREG_AVDD"][0] - 0.0, cflt["MCU_VREG_AVDD"][1])], avdd_w),
        ("MCU_VREG_AVDD", [cflt["MCU_VREG_AVDD"], rflt["MCU_VREG_AVDD"]], avdd_w),
    ]
    assert math.isclose(cflt["MCU_VREG_AVDD"][1] - ay, cflt["MCU_VREG_AVDD"][0] - (cx + CORE_AVDD[1]), abs_tol=1e-6), \
        "VREG_AVDD's last step into CFILT is not at 45 degrees"
    for vx, vy in vias:
        assert cu.via_ok("GND", vx, vy, *SMALL_VIA, clear=REG_CLEAR), f"U201: the regulator's ground via at {(vx, vy)}"
        cu.add_via("GND", vx, vy, *SMALL_VIA)
    out = {}
    for net, pts, width in lay:
        for a, b in zip(pts, pts[1:]):
            if math.dist(a, b) < 1e-6:
                continue
            assert cu.seg_ok(net, "F.Cu", width, a, b, clear=REG_CLEAR), f"U201's regulator: {net} {a}->{b} does not clear"
            cu.add_seg(net, "F.Cu", width, a, b)
        out.setdefault(net, []).append(pts)
    return out


# -- the USB pair ----------------------------------------------------------------------------------
def polyline_length(pts) -> float:
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


@dataclass
class UsbPlan:
    """Where the USB pair runs (XH-053), all on F.Cu: out of the MCU's right face (U201 at rotation
    270, pins 52 DP and 51 DM), through the 27 ohm resistors side by side, right to `x_turn`, down
    through the ESD part's flow-through pins (U202 at rotation 270, centred on `x_turn`) to the
    receptacle (J202 at rotation 0, centred 0.5 mm right of `x_turn`, so the pair's centre meets
    B7 and A6 in a straight line)."""
    pitch: float      # centre to centre
    width: float
    x_res: float      # the resistors' centre
    x_turn: float     # the pair's centre after the turn
    y_esd: float      # U202's centre
    y_j202: float     # J202's origin
    # how far the pair steps up (toward pin 60) at 45 degrees just past the pins, leaving VREG_FB
    # (pin 50, below the pair) a way out over the core regulator's CIN (Task 15f, review 2's N-2)
    rise: float = 0.0


# The pair's step up starts this far from the MCU's center (DP's; DM's a pitch's chamfer later, so
# the diagonals keep the pitch): DP's line then clears pin 53's pad by CLEAR (Task 15f).
USB_STEP_X = 3.97


def usb_parts(mcu_at, plan: UsbPlan) -> dict:
    """The places of the parts on the pair: the resistors, U202 and J202."""
    cx, cy, rot = mcu_at
    assert rot == 270, "the USB pair is drawn for U201 at rotation 270"
    yc = cy + 0.6 - plan.rise  # between pins 52 (cy + 0.4) and 51 (cy + 0.8), then stepped up
    half = 0.7     # each resistor this far from the pair's centre line
    return {"R_DP": (plan.x_res, round(yc - half, 3), 0), "R_DM": (plan.x_res, round(yc + half, 3), 0),
            "U202": (plan.x_turn, plan.y_esd, 270), "J202": (round(plan.x_turn + 0.5, 3), plan.y_j202, 0)}


def usb_pair(cu: Copper, mcu_at, plan: UsbPlan, refs: dict) -> dict:
    """Draw the pair; returns each line's length, pin to receptacle pad, the resistor's pads
    counted centre to centre (both resistors are the same part, so that term cancels)."""
    cx, cy, rot = mcu_at
    w, p = plan.width, plan.pitch
    places = usb_parts(mcu_at, plan)
    yc = cy + 0.6
    pin = {n: kp.place_point(cx, cy, rot, *qfn_pin(n)[:2]) for n in (51, 52)}
    assert abs(pin[52][1] - (yc - 0.2)) < 1e-6 and abs(pin[51][1] - (yc + 0.2)) < 1e-6, pin
    yc -= plan.rise  # the pair's center line after its step up
    xr = plan.x_res
    rp = 0.51  # the 0402's pad centres from its own
    xt, ye = plan.x_turn, plan.y_esd
    jy = plan.y_j202 - 3.68  # J202's pad row (its footprint's pads, at rotation 0)
    pad_half = 1.15 / 2
    lines = {}
    for name, s in (("DP", -1), ("DM", +1)):
        y0 = yc + s * p / 2
        yr = places[f"R_{name}"][1]
        # out of the pin, up `rise` at 45 degrees (DM's step a chamfer's width later, keeping the
        # pitch), along, and apart to the resistor 0.3 mm before its pad
        xj = cx + USB_STEP_X + (p * (math.sqrt(2) - 1) if name == "DM" else 0.0)
        xs = xr - rp - 0.3 - abs(yr - y0)
        q = pin[52 if name == "DP" else 51]
        a = [q, (xj, q[1]), (xj + plan.rise, y0), (xs, y0), (xs + abs(yr - y0), yr), (xr - rp, yr)]
        # the turn down: the pair's left line (DP) is outside it, so its chamfer starts sooner;
        # the two diagonals stay p apart
        xv = xt - s * p / 2              # this line's x on the way down (DP right of the centre)
        c = 0.5 + (0.234 if name == "DP" else 0.0) * (p / 0.4)
        b = [(xr + rp, yr), (xr + rp + 0.5, yr), (xr + rp + 0.5 + abs(yr - y0), y0),
             (xv - c, y0), (xv, y0 + c)]
        # down to the ESD part's pins (1 DP and 3 DM, then 6 and 4: U202 at 270, pins +-0.95)
        # (the SOT-23-6's pads, 1.475 mm long, centred 1.1375 mm from its centre line, so its pad
        # rows end 1.875 mm either side; each line is straight for 0.5 mm beyond them, clear of the
        # middle pins 2 and 5)
        xe = xt - s * 0.95
        ytop, ybot = ye - 1.875 - 0.5, ye + 1.875 + 0.5
        spread = abs(xe - xv)
        b += [(xv, ytop - spread), (xe, ytop), (xe, ybot)]
        # then to the receptacle: DP to A6 (J202 x - 0.25), DM to B7 (x - 0.75)
        xj = xt + 0.5 + (-0.25 if name == "DP" else -0.75)
        conv = abs(xe - xj)
        b += [(xj, ybot + conv), (xj, jy)]
        lines[name] = (a, b)
    # match: a bump outward on the shorter line, on its way down, before the ESD part
    length = {k: polyline_length(a) + polyline_length(b) for k, (a, b) in lines.items()}
    short = min(length, key=length.get)
    d = abs(length["DP"] - length["DM"])
    if d > 1e-4:
        a_, b_ = lines[short]
        s = -1 if short == "DP" else +1
        xv = b_[4][0]
        out = -s  # outward: DP to the right (+x), DM to the left
        amp = d / (2 * (math.sqrt(2) - 1))
        y_start = b_[4][1] + 1.0
        bump = [(xv, y_start), (xv + out * amp, y_start + amp), (xv + out * amp, y_start + amp + 0.3),
                (xv, y_start + 2 * amp + 0.3)]
        b_ = b_[:5] + bump + b_[5:]
        lines[short] = (a_, b_)
        length[short] = polyline_length(a_) + polyline_length(b_)
    nets = {"DP": ("MCU_USB_DP", "USB_DP"), "DM": ("MCU_USB_DM", "USB_DM")}
    for name, (a, b) in lines.items():
        for net, pts in zip(nets[name], (a, b)):
            for u, v in zip(pts, pts[1:]):
                if math.dist(u, v) > 1e-6:
                    assert cu.seg_ok(net, "F.Cu", w, u, v), f"USB {name}: {net} {u}->{v} does not clear"
                    cu.add_seg(net, "F.Cu", w, u, v)
    # The receptacle's second row (B6 for DP, A7 for DM) joins its first: DP round the front of A7,
    # DM round the back of A6, under the receptacle's body.
    jx = xt + 0.5
    yf, yb = jy - pad_half - 0.35, jy + pad_half + 0.35
    for net, pts in (("USB_DP", [(jx - 0.25, yf), (jx + 0.75, yf), (jx + 0.75, jy)]),
                     ("USB_DM", [(jx - 0.75, jy), (jx - 0.75, yb), (jx + 0.25, yb), (jx + 0.25, jy)])):
        for u, v in zip(pts, pts[1:]):
            assert cu.seg_ok(net, "F.Cu", w, u, v), f"USB join: {net} {u}->{v} does not clear"
            cu.add_seg(net, "F.Cu", w, u, v)
    return length


# -- the TPS65131 ----------------------------------------------------------------------------------
def boost_pins(cu: Copper, at3) -> None:
    """U104's (TPS65131, QFN-24 at 0.5 mm, rotation 0) pins that Task 15b's trials left open, joined
    here: +14V's pin 23 by a stub straight up into its F.Cu fill (gen_pcb.switcher_fills), so the fill
    meets a track and not a 0.25 mm pin by a spoke; and P14_VIN's pins 8 and 10 to each other, round
    the tip of GND's pin 9 between them, so the router has one place to reach them both."""
    cx, cy, rot = at3
    assert rot == 0, "U104's pins are drawn for rotation 0"
    w = 0.25  # the pins' width, and board_rules' POWER neck at U104
    tip = cy + 1.99 + 0.3875  # the bottom row's outer ends
    paths = {"+14V": [(cx - 0.75, cy - 1.99), (cx - 0.75, cy - 3.0)],
             "P14_VIN": [(cx - 0.75, cy + 1.99), (cx - 0.75, tip + 0.5), (cx + 0.25, tip + 0.5), (cx + 0.25, cy + 1.99)]}
    for net, pts in paths.items():
        for a, b in zip(pts, pts[1:]):
            assert cu.seg_ok(net, "F.Cu", w, a, b), f"U104: {net} {a}->{b} does not clear"
            cu.add_seg(net, "F.Cu", w, a, b)


def power_joins(cu: Copper, joins: list[tuple[str, list[tuple[float, float]], float]], clear: float = CLEAR) -> None:
    """Short tracks between pads the placement already decides (the boost/inverter's inductor, diode
    and divider; the LDOs' two input pins), each (net, points, width), so the router, which reads no
    F.Cu fill as a join and narrows a track entering a pin narrower than its class, has nothing left
    to lay there (Task 15b's trials' and Task 15c's first trials' narrow tracks)."""
    for net, pts, width in joins:
        for a, b in zip(pts, pts[1:]):
            assert cu.seg_ok(net, "F.Cu", width, a, b, clear), f"{net} {a}->{b} does not clear"
            cu.add_seg(net, "F.Cu", width, a, b)


def ldo_inputs(pads: list[Pad], ref: str, neck: float, width: float, gap: float = 0.6) -> list:
    """The TPS7A49/TPS7A30's input pins 5 and 8 (rotation 0, on its right), joined by a bar `gap`
    beyond their tips: each pin out to the bar at the part's neck (its pins stand 0.14 mm apart), the
    bar at the class's width."""
    p5, p8 = (next(q for q in pads if q.ref == ref and q.num == n) for n in ("5", "8"))
    assert p5.net == p8.net and abs(p5.x - p8.x) < 1e-6
    x = p5.x + p5.w / 2 + gap
    return [(p5.net, [(p5.x, p5.y), (x, p5.y)], neck), (p8.net, [(p8.x, p8.y), (x, p8.y)], neck),
            (p5.net, [(x, p5.y), (x, p8.y)], width)]


def escapes(cu: Copper, pads: list[Pad]) -> list[str]:
    """Lay as copper the rays of these pads (signal_rays()) whose pins have no generated copper yet: a
    straight stub out of each signal pin, so that no router track or via crowds a pin's own way out
    (Task 15c's trial 4 left the booth header's pin 7 ringed by its own GND). Returns the pins it could
    not lay, as REF.PIN."""
    at = {(round(p.x, 4), round(p.y, 4)): p for p in pads}
    skipped = []
    for net, layer, w, a, b in list(cu.rays):
        p = at.get((round(a[0], 4), round(a[1], 4)))
        if p is None or p.net != net:
            continue
        if any(s[0] == net and min(math.dist(s[3], a), math.dist(s[4], a)) < 0.5 for s in cu.segs):
            continue  # joined already (the supplies inside the ring, the USB pair)
        cu.rays.remove((net, layer, w, a, b))
        if cu.seg_ok(net, layer, w, a, b):
            cu.add_seg(net, layer, w, a, b)
        else:
            skipped.append(f"{p.ref}.{p.num}")
    return skipped

