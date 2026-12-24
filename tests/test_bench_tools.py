"""The bench tools (plan Task 11; design §13): each script proved on an input with a known answer.

Stand-in recordings are made by the simulator (`firmware/standin/examples/sim_recording.rs`): the
real hub code and the simulated board run a scripted session, and the hub's frames pass through the
real stand-in library, its capture subset included, into a ring drained at Full Speed USB's bulk
rate where a test says so. Scope and NI files are written here from known distributions. Every
script refuses to pass an empty or short input, and a recording with any LOST record.
"""

import json
import math
import shutil
import subprocess
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from scipy import integrate

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import a1_mic_noise  # noqa: E402
import a2_mic_band  # noqa: E402
import a3_shook_dc  # noqa: E402
import a4_photodiodes  # noqa: E402
import a5_ambient_lamps  # noqa: E402
import a6_booth_inputs  # noqa: E402
import b1_mic_in_situ  # noqa: E402
import b2_ground_strap  # noqa: E402
import b3_session_read  # noqa: E402
import bench  # noqa: E402
import frame_budget  # noqa: E402
import l1_link_margin  # noqa: E402
import l2_sample_delay  # noqa: E402
import l3_fiber_pull  # noqa: E402
import l4_joystick_latency  # noqa: E402
import linkref  # noqa: E402
import p1_hot_swap  # noqa: E402
import p2_discharge  # noqa: E402
import standin  # noqa: E402

FIRST = 3  # the first tick the simulated hub frames: Up after three ticks (design §8.6)
FS = bench.FRAME_HZ
DRAIN = standin.FS_BULK_BYTES_PER_S / FS  # bytes a frame period, Full Speed bulk at most (UNVERIFIED)

# One tick's inputs, as the simulator reads them (sim_recording.rs).
INPUT = np.dtype([("ch", "<i2", (8,)), ("nm", "u1"), ("why", "u1"), ("clip", "u1"), ("lever", "<i2"),
                  ("booth", "u1"), ("bay_a", "<u2"), ("bay_b", "<u2"), ("bits", "<u2"), ("amb_exp", "u1"),
                  ("amb_man", "<u4"), ("amb_conv", "u1")])
BUTTON, LEVER_IN, BUTTON_IN, LEVER_OK, BUTTON_OK = 1, 2, 4, 8, 16

SCRIPTS = {
    "a1": a1_mic_noise, "a2": a2_mic_band, "a3": a3_shook_dc, "a4": a4_photodiodes, "a5": a5_ambient_lamps,
    "a6": a6_booth_inputs, "l1": l1_link_margin, "l2": l2_sample_delay, "l3": l3_fiber_pull,
    "l4": l4_joystick_latency, "p1": p1_hot_swap, "p2": p2_discharge, "b1": b1_mic_in_situ,
    "b2": b2_ground_strap, "b3": b3_session_read, "frame_budget": frame_budget,
}


def quiet(n):
    """`n` ticks as TickInput::quiet gives them."""
    a = np.zeros(n, INPUT)
    a["ch"][:, 7] = 100
    a["booth"] = LEVER_IN | BUTTON_IN | LEVER_OK | BUTTON_OK
    a["bay_a"], a["bits"] = 7400, 0b0011
    a["amb_exp"], a["amb_man"], a["amb_conv"] = 3, 0x1_2345, 4
    return a


def simulate(path: Path, frames, *, test=None, inputs=None, commands=(), corrupt=(), gaps=(), restarts=(),
             edges=(), drain=None, outputs=None, seed=1, stop=None, phantom=None, opens_at=0) -> Path:
    """Run the simulator and give the recording's path."""
    cargo = shutil.which("cargo")
    assert cargo, "cargo is not on PATH: the bench tools are tested on the simulator's recordings"
    sub = standin.SUBSETS[test] if test else None
    sc = {"frames": frames, "seed": seed, "commands": [list(c) for c in commands],
          "corrupt_frames": list(corrupt), "gaps": [list(g) for g in gaps], "restarts": list(restarts),
          "edges": [list(e) for e in edges], "drain_bytes_per_frame": drain,
          "stop": stop, "phantom_100ua": phantom, "opens_at": opens_at,
          "capture": None if sub is None else {"channels": sub.mask, "words": sub.words}}
    if inputs is not None:
        assert inputs.dtype.itemsize == 34
        path.with_suffix(".in").write_bytes(inputs.tobytes())
        sc["inputs"] = str(path.with_suffix(".in"))
    if outputs:
        sc["outputs"] = str(outputs)
    path.with_suffix(".json").write_text(json.dumps(sc))
    proc = subprocess.run([cargo, "run", "--quiet", "--locked", "-p", "xhub-standin", "--example", "sim_recording",
                           "--", str(path.with_suffix(".json")), str(path)],
                          capture_output=True, text=True, cwd=ROOT, timeout=900)
    assert proc.returncode == 0, proc.stderr
    return path


def t_of(k: int) -> float:
    """Tick k's frame, seconds from the run's first frame."""
    return (k - FIRST) / FS


def code(volts: float) -> int:
    return int(np.clip(np.round(volts / bench.CODE_V), -32768, 32767))


def write_json(path: Path, doc) -> Path:
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def record_of(tmp_path, script, argv) -> tuple[int, str]:
    out = tmp_path / "record.md"
    out.unlink(missing_ok=True)
    rc = script.main([*map(str, argv), "--unit", "1", "--out", str(out)])
    return rc, out.read_text(encoding="utf-8")


# --- the shared arithmetic -------------------------------------------------------------------------


def test_a_weighting_matches_the_standard_table():
    # IEC 61672-1's tabulated A-weightings, as commonly quoted (UNVERIFIED against the standard).
    # The table is at nominal frequencies and rounded to 0.1 dB, so the equations land within
    # 0.15 dB of it (at 20 Hz they give -50.4 where the table says -50.5).
    for hz, db in [(20, -50.5), (100, -19.1), (1000, 0.0), (10_000, -2.5), (20_000, -9.3)]:
        assert 20 * math.log10(bench.a_weight(hz)) == pytest.approx(db, abs=0.15), hz


def test_percentile_is_the_nearest_rank():
    v = list(range(1, 101))
    assert bench.percentile(v, 50) == 50
    assert bench.percentile(v, 99.9) == 100
    assert bench.percentile(v, 1) == 1
    assert bench.percentile([5.0], 99.9) == 5.0
    assert bench.alias_hz(30_000) == 20_000 and bench.alias_hz(45_000) == 5_000 and bench.alias_hz(70_000) == 20_000


def test_every_stand_in_test_has_a_subset_that_fits_full_speed_usb():
    """The ruling on XH-014: each test's subset fits Full Speed bulk with margin (ARITH), where whole
    frames do not."""
    assert set(standin.SUBSETS) == set(SCRIPTS)
    whole = bench.FRAME_HZ * (5 + 8 + 27)  # a FRAME record of a v1.2 frame, every frame
    assert whole > standin.FS_BULK_BYTES_PER_S
    for name, sub in standin.SUBSETS.items():
        if sub is None:
            continue
        rate = standin.subset_rate(sub.mask, sub.words)
        assert rate * standin.SUBSET_MARGIN <= standin.FS_BULK_BYTES_PER_S, (name, rate)
    mics = standin.SUBSETS["a1"]
    assert (standin.bytes_per_frame(mics.mask, mics.words), standin.frames_per_record(mics.mask, mics.words)) == (6, 40)
    assert standin.subset_rate(mics.mask, mics.words) == pytest.approx(322_500)


