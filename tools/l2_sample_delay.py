"""L2, tick-to-sample delay and jitter (design §13 stage 3, §6): per unit, the delay from the tick
byte's start edge at the hub's receiver to CONVST, and its jitter against the 10 ns rms TARGET.

The scope measures each tick: a CSV with a column `delay_ns`, one row per tick, at least 10⁴ rows
(the count A4 and L4 use, a builder's call here, UNVERIFIED). The script reports the mean delay,
rounded to whole ns, for the unit block (`tools/unit_block.py --delay`) and slow-word sub-slot 4,
and the jitter as the standard deviation, passing when it is at most 10 ns (§6 TARGET).
The CONVST spacing behind backlog XH-012 is read from the same scope, not by this script.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

JITTER_NS = 10.0  # §6: sample-instant jitter against the tick edge ≤ 10 ns rms, TARGET
MIN_TICKS = 10_000  # UNVERIFIED: the builder's call


def analyze(path) -> bench.Outcome:
    d = bench.read_csv(path, ["delay_ns"])["delay_ns"]
    if len(d) < MIN_TICKS:
        raise bench.Refused(f"{len(d)} ticks, fewer than {MIN_TICKS}")
    mean, jitter = float(np.mean(d)), float(np.std(d))
    values = {"delay_ns": round(mean), "jitter_ns": jitter}
    lines = [f"{len(d)} ticks", f"tick-to-sample delay {mean:.2f} ns (for the unit block and sub-slot 4: "
             f"{round(mean)} ns)", f"jitter {jitter:.2f} ns rms; range {d.min():.1f}-{d.max():.1f} ns"]
    failures = [f"jitter {jitter:.2f} ns rms, above {JITTER_NS:g} ns"] if jitter > JITTER_NS else []
    limits = [f"jitter ≤ {JITTER_NS:g} ns rms (§6 TARGET)", f"at least {MIN_TICKS} ticks (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="csv")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "l2", "tick-to-sample delay", "§13 L2, §6", a, [a.csv],
                        lambda: analyze(a.csv))


if __name__ == "__main__":
    sys.exit(main())
