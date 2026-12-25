#!/usr/bin/env python3
"""The add-on board's arithmetic (docs/superpowers/specs/2026-12-25-addon-board-design.md): power per rail and
hours of battery, the converters' time in the frame, each signal's delay, noise, and fault currents.

Everything printed is ARITH from data-sheet figures and the marked [call]s below; nothing is measured. The hub's
present load is read from hardware/spice/gen_benches.py (LOADS), so the two cannot drift apart.

    python3 tools/addon_board.py
"""

from __future__ import annotations

import itertools
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "hardware" / "spice"), str(ROOT / "hardware" / "gen")]

import gen_benches  # noqa: E402

# --- Power -----------------------------------------------------------------------------------------------------
V14, V5 = 13.95, 4.98  # the pre-regulated rails (parts.md, "The rails")
BUCK_EFF, BOOST_EFF = gen_benches.BUCK_EFF, gen_benches.BOOST_EFF  # UNVERIFIED, the builder's
HUB_W = (1.5, 2.0)  # the hub's typical load (design section 9), itself an estimate
PACK_WH = 40.0  # 20 h at 2 W, the design's own figure turned round
# What one mA taken from a rail costs at the pack bus, in mW. The LDOs are linear: a mA is a mA before them.
COST = {"+5V_A": V14 / BOOST_EFF / BUCK_EFF, "+12V_A": V14 / BOOST_EFF / BUCK_EFF, "+3V3": V5 / BUCK_EFF}

FRAME = 20e-6
CCLK_MIN = 10.5e6  # ADS8332's slowest internal clock (SBAS363E 9.4.2)
READ_START, SCLK, READ_BITS = 14e-6, 12.5e6, 48  # [call]; 150 MHz / 12; two converters, 24 clocks each
CONV = (18 + 3) / CCLK_MIN  # a conversion, and the wake from auto-nap
AWAKE = (FRAME - READ_START + CONV) / FRAME  # the read's channel command wakes the converter
IA_NAP, IA_NAP_MAX, IA_ON, IA_ON_MAX = 0.39, 0.50, 6.6, 7.75  # mA at VA = 5 V (SBAS363E p.11)


def adc_ma(on: float, nap: float) -> float:
    return nap + (on - nap) * AWAKE


EXC_V, BRIDGE_R, CELLS = 2.5, 402.0, 4
BRIDGES_MA = CELLS * EXC_V / BRIDGE_R * 1e3
# (rail, typical mA, greatest mA in use, what)
ADDON = (
    ("+5V_A", 2 * adc_ma(IA_ON, IA_NAP), 2 * adc_ma(IA_ON_MAX, IA_NAP_MAX), "two ADS8332 at 50 kS/s, auto-nap"),
    ("+5V_A", 0.07 + 0.41, 0.095 + 0.41, "REF3440 and the converters' two 20 kOhm reference inputs"),
    ("+5V_A", 5 * 0.20, 5 * 0.25, "five INA826"),
    ("+5V_A", 16 * 0.10, 16 * 0.17, "four MCP6004"),
    ("+12V_A", 4.0 + 0.1, 5.0, "the pulse clip through its regulator (3 to 4 mA)"),
    ("+12V_A", 3.0 + 3.8 + 0.1, 3.0 + 5.5 + 0.2, "lever force and breath pressure through theirs"),
    ("+3V3", BRIDGES_MA, BRIDGES_MA * 1.02 * 402 / 396, "four bridges at 2.5 V"),
    ("+3V3", 0.15 + 0.5, 1.5, "accelerometer, and the converters' digital side"),
)
RADAR = ("+3V3", 75.0, 75.0, "the radar, if the hub fed it")
LDO_MAX = {"+5V_A": 150.0, "+12V_A": 150.0, "-12V_A": 200.0, "+3V3": 300.0}  # mA, data sheets p.1
THETA = {"+5V_A": 63.4, "+12V_A": 63.4, "+3V3": 187.1}  # degC/W: TPS7A49 DGN, TPS7A20 DBV
DROP = {"+5V_A": V14 - 5.06, "+12V_A": V14 - 12.05, "+3V3": V5 - 3.3}
CASE_C, TJ_MAX = 40.0, 125.0  # the air in the case [call]


def hub_load(rail: str) -> float:
    return sum(ma for r, ma, _ in gen_benches.LOADS if r == rail)


def addon_load(rail: str, col: int = 1, radar: bool = False) -> float:
    return sum(row[col] for row in ADDON + ((RADAR,) if radar else ()) if row[0] == rail)


def room(rail: str) -> float:
    """mA a rail still has for the add-on: its regulator's rating or its heat, less the hub's greatest load."""
    heat = (TJ_MAX - CASE_C) / THETA[rail] / DROP[rail] * 1e3
    return min(LDO_MAX[rail], heat) - hub_load(rail)