# --- A1 --------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def a1_recording(tmp_path_factory):
    """Two seconds of white noise on both mics, A-weighted 2.0 µV rms input-referred, recorded
    through the A1 subset and a Full Speed drain."""
    n = FIRST + 2 * FS
    band = integrate.quad(lambda f: bench.a_weight(f) ** 2, 20, 20_000, limit=200)[0] / (FS / 2)
    sigma = 2.0e-6 * a1_mic_noise.GAIN / bench.CODE_V / math.sqrt(band)
    p = sigma ** 2 / 2  # codes -1, 0, +1, each sign with probability p: variance 2p
    assert 0 < p < 0.5
    rng = np.random.default_rng(11)
    a = quiet(n)
    for k in (0, 1):
        a["ch"][:, k] = rng.choice([-1, 0, 1], size=n, p=[p, 1 - 2 * p, p])
    path = tmp_path_factory.mktemp("a1") / "a1.rec"
    return simulate(path, n, test="a1", inputs=a, drain=DRAIN)


def test_a1_recovers_known_noise(a1_recording, tmp_path):
    out = a1_mic_noise.analyze(a1_recording)
    assert out.verdict == bench.PASS, out
    for mic in ("mic1_uV", "mic2_uV"):
        assert out.values[mic] == pytest.approx(2.0, rel=0.02)
    # The same noise at two-thirds the gain is 3.0 µV: over 2.8.
    hot = a1_mic_noise.analyze(a1_recording, gain=a1_mic_noise.GAIN * 2 / 3)
    assert hot.verdict == bench.FAIL and hot.values["mic1_uV"] == pytest.approx(3.0, rel=0.02)
    rc, text = record_of(tmp_path, a1_mic_noise, [a1_recording])
    assert rc == 0 and text.rstrip().endswith("**Result: PASS**") and "a1.rec" in text
    assert str(tmp_path) not in text, "the record names files by name only"


def test_b1_measures_both_mics(a1_recording, tmp_path):
    out = b1_mic_in_situ.analyze(a1_recording, a1_mic_noise.GAIN, "hub audible")
    assert out.verdict == bench.MEASURED
    assert out.values["mic1_uV"] == pytest.approx(2.0, rel=0.02)
    v = out.values["mic1_uV"] * 1e-6
    assert out.values["mic1_dBA"] == pytest.approx(20 * math.log10(v / 0.010 / 20e-6))
    rc, text = record_of(tmp_path, b1_mic_in_situ, [a1_recording, "--condition", "hub audible"])
    assert rc == 0 and "**Result: MEASURED**" in text


def mic_recordings(root: Path, test: str, phantom) -> Path:
    n = FIRST + int(1.1 * FS)
    a = quiet(n)
    a["ch"][:, :2] = np.where(np.arange(n) % 2, 1, -1)[:, None]
    return simulate(root / f"{test}-{phantom[0]}-{phantom[1]}.rec", n, test=test, inputs=a, drain=DRAIN, phantom=phantom)


@pytest.mark.parametrize("phantom, mic, why", [
    ((0, 48), "mic 1", ["reason 1", "0.0 to 0.0 mA", "no phantom load", "test plug", "step 4.1"]),  # a bare 150 Ω
    ((48, 24), "mic 2", ["reason 6", "2.4 to 2.4 mA", "a wrong phantom load", "3.1 to 7.0 mA"]),  # one leg of the plug
    ((90, 48), "mic 1", ["reason 6", "9.0 to 9.0 mA", "a wrong phantom load"]),
])
def test_a_mic_without_its_load_is_refused_with_what_is_missing(phantom, mic, why, tmp_path):
    """XH-093: A1, A2 and B1 say why a mic is not measured, in the hub's own reason and current."""
    tones = write_json(tmp_path / "tones.json", {"segments": []})
    for test, args in [("a1", []), ("a2", ["--tones", tones]), ("b1", ["--condition", "hub audible"])]:
        rec = mic_recordings(tmp_path, test, phantom)
        rc, text = record_of(tmp_path, SCRIPTS[test], [rec, *args])
        assert rc == 2 and f"{mic} is not measured" in text, text
        for w in why:
            assert w in text, (test, w, text)


def test_a1_takes_the_test_plug_and_records_its_current(tmp_path):
    """The plug of the runbook's step 4.1 draws 4.8 mA (tests/test_spice.py), and the firmware's own limits, which
    the script quotes, let it through."""
    rust = (ROOT / "firmware/core/src/phantom.rs").read_text(encoding="utf-8")
    assert "const LOW_UP_TO: u16 = 30;" in rust and "const HIGH_ABOVE: u16 = 70;" in rust
    assert bench.PHANTOM_OK_MA == (3.1, 7.0)
    out = a1_mic_noise.analyze(mic_recordings(tmp_path, "a1", (48, 48)))
    assert set(out.values) == {"mic1_uV", "mic2_uV"}
    assert sum("phantom current 4.8 to 4.8 mA" in line for line in out.lines) == 2


# --- A2 --------------------------------------------------------------------------------------------

# (Hz, input V rms, response against 1 kHz in dB): the known answer.
TONES = [(1000, 0.05, 0.0), (20, 0.05, -0.1), (100, 0.05, 0.0), (10_000, 0.05, -0.05), (20_000, 0.05, -0.3),
         (30_000, 0.1, -65.0), (45_000, 0.1, -70.0), (70_000, 0.1, -62.0)]
SEG = int(0.2 * FS)
GUARD = 0.01


@pytest.fixture(scope="module")
def a2_case(tmp_path_factory):
    n = FIRST + (len(TONES) + 1) * SEG
    a = quiet(n)
    k = np.arange(n)
    segs = []
    for i, (hz, vin, db) in enumerate(TONES + [(1000, None, None)]):
        lo, hi = FIRST + i * SEG, FIRST + (i + 1) * SEG
        tt = (k[lo:hi] - FIRST) / FS
        if vin is None:  # past full scale: clips
            x = np.clip(np.round(1.5 * 32768 * np.sin(2 * math.pi * hz * tt)), -32768, 32767)
            segs.append({"from_s": t_of(lo) + GUARD, "to_s": t_of(hi) - GUARD, "hz": hz, "clip": True})
        else:
            amp = vin * a2_mic_band.GAIN * 10 ** (db / 20) * math.sqrt(2) / bench.CODE_V
            x = np.round(amp * np.sin(2 * math.pi * bench.alias_hz(hz) * tt + 0.3))
            segs.append({"from_s": t_of(lo) + GUARD, "to_s": t_of(hi) - GUARD, "hz": hz, "vin_rms": vin})
        a["ch"][lo:hi, 0] = x
        a["ch"][lo:hi, 1] = x
    root = tmp_path_factory.mktemp("a2")
    return simulate(root / "a2.rec", n, test="a2", inputs=a, drain=DRAIN), segs, root


def test_a2_band_from_tones(a2_case, tmp_path):
    rec, segs, root = a2_case
    tones = write_json(root / "tones.json", {"segments": segs})
    out = a2_mic_band.analyze(rec, tones)
    assert out.verdict == bench.PASS, out
    for m in (1, 2):
        assert out.values[f"mic{m}_gain"] == pytest.approx(34.0, rel=1e-3)
        assert out.values[f"mic{m}_flat_db"] == pytest.approx(-0.3, abs=0.02)
        assert out.values[f"mic{m}_reject_db"] == pytest.approx(-62.0, abs=0.3)
        assert out.values[f"mic{m}_clip_clean"] is True
    # Told the input was 3 % lower than it was, the gain reads ×35.05: outside ±2 %.
    low = write_json(root / "low.json", {"segments": [dict(s, vin_rms=s["vin_rms"] * 0.97) if "vin_rms" in s else s
                                                      for s in segs]})
    out = a2_mic_band.analyze(rec, low)
    assert out.verdict == bench.FAIL and any("gain" in r for r in out.reasons)
    # A sweep without its out-of-band tones is not judged.
    short = write_json(root / "short.json", {"segments": [s for s in segs if s.get("hz", 0) < 30_000]})
    rc, text = record_of(tmp_path, a2_mic_band, [rec, "--tones", short])
    assert rc == 2 and "30 to 100 kHz" in text and "PASS" not in text


