"""The hub's front ends in frequency (design sections 5 and 6, Task 13): each analog path from its
connector to the ADC's code, from the values the generator draws (`hardware/gen/sheet_mics.py`,
`sheet_analog.py`), with the ADC's own low-pass in every path. ARITH, not a measurement: tests A2
(mic band), A3 (Shook), A4 (photodiodes) and L4 (joystick latency) measure the hub.

The models:

- **The ADC's own filter** (TI SBAS642A p.9 and section 8.3.5): third-order Butterworth, -3 dB at
  16 kHz typical on +-5 V, 19 us group delay typical. The data sheet gives no limits for either, so
  the nominal is used, and `ADC_SPREAD` shows what +-10 % of cutoff would do (the builder's
  illustration, UNVERIFIED: no source bounds it; test A2 measures each hub's).
- **A unity-gain Sallen-Key low-pass**: 1 / (1 + s C2 (R1 + R2) + s^2 R1 R2 C1 C2), C1 from the
  middle node to the output, C2 from the op amp's + input to ground.
- **The photodiode's TIA**: the diode a current source with its capacitance Cin (FDS100 130-380 pF
  zero-bias, wl-sync's estimate; plus the coax), 2.2 kOhm in series to the summing junction, Rf || Cf
  in feedback, and the OPA2197's open-loop gain taken as an integrator at its 10 MHz gain-bandwidth
  (SBOS737C p.8). Normalized to its DC transimpedance, Rf.
- **The mic's preamp**: THAT 1512, AV = 0.5 + 5 kOhm / (RG + 1/(s CG)) (THAT 600031 Rev 09, p.3's
  gain equation with p.5's AC-coupled RG), then the Sallen-Key and the ADC. The input network's
  22 uF blocking capacitors face at least 2 x 10 kOhm and are left out.

Sampling: the mics at R = 3 conversions a frame, 150 kS/s, decimated by the FIR (design section 6):
the analog filters' job is the band that folds onto 0-20 kHz, from 130 kHz. Every other channel sends
the conversion taken at the tick, 50 kS/s, so its aliases are from 30 kHz (onto 0-20 kHz) and from
40 kHz (onto 0-10 kHz).

    python3 tools/frontend_response.py
"""

from __future__ import annotations

import itertools
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "hardware" / "gen"))

import sheet_analog  # noqa: E402
import sheet_mics  # noqa: E402

ADC_FC_HZ = 16_000.0  # SBAS642A p.9, BW(-3 dB), +-5 V, typical
ADC_SPREAD = 0.10  # UNVERIFIED, illustration only (see the description)
OPAMP_GBW_HZ = 10e6  # OPA2197, SBOS737C p.8, typical
PD_CIN_F = (130e-12, 1.0e-9)  # FDS100 130 pF (wl-sync's least) to 380 pF plus about 6 m of coax
R_TOL, C_TOL = 0.01, 0.05  # the sheets' resistors 1 %, their C0G capacitors 5 %
# The photodiode board path at 10 kHz (wl-sync breakout-rev-b 9fd0a1d, its reviewed figures, received
# 2026-12-19): nominal, slow, worst mixed corner, dB. The PI's target: the whole path at the NI within
# 1 dB at 10 kHz at the worst corner (Task 13's ruling).
BOARD_PD_10K_DB = {"nominal": -0.42, "slow": -0.50, "worst": -0.66}
PD_TARGET_DB = -1.0
GROUP_DELAY_BOUND_S = 20e-6  # design section 5.3: the joystick's anti-alias, one frame
LINK_FS = 50_000.0
MIC_FS = 150_000.0


def value(text: str) -> float:
    """A schematic value, "2.15k" or "2.2n" or "180k", as a number."""
    scale = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6}
    t = text.split()[0]
    return float(t[:-1]) * scale[t[-1]] if t[-1] in scale else float(t)


def _s(f) -> np.ndarray:
    return 2j * math.pi * np.asarray(f, dtype=float)


def adc(f, fc: float = ADC_FC_HZ) -> np.ndarray:
    p = _s(f) / (2 * math.pi * fc)
    return 1.0 / ((p + 1) * (p * p + p + 1))


def sallen_key(f, r1: float, r2: float, c1: float, c2: float) -> np.ndarray:
    s = _s(f)
    return 1.0 / (1 + s * c2 * (r1 + r2) + s * s * r1 * r2 * c1 * c2)


