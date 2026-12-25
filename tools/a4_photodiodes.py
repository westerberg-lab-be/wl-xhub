"""A4, photodiodes (design §13 stage 2): the waveform's scale; the edge delay from an LED step to
the board's receiver over 10⁴ steps, its fixed part and spread; PD_THRESH's round trip and ack;
and a pulled edge fiber raising "edge line dead".

Inputs:
- the stand-in recording, `tools/standin.py record --test a4` (both PD waveforms and the slow word;
  the edge lines come as EDGE records and the commands sent as COMMAND records), during which at
  least one PD_THRESH was sent and one edge fiber was pulled for a while (`--pulled LINE FROM_S
  TO_S`, line 0 PD1 or 1 PD2, seconds from the run's first frame);
- `--delays`, the scope's CSV of the LED-step-to-receiver delay of each step, column `delay_ns`,
  at least 10⁴ rows (§13 A4).

What it computes:
- **scale:** each waveform's dark and lit levels (its 1st and 99th percentiles), volts (§8.3);
- **delay:** the median (the fixed part), the 0.1st to 99.9th percentile span and the standard
  deviation (the spread); §13 sets no limit, so these are recorded;
- **round trip:** each PD_THRESH in a COMMAND record must be read back in sub-slots 11 and 12
  (bit 15 clear: set by command) and acknowledged in sub-slot 13 (opcode 1, accepted, its check)
  within 144 frames of the tick that carried it: two slow-word cycles (§8.4) and the longest
  command's 8 chunks with their idles (ARITH; the bound is the builder's, UNVERIFIED);
- **edge line dead:** the board's check as §5.4 describes it: a rise of a waveform through the
  threshold in force with no lit EDGE on its line within 1 ms (§5.4's [call]) marks that line dead
  for that step. Pass: at least one such step on the pulled line inside the pulled span, and none
  anywhere else. The threshold in force, a 12-bit code, is taken as code × 5.000 V / 4096 at the
  waveform: the MCP4728's 0.5 mV a code through the hub's 14.7k/10.2k divider (docs/hardware/parts.md,
  XH-019; nominal, the DAC's reference, gain and offset errors move it a few per cent per unit), so
  819, the default, is 1.0 V.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
import linkref  # noqa: E402

PDS = (5, 6)  # channels: PD1, PD2 waveforms (§8.3)
SUBS = (11, 12)  # their thresholds in force (§8.4)
ACK_SUB = 13
MIN_STEPS = 10_000  # §13 A4: over 10⁴ steps
WINDOW_S = 1e-3  # §5.4: the waveform-against-edge window [call]
READBACK_FRAMES = 2 * bench.SLOW_SUBS + 16  # ARITH, the builder's bound (UNVERIFIED)
THRESH_V_PER_CODE = 5.0 / 4096  # nominal: MCP4728 0.5 mV/code over x0.40964 (parts.md, XH-019)
MIN_S = 0.1  # UNVERIFIED: the builder's call


def threshold_in_force(run: bench.Run, sub: int) -> np.ndarray:
    """Each frame's threshold in force, volts: the latest sub-slot reading (the default, 819,
    before the first)."""
    rows, words = run.slow_series(sub)
    code = np.full(run.frames, 819, dtype=float)
    for r, w in zip(rows, words):
        code[r:] = int(w) & 0x0FFF
    return code * THRESH_V_PER_CODE


def round_trips(run: bench.Run, failures: list, lines: list) -> int:
    n = 0
    for c in run.recording.commands:
        v = linkref.judge_command(bytes(c["chunks"]), version="1.3")
        if v.get("op") != "PD_THRESH":
            continue
        n += 1
        start = int(np.searchsorted(run.t(), run.cycle_s(c["tick_cycle"])))
        end = start + READBACK_FRAMES
        sub = (run.seq[start:end] >> 2).astype(int)
        words = run.slow[start:end].astype(int)
        want = {11: v["pd1"], 12: v["pd2"]}
        seen = {s: bool(np.any((sub == s) & (words == want[s]))) for s in want}
        acks = words[sub == ACK_SUB]
        acked = bool(np.any(((acks >> 11) == 1) & (((acks >> 4) & 3) == 0) & (((acks >> 6) & 31) == v["check"])))
        ok = all(seen.values()) and acked
        lines.append(f"PD_THRESH {v['pd1']}, {v['pd2']}: read back {'yes' if all(seen.values()) else 'NO'}, "
                     f"acknowledged {'yes' if acked else 'NO'}, within {READBACK_FRAMES} frames")
        if not ok:
            failures.append(f"PD_THRESH {v['pd1']}, {v['pd2']} not read back and acknowledged in {READBACK_FRAMES} frames")
    return n


def dead_steps(run: bench.Run) -> list:
    """(line, seconds) of each rise through the threshold with no lit edge on its line in 1 ms."""
    t = run.t()
    out = []
    for line, (ch, sub) in enumerate(zip(PDS, SUBS)):
        v = run.channels[ch].astype(float) * bench.CODE_V
        thr = threshold_in_force(run, sub)
        rises = np.nonzero((v[1:] >= thr[1:]) & (v[:-1] < thr[:-1]))[0] + 1
        lit = np.sort([run.cycle_s(e["cycle"]) for e in run.recording.edges if e["line"] == line and e["lit"]])
        for i in rises:
            k = np.searchsorted(lit, t[i] - WINDOW_S)
            if not (k < len(lit) and lit[k] <= t[i] + WINDOW_S):
                out.append((line, float(t[i])))
    return out


def analyze(path, delays_path, pulled) -> bench.Outcome:
    run = bench.load_unbroken(path, MIN_S, "A4's minimum, a builder's call (UNVERIFIED)", channels=PDS, slow=True)
    if pulled is None:
        raise bench.Refused("no edge fiber was pulled (--pulled): §13 A4 needs one")
    if delays_path is None:
        raise bench.Refused("no delay CSV (--delays): §13 A4 needs the delay over 10⁴ steps")
    d = bench.read_csv(delays_path, ["delay_ns"])["delay_ns"]
    if len(d) < MIN_STEPS:
        raise bench.Refused(f"{len(d)} delay steps, fewer than {MIN_STEPS} (§13 A4)")
    lines, failures, values = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken"], [], {}
    for k, ch in enumerate(PDS):
        x = run.channels[ch].astype(float) * bench.CODE_V
        dark, lit = np.percentile(x, 1), np.percentile(x, 99)
        values[f"pd{k + 1}_lit_v"] = float(lit)
        lines.append(f"PD{k + 1} waveform: dark {dark:.3f} V, lit {lit:.3f} V (1st and 99th percentiles)")
    fixed = float(np.median(d))
    lo, hi = bench.percentile(d, 0.1), bench.percentile(d, 99.9)
    values.update(delay_fixed_ns=fixed, delay_span_ns=hi - lo, delay_std_ns=float(np.std(d)))
    lines.append(f"edge delay over {len(d)} steps: fixed part (median) {fixed:.1f} ns; 0.1-99.9 % span "
                 f"{lo:.1f}-{hi:.1f} ns ({hi - lo:.1f} ns); standard deviation {np.std(d):.1f} ns")
    if round_trips(run, failures, lines) == 0:
        raise bench.Refused("no PD_THRESH in the recording's COMMAND records: §13 A4 needs a round trip")
    line, a, b = pulled
    dead = dead_steps(run)
    inside = [s for s in dead if s[0] == line and a <= s[1] < b]
    outside = [s for s in dead if s not in inside]
    values.update(dead_inside=len(inside), dead_outside=len(outside))
    lines.append(f"edge line dead: {len(inside)} steps on PD{line + 1}'s pulled line, {a:g}-{b:g} s; "
                 f"{len(outside)} elsewhere")
    if not inside:
        failures.append(f"pulling PD{line + 1}'s edge fiber raised no 'edge line dead'")
    if outside:
        failures.append(f"'edge line dead' where no fiber was pulled: {outside[:5]}")
    limits = ["round trip read back and acknowledged (§13 A4, §8.4, §8.7) within "
              f"{READBACK_FRAMES} frames (UNVERIFIED: the builder's bound)",
              f"a rise with no edge within {WINDOW_S * 1e3:g} ms is 'edge line dead' (§5.4 [call])",
              f"delay over ≥ {MIN_STEPS} steps (§13 A4); fixed part and spread recorded, no limit",
              "threshold volts = code × 5.000 V / 4096 (nominal, docs/hardware/parts.md)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--delays", help="the scope's delay CSV (column delay_ns)")
    ap.add_argument("--pulled", nargs=3, type=float, metavar=("LINE", "FROM_S", "TO_S"),
                    help="the edge line pulled (0 PD1, 1 PD2) and when")
    a = ap.parse_args(argv)
    pulled = None if a.pulled is None else (int(a.pulled[0]), a.pulled[1], a.pulled[2])
    files = [a.recording] + ([a.delays] if a.delays else [])
    return bench.finish(Path(__file__).name, "a4", "photodiodes", "§13 A4", a, files,
                        lambda: analyze(a.recording, a.delays, pulled))


if __name__ == "__main__":
    sys.exit(main())