# --- A3 --------------------------------------------------------------------------------------------


def a3_recording(path, offsets):
    """Each of §13 A3's points for 0.3 s, read `offsets` (V) high, then an open BNC."""
    seg = int(0.3 * FS)
    plan = [{"volts": v} for v in a3_shook_dc.POINTS_V] + [{"open": True}]
    n = FIRST + len(plan) * seg
    a = quiet(n)
    steps = []
    for i, s in enumerate(plan):
        lo, hi = FIRST + i * seg, FIRST + (i + 1) * seg
        a["ch"][lo:hi, 2] = 3 if s.get("open") else code(s["volts"] + offsets.get(s["volts"], 0.001))
        steps.append({**s, "from_s": t_of(lo) + GUARD, "to_s": t_of(hi) - GUARD})
    rec = simulate(path, n, test="a3", inputs=a, drain=DRAIN)
    return rec, write_json(path.with_suffix(".steps.json"), {"steps": steps})


def test_a3_levels_classify(tmp_path):
    assert [a3_shook_dc.level(v) for v in (0.0, 0.0619, 0.062, 0.125, 0.1869, 0.187, 0.250, 5.0)] == [
        "0", "0", "0.125", "0.125", "0.125", "≥0.250", "≥0.250", "≥0.250"]
    out = a3_shook_dc.analyze(*a3_recording(tmp_path / "a3.rec", {}))
    assert out.verdict == bench.PASS, out
    read = {s["volts"]: s for s in out.values["steps"] if not s.get("open")}
    for v in (0.0, 0.125, 0.25, 1.0, 4.0):
        assert read[v]["error"] == pytest.approx(0.001, abs=bench.CODE_V), v
    assert [read[v]["level"] for v in (0.0, 0.125, 0.25)] == ["0", "0.125", "≥0.250"]
    assert read[5.0]["error"] == pytest.approx(-bench.CODE_V), "5.001 V clips at code 32767"
    (opened,) = [s for s in out.values["steps"] if s.get("open")]
    assert opened["volts"] == pytest.approx(3 * bench.CODE_V) and opened["level"] == "0"
    # 1.000 V read 3 mV high: beyond ±2 mV.
    out = a3_shook_dc.analyze(*a3_recording(tmp_path / "high.rec", {1.0: 0.003}))
    assert out.verdict == bench.FAIL and len(out.reasons) == 1, out.reasons
    assert out.reasons[0].startswith("1.000 V: error +2.9") and out.reasons[0].endswith("beyond ±2 mV")
    # 0.125 V read 63 mV low lands below the 62 mV threshold: misread as 0.
    out = a3_shook_dc.analyze(*a3_recording(tmp_path / "low.rec", {0.125: -0.063}))
    assert out.verdict == bench.FAIL and any("classifies as 0, not 0.125" in r for r in out.reasons), out.reasons


# --- A4 --------------------------------------------------------------------------------------------


def test_a4_round_trip_edges_and_a_dead_line(tmp_path):
    n = FIRST + int(0.8 * FS)
    a = quiet(n)
    period, lit = 500, 250  # a 10 ms cycle, lit for 5 ms
    k = np.arange(n)
    on = ((k - FIRST) % period) < lit
    a["ch"][:, 5] = np.where(on, code(2.0), 0)
    a["ch"][:, 6] = np.where(on, code(2.0), 0)
    rises = [int(i) for i in k[1:][on[1:] & ~on[:-1]]]
    falls = [int(i) for i in k[1:][~on[1:] & on[:-1]]]
    pulled = (0, 0.3, 0.5)
    edges = []
    for line in (0, 1):
        for f, lit_ in [(r, True) for r in rises] + [(f, False) for f in falls]:
            if line == pulled[0] and pulled[1] <= t_of(f) < pulled[2]:
                continue
            edges.append((f, line, lit_, 100))
    rec = simulate(tmp_path / "a4.rec", n, test="a4", inputs=a, edges=edges, drain=DRAIN,
                   commands=[(1000, "PD_THRESH", 1229, 1229)])
    rng = np.random.default_rng(4)
    delays = tmp_path / "delays.csv"
    bench.write_csv(delays, {"delay_ns": rng.normal(600, 5, 10_000)})
    out = a4_photodiodes.analyze(rec, delays, pulled)
    assert out.verdict == bench.PASS, out
    want_dead = sum(1 for r in rises if pulled[1] <= t_of(r) < pulled[2])
    assert want_dead == 20 and out.values["dead_inside"] == want_dead and out.values["dead_outside"] == 0
    assert out.values["pd1_lit_v"] == pytest.approx(2.0, abs=bench.CODE_V)
    assert out.values["delay_fixed_ns"] == pytest.approx(600, abs=0.5)
    # Said pulled at another time, the steps it left dead are "dead where no fiber was pulled".
    out = a4_photodiodes.analyze(rec, delays, (1, 0.3, 0.5))
    assert out.verdict == bench.FAIL
    rc, text = record_of(tmp_path, a4_photodiodes, [rec, "--delays", delays])
    assert rc == 2 and "pulled" in text


# --- A5 --------------------------------------------------------------------------------------------


def test_a5_compares_lamps_on_with_off(tmp_path):
    seg = int(1.05 * FS)
    n = FIRST + 3 * seg
    a = quiet(n)
    a["amb_exp"], a["amb_conv"] = 0, 4
    base = 100_000  # 43.75 lux: 1 % is 0.4375 lux, more than the 0.056 lux step at field 4
    for i, extra in enumerate((0, 500, 1500)):
        a["amb_man"][FIRST + i * seg:FIRST + (i + 1) * seg] = base + extra
    rec = simulate(tmp_path / "a5.rec", n, test="a5", inputs=a, drain=DRAIN)
    span = [(t_of(FIRST + i * seg) + GUARD, t_of(FIRST + (i + 1) * seg) - GUARD) for i in range(3)]
    small = write_json(tmp_path / "small.json", {"steps": [{"from_s": span[0][0], "to_s": span[0][1], "lamps": "off"},
                                                          {"from_s": span[1][0], "to_s": span[1][1], "lamps": "on"}]})
    out = a5_ambient_lamps.analyze(rec, small)
    assert out.verdict == bench.PASS, out
    assert out.values["off_lux"] == pytest.approx(base * 437.5e-6, rel=1e-3)
    assert out.values["allowed_lux"] == pytest.approx(0.01 * base * 437.5e-6, rel=1e-3)
    assert out.values["changes_lux"][0] == pytest.approx(500 * 437.5e-6, rel=0.05)
    big = write_json(tmp_path / "big.json", {"steps": [{"from_s": span[0][0], "to_s": span[0][1], "lamps": "off"},
                                                      {"from_s": span[2][0], "to_s": span[2][1], "lamps": "on"}]})
    assert a5_ambient_lamps.analyze(rec, big).verdict == bench.FAIL
    assert a5_ambient_lamps.step_lux(4) == pytest.approx(0.056, rel=0.001)
    assert a5_ambient_lamps.step_lux(8) == pytest.approx(0.0035, rel=0.001)


# --- A6 --------------------------------------------------------------------------------------------