def rc(f, r: float, c: float) -> np.ndarray:
    return 1.0 / (1 + _s(f) * r * c)


def tia(f, rf: float, cf: float, rs: float, cin: float, gbw: float = OPAMP_GBW_HZ) -> np.ndarray:
    """Vout / (-I Rf): 1 at DC. Nodes: the diode's node d, the summing junction j, the output o."""
    out = []
    for s in np.atleast_1d(_s(f)):
        a = 2 * math.pi * gbw / s  # open-loop gain, an integrator
        yf = 1 / rf + s * cf
        # Unknowns vd, vj; vo = -a vj.  KCL at d: I = vd s cin + (vd - vj)/rs, with I = 1.
        # KCL at j: (vd - vj)/rs = (vj - vo) yf = vj (1 + a) yf.
        m = np.array([[s * cin + 1 / rs, -1 / rs], [1 / rs, -1 / rs - (1 + a) * yf]], dtype=complex)
        vd, vj = np.linalg.solve(m, np.array([1, 0], dtype=complex))
        out.append(-a * vj / -rf)
    return np.array(out)


def db(h) -> np.ndarray:
    return 20 * np.log10(np.abs(h))


def group_delay(h_of_f, f: float, df: float = 1.0) -> float:
    ph = np.unwrap(np.angle(h_of_f(np.array([f, f + df]))))
    return float(-(ph[1] - ph[0]) / (2 * math.pi * df))


# --- the paths, from the sheets' values ---

def mic_values() -> dict[str, float]:
    m = sheet_mics
    return {"rg": value(m.RG), "cg": 470e-6, "r": value(m.SK_R), "c1": value(m.SK_C1), "c2": value(m.SK_C2)}


def mic_gain(rg: float | None = None) -> float:
    """THAT 1512 at audio: AV = 0.5 + 5 kOhm / RG (600031 Rev 09, p.3)."""
    return 0.5 + 5000.0 / (value(sheet_mics.RG) if rg is None else rg)


def mic_path(f, fc: float = ADC_FC_HZ) -> np.ndarray:
    v = mic_values()
    av = 0.5 + 5000.0 / (v["rg"] + 1 / (_s(f) * v["cg"]))
    return av / mic_gain() * sallen_key(f, v["r"], v["r"], v["c1"], v["c2"]) * adc(f, fc)


def pd_values() -> dict[str, float]:
    a = sheet_analog
    return {"rf": value(a.TIA_RF), "cf": value(a.TIA_CF), "rs": value(a.TIA_RS), "r1": value(a.PD_SK_R),
            "r2": value(a.PD_SK_R), "c1": value(a.PD_SK_C1), "c2": value(a.PD_SK_C2)}


def pd_hub(f, cin: float, fc: float = ADC_FC_HZ, v: dict[str, float] | None = None) -> np.ndarray:
    v = pd_values() if v is None else v
    return (tia(f, v["rf"], v["cf"], v["rs"], cin) * sallen_key(f, v["r1"], v["r2"], v["c1"], v["c2"])
            * adc(f, fc))


def pd_corners(f: float, fc: float = ADC_FC_HZ) -> tuple[float, float]:
    """The hub's photodiode path at f, dB: least and most over every corner of the parts'
    tolerances (R 1 %, C 5 %) and the diode's capacitance (PD_CIN_F)."""
    nom = pd_values()
    tol = {"rf": R_TOL, "rs": R_TOL, "r1": R_TOL, "r2": R_TOL, "cf": C_TOL, "c1": C_TOL, "c2": C_TOL}
    keys = list(tol)
    out = []
    for signs in itertools.product((-1, 1), repeat=len(keys)):
        v = dict(nom)
        for k, sg in zip(keys, signs):
            v[k] = nom[k] * (1 + sg * tol[k])
        for cin in PD_CIN_F:
            out.append(float(db(pd_hub(np.array([f]), cin, fc, v))[0]))
    return min(out), max(out)


def shook_path(f, fc: float = ADC_FC_HZ) -> np.ndarray:
    a = sheet_analog
    return rc(f, value(a.SHOOK_R), value(a.SHOOK_C)) * adc(f, fc)


def joystick_path(f, fc: float = ADC_FC_HZ) -> np.ndarray:
    """The follower (10 MHz closed loop) and the ADC's filter: nothing else."""
    return adc(f, fc) / (1 + _s(f) / (2 * math.pi * OPAMP_GBW_HZ))


