"""The A1 noise budget (design section 13 A1, Task 12): each mic's input-referred noise, A-weighted,
20 Hz to 20 kHz, as the parts' data sheets predict it, against A1's 2.8 uV rms. ARITH, not a
measurement: test A1 (`tools/a1_mic_noise.py`) measures it.

Four terms, added in power:

- **The preamp**, THAT 1512 at the gain the schematic draws, 0.5 + 5 kOhm / 150 ohm = 33.83
  (`hardware/gen/sheet_mics.py`; design section 5.1's x34): its input noise density bounded by the
  data sheet's 20 dB row, 4.6 nV/rtHz at 1 kHz (THAT 600031 Rev 09, p.3, "Equivalent Input Noise";
  x34 is 30.6 dB, between the 20 dB and 40 dB rows, 4.6 and 1.4, and the noise falls with gain;
  the rows are typical, the data sheet gives no maximum), its current noise 2 pA/rtHz through the
  source's impedance, taken as 200 ohm (the mic's, UNVERIFIED: its maker publishes none, design
  section 5.1; A1's bench termination is 150 ohm), and the thermal noise of the input network as
  drawn (Task 13): the two 10 ohm legs in series, and the shunts across the input (the two P12 feed
  resistors, 1360 ohm across, and the T-bias, 20 kOhm across), whose noise reaches the input through
  the source: 4kT Rs^2 / Rshunt. The density is flat in the band.
- **The anti-alias stage** after the preamp (Task 13): its two resistors' thermal noise and the
  OPA2197's 5.5 nV/rtHz at 1 kHz (SBOS737C p.7, typical), at the ADC, shaped by the stage's response.
- **The ADC**, ADS8588S on +-5 V (TI SBAS642A p.9): its noise from the SNR row at -0.5 dBFS, 1 kHz,
  no oversampling; min 90.4 dB (the budget) and typ 92.2 dB (for comparison). Table 1 (p.28) shows
  oversampling buys almost nothing (92.2 to 92.5 dB at x2) while the band narrows, so the noise is
  the PGA's, shaped by the on-chip third-order Butterworth at 16 kHz (section 8.3.5, p.28). All of
  it is placed inside that filter's band: the most it can put in the audio band. Sampling R = 3
  times a frame and the FIR's decimation keep 0-20 kHz, and in it, either the filter's own droop
  ("no EQ") or the FIR equalizing the whole analog path flat to 20 kHz ("EQ", the worst case, and
  the PI's choice of 2026-12-20, XH-020), which lifts the ADC's noise there with the signal.
- **The link's 16-bit code**: 10 V / 65536 a step (design section 8.3), quantization noise
  step / sqrt(12), white over the 25 kHz Nyquist band of the 50 kS/s link.

Each ADC-side term is divided by the gain to refer it to the mic's input.

    python3 tools/a1_noise_budget.py
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402
import frontend_response as fe  # noqa: E402

LIMIT_V = 2.8e-6  # A1 (design section 13): the mic's 23 dBA self-noise, input-referred
GAIN = fe.mic_gain()  # THAT 1512 at the RG drawn: 33.83 (design section 5.1: x34)
BAND_HZ = (20.0, 20_000.0)
FULL_SCALE_V = 5.0  # +-5 V range
SNR_DB = {"min": 90.4, "typ": 92.2}  # SBAS642A p.9, +-5 V, no oversampling
SNR_LEVEL_DBFS = -0.5  # the SNR row's test signal
FILTER_HZ = 16_000.0  # SBAS642A p.9 BW(-3 dB) on +-5 V, and section 8.3.5's cutoff
FILTER_ORDER = 3  # section 8.3.5: third-order Butterworth
LINK_STEP_V = 10.0 / 65536  # design section 8.3
LINK_NYQUIST_HZ = 25_000.0
PREAMP_EN_V = 4.6e-9  # THAT 1512 at 20 dB gain, typical, V/rtHz (600031 Rev 09, p.3)
PREAMP_IN_A = 2.0e-12  # A/rtHz, typical, at 60 dB gain (same page)
MIC_ZOUT_OHM = 200.0  # UNVERIFIED
STAGE_EN_V = 5.5e-9  # OPA2197, SBOS737C p.7, f = 1 kHz, typical
K_T = 1.380649e-23 * 298.15


def input_network_ohm() -> float:
    """The input network's noise as an equivalent series resistance (see the description)."""
    m = fe.sheet_mics
    series = 2 * fe.value(m.LEG)
    shunt = 1 / (1 / (2 * fe.value(m.FEED)) + 1 / (2 * fe.value(m.BIAS)))
    return series + MIC_ZOUT_OHM ** 2 / shunt


def _stage(f) -> np.ndarray:
    v = fe.mic_values()
    return np.abs(fe.sallen_key(f, v["r"], v["r"], v["c1"], v["c2"]))

_F = np.linspace(1.0, 2_000_000.0, 2_000_000)
_DF = _F[1] - _F[0]


def butterworth(f) -> np.ndarray:
    return 1.0 / np.sqrt(1.0 + (np.asarray(f, float) / FILTER_HZ) ** (2 * FILTER_ORDER))