def watts(radar: bool = False, col: int = 1) -> float:
    return sum(row[col] * COST[row[0]] for row in ADDON + ((RADAR,) if radar else ())) / 1e3


def hours(base: float, extra: float = 0.0) -> float:
    return PACK_WH / (base + extra)


# --- The filters -------------------------------------------------------------------------------------------------
SCAN = 8 * FRAME  # each input is converted once in eight frames
SK_R, SK_C1, SK_C2 = 63.4e3, 4.7e-9, 3.3e-9  # two-pole Sallen-Key, unity gain, near Bessel
R_TOL, C_TOL = 0.01, 0.05
TC_RS, TC_CD = 10e3, 10e-9  # the thermocouple's two series resistors and the capacitor between them
MEAN_N = 8  # the firmware's running mean
HANDOVER = 2 * FRAME  # conversion to the frame that carries it, held fixed [call]


def _sk(w: float, r1: float, r2: float, c1: float, c2: float) -> complex:
    return 1 / complex(1 - w * w * r1 * r2 * c1 * c2, w * (r1 + r2) * c2)


def _rc(w: float, rc: float) -> complex:
    return 1 / complex(1, w * rc)


def _phase_delay(h: complex, w: float) -> float:
    return -math.atan2(h.imag, h.real) / w


def analog_delay(f: float, tc: bool = False) -> tuple[float, float, float]:
    """Phase delay in seconds at f: nominal, least and greatest over the parts' tolerances."""
    w, out = 2 * math.pi * f, []
    ends = [(1.0,) * 6] + list(itertools.product(*[(1 - t, 1 + t) for t in (R_TOL, R_TOL, C_TOL, C_TOL, R_TOL, C_TOL)]))
    for a, b, c, d, e, g in ends:
        h = _sk(w, SK_R * a, SK_R * b, SK_C1 * c, SK_C2 * d)
        if tc:
            h *= _rc(w, 2 * TC_RS * e * TC_CD * g)
        out.append(_phase_delay(h, w))
    return out[0], min(out), max(out)


MEAN_DELAY = (MEAN_N - 1) / 2 * SCAN


def total_delay(f: float, tc: bool = False) -> tuple[float, float, float]:
    return tuple(x + MEAN_DELAY + HANDOVER for x in analog_delay(f, tc))


def gain(f: float, tc: bool = False) -> float:
    w = 2 * math.pi * f
    g = abs(_sk(w, SK_R, SK_R, SK_C1, SK_C2)) * (abs(_rc(w, 2 * TC_RS * TC_CD)) if tc else 1)
    x = math.pi * f * SCAN
    return g * abs(math.sin(MEAN_N * x) / (MEAN_N * math.sin(x)))


def alias_db(f: float = 100.0) -> float:
    """The analog filter where the first band that folds onto 0 to f begins."""
    return 20 * math.log10(abs(_sk(2 * math.pi * (1 / SCAN - f), SK_R, SK_R, SK_C1, SK_C2)))


# --- Noise and range ---------------------------------------------------------------------------------------------
VREF = 4.096
ADC_NOISE = VREF / 2 / math.sqrt(2) / 10 ** (90.5 / 20)  # V rms, SNR 90.5 dB (SBAS363E p.9)
LINK_LSB = 5.0 / 32768
DIVIDER = 316 / (78.7 + 316)  # the 0 to 5 V inputs; Thevenin 63.0 kOhm
INA_G_CELL, INA_G_TC = 1 + 49.4e3 / 124, 1 + 49.4e3 / 49.9
INA_E, INA_PP = 18e-9, 0.52e-6  # V/rtHz at 1 kHz, and Vpp 0.1 to 10 Hz (SBOS562G p.6)
CELL_N = 50 * 9.80665
CELL_UV_N = 2e-3 * EXC_V / CELL_N * 1e6  # uV per newton
FORCE_N = 25 * 4.44822  # the lever's cell, FX293X-100A-0025-L: 25 lbf over 4 V
TYPE_T = 41e-6  # V per degC near 30 degC, UNVERIFIED: the usual table value


def adc_noise(bw: float) -> float:
    """The converter's noise in 0 to bw, taken as white to half the scan rate."""
    return ADC_NOISE * math.sqrt(bw * SCAN * 2)


def johnson(r: float) -> float:
    return math.sqrt(4 * 1.380649e-23 * 300 * r)


def ina_noise(bw: float, g: float, rs: float) -> float:
    white = math.hypot(INA_E, 110e-9 / g, johnson(rs)) * math.sqrt(bw)
    return math.hypot(white, INA_PP / 6.6, adc_noise(bw) / g)


