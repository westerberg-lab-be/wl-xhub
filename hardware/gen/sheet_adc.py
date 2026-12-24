"""Sheet "adc": the ADS8588S on its +-5 V range, its reference and decoupling, and the star point.

Strapping (SBAS642A section 8.4.1): RANGE low (+-5 V), OS[2:0] = 000 (no oversampling; Table 1's
gain is 3 dB at most and the hub decimates in its own FIR), REFSEL high (internal 2.5 V reference),
STBY high (running), PAR/SER/BYTE SEL high with DB15/BYTE SEL low (serial), DB14/HBEN and DB[13:9]
low as the serial mode requires, and DB[6:0] (pins 16-22) to ground: "When the device operates in
serial interface mode ... these pins must be tied to DGND or to a logic low input" (section
8.4.1.17, p.37; Task 15e, review I-1: Task 13 had read them as outputs and left them open). The
serial read uses both DOUTA and DOUTB, during the next conversion (parts.md, "Readout").

Decoupling as the data sheet's sections 10 and 11.1 ask (pp.51-52; Task 15e, review I-2): 1 uF X7R
0603 at each AVDD pin (1, 37-38, 48) and at DVDD (23), "as close to the supply pins as possible";
REFCAP and REFIO each 10 uF X7R "placed on the top layer and directly connected to the pins ...
Avoid placing vias"; REGCAP1 and REGCAP2 1 uF X7R each. gen_pcb.py lays those four at their pins.

CONVSTA and CONVSTB are one net, ADC_CONVST, driven only by the MCU pin `tick_rx` and `sample_timer`
side-set (GPIO3, CONVST in pinmap.toml) through 33 ohm at that pin; RD/SCLK the same, ADC_SCLK_A from
ADC_SCLK (sheet "mcu", XH-061).

The eight inputs carry link channels 0-6 and 8 (design section 6), driven from sheets "mics" and "analog".
Every input's return, the case and the digital ground meet at this ADC's AGND: the net ties here
are the star point (design section 11).
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import test_point

TITLE = "adc"
FILE = "adc.kicad_sch"

C0402 = "Capacitor_SMD:C_0402_1005Metric"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"

# ADS8588S input n (AIN_nP) -> net, by link channel (design section 6).
INPUTS = {1: "ADC_MIC1", 2: "ADC_MIC2", 3: "ADC_TILT", 4: "ADC_JOYX", 5: "ADC_JOYY", 6: "ADC_PD1",
          7: "ADC_PD2", 8: "ADC_LEVER"}


def build(s: Sheet) -> None:
    nets: dict[str, str | None] = {}
    for n, net in INPUTS.items():
        nets[str(47 + 2 * n)] = net  # AIN_nP: 49, 51, ... 63
        nets[str(48 + 2 * n)] = "AGND"  # AIN_nGND: 50, 52, ... 64
    nets.update({
        "42": "ADC_REFIO", "44": "ADC_REFCAP", "45": "ADC_REFCAP", "43": "AGND", "46": "AGND",
        "36": "ADC_REGCAP1", "39": "ADC_REGCAP2",
        "1": "+5V_A", "37": "+5V_A", "38": "+5V_A", "48": "+5V_A",
        "2": "AGND", "26": "AGND", "35": "AGND", "40": "AGND", "41": "AGND", "47": "AGND",
        "9": "ADC_CONVST", "10": "ADC_CONVST", "11": "ADC_RESET", "13": "ADC_CS", "12": "ADC_SCLK_A",
        "14": "ADC_BUSY", "15": "ADC_FRSTDATA", "24": "ADC_DOUTA", "25": "ADC_DOUTB",
        "3": "AGND", "4": "AGND", "5": "AGND", "6": "+3V3", "7": "+3V3", "8": "AGND", "34": "+3V3",
        "32": "AGND", "33": "AGND",
        "27": "AGND", "28": "AGND", "29": "AGND", "30": "AGND", "31": "AGND",
        "16": "AGND", "17": "AGND", "18": "AGND", "19": "AGND", "20": "AGND", "21": "AGND", "22": "AGND",
        "23": "+3V3",
    })
    s.part("wl-xmultitap", "ADS8588S", "ADS8588S", nets, "Package_QFP:LQFP-64_10x10mm_P0.5mm", "U",
           {"MPN": "ADS8588SIPMR"})
    # Reference: REFIN/REFOUT 10 uF to REFGND; REFCAPA and REFCAPB shorted, 10 uF to AGND;
    # REGCAP1, REGCAP2 1 uF each (SBAS642A pin functions, pp.5-6).
    s.c("10u", "ADC_REFIO", "AGND", C0805)
    s.c("10u", "ADC_REFCAP", "AGND", C0805)
    # 0402s, so both stand in the row at their pins with REFIO's and REFCAP's (Task 15f, review 2's N-17)
    s.c("1u", "ADC_REGCAP1", "AGND", C0402)
    s.c("1u", "ADC_REGCAP2", "AGND", C0402)
    for _ in range(4):  # 1 uF at each AVDD pin (section 10, p.51), and 10 uF for the rail
        s.c("1u", "+5V_A", "AGND", C0603)
    s.c("10u", "+5V_A", "AGND", C0805)
    s.c("1u", "+3V3", "AGND", C0603)  # DVDD, "decouple with AGND on pin 26": 1 uF (section 10)
    s.newline()
    # The star point: digital ground and the case meet the ADC's ground here, and only here.
    s.part("Device", "NetTie_2", "star point", {"1": "AGND", "2": "GND"},
           "NetTie:NetTie-2_SMD_Pad2.0mm", "NT")
    s.part("Device", "NetTie_2", "case bond", {"1": "AGND", "2": "CASE"},
           "NetTie:NetTie-2_SMD_Pad2.0mm", "NT")
    s.part("Mechanical", "MountingHole_Pad", "case", {"1": "CASE"},
           "MountingHole:MountingHole_3.2mm_M3_Pad", "H")
    s.flag("AGND")
    s.flag("CASE")
    s.note("Case stud: on the case, outside this board; one strap from it to the booth's grounding scheme is",
           "left open by default and decided on the rig by test B2 (design section 11).")
    s.newline()
    # Task 15e (review M-7): bring-up test points, last so no earlier reference moves. The analog
    # rails and AGND here, in the ADC's corner with their regulators; the ADC's control lines and
    # its first data line beside its pins.
    for net in ("+12V_A", "-12V_A", "+5V_A", "+12V_PH", "AGND", "ADC_CONVST", "ADC_CS", "ADC_SCLK_A", "ADC_BUSY",
                "ADC_RESET", "ADC_DOUTA"):
        test_point(s, net)
