"""A2, mic gain and band (design §13 stage 2): ×34 within ±2 %; 20 Hz-20 kHz flat within ±0.5 dB;
tones from 30 to 100 kHz at least 60 dB down; clean clipping at ±5 V.

The bench: a generator drives both XLR inputs through the test plug of docs/bring-up.md steps 4.1 and 4.3
(its 150 Ω taken out), whose resistors load the phantom supply as a mic does: a generator alone draws
nothing, and the hub then calls the mic not measured, which is REFUSED with what is missing. The stand-in records with `tools/standin.py record
--test a2`. A tones file (JSON) says what was applied when, in seconds from the run's first frame:

    {"segments": [{"from_s": 0.1, "to_s": 0.3, "hz": 1000, "vin_rms": 0.01},
                  ...,
                  {"from_s": 2.0, "to_s": 2.2, "hz": 1000, "clip": true}]}

For each tone the script fits a sinusoid at the frequency it lands on after sampling at 50 kHz
(a tone above 25 kHz folds, `bench.alias_hz`) to each mic's codes, and gives the gain: output rms
(5.000 V / 32768 a code, §8.3) over `vin_rms`. A tone whose alias falls below 20 Hz cannot be told
from the offset and is REFUSED; choose another frequency. The gain is judged at 1 kHz; flatness as
each in-band tone's gain against 1 kHz's; rejection as each 30-100 kHz tone's against 1 kHz's.

A clip segment (the generator past full scale) is clean when each mic reaches both rails (32767
and −31129, §8.3's clamp) and no step between consecutive samples exceeds half the code range, as
a wrap to the other rail would (the half-range step is a builder's criterion, UNVERIFIED).

The sweep must hold a 1 kHz tone, a tone at 20 Hz (or below), one at 20 kHz (up to 30 kHz), one
from 30 to 100 kHz and a clip segment, each at least 0.1 s (a builder's call, UNVERIFIED);
otherwise it is REFUSED.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

GAIN, GAIN_TOL = 34.0, 0.02  # §13 A2 (×34 is §5.1's)
FLAT_DB = 0.5  # §13 A2, 20 Hz-20 kHz
BAND_HZ = (20.0, 20_000.0)
REJECT_DB, REJECT_HZ = 60.0, (30_000.0, 100_000.0)  # §13 A2 [call]
MIN_SEGMENT_S = 0.1  # UNVERIFIED: the builder's call
REF_HZ = 1000.0
MICS = (0, 1)


def analyze(path, tones_path) -> bench.Outcome:
    run = bench.load_unbroken(path, MIN_SEGMENT_S, "one segment", channels=MICS, slow=True)
    try:
        segs = json.loads(Path(tones_path).read_text(encoding="utf-8"))["segments"]
    except (OSError, ValueError, KeyError) as e:
        raise bench.Refused(f"the tones file cannot be read: {e}") from e
    for k in MICS:
        bench.require_mic(run, k)
    t = run.t()
    gains = {k: [] for k in MICS}  # (hz, gain)
    clips = []
    for s in segs:
        rows = bench.segment(run, s["from_s"], s["to_s"], MIN_SEGMENT_S, f"segment {s}")
        if s.get("clip"):
            clips.append(rows)
            continue
        hz = float(s["hz"])
        out_hz = bench.alias_hz(hz)
        if out_hz < BAND_HZ[0]:
            raise bench.Refused(f"a {hz:g} Hz tone lands at {out_hz:g} Hz after sampling: choose another")
        for k in MICS:
            vout = bench.tone_rms(run.channels[k][rows].astype(float) * bench.CODE_V, t[rows], out_hz)
            gains[k].append((hz, vout / float(s["vin_rms"])))
    tones = [hz for hz, _ in gains[MICS[0]]]
    need = {"a 1 kHz tone": any(math.isclose(h, REF_HZ) for h in tones),
            "a 20 Hz tone": any(h <= BAND_HZ[0] for h in tones),
            "a 20 kHz tone": any(h >= BAND_HZ[1] and h <= REJECT_HZ[0] for h in tones),
            "a tone from 30 to 100 kHz": any(REJECT_HZ[0] <= h <= REJECT_HZ[1] for h in tones),
            "a clip segment": bool(clips)}
    absent = [k for k, ok in need.items() if not ok]
    if absent:
        raise bench.Refused("the sweep lacks " + ", ".join(absent) + " (§13 A2)")
    lines, failures, values = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken"], [], {}
    for k in MICS:
        mic = f"mic {k + 1}"
        ref = next(v for h, v in gains[k] if math.isclose(h, REF_HZ))
        values[f"mic{k + 1}_gain"] = ref
        lines.append(f"{mic}: gain at 1 kHz ×{ref:.3f}; {bench.phantom_text(run, k)}")
        if abs(ref / GAIN - 1) > GAIN_TOL:
            failures.append(f"{mic}: gain ×{ref:.3f} is outside ×{GAIN:g} ± {GAIN_TOL:.0%}")
        flat = [(h, 20 * math.log10(v / ref)) for h, v in gains[k] if BAND_HZ[0] <= h <= BAND_HZ[1]]
        worst = max(flat, key=lambda hv: abs(hv[1]))
        values[f"mic{k + 1}_flat_db"] = worst[1]
        lines.append(f"{mic}: flatness, worst {worst[1]:+.3f} dB at {worst[0]:g} Hz, against 1 kHz")
        for h, db in flat:
            if abs(db) > FLAT_DB:
                failures.append(f"{mic}: {db:+.3f} dB at {h:g} Hz, outside ±{FLAT_DB} dB")
        rej = [(h, 20 * math.log10(max(v, 1e-30) / ref)) for h, v in gains[k] if REJECT_HZ[0] <= h <= REJECT_HZ[1]]
        least = max(rej, key=lambda hv: hv[1])
        values[f"mic{k + 1}_reject_db"] = least[1]
        lines.append(f"{mic}: out-of-band tones, the least rejected {least[1]:.1f} dB at {least[0]:g} Hz "
                     f"(lands at {bench.alias_hz(least[0]):g} Hz)")
        for h, db in rej:
            if db > -REJECT_DB:
                failures.append(f"{mic}: a {h:g} Hz tone only {-db:.1f} dB down, less than {REJECT_DB:g} dB")
        for rows in clips:
            x = run.channels[k][rows].astype(np.int32)
            both = x.max() >= bench.RAIL_MAX and x.min() <= bench.CLAMP_MIN
            step = int(np.max(np.abs(np.diff(x)))) if len(x) > 1 else 0
            clean = both and step < 32768
            values[f"mic{k + 1}_clip_clean"] = clean
            lines.append(f"{mic}: clipping {'clean' if clean else 'NOT clean'} (rails reached: {both}; "
                         f"largest step {step} codes)")
            if not clean:
                failures.append(f"{mic}: clipping not clean (both rails reached: {both}; largest step {step})")
    limits = [f"gain ×{GAIN:g} ± {GAIN_TOL:.0%} at 1 kHz; flat ±{FLAT_DB} dB 20 Hz-20 kHz; 30-100 kHz "
              f"≥ {REJECT_DB:g} dB down; clean clipping at ±5 V (§13 A2)",
              "clean: both rails reached, no step over half the code range (UNVERIFIED: the builder's criterion)",
              f"each segment ≥ {MIN_SEGMENT_S:g} s (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--tones", required=True, help="the tones file (JSON, see the description)")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "a2", "mic gain and band", "§13 A2", a, [a.recording, a.tones],
                        lambda: analyze(a.recording, a.tones))


if __name__ == "__main__":
    sys.exit(main())
