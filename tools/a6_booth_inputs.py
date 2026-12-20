"""A6, the lever and the button (design §13 stage 2): read from the link's channel 8 and the
digital word (§5.6, §8.8).

The stand-in records with `tools/standin.py record --test a6` (channel 8, the slow word and the
digital word; commands as COMMAND records) while the operator drives the lever's input from a
calibrated source, swept up and down through the threshold; closes, bounces and opens the button;
pulls each plug; shorts the input supply; and sends at least one LEVER_THRESH.

What it reports: each input's transitions (a state bit changing while its not-measured bit stays
clear); the codes at which the lever's bit set and cleared; the spans of bits 8 and 9 and of
`0x8000` on channel 8; the lockout in force (sub-slot 17, 0.1 ms units) and the lever's setting
(sub-slots 24-25: threshold and hysteresis, bit 15 = hub default).

What it judges (§13 A6, §5.6, §8.8):
- the lever's bit sets only at codes at or above the threshold in force, and clears only at codes
  at or below the threshold minus the hysteresis; a transition exactly one lockout after the last
  one may be the lockout's deferred reading, so it is reported and not judged;
- no two of an input's transitions (or its return to measured) less than one lockout apart: a
  bounce within the lockout is one transition;
- while bit 8 is set, bit 0 is 0 and channel 8 is `0x8000`, in the same frames, and channel 8 is
  `0x8000` only then; while bit 9 is set, bit 1 is 0;
- each LEVER_THRESH is read back in sub-slots 24-25 (bit 15 clear) and acknowledged in sub-slot 13
  (opcode 3, accepted, its check) within 144 frames (two slow-word cycles and the longest command,
  ARITH; the builder's bound, UNVERIFIED).
The run must be unbroken, at least 1 s (a builder's call, UNVERIFIED), and hold a LEVER_THRESH,
a set and a clear of the lever's bit, and a span of each of bits 8 and 9.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
import linkref  # noqa: E402

LEVER = 8
FRAMES_PER_100US = 5  # §8.8: the lockout's N, 5 frames per 0.1 ms
READBACK_FRAMES = 2 * bench.SLOW_SUBS + 16  # ARITH, the builder's bound (UNVERIFIED)
MIN_S = 1.0  # UNVERIFIED: the builder's call


def spans(run: bench.Run, mask: np.ndarray) -> list:
    """(from_s, to_s) of each run of frames where `mask` holds."""
    t = run.t()
    edges = np.diff(np.concatenate([[0], mask.astype(np.int8), [0]]))
    starts, ends = np.nonzero(edges == 1)[0], np.nonzero(edges == -1)[0]
    return [(float(t[a]), float(t[b - 1] + 1 / bench.FRAME_HZ)) for a, b in zip(starts, ends)]


def setting_in_force(run: bench.Run) -> tuple[np.ndarray, np.ndarray, list]:
    """Each frame's lever threshold and hysteresis (the latest sub-slots 24 and 25), and the
    settings seen."""
    thr = np.full(run.frames, -1, dtype=np.int64)
    hys = np.full(run.frames, -1, dtype=np.int64)
    seen = []
    for sub, arr in ((24, thr), (25, hys)):
        rows, words = run.slow_series(sub)
        for r, w in zip(rows, words):
            arr[r:] = int(w) & 0x7FFF
            if sub == 24:
                seen.append((int(w) & 0x7FFF, bool(int(w) >> 15)))
    return thr, hys, seen


def analyze(path) -> bench.Outcome:
    run = bench.load_unbroken(path, MIN_S, "A6's minimum, a builder's call (UNVERIFIED)", channels=(LEVER,),
                              slow=True, digital=True)
    code = run.channels[LEVER].astype(np.int64)
    word = run.digital.astype(np.int64)
    lines, failures, values = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken"], [], {}
    _, lockouts = run.slow_series(17)
    lock = sorted({int(w) for w in lockouts})
    if len(lock) != 1 or lock[0] == 0:
        raise bench.Refused(f"sub-slot 17 gives lockouts {lock}: one lockout in force is needed")
    n = lock[0] * FRAMES_PER_100US
    values["lockout_100us"] = lock[0]
    lines.append(f"lockout in force (sub-slot 17): {lock[0] / 10:g} ms, {n} frames")
    thr, hys, seen = setting_in_force(run)
    values["lever_settings"] = sorted(set(seen))
    lines.append("lever settings read (sub-slot 24: threshold, default?): "
                 + ", ".join(f"{t} ({'default' if d else 'set'})" for t, d in sorted(set(seen))))
    for k, name in ((0, "lever"), (1, "button")):
        state, nm = word >> k & 1, word >> (k + 8) & 1
        measured_both = (nm[1:] == 0) & (nm[:-1] == 0)
        change = np.nonzero(measured_both & (state[1:] != state[:-1]))[0] + 1
        back = np.nonzero((nm[1:] == 0) & (nm[:-1] == 1))[0] + 1
        sets = [int(i) for i in change if state[i] == 1]
        clears = [int(i) for i in change if state[i] == 0]
        nm_spans = spans(run, nm == 1)
        values[f"{name}_presses"] = len(sets)
        values[f"{name}_releases"] = len(clears)
        values[f"{name}_nm_spans"] = nm_spans
        lines.append(f"{name}: {len(sets)} sets, {len(clears)} clears; not measured (bit {k + 8}) in "
                     f"{len(nm_spans)} spans: " + ", ".join(f"{a:.4f}-{b:.4f} s" for a, b in nm_spans))
        if np.any((nm == 1) & (state == 1)):
            failures.append(f"{name}: state bit set while not measured")
        events = np.sort(np.concatenate([change, back]))
        close = [int(b) for a, b in zip(events[:-1], events[1:]) if b - a < n]
        if close:
            failures.append(f"{name}: transitions less than one lockout apart, at frames {close[:5]}")
        if k == 0:
            if not sets or not clears:
                raise bench.Refused("the lever's bit never both set and cleared: §13 A6 sweeps it")
            if not nm_spans:
                raise bench.Refused("bit 8 never set: §13 A6 pulls the lever's plug")
            last = {int(i): int(events[j - 1]) if j else None for j, i in enumerate(events)}
            deferred = [i for i in change if last.get(int(i)) is not None and i - last[int(i)] == n]
            judged_sets = [i for i in sets if i not in deferred]
            judged_clears = [i for i in clears if i not in deferred]
            values["lever_set_codes"] = [int(code[i]) for i in sets]
            values["lever_clear_codes"] = [int(code[i]) for i in clears]
            lines.append("lever set at codes " + ", ".join(str(int(code[i])) for i in sets)
                         + "; cleared at " + ", ".join(str(int(code[i])) for i in clears)
                         + (f"; {len(deferred)} at a lockout's end, not judged" if deferred else ""))
            bad_set = [int(code[i]) for i in judged_sets if code[i] < thr[i]]
            bad_clear = [int(code[i]) for i in judged_clears if code[i] > thr[i] - hys[i]]
            if bad_set:
                failures.append(f"lever set below its threshold at codes {bad_set[:5]}")
            if bad_clear:
                failures.append(f"lever cleared above threshold − hysteresis at codes {bad_clear[:5]}")
            lever_nm = nm == 1
            sentinel = code == bench.NOT_MEASURED
            values["channel8_nm_spans"] = spans(run, sentinel)
            lines.append(f"channel 8 at 0x8000 in {len(values['channel8_nm_spans'])} spans")
            if np.any(lever_nm != sentinel):
                failures.append(f"bit 8 and channel 8's 0x8000 differ in {int(np.sum(lever_nm != sentinel))} frames")
        elif not nm_spans:
            raise bench.Refused("bit 9 never set: §13 A6 pulls the button's plug")
    both = spans(run, ((word >> 8) & 1 == 1) & ((word >> 9) & 1 == 1))
    values["both_nm_spans"] = both
    lines.append(f"both inputs not measured together (a supply fault, or both plugs out) in {len(both)} spans")
    trips = 0
    for c in run.recording.commands:
        v = linkref.judge_command(bytes(c["chunks"]), version="1.2")
        if v.get("op") != "LEVER_THRESH":
            continue
        trips += 1
        start = int(np.searchsorted(run.t(), run.cycle_s(c["tick_cycle"])))
        sub = (run.seq[start:start + READBACK_FRAMES] >> 2).astype(int)
        words = run.slow[start:start + READBACK_FRAMES].astype(int)
        back = bool(np.any((sub == 24) & (words == v["threshold"]))) and bool(
            np.any((sub == 25) & (words == v["hysteresis"])))
        acks = words[sub == 13]
        acked = bool(np.any(((acks >> 11) == 3) & (((acks >> 4) & 3) == 0) & (((acks >> 6) & 31) == v["check"])))
        lines.append(f"LEVER_THRESH {v['threshold']}, {v['hysteresis']}: read back {'yes' if back else 'NO'}, "
                     f"acknowledged {'yes' if acked else 'NO'}")
        if not (back and acked):
            failures.append(f"LEVER_THRESH {v['threshold']}, {v['hysteresis']} not read back and acknowledged "
                            f"in {READBACK_FRAMES} frames")
    if not trips:
        raise bench.Refused("no LEVER_THRESH in the recording's COMMAND records: §13 A6 needs a round trip")
    limits = ["sets at ≥ threshold, clears at ≤ threshold − hysteresis; one transition per lockout; bit 8 with "
              "0x8000 on channel 8 in the same frames; state 0 while not measured; LEVER_THRESH read back "
              "and acknowledged (§13 A6, §5.6, §8.8)",
              f"read back within {READBACK_FRAMES} frames (UNVERIFIED: the builder's bound); at least "
              f"{MIN_S:g} s (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "a6", "lever and button", "§13 A6", a, [a.recording],
                        lambda: analyze(a.recording))


if __name__ == "__main__":
    sys.exit(main())
