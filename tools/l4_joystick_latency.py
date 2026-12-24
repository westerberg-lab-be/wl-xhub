"""L4, joystick and lever latency (design §13 stage 3, §5.3, §5.6): a step at the joystick's BNC,
and at the lever's input, to the board's DAC settled, at least 10⁴ steps each; the 99.9th
percentile against 100 µs (TARGET).

The scope measures each step: a CSV with a column `latency_us`, one row per step. `--input` names
which input was stepped (one run per input). The percentile is the nearest-rank one
(`bench.percentile`). Pass: at least 10⁴ steps and the 99.9th percentile at most 100 µs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

LIMIT_US = 100.0  # §5.3, §5.6: ≤ 100 µs at the 99.9th percentile, TARGET
PCT = 99.9
MIN_STEPS = 10_000  # §13 L4: ≥ 10⁴ steps each


def analyze(path) -> bench.Outcome:
    d = bench.read_csv(path, ["latency_us"])["latency_us"]
    if len(d) < MIN_STEPS:
        raise bench.Refused(f"{len(d)} steps, fewer than {MIN_STEPS} (§13 L4)")
    p = bench.percentile(d, PCT)
    values = {"p999_us": p, "median_us": float(np.median(d)), "max_us": float(d.max())}
    lines = [f"{len(d)} steps", f"99.9th percentile {p:.2f} µs; median {np.median(d):.2f} µs; "
             f"largest {d.max():.2f} µs"]
    failures = [f"99.9th percentile {p:.2f} µs, above {LIMIT_US:g} µs"] if p > LIMIT_US else []
    limits = [f"≤ {LIMIT_US:g} µs at the {PCT}th percentile (§5.3, §5.6 TARGET), over ≥ {MIN_STEPS} steps (§13 L4)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="csv")
    ap.add_argument("--input", choices=["joystick-x", "joystick-y", "lever"], default="joystick-x",
                    help="the input stepped")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "l4", f"latency, {a.input}", "§13 L4", a, [a.csv],
                        lambda: analyze(a.csv))


if __name__ == "__main__":
    sys.exit(main())
