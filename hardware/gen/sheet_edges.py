"""Sheet "edges": each photodiode's edge to the board, on its own HFBR-1414TZ (design section 8.5).

    PDn_TIA (the TIA's output, sheet "analog", before its filter) -> 14.7k / 10.2k (x 0.40964) -> TLV3502 +IN
    MCP4728 channel A or B (internal 2.048 V reference, gain 1: 0.5 mV a code) -> TLV3502 -IN
    TLV3502 OUT -> IRLML0030 gate -> HFBR-1414TZ cathode; anode from +5V0 through 43 ohm

So threshold code t is t x 0.5 mV / 0.40964 = t x 1.2206 mV at the TIA, t x 5.000 V / 4096 to
0.01 % (ARITH, parts.md "Edges"). A 2 MOhm feedback gives the comparator about 24 mV of hysteresis
at the TIA on top of its own; 100 pF at +IN holds off what a near edge couples in. The LED's light is a comparator's alone: no MCU pin reaches the FET,
the LED or the 43 ohm (tests/test_schematic.py).
"""

from __future__ import annotations

from hub_common import Sheet

TITLE = "edges"
FILE = "edges.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"


def _channel(s: Sheet, n: int) -> None:
    s.r("14.7k", f"PD{n}_TIA", f"PD{n}_CMP", props={"Tolerance": "0.1%"})
    s.r("10.2k", f"PD{n}_CMP", "GND", props={"Tolerance": "0.1%"})
    s.r("2M", f"EDGE{n}_GATE", f"PD{n}_CMP")  # hysteresis
    s.r("100k", f"EDGE{n}_GATE", "GND")  # holds the FET off while the comparator is unpowered
    s.part("wl-xmultitap", "IRLML0030", "IRLML0030", {"1": f"EDGE{n}_GATE", "2": "GND", "3": f"EDGE{n}_K"},
           "Package_TO_SOT_SMD:SOT-23", "Q", {"MPN": "IRLML0030TRPBF"})
    s.r("43", "+5V0", f"EDGE{n}_A", "Resistor_SMD:R_2010_5025Metric", {"Tolerance": "1%", "Power": "0.75W"})
    s.part("wl-xmultitap", "HFBR-1414TZ", "HFBR-1414TZ",
           {"2": f"EDGE{n}_A", "6": f"EDGE{n}_A", "7": f"EDGE{n}_A", "3": f"EDGE{n}_K",
            "1": None, "4": None, "5": None, "8": None},
           "wl-xmultitap:HFBR_ST", "U", {"MPN": "HFBR-1414TZ"})


def build(s: Sheet) -> None:
    s.part("Analog_DAC", "MCP4728", "MCP4728",
           {"1": "+3V3", "2": "I2C_SCL", "3": "I2C_SDA", "4": "GND", "5": "DAC_RDY", "6": "PD1_THR",
            "7": "PD2_THR", "8": None, "9": None, "10": "GND"},
           "Package_SO:MSOP-10_3x3mm_P0.5mm", "U", {"MPN": "MCP4728-E/UN"})
    s.r("100k", "+3V3", "DAC_RDY")  # "An external pull-up resistor (about 100 kOhm) is needed" (Table 3-1)
    s.c("100n", "+3V3", "GND", C0603)
    s.c("10u", "+3V3", "GND", C0805)
    s.part("wl-xmultitap", "TLV3502", "TLV3502",
           {"1": "PD1_CMP", "2": "PD1_THR", "7": "EDGE1_GATE", "3": "PD2_CMP", "4": "PD2_THR",
            "6": "EDGE2_GATE", "8": "+3V3", "5": "GND"},
           "Package_TO_SOT_SMD:SOT-23-8", "U", {"MPN": "TLV3502AIDCNR"})
    s.c("100n", "+3V3", "GND", C0603)
    s.newline()
    _channel(s, 1)
    s.newline()
    _channel(s, 2)
    s.c("10u", "+5V0", "GND", C0805)
    # Each LED's own 100 nF at its 43 ohm's +5V0 end (Task 15d, XH-050): the comparator switches the
    # LED's 64 to 86 mA in one edge, and this closes that loop at the LED (gen_pcb.py places the
    # resistor, the FET and this capacitor at the LED's pins), not through the +5V0 trace.
    s.c("100n", "+5V0", "GND", C0603)
    s.c("100n", "+5V0", "GND", C0603)
    # Task 15j (hardware review 5, I-1), last so no reference moves: 100 pF C0G at each comparator's signal
    # input, so an ADC line's edge coupled into the ~6 kohm node divides against 110 pF, not 9.5. It delays the edge by
    # 0.6 us (CALC, parts.md "Edges"); the 2 Mohm's DC hysteresis is unchanged.
    for n in (1, 2):
        s.c("100p", f"PD{n}_CMP", "GND", C0603, {"Dielectric": "C0G", "Tolerance": "5%"})
    s.note("PD1_TIA and PD2_TIA come from the transimpedance stages (sheet analog), before the photodiodes' anti-alias filter.")
