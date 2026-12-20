"""L3, a pulled fiber (design §13 stage 3): the sentinel on all 9 of the board's outputs within
5 ms of pulling a fiber, and recovery on reconnecting it.

One run per fiber pulled. The NI (or a scope) records the board's nine outputs: a CSV with columns
`t_s` and `out0` to `out8`, volts. `--pulled-at` and `--reconnected-at` give the two moments in
the CSV's seconds. An output is at the sentinel when it reads −4.90 V or below (design §11, §14).
For each output the script finds the first sample at or after the pull from which it stays at the
sentinel until the reconnection, and the first sample after the reconnection that leaves it.
Pass: every output reaches the sentinel within 5 ms of the pull (§8.3, §13 L3) and every one
recovers. The recovery time is recorded; §13 sets no limit on it.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

WITHIN_S = 5e-3  # §13 L3, §8.3: sentinel on all 9 within 5 ms
OUTPUTS = [f"out{k}" for k in range(9)]


def analyze(path, pulled_at: float, reconnected_at: float) -> bench.Outcome:
    c = bench.read_csv(path, ["t_s"] + OUTPUTS)
    t = c["t_s"]
    if not (t[0] <= pulled_at < reconnected_at < t[-1]):
        raise bench.Refused(f"the pull ({pulled_at:g} s) and the reconnection ({reconnected_at:g} s) must lie "
                            f"in the record ({t[0]:g}-{t[-1]:g} s), in that order")
    if reconnected_at - pulled_at < WITHIN_S:
        raise bench.Refused("the fiber was out less than 5 ms: the sentinel could not be judged")
    lines, failures, values = [f"{len(t)} samples, {t[0]:g}-{t[-1]:g} s; pulled at {pulled_at:g} s, "
                                f"reconnected at {reconnected_at:g} s"], [], {"to_sentinel_s": [], "recovered_s": []}
    out_span = (t >= pulled_at) & (t < reconnected_at)
    for name in OUTPUTS:
        v = c[name]
        at = np.nonzero(out_span)[0]
        bad = at[v[at] > bench.SENTINEL_BAND_V]
        first = at[0] if not len(bad) else bad[-1] + 1
        reached = first <= at[-1]
        dt = float(t[first] - pulled_at) if reached else float("inf")
        after = np.nonzero((t >= reconnected_at) & (v > bench.SENTINEL_BAND_V))[0]
        rec = float(t[after[0]] - reconnected_at) if len(after) else float("inf")
        values["to_sentinel_s"].append(dt)
        values["recovered_s"].append(rec)
        held = f"sentinel {dt * 1e3:.3f} ms after the pull" if reached else "never held the sentinel"
        back = f"recovered {rec * 1e3:.3f} ms after reconnecting" if len(after) else "never recovered"
        lines.append(f"{name}: {held}; {back}")
        if dt > WITHIN_S:
            failures.append(f"{name}: no sentinel within {WITHIN_S * 1e3:g} ms of the pull")
        if not len(after):
            failures.append(f"{name}: did not recover after reconnecting")
    limits = [f"all 9 outputs at ≤ {bench.SENTINEL_BAND_V} V within {WITHIN_S * 1e3:g} ms (§13 L3, §8.3, §11); "
              "recovery on reconnect (§13 L3), its time recorded"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="csv")
    ap.add_argument("--fiber", default="not named", help="which fiber was pulled")
    ap.add_argument("--pulled-at", type=float, required=True, help="seconds, in the CSV's time")
    ap.add_argument("--reconnected-at", type=float, required=True, help="seconds, in the CSV's time")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "l3", f"pulled fiber ({a.fiber})", "§13 L3", a, [a.csv],
                        lambda: analyze(a.csv, a.pulled_at, a.reconnected_at))


if __name__ == "__main__":
    sys.exit(main())
