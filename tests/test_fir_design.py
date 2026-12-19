"""The mic decimation FIR (design §6; the plan's Task 6): the taps committed in
firmware/core/src/fir_coeffs.rs meet §6's limits, the figures its header states are the ones
computed here, and tools/design_fir.py reproduces the file from the command its header records.

The response here is computed by zero-padded FFT of the quantized integer taps, not by the tool's
own cosine sum, so the tool's arithmetic is not checking itself.
"""

import re
import shlex
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
COEFFS = ROOT / "firmware" / "core" / "src" / "fir_coeffs.rs"
TOOL = ROOT / "tools" / "design_fir.py"

FS_OUT = 50_000  # the frame rate: one output per frame
PASS_EDGE = 20_000  # §6: flat to 20 kHz within ±0.1 dB
STOP_EDGE = 30_000  # §6: ≥ 60 dB down from 30 kHz to the input's Nyquist frequency, R × 25 kHz
PASS_LIMIT_DB = 0.1
STOP_LIMIT_DB = 60.0
RATIOS = (2, 3, 4)
FFT_LEN = 1 << 20

TABLE_RE = re.compile(r"pub const TAPS_R(\d): \[i16; (\d+)\] = \[(.*?)\];", re.DOTALL)
FIGURE_RE = re.compile(
    r"^//! \| (\d) \| (\d+) kS/s \| (\d+) \| ([+-]\d+\.\d+) / ([+-]\d+\.\d+) dB \| (\d+\.\d+) dB down \| "
    r"(\d+) samples, (\d+\.\d) us \|$",
    re.MULTILINE,
)
COMMAND_RE = re.compile(r"^// Command: (.*)$", re.MULTILINE)


def read_tables(text):
    tables = {}
    for r, n, body in TABLE_RE.findall(text):
        taps = [int(v) for v in body.replace("\n", " ").split(",") if v.strip()]
        assert len(taps) == int(n), f"R = {r}: the array says {n} taps and holds {len(taps)}"
        tables[int(r)] = np.array(taps, dtype=np.int64)
    return tables


def read_figures(text):
    figures = {}
    for r, ks, n, pmax, pmin, stop, half, us in FIGURE_RE.findall(text):
        figures[int(r)] = {
            "ks": int(ks),
            "n": int(n),
            "pass_max": float(pmax),
            "pass_min": float(pmin),
            "stop": float(stop),
            "half": int(half),
            "us": float(us),
        }
    return figures


def read_command(text):
    found = COMMAND_RE.findall(text)
    assert len(found) == 1, "the header must record exactly one command"
    args = shlex.split(found[0])
    assert args[:2] == ["python3", "tools/design_fir.py"], args
    assert "--out" not in args, "the recorded command writes the file in place"
    return args[2:]


def analog_db(args, freqs):
    """The analog filter's gain the FIR equalizes, from the CSV the command names (0 dB without)."""
    if "--analog" not in args:
        return np.zeros_like(freqs)
    rows = np.loadtxt(ROOT / args[args.index("--analog") + 1], delimiter=",", comments="#", ndmin=2)
    return np.interp(freqs, rows[:, 0], rows[:, 1])


def response_db(taps, fs):
    """Gain in dB on an FFT grid, with each band's edge frequency evaluated exactly as well."""
    h = taps / 32768.0
    freqs = np.fft.rfftfreq(FFT_LEN, d=1.0 / fs)
    gain = np.abs(np.fft.rfft(h, FFT_LEN))
    edges = np.array([0.0, PASS_EDGE, STOP_EDGE, fs / 2])
    n = np.arange(len(h))
    edge_gain = np.abs(np.exp(-2j * np.pi * np.outer(edges, n) / fs) @ h)
    freqs = np.concatenate([freqs, edges])
    gain = np.concatenate([gain, edge_gain])
    with np.errstate(divide="ignore"):
        return freqs, 20 * np.log10(gain)


def band_figures(taps, r, args):
    fs = r * FS_OUT
    freqs, db = response_db(taps, fs)
    passband = freqs <= PASS_EDGE
    stopband = (freqs >= STOP_EDGE) & (freqs <= fs / 2)
    combined = db[passband] + analog_db(args, freqs[passband])
    return combined.max(), combined.min(), -db[stopband].max()


@pytest.fixture(scope="module")
def committed():
    text = COEFFS.read_text(encoding="utf-8")
    return text, read_tables(text), read_figures(text), read_command(text)