def test_a6_counts_transitions(tmp_path):
    n = FIRST + 50_000
    a = quiet(n)
    lever = np.zeros(n, np.int64)
    ramp = lambda lo, hi, c0, c1: np.linspace(c0, c1, hi - lo).round().astype(np.int64)  # noqa: E731
    for lo, hi, c0, c1, hold in [(1000, 6000, 0, 30_000, 8000), (8000, 13_000, 30_000, 0, 20_000),
                                 (20_000, 25_000, 0, 30_000, 27_000), (27_000, 32_000, 30_000, 0, n)]:
        lever[lo:hi] = ramp(lo, hi, c0, c1)
        lever[hi:hold] = c1
    a["lever"] = lever
    button = np.zeros(n, bool)
    button[3000:4000] = True
    button[[3001, 3003, 3998]] = False  # bounces within the lockout
    button[36_000:36_002] = True  # shorter than the lockout
    a["booth"] = np.where(button, BUTTON, 0) | LEVER_IN | BUTTON_IN | LEVER_OK | BUTTON_OK
    a["booth"][40_000:41_000] &= 0xFF ^ LEVER_IN
    a["booth"][42_000:42_500] &= 0xFF ^ BUTTON_IN
    a["booth"][44_000:44_200] &= 0xFF ^ LEVER_OK  # each input's own fault line, then both
    a["booth"][45_000:45_100] &= 0xFF ^ BUTTON_OK
    a["booth"][46_000:46_100] &= 0xFF ^ (LEVER_OK | BUTTON_OK)
    rec = simulate(tmp_path / "a6.rec", n, test="a6", inputs=a, drain=DRAIN,
                   commands=[(15_000, "LEVER_THRESH", 20_000, 2_000)])
    out = a6_booth_inputs.analyze(rec)
    assert out.verdict == bench.PASS, out
    # The known answer, from the reference debounce (tools/linkref.py) over the same inputs, from
    # the first framed tick; the new setting is in force well before the second sweep.
    raws = [(int(c), bool(b & BUTTON), bool(b & LEVER_IN), bool(b & BUTTON_IN),
             (bool(b & LEVER_OK), bool(b & BUTTON_OK)))
            for c, b in zip(lever[FIRST:], a["booth"][FIRST:])]
    words, lever_nm = linkref.debounce(50, 16384, 1638, raws, lever_thresh_at=[(17_000 - FIRST, 20_000, 2_000)])
    words = np.array(words)
    for bit, name in ((0, "lever"), (1, "button")):
        st, nm = words >> bit & 1, words >> (bit + 8) & 1
        both = (nm[1:] == 0) & (nm[:-1] == 0)
        ups = np.nonzero(both & (st[1:] > st[:-1]))[0] + 1
        downs = np.nonzero(both & (st[1:] < st[:-1]))[0] + 1
        assert out.values[f"{name}_presses"] == len(ups), name
        assert out.values[f"{name}_releases"] == len(downs), name
        if bit == 0:
            codes = lever[FIRST:]
            assert out.values["lever_set_codes"] == [int(codes[i]) for i in ups]
            assert out.values["lever_clear_codes"] == [int(codes[i]) for i in downs]
            assert len(ups) == 2 and codes[ups[0]] >= 16384 and codes[ups[1]] >= 20_000
            assert codes[downs[0]] <= 16384 - 1638 and codes[downs[1]] <= 18_000
        spans = out.values[f"{name}_nm_spans"]
        want = a6_booth_inputs.spans(bench.load_run(rec, channels=(8,), slow=True, digital=True), nm == 1)
        assert spans == want and len(spans) == 4, (name, spans)
    assert out.values["button_presses"] == 2, "a bounced press and a short one: two presses"
    assert out.values["lockout_100us"] == 50
    assert out.values["lever_settings"] == [(16384, True), (20_000, False)]
    assert len(out.values["both_nm_spans"]) == 2, "the start-up hold, and the fault of both"
    a6_judges_what_the_hub_did(rec, out.values)


def a6_judges_what_the_hub_did(rec, good):
    """The same run, doctored as a faulty hub would have sent it: each fault fails A6."""
    def judged(doctor):
        run = bench.load_unbroken(rec, 0, "", channels=(8,), slow=True, digital=True)
        doctor(run)
        real = bench.load_unbroken
        bench.load_unbroken = lambda *a, **k: run
        try:
            return a6_booth_inputs.analyze(rec)
        finally:
            bench.load_unbroken = real

    assert judged(lambda run: None).verdict == bench.PASS
    set_at = int(np.nonzero(np.diff(bench.load_run(rec, digital=True).digital & 1) == 1)[0][0]) + 1

    def early(run):  # the lever's bit set 300 codes below the threshold
        run.channels[8][set_at] = good["lever_set_codes"][0] - 300

    def bounce(run):  # the button reported open and closed again 220 and 440 frames into its press
        press = int(np.nonzero(np.diff(run.digital >> 1 & 1) == 1)[0][0]) + 1
        run.digital[press + 220:press + 440] &= ~np.uint16(2)

    def sentinel(run):  # 0x8000 on channel 8 in a frame bit 8 calls measured
        run.channels[8][set_at + 5] = bench.NOT_MEASURED

    for doctor, why in [(early, "lever set below its threshold"), (bounce, "button: transitions less than one lockout"),
                        (sentinel, "bit 8 and channel 8's 0x8000 differ")]:
        out = judged(doctor)
        assert out.verdict == bench.FAIL and any(r.startswith(why) for r in out.reasons), (why, out.reasons)


def a6_fault_run(tmp_path, name, *, press_at=(), faults=(), n=FIRST + 50_000):
    """A recording with the button closed over each of `press_at` and each input's fault line low over each of
    `faults` ((line, from, to)), hands off otherwise."""
    a = quiet(n)
    for lo, hi in press_at:
        a["booth"][lo:hi] |= BUTTON
    for line, lo, hi in faults:
        a["booth"][lo:hi] &= 0xFF ^ line
    return simulate(tmp_path / f"{name}.rec", n, test="a6", inputs=a, drain=DRAIN)


def test_a6_fails_a_press_just_before_a_not_measured_span(tmp_path):
    """The defect the booth's circuit removes (final review finding 1): a cable shorted at 20,000 reads as a press
    for 3 to 11 ms, and only then as not measured."""
    fault = (BUTTON_OK, 20_000, 21_000)
    for ms, fails in [(0.02, True), (3, True), (9.98, True), (10, True), (10.02, False)]:
        lead = round(ms * 50)
        rec = a6_fault_run(tmp_path, "short", press_at=[(20_000 - lead, 20_000)], faults=[fault])
        out = a6_booth_inputs.analyze(rec, "button")
        assert (out.verdict == bench.FAIL) == fails, (ms, out)
        if fails:
            frame = 20_000 - lead - FIRST
            assert any(f"button: pressed at frame {frame}" in r for r in out.reasons), (ms, out.reasons)
            # The operator pressed it: said by its frame, and by no other.
            marked = a6_booth_inputs.analyze(rec, "button", [f"button:{frame}"])
            assert marked.verdict == bench.PASS, marked
            for wrong in (f"button:{frame + 1}", f"lever:{frame}", "button", "button:-1"):
                with pytest.raises(bench.Refused, match="on-purpose"):
                    a6_booth_inputs.analyze(rec, "button", [f"button:{frame}", wrong])
    # Still pressed when it comes back, 6 ms after the last fault: the change across a span counts too.
    rec = a6_fault_run(tmp_path, "back", press_at=[(20_100, 20_900)], faults=[(BUTTON_OK, 20_000, 20_200), (BUTTON_OK, 20_750, 20_800)])
    out = a6_booth_inputs.analyze(rec, "button")
    assert out.verdict == bench.FAIL and any("button: pressed" in r for r in out.reasons), out


