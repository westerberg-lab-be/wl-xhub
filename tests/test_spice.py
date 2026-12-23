"""The hub's analog chains and its pack swap, in simulation (the plan's Task 14; design §5, §6, §9).

Every circuit here is a bench `hardware/spice/gen_benches.py` writes from KiCad's own netlist of
the hub, run in ngspice (`hardware/spice/run.py`) on the makers' SPICE models where they publish one
(`hardware/spice/models.py`, fetched from the maker at test time) and labeled stand-ins where they do
not (`hardware/spice/standins.lib`). What these tests assert is SIMULATION: what the parts' models
predict, never a measurement of a hub (docs/hardware/parts.md, "Simulation").

The limits are the plan's (Task 14) and the data sheets', each cited where it is used.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
SPICE = ROOT / "hardware" / "spice"
sys.path.insert(0, str(SPICE))

import gen_benches  # noqa: E402
import netlist as nl  # noqa: E402
import run as spice  # noqa: E402

pytestmark = [pytest.mark.kicad, pytest.mark.ngspice]

FIR_COEFFS = ROOT / "firmware" / "core" / "src" / "fir_coeffs.rs"
FIR_RS = ROOT / "firmware" / "core" / "src" / "fir.rs"
FS_OUT = 50_000  # one output a frame


@pytest.fixture(scope="module")
def net() -> nl.Netlist:
    return nl.load()


_RUNS: dict[str, spice.Run] = {}


def bench(name: str) -> spice.Run:
    """Each bench is run once a session, on first use."""
    if name not in _RUNS:
        _RUNS[name] = spice.run(name)
    return _RUNS[name]


# ------------------------------------------------------------------------------------------------
# The benches are the netlist's
# ------------------------------------------------------------------------------------------------

def test_benches_are_current(net):
    """The committed benches are what the generator writes from today's schematic, and no others."""
    want = gen_benches.build(net)
    have = {p for p in gen_benches.BENCHES.glob("*.cir")}
    assert have == set(want), f"benches on disk {sorted(p.name for p in have)} != {sorted(p.name for p in want)}"
    stale = [p.name for p, text in want.items() if p.read_text() != text]
    assert not stale, f"not current: {stale}; rerun python3 hardware/spice/gen_benches.py"


def test_a_part_without_a_model_stops_the_generator(net):
    """A region that meets a part the generator has no model for raises: nothing is left out quietly."""
    with pytest.raises(KeyError, match="no model"):
        gen_benches.region(net, [_mcu_net(net)], set())


def _mcu_net(net) -> str:
    mcu = next(ref for ref, p in net.parts.items() if p.part.startswith("RP235"))
    return next(n for n in net.parts[mcu].pins.values() if n not in gen_benches.GROUNDS and not n.startswith("+"))


# ------------------------------------------------------------------------------------------------
# Mics (design §5.1, §6)
# ------------------------------------------------------------------------------------------------

def _chosen_r() -> int:
    return int(re.search(r"^pub const R: usize = (\d+);", FIR_RS.read_text(), re.MULTILINE).group(1))


def _taps(r: int) -> np.ndarray:
    body = re.search(rf"pub const TAPS_R{r}: \[i16; \d+\] = \[(.*?)\];", FIR_COEFFS.read_text(), re.DOTALL).group(1)
    return np.array([int(v) for v in body.replace("\n", " ").split(",") if v.strip()], dtype=float) / 32768


def _fir(r: int, f: np.ndarray) -> np.ndarray:
    h = _taps(r)
    n = np.arange(len(h))
    return np.abs(np.exp(-2j * np.pi * np.outer(f, n) / (r * FS_OUT)) @ h)


def _chain(f: np.ndarray) -> np.ndarray:
    """The analog chain's gain, XLR to code (front half times back half, cut at MIC1_PRE)."""
    ff, front = bench("mic1_front").complex("mic1_front_ac", "v(N_MIC1_PRE)")
    fb, back = bench("mic1_back").complex("mic1_back_ac", "v(CODE_ADC_MIC1)")
    assert np.array_equal(ff, fb), "the two halves must share one frequency grid"
    h = np.abs(front * back)
    return np.interp(np.log(f), np.log(ff), h)


