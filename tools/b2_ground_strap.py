"""B2, the grounding strap (design §13 stage 5, §11): the neural recording's noise with the strap
open against closed.

Two CSV exports from the neural recording system, one per condition, each with a column `uV`: the
same channel's trace in µV over a quiet stretch. The script gives each trace's rms (the mean
removed) and the change, closed against open, in dB. Each trace must hold at least 10,000 samples
(a builder's call, UNVERIFIED). §13 sets no limit: the verdict is MEASURED.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

MIN_SAMPLES = 10_000  # UNVERIFIED: the builder's call


def analyze(open_path, closed_path) -> bench.Outcome:
    out, values = [], {}
    for name, path in (("open", open_path), ("closed", closed_path)):
        x = bench.read_csv(path, ["uV"])["uV"]
        if len(x) < MIN_SAMPLES:
            raise bench.Refused(f"strap {name}: {len(x)} samples, fewer than {MIN_SAMPLES}")
        values[f"{name}_uV"] = bench.rms(x - np.mean(x))
        out.append(f"strap {name}: {values[f'{name}_uV']:.3f} µV rms over {len(x)} samples")
    if values["open_uV"] <= 0:
        raise bench.Refused("the open trace is flat: nothing to compare against")
    values["change_db"] = 20 * math.log10(max(values["closed_uV"], 1e-30) / values["open_uV"])
    out.append(f"closed against open: {values['change_db']:+.2f} dB")
    return bench.Outcome(bench.MEASURED, out, [], values, ["none in §13 B2: recorded"])


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="strap_open")
    ap.add_argument("strap_closed", help="the CSV with the strap closed")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "b2", "grounding strap", "§13 B2, §11", a, [a.strap_open, a.strap_closed],
                        lambda: analyze(a.strap_open, a.strap_closed))


if __name__ == "__main__":
    sys.exit(main())
