"""Sheet "power": the two NP-F bays, an ideal diode per bay, bulk capacitance, the switching
pre-regulators and the low-noise linear regulators (design section 9). Values and their sources are
in docs/hardware/parts.md ("Power"); the arithmetic is there too.

    bay A, bay B -> LM74700-Q1 + IRLML0030 each -> VBUS (6.0-8.4 V, the pack bus)
    VBUS -> TPS62913 buck, 2.2 MHz fixed, on above about 7.1 V, off below 5.3 V -> +5V0
    +5V0 -> TPS65131 boost and inverter, power save off -> +14V, -14V
    +14V -> TPS7A4901 x3 -> +12V_A (analog), +12V_PH (phantom, sheet "mics"), +5V_A (ADC)
    -14V -> TPS7A3001 -> -12V_A
    +5V0 -> TPS7A2033 -> +3V3 (MCU, fiber link, DAC, comparators); +5V0 also lights the edge LEDs

The four analog regulators' grounds (their GND pins, pads, dividers and capacitors) are AGND: they
stand on the analog side, in the ADC's corner, and only the pre-regulated +-14 V crosses the split
to them, beside the star point (Task 15e, review I-5).
"""

from __future__ import annotations

from hub_common import Sheet

TITLE = "power"
FILE = "power.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
C1206 = "Capacitor_SMD:C_1206_3216Metric"
C1210 = "Capacitor_SMD:C_1210_3225Metric"
# The buck's output capacitors (Task 15e, review I-6): SLVSFP4B section 6.3 asks 40 uF effective at
# least (8.2.2.2.3, p.25), and its Table 8-1 uses three 22 uF. Three 22 uF 10 V X7R 1210s
# (GCM32ER71A226KE12L): Murata's own curve for this part number has about 21 uF left at 5 V (its product
# sheet, 2018-04-09, p.2, "DC bias characteristics"); with -10 % tolerance and 19.4 of 22.7 uF at
# 125 C, three keep about 48 uF (ARITH; parts.md; closes XH-058).
COUT = "22u 10V"
# The boost's and the inverter's rectifiers (Task 15e, review M-9): the inverter's sees VIN + |VNEG|,
# 5 + 14 = 19 V, against the MBRM120's 20 V. DFLS140 (Diodes Inc., DS30446 Rev. 9-2, August 2022):
# 40 V VRRM and 1.1 A IF(AV) (p.2), PowerDI123, the large pad the cathode (p.4, "Suggested Pad
# Layout": X1 2.40 cathode, X 1.05 anode), KiCad's D_PowerDI-123 alike.
RECTIFIER = ("DFLS140", {"MPN": "DFLS140-7"})
BACKFEED = ("MBR0520L", {"MPN": "MBR0520LT1G"})
# SMBJ12A (Vishay 88392): 12 V standoff, 13.3 to 14.7 V at 1 mA, 19.9 V at 30.2 A.
TVS = ("SMBJ12A", {"MPN": "SMBJ12A-E3/52"})
# The TPS65131's inductors, TDK's B82462G4 (6.3 x 6.3 x 3.0 mm; Isat 1.8 A min, 2.2 A typ; 40 mOhm max;
# B82462G4 data sheet, June 2026, p.4), on TDK's own land pattern (p.3; hardware review 2, B-1).
L_SWITCHER = "wl-xmultitap:L_TDK_B82462G4"
L_SWITCHER_MPN = "B82462G4472M000"  # SLVS493E Table 8-2; land pattern: TDK B82462G4 data sheet, June 2026, p.3
# The analog LDOs' HVSSOP-8 with TI's thermal vias in and beside the exposed pad (SBVS121E p.30; review
# 2, N-23): hub_lib.EP_VIAS.
LDO_FP = "wl-xmultitap:HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm_TIVias"
BULK = "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"