def test_designed_response(committed):
    text, tables, figures, args = committed
    assert sorted(tables) == list(RATIOS), "a table for every R the hardware may choose (§6: 2, 3 or 4)"
    assert sorted(figures) == list(RATIOS)
    n_max = int(re.search(r"pub const N_MAX: usize = (\d+);", text).group(1))
    assert n_max == max(len(t) for t in tables.values())
    for r, taps in tables.items():
        n = len(taps)
        assert n % 2 == 1, f"R = {r}: an odd length, so the delay (N - 1) / 2 is a whole input sample"
        assert np.array_equal(taps, taps[::-1]), f"R = {r}: symmetric taps, so the phase is linear"
        assert taps.sum() == 32768, f"R = {r}: DC gain exactly 1 (sum {taps.sum()})"
        assert np.abs(taps).max() <= 32767
        pass_max, pass_min, stop = band_figures(taps, r, args)
        assert pass_max <= PASS_LIMIT_DB and pass_min >= -PASS_LIMIT_DB, f"R = {r}: passband {pass_max:+.4f} / {pass_min:+.4f} dB"
        assert stop >= STOP_LIMIT_DB, f"R = {r}: stopband only {stop:.2f} dB down"
        # The header's figures are these, to the places it writes.
        f = figures[r]
        assert (f["ks"], f["n"], f["half"]) == (r * FS_OUT // 1000, n, (n - 1) // 2), f
        assert abs(f["pass_max"] - pass_max) <= 0.002 and abs(f["pass_min"] - pass_min) <= 0.002, (f, pass_max, pass_min)
        assert abs(f["stop"] - stop) <= 0.02, (f, stop)
        assert f["us"] == round((n - 1) / 2 / (r * FS_OUT) * 1e6, 1), f


def run_tool(*args, out):
    return subprocess.run(
        [sys.executable, str(TOOL), *args, "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
    )


def test_coeffs_are_current(committed, tmp_path):
    _, _, _, args = committed
    out = tmp_path / "fir_coeffs.rs"
    proc = run_tool(*args, out=out)
    assert proc.returncode == 0, proc.stderr
    assert out.read_bytes() == COEFFS.read_bytes(), "fir_coeffs.rs is not what its recorded command writes"


def test_analog_droop_is_equalized(tmp_path):
    # A 2nd-order Butterworth at 30 kHz droops 0.78 dB at 20 kHz: the FIR alone misses the
    # passband, and the FIR's tilt makes up for it, so the two together are flat.
    csv_path = tmp_path / "analog.csv"
    f = np.arange(0, 100_001, 1000.0)
    g = -10 * np.log10(1 + (f / 30_000.0) ** 4)
    csv_path.write_text("# f_hz, gain_db\n" + "".join(f"{a:.0f},{b:.6f}\n" for a, b in zip(f, g)))
    out = tmp_path / "fir_coeffs.rs"
    proc = run_tool("--r", "4", "--analog", str(csv_path), out=out)
    assert proc.returncode == 0, proc.stderr
    text = out.read_text(encoding="utf-8")
    tables = read_tables(text)
    assert sorted(tables) == [4]
    taps = tables[4]
    args = ["--analog", str(csv_path)]
    pass_max, pass_min, stop = band_figures(taps, 4, args)
    assert pass_max <= PASS_LIMIT_DB and pass_min >= -PASS_LIMIT_DB, (pass_max, pass_min)
    assert stop >= STOP_LIMIT_DB
    freqs, db = response_db(taps, 4 * FS_OUT)
    at_20k = db[np.argmin(np.abs(freqs - PASS_EDGE))]
    assert 0.6 <= at_20k <= 0.95, f"the FIR alone should lift 20 kHz by about 0.78 dB, not {at_20k:+.3f}"
    assert "taps(r: usize)" in text and "4 => &TAPS_R4" in text and "2 => &TAPS_R2" not in text
    assert read_command(text) == ["--r", "4", "--analog", str(csv_path)], "the command must name the CSV it used"


@pytest.mark.parametrize(
    "rows, says",
    [
        ("0,0\n15000,-0.1\n", "from 0 Hz to at least 20000 Hz"),
        ("100,0\n30000,-1\n", "from 0 Hz to at least 20000 Hz"),
        ("0,0\n20000,-0.5\n10000,-0.1\n", "frequencies must increase"),
        ("0,0\n20000,nan\n", "must be a number"),
        ("0,0,1\n20000,-1,1\n", "two columns"),
    ],
)
def test_a_bad_analog_csv_is_refused(tmp_path, rows, says):
    csv_path = tmp_path / "analog.csv"
    csv_path.write_text(rows)
    out = tmp_path / "fir_coeffs.rs"
    proc = run_tool("--r", "2", "--analog", str(csv_path), out=out)
    assert proc.returncode == 1, proc.stderr
    assert says in proc.stderr, proc.stderr
    assert not out.exists()


def test_only_the_ratios_section_6_allows():
    for bad in ("1", "5"):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--r", bad, "--out", "/dev/null"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode != 0, bad