def test_mic_band_with_the_fir():
    """Analog chain x the FIR at the chosen R: 20 Hz-20 kHz within +-0.5 dB of 1 kHz (simulation);
    and the analog chain alone at least 60 dB down at R x 50 kHz - 20 kHz, where the first image
    folds into the band (plan, Task 14)."""
    r = _chosen_r()
    f = np.geomspace(20, 20_000, 400)
    ref = _chain(np.array([1000.0]))[0] * _fir(r, np.array([1000.0]))[0]
    db = 20 * np.log10(_chain(f) * _fir(r, f) / ref)
    worst = f[np.argmax(np.abs(db))]
    assert np.all(np.abs(db) <= 0.5), f"R = {r}: {db.min():+.3f} / {db.max():+.3f} dB, worst at {worst:.0f} Hz"
    image = r * FS_OUT - 20_000.0
    down = -20 * np.log10(_chain(np.array([image]))[0] / _chain(np.array([1000.0]))[0])
    assert down >= 60, f"R = {r}: the analog chain is {down:.1f} dB down at {image:.0f} Hz, not 60"


def test_mic_csv_is_the_simulation():
    """hardware/spice/mic_analog.csv, which the FIR equalizes, is what mic1_back simulates now
    (within 0.01 dB: another ngspice release may round differently)."""
    want = np.loadtxt(spice.MIC_CSV, delimiter=",", comments="#")
    have = np.array([[float(x) for x in line.split(",")]
                     for line in spice.mic_csv_text(bench("mic1_back")).splitlines() if not line.startswith("#")])
    assert want.shape == have.shape
    assert np.array_equal(want[:, 0], have[:, 0])
    assert np.max(np.abs(want[:, 1] - have[:, 1])) <= 0.01
    assert "--analog hardware/spice/mic_analog.csv" in FIR_COEFFS.read_text(), "the FIR must equalize this CSV"


# IEC 61938's P12 (UNVERIFIED: the standard is not read, XH-004; design section 5.1's figures):
# 12 +- 1 V open circuit, 680 ohm a leg. The resistors' tolerance the standard allows is not
# known here either; 1 % (the parts' own) bounds the window.
P12_V, P12_V_TOL, P12_R, P12_R_TOL = 12.0, 1.0, 680.0, 0.01


def test_phantom_at_4_8_mA():
    """The phantom at the mic: open circuit within P12's 12 +- 1 V; with the mic's 4.8 mA, within
    what P12's source and feed resistors give at that current (simulation; limits UNVERIFIED)."""
    run_ = bench("mic1_front")
    loaded = run_.table("mic1_op")
    open_ = run_.table("mic1_open")
    v_open = float(open_["v(N_MIC1_HOT)"][0])
    assert abs(v_open - P12_V) <= P12_V_TOL, f"open circuit {v_open:.3f} V"
    assert abs(open_["v(N_MIC1_HOT)"][0] - open_["v(N_MIC1_COLD)"][0]) < 1e-3
    i = gen_benches.MIC_MA * 1e-3
    lo = (P12_V - P12_V_TOL) - i * P12_R * (1 + P12_R_TOL) / 2
    hi = (P12_V + P12_V_TOL) - i * P12_R * (1 - P12_R_TOL) / 2
    for leg in ("v(N_MIC1_HOT)", "v(N_MIC1_COLD)"):
        v = float(loaded[leg][0])
        assert lo <= v <= hi, f"{leg} at 4.8 mA: {v:.3f} V, outside {lo:.2f}-{hi:.2f} V"


