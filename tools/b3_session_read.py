"""B3, a full session's record read by wl-xpreproc (design §13 stage 5, §14): the reference
reading of the hub's channels as the NI recorded them, against wl-xpreproc's.

Inputs: the NI's record of the board's nine outputs for the whole session (a CSV with `t_s` and
`out0` to `out8`, volts), and wl-xpreproc's reading of the same session (`--reader`, JSON, its
not-measured spans per channel, seconds in the CSV's time):

    {"channels": {"0": [[from_s, to_s], ...], ..., "8": [...]}}

The reference reading applies the rule wl-xpreproc is asked to (docs/asks/wl-xpreproc.md item 1,
design §14): a sample at −4.90 V or below is "not measured". Each span runs from its first such
sample to the sample after its last. Pass: every channel's spans match wl-xpreproc's, each end
within one sample period. The CSV must hold at least one minute (a builder's call, UNVERIFIED).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

OUTPUTS = [f"out{k}" for k in range(9)]
MIN_S = 60.0  # UNVERIFIED: the builder's call


def nm_spans(t: np.ndarray, v: np.ndarray) -> list:
    """Spans where `v` is at or below the sentinel band."""
    nm = (v <= bench.SENTINEL_BAND_V).astype(np.int8)
    d = np.diff(np.concatenate([[0], nm, [0]]))
    starts, ends = np.nonzero(d == 1)[0], np.nonzero(d == -1)[0]
    step = float(np.median(np.diff(t))) if len(t) > 1 else 0.0
    return [(float(t[a]), float(t[b]) if b < len(t) else float(t[-1] + step)) for a, b in zip(starts, ends)]


def analyze(path, reader_path, minimum_s: float = MIN_S) -> bench.Outcome:
    c = bench.read_csv(path, ["t_s"] + OUTPUTS)
    t = c["t_s"]
    if t[-1] - t[0] < minimum_s:
        raise bench.Refused(f"the record spans {t[-1] - t[0]:.3f} s, less than {minimum_s:g} s")
    if reader_path is None:
        raise bench.Refused("no reading from wl-xpreproc (--reader): nothing to compare")
    try:
        theirs = json.loads(Path(reader_path).read_text(encoding="utf-8"))["channels"]
    except (OSError, ValueError, KeyError) as e:
        raise bench.Refused(f"wl-xpreproc's reading cannot be read: {e}") from e
    tol = float(np.max(np.diff(t)))
    lines, failures, values = [f"{len(t)} samples, {t[-1] - t[0]:.3f} s"], [], {"spans": {}}
    for k, name in enumerate(OUTPUTS):
        ours = nm_spans(t, c[name])
        their = [tuple(map(float, s)) for s in theirs.get(str(k), [])]
        values["spans"][k] = ours
        same = len(ours) == len(their) and all(abs(a - x) <= tol and abs(b - y) <= tol
                                               for (a, b), (x, y) in zip(ours, their))
        lines.append(f"channel {k}: {len(ours)} not-measured spans here, {len(their)} in wl-xpreproc's; "
                     f"{'the same' if same else 'DIFFERENT'}")
        if not same:
            failures.append(f"channel {k}: wl-xpreproc's spans differ from the reference reading")
    limits = [f"≤ {bench.SENTINEL_BAND_V} V is not measured (§14; docs/asks/wl-xpreproc.md item 1); "
              "span ends agree within one sample period",
              f"at least {minimum_s:g} s (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__, inputs="csv")
    ap.add_argument("--reader", help="wl-xpreproc's reading of the same session (JSON)")
    a = ap.parse_args(argv)
    files = [a.csv] + ([a.reader] if a.reader else [])
    return bench.finish(Path(__file__).name, "b3", "session read by wl-xpreproc", "§13 B3, §14", a, files,
                        lambda: analyze(a.csv, a.reader))


if __name__ == "__main__":
    sys.exit(main())