def _bay(s: Sheet, bay: str) -> None:
    pack = f"BAY_{bay}"
    s.part("Power_Management", "LM74700", "LM74700-Q1",
           {"6": pack, "4": "VBUS", "5": f"P_GATE_{bay}", "1": f"P_VCAP_{bay}", "3": pack, "2": "GND"},
           "Package_TO_SOT_SMD:SOT-23-6", "U", {"MPN": "LM74700QDBVRQ1"})
    s.c("100n", f"P_VCAP_{bay}", pack)  # VCAP to ANODE, 0.1 uF minimum (SNOSD17G p.5)
    s.part("wl-xmultitap", "IRLML0030", "IRLML0030", {"1": f"P_GATE_{bay}", "2": pack, "3": "VBUS"},
           "Package_TO_SOT_SMD:SOT-23", "Q", {"MPN": "IRLML0030TRPBF"})
    # The pack's own voltage, read by GPIO26/27 (ADC0/1, not 5 V tolerant): 8.4 V reads 2.36 V.
    s.r("1M", pack, f"{pack}_SENSE")
    s.r("390k", f"{pack}_SENSE", "GND")
    s.c("100n", f"{pack}_SENSE", "GND")
    s.flag(pack)


def test_point(s: Sheet, net: str) -> str:
    """A bring-up test point on `net` (Task 15e, review M-7): a 1.5 mm pad on the top, no part."""
    return s.part("Connector", "TestPoint", net, {"1": net}, "TestPoint:TestPoint_Pad_D1.5mm", "TP")


