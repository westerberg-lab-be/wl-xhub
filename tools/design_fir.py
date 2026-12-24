#!/usr/bin/env python3
"""Design the mic decimation FIR (design §6; the plan's Task 6 and Call 15) and write its taps as
Rust, `firmware/core/src/fir_coeffs.rs`.

The ADC converts R times per frame (R = 2, 3 or 4), so each mic arrives at R × 50 kS/s, and the
hub's `fir::Decimator` filters it and keeps one sample in R. §6's limits, at the input rate:

- passband 0-20 kHz flat within ±0.1 dB;
- stopband from 30 kHz to the input's Nyquist frequency, R × 25 kHz, at least 60 dB down (that
  band is the one that folds into 0-20 kHz at 50 kS/s);
- linear phase: symmetric taps, an odd count N, so the delay is (N - 1) / 2 input samples.

How: `scipy.signal.firls` (weighted least squares) for each odd N upward and each stopband weight
in `WEIGHTS`; the taps are rounded to Q15, the centre tap is moved so that they sum to exactly
32768 (a DC gain of exactly 1, so full scale in is full scale out), and the first design whose
*quantized* taps meet the design targets below is kept. The targets sit inside §6's limits, a
margin for the fixed-point arithmetic and the measurement (the builder's call, Task 6):
±0.05 dB and 66 dB.

With `--analog CSV` (rows `f_hz, gain_db`, 0 Hz to at least 20 kHz) the passband's target is the
inverse of that analog response, so the analog filter and the FIR together are flat (Call 15:
Task 14 uses it if the analog filter alone misses test A2's band). The stopband is judged on the
FIR alone.

Every figure the file's header states is computed here from the quantized taps;
`tests/test_fir_design.py` recomputes them by another route and reruns the recorded command.

    python3 tools/design_fir.py                 # every R: 2, 3 and 4
    python3 tools/design_fir.py --r 3 --analog hardware/spice/mic_analog.csv
"""

import argparse
import os
import shlex
import sys
from pathlib import Path

# One thread for the linear algebra, set before numpy loads: the same sums in the same order on
# every machine, so the rounded taps reproduce, and no burst of threads on a shared machine.
for _var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_var, "1")

import numpy as np  # noqa: E402
from scipy import signal  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "firmware" / "core" / "src" / "fir_coeffs.rs"

FS_OUT = 50_000  # one output a frame (§8: a frame every 20 µs)
PASS_EDGE = 20_000  # §6
STOP_EDGE = 30_000  # §6
RATIOS = (2, 3, 4)  # §6
Q = 15  # taps are Q15: tap / 32768
ONE = 1 << Q

# Design targets, inside §6's ±0.1 dB and 60 dB (the builder's margin, Task 6).
PASS_TARGET_DB = 0.05
STOP_TARGET_DB = 66.0

N_FIRST, N_LAST = 11, 255  # odd lengths tried, shortest first
WEIGHTS = (1, 2, 5, 10, 20, 50, 100, 200)  # stopband weight against a passband weight of 1
GRID_HZ = 5.0  # the frequency grid the figures are taken on


class DesignError(Exception):
    pass


def read_analog(path):
    """The analog filter's response: (frequencies in Hz, gain in dB), checked."""
    try:
        rows = np.loadtxt(path, delimiter=",", comments="#", ndmin=2)
    except (OSError, ValueError) as e:
        raise DesignError(f"{path}: cannot read rows of 'f_hz, gain_db': {e}") from e
    if rows.shape[1] != 2 or len(rows) < 2:
        raise DesignError(f"{path}: want two columns, f_hz and gain_db, and at least two rows")
    f, g = rows[:, 0], rows[:, 1]
    if not (np.all(np.isfinite(f)) and np.all(np.isfinite(g))):
        raise DesignError(f"{path}: every frequency and gain must be a number")
    if np.any(np.diff(f) <= 0):
        raise DesignError(f"{path}: frequencies must increase row by row")
    if f[0] != 0 or f[-1] < PASS_EDGE:
        raise DesignError(f"{path}: the rows must run from 0 Hz to at least {PASS_EDGE} Hz")
    return f, g


def analog_db(analog, freqs):
    if analog is None:
        return np.zeros_like(freqs)
    return np.interp(freqs, analog[0], analog[1])


