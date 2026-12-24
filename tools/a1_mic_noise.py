"""A1, mic noise (design §13 stage 2, the PI's acceptance test): each mic's input-referred noise,
A-weighted, 20 Hz to 20 kHz, read from the link, against 2.8 µV rms.

The bench: each XLR input terminated in 150 Ω (§13's [call]) by the test plug of docs/bring-up.md step
4.1, which also loads the phantom supply as a mic does: the hub calls a mic that draws under 3.1 or
over 7.0 mA not measured, so a bare 150 Ω is REFUSED, with what is missing. The plug makes the source
147 Ω (calculated), and whatever noise its resistors have can only raise the reading. The stand-in
records with `tools/standin.py record --test a1` (the two mics' samples and the slow word,
`standin.SUBSETS`). The script converts each mic's codes to volts at the ADC
(5.000 V / 32768 a code, §8.3), divides by the mic gain (×34, §5.1; give A2's measured gain with
`--gain`), and takes the A-weighted rms in 20 Hz-20 kHz (`bench.a_weighted_rms`).

The run must be unbroken (no LOST record, no frame missing, none bad) and at least 1 s long: a
builder's call (UNVERIFIED, from no source), giving 1 Hz bins at the band's 20 Hz edge and 50,000
samples. A failure goes to the PI: it trades against the ×34 gain he chose (§13 A1).
The end-to-end figure at the NI (also §13 A1) is not read by this script.

    python3 tools/a1_mic_noise.py a1.rec --unit 1 --firmware <commit> --instruments "<models>" \\
        --out docs/measurements/unit-1/<date>-a1.md
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

LIMIT_V = 2.8e-6  # §13 A1: the M23 G2's own 23 dBA self-noise, input-referred (ARITH there)
GAIN = 34.0  # §5.1, the PI's ×34
BAND_HZ = (20.0, 20_000.0)  # §13 A1
MIN_S = 1.0  # UNVERIFIED: the builder's call (see the description)
MICS = (0, 1)


def analyze(path, gain: float = GAIN) -> bench.Outcome:
    run = bench.load_unbroken(path, MIN_S, "A1's minimum, a builder's call (UNVERIFIED)", channels=MICS, slow=True)
    lines, failures, values = [f"{run.frames} frames, {run.seconds:.3f} s, unbroken"], [], {}
    for k in MICS:
        x = bench.require_mic(run, k)
        at_rail = int(np.sum((x >= bench.RAIL_MAX) | (x <= bench.CLAMP_MIN)))
        if at_rail:
            raise bench.Refused(f"mic {k + 1} is at a rail in {at_rail} frames: no terminated input reads so")
        v = bench.a_weighted_rms(x * bench.CODE_V / gain, bench.FRAME_HZ, BAND_HZ)
        values[f"mic{k + 1}_uV"] = v * 1e6
        lines.append(f"mic {k + 1}: {v * 1e6:.3f} µV rms input-referred, A-weighted, 20 Hz-20 kHz; "
                     f"{bench.phantom_text(run, k)}")
        if v > LIMIT_V:
            failures.append(f"mic {k + 1}: {v * 1e6:.3f} µV > {LIMIT_V * 1e6:.1f} µV: goes to the PI (§13 A1)")
    limits = [f"≤ {LIMIT_V * 1e6:.1f} µV rms input-referred, A-weighted, 20 Hz-20 kHz (§13 A1)",
              f"gain ×{gain:g} ({'§5.1' if gain == GAIN else 'given'}); A-weighting per IEC 61672-1 "
              "(its constants as commonly reproduced, UNVERIFIED)",
              f"at least {MIN_S:g} s, unbroken (UNVERIFIED: the builder's call)"]
    return bench.judged(failures, lines, values, limits)


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--gain", type=float, default=GAIN, help="the mic gain (A2's measurement; default ×34, §5.1)")
    a = ap.parse_args(argv)
    return bench.finish(Path(__file__).name, "a1", "mic noise", "§13 A1", a, [a.recording],
                        lambda: analyze(a.recording, a.gain))


if __name__ == "__main__":
    sys.exit(main())
