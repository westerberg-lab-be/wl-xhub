"""Sheet "booth": the booth connector for the lever and the button, the lever's supply, and the watch on
every wire of the booth's cable (design section 5.6).

The rule (design section 2): a failure reads as "not measured", never as a press or a release, from the
first frame. So neither input may lean on a rail the cable can pull down, and each wire is watched for
a level no working sensor makes. Two faults make a level that one does, and are not seen (parts.md, "What is
left"): a contact that closes badly reads as a press, and so does the button's wire on the lever's position wire,
which the harness must keep apart:

    button   +3V3 -> 2.2 kOhm -> the button's wire -> (at the switch: 732 ohm, then the contact with 5.90 kOhm
             across it) -> GND. The contact is normally closed: released is a quarter of +3V3, pressed three
             quarters, so a wet film to ground looks like rest, never like a press; a short reads 0, a broken
             wire or return reads +3V3. U901 (TLV9024, on +3V3) compares the wire with 1/8, 1/2 and 7/8 of +3V3:
             BUTTON_N high = pressed; BUTTON_FAULT_N low = outside 1/8 to 7/8, not measured
    lever    +12V_A -> 390 ohm (2010) -> TPS7A4901 -> BOOTH_5V, on AGND, 5 V; a shorted cable takes 31 mA through
             the resistor, which +12V_A carries without falling. The lever's sensor is ratiometric; its plug
             brings its own supply back (BOOTH_5V_SENSE) and its own ground (BOOTH_LEVER_PRES), and
             U903 (TLV9024, on +5V_A) compares
             - the position with 7 % and 93 % of that sensed supply: BOOTH_FAULT_N low outside it
             - the sensed supply with 4.5 and 5.4 V: the same line low outside it, or when the regulator's
               input (BOOTH_VIN) falls to about 6 V, before its output moves
             and U901's fourth comparator the sensor's ground with 0.41 V: the same line low above it.
             One line for all of the lever's faults: the firmware does the same for each, and one line crosses the split
    presence each plug shorts its presence pin to its return: low = plugged in (10 kOhm to +3V3)

Each fault line holds 2.2 nF against 10 kOhm: a fault pulls it low in under a microsecond, and it stays low
for about 20 us after, so the next sample of the levels (one every 6.67 us, firmware/pio/adc.pio) sees it.

+-15 V on any wire: the button's 2.2 kOhm takes 8.3 mA at most (ARITH), 152 mW of its 1206's 250; every
comparator input stands behind 10 kOhm (the sensed supply's divider: 1.40 kOhm) and a BAT54S to its own
comparator's rails. The two sockets on the hub's face and J901's pin-out are in parts.md, "The booth connector".
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import C1206, LDO_FP, test_point

TITLE = "booth"
FILE = "booth.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
R1206 = "Resistor_SMD:R_1206_3216Metric"
R2010 = "Resistor_SMD:R_2010_5025Metric"
SOT23 = "Package_TO_SOT_SMD:SOT-23"

# Connector pin -> net. parts.md's "Pins: booth connector" table is held to this by the tests.
# The order (Task 15e, review I-5): the header's digital pins (1-4) at its right end and its analog
# pins (6-9) at its left, a spare between them, so the ground split runs under the spare (pin 5,
# gen_pcb.py) and neither side's lines cross it at the front.
CONNECTOR = {
    "1": "BOOTH_BUTTON_PRES",  # shorted to pin 3 in the button's plug
    "2": "BOOTH_BUTTON",  # the button's loop
    "3": "GND",  # the button's return
    "4": "BOOTH_LEVER_PRES",  # joined to pin 8's wire at the lever's sensor
    "5": None,  # spare: the split runs under it
    "6": "BOOTH_5V",  # the lever sensor's supply
    "7": "BOOTH_5V_SENSE",  # joined to pin 6's wire at the lever's sensor
    "8": "AGND",  # the lever's return
    "9": "LEVER_POS",  # its position, 10 to 90 % of its supply
    "MP": None,  # the header's solder tabs, on no net: one stands over each ground
}
# Each presence pin: connector net -> MCU net (pinmap.toml's GPIO19 and 20).
PRESENCE = {"BOOTH_LEVER_PRES": "LEVER_PRESENT_N", "BOOTH_BUTTON_PRES": "BUTTON_PRESENT_N"}
PULLUP = "10k"
SERIES = "10k"
RILIM = "210k"  # SLVS841G p.7: IOS 110 / 130 / 150 mA (min / typ / max) at RILIM = 210 kOhm

# The button's loop. The two resistors at the switch are the harness's, not on this board.
BUTTON_PULLUP = "2.2k"
BUTTON_SERIES, BUTTON_ACROSS = "732", "5.9k"  # at the switch: in series with it, and across its contact
BUTTON_STRING = ("1.24k", "3.74k", "3.74k", "1.24k")  # +3V3 to GND: 7/8, 1/2, 1/8
# The lever's supply: TPS7A49, VOUT = 1.194 V x (1 + R1/R2) (SBVS121E Equation 2): 4.97 V
LEVER_FEED = "390"
LEVER_R1, LEVER_R2 = "31.6k", "10k"
LEVER_PULLDOWN = "6.8k"  # the position's load, so a broken wire falls out of its window (sheet "analog")
LEVER_STRING = ("1.4k", "8.66k", "8.66k", "1.4k")  # the sensed supply to AGND: 93 %, 50 %, 7 %
SUPPLY_STRING = ("4.53k", "1k", "4.42k")  # +5V_A to AGND: the sensed supply's half, at most and at least
VIN_STRING = ("10k", "4.64k")  # the regulator's input, to a Schottky onto the sensed supply's half
FAULT_HOLD = "2.2n"
P1 = {"Tolerance": "1%"}


def current_limited_switch(s: Sheet, out: str, fault: str) -> None:
    """A TPS2553 from +5V0, on while +3V3 is, its limit at 130 mA, FAULT pulled up to +3V3 (sheet
    "ambient"; the lever's went with this sheet's own supply)."""
    s.part("wl-xmultitap", "TPS2553", "TPS2553", {"1": "+5V0", "3": "+3V3", "5": f"{out}_ILIM", "6": out,
                                              "4": fault, "2": "GND"},
           "Package_TO_SOT_SMD:SOT-23-6", "U", {"MPN": "TPS2553DBVR"})
    s.r(RILIM, f"{out}_ILIM", "GND", props={"Tolerance": "1%"})
    s.c("100n", "+5V0", "GND", C0603)  # "a 0.1uF or greater ceramic capacitor from IN to GND" (p.4)
    s.c("1u", out, "GND", C0805)
    s.r("10k", "+3V3", fault)


def _string(s: Sheet, values: tuple[str, ...], nets: tuple[str, ...]) -> None:
    for v, a, b in zip(values, nets, nets[1:]):
        s.r(v, a, b, props=P1)


def _clamp(s: Sheet, net: str, low: str, high: str) -> None:
    s.part("Diode", "BAT54S", "BAT54S", {"1": low, "2": high, "3": net}, SOT23, "D", {"MPN": "BAT54S-7-F"})


def _quad(s: Sheet, supply: str, ground: str, units: tuple[tuple[str, str, str], ...]) -> None:
    """A TLV9024: units (+ input, - input, output), an output low while + is below -."""
    pins = ((5, 4, 2), (7, 6, 1), (9, 8, 14), (11, 10, 13))  # IN+, IN-, OUT of comparators 1 to 4
    nets: dict[str, str | None] = {"3": supply, "12": ground}
    for (p, m, o), (np_, nm, no) in zip(pins, units):
        nets.update({str(p): np_, str(m): nm, str(o): no})
    s.part("wl-xmultitap", "TLV9024", "TLV9024", nets, "Package_SO:TSSOP-14_4.4x5mm_P0.65mm", "U",
           {"MPN": "TLV9024PWR"})
    s.c("100n", supply, ground, C0603)


def _fault_line(s: Sheet, net: str) -> None:
    s.r("10k", "+3V3", net)
    s.c(FAULT_HOLD, net, "GND", C0603)


def build(s: Sheet) -> None:
    s.part("Connector_Generic_MountingPin", "Conn_01x09_MountingPin", "booth", dict(CONNECTOR),
           "Connector_JST:JST_GH_BM09B-GHS-TBT_1x09-1MP_P1.25mm_Vertical", "J",
           # The Note is out of date (two sockets since 2026-12-23, parts.md); it changes at the next re-route (XH-119).
           {"MPN": "BM09B-GHS-TBT",
            "Note": "a harness to the face's Switchcraft EN3P9F26X (EN3 bulletin 602), pin n to pin n",
            "Function": "booth: lever and button"})
    # ESD at the connector: the digital pins' to GND, the lever's to AGND.
    for a, b, g in (("BOOTH_BUTTON_PRES", "BOOTH_BUTTON", "GND"), ("BOOTH_LEVER_PRES", None, "GND"),
                    ("BOOTH_5V", "BOOTH_5V_SENSE", "AGND"), ("LEVER_POS", None, "AGND")):
        s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": a, "2": b, "3": g}, SOT23, "D",
               {"MPN": "ESD2CAN24DBZRQ1"})
    s.newline()

    # The button's loop and the digital side's comparators.
    s.r(BUTTON_PULLUP, "+3V3", "BOOTH_BUTTON", R1206, P1)
    s.r(SERIES, "BOOTH_BUTTON", "BUTTON_LEVEL")
    _clamp(s, "BUTTON_LEVEL", "GND", "+3V3")
    for pin_net, mcu_net in PRESENCE.items():
        s.r(PULLUP, "+3V3", pin_net)
        s.r(SERIES, pin_net, mcu_net)
        _clamp(s, mcu_net, "GND", "+3V3")
    _string(s, BUTTON_STRING, ("+3V3", "BUTTON_V78", "BUTTON_V12", "BUTTON_V18", "GND"))
    _quad(s, "+3V3", "GND", (("BUTTON_LEVEL", "BUTTON_V12", "BUTTON_N"),  # above a half: pressed
                             ("BUTTON_V78", "BUTTON_LEVEL", "BUTTON_FAULT_N"),  # above 7/8: open
                             ("BUTTON_LEVEL", "BUTTON_V18", "BUTTON_FAULT_N"),  # below 1/8: shorted
                             ("BUTTON_V18", "LEVER_PRESENT_N", "BOOTH_FAULT_N")))  # the lever's ground, lifted
    s.r("10k", "+3V3", "BUTTON_N")
    for net in ("BUTTON_FAULT_N", "BOOTH_FAULT_N"):
        _fault_line(s, net)
    s.newline()

    # The lever's supply, on AGND, in the ADC's own ground (closes XH-060 with the ratiometric window).
    s.r(LEVER_FEED, "+12V_A", "BOOTH_VIN", R2010, P1)
    s.part("wl-xmultitap", "TPS7A4901", "TPS7A4901",
           {"8": "BOOTH_VIN", "5": "BOOTH_VIN", "6": "BOOTH_NR", "3": None, "7": None, "1": "BOOTH_5V",
            "2": "BOOTH_FB", "4": "AGND", "9": "AGND"}, LDO_FP, "U", {"MPN": "TPS7A4901DGNR"})
    s.flag("BOOTH_VIN")
    s.c("10u 25V", "BOOTH_VIN", "AGND", C1206)
    s.c("10u 25V", "BOOTH_5V", "AGND", C1206)
    s.c("10n", "BOOTH_NR", "AGND")
    s.r(LEVER_R1, "BOOTH_5V", "BOOTH_FB", props=P1)
    s.r(LEVER_R2, "BOOTH_FB", "AGND", props=P1)
    s.c("10n", "BOOTH_5V", "BOOTH_FB")
    # a cable held above the regulator's input: past its body diode, to BOOTH_VIN
    s.part("Device", "D_Schottky", "MBR0520L", {"1": "BOOTH_VIN", "2": "BOOTH_5V"},
           "Diode_SMD:D_SOD-123", "D", {"MPN": "MBR0520LT1G"})
    s.newline()
    # The lever's windows, on the analog side.
    s.r(SERIES, "LEVER_POS", "LEVER_LEVEL")
    _clamp(s, "LEVER_LEVEL", "AGND", "+5V_A")
    # its first resistor a 1206: -15 V held on the sense wire puts 0.15 W in it (ARITH)
    s.r(LEVER_STRING[0], "BOOTH_5V_SENSE", "LEVER_V93", R1206, P1)
    _string(s, LEVER_STRING[1:], ("LEVER_V93", "LEVER_V50", "LEVER_V07", "AGND"))
    _clamp(s, "LEVER_V93", "AGND", "+5V_A")
    _string(s, SUPPLY_STRING, ("+5V_A", "SUPPLY_VMAX", "SUPPLY_VMIN", "AGND"))
    _string(s, VIN_STRING, ("BOOTH_VIN", "BOOTH_VIN_LOW", "AGND"))
    _clamp(s, "LEVER_V50", "AGND", "BOOTH_VIN_LOW")  # its upper diode pulls LEVER_V50 down with BOOTH_VIN
    _quad(s, "+5V_A", "AGND", (("LEVER_V93", "LEVER_LEVEL", "BOOTH_FAULT_N"),
                               ("LEVER_LEVEL", "LEVER_V07", "BOOTH_FAULT_N"),
                               ("LEVER_V50", "SUPPLY_VMIN", "BOOTH_FAULT_N"),
                               ("SUPPLY_VMAX", "LEVER_V50", "BOOTH_FAULT_N")))
    s.note("Fault lines: low = not measured (design section 5.6). BUTTON_FAULT_N: the button.",
           "BOOTH_FAULT_N: the lever, position or supply, channel 8 reason 2. Each stays low about 20 us after its fault.")
    test_point(s, "BOOTH_5V")  # a bring-up test point (Task 15e, review M-7)
    test_point(s, "BUTTON_LEVEL")  # for bring-up step A6: the button's level against its three thresholds
