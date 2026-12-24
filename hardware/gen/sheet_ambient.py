"""Sheet "ambient": the hub's end of the ambient light sensor's cable (design section 5.5), and the
sensor's own board (hardware/amb/, `build_board`).

    hub: I2C0 (I2C_SDA, I2C_SCL; 4.7 kOhm pull-ups on sheet "mcu") -> PCA9615 -> RJ45 -> twisted pairs
    amb: RJ45 -> PCA9615 -> I2C (10 kOhm pull-ups) -> OPT4001 (ADDR to GND: address 1000100, 0x44)

The cable is a shielded Cat 5 patch cable with locking plugs (T568B pairs): SCL on pins 1/2, SDA on 3/6,
+5 V on 4 and 5, ground on 7 and 8. Each end of each pair is terminated as NXP's PCA9615 data sheet
(Rev. 2, p.9) gives for VDD(B) = 5 V and Cat 5: 600 ohm (604, E96) from VDD(B) to D+, 120 ohm across,
600 ohm from D- to ground, 100 ohm in parallel. VDD(B) is 5 V at both ends: the hub's +5V0 through its
own TPS2553 (130 mA, FAULT on GPIO22), so a shorted cable cannot pull +5V0 down. The sensor board makes
its 3.3 V with a TPS7A2033 (SBVS338H), as the hub does.

The cable's ground is the hub's GND, which meets AGND only at the star point (design section 11); the
shield is CASE at the hub and left open at the sensor, so it carries no ground current.
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import test_point
from sheet_booth import current_limited_switch

TITLE = "ambient"
FILE = "ambient.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"

# RJ45 pin -> signal (T568B pairs), the same at both ends. parts.md's "Pins: ambient cable" holds it.
CABLE = {"1": "DSCLP", "2": "DSCLM", "3": "DSDAP", "6": "DSDAM", "4": "5V", "5": "5V", "7": "GND", "8": "GND"}
R_BIAS = "604"  # NXP's 600 ohm, E96
R_TERM = "120"


def dic_end(s: Sheet, side: str, vdd_a: str, vdd_b: str, sda: str, scl: str, shield: str | None) -> None:
    """One end of the differential I2C link: PCA9615, both pairs' terminations, ESD, and the RJ45."""
    d = {k: f"{side}_{k}" for k in ("DSCLP", "DSCLM", "DSDAP", "DSDAM")}
    cable = {pin: (vdd_b if sig == "5V" else "GND" if sig == "GND" else d[sig]) for pin, sig in CABLE.items()}
    cable["SH"] = shield
    s.part("Connector", "RJ45_Shielded", "ambient cable", cable,
           "Connector_RJ:RJ45_Amphenol_RJHSE5380", "J",
           {"MPN": "RJHSE5380", "Function": "ambient light cable", "Note": "its drawing unread (XH-039)"})
    s.part("Interface", "PCA9615DP", "PCA9615", {"1": vdd_a, "2": sda, "3": vdd_a, "4": scl, "5": "GND",
                                                  "6": d["DSCLM"], "7": d["DSCLP"], "8": d["DSDAP"],
                                                  "9": d["DSDAM"], "10": vdd_b},
           "Package_SO:TSSOP-10_3x3mm_P0.5mm", "U", {"MPN": "PCA9615DPZ"})
    s.c("100n", vdd_a, "GND", C0603)
    s.c("100n", vdd_b, "GND", C0603)
    for p, m in (("DSCLP", "DSCLM"), ("DSDAP", "DSDAM")):
        s.r(R_BIAS, vdd_b, d[p], props={"Tolerance": "1%"})
        s.r(R_TERM, d[p], d[m], props={"Tolerance": "1%"})
        s.r(R_BIAS, d[m], "GND", props={"Tolerance": "1%"})
    s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": d["DSCLP"], "2": d["DSCLM"], "3": "GND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24DBZRQ1"})
    s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": d["DSDAP"], "2": d["DSDAM"], "3": "GND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24DBZRQ1"})


def build(s: Sheet) -> None:
    current_limited_switch(s, "AMB_5V", "AMB_FAULT_N")
    s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": "AMB_5V", "2": None, "3": "GND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24DBZRQ1"})
    s.newline()
    dic_end(s, "AMB", "+3V3", "AMB_5V", "I2C_SDA", "I2C_SCL", "CASE")
    s.note("Ambient light sensor's cable: shielded Cat 5, locking RJ45 plugs; the sensor board is hardware/amb/.",
           "AMB_FAULT_N low = the cable's 5 V is limiting (a short): ambient light not measured, reason 2.")
    test_point(s, "AMB_5V")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    # Hardware review 4 (m-3), last so no reference moves: the PCA9615's cable-side supply (pin 10) its
    # own 100 nF, dic_end()'s standing at the load switch since Task 15g.
    s.c("100n", "AMB_5V", "GND", C0603)


def build_board(s: Sheet) -> None:
    """hardware/amb/amb.kicad_sch: the sensor's own board, at the animal's head height."""
    dic_end(s, "SENS", "+3V3", "SENS_5V", "SENS_SDA", "SENS_SCL", None)
    s.flag("SENS_5V")  # supplied over the cable
    s.flag("GND")
    s.newline()
    s.part("Regulator_Linear", "TPS7A20xxxDBV", "TPS7A2033",
           {"1": "SENS_5V", "2": "GND", "3": "SENS_5V", "4": None, "5": "+3V3"},
           "Package_TO_SOT_SMD:SOT-23-5", "U", {"MPN": "TPS7A2033PDBVR"})
    s.c("1u", "SENS_5V", "GND")
    s.c("1u", "+3V3", "GND")
    s.part("wl-xmultitap", "OPT4001", "OPT4001", {"1": "+3V3", "2": "GND", "3": None, "4": "GND", "5": "SENS_SCL",
                                              "6": None, "7": "SENS_INT", "8": "SENS_SDA"},
           "wl-xmultitap:DTS0008A", "U", {"MPN": "OPT4001DTSR"})
    s.c("100n", "+3V3", "GND", C0603)
    # "Connect with a 10-kOhm resistor to a 1.6-V to 5.5-V supply" (SBOS993A Table 6-2), each of SCL, SDA, INT.
    s.r("10k", "+3V3", "SENS_SCL")
    s.r("10k", "+3V3", "SENS_SDA")
    s.r("10k", "+3V3", "SENS_INT")
    s.note("wl-xmultitap ambient light sensor: OPT4001 at the animal's head height, facing as the animal faces",
           "(design section 5.5). Cable to the hub: shielded Cat 5 (pinout: docs/hardware/parts.md). No light source on",
           "this board. Generated by hardware/gen/gen_hub.py.")