def test_a6_holds_each_fault_to_its_own_input(tmp_path):
    for line, own, other in [(LEVER_OK, "lever", "button"), (BUTTON_OK, "button", "lever")]:
        rec = a6_fault_run(tmp_path, own, faults=[(line, 20_000, 20_001), (line, 30_000, 31_000)])
        out = a6_booth_inputs.analyze(rec, own)
        assert out.verdict == bench.PASS, out
        assert len(out.values[f"{own}_nm_spans"]) == 3 and len(out.values[f"{other}_nm_spans"]) == 1
        for named in (other, "both"):
            out = a6_booth_inputs.analyze(rec, named)
            assert out.verdict == bench.FAIL and any(r.startswith(f"{other}: its cable's fault") for r in out.reasons), out
        assert any(r.startswith(f"{own}: not measured in 2 spans") for r in a6_booth_inputs.analyze(rec, other).reasons)
        with pytest.raises(bench.Refused):  # without --fault the sweep and the round trip are still needed
            a6_booth_inputs.analyze(rec)
    # The command line carries both options to the judgment.
    rec = a6_fault_run(tmp_path, "cli", press_at=[(19_900, 19_950)], faults=[(BUTTON_OK, 20_300, 20_400)])
    frame = 19_900 - FIRST
    rc, text = record_of(tmp_path, a6_booth_inputs, [rec, "--fault", "button"])
    assert rc == 1 and f"button: pressed at frame {frame}" in text and "released" in text
    rc, text = record_of(tmp_path, a6_booth_inputs, [rec, "--fault", "button", "--on-purpose", f"button:{frame}",
                                                     "--on-purpose", f"button:{frame + 250}"])
    assert rc == 0 and text.count("made on purpose") == 2, text


# --- L1 --------------------------------------------------------------------------------------------


def test_l1_counts_crc(tmp_path):
    bad = [2000, 5001, 9000, 12_345, 18_000]
    rec = simulate(tmp_path / "l1.rec", 20_000, test="l1", corrupt=bad, drain=DRAIN)
    out = l1_link_margin.analyze(rec, 1.5, minimum_s=0.1)
    assert out.verdict == bench.FAIL
    assert (out.values["crc_errors"], out.values["bad_ticks"], out.values["missing"]) == (5, 5, 5)
    clean = simulate(tmp_path / "clean.rec", 20_000, test="l1", drain=DRAIN)
    assert l1_link_margin.analyze(clean, 1.5, minimum_s=0.1).verdict == bench.PASS
    assert l1_link_margin.analyze(clean, -0.5, minimum_s=0.1).verdict == bench.FAIL, "a closed eye"
    rc, text = record_of(tmp_path, l1_link_margin, [clean, "--eye-margin-ns", 1.5])
    assert rc == 2 and "§13 L1" in text and "PASS" not in text, "0.4 s is not 8 h"


# --- L2, L4, frame budget, B2: the scope's and the NI's files -------------------------------------


def test_l2_reports_delay_and_jitter(tmp_path):
    rng = np.random.default_rng(2)
    f = tmp_path / "l2.csv"
    bench.write_csv(f, {"delay_ns": rng.normal(1234.4, 3.0, 20_000)})
    out = l2_sample_delay.analyze(f)
    assert out.verdict == bench.PASS and out.values["delay_ns"] == 1234
    assert out.values["jitter_ns"] == pytest.approx(3.0, rel=0.03)
    bench.write_csv(f, {"delay_ns": rng.normal(1234.4, 12.0, 20_000)})
    assert l2_sample_delay.analyze(f).verdict == bench.FAIL


def test_l4_percentile(tmp_path):
    rng = np.random.default_rng(5)
    f = tmp_path / "l4.csv"
    for tail, verdict in [(10, bench.PASS), (11, bench.FAIL)]:
        body = rng.uniform(20, 60, 10_000 - tail)
        v = rng.permutation(np.concatenate([body, np.full(tail, 150.0)]))
        bench.write_csv(f, {"latency_us": v})
        out = l4_joystick_latency.analyze(f)
        # Nearest rank: the 9990th smallest of 10,000.
        assert out.values["p999_us"] == pytest.approx(np.sort(v)[9989]), tail
        assert out.verdict == verdict, tail


def test_frame_budget_against_a_frame(tmp_path):
    rng = np.random.default_rng(6)
    f = tmp_path / "busy.csv"
    n = 50_001

    def judged(high):
        bench.write_csv(f, {"high_ns": high})
        return frame_budget.analyze(f, 3)

    # Two high times a frame, as firmware/hub/src/busy.rs gives them. With the wait of up to 12.174 µs between
    # them (ARITH) such a frame's answer leaves more than 20 µs after its tick; the work alone is under it.
    before, after = rng.uniform(300, 500, n), rng.uniform(8000, 15_000, n)
    high = np.column_stack([before, after]).ravel()
    out = judged(high)
    assert out.verdict == bench.PASS, out
    assert (before + after).max() <= out.values["max_ns"] <= before.max() + after.max()
    assert out.values["median_ns"] == pytest.approx(np.median(before + after), rel=0.01)
    assert judged(high[1:]).verdict == bench.PASS, "a capture that starts in a wait reads the same"
    # One frame's work 20 µs, wherever in the pair the time went.
    for extra in ((400.0, 19_600.0), (6_000.0, 14_000.0)):
        slow = high.copy()
        slow[34:36] = extra
        assert judged(slow).verdict == bench.FAIL and judged(slow[1:]).verdict == bench.FAIL
    # A short high time the scope did not see, or a wait it did not: worse, never better.
    assert judged(np.delete(high, 34)).values["max_ns"] >= high[33] + high[35]
    merged = np.delete(high, 34)
    merged[34] = high[34] + 12_174 + high[35]
    assert judged(merged).verdict == bench.FAIL
    for bad in (0.0, float("nan")):
        broken = high.copy()
        broken[5] = bad
        with pytest.raises(bench.Refused):
            judged(broken)
    with pytest.raises(bench.Refused, match="fewer than 50000 frames"):
        judged(high[:99_998])


def test_b2_compares_two_traces(tmp_path):
    rng = np.random.default_rng(7)
    o, c = tmp_path / "open.csv", tmp_path / "closed.csv"
    bench.write_csv(o, {"uV": 3.0 + rng.normal(0, 5.0, 40_000)})
    bench.write_csv(c, {"uV": -1.0 + rng.normal(0, 2.5, 40_000)})
    out = b2_ground_strap.analyze(o, c)
    assert out.verdict == bench.MEASURED
    assert out.values["change_db"] == pytest.approx(20 * math.log10(0.5), abs=0.1)


# --- L3 and B3: the board's outputs from the simulator --------------------------------------------


@pytest.fixture(scope="module")
def pulled_fiber(tmp_path_factory):
    """The board's outputs while the clock fiber is out from tick 1000 to tick 2000."""
    root = tmp_path_factory.mktemp("l3")
    csv = root / "outputs.csv"
    simulate(root / "l3.rec", 3000, gaps=[(1000, 2000)], outputs=csv)
    return csv, (1000 + 1) * 20e-6, (2000 + 1) * 20e-6


def test_l3_sentinel_within_5_ms(pulled_fiber, tmp_path):
    csv, pulled, back = pulled_fiber
    out = l3_fiber_pull.analyze(csv, pulled, back)
    assert out.verdict == bench.PASS, out
    assert max(out.values["to_sentinel_s"]) < 0.2e-3 and max(out.values["recovered_s"]) < 0.5e-3
    rc, text = record_of(tmp_path, l3_fiber_pull, [csv, "--pulled-at", pulled, "--reconnected-at", back])
    assert rc == 0 and "**Result: PASS**" in text


