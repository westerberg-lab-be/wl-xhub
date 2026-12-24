"""Sheet "mics": the two XLR inputs, their P12 phantom feed with a current sense each, the THAT 1512
preamps at x34 and the mics' anti-alias filter in front of the ADC (design sections 5.1 and 6).

    +12V_PH -> 10 ohm (MICn_PH_I's shunt, INA181A1 across it) -> MICn_PH -> 2 x 340 ohm to pin 2, 2 x 340 ohm to pin 3
    XLR pin 2 (+) / pin 3 (-) -> 22 uF bipolar -> 10 ohm -> THAT 1512 +In / -In  (THAT 600031 Rev 09, Figure 5)
    THAT 1512 Out (x 33.8) -> unity-gain Sallen-Key, 49.9 kHz, Q 0.74 -> ADC_MICn

The input network is THAT's recommended phantom circuit (Figure 5, p.7): the 22 uF blocking
capacitors (bipolar here, not Figure 5's polarized ones: a pin held at -15 V reverses them; review 4,
I-1), 10 ohm in each leg, 1N4004GP diodes from each input to both supplies, 1N4148 diodes
around the input stage (anode RG1 to -In, anode RG2 to +In), the 470 pF / 470 pF / 47 pF RF network
at the jack, and the T-bias, here 10 kOhm + 10 kOhm + 22 kOhm so that the mic sees at least its 1 kOhm
minimum load (design section 5.1; ARITH in parts.md). RG is AC-coupled through CG (p.5) so the output's
DC offset does not grow with gain. The feed resistors are P12's 680 ohm, which is UNVERIFIED until
IEC 61938 is read (backlog XH-004).

The anti-alias filter is designed with the ADC's own third-order 16 kHz low-pass in the response:
tools/frontend_response.py computes the pair (docs/hardware/parts.md, "Front ends"). The mic FIR
equalizes the two per hub from that hub's A2 measurement (the PI, 2026-12-20, XH-020).

XLR pin 1 is AGND, the star point's net (design section 11); the receptacle's shell contact is CASE.
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import RECTIFIER

TITLE = "mics"
FILE = "mics.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
C1206 = "Capacitor_SMD:C_1206_3216Metric"
R1206 = "Resistor_SMD:R_1206_3216Metric"
# The coupling capacitors (hardware review 4, I-1): bipolar, so a pin held at -15 V (design section 5)
# does not reverse-bias them: Wurth WCAP-ASNP 865250543005, 22 uF +-20 %, 35 V, on its maker's land.
ELEC = "wl-xmultitap:C_Wurth_WCAP-ASNP_6.3x5.5"
COUPLING = "22u 35V bipolar"
# CG: a bipolar electrolytic on its own radial land (review 3, BL-1: Panasonic SU, 10 x 16 mm, 5.0 mm)
CG_FP = "Capacitor_THT:C_Radial_D10.0mm_H16.0mm_P5.00mm"
DO41 = "Diode_THT:D_DO-41_SOD81_P10.16mm_Horizontal"
CLAMP_FP = "Diode_SMD:D_PowerDI-123"  # pin 1 the cathode
FEED_PROPS = {"Tolerance": "0.1%", "Power": "1W", "Note": "P12 feed, half a leg; value UNVERIFIED (XH-004)"}

# The values tools/frontend_response.py and tools/a1_noise_budget.py compute from, and that
# tests/test_schematic.py finds again in KiCad's netlist.
RG = "150"  # THAT 1512: AV = 0.5 + 5 kOhm / RG = 33.83 (600031 Rev 09 p.3, "Gain Equation")
FEED = "680"  # P12 feed resistance per leg (IEC 61938 per design section 5.1; UNVERIFIED, XH-004)
# Each leg's 680 ohm is two 340 ohm 1 W resistors in series (Task 15h): a pin driven to -15 V puts
# 27 V across the leg and its shunt, 1.04 W in the leg for as long as the fault lasts; split, 0.52 W
# each (parts.md, "The phantom feed and its sense").
FEED_HALF = "340"
SHUNT = "10"  # phantom current sense: 4.8 mA -> 48 mV -> x20 -> 0.96 V -> halved, 0.48 V at the MCU's ADC
SK_R = "2.15k"  # Sallen-Key: both resistors
SK_C1 = "2.2n"  # from the middle node to the output (C0G)
SK_C2 = "1n"  # from the + input to AGND (C0G)
BIAS = "10k"  # T-bias legs (THAT's R1, R2)
TBIAS = "22k"  # THAT's R7
LEG = "10"  # THAT's R3, R4


def _mic(s: Sheet, n: int, opamp_pins: tuple[str, str, str]) -> dict[str, str]:
    m = f"MIC{n}"
    hot, cold = f"{m}_HOT", f"{m}_COLD"
    s.part("Connector_Audio", "XLR3_Ground", f"mic {n}", {"1": "AGND", "2": hot, "3": cold, "G": "CASE"},
           "Connector_Audio:Jack_XLR_Neutrik_NC3FAAH2_Horizontal", "J",
           {"MPN": "NC3FAAH2", "Function": f"mic {n}, XLR pin 2 +",
            "Note": "the panel fit read from Neutrik's ST-NC3FAAH2 drawing (parts.md)"})
    s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": hot, "2": cold, "3": "AGND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24DBZRQ1"})
    # RF network at the jack (Figure 5's C1, C2, C3): 470 pF across each leg to a node, 47 pF to the case.
    s.c("470p", cold, f"{m}_RF", C0603)
    s.c("470p", f"{m}_RF", hot, C0603)
    s.c("47p", f"{m}_RF", "CASE", C0603)
    # Phantom: P12 through matched feed resistors (0.1 %); the shunt and its sense amplifier.
    s.r(SHUNT, "+12V_PH", f"{m}_PH", props={"Tolerance": "1%"})
    s.c("10u 25V", f"{m}_PH", "AGND", C1206)
    # Each leg's first half (Task 15h): 1206 thin film, 1 W; the second halves are added last in build()
    # so that no reference moves.
    s.r(FEED_HALF, f"{m}_PH", f"{hot}_FEED", R1206, FEED_PROPS)
    s.r(FEED_HALF, f"{m}_PH", f"{cold}_FEED", R1206, FEED_PROPS)
    # The sense amplifier stands at the jack on the analog side (Task 15e, review I-4), so it runs
    # from the ADC's +5V_A against AGND; its output reaches the MCU halved (below), the MCU's ADC
    # pins taking no more than 3.3 V.
    s.part("wl-xmultitap", "INA181", "INA181A1", {"3": "+12V_PH", "4": f"{m}_PH", "5": "AGND", "6": "+5V_A",
                                              "1": f"{m}_PHI_OUT", "2": "AGND"},
           "Package_TO_SOT_SMD:SOT-23-6", "U", {"MPN": "INA181A1IDBVR"})
    s.c("100n", "+5V_A", "AGND", C0603)
    s.r("10k", f"{m}_PHI_OUT", f"{m}_PH_I")
    s.c("100n", f"{m}_PH_I", "GND", C0603)
    s.newline()
    # The phantom-blocking capacitors (Figure 5's C4, C5), bipolar, and 10 ohm per leg.
    s.two("C", COUPLING, hot, f"{m}_HOT_C", ELEC, "C", {"Note": "bipolar electrolytic"})
    s.two("C", COUPLING, cold, f"{m}_COLD_C", ELEC, "C", {"Note": "bipolar electrolytic"})
    s.r(LEG, f"{m}_HOT_C", f"{m}_INP")
    s.r(LEG, f"{m}_COLD_C", f"{m}_INM")
    # D1-D4 (1N4004GP): each input to both supplies.
    for net in (f"{m}_INP", f"{m}_INM"):
        s.two("D", "1N4004GP", "+12V_A", net, DO41, "D", {"MPN": "1N4004GP-E3/54"})
        s.two("D", "1N4004GP", net, "-12V_A", DO41, "D", {"MPN": "1N4004GP-E3/54"})
    # D5, D6 (1N4148): anode RG1 -> -In, anode RG2 -> +In.
    s.two("D", "1N4148W", f"{m}_INM", f"{m}_RG1", "Diode_SMD:D_SOD-123", "D", {"MPN": "1N4148W-7-F"})
    s.two("D", "1N4148W", f"{m}_INP", f"{m}_RG2", "Diode_SMD:D_SOD-123", "D", {"MPN": "1N4148W-7-F"})
    # T-bias (R1, R2, R7).
    s.r(BIAS, f"{m}_INM", f"{m}_TB")
    s.r(BIAS, f"{m}_INP", f"{m}_TB")
    s.r(TBIAS, f"{m}_TB", "AGND")
    # Gain: RG in series with CG (p.5): AV = 0.5 + 5k/150 = 33.83 at audio, 0.5 at DC.
    s.r(RG, f"{m}_RG1", f"{m}_CG", props={"Tolerance": "0.1%"})
    s.two("C", "470u 10V bipolar", f"{m}_CG", f"{m}_RG2", CG_FP, "C", {"Note": "bipolar electrolytic"})
    s.part("wl-xmultitap", "THAT1512", "THAT1512", {"3": f"{m}_INP", "2": f"{m}_INM", "1": f"{m}_RG1", "8": f"{m}_RG2",
                                                "7": "+12V_A", "4": "-12V_A", "5": "AGND", "6": f"{m}_PRE"},
           "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U", {"MPN": "1512S08-U"})
    s.c("100n", "+12V_A", "AGND", C0603)
    s.c("100n", "-12V_A", "AGND", C0603)
    s.newline()
    # The anti-alias filter: unity-gain Sallen-Key; its output drives the ADC's input directly.
    s.r(SK_R, f"{m}_PRE", f"{m}_SKN", props={"Tolerance": "1%"})
    s.r(SK_R, f"{m}_SKN", f"{m}_SKP", props={"Tolerance": "1%"})
    s.c(SK_C1, f"{m}_SKN", f"ADC_{m}", C0603, {"Dielectric": "C0G", "Tolerance": "5%"})
    s.c(SK_C2, f"{m}_SKP", "AGND", C0603, {"Dielectric": "C0G", "Tolerance": "5%"})
    plus, minus, out = opamp_pins
    return {plus: f"{m}_SKP", minus: f"ADC_{m}", out: f"ADC_{m}"}


def build(s: Sheet) -> None:
    nets: dict[str, str | None] = {"8": "+12V_A", "4": "-12V_A"}
    nets.update(_mic(s, 1, ("3", "2", "1")))
    s.newline()
    nets.update(_mic(s, 2, ("5", "6", "7")))
    s.newline()
    s.part("wl-xmultitap", "OPA2197", "OPA2197", nets, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U",
           {"MPN": "OPA2197IDR"})
    s.c("100n", "+12V_A", "AGND", C0603)
    s.c("100n", "-12V_A", "AGND", C0603)
    s.c("10u 25V", "+12V_PH", "AGND", C1206)
    s.note("Phantom P12: 680 ohm per leg from +12V_PH (UNVERIFIED until IEC 61938 is read, XH-004); MICn_PH_I to",
           "GPIO28/29 (ADC2/3), halved: 0.1 V/mA. Anti-alias: Sallen-Key 49.9 kHz, Q 0.74, with the ADC's own 16 kHz in the",
           "response (parts.md, Front ends); the mic FIR equalizes both per hub from its A2 measurement (XH-020).")
    # Task 15e (review I-4), last so no reference moves: each sense output halved at the MCU, 10 kOhm
    # from MICn_PH_I to GND under the 10 kOhm in series, so the INA181's output, which can near its
    # +5V_A supply on a short, stays within the ADC pin's 3.3 V: 0.1 V per mA there.
    for m in ("MIC1", "MIC2"):
        s.r("10k", f"{m}_PH_I", "GND")
    # Task 15h, last so no reference moves: each feed leg's second 340 ohm, from its first to the pin.
    for m in ("MIC1", "MIC2"):
        for pin in ("HOT", "COLD"):
            s.r(FEED_HALF, f"{m}_{pin}_FEED", f"{m}_{pin}", R1206, FEED_PROPS)
    # Hardware review 4 (I-1), last so no reference moves: a Schottky from AGND to each feed's node.
    # With the hub off, a pin held at -15 V pulls 22 mA a leg out of the unpowered +12V_PH; clamped
    # here, ahead of the shunt, neither the INA181's inputs nor the regulator's output follows it down
    # (parts.md, "The phantom feed and its sense").
    for m in ("MIC1", "MIC2"):
        s.two("D_Schottky", RECTIFIER[0], f"{m}_PH", "AGND", CLAMP_FP, "D", RECTIFIER[1])