def chair_noise_n(bw: float) -> float:
    """Newtons rms in the sum of the four cells."""
    return ina_noise(bw, INA_G_CELL, 350) / (CELL_UV_N * 1e-6) * math.sqrt(CELLS)


def cell_step(i: int) -> float:
    """What the common-mode input moves by when cell i (0 to 3) loses an excitation wire, weights 1:2:4:8."""
    return EXC_V / 2 * 2**i / 15


# --- What a fault puts on the clip's leads ------------------------------------------------------------------------
CLIP_FEED, CLIP_SERIES, BODY = 1200.0, 78.7e3, 1000.0  # body: 1 kOhm [call]
CLIP_COUT = 10e-6  # the clip regulator's output capacitor [call]
MAINS_V, MAINS_HZ = 230.0, 50.0
BARRIER = {"MEJ2 and AMC1311B": 4e-12 + 1.5e-12, "own cell and HCNR201": 0.6e-12}


def clip_currents() -> dict[str, float]:
    """mA. The +12V_A figures are the hub's rail; the 13.95 V ones a failed regulator in the hub."""
    return {
        "supply lead shorted, 12.05 V feed": 12.05 / CLIP_FEED * 1e3,
        "the same with the hub's +12 V regulator failed": V14 / CLIP_FEED * 1e3,
        "board's regulator failed, through 1 kOhm": 12.05 / (CLIP_FEED + BODY) * 1e3,
        "both regulators failed, through 1 kOhm": V14 / (CLIP_FEED + BODY) * 1e3,
        "signal lead, amplifier input on +5V_A": 5.06 / CLIP_SERIES * 1e3,
        "signal lead, on 13.95 V": V14 / CLIP_SERIES * 1e3,
    }


def barrier_ua(c: float, v: float = MAINS_V, f: float = MAINS_HZ) -> float:
    return 2 * math.pi * f * c * v * 1e6


# --- Parts (one board; DigiKey, one piece, USD, read 2026-12-25; the design's section 11 is held to this list) ------
PARTS = (
    ("ADS8332IPW", 2, 23.02), ("INA826AIDR", 5, 6.65), ("MCP6004-I/ST", 4, 0.53), ("REF3440TIDBVR", 1, 4.32),
    ("TPS7A4901DGNR", 2, 3.68), ("LP5907MFX-2.5/NOPB", 1, 0.89), ("LP5907MFX-3.0/NOPB", 1, 0.74),
    ("BAV199LT1G", 16, 0.16), ("PESD2CANFD24V-TR", 10, 0.44), ("61301221121", 1, 0.79), ("FCS-12-SG", 2, 0.43),
    ("HR30-6R-6S(71)", 1, 11.76), ("54-00348", 1, 5.51), ("54-00374", 1, 5.30), ("MSAS-08PFFR-SF7003", 1, 9.49),
    ("171-015-203L001", 1, 2.29), ("54-00396", 1, 11.26), ("MPJ-T-F", 1, 5.71),
)


def parts_price() -> float:
    return sum(n * p for _, n, p in PARTS)


def lag_delay(f: float, tau: float) -> float:
    """Phase delay of a sensor's own first-order lag, in seconds."""
    return math.atan(2 * math.pi * f * tau) / (2 * math.pi * f)


def junction_c(rail: str, ma: float) -> float:
    return CASE_C + ma / 1e3 * DROP[rail] * THETA[rail]


# MEJ2S0505SC: its sheet's figures hold from 10 % of 400 mA; taken at 75 % efficiency there, which flatters it.
ISO_MIN_MA = 0.1 * 400 / 0.75


# --- The frame ----------------------------------------------------------------------------------------------------
def frame_us(n_ch: int, baud: float = 25e6) -> float:
    return (9 + 2 * n_ch) * 10 / baud * 1e6