def test_l3_fails_a_late_sentinel(tmp_path):
    # The sentinel 6 ms after the pull on one output: a failure.
    t = np.arange(0, 0.05, 20e-6)
    cols = {"t_s": t, **{f"out{k}": np.where((t >= 0.01) & (t < 0.04), -5.0, 0.0) for k in range(9)}}
    cols["out4"] = np.where((t >= 0.016) & (t < 0.04), -5.0, 0.0)
    f = tmp_path / "late.csv"
    bench.write_csv(f, cols)
    out = l3_fiber_pull.analyze(f, 0.01, 0.04)
    assert out.verdict == bench.FAIL and out.reasons == ["out4: no sentinel within 5 ms of the pull"], out.reasons
    # An output still at the sentinel after the fiber is back: a failure too.
    cols["out4"] = np.where(t >= 0.01, -5.0, 0.0)
    bench.write_csv(f, cols)
    out = l3_fiber_pull.analyze(f, 0.01, 0.04)
    assert out.verdict == bench.FAIL and out.reasons == ["out4: did not recover after reconnecting"], out.reasons


def test_b3_compares_the_reader(pulled_fiber, tmp_path):
    csv, _, _ = pulled_fiber
    c = bench.read_csv(csv, ["t_s"] + [f"out{k}" for k in range(9)])
    reading = {}
    for k in range(9):  # wl-xpreproc's reading, written here sample by sample
        spans, start = [], None
        for i, (t, v) in enumerate(zip(c["t_s"], c[f"out{k}"])):
            if v <= -4.90 and start is None:
                start = t
            if v > -4.90 and start is not None:
                spans.append([start, t])
                start = None
        reading[str(k)] = spans
    # Two spans on every output: before the hub's first frame, and the fiber out.
    assert all(len(s) == 2 for s in reading.values()), reading
    good = write_json(tmp_path / "reader.json", {"channels": reading})
    assert b3_session_read.analyze(csv, good, minimum_s=0.01).verdict == bench.PASS
    reading["3"][0][1] += 1e-3
    off = write_json(tmp_path / "off.json", {"channels": reading})
    out = b3_session_read.analyze(csv, off, minimum_s=0.01)
    assert out.verdict == bench.FAIL and any("channel 3" in r for r in out.reasons)
    with pytest.raises(bench.Refused):
        b3_session_read.analyze(csv, None, minimum_s=0.01)
    with pytest.raises(bench.Refused):
        b3_session_read.analyze(csv, good)  # 60 ms is not a session


# --- P1, P2 ----------------------------------------------------------------------------------------

A_SUPPLIES, B_SUPPLIES = 0b0001_0011, 0b0011_0001  # both present; bay A or bay B supplying (Call 6)


def swaps_input(swaps: int, every: int):
    n = FIRST + (swaps + 1) * every
    a = quiet(n)
    a["bay_b"] = 7300
    for i in range(swaps + 1):
        a["bits"][FIRST + i * every:FIRST + (i + 1) * every] = A_SUPPLIES if i % 2 == 0 else B_SUPPLIES
    return n, a


def test_p1_counts_swaps_and_a_reset_fails(tmp_path):
    n, a = swaps_input(101, 200)
    rec = simulate(tmp_path / "p1.rec", n, test="p1", inputs=a, drain=DRAIN)
    out = p1_hot_swap.analyze(rec)
    assert out.verdict == bench.PASS and out.values["swaps"] == 101, out
    reset = simulate(tmp_path / "reset.rec", n, test="p1", inputs=a, drain=DRAIN, restarts=[10_000])
    out = p1_hot_swap.analyze(reset)
    assert out.verdict == bench.FAIL and any("missing" in r for r in out.reasons), out
    n, a = swaps_input(60, 200)
    few = simulate(tmp_path / "few.rec", n, test="p1", inputs=a, drain=DRAIN)
    with pytest.raises(bench.Refused):
        p1_hot_swap.analyze(few)


def test_p2_builds_a_table(tmp_path):
    on, off = 150_000, 5_000
    n = FIRST + on + off
    a = quiet(n)
    k = np.arange(n) - FIRST
    pct = np.clip(100 * (1 - k / on), 0, 100)
    volts = lambda p: 6000 + 24 * p  # noqa: E731  the known curve, mV at p % charge
    a["bay_a"] = np.where(k < on, np.round(volts(pct)), 0)
    a["bits"] = np.where(k < on, 0b0011, 0)
    rec = simulate(tmp_path / "p2.rec", n, test="p2", inputs=a, drain=DRAIN)
    out, kept = p2_discharge.analyze(rec, "A", "test pack")
    assert out.verdict == bench.MEASURED
    assert out.values["runtime_s"] == pytest.approx(on / FS, abs=64 / FS)
    assert [p for _, p in kept] == list(range(0, 101, 5))
    for mv, p in kept:
        assert mv == pytest.approx(volts(p), abs=3), p
    # ChargeTable's rules (firmware/core/src/battery.rs): two points or more, voltages strictly
    # rising, charge never falling, at most 100.
    assert len(kept) >= 2 and all(b[0] > a_[0] and b[1] >= a_[1] for a_, b in zip(kept, kept[1:]))
    assert all(p <= 100 for _, p in kept)
    table = tmp_path / "table.json"
    rc, text = record_of(tmp_path, p2_discharge, [rec, "--bay", "A", "--pack", "test pack", "--table", table])
    assert rc == 0 and p2_discharge.table_rust(kept, "test pack") in text
    body = ", ".join(f"({mv}, {p})" for mv, p in kept)
    assert f"ChargeTable {{ points: &[{body}], provisional: false }};" in text
    assert json.loads(table.read_text())["points"] == [list(p) for p in kept]
    with pytest.raises(bench.Refused, match="no pack at the start"):
        p2_discharge.analyze(rec, "B", "no pack in bay B")
    # A run that stops before the pack cuts off is not a discharge.
    cut = simulate(tmp_path / "cut.rec", FIRST + 20_000, test="p2", inputs=a[:FIRST + 20_000], drain=DRAIN)
    with pytest.raises(bench.Refused, match="still present at the end"):
        p2_discharge.analyze(cut, "A", "test pack")


def discharge_input(n: int, on: int, bay: str = "a"):
    """One pack alone, from 8.4 V to 5.3 V over `on` frames, its bits as the hub's provisional table sets them."""
    a = quiet(n)
    k = np.arange(n) - FIRST
    mv = np.round(8400 - 3100 * np.clip(k / on, 0, 1))
    a["bay_a"], a["bay_b"] = 0, 0
    a[f"bay_{bay}"] = mv
    bits = 0b0011 | (mv <= 7000) << 2 | (mv <= 6600) << 3
    a["bits"] = bits << (4 if bay == "b" else 0)
    return a


def curve(pct):
    return 5300 + 31 * pct


@pytest.fixture(scope="module")
def single_pack(tmp_path_factory):
    """A discharge on one pack, to the hub's stop: the last frame cut through, then nothing, and the PING that
    closes the recording 1.2 s later."""
    on = 60_000
    n = FIRST + on + int(1.3 * FS)
    ping = [(FIRST + on + int(1.2 * FS), "PING")]
    root = tmp_path_factory.mktemp("p2")
    stop = {"at": FIRST + on, "sent": 11}

    def make(name, **changed):
        args = {"inputs": discharge_input(n, on), "commands": ping, "stop": stop, **changed}
        return simulate(root / f"{name}.rec", n, test="p2", drain=DRAIN, **args)

    return make, on, n


