"""Sheet "booth": the booth connector for the lever and the button, and the current-limited switch
that supplies both (design section 5.6).

    +5V0 -> TPS2553, enabled by +3V3, 130 mA limit (RILIM 210 kOhm), FAULT -> BOOTH_FAULT_N -> BOOTH_5V
    BOOTH_5V -> the lever's sensor (connector pin 1) and the three pull-ups
    button contact, lever presence, button presence:
        connector pin -> ESD2CAN24 to GND; 10 kOhm to BOOTH_5V; 10 kOhm in series -> BAT54S to GND
        and to BOOTH_5V -> its MCU pin
    lever position (pin 8) -> ESD2CAN24 to AGND -> LEVER_POS, the joystick's front end (sheet "analog")

Each plug shorts its presence pin to its return inside its shell; an open presence pin reads high,
"not measured". A closed button reads low, "pressed". A short or a wet cable in either plug pulls on
BOOTH_5V, never on a hub rail: the switch limits it to 110-150 mA (SLVS841G p.7) and its FAULT output
tells the MCU (BOOTH_FAULT_N, GPIO21), which then sets both inputs' "not measured" (design section 5.6).

The MCU pins (GPIO18-21) are fault tolerant: "they will tolerate voltages up to 5.5 V, provided IOVDD
is powered to 3.3 V" (RP2350 datasheet, pin types table), and take -0.5 V at least (VPIN_FT). So the
switch is enabled by +3V3 (EN, VIH 1.1 V, SLVS841G p.6): BOOTH_5V exists only while IOVDD does. And
a cable at +-15 V reaches a pin only through 10 kOhm and a BAT54S, which holds it between GND - 0.3 V
and BOOTH_5V + 0.3 V (1.5 mA at most). The connector on the hub's face and its pin-out are in
parts.md, "The booth connector".
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import test_point

TITLE = "booth"
FILE = "booth.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"

# Connector pin -> net. parts.md's "Pins: booth connector" table is held to this by the tests.
# The order (Task 15e, review I-5): the header's digital pins (1-5) at its right end and its analog
# pins (7, 8) at its left, a spare between them, so the ground split runs under the spare (pin 6,
# gen_pcb.py) and neither side's lines cross it at the front: the button's and the presence lines
# to GND on the right, the lever's position and its return to AGND on the left.
CONNECTOR = {
    "1": "BOOTH_5V",  # the lever sensor's supply
    "2": "BOOTH_LEVER_PRES",  # shorted to pin 7 in the lever's plug
    "3": "BOOTH_BUTTON",  # the button's contact
    "4": "GND",  # the button's return
    "5": "BOOTH_BUTTON_PRES",  # shorted to pin 4 in the button's plug
    "6": None,  # spare: the split runs under it
    "7": "AGND",  # the lever's return
    "8": "LEVER_POS",  # its position, 0 to +5.0 V
    "MP": None,  # the header's solder tabs, on no net: one stands over each ground
}
# Each protected digital input: connector net -> MCU net (pinmap.toml's GPIO18-20).
INPUTS = {"BOOTH_BUTTON": "BUTTON_N", "BOOTH_LEVER_PRES": "LEVER_PRESENT_N",
          "BOOTH_BUTTON_PRES": "BUTTON_PRESENT_N"}
PULLUP = "10k"
SERIES = "10k"
RILIM = "210k"  # SLVS841G p.7: IOS 110 / 130 / 150 mA (min / typ / max) at RILIM = 210 kOhm


def current_limited_switch(s: Sheet, out: str, fault: str) -> None:
    """A TPS2553 from +5V0, on while +3V3 is, its limit at 130 mA, FAULT pulled up to +3V3."""
    s.part("wl-xhub", "TPS2553", "TPS2553", {"1": "+5V0", "3": "+3V3", "5": f"{out}_ILIM", "6": out,
                                              "4": fault, "2": "GND"},
           "Package_TO_SOT_SMD:SOT-23-6", "U", {"MPN": "TPS2553DBVR"})
    s.r(RILIM, f"{out}_ILIM", "GND", props={"Tolerance": "1%"})
    s.c("100n", "+5V0", "GND", C0603)  # "a 0.1uF or greater ceramic capacitor from IN to GND" (p.4)
    s.c("1u", out, "GND", C0805)
    s.r("10k", "+3V3", fault)


def build(s: Sheet) -> None:
    s.part("Connector_Generic_MountingPin", "Conn_01x08_MountingPin", "booth", dict(CONNECTOR),
           "Connector_JST:JST_GH_BM08B-GHS-TBT_1x08-1MP_P1.25mm_Vertical", "J",
           {"MPN": "BM08B-GHS-TBT",
            "Note": "a harness to the face's Switchcraft EN3P9F26X (EN3 bulletin 602), pin n to pin n",
            "Function": "booth: lever and button"})
    current_limited_switch(s, "BOOTH_5V", "BOOTH_FAULT_N")
    s.newline()
    # ESD at the connector: the three digital inputs and the supply to GND, the position to AGND.
    s.part("wl-xhub", "ESD2CAN24", "ESD2CAN24", {"1": "BOOTH_BUTTON", "2": "BOOTH_BUTTON_PRES", "3": "GND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24QDBZRQ1"})
    s.part("wl-xhub", "ESD2CAN24", "ESD2CAN24", {"1": "BOOTH_LEVER_PRES", "2": "BOOTH_5V", "3": "GND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24QDBZRQ1"})
    s.part("wl-xhub", "ESD2CAN24", "ESD2CAN24", {"1": "LEVER_POS", "2": None, "3": "AGND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24QDBZRQ1"})
    s.newline()
    for pin_net, mcu_net in INPUTS.items():
        s.r(PULLUP, "BOOTH_5V", pin_net)
        s.r(SERIES, pin_net, mcu_net)
        s.part("Diode", "BAT54S", "BAT54S", {"1": "GND", "2": "BOOTH_5V", "3": mcu_net},
               "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "BAT54S-7-F"})
    s.note("Presence pins: each plug shorts its own to its return; open = not measured (design section 5.6).",
           "BOOTH_FAULT_N low = the switch is limiting: both inputs not measured, lever channel 8 reason 2.")
    test_point(s, "BOOTH_5V")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
