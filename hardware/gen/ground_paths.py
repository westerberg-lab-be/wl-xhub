#!/usr/bin/env python3
"""How far each IC's and protection part's ground pin runs in copper of its own layer before a via (or a plated hole) takes it
to the ground plane. A long run is an inductance, about 1 nH a millimeter, which a strike's or an edge's current lifts
the part's ground by, and with it whatever else hangs on that run.

    python3 hardware/gen/ground_paths.py [hub|amb|air ...]

Reads the committed boards. The run follows the drawn tracks and passes through other pads on the way; it is measured from
the pin's pad edge to the via's middle. A pad whose own footprint has plated holes of the same net in it, or that a poured zone of
its net covers on its own layer, is at 0: the pour is not measured.
"""

from __future__ import annotations

import heapq
import math
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "tests")]

GROUNDS = ("GND", "AGND")
LAYER = "F.Cu"  # every part of these boards stands on it


def _near(p, a, b) -> tuple[float, float]:
    """(distance from p to the segment a-b, how far along it in mm the nearest point lies)"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n2 = dx * dx + dy * dy
    s = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / n2)) if n2 else 0.0
    return math.dist(p, (a[0] + s * dx, a[1] + s * dy)), s * math.sqrt(n2)


def _half(pad) -> tuple[float, float]:
    w, h = pad["w"] / 2, pad["h"] / 2
    return (h, w) if round(pad["angle"] / 90) % 2 else (w, h)


def _on_pad(p, pad, slack=0.01) -> bool:
    w, h = _half(pad)
    return abs(p[0] - pad["x"]) <= w + slack and abs(p[1] - pad["y"]) <= h + slack


def _touch(pad, a, b) -> tuple[list[int], int]:
    """The steps (of n equal ones from a to b) at which the track's middle line lies in the pad's copper."""
    n = max(1, math.ceil(math.dist(a, b) / 0.05))
    return [k for k in range(n + 1) if _on_pad((a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n), pad)], n


def paths(b: dict, refs=re.compile(r"[UD]\d")) -> dict[tuple[str, str], float]:
    """(reference, pin) -> mm of copper to the nearest via or plated hole; infinite if no track reaches one."""
    out = {}
    for net in GROUNDS:
        tracks = [(a, c, w) for n, layer, w, a, c in b["tracks"] if n == net and layer == LAYER and a != c]
        pads = [(r, q) for r, f in b["fps"].items() for q in f["pads"] if q["net"] == net]
        holes = [(v["x"], v["y"], v["d"] / 2) for v in b["vias"] if v["net"] == net]
        holes += [(q["x"], q["y"], min(q["w"], q["h"]) / 2) for _, q in pads if q["type"] == "thru_hole"]
        # Stations along each track: its ends, every other track's end on it, every pad's two borders on it, every via on it.
        at = [{0.0, math.dist(a, c)} for a, c, _ in tracks]
        joins = []  # (node, node, mm)
        for i, (a, c, w) in enumerate(tracks):
            for j, (a2, c2, w2) in enumerate(tracks):
                if i == j:
                    continue
                for end, s2 in ((a2, 0.0), (c2, math.dist(a2, c2))):
                    d, s = _near(end, a, c)
                    if d < (w + w2) / 2:  # copper on copper
                        at[i].add(s)
                        joins.append((("t", i, s), ("t", j, s2), d))
            for k, (x, y, r) in enumerate(holes):
                d, s = _near((x, y), a, c)
                if d <= r:
                    at[i].add(s)
                    joins.append((("t", i, s), ("hole", k), d))
            for k, (_, q) in enumerate(pads):
                on, n = _touch(q, a, c)
                for m in {on[0], on[-1]} if on else ():
                    s = math.dist(a, c) * m / n
                    at[i].add(s)
                    joins.append((("t", i, s), ("pad", k), 0.0))
        for i, stations in enumerate(at):
            row = sorted(stations)
            joins += [(("t", i, s), ("t", i, t), t - s) for s, t in zip(row, row[1:])]
        for k, (_, q) in enumerate(pads):
            for h, (x, y, _) in enumerate(holes):
                if _on_pad((x, y), q):
                    joins.append((("pad", k), ("hole", h), 0.0))
        near: dict = {}
        for u, v, d in joins:
            near.setdefault(u, []).append((v, d))
            near.setdefault(v, []).append((u, d))
        poured = [np.asarray(ring) for z in b["zones"] if z["net"] == net for layer, ring in z["fill"] if layer == LAYER]
        for k, (ref, q) in enumerate(pads):
            if not refs.match(ref):
                continue
            if any(_inside((q["x"], q["y"]), ring) for ring in poured):
                out[ref, q["num"]] = 0.0
                continue
            best, heap, seen = math.inf, [(0.0, 0, ("pad", k))], set()
            n = 0
            while heap:
                d, _, u = heapq.heappop(heap)
                if u in seen:
                    continue
                seen.add(u)
                if u[0] == "hole":
                    best = d
                    break
                for v, e in near.get(u, ()):
                    n += 1
                    heapq.heappush(heap, (d + e, n, v))
            out[ref, q["num"]] = min(best, out.get((ref, q["num"]), math.inf))
    return out


def _inside(p, ring) -> bool:
    (x0, y0), (x1, y1) = ring.T, np.roll(ring, -1, axis=0).T
    cross = (y0 > p[1]) != (y1 > p[1])
    with np.errstate(divide="ignore", invalid="ignore"):
        return bool(np.sum(cross & (p[0] < x0 + (p[1] - y0) * (x1 - x0) / (y1 - y0))) % 2)


def main(argv=None) -> int:
    from test_layout import board
    for name in (argv or sys.argv[1:]) or ["amb", "air"]:
        for (ref, pin), d in sorted(paths(board(name)).items(), key=lambda kv: -kv[1]):
            print(f"{name} {ref} pin {pin}: {d:.1f} mm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
