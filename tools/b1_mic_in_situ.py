"""B1, mic noise in situ (design §13 stage 5): each mic's A-weighted noise in the booth, with the
hub audible or not (`--condition`), as A1 computes it (20 Hz-20 kHz, input-referred through the
gain), and as A-weighted sound level at the mic: the input-referred voltage over the M23 G2's
10 mV/Pa (§5.1, Earthworks' sheet) against 20 µPa.

The stand-in records with `tools/standin.py record --test b1` (the two mics' samples), unbroken,
at least 1 s (as A1, a builder's call, UNVERIFIED). §13 sets no limit: the verdict is MEASURED.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a1_mic_noise  # noqa: E402
import bench  # noqa: E402

SENSITIVITY_V_PER_PA = 0.010  # §5.1: the M23 G2, 10 mV/Pa at 1 kHz
P_REF = 20e-6  # Pa


def analyze(path, gain: float, condition: str) -> bench.Outcome:
    run = bench.load_unbroken(path, a1_mic_noise.MIN_S, "as A1 (UNVERIFIED)", channels=a1_mic_noise.MICS)
    lines, values = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken; condition: {condition}"], {}
    for k in a1_mic_noise.MICS:
        x = run.channels[k].astype(np.int32)
        if np.any(x == bench.NOT_MEASURED):
            raise bench.Refused(f"mic {k + 1} is not measured in part of the run")
        v = bench.a_weighted_rms(x * bench.CODE_V / gain, bench.FRAME_HZ, a1_mic_noise.BAND_HZ)
        dba = 20 * math.log10(max(v, 1e-30) / SENSITIVITY_V_PER_PA / P_REF)
        values[f"mic{k + 1}_uV"], values[f"mic{k + 1}_dBA"] = v * 1e6, dba
        lines.append(f"mic {k + 1}: {v * 1e6:.3f} µV rms input-referred, A-weighted; {dba:.1f} dB(A) at the mic")
    limits = ["none in §13 B1: recorded for the hub audible and not",
              f"gain ×{gain:g}; sensitivity {SENSITIVITY_V_PER_PA * 1e3:g} mV/Pa (§5.1)"]
    return bench.Outcome(bench.MEASURED, lines, [], values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--gain", type=float, default=a1_mic_noise.GAIN)
    ap.add_argument("--condition", choices=["hub audible", "hub not audible"], required=True)
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "b1", f"mic noise in situ, {a.condition}", "§13 B1", a,
                        [a.recording], lambda: analyze(a.recording, a.gain, a.condition))


if __name__ == "__main__":
    sys.exit(main())