def _band(lo: float, hi: float) -> np.ndarray:
    return (_F >= lo) & (_F <= hi)


def a_power(lo: float, hi: float, shape=None) -> float:
    """Integral of |A(f)|^2 (times |shape(f)|^2) over lo..hi, Hz."""
    sel = _band(lo, hi)
    w = bench.a_weight(_F[sel]) ** 2
    if shape is not None:
        w = w * shape(_F[sel]) ** 2
    return float(np.sum(w) * _DF)


def adc_noise_rms(snr_db: float) -> float:
    """The ADC's total noise, V rms at its input, from its SNR row."""
    signal = FULL_SCALE_V * 10 ** (SNR_LEVEL_DBFS / 20) / math.sqrt(2)
    return signal * 10 ** (-snr_db / 20)


def budget() -> dict[str, float]:
    enbw = float(np.sum(butterworth(_F) ** 2) * _DF)  # the noise's bandwidth before the FIR
    a_flat = a_power(*BAND_HZ)
    a_filtered = a_power(*BAND_HZ, shape=butterworth)
    # EQ: the FIR flattens the stage and the ADC's filter together; the ADC's noise passes only the
    # second, so it is lifted by 1/|stage| as well, and the stage's own noise is flat after EQ.
    a_eq_adc = a_power(*BAND_HZ, shape=lambda f: 1 / _stage(f))
    a_noeq_stage = a_power(*BAND_HZ, shape=lambda f: _stage(f) * butterworth(f))
    out = {"enbw_hz": enbw}
    for k, snr in SNR_DB.items():
        density_sq = adc_noise_rms(snr) ** 2 / enbw
        out[f"adc_{k}_noeq"] = math.sqrt(density_sq * a_filtered) / GAIN
        out[f"adc_{k}_eq"] = math.sqrt(density_sq * a_eq_adc) / GAIN
    q = LINK_STEP_V / math.sqrt(12)
    out["link"] = math.sqrt(q * q / LINK_NYQUIST_HZ * a_flat) / GAIN
    v = fe.mic_values()
    stage_sq = STAGE_EN_V ** 2 + 4 * K_T * 2 * v["r"]
    out["stage_noeq"] = math.sqrt(stage_sq * a_noeq_stage) / GAIN
    out["stage_eq"] = math.sqrt(stage_sq * a_flat) / GAIN
    out["input_network_ohm"] = input_network_ohm()
    pre_density = math.sqrt(PREAMP_EN_V ** 2 + (PREAMP_IN_A * MIC_ZOUT_OHM) ** 2
                            + 4 * K_T * out["input_network_ohm"])
    out["preamp_density"] = pre_density
    out["preamp"] = pre_density * math.sqrt(a_flat)
    for k in SNR_DB:
        for eq in ("noeq", "eq"):
            out[f"total_{k}_{eq}"] = math.sqrt(out["preamp"] ** 2 + out[f"stage_{eq}"] ** 2
                                              + out[f"adc_{k}_{eq}"] ** 2 + out["link"] ** 2)
    return out


def report(b: dict[str, float]) -> list[str]:
    u = 1e6
    return [
        f"A1 noise budget, input-referred, A-weighted {BAND_HZ[0]:g} Hz to {BAND_HZ[1]:g} kHz (ARITH)".replace(
            "20000 kHz", "20 kHz"),
        f"preamp (THAT 1512 at x{GAIN:.2f}, input network {b['input_network_ohm']:.0f} ohm): "
        f"{b['preamp_density'] * 1e9:.2f} nV/rtHz, {b['preamp'] * u:.3f} uV; filter stage {b['stage_eq'] * u:.3f} uV",
        f"ADC min SNR {SNR_DB['min']} dB: {b['adc_min_noeq'] * u:.3f} uV (no EQ), {b['adc_min_eq'] * u:.3f} uV (EQ)",
        f"ADC typ SNR {SNR_DB['typ']} dB: {b['adc_typ_noeq'] * u:.3f} uV (no EQ), {b['adc_typ_eq'] * u:.3f} uV (EQ)",
        f"link 16-bit code: {b['link'] * u:.3f} uV",
        f"total, min SNR: {b['total_min_noeq'] * u:.2f} uV (no EQ), {b['total_min_eq'] * u:.2f} uV (EQ)",
        f"total, typ SNR: {b['total_typ_noeq'] * u:.2f} uV (no EQ), {b['total_typ_eq'] * u:.2f} uV (EQ)",
        f"limit {LIMIT_V * u:.1f} uV: worst case {max(b['total_min_noeq'], b['total_min_eq']) * u:.2f} uV, "
        + ("within" if max(b["total_min_noeq"], b["total_min_eq"]) <= LIMIT_V else "OVER"),
    ]


def main() -> int:
    b = budget()
    print("\n".join(report(b)))
    return 0 if max(b["total_min_noeq"], b["total_min_eq"]) <= LIMIT_V else 1


if __name__ == "__main__":
    sys.exit(main())
