"""A5, the ambient sensor against the lamps (design §13 stage 2, first unit): in the dark booth,
the reading with the 850 nm eye lamp and the 940 nm behavior lamps on, at session strength,
against all lamps off. Pass: a change of at most one resolution step at the conversion time in
use, or 1 % of the reading if larger (§13 A5 [call]). A failure goes to the PI, since the OPT4001
was chosen on this condition.

The stand-in records with `tools/standin.py record --test a5` (the ambient channel and the slow
word). The reading is the sensor's raw result from the slow word, sub-slots 14 and 15 (exponent
and 20-bit mantissa, §8.4), in lux = mantissa · 2^exponent · 437.5e-6 (SBOS993A eq. 6, p. 19, as
`firmware/core/src/ambient.rs` reads it); the conversion time in use is sub-slot 16's field. A
steps file (JSON) says when the lamps were off and on, seconds from the run's first frame:

    {"steps": [{"from_s": 0, "to_s": 10, "lamps": "off"}, {"from_s": 12, "to_s": 22, "lamps": "on"}]}

Each "on" segment's mean reading is compared with the mean of all "off" segments. The resolution
step at a conversion-time field f is taken as 437.5e-6 lux · 2^(11 − f): SBOS993A Table 8-6 gives
0.056 lux at 6.5 ms (f = 4) and the design 0.0035 lux at 100 ms (f = 8, §5.5), and the formula
gives both; its other fields are ARITH from that pattern, UNVERIFIED. Each segment must be at
least 1 s (a builder's call, UNVERIFIED).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

AMBIENT = 7
LUX_PER_COUNT = 437.5e-6  # SBOS993A eq. 6 (firmware/core/src/ambient.rs)
CHANGE_PCT = 1.0  # §13 A5
MIN_SEGMENT_S = 1.0  # UNVERIFIED: the builder's call


def step_lux(field: int) -> float:
    """The resolution step at a conversion-time field (see the description)."""
    if not 0 <= field <= 11:
        raise bench.Refused(f"conversion-time field {field} is not one the OPT4001 defines")
    return LUX_PER_COUNT * 2 ** (11 - field)


def readings(run: bench.Run) -> tuple[np.ndarray, np.ndarray]:
    """Each raw result the slow word carried: the time of its sub-slot 15 and its lux."""
    rows14, w14 = run.slow_series(14)
    at = {int(r): int(w) for r, w in zip(rows14, w14)}
    rows15, w15 = run.slow_series(15)
    t, lux = [], []
    for r, w in zip(rows15, w15):
        lo = at.get(int(r) - 1)
        if lo is None:
            continue
        mantissa = (int(w) & 0xF) << 16 | lo
        exponent = int(w) >> 4 & 0xF
        t.append(run.t()[r])
        lux.append(mantissa * 2.0 ** exponent * LUX_PER_COUNT)
    return np.array(t), np.array(lux)


def analyze(path, steps_path) -> bench.Outcome:
    run = bench.load_unbroken(path, MIN_SEGMENT_S, "one segment", channels=(AMBIENT,), slow=True)
    try:
        steps = json.loads(Path(steps_path).read_text(encoding="utf-8"))["steps"]
    except (OSError, ValueError, KeyError) as e:
        raise bench.Refused(f"the steps file cannot be read: {e}") from e
    _, fields = run.slow_series(16)
    if not len(fields):
        raise bench.Refused("no sub-slot 16 in the run: the conversion time in use is unknown")
    field_set = sorted({int(f) & 0xF for f in fields})
    if len(field_set) != 1:
        raise bench.Refused(f"the conversion time changed during the run (fields {field_set})")
    step = step_lux(field_set[0])
    t, lux = readings(run)
    means = {"off": [], "on": []}
    for s in steps:
        if s.get("lamps") not in means:
            raise bench.Refused(f"a step whose lamps are neither off nor on: {s}")
        bench.segment(run, s["from_s"], s["to_s"], MIN_SEGMENT_S, f"segment {s}")
        sel = (t >= s["from_s"]) & (t < s["to_s"])
        if not np.any(sel):
            raise bench.Refused(f"no ambient reading in segment {s}")
        means[s["lamps"]].append(float(np.mean(lux[sel])))
    if not means["off"] or not means["on"]:
        raise bench.Refused("the steps need lamps off and lamps on (§13 A5)")
    off = float(np.mean(means["off"]))
    allowed = max(step, CHANGE_PCT / 100 * off)
    lines = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken",
             f"conversion-time field {field_set[0]}: one step {step:.4g} lux",
             f"lamps off: {off:.4f} lux (mean of {len(means['off'])} segments)"]
    failures, values = [], {"off_lux": off, "allowed_lux": allowed, "changes_lux": []}
    for m in means["on"]:
        change = m - off
        values["changes_lux"].append(change)
        lines.append(f"lamps on: {m:.4f} lux, a change of {change:+.4f} lux (allowed ±{allowed:.4g})")
        if abs(change) > allowed:
            failures.append(f"lamps on change the reading by {change:+.4f} lux, more than {allowed:.4g}: "
                            "goes to the PI (§13 A5)")
    limits = [f"a change ≤ one resolution step or {CHANGE_PCT:g} % of the reading, whichever is larger (§13 A5)",
              "one step = 437.5e-6 lux · 2^(11 − field) (SBOS993A Table 8-6 at fields 4 and 8; others "
              "UNVERIFIED)", f"each segment ≥ {MIN_SEGMENT_S:g} s (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--steps", required=True, help="the steps file (JSON, see the description)")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "a5", "ambient sensor against the lamps", "§13 A5", a,
                        [a.recording, a.steps], lambda: analyze(a.recording, a.steps))


if __name__ == "__main__":
    sys.exit(main())
