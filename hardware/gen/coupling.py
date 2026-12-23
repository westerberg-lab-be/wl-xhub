"""Where a noisy trace runs beside a sensitive one (Task 15j, hardware review 5's I-1).

    python3 hardware/gen/coupling.py [BOARD.kicad_pcb]     # the hub's committed board by default

Reads a board file and, for board_rules.py's NOISY and SENSITIVE nets, adds up the length of each
sensitive track that lies nearer than COUPLE_MM (copper edge to copper edge) to a track, via or fill of each noisy
net: on the same layer, and on the next signal layer wherever no plane's copper lies between the two (over the
grounds' split, or a cut-out). A pair whose run is longer than its group allows is a finding. The limits
and where they come from stand in board_rules.py only.

Pads are left out: they stand where the parts do, and a part's own pins cannot be moved apart.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_rules  # noqa: E402

STEP = 0.05  # mm between the points a track is sampled at
SIGNAL_LAYERS = ("F.Cu", "In2.Cu", "B.Cu")
# the layers whose copper shields each pair of neighboring signal layers: any one of them is enough
BETWEEN = {frozenset(("F.Cu", "In2.Cu")): ("In1.Cu",), frozenset(("In2.Cu", "B.Cu")): ("In3.Cu", "In4.Cu")}


def _to_segment(p: np.ndarray, a, z) -> np.ndarray:
    a, d = np.array(a, float), np.array(z, float) - np.array(a, float)
    n = d @ d
    u = np.clip((p - a) @ d / n, 0, 1) if n else np.zeros(len(p))
    return np.hypot(*(p - a - u[:, None] * d).T)


def _inside(poly: np.ndarray, p: np.ndarray) -> np.ndarray:
    x1, y1 = poly[:, 0], poly[:, 1]
    x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
    x, y = p[:, 0][:, None], p[:, 1][:, None]
    cross = (y1 > y) != (y2 > y)
    at = x1 + (y - y1) * (x2 - x1) / np.where(y2 == y1, 1.0, y2 - y1)
    return (cross & (x < at)).sum(1) % 2 == 1


def _to_poly(p: np.ndarray, poly: np.ndarray) -> np.ndarray:
    d = np.min([_to_segment(p, a, z) for a, z in zip(poly, np.roll(poly, -1, 0))], axis=0)
    return np.where(_inside(poly, p), 0.0, d)


def _shielded(p: np.ndarray, layers, zones) -> np.ndarray:
    """Which points have a fill's copper on any of `layers`."""
    out = np.zeros(len(p), bool)
    for z in zones:
        for layer, poly in z["fill"]:
            if layer in layers and z["net"]:
                lo, hi = poly.min(0), poly.max(0)
                near = ~out & np.all((p >= lo) & (p <= hi), axis=1)
                if near.any():
                    out[near] = _inside(poly, p[near])
    return out


def runs(b: dict, nets_a, nets_b, within: float) -> dict[tuple[str, str, str], tuple[float, float, tuple]]:
    """(net of `nets_a`, net of `nets_b`, layers) -> (mm of the first within `within` of the second, the
    least spacing, the point it is at). `b`: tracks, vias and zones as tests/test_layout.py's board() reads."""
    tracks: dict[tuple[str, str], list] = {}
    for net, layer, w, a, z in b["tracks"]:
        tracks.setdefault((net, layer), []).append((w, a, z))
    fills: dict[tuple[str, str], list] = {}
    for zone in b["zones"]:
        for layer, poly in zone["fill"]:
            if zone["net"] in nets_b:
                fills.setdefault((zone["net"], layer), []).append(poly)
    out: dict = {}
    for na in nets_a:
        for la in SIGNAL_LAYERS:
            for w, a, z in tracks.get((na, la), []):
                length = math.dist(a, z)
                if not length:
                    continue
                k = max(1, math.ceil(length / STEP))
                u = ((np.arange(k) + 0.5) / k)[:, None]
                p = np.array(a) + u * (np.array(z) - np.array(a))
                lo, hi = p.min(0) - within - w, p.max(0) + within + w
                for nb in nets_b:
                    if nb == na:
                        continue
                    for lb in SIGNAL_LAYERS:
                        if lb != la and frozenset((la, lb)) not in BETWEEN:
                            continue
                        gap = np.full(k, np.inf)
                        for w2, a2, z2 in tracks.get((nb, lb), []):
                            if (min(a2[0], z2[0]) - w2 <= hi[0] and max(a2[0], z2[0]) + w2 >= lo[0]
                                    and min(a2[1], z2[1]) - w2 <= hi[1] and max(a2[1], z2[1]) + w2 >= lo[1]):
                                gap = np.minimum(gap, _to_segment(p, a2, z2) - (w + w2) / 2)
                        for poly in fills.get((nb, lb), []):
                            if np.all(poly.min(0) <= hi) and np.all(poly.max(0) >= lo):
                                gap = np.minimum(gap, _to_poly(p, poly) - w / 2)
                        if lb == la:  # a via stands on every layer: counted once
                            for v in b["vias"]:
                                if v["net"] == nb and lo[0] - v["d"] <= v["x"] <= hi[0] + v["d"] \
                                        and lo[1] - v["d"] <= v["y"] <= hi[1] + v["d"]:
                                    gap = np.minimum(gap, np.hypot(*(p - (v["x"], v["y"])).T) - (v["d"] + w) / 2)
                        near = gap < within - 1e-6
                        if lb != la and near.any():
                            near &= ~_shielded(p, BETWEEN[frozenset((la, lb))], b["zones"])
                        if near.any():
                            i = int(np.argmin(np.where(near, gap, np.inf)))
                            key = (na, nb, la if la == lb else f"{la} and {lb}, no plane between")
                            mm, least, where = out.get(key, (0.0, np.inf, None))
                            if gap[i] < least:
                                least, where = float(max(gap[i], 0.0)), (round(float(p[i][0]), 2), round(float(p[i][1]), 2))
                            out[key] = (mm + near.sum() * length / k, least, where)
    return out


def findings(b: dict, board: str = "hub") -> list[str]:
    """Every pair whose run, over all its layers, is longer than its group allows, longest first."""
    noisy = {n: g for g, nets in board_rules.NOISY[board].items() for n in nets}
    out = []
    for group, (nets, allowed) in board_rules.SENSITIVE[board].items():
        pairs: dict = {}
        for (na, nb, where), r in runs(b, nets, tuple(noisy), board_rules.COUPLE_MM).items():
            if (na, nb) not in board_rules.COUPLE_ALLOWED:
                pairs.setdefault((na, nb), {})[where] = r
        for (na, nb), by_layer in pairs.items():
            total = sum(r[0] for r in by_layer.values())
            if total > allowed:
                parts = "; ".join(f"{mm:.1f} mm on {layer}, {least:.2f} mm at the nearest, {at}"
                                  for layer, (mm, least, at) in sorted(by_layer.items()))
                out.append((total, f"{na} ({group}) beside {nb} ({noisy[nb]}): {total:.1f} mm nearer than "
                                   f"{board_rules.COUPLE_MM} mm, {allowed} allowed: {parts}"))
    return [line for _, line in sorted(out, reverse=True)]


def main(argv=None) -> int:
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tests"))
    import test_layout
    path = Path((argv or sys.argv[1:] or [root / "hardware/hub/hub.kicad_pcb"])[0])
    found = findings(test_layout.read_board(path))
    print("\n".join(found) or "no noisy trace runs beside a sensitive one")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