def main() -> None:
    print("Rail     hub max  room   add-on typ / max  with radar   (mA)")
    for rail in ("+3V3", "+5V_A", "+12V_A"):
        print(f"{rail:7} {hub_load(rail):7.1f} {room(rail):6.1f} {addon_load(rail):8.1f} / {addon_load(rail, 2):.1f}"
              f" {addon_load(rail, 2, True):10.1f}   {COST[rail]:.1f} mW per mA")
    for radar in (False, True):
        w = watts(radar)
        print(f"add-on{' and radar' if radar else ''}: {w:.2f} W; hours " + ", ".join(
            f"{hours(b):.1f} -> {hours(b, w):.1f} at {b} W" for b in HUB_W))
    print(f"bridges: {BRIDGES_MA:.1f} mA, {BRIDGES_MA * COST['+3V3']:.0f} mW; at 5 V from +5V_A "
          f"{CELLS * 5 / BRIDGE_R * 1e3:.1f} mA, {CELLS * 5 / BRIDGE_R * 1e3 * COST['+5V_A']:.0f} mW")
    print(f"greatest load: {watts(False, 2):.2f} W, with radar {watts(True, 2):.2f} W")
    end = (READ_START + READ_BITS / SCLK) * 1e6
    print(f"frame: conversion {CONV * 1e6:.2f} us, read {READ_BITS / SCLK * 1e6:.2f} us, ends at {end:.2f}; "
          f"converters awake {AWAKE:.0%}; link {frame_us(16):.1f} us at 16 channels")
    print(f"each input {1 / SCAN:.0f} times a second; alias {alias_db():.1f} dB")
    for name, tc in (("0-5 V inputs, chair", False), ("breath probe", True)):
        for f in (1, 10, 50):
            a, t = analog_delay(f, tc), total_delay(f, tc)
            print(f"{name:20} {f:3} Hz: analog {a[0] * 1e3:.3f} ({a[1] * 1e3:.3f} to {a[2] * 1e3:.3f}), total "
                  f"{t[0] * 1e3:.3f} ({t[1] * 1e3:.3f} to {t[2] * 1e3:.3f}) ms, gain {gain(f, tc):.4f}")
    print(f"mean {MEAN_DELAY * 1e3:.2f} ms, handover {HANDOVER * 1e3:.2f} ms; gain at 100 Hz {gain(100):.3f}")
    print(f"ADC noise {ADC_NOISE * 1e6:.0f} uV; in 50 Hz {adc_noise(50) * 1e6:.1f} uV, 100 Hz {adc_noise(100) * 1e6:.1f} uV")
    print(f"pulse in 50 Hz: {adc_noise(50) / DIVIDER * 1e6:.1f} uV at the clip; divider {DIVIDER:.4f}")
    print(f"lever in 100 Hz: {adc_noise(100) / DIVIDER / 4 * FORCE_N * 1e3:.2f} mN; link step {LINK_LSB / 4 * FORCE_N * 1e3:.1f} mN")
    n = ina_noise(20, INA_G_TC, 2 * TC_RS)
    print(f"probe in 20 Hz: {n * 1e9:.0f} nV, {n / TYPE_T * 1e3:.1f} mdegC; gain {INA_G_TC:.0f}, range "
          f"+-{(VREF / 2 - 0.15) / INA_G_TC * 1e3:.2f} mV")
    print(f"chair: {CELL_UV_N:.1f} uV/N, gain {INA_G_CELL:.0f}, {chair_noise_n(20) * 1e3:.0f} mN in 20 Hz, "
          f"{chair_noise_n(50) * 1e3:.0f} mN in 50 Hz; cell full scale {CELL_UV_N * CELL_N * INA_G_CELL / 1e6:.2f} V")
    print("chair, wire lost: " + ", ".join(f"{cell_step(i) * 1e3:.0f}" for i in range(4)) + " mV")
    for t, name in ((0.1, "IT-18, 0.1 s"), (5e-3, "SDP816, 5 ms")):
        print(f"{name}: own delay " + ", ".join(f"{lag_delay(f, t) * 1e3:.1f} ms at {f} Hz" for f in (1, 10, 50)))
    for r in (False, True):
        ma = hub_load("+3V3") + addon_load("+3V3", 2, r)
        print(f"+3V3 regulator at {ma:.0f} mA{' (radar)' if r else ''}: junction {junction_c('+3V3', ma):.0f} degC")
    iso = ISO_MIN_MA * COST["+5V_A"] / 1e3
    print(f"isolated converter at its least load: {ISO_MIN_MA:.0f} mA, {iso:.2f} W; hours {hours(2.0, watts() + iso):.1f} at 2.0 W")
    print(f"parts: {parts_price():.2f} USD")
    for k, v in clip_currents().items():
        print(f"clip: {k}: {v:.3g} mA")
    for v in (5.0, 12.05):
        print(f"clip: output capacitor at {v} V: {CLIP_COUT * v * v / 2 * 1e6:.0f} uJ, peak {v / BODY * 1e3:.1f} mA, falling in {BODY * CLIP_COUT * 1e3:.0f} ms")
    for k, c in BARRIER.items():
        print(f"barrier, {k}: {barrier_ua(c):.2f} uA from {MAINS_V:.0f} V at {MAINS_HZ:.0f} Hz")
    print(f"isolated converter: {barrier_ua(4e-12, 5, 45e3):.1f} uA per 5 V at 45 kHz through 4 pF")


if __name__ == "__main__":
    main()
