"""L1, link margin at 25 MBd (design §13 stage 3): zero CRC errors in an 8 h run, the eye open
across the PIO's sampling window with margin, on the fibers and wall crossing as installed.

The stand-in records with `tools/standin.py record --test l1` (the frame counter alone; a frame
that fails comes as a BAD_FRAME record whatever the subset). The script counts the CRC errors as
the tick periods with a `bad_crc` BAD_FRAME record (one failed frame can leave more than one record,
as the receiver resyncs inside it; the board counts its bad frames per tick the same way, §8.7),
every BAD_FRAME record by why, and the frames missing between the first and the last.
Any of them fails the test. The eye is read on the scope: give its margin, the narrower side's
time from the edge of the eye to the sampling instant, with `--eye-margin-ns`; the test passes
only with a margin above 0 (the eye open, §13 L1; how much margin is enough §13 leaves open).

The run must hold no LOST record (records not sent could hide a failure) and span 8 h (§13 L1).
At 12.5 MBd (backlog XH-008) L1 also measures the two clocks' difference: not done here.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

MIN_S = 8 * 3600.0  # §13 L1: an 8 h run


def analyze(path, eye_margin_ns, minimum_s: float = MIN_S) -> bench.Outcome:
    run = bench.load_run(path)
    hidden = [p for p in run.problems if not p.endswith("BAD_FRAME records") and "missing between" not in p]
    if hidden:
        raise bench.Refused("the run cannot be counted: " + "; ".join(hidden))
    run.require_seconds(minimum_s, "§13 L1")
    why = Counter(b["why"] for b in run.bad_frames)
    ticks = len({b["tick_cycle"] for b in run.bad_frames})
    crc = len({b["tick_cycle"] for b in run.bad_frames if b["why"] == "bad_crc"})
    values = {"bad_frames": len(run.bad_frames), "crc_errors": crc, "bad_ticks": ticks,
              "missing": run.missing, "by_why": dict(why)}
    lines = [f"{run.frames} good frames, {run.seconds / 3600:.3f} h",
             f"CRC errors (tick periods with a bad_crc BAD_FRAME): {crc}",
             f"every BAD_FRAME record: {len(run.bad_frames)} ({', '.join(f'{k} {v}' for k, v in sorted(why.items())) or 'none'}), "
             f"in {ticks} tick periods",
             f"frames missing between the first and the last: {run.missing}",
             f"eye margin (scope): {'not given' if eye_margin_ns is None else f'{eye_margin_ns:g} ns'}"]
    failures = []
    if run.bad_frames:
        failures.append(f"{ticks} tick periods with a failed frame ({crc} with a CRC error)")
    if run.missing:
        failures.append(f"{run.missing} frames missing")
    if eye_margin_ns is None:
        raise bench.Refused("no eye margin (--eye-margin-ns): §13 L1 judges the eye on the scope")
    if eye_margin_ns <= 0:
        failures.append(f"the eye is not open at the sampling instant (margin {eye_margin_ns:g} ns)")
    limits = [f"zero CRC errors in {minimum_s / 3600:g} h (§13 L1 [call]); no frame missing",
              "eye open across the PIO's sampling window: margin above 0 ns (§13 L1)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--eye-margin-ns", type=float, help="the eye's margin at the sampling instant, from the scope")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "l1", "link margin at 25 MBd", "§13 L1", a, [a.recording],
                        lambda: analyze(a.recording, a.eye_margin_ns))


if __name__ == "__main__":
    sys.exit(main())