def quantize(h):
    """Q15 taps summing to exactly 32768, symmetric as the design is."""
    h = (h + h[::-1]) / 2  # symmetric to the last bit, so the rounding cannot break the symmetry
    q = np.round(h * ONE).astype(np.int64)
    q[len(q) // 2] += ONE - q.sum()
    return q


def amplitude(q, freqs, fs):
    """The zero-phase amplitude of symmetric taps of odd length: q[M] + 2 Σ q[M-k] cos(ωk)."""
    m = len(q) // 2
    k = np.arange(1, m + 1)
    w = 2 * np.pi * freqs / fs
    return (q[m] + 2 * np.cos(np.outer(w, k)) @ q[m - k]) / ONE


def figures(q, r, analog):
    """Passband max and min (dB, with the analog filter) and the stopband's least attenuation."""
    fs = r * FS_OUT
    fp = np.append(np.arange(0.0, PASS_EDGE, GRID_HZ), PASS_EDGE)
    fsb = np.append(np.arange(STOP_EDGE, fs / 2, GRID_HZ), fs / 2)
    with np.errstate(divide="ignore"):
        pdb = 20 * np.log10(np.abs(amplitude(q, fp, fs))) + analog_db(analog, fp)
        sdb = 20 * np.log10(np.abs(amplitude(q, fsb, fs)))
    return float(pdb.max()), float(pdb.min()), float(-sdb.max())


def passband_bands(analog):
    """firls bands and desired amplitudes over 0-20 kHz: flat, or the analog response's inverse."""
    if analog is None:
        return [0.0, PASS_EDGE], [1.0, 1.0]
    inner = analog[0][(analog[0] > 0) & (analog[0] < PASS_EDGE)]
    points = np.concatenate([[0.0], inner, [PASS_EDGE]])
    desired = 10 ** (-analog_db(analog, points) / 20)
    bands, want = [], []
    for i in range(len(points) - 1):
        bands += [points[i], points[i + 1]]
        want += [desired[i], desired[i + 1]]
    return bands, want


def design(r, analog=None):
    """The shortest design meeting the targets: (Q15 taps, (pass max, pass min, stop))."""
    fs = r * FS_OUT
    pbands, pwant = passband_bands(analog)
    bands = pbands + [STOP_EDGE, fs / 2]
    want = pwant + [0.0, 0.0]
    for n in range(N_FIRST, N_LAST + 1, 2):
        for w in WEIGHTS:
            weight = [1.0] * (len(pbands) // 2) + [float(w)]
            q = quantize(signal.firls(n, bands, want, weight=weight, fs=fs))
            fig = figures(q, r, analog)
            if fig[0] <= PASS_TARGET_DB and fig[1] >= -PASS_TARGET_DB and fig[2] >= STOP_TARGET_DB:
                return q, fig
    raise DesignError(f"R = {r}: no design of {N_LAST} taps or fewer meets the targets")


def command_line(ratios, analog_path):
    args = ["python3", "tools/design_fir.py", "--r", *[str(r) for r in ratios]]
    if analog_path is not None:
        args += ["--analog", analog_path]
    return shlex.join(args)


def render(designs, command, analog_path):
    n_max = max(len(q) for q, _ in designs.values())
    out = [
        "// @generated by tools/design_fir.py: do not edit by hand. Rerun the command below;",
        "// tests/test_fir_design.py::test_coeffs_are_current reruns it and compares the bytes.",
        f"// Command: {command}",
        "",
        "//! The mic decimation FIR's taps (design §6), Q15 (tap / 32768), one table per R, the ADC's",
        "//! conversions per frame. Each is symmetric with an odd length N, so its phase is linear and its",
        "//! delay is (N - 1) / 2 input samples, and its taps sum to exactly 32768 (DC gain 1).",
        "//!",
        "//! Figures computed by the tool from these quantized taps, on a 5 Hz grid (tests/test_fir_design.py",
        "//! recomputes them by FFT). §6's limits: passband 0-20 kHz within ±0.1 dB, stopband from 30 kHz",
        "//! to R x 25 kHz at least 60 dB down; the tool designs to ±0.05 dB and 66 dB.",
    ]
    if analog_path is not None:
        out.append(f"//! The passband figures include the analog filter's response in {analog_path}.")
    out += [
        "//!",
        "//! | R | input | taps | passband 0-20 kHz | stopband 30 kHz to R x 25 kHz | group delay |",
        "//! |---|---|---|---|---|---|",
    ]
    for r, (q, (pmax, pmin, stop)) in designs.items():
        half = (len(q) - 1) // 2
        us = round(half / (r * FS_OUT) * 1e6, 1)
        out.append(
            f"//! | {r} | {r * FS_OUT // 1000} kS/s | {len(q)} | {pmax:+.3f} / {pmin:+.3f} dB | "
            f"{stop:.2f} dB down | {half} samples, {us:.1f} us |"
        )
    out += [
        "",
        "/// The longest table's length: the decimator's history is sized for it.",
        f"pub const N_MAX: usize = {n_max};",
    ]
    for r, (q, _) in designs.items():
        out += ["", f"/// R = {r}: input {r * FS_OUT // 1000} kS/s, {len(q)} taps.", "#[rustfmt::skip]"]
        out.append(f"pub const TAPS_R{r}: [i16; {len(q)}] = [")
        values = [str(int(v)) for v in q]
        for i in range(0, len(values), 12):
            out.append("    " + ", ".join(values[i : i + 12]) + ",")
        out.append("];")
    out += [
        "",
        "/// The table for decimation ratio `r`; empty for a ratio with no table.",
        "pub const fn taps(r: usize) -> &'static [i16] {",
        "    match r {",
    ]
    out += [f"        {r} => &TAPS_R{r}," for r in designs]
    out += ["        _ => &[],", "    }", "}", ""]
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--r", type=int, nargs="+", choices=RATIOS, default=list(RATIOS), help="the ratios to design")
    ap.add_argument("--analog", help="CSV of 'f_hz, gain_db': the analog filter the FIR equalizes in the passband")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where to write (default: the firmware's file)")
    args = ap.parse_args(argv)
    ratios = sorted(set(args.r))
    try:
        analog = read_analog(args.analog) if args.analog is not None else None
        designs = {r: design(r, analog) for r in ratios}
    except DesignError as e:
        print(f"design_fir: {e}", file=sys.stderr)
        return 1
    text = render(designs, command_line(ratios, args.analog), args.analog)
    args.out.write_text(text, encoding="utf-8")
    for r, (q, (pmax, pmin, stop)) in designs.items():
        half = (len(q) - 1) // 2
        print(
            f"R = {r}: {len(q)} taps, passband {pmax:+.4f} / {pmin:+.4f} dB, stopband {stop:.2f} dB down, "
            f"delay {half} samples = {half / (r * FS_OUT) * 1e6:.2f} us"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