def test_the_runbooks_test_plug_loads_the_phantom_like_a_mic(tmp_path, monkeypatch):
    """docs/bring-up.md step 4.1's plug (XH-093) in place of the mic on mic 1's front half: 150 ohm from pin 2 to
    pin 3 and 4.32 kOhm from each to pin 1. It draws a mic's 4.8 mA, inside what the firmware takes for a working
    mic; and of a voltage in series with one of its resistors, their own noise included, under 2 % reaches the
    input (simulation). So A1 may be judged with it, and it can only make A1 read higher."""
    step = re.search(r"^\*\*4\.1 .*?(?=^\*\*4\.2 )", (ROOT / "docs/bring-up.md").read_text(), re.M | re.S).group(0)
    assert "150 Ω from pin 2 to pin 3" in step and "4.32 kΩ from pin 2 to pin 1 and from pin 3 to pin 1" in step
    text = (spice.BENCHES / "mic1_front.cir").read_text()
    head, rest = text.split("* The mic: 4.8 mA in all", 1)
    deck = head + """
Rplug N_MIC1_HOT N_MIC1_COLD 150
Rpull_h N_MIC1_HOT pull_h 4320
Vpull_h pull_h 0 dc 0 ac 0
Rpull_c N_MIC1_COLD pull_c 4320
Vpull_c pull_c 0 dc 0 ac 0
.control
set wr_singlescale
set wr_vecnames
option numdgt=9
op
wrdata plug_op.data v(N_MIC1_HOT) v(N_MIC1_COLD) i(Vpull_h) i(Vpull_c)
alter @Vpull_h[acmag]=1
ac lin 1 1000 1000
wrdata plug_pull.data v(N_MIC1_PRE) v(N_MIC1_HOT) v(N_MIC1_COLD)
.endc
.end
"""
    assert ".control" in rest, "the bench's own control block is replaced"
    (tmp_path / "mic1_plug.cir").write_text(deck.replace("../", f"{SPICE}/"))
    monkeypatch.setattr(spice, "BENCHES", tmp_path)
    run_ = spice.run("mic1_plug")
    op = run_.table("plug_op")
    ma = 1e3 * float(op["i(Vpull_h)"][0] + op["i(Vpull_c)"][0])
    assert ma == pytest.approx(gen_benches.MIC_MA, abs=0.05), f"the plug draws {ma:.3f} mA"
    assert 3.1 < ma * 0.95 and ma * 1.05 < 7.0, "within the firmware's limits with 5 % to spare on each side"
    assert float(op["v(N_MIC1_HOT)"][0]) == pytest.approx(10.37, abs=0.02), "step 4.2's loaded voltage"
    t = run_.table("plug_pull")
    diff = (t["v(N_MIC1_HOT)"] - t["v(N_MIC1_COLD)"]) + 1j * (t["v(N_MIC1_HOT).im"] - t["v(N_MIC1_COLD).im"])
    assert 0.010 < abs(diff[0]) < 0.020, f"{abs(diff[0]):.4f} of a pull resistor's noise reaches the input"


# ------------------------------------------------------------------------------------------------
# Shook (design §5.2)
# ------------------------------------------------------------------------------------------------

def test_shook_dc():
    """The buffer's DC gain is 1 within 0.05 % over 0.25-5 V; an open BNC settles to within 5 mV
    of 0 V (the buffer's bias current through the 1 MOhm, plus its offset) (simulation)."""
    run_ = bench("shook")
    dc = run_.table("shook_dc")
    slope, _ = np.polyfit(dc["v(N_SHOOK_IN)"], dc["v(N_SHOOK_BUF)"], 1)
    assert abs(slope - 1) <= 5e-4, f"gain {slope:.6f}"
    tr = run_.table("shook_open")
    t, buf = tr["time"], tr["v(N_SHOOK_BUF)"]
    assert buf[t < 1e-3].max() > 4.9, "the bench must start from 5 V"
    settled = buf[t >= t[-1] - 10e-3]
    assert np.max(np.abs(settled)) <= 5e-3, f"open BNC: {np.max(np.abs(settled)) * 1e3:.3f} mV"


# ------------------------------------------------------------------------------------------------
# Joystick and lever (design §5.3, §5.6)
# ------------------------------------------------------------------------------------------------

def test_joystick_group_delay():
    """Joystick X, Y and the lever's position: group delay at most 20 us from DC to 200 Hz,
    input to code (simulation; the ADC's filter is its stand-in at the typical 16 kHz)."""
    t = bench("joystick").table("joystick_ac")
    f = t["frequency"]
    assert f[0] <= 1 and f[-1] >= 200
    for vec in ("v(CODE_ADC_JOYX)", "v(CODE_ADC_JOYY)", "v(CODE_ADC_LEVER)"):
        phase = np.unwrap(np.angle(t[vec] + 1j * t[f"{vec}.im"]))
        tau = -np.diff(phase) / (2 * np.pi * np.diff(f))
        tau0 = -phase[0] / (2 * np.pi * f[0])  # from DC to the first point
        worst = max(tau.max(), tau0)
        assert worst <= 20e-6, f"{vec}: {worst * 1e6:.3f} us"


# ------------------------------------------------------------------------------------------------
# Photodiode comparator (design §5.4)
# ------------------------------------------------------------------------------------------------

def test_pd_comparator_one_edge_on_a_slow_ramp():
    """A 1 ms ramp through the threshold and back, with the TIA's own noise added: one rising
    edge and one falling, no chatter (simulation)."""
    r = bench("pd1").results
    assert r["tia_noise"] >= r["vn_total"], (
        f"the noise added ({r['tia_noise'] * 1e6:.1f} uV rms) is less than the TIA's own ({r['vn_total'] * 1e6:.1f})")
    assert r["rises"] == 1 and r["falls"] == 1, f"{r['rises']:g} rising and {r['falls']:g} falling edges"
    assert 0.5e-3 < r["first_rise"] < 1.5e-3, "the edge must come on the ramp"


# ------------------------------------------------------------------------------------------------
# -15 V put suddenly on every mic pin (design §5; hardware review 5, m-3)
# ------------------------------------------------------------------------------------------------

