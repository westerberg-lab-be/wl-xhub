"""Core 0's work per frame inside 20 µs with the chosen R (plan "Speeds and other figures"; Task 18).

The hub's firmware raises a spare pin while core 0 works on a frame (Task 16); the scope measures
each high time. Input: a CSV with a column `busy_ns`, one row per frame, at least 50,000 rows (one
second of frames, a builder's call, UNVERIFIED); `--r` names the oversampling ratio in use (design
§6). Pass: the longest is under one frame period, 20 µs (§8: 50,000 frames a second). The median
and the 99.9th percentile (nearest rank) are recorded with it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

FRAME_NS = 20_000.0  # §8: one frame period at 50,000 frames a second
MIN_FRAMES = 50_000  # UNVERIFIED: the builder's call


def analyze(path, r: int) -> bench.Outcome:
    d = bench.read_csv(path, ["busy_ns"])["busy_ns"]
    if len(d) < MIN_FRAMES:
        raise bench.Refused(f"{len(d)} frames, fewer than {MIN_FRAMES}")
    worst, p = float(d.max()), bench.percentile(d, 99.9)
    values = {"max_ns": worst, "p999_ns": p, "median_ns": float(np.median(d))}
    lines = [f"{len(d)} frames at R = {r}", f"core 0 per frame: median {np.median(d):.0f} ns, 99.9th percentile "
             f"{p:.0f} ns, longest {worst:.0f} ns ({worst / FRAME_NS:.1%} of a frame)"]
    failures = [f"the longest frame's work, {worst:.0f} ns, is not under {FRAME_NS:.0f} ns"] if worst >= FRAME_NS else []
    limits = [f"every frame's work under {FRAME_NS / 1000:g} µs (plan, Speeds table; §8)",
              f"at least {MIN_FRAMES} frames (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="csv")
    ap.add_argument("--r", type=int, choices=[2, 3, 4], required=True, help="the mic oversampling ratio (§6)")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "frame_budget", "core 0's frame budget", "plan Speeds table, §6", a,
                        [a.csv], lambda: analyze(a.csv, a.r))


if __name__ == "__main__":
    sys.exit(main())
