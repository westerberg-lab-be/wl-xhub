"""P1, hot swap (design §13 stage 4): 100 hot swaps under load, no reset, no lost frame.

The stand-in records with `tools/standin.py record --test p1` (the slow word and the counter of
every frame) while the operator swaps the packs under the hub's load. A swap is a change of the
supplying bay in slow-word sub-slot 8 (bit 1 bay A supplying, bit 5 bay B, Call 6), counted over
the readings in which exactly one bay supplies. A reset or a lost frame shows as a broken run: a
frame missing or a BAD_FRAME record (a restarting hub stops framing, §8.6). A recording with a
LOST record, a record that failed or a cut end is REFUSED: frames missing there may be the
stand-in's, not the hub's. Pass: at least 100 swaps and an unbroken run (§13 P1).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

SWAPS = 100  # §13 P1
SUPPLYING = (1 << 1, 1 << 5)  # sub-slot 8: bay A, bay B supplying (plan Call 6)


def analyze(path) -> bench.Outcome:
    run = bench.load_run(path, slow=True)
    if not run.frames:
        raise bench.Refused("the recording holds no frames")
    rec = run.recording
    if not rec.complete:
        raise bench.Refused("the recording cannot show a reset: " + "; ".join(
            p for p in run.problems if p.startswith(("LOST", "the recording ends")) or "failed" in p))
    _, words = run.slow_series(8)
    bays = [("A" if w & SUPPLYING[0] else "B") for w in (int(x) for x in words)
            if bool(w & SUPPLYING[0]) != bool(w & SUPPLYING[1])]
    swaps = sum(1 for a, b in zip(bays, bays[1:]) if a != b)
    values = {"swaps": swaps, "problems": list(run.problems)}
    lines = [f"{run.frames} frames, {run.seconds:.3f} s", f"swaps of the supplying bay: {swaps}",
             "run: " + ("unbroken" if not run.problems else "; ".join(run.problems))]
    failures = []
    if run.problems:
        failures.append("a reset or a lost frame: " + "; ".join(run.problems))
    if swaps < SWAPS:
        if not run.problems:
            raise bench.Refused(f"{swaps} swaps, fewer than {SWAPS} (§13 P1)")
        failures.append(f"{swaps} swaps, fewer than {SWAPS}")
    limits = [f"at least {SWAPS} hot swaps under load, no reset, no lost frame (§13 P1)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "p1", "hot swap", "§13 P1", a, [a.recording],
                        lambda: analyze(a.recording))


if __name__ == "__main__":
    sys.exit(main())