def build(s: Sheet) -> None:
    # Both bays' wiring comes to the board at one connector (the plan's Task 15): the holders sit on
    # the case, reachable without moving it (design section 10), and each pack's return has its own pin.
    s.part("Connector_Generic", "Conn_01x04", "NP-F bays", {"1": "BAY_A", "2": "GND", "3": "GND", "4": "BAY_B"},
           "Connector_JST:JST_XH_B4B-XH-A_1x04_P2.50mm_Vertical", "J",
           {"MPN": "B4B-XH-A", "Note": "wired to the two NP-F holders' contacts; holder part UNVERIFIED (XH-022)"})
    _bay(s, "A")
    _bay(s, "B")
    s.newline()
    # Bulk on the pack bus: 2 x 470 uF (ARITH in parts.md: the swap is the ideal diodes' handover).
    s.cp("470u 25V", "VBUS", "GND", BULK)
    s.cp("470u 25V", "VBUS", "GND", BULK)
    s.flag("VBUS")
    s.flag("GND")

    # TPS62913 buck to +5V0. S-CONF to VIN: 2.2 MHz, no spread spectrum, no sync (SLVSFP4B Table 7-1).
    s.part("Regulator_Switching", "TPS62913", "TPS62913",
           {"6": "VBUS", "1": "P5V0_EN", "2": "P5V0_SW", "3": "+5V0", "4": "GND", "5": "P5V0_PG",
            "7": "GND", "8": "P5V0_NRSS", "9": "P5V0_FB", "10": "VBUS"},
           "Package_DFN_QFN:Texas_RPU0010A_VQFN-HR-10_2x2mm_P0.5mm", "U", {"MPN": "TPS62913RPUR"})
    s.c("10u 25V", "VBUS", "GND", C1206)
    s.c("10u 25V", "VBUS", "GND", C1206)
    s.c("100n", "VBUS", "GND", "Capacitor_SMD:C_0402_1005Metric")  # across VIN and PGND (gen_pcb, N-15)
    s.l("2.2u", "P5V0_SW", "+5V0", "wl-xmultitap:L_Bourns_SRP3212A")  # Bourns' own layout (hub_lib)
    s.c(COUT, "+5V0", "GND", C1210)
    s.c(COUT, "+5V0", "GND", C1210)
    s.r("52.3k", "+5V0", "P5V0_FB")  # VOUT = 0.8 V x (1 + 52.3k/10k) = 4.98 V (ARITH)
    s.r("10k", "P5V0_FB", "GND")
    s.c("4.7n", "P5V0_NRSS", "GND")
    # EN/SYNC as the hub's undervoltage lockout (Task 15j, hardware review 5's m-4; ARITH in parts.md, "The
    # rails"): off at 0.90 V x 5.89 = 5.30 V at the bus (5.10 to 5.52 V worst case). On at 7.1 V (6.75 to
    # 7.43): PG, low until +5V0 is up, sets the third resistor (the sheet's last) across the lower one.
    s.r("49.9k", "VBUS", "P5V0_EN", props={"Tolerance": "0.1%"})
    s.r("10.2k", "P5V0_EN", "GND", props={"Tolerance": "0.1%"})
    s.flag("+5V0")
    s.newline()

    # TPS65131 boost (+14V) and inverter (-14V), after SLVS493E Figure 8-1 without Q1 (BSW open),
    # power save off (PSP = PSN = GND) so neither converter bursts at an audio rate.
    s.part("wl-xmultitap", "TPS65131", "TPS65131",
           {"1": "P14_LP", "24": "P14_LP", "2": "GND", "3": "GND", "4": "P14_VIN", "5": "+5V0",
            "6": "+5V0", "7": None, "8": "P14_VIN", "9": "GND", "10": "P14_VIN", "11": "GND",
            "12": None, "20": None, "13": "P14_LN", "14": "P14_LN", "15": "-14V", "16": "P14_FBN",
            "17": "P14_VREF", "18": "P14_CN", "19": "GND", "21": "P14_CP", "22": "P14_FBP",
            "23": "+14V", "25": "GND"},
           "wl-xmultitap:VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm_PasteOffVias", "U",
           {"MPN": "TPS65131RGER"})
    s.r("100", "+5V0", "P14_VIN")  # R7
    s.c("100n", "P14_VIN", "GND")  # C3
    s.flag("P14_VIN")
    s.c("4.7u", "+5V0", "GND", C0805)  # C1
    s.c("4.7u", "+5V0", "GND", C0805)  # C2
    s.l("4.7u", "+5V0", "P14_LP", L_SWITCHER, {"MPN": L_SWITCHER_MPN})
    s.two("D_Schottky", RECTIFIER[0], "+14V", "P14_LP", "Diode_SMD:D_PowerDI-123", "D", RECTIFIER[1])  # K, A
    s.r("909k", "+14V", "P14_FBP")  # VPOS = 1.213 V x (1 + 909k/86.6k) = 13.95 V (ARITH)
    s.r("86.6k", "P14_FBP", "GND")
    s.c("6.8p", "+14V", "P14_FBP")  # C9
    s.c("220n", "P14_VREF", "GND")  # C8
    s.r("105k", "P14_VREF", "P14_FBN")  # R4
    s.r("1.21M", "P14_FBN", "-14V")  # R3: VNEG = -1.213 V x 1.21M/105k = -13.98 V (ARITH)
    s.c("7.5p", "P14_FBN", "-14V")  # C10
    s.c("10n", "P14_CP", "GND")  # C6
    s.c("4.7n", "P14_CN", "GND")  # C7
    s.l("4.7u", "P14_LN", "GND", L_SWITCHER, {"MPN": L_SWITCHER_MPN})
    s.two("D_Schottky", RECTIFIER[0], "P14_LN", "-14V", "Diode_SMD:D_PowerDI-123", "D", RECTIFIER[1])  # K, A
    for rail in ("+14V", "-14V"):
        for _ in range(4):  # C4, C5: 4 x 4.7 uF each (Table 8-2)
            s.c("4.7u 25V", rail, "GND", C1206)
    s.flag("+14V")
    s.flag("-14V")
    s.newline()

    # The low-noise linear regulators. TPS7A49: VOUT = 1.194 V x (1 + R1/R2) (SBVS121E Equation 2).
    for rail, r1, mpn in (("+12V_A", "90.9k", "TPS7A4901DGNR"), ("+12V_PH", "90.9k", "TPS7A4901DGNR"),
                          ("+5V_A", "32.4k", "TPS7A4901DGNR")):
        tag = rail.strip("+").replace("V_", "V")
        s.part("wl-xmultitap", "TPS7A4901", "TPS7A4901",
               {"8": "+14V", "5": "+14V", "6": f"P{tag}_NR", "3": None, "7": None, "1": rail,
                "2": f"P{tag}_FB", "4": "AGND", "9": "AGND"},
               LDO_FP, "U", {"MPN": mpn})
        s.c("10u 25V", "+14V", "AGND", C1206)
        s.c("10u 25V", rail, "AGND", C1206)
        s.c("10n", f"P{tag}_NR", "AGND")
        s.r(r1, rail, f"P{tag}_FB")
        s.r("10k", f"P{tag}_FB", "AGND")
        s.c("10n", rail, f"P{tag}_FB")  # CFF, 10 nF (section 9.1.4)
    # TPS7A3001: -12 V from R1 = 93.1k, R2 = 10k (SBVS125D Table 2).
    s.part("wl-xmultitap", "TPS7A3001", "TPS7A3001",
           {"8": "-14V", "5": "-14V", "6": "P12VN_NR", "3": None, "7": None, "1": "-12V_A",
            "2": "P12VN_FB", "4": "AGND", "9": "AGND"},
           LDO_FP, "U", {"MPN": "TPS7A3001DGNR"})
    s.c("10u 25V", "-14V", "AGND", C1206)
    s.c("10u 25V", "-12V_A", "AGND", C1206)
    s.c("10n", "P12VN_NR", "AGND")
    s.r("93.1k", "-12V_A", "P12VN_FB")
    s.r("10k", "P12VN_FB", "AGND")
    s.c("10n", "-12V_A", "P12VN_FB")
    # +3V3: TPS7A2033 from +5V0 (SBVS338H: IN 1, GND 2, EN 3, NC 4, OUT 5).
    s.part("Regulator_Linear", "TPS7A20xxxDBV", "TPS7A2033",
           {"1": "+5V0", "2": "GND", "3": "+5V0", "4": None, "5": "+3V3"},
           "Package_TO_SOT_SMD:SOT-23-5", "U", {"MPN": "TPS7A2033PDBVR"})
    s.c("1u", "+5V0", "GND")
    s.c("1u", "+3V3", "GND")
    s.c("10u", "+3V3", "GND", C0805)
    s.note("Pack bus VBUS: either pack runs the hub through its own ideal diode; no priority logic (section 9).",
           "Converters: TPS62913 at 2.2 MHz and TPS65131 in fixed-frequency mode; not synchronized to the frame",
           "rate, because the MCU that would clock them is powered by them (parts.md, XH-024).")
    s.newline()
    # Added in Task 15e, last so no earlier reference moves: the buck's third output capacitor (I-6)
    # and the digital side's rails' test points (M-7). The fiducials are the board's own (gen_pcb.py).
    s.c(COUT, "+5V0", "GND", C1210)
    for net in ("VBUS", "+5V0", "+14V", "-14V", "+3V3", "GND"):
        test_point(s, net)
    # Task 15j (hardware review 5), last so no earlier reference moves.
    # m-4: the lockout's hysteresis: PG (open drain, low while the buck is off or its output is low) to EN.
    s.r("46.4k", "P5V0_EN", "P5V0_PG")
    # m-2: a mic pin at +15 V feeds +12V_PH back; with the hub off its regulator's OUT may stand only 0.3 V
    # above IN (SBVS121E section 6.1). MBR0520LT1G: 0.300 V maximum at 100 mA (MBR0520LT1/D Rev. 7, October 2024,
    # p.2), against the 40 mA two pins feed.
    s.two("D_Schottky", BACKFEED[0], "+14V", "+12V_PH", "Diode_SMD:D_SOD-123", "D", BACKFEED[1])  # K, A
    # m-3: a mic pin forced to -15 V at once empties 44 uF of coupling capacitors into -12V_A: held by a
    # 12 V TVS, and its regulator's body by a Schottky to -14V, so U104's VNEG stays inside -17 V.
    s.two("D_Schottky", RECTIFIER[0], "-12V_A", "-14V", "Diode_SMD:D_PowerDI-123", "D", RECTIFIER[1])  # K, A
    s.two("D_Zener", TVS[0], "AGND", "-12V_A", "Diode_SMD:D_SMB", "D", TVS[1])  # K, A
