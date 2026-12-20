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
    def _pads_ok(self, net, pts, reach, layer, via: bool) -> bool:
        d = self.field.dist(pts).min(0) - reach  # per pad, the nearest approach of the copper
        for i in np.nonzero(d < CLEAR - EPS)[0]:
            p = self.field.pads[i]
            on_layer = (not p.smd) or layer in (None, "F.Cu")
            if not on_layer:
                continue
            if p.net != net or p.net is None:
                return False
            if via and d[i] < SAME_NET_PAD:
                return False
        return True

    def _items_ok(self, net, pts, reach, layer, hole=0.0, hx=None, hy=None) -> bool:
        lo, hi = pts.min(0) - reach - 1.0, pts.max(0) + reach + 1.0  # only what lies near
        for vnet, x, y, dia, drill in self.vias:
            if vnet == net and not hole or not (lo[0] - dia <= x <= hi[0] + dia and lo[1] - dia <= y <= hi[1] + dia):
                continue
            dd = np.hypot(pts[:, 0] - x, pts[:, 1] - y).min()
            if vnet != net and dd - reach - dia / 2 < CLEAR - EPS:
                return False
            if hole and math.hypot(hx - x, hy - y) - hole / 2 - drill / 2 < HOLE_GAP:
                return False
        for items, need in ((self.segs, CLEAR), (self.rays, board_rules.CLEARANCE)):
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

    def via_ok(self, net, x, y, dia, drill) -> bool:
        pts = np.array([[x, y]])
        return (self._pads_ok(net, pts, dia / 2, None, True)
                and self._items_ok(net, pts, dia / 2, None, drill, x, y))

    def seg_ok(self, net, layer, w, a, b) -> bool:
        pts = samples(a, b)
        return self._pads_ok(net, pts, w / 2, layer, False) and self._items_ok(net, pts, w / 2, layer)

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
SMALL_VIA = board_rules.SMALL_VIA  # (diameter, drill): beside fine-pitch pins


def stub_width(net: str, pad: Pad) -> float:
    """A stub as wide as its net's class, or as its pad where the pad is narrower (the class's neck
    at that part, board_rules.NECKS, must allow it)."""
    cls = board_rules.net_class("hub", net)
    width = board_rules.CLASSES["hub"][cls][0] if cls else board_rules.TRACK["hub"]
    width = min(width, 0.4)
    short = min(pad.w, pad.h)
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


def plane_via(cu: Copper, pad: Pad, net: str, where, fine: bool, centre, region_ok, inward: bool = False) -> bool:
    """Lay one via for `pad` to its plane and the track that joins them; False if none fits.
    `where(x, y)` says whether the net's plane lies under that spot; `fine` keeps the via on the
    pad's outward axis (a fine-pitch part, whose neighbours escape the same way), or with `inward` on
    the same axis turned in, under the part's body."""
    dia, drill = SMALL_VIA if fine else VIA
    w = stub_width(net, pad)
    reach = max(pad.w, pad.h) / 2
    if fine:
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


def mcu_power(cu: Copper, mcu_nets: dict, at3) -> dict:
    """The RP2354A's supply pins (see the module's text). Returns {pin: how it was joined}."""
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

    # +1V1: a via inside the ring at each pin, and a ring on In2.Cu under the part joining them.
    ring = 1.3
    ends = []
    for n in sorted(n for n, net in ((int(k), v) for k, v in mcu_nets.items() if k.isdigit()) if net == "+1V1"):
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


def usb_parts(mcu_at, plan: UsbPlan) -> dict:
    """The places of the parts on the pair: the resistors, U202 and J202."""
    cx, cy, rot = mcu_at
    assert rot == 270, "the USB pair is drawn for U201 at rotation 270"
    yc = cy + 0.6  # between pins 52 (cy + 0.4) and 51 (cy + 0.8)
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
    x1 = cx + 4.6
    xr = plan.x_res
    rp = 0.51  # the 0402's pad centres from its own
    xt, ye = plan.x_turn, plan.y_esd
    jy = plan.y_j202 - 3.68  # J202's pad row (its footprint's pads, at rotation 0)
    pad_half = 1.15 / 2
    lines = {}
    for name, s in (("DP", -1), ("DM", +1)):
        y0 = yc + s * p / 2
        yr = places[f"R_{name}"][1]
        a = [pin[52 if name == "DP" else 51], (x1, y0), (x1 + abs(yr - y0), yr), (xr - rp, yr)]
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


def power_joins(cu: Copper, joins: list[tuple[str, list[tuple[float, float]], float]]) -> None:
    """Short tracks between pads the placement already decides (the boost/inverter's inductor, diode
    and divider; the LDOs' two input pins), each (net, points, width), so the router, which reads no
    F.Cu fill as a join and narrows a track entering a pin narrower than its class, has nothing left
    to lay there (Task 15b's trials' and Task 15c's first trials' narrow tracks)."""
    for net, pts, width in joins:
        for a, b in zip(pts, pts[1:]):
            assert cu.seg_ok(net, "F.Cu", width, a, b), f"{net} {a}->{b} does not clear"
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