@pytest.mark.parametrize("bay", ["A", "B"])
def test_p2_takes_a_discharge_on_one_pack_to_the_hubs_stop(single_pack, bay, tmp_path):
    """XH-091: a hub on one pack stops with the pack still present."""
    make, on, n = single_pack
    rec = make(f"stop{bay}", inputs=discharge_input(n, on, bay.lower()))
    held = bench.load_run(rec, slow=True)
    assert held.bad_frames and held.frames == on, "the stop cut through one frame"
    out, kept = p2_discharge.analyze(rec, bay, "test pack")
    assert out.verdict == bench.MEASURED and not out.reasons, out
    assert out.values["runtime_s"] == pytest.approx(on / FS, abs=64 / FS) and not out.values["restarted"]
    assert out.values["last_mv"] == pytest.approx(5300, abs=5)
    assert [p for _, p in kept] == list(range(0, 101, 5))
    for mv, p in kept:
        assert mv == pytest.approx(curve(p), abs=4), p
    (ended,) = [line for line in out.lines if line.startswith("the end: ")]
    # "Critical" from 6.60 V: 1.3 V of the 3.1 V above the stop, so 41.9 % of the 1.2 s.
    assert "the hub stopped" in ended and "first showed 0.5 s before" in ended and "no frame in the 1.2 s" in ended
    assert "BAD_FRAME" in ended


def test_p2_says_when_the_hub_started_again(single_pack, monkeypatch):
    monkeypatch.setattr(bench.Stream, "BLOCK", 1000)  # many blocks after the stop, none of them used
    make, on, _ = single_pack
    whole = p2_discharge.analyze(make("once"), "A", "x")[1]
    again = make("again", commands=(), stop={"at": FIRST + on, "sent": 11, "again": FIRST + on + 25_000})
    out, kept = p2_discharge.analyze(again, "A", "x")
    assert out.verdict == bench.MEASURED and out.values["restarted"]
    assert any("STARTED AGAIN: a frame 0.500 s after its stop" in r for r in out.reasons)
    assert kept == whole, "the table is the discharge's alone"


def test_p2_refuses_what_only_looks_like_a_stop(single_pack):
    make, on, n = single_pack
    fresh = discharge_input(n, on)
    fresh["bits"] = 0b0011
    for name, changed, why in [
        ("cut", {"commands": ()}, "nothing shows that the hub stopped"),  # the recording may have ended first
        ("early", {"commands": [(FIRST + on + 10_000, "PING")]}, "nothing shows that the hub stopped"),  # 0.2 s
        ("fiber", {"inputs": fresh}, '"critical" bit clear'),
        ("frame", {"corrupt": [30_000]}, "1 BAD_FRAME records before the end; 1 frames missing before the end"),
        ("short", {"gaps": [(30_000, 34_000)]}, "missing before the end"),  # 0.08 s: too short for a restart
    ]:
        with pytest.raises(bench.Refused, match=why):
            p2_discharge.analyze(make(name, **changed), "A", "x")


# --- long recordings, as a stream --------------------------------------------------------------------


def test_a_stream_reads_what_a_run_holds(tmp_path, monkeypatch):
    """`Stream` against `load_run`, frame by frame and count by count, over a run with everything in it."""
    n = 30_000
    a = discharge_input(n, n)
    rec = simulate(tmp_path / "all.rec", n, test="p2", inputs=a, corrupt=[5000, 5001, 17_000], gaps=[(9000, 9400)],
                   commands=[(20_000, "PING")], restarts=[25_000], drain=DRAIN)
    whole = simulate(tmp_path / "whole.rec", 2000, inputs=a[:2000], corrupt=[700])  # FRAME records
    monkeypatch.setattr(bench.Stream, "BLOCK", 1000)
    for path in (rec, whole):
        run, s = bench.load_run(path, slow=True), bench.Stream(path, slow=True)
        blocks = list(s)
        assert len(blocks) > 1
        for name in ("index", "seq", "slow"):
            assert np.array_equal(np.concatenate([getattr(b, name) for b in blocks]), getattr(run, name)), name
        assert (s.frames, s.missing, s.seconds, s.problems) == (run.frames, run.missing, run.seconds, run.problems)
        assert s.bad_frames == len(run.bad_frames) == sum(b.bad_before for b in blocks) + s.bad_after > 0
        assert s.bad_ticks == len({b["tick_cycle"] for b in run.bad_frames})
        assert s.crc_ticks == len({b["tick_cycle"] for b in run.bad_frames if b["why"] == "bad_crc"}) > 0
        assert s.first_cycle == run.first_cycle
    assert s.last_command_cycle is None
    s = bench.Stream(rec, slow=True)
    list(s)
    assert s.last_command_cycle == standin.read_recording(rec).commands[-1]["tick_cycle"]