def butter2(f, fc: float) -> np.ndarray:
    p = _s(f) / (2 * math.pi * fc)
    return 1.0 / (p * p + math.sqrt(2) * p + 1)


def report() -> list[str]:
    lines = ["Front ends, connector to ADC code (ARITH; the ADC's filter at its typical 16 kHz)"]
    # Mics.
    f = np.array([20.0, 1000.0, 10_000.0, 20_000.0, 130_000.0])
    h = db(mic_path(f))
    v = mic_values()
    sk_fc = 1 / (2 * math.pi * v["r"] * math.sqrt(v["c1"] * v["c2"]))
    sk_q = math.sqrt(v["c1"] * v["c2"]) / (2 * v["c2"])
    lines.append(f"mic: gain {mic_gain():.2f} (RG {sheet_mics.RG} ohm, {100 * (mic_gain() / 34 - 1):+.2f} % of x34); "
                 f"filter {sk_fc / 1e3:.1f} kHz Q {sk_q:.2f}")
    lines.append(f"mic: {h[0]:+.2f} dB at 20 Hz, {h[2]:+.2f} at 10 kHz, {h[3]:+.2f} at 20 kHz (the FIR equalizes it, "
                 f"XH-020); {h[4]:.1f} dB at 130 kHz")
    # Shook.
    a = sheet_analog
    fsh = 1 / (2 * math.pi * value(a.SHOOK_R) * value(a.SHOOK_C))
    hs = db(shook_path(np.array([10.0, 25_000.0])))
    lines.append(f"Shook: first order at {fsh:.0f} Hz; {hs[0]:+.4f} dB at 10 Hz, {hs[1]:.1f} dB at 25 kHz")
    # Joystick and lever.
    tau = group_delay(joystick_path, 10.0)
    tau_lo = group_delay(lambda x: joystick_path(x, ADC_FC_HZ * (1 - ADC_SPREAD)), 10.0)
    j = db(joystick_path(np.array([1000.0, 30_000.0, 49_000.0])))
    fc2 = math.sqrt(2) / (2 * math.pi * GROUP_DELAY_BOUND_S)
    b2 = db(butter2(np.array([49_000.0]), fc2))[0]
    lines.append(f"joystick, lever: ADC filter only, {tau * 1e6:.1f} us group delay ({tau_lo * 1e6:.1f} at -10 % cutoff); "
                 f"{j[0]:+.3f} dB at 1 kHz, {j[1]:.1f} at 30 kHz, {j[2]:.1f} at 49 kHz "
                 f"(a 20 us second-order Butterworth alone: {b2:.1f})")
    # Photodiodes.
    pv = pd_values()
    pfc = 1 / (2 * math.pi * math.sqrt(pv["r1"] * pv["r2"] * pv["c1"] * pv["c2"]))
    pq = math.sqrt(pv["r1"] * pv["r2"] * pv["c1"] * pv["c2"]) / (pv["c2"] * (pv["r1"] + pv["r2"]))
    lo, hi = pd_corners(10_000.0)
    lo_s, _ = pd_corners(10_000.0, ADC_FC_HZ * (1 - ADC_SPREAD))
    al = db(pd_hub(np.array([40_000.0]), PD_CIN_F[0]))[0]
    nom = db(pd_hub(np.array([10_000.0]), PD_CIN_F[0]))[0]
    gd = max(group_delay(lambda x, c=c: pd_hub(x, c), 1000.0) for c in PD_CIN_F)
    lines.append(f"PD hub: TIA {a.TIA_RF} || {a.TIA_CF}F, filter {pfc / 1e3:.1f} kHz Q {pq:.2f}; at 10 kHz {nom:+.2f} dB, "
                 f"{lo:+.2f} to {hi:+.2f} over the corners ({lo_s:+.2f} at -10 % ADC cutoff); {al:.1f} dB at 40 kHz; "
                 f"{gd * 1e6:.0f} us group delay")
    w = BOARD_PD_10K_DB["worst"]
    lines.append(f"PD at the NI, 10 kHz: hub {lo:+.2f} + board {w:+.2f} = {lo + w:+.2f} dB worst "
                 f"({lo_s + w:+.2f} at -10 % ADC cutoff), against {PD_TARGET_DB:+.1f} dB: "
                 + ("within" if lo + w >= PD_TARGET_DB else "OVER"))
    return lines


def main() -> int:
    print("\n".join(report()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