def test_a_sudden_minus_15_v_on_the_mics_stays_inside_the_converters_ratings():
    """The TPS65131's VNEG stands -17 V (SLVS493E p.4). The TPS7A30's OUT may stand 0.3 V below its IN
    (SBVS125D p.5): D104, a Schottky, carries the current past its body diode and passes that figure
    for some 25 us only (simulation; docs/hardware/parts.md says what is left)."""
    r = bench("mic_fault").results
    assert -16 < r["m14"] < -13 and -16 < r["m12"] < -13, r
    assert r["ldo"] < 0.6 and 0 < r["ldo_ms"] < 0.1, r


# ------------------------------------------------------------------------------------------------
# Pack swap (design §9)
# ------------------------------------------------------------------------------------------------

# The least headroom each regulator needs (data sheets' maxima, read 2026-12-19):
TPS62913_EN_OFF_MAX = 0.93  # SLVSFP4B p.5, VL_EN: the buck stops below it
TPS65131_UVLO_MAX = 2.7  # SLVS493E p.5: the boost and inverter stop below it
TPS7A2033_VDO_MAX = 0.145  # SBVS338H p.6, DBV, 2.5 V <= VOUT < 5.5 V, 300 mA
TPS7A49_VDO_MAX = 0.600  # SBVS121E p.6, 150 mA
TPS7A30_VDO_MAX = 0.600  # SBVS125D p.7, 200 mA
RP2350_VREG_AVDD_MIN = 3.135  # RP2350 data sheet, VREG_AVDD 3.135-3.63 V (its brown-out acts below)


@pytest.mark.parametrize("pulled", ["a", "b"])
def test_pulling_the_supplying_pack_keeps_every_rail_up(net, pulled):
    """At the full estimated load, the supplying pack pulled: every rail stays within 1 % of where it
    was, every regulator's input stays above its output plus its dropout (or its lockout), the
    buck stays enabled, and +3V3 stays within the RP2350's supply range; with the other pack at
    7.2 V and at XH-010's 6.6 V (simulation)."""
    run_ = bench(f"swap_{pulled}")
    sets = gen_benches.rail_voltages(net)
    other = "b" if pulled == "a" else "a"
    for i, low in enumerate(gen_benches.PACK_LOW_V):
        t = run_.table(f"swap_{pulled}_{i}")
        time = t["time"]
        before, after = time < gen_benches.PULL_AT_S, time > gen_benches.PULL_AT_S
        case = f"bay {pulled.upper()} pulled, bay {other.upper()} at {low} V"
        # The bench is the case named: the pulled pack supplied, then nothing; the other took over.
        assert t[f"i(Vpack_{pulled.upper()})"][before][-1] < -0.3, f"{case}: the pulled pack was not supplying"
        assert abs(t[f"i(Vpack_{other.upper()})"][before][-1]) < 1e-3, f"{case}: the other pack shared the load"
        assert abs(t[f"i(Vpack_{pulled.upper()})"][-1]) < 1e-6, f"{case}: the pulled pack still supplies"

        def low_of(rail):
            v = t[f"v({gen_benches.node(rail)})"][after]
            return v.min() if sets.get(rail, 1) > 0 else v.max()

        for rail in ("+5V0", "+3V3", "+14V", "-14V", "+12V_A", "-12V_A", "+12V_PH", "+5V_A"):
            v0 = t[f"v({gen_benches.node(rail)})"][before][-1]
            assert abs(low_of(rail)) >= 0.99 * abs(v0), f"{case}: {rail} fell to {low_of(rail):.3f} V from {v0:.3f}"
        en = t[f"v({gen_benches.node('P5V0_EN')})"][after].min()
        assert en > TPS62913_EN_OFF_MAX, f"{case}: the buck's EN fell to {en:.3f} V"
        assert low_of("+5V0") > TPS65131_UVLO_MAX
        assert low_of("+5V0") >= sets["+3V3"] + TPS7A2033_VDO_MAX, f"{case}: +5V0 {low_of('+5V0'):.3f} V"
        for rail in ("+12V_A", "+12V_PH", "+5V_A"):
            assert low_of("+14V") >= sets[rail] + TPS7A49_VDO_MAX, f"{case}: +14V too low for {rail}"
        assert low_of("-14V") <= sets["-12V_A"] - TPS7A30_VDO_MAX, f"{case}: -14V {low_of('-14V'):.3f} V"
        assert low_of("+3V3") >= RP2350_VREG_AVDD_MIN, f"{case}: +3V3 {low_of('+3V3'):.3f} V"