def long_recording(path: Path, test: str, seconds: int) -> Path:
    """A recording as the stand-in would send it, written here since the simulator is too slow for minutes of it:
    a slow discharge for P2 and swaps for P1 (the slow word), or L1's counter, then the closing PING."""
    n = seconds * FS
    sub = standin.SUBSETS[test]
    per = standin.frames_per_record(sub.mask, sub.words)
    with open(path, "wb") as out:
        for k in range(0, n, per):
            tick = np.arange(k, min(k + per, n))
            data = b""
            if sub.slow:
                mv = (8400 - 3100 * tick // n).astype("<u2")
                bits = 0b0011 | (mv <= 6600) << 3
                if test == "p1":
                    bits = np.where(tick // (n // 120) % 2, B_SUPPLIES, A_SUPPLIES)
                data = np.select([tick % 64 == 6, tick % 64 == 8], [mv, bits]).astype("<u2").tobytes()
            out.write(standin.encode_record({"kind": "samples", "tick_cycle": 2948 + 3000 * k, "seq": k % 64 << 2 | k % 4,
                                             "channels": sub.mask, "words": sub.words, "count": len(tick), "data": data}))
        out.write(standin.encode_record({"kind": "command", "tick_cycle": 2948 + 3000 * (n + 2 * FS),
                                         "chunks": linkref.encode_command({"op": "PING"}, version="1.2")}))
    return path


def peak_bytes(work) -> int:
    """The most memory `work` held at once, Python's and numpy's allocations."""
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


# (test, what it runs on a recording, seconds of the short and of the long one)
STREAMED = {
    "p2": (lambda f: p2_discharge.main([str(f), "--out", str(f) + ".md"]), 8, 40),
    "p1": (lambda f: p1_hot_swap.main([str(f), "--out", str(f) + ".md"]), 8, 40),
    "l1": (lambda f: l1_link_margin.main([str(f), "--eye-margin-ns", "1", "--out", str(f) + ".md"]), 40, 1600),
}


@pytest.mark.parametrize("name", sorted(STREAMED))
def test_a_long_recording_is_never_held(name, tmp_path, monkeypatch):
    """XH-091: the whole script, its record included, on a short recording and on one several times as long. The
    memory may grow by a twentieth of the bytes the file grew by, so holding the file, its records, its frames, or
    even one reading in 64 would fail."""
    monkeypatch.setattr(l1_link_margin.analyze, "__defaults__", (1.0,))
    monkeypatch.setattr(bench.Stream, "BLOCK", 4096)  # a small working set, for what grows to show beside it
    run, short_s, long_s = STREAMED[name]
    short, long = (long_recording(tmp_path / f"{s}.rec", name, s) for s in (short_s, long_s))
    grew = long.stat().st_size - short.stat().st_size
    assert short.stat().st_size > 2 * standin.READ_PIECE, "the short one must already fill the pieces it is read in"
    results = []
    peaks = [peak_bytes(lambda f=f: results.append(run(f))) for f in (short, long)]
    assert results == [0, 0], (tmp_path / f"{long_s}.rec.md").read_text(encoding="utf-8")
    assert long.stat().st_size > 2 * peaks[0], "holding the long file, once, must show in the peak"
    assert peaks[1] - peaks[0] < grew / 20, (peaks, grew)


def test_the_summary_does_not_hold_the_recording(tmp_path, capsys):
    short, long = (long_recording(tmp_path / f"{s}.rec", "l1", s) for s in (40, 400))
    peaks = [peak_bytes(lambda f=f: standin.main(["summary", str(f)])) for f in (short, long)]
    assert json.loads(capsys.readouterr().out.splitlines()[-1])["sampled_frames"] == 400 * FS
    assert peaks[1] - peaks[0] < (long.stat().st_size - short.stat().st_size) / 20, peaks


class BusyPort:
    """The stand-in's port as the simulator filled it, at Full Speed's rate: the clock moves with the bytes."""

    def __init__(self, data: bytes):
        self.data, self.t, self.written = data, 0.0, bytearray()

    def read(self, n):
        out, self.data = self.data[:n], self.data[n:]
        self.t += max(len(out), 64) / standin.FS_BULK_BYTES_PER_S
        return out

    def write(self, data):
        self.written += data


def test_a_recording_starts_after_the_ring_and_ends_between_records(tmp_path):
    """The stand-in fills its ring with whole frames before anyone reads it, and says what did not fit in a LOST
    record: recorded as it comes, every tool refuses the run. `record` drops the start and the cut end."""
    raw = simulate(tmp_path / "raw.rec", 40_000, test="a1", drain=DRAIN, opens_at=5000).read_bytes()
    path = tmp_path / "bench.rec"

    def record(seconds, **kw):
        port = BusyPort(raw)
        wrote = standin.Standin(port, clock=lambda: port.t).record(path, seconds, **kw)
        assert port.data and wrote == path.stat().st_size, "the port still had more to give"
        return len(raw) - len(port.data), wrote, standin.read_recording(path)

    _, _, as_it_comes = record(0.2)
    assert as_it_comes.frames[0]["kind"] == "frame" and as_it_comes.lost["records"] > 0, "the start this is about"
    read, _, got = record(0.1, settle=0.1)
    assert got.complete and not got.skipped, got.lost
    assert {r["kind"] for r in got.frames} == {"samples"} and bench.load_run(path, channels=(0, 1), slow=True).problems == []
    assert _partial(raw[:read]), "the last read stopped inside a record"
    assert raw[:read].endswith(path.read_bytes() + _partial(raw[:read])), "the bytes as they came, whole records only"


def _partial(data: bytes) -> bytes:
    """What stands after the last whole record of `data`."""
    reader = standin.RecordReader()
    reader.feed(data)
    return bytes(reader.buf)


def test_a_p2_recording_ends_on_a_ping_or_on_ctrl_c(tmp_path):
    path = tmp_path / "p2.rec"
    ping = standin.encode_record({"kind": "command", "tick_cycle": 9, "chunks": linkref.encode_command({"op": "PING"}, version="1.2")})

    class Echo(BusyPort):
        def write(self, data):  # the stand-in answers a SEND with the COMMAND record of its tick
            super().write(data)
            self.data += ping

    port = Echo(b"")
    stops = iter([False, False, True])
    standin.Standin(port, clock=lambda: port.t).record(path, 5.0, stop=lambda: next(stops), ping=True)
    assert standin.decode_record(bytes(port.written))[0]["kind"] == "send"
    assert [c["tick_cycle"] for c in standin.read_recording(path).commands] == [9]
    assert port.t < 1, "it ends with the PING's record, not a second later"
    assert "p2" in standin.PINGED


# --- what no tool may pass -------------------------------------------------------------------------


def aux_args(name, tmp_path, inp):
    """The arguments each script needs besides its input, each well formed."""
    tones = write_json(tmp_path / "t.json", {"segments": [{"from_s": 0, "to_s": 1, "hz": 1000, "vin_rms": 0.01}]})
    steps = write_json(tmp_path / "s.json", {"steps": [{"from_s": 0, "to_s": 1, "volts": 0.0}]})
    lamps = write_json(tmp_path / "l.json", {"steps": [{"from_s": 0, "to_s": 1, "lamps": "off"}]})
    delays = tmp_path / "d.csv"
    bench.write_csv(delays, {"delay_ns": np.full(10_000, 600.0)})
    reader = write_json(tmp_path / "r.json", {"channels": {}})
    return {"a2": ["--tones", tones], "a3": ["--steps", steps], "a5": ["--steps", lamps],
            "a4": ["--delays", delays, "--pulled", 0, 0, 1], "l1": ["--eye-margin-ns", 1],
            "l3": ["--pulled-at", 0, "--reconnected-at", 1], "b1": ["--condition", "hub audible"],
            "b2": [inp], "b3": ["--reader", reader], "frame_budget": ["--r", 3], "p2": ["--bay", "A"]}.get(name, [])


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_no_tool_passes_an_empty_recording(name, tmp_path):
    inp = tmp_path / ("empty.csv" if standin.SUBSETS[name] is None else "empty.rec")
    inp.write_bytes(b"")
    rc, text = record_of(tmp_path, SCRIPTS[name], [inp, *aux_args(name, tmp_path, inp)])
    assert rc == 2, text
    assert text.rstrip().endswith("**Result: REFUSED**")
    assert "PASS" not in text and "MEASURED" not in text


@pytest.fixture(scope="module")
def short_recordings(tmp_path_factory):
    """A tenth of a second through each stand-in test's subset: too short for any of them."""
    root = tmp_path_factory.mktemp("short")
    return {name: simulate(root / f"{name}.rec", FIRST + 5000, test=name, drain=DRAIN)
            for name, sub in standin.SUBSETS.items() if sub is not None}


@pytest.mark.parametrize("name", sorted(SCRIPTS))
def test_no_tool_passes_a_short_recording(name, short_recordings, tmp_path):
    if standin.SUBSETS[name] is None:
        inp = tmp_path / "short.csv"
        cols = {"t_s": np.arange(10) * 20e-6, **{f"out{k}": np.zeros(10) for k in range(9)},
                "delay_ns": np.zeros(10), "latency_us": np.zeros(10), "high_ns": np.zeros(10), "uV": np.zeros(10)}
        bench.write_csv(inp, cols)
    else:
        inp = short_recordings[name]
    rc, text = record_of(tmp_path, SCRIPTS[name], [inp, *aux_args(name, tmp_path, inp)])
    assert rc == 2, text
    assert "PASS" not in text and "MEASURED" not in text


def test_any_lost_record_fails_the_run(tmp_path):
    """Whole frames through a Full Speed drain: the ring fills, LOST records come, and every
    recording tool refuses the run."""
    rec = simulate(tmp_path / "whole.rec", 8000, drain=DRAIN)
    r = standin.read_recording(rec)
    assert r.lost["records"] > 0 and not r.complete
    for name, sub in standin.SUBSETS.items():
        if sub is None:
            continue
        rc, text = record_of(tmp_path, SCRIPTS[name], [rec, *aux_args(name, tmp_path, rec)])
        assert rc == 2 and "LOST" in text, name


def test_a_recording_for_another_test_is_refused(short_recordings):
    with pytest.raises(bench.Refused, match="lacks"):
        bench.load_run(short_recordings["a3"], channels=(0, 1))
    with pytest.raises(bench.Refused, match="lacks"):
        bench.load_run(short_recordings["a1"], channels=(0,), digital=True)
    with pytest.raises(bench.Refused, match="lacks"):
        list(bench.Stream(short_recordings["a3"], slow=True))
