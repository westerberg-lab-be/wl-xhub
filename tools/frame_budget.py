"""Core 0's work per frame inside 20 µs with the chosen R (plan "Speeds and other figures"; Task 18).

The hub's firmware holds a pin high while core 0 works on a tick and low while it only waits for the
ADC's record (`firmware/hub/src/busy.rs`): EXP_SCLK, at the expansion header J601, pin 3, beside ground at
pin 4. **Every tick gives two high times,** before the wait and after it, and the work is their sum. The
wait is not work: core 0 that falls behind finds the next record there already and waits less.

Input: a CSV with a column `high_ns`, the width of every high time, one row each, in the order they came,
from at least 50,000 frames (one second, a builder's call, UNVERIFIED), so 100,000 rows; a capture in
segments will do, as long as no pulse inside a segment is left out. `--r` names the oversampling ratio in
use (design §6).

The script adds each row to the next, and never asks which of the two is a frame's first: every frame's
own sum is among these, and a sum across two frames holds the same two kinds of high time. **What a scope
misses can only make the result worse, never better:** a short high time not seen puts two long ones side
by side, and a wait not seen is counted as work. Pass: the longest sum is under one frame period, 20 µs
(§8: 50,000 frames a second). The median and the 99.9th percentile (nearest rank) are recorded with it.
Not in it: core 0 noticing the tick, a few register reads before the pin rises.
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
    high = bench.read_csv(path, ["high_ns"])["high_ns"]
    if len(high) < 2 * MIN_FRAMES:
        raise bench.Refused(f"{len(high)} high times, two a frame: fewer than {MIN_FRAMES} frames")
    if not np.all(high > 0):  # NaN too
        raise bench.Refused("a high time that is not above 0 ns")
    d = high[:-1] + high[1:]
    worst, p = float(d.max()), bench.percentile(d, 99.9)
    values = {"max_ns": worst, "p999_ns": p, "median_ns": float(np.median(d))}
    lines = [f"{len(high)} high times, two a frame, at R = {r}",
             f"core 0's work per frame, the wait for the ADC left out: median {np.median(d):.0f} ns, 99.9th "
             f"percentile {p:.0f} ns, longest {worst:.0f} ns ({worst / FRAME_NS:.1%} of a frame)"]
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
