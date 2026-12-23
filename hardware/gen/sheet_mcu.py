"""Sheet "mcu": the RP2354A (2 MB flash inside), its core regulator, crystal, SWD, BOOTSEL, the
covered USB-C port (data only; its VBUS is sensed, never used as power) and the I2C pull-ups.

The external parts follow Raspberry Pi's "Hardware design with RP2350" (built 20/08/2026): the
core regulator's 3.3 uH inductor, 4.7 uF capacitors and 33 ohm VREG_AVDD filter (section 2.1), the
crystal's 15 pF loads and 1 kOhm on XOUT (section 4), 27 ohm in each USB line (section 5.1), and
the BOOTSEL button through 1 kOhm on QSPI_SS, kept on an RP2354 (section 3.1). The pin map is
hardware/hub/pinmap.toml; tests/test_schematic.py holds the two together.

The watchdog that resets a hung hub (design section 8) is the RP2354A's own, started by firmware.
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import test_point

TITLE = "mcu"
FILE = "mcu.kicad_sch"

C0402 = "Capacitor_SMD:C_0402_1005Metric"
C0402_WIDE = "wl-xmultitap:C_0402_1005Metric_RPiWide"
C0603 = "Capacitor_SMD:C_0603_1608Metric"
R0402 = "Resistor_SMD:R_0402_1005Metric"
CLOCK_R = "33"

# GPIO -> net. Everything else on the MCU is in FIXED below; GPIO16 is spare.
# GPIO17-21 are the booth's inputs and their fault lines (sheet "booth"), all inside the word the ADC's
# state machine samples at each conversion (GPIO7-21, firmware/pio/adc.pio); GPIO22 is the ambient cable's; GPIO28-29, ADC2-3, read the mics' phantom currents (sheet "mics").
GPIO = {
    0: "I2C_SDA", 1: "I2C_SCL", 2: "TICK_RX", 3: "CONVST", 4: "LINK_TX", 5: "ADC_CS", 6: "ADC_SCLK",
    7: "ADC_DOUTA", 8: "ADC_DOUTB", 9: "ADC_BUSY", 10: "ADC_RESET", 11: "ADC_FRSTDATA",
    12: "EXP_MISO", 13: "EXP_CS", 14: "EXP_SCLK", 15: "EXP_MOSI", 17: "BUTTON_FAULT_N",
    18: "BUTTON_N", 19: "LEVER_PRESENT_N", 20: "BUTTON_PRESENT_N", 21: "BOOTH_FAULT_N", 22: "AMB_FAULT_N",
    23: "USB_PRESENT", 24: "STATUS_LED", 25: "EXP_CONVST",
    26: "BAY_A_SENSE", 27: "BAY_B_SENSE", 28: "MIC1_PH_I", 29: "MIC2_PH_I",
}
# RP2354A pin number (RP2350 datasheet, QFN-60 pinout, printed p.15) -> GPIO number.
GPIO_PIN = {0: 2, 1: 3, 2: 4, 3: 5, 4: 7, 5: 8, 6: 9, 7: 10, 8: 12, 9: 13, 10: 14, 11: 15, 12: 16,
            13: 17, 14: 18, 15: 19, 16: 27, 17: 28, 18: 29, 19: 31, 20: 32, 21: 33, 22: 34, 23: 35,
            24: 36, 25: 37, 26: 40, 27: 41, 28: 42, 29: 43}
FIXED = {
    "+3V3": [1, 11, 20, 30, 38, 45, 44, 49, 53, 54],
    "+1V1": [6, 23, 39, 50],
    "GND": [47, 61],
    "MCU_XIN": [21], "MCU_XOUT": [22], "SWCLK": [24], "SWDIO": [25], "MCU_RUN": [26],
    "MCU_VREG_AVDD": [46], "MCU_VREG_LX": [48], "MCU_USB_DM": [51], "MCU_USB_DP": [52],
    "MCU_QSPI_SS": [60],
}
QSPI_UNUSED = [55, 56, 57, 58, 59]  # the in-package flash's lines; nothing outside


def mcu_nets() -> dict[str, str | None]:
    nets: dict[str, str | None] = {}
    for g, pin in GPIO_PIN.items():
        nets[str(pin)] = GPIO.get(g)
    for net, pins in FIXED.items():
        for p in pins:
            nets[str(p)] = net
    for p in QSPI_UNUSED:
        nets[str(p)] = None
    return nets


def build(s: Sheet) -> None:
    s.part("MCU_RaspberryPi", "RP2354A", "RP2354A", mcu_nets(),
           "wl-xmultitap:QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm_RP2350Vias", "U", {"MPN": "RP2354A"})
    # Supplies: a 100 nF at each IOVDD, QSPI_IOVDD, USB_OTP_VDD and ADC_AVDD; the regulator's 4.7 uF x3.
    for _ in range(10):
        s.c("100n", "+3V3", "GND", C0402)
    for _ in range(3):
        s.c("100n", "+1V1", "GND", C0402)
    # CIN, COUT and the inductor on Raspberry Pi's own lands (hub_lib.RPI_CAP_PAD, review 2's N-2 and
    # N-21), the inductor's pin 1 (its polarity dot) at +1V1 as their minimal design R4 has it.
    s.c("4.7u", "+3V3", "GND", C0402_WIDE)  # VREG_VIN (CIN)
    s.c("4.7u", "+1V1", "GND", C0402_WIDE)  # VREG output (COUT)
    s.l("3.3u", "+1V1", "MCU_VREG_LX", "wl-xmultitap:L_Abracon_AOTA-B201610",
        {"MPN": "AOTA-B201610S3R3-101-T",
         "Note": "pin 1, the polarity dot, at +1V1: RP2350A minimal design R4"})
    s.r("33", "+3V3", "MCU_VREG_AVDD", "Resistor_SMD:R_0402_1005Metric")
    s.c("4.7u", "MCU_VREG_AVDD", "GND", C0402)
    s.flag("MCU_VREG_AVDD")
    s.flag("+1V1")
    s.newline()

    # Crystal, ABM8-272-T3 12 MHz (design section 7's candidate; its sum is in parts.md).
    s.part("Device", "Crystal_GND24", "ABM8-272-T3 12MHz",
           {"1": "MCU_XIN", "3": "MCU_XTAL", "2": "GND", "4": "GND"},
           "Crystal:Crystal_SMD_3225-4Pin_3.2x2.5mm", "Y", {"MPN": "ABM8-272-T3"})
    s.r("1k", "MCU_XOUT", "MCU_XTAL", "Resistor_SMD:R_0402_1005Metric")
    s.c("15p", "MCU_XIN", "GND", C0402)
    s.c("15p", "MCU_XTAL", "GND", C0402)
    # RUN: pulled up (the chip's own is about 50 kOhm, Pico 2 datasheet section 2); reset from SWD.
    s.r("10k", "+3V3", "MCU_RUN")
    s.c("100n", "MCU_RUN", "GND")
    # BOOTSEL: QSPI_SS to GND through 1 kOhm when pressed.
    s.r("1k", "MCU_QSPI_SS", "MCU_BOOT")
    s.part("Switch", "SW_Push", "BOOTSEL", {"1": "MCU_BOOT", "2": "GND"},
           "Button_Switch_SMD:SW_Push_1P1T_NO_CK_KMR2", "SW", {"MPN": "KMR211NG LFS"})
    # SWD, Raspberry Pi's 3-pin debug connector (JST SH): 1 SWCLK, 2 GND, 3 SWDIO (UNVERIFIED, XH-028).
    s.part("Connector_Generic", "Conn_01x03", "SWD", {"1": "SWCLK", "2": "GND", "3": "SWDIO"},
           "Connector_JST:JST_SH_SM03B-SRSS-TB_1x03-1MP_P1.00mm_Horizontal", "J", {"MPN": "SM03B-SRSS-TB"})
    s.newline()

    # USB-C, service only, behind a cover (design section 10). A sink: 5.1 kOhm on each CC.
    s.part("Connector", "USB_C_Receptacle_USB2.0_16P", "USB-C",
           {"A1": "GND", "A12": "GND", "B1": "GND", "B12": "GND", "A4": "USB_VBUS", "A9": "USB_VBUS",
            "B4": "USB_VBUS", "B9": "USB_VBUS", "A5": "USB_CC1", "B5": "USB_CC2", "A6": "USB_DP",
            "B6": "USB_DP", "A7": "USB_DM", "B7": "USB_DM", "A8": None, "B8": None, "SH": "CASE"},
           "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal", "J",
           {"MPN": "USB4105-GF-A"})
    s.r("5.1k", "USB_CC1", "GND")
    s.r("5.1k", "USB_CC2", "GND")
    s.part("Power_Protection", "USBLC6-2SC6", "USBLC6-2SC6",
           {"1": "USB_DP", "6": "USB_DP", "3": "USB_DM", "4": "USB_DM", "5": "USB_VBUS", "2": "GND"},
           "Package_TO_SOT_SMD:SOT-23-6", "U", {"MPN": "USBLC6-2SC6"})
    s.r("27", "MCU_USB_DP", "USB_DP", "Resistor_SMD:R_0402_1005Metric")
    s.r("27", "MCU_USB_DM", "USB_DM", "Resistor_SMD:R_0402_1005Metric")
    # USB present: 5 V x 33k / 55k = 3.0 V on GPIO23 (5 V tolerant), reported in sub-slot 8.
    s.r("22k", "USB_VBUS", "USB_PRESENT")
    s.r("33k", "USB_PRESENT", "GND")
    # I2C0: the threshold DAC (sheet "edges") and the ambient sensor's cable (sheet "ambient").
    s.r("4.7k", "+3V3", "I2C_SDA")
    s.r("4.7k", "+3V3", "I2C_SCL")
    # The ESD part's VBUS pin bypassed at the part (Task 15d, XH-050): "CBUS = 100nF" beside its pin 5
    # in ST's layout figure (DS4260 Rev 7, p.11, Figure 17, read 2026-12-20).
    s.c("100n", "USB_VBUS", "GND")
    s.note("USB VBUS powers nothing: programming over USB needs a pack seated.",
           "Watchdog: the RP2354A's own (design section 8), started by firmware; no external part.")
    # XH-061: 33 ohm in the ADC's two clock lines, at their pins: the driver's own resistance and this make up
    # most of a 0.15 mm track's impedance, so the edge does not ring at the ADC (parts.md, "Readout").
    s.r(CLOCK_R, "CONVST", "ADC_CONVST", R0402)
    s.r(CLOCK_R, "ADC_SCLK", "ADC_SCLK_A", R0402)
    test_point(s, "+1V1")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    test_point(s, "MCU_RUN")  # review 4, m-4: shorted to GND, it restarts the hub without pulling both packs
