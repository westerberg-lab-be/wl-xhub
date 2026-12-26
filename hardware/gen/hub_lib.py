"""This repository's own KiCad symbols and footprints, written from pin tables read in the makers'
data sheets (each table below names its document and page; docs/hardware/parts.md quotes them, and
tests/test_schematic.py holds the symbols, the footprints and parts.md to one another).

A part gets a symbol here when KiCad 10.0.5's library has none, or has one whose pin names, pin
numbers or footprint do not match the data sheet as read:

- ADS8588S, TPS7A4901, TPS7A3001, TLV3502, HFBR-1414TZ, HFBR-2412TZ: no symbol in the library;
- TPS65131: the library's derives from TPS65130RGE, and its description holds a parenthesis the
  copied kicad_sch.py's flattener cannot read past (it counts parentheses inside quotes);
- AFBR-1624Z, AFBR-2624Z: the library's (Fiber_Optic) names the housing pins "HP" and has no
  footprint; these carry the data sheet's names and KiCad's AFBR-16xxZ footprint;
- IRLML0030: the library's derives from Q_NMOS_GSD in a way the copied kicad_sch.py cannot flatten,
  and Device:Q_NMOS numbers its pins "D", "G", "S", which match no SOT-23 pad.
- (Task 13) OPA2197, INA181, THAT 1512: the library's name their pins "+", "-", "~" or "", or type
  the 1512's Ref pin, an input, as an output; these carry the data sheets' names and types. One
  OPA2197 symbol holds both amplifiers, as TLV3502's does;
- (Task 13) TPS2553, ESD2CAN24, OPT4001, and TLV9024: no symbol in the library.

The HFBR parts' threaded-ST footprint is written here too (KiCad has none): AV02-0176EN p.10. So is
the OPT4001's DTS0008A land pattern (SBOS993A p.49): KiCad's SOT-583-8 puts its pad rows 1.48 mm
apart, the data sheet's example 1.72 mm.

    python3 hardware/gen/hub_lib.py        # writes hardware/lib/wl-xmultitap.kicad_sym and .pretty/
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from hub_common import footprint_dir

LIB = "wl-xmultitap"
LIBDIR = Path(__file__).resolve().parent.parent / "lib"
GRID = 2.54


@dataclass(frozen=True)
class P:
    """One pin: its number on the package, the data sheet's name, and KiCad's electrical type."""

    number: str
    name: str
    etype: str


@dataclass(frozen=True)
class Part:
    name: str
    ref: str
    footprint: str
    description: str
    source: str  # the data sheet, revision and page the pin table was read from
    left: tuple  # pins down the left side, top first; None leaves a gap
    right: tuple

    def pins(self) -> list[P]:
        return [p for p in self.left + self.right if p is not None]


def _n(num: str, name: str, etype: str) -> P:
    # KiCad turns a space in a pin name into "_" when it loads a symbol; the names here carry the "_"
    # themselves, so the symbol reads back as written (parts.md keeps the data sheets' spaces).
    assert " " not in name, name
    return P(num, name, etype)


PI, PO, IN, OUT, BI, TRI, PAS, NC, OC = (
    "power_in", "power_out", "input", "output", "bidirectional", "tri_state", "passive", "no_connect",
    "open_collector",
)

# --- TI ADS8588S, SBAS642A (December 2016, revised April 2017), LQFP-64 (PM), pin functions pp.5-6.
ADS8588S = Part(
    "ADS8588S", "U", "Package_QFP:LQFP-64_10x10mm_P0.5mm",
    "8-channel 16-bit simultaneous-sampling SAR ADC, +-5 V / +-10 V inputs, LQFP-64",
    "TI SBAS642A pp.5-6",
    left=(
        _n("49", "AIN_1P", PAS), _n("50", "AIN_1GND", PAS), _n("51", "AIN_2P", PAS), _n("52", "AIN_2GND", PAS),
        _n("53", "AIN_3P", PAS), _n("54", "AIN_3GND", PAS), _n("55", "AIN_4P", PAS), _n("56", "AIN_4GND", PAS),
        _n("57", "AIN_5P", PAS), _n("58", "AIN_5GND", PAS), _n("59", "AIN_6P", PAS), _n("60", "AIN_6GND", PAS),
        _n("61", "AIN_7P", PAS), _n("62", "AIN_7GND", PAS), _n("63", "AIN_8P", PAS), _n("64", "AIN_8GND", PAS),
        None,
        _n("42", "REFIN/REFOUT", PAS), _n("44", "REFCAPA", PAS), _n("45", "REFCAPB", PAS),
        _n("43", "REFGND", PAS), _n("46", "REFGND", PAS), _n("36", "REGCAP1", PAS), _n("39", "REGCAP2", PAS),
        None,
        _n("1", "AVDD", PI), _n("37", "AVDD", PI), _n("38", "AVDD", PI), _n("48", "AVDD", PI),
        _n("2", "AGND", PI), _n("26", "AGND", PI), _n("35", "AGND", PI), _n("40", "AGND", PI),
        _n("41", "AGND", PI), _n("47", "AGND", PI),
    ),
    right=(
        _n("9", "CONVSTA", IN), _n("10", "CONVSTB", IN), _n("11", "RESET", IN), _n("13", "CS", IN),
        _n("12", "RD/SCLK", IN), _n("14", "BUSY", OUT), _n("15", "FRSTDATA", OUT),
        _n("24", "DB7/DOUTA", TRI), _n("25", "DB8/DOUTB", TRI),
        None,
        _n("3", "OS0", IN), _n("4", "OS1", IN), _n("5", "OS2", IN), _n("6", "PAR/SER/BYTE_SEL", IN),
        _n("7", "STBY", IN), _n("8", "RANGE", IN), _n("34", "REFSEL", IN),
        _n("32", "DB14/HBEN", BI), _n("33", "DB15/BYTE_SEL", BI),
        None,
        _n("16", "DB0", TRI), _n("17", "DB1", TRI), _n("18", "DB2", TRI), _n("19", "DB3", TRI),
        _n("20", "DB4", TRI), _n("21", "DB5", TRI), _n("22", "DB6", TRI),
        _n("27", "DB9", TRI), _n("28", "DB10", TRI), _n("29", "DB11", TRI), _n("30", "DB12", TRI),
        _n("31", "DB13", TRI),
        None,
        _n("23", "DVDD", PI),
    ),
)

# --- TI TPS7A4901 and TPS7A3001, DGN (HVSSOP-8 PowerPAD): SBVS121E p.4 and SBVS125D p.4. Pin 9 is
# the PowerPAD (the package drawing's "EXPOSED THERMAL PAD", 1.57 x 1.89 mm), tied to GND.
def _ldo(name: str, desc: str, source: str, out_type: str) -> Part:
    return Part(
        name, "U", "Package_SO:HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm", desc, source,
        left=(_n("8", "IN", PI), _n("5", "EN", IN), _n("6", "NR/SS", PAS), _n("3", "NC", NC), _n("7", "DNC", NC)),
        right=(_n("1", "OUT", out_type), _n("2", "FB", PAS), _n("4", "GND", PI), _n("9", "PAD", PAS)),
    )


TPS7A4901 = _ldo("TPS7A4901", "Positive low-noise LDO, 3-36 V in, 150 mA, adjustable, HVSSOP-8",
                 "TI SBVS121E p.4", PO)
TPS7A3001 = _ldo("TPS7A3001", "Negative low-noise LDO, -3 to -36 V in, 200 mA, adjustable, HVSSOP-8",
                 "TI SBVS125D p.4", PO)

# --- TI TPS65131, SLVS493E (March 2004, revised April 2022), RGE (VQFN-24), Table 5-1 p.3. Pin 25 is
# the exposed thermal pad, joined to the PGND plane (layout guidelines, p.26).
TPS65131 = Part(
    "TPS65131", "U", "wl-xmultitap:VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm_PasteOffVias",
    "Boost and inverting converter pair, 2.7-5.5 V in, VPOS to 15 V, VNEG to -15 V, VQFN-24",
    "TI SLVS493E p.3",
    left=(_n("4", "VIN", PI), _n("5", "INN", PI), _n("6", "INN", PI), _n("8", "ENP", IN), _n("10", "ENN", IN),
          _n("9", "PSP", IN), _n("11", "PSN", IN), _n("7", "BSW", OUT), None, _n("17", "VREF", PO),
          _n("21", "CP", PAS), _n("18", "CN", PAS), None, _n("19", "AGND", PI), _n("2", "PGND", PI),
          _n("3", "PGND", PI), _n("25", "PAD", PAS)),
    right=(_n("1", "INP", PAS), _n("24", "INP", PAS), _n("23", "VPOS", PAS), _n("22", "FBP", PAS), None,
           _n("13", "OUTN", PAS), _n("14", "OUTN", PAS), _n("15", "VNEG", PAS), _n("16", "FBN", PAS), None,
           _n("12", "NC", NC), _n("20", "NC", NC)),
)

# --- TI TLV3502, SBOS321E, DCN (SOT-23-8), "TLV3502: DCN and D Packages" p.3. One unit: both halves.
TLV3502 = Part(
    "TLV3502", "U", "Package_TO_SOT_SMD:SOT-23-8", "Dual 4.5 ns rail-to-rail push-pull comparator, SOT-23-8",
    "TI SBOS321E p.3",
    left=(_n("1", "+IN_A", IN), _n("2", "-IN_A", IN), None, _n("3", "+IN_B", IN), _n("4", "-IN_B", IN)),
    right=(_n("8", "V+", PI), _n("7", "OUT_A", OUT), None, _n("6", "OUT_B", OUT), _n("5", "V-", PI)),
)

# --- TI TLV9024, SNOSDA3H (June 2020, revised November 2025), PW (TSSOP-14), Table 4-3 and Figure 4-5 p.5.
# One unit: all four comparators. Open-drain outputs.
TLV9024 = Part(
    "TLV9024", "U", "Package_SO:TSSOP-14_4.4x5mm_P0.65mm",
    "Quad rail-to-rail comparator, open drain, 100 ns, fault-tolerant inputs, TSSOP-14", "TI SNOSDA3H p.5",
    left=(_n("5", "IN1+", IN), _n("4", "IN1-", IN), None, _n("7", "IN2+", IN), _n("6", "IN2-", IN), None,
          _n("9", "IN3+", IN), _n("8", "IN3-", IN), None, _n("11", "IN4+", IN), _n("10", "IN4-", IN)),
    right=(_n("3", "V+", PI), _n("2", "OUT1", OC), None, _n("1", "OUT2", OC), None, None,
           _n("14", "OUT3", OC), None, None, _n("13", "OUT4", OC), _n("12", "V-", PI)),
)

# --- Broadcom AFBR-1624Z / AFBR-2624Z, AV02-4369EN (February 4, 2014) p.6, "Pin Description".
AFBR_1624Z = Part(
    "AFBR-1624Z", "U", "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal",
    "Versatile Link transmitter, DC-50 MBd, 650 nm, logic 1 = light on", "Broadcom AV02-4369EN p.6",
    left=(_n("4", "Data_In", IN), None, _n("1", "VCCT", PI), _n("3", "VEET", PI)),
    right=(_n("5", "Housing_Pin", PAS), _n("8", "Housing_Pin", PAS), None, _n("2", "No_Pin", NC)),
)
AFBR_2624Z = Part(
    "AFBR-2624Z", "U", "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal",
    "Versatile Link receiver, DC-50 MBd, output low with no light", "Broadcom AV02-4369EN p.6",
    left=(_n("3", "VCCR", PI), _n("2", "VEER", PI), None, _n("4", "Pin", PAS)),
    right=(_n("1", "Data_Out", OUT), None, _n("5", "Housing_Pin", PAS), _n("8", "Housing_Pin", PAS)),
)

# --- Broadcom HFBR-1414TZ / HFBR-2412TZ, AV02-0176EN: transmitter pins p.19, receiver pins p.25.
# Pins 1, 4, 5 and 8 are electrically connected to one another (both pages' notes).
HFBR_1414TZ = Part(
    "HFBR-1414TZ", "U", f"{LIB}:HFBR_ST",
    "820 nm fiber transmitter, threaded ST port", "Broadcom AV02-0176EN p.19",
    left=(_n("2", "ANODE", PAS), _n("6", "ANODE", PAS), _n("7", "ANODE", PAS), None, _n("3", "CATHODE", PAS)),
    right=(_n("1", "NC", NC), _n("4", "NC", NC), _n("5", "NC", NC), _n("8", "NC", NC)),
)
HFBR_2412TZ = Part(
    "HFBR-2412TZ", "U", f"{LIB}:HFBR_ST",
    "5 MBd fiber receiver, open-collector output (low when lit), threaded ST port", "Broadcom AV02-0176EN p.25",
    left=(_n("2", "VCC", PI), None, _n("3", "COMMON", PI), _n("7", "COMMON", PI)),
    right=(_n("6", "DATA", OC), None, _n("1", "NC", NC), _n("4", "NC", NC), _n("5", "NC", NC), _n("8", "NC", NC)),
)

# --- Infineon IRLML0030TRPbF, PD-96278B (02/29/12) p.1: G 1, S 2, D 3 (Micro3, SOT-23).
IRLML0030 = Part(
    "IRLML0030", "Q", "Package_TO_SOT_SMD:SOT-23", "N-channel MOSFET 30 V 5.3 A, VGS +-20 V, SOT-23",
    "Infineon PD-96278B p.1",
    left=(_n("1", "G", IN),),
    right=(_n("3", "D", PAS), _n("2", "S", PAS)),
)

# --- TI OPA2197, SBOS737C (January 2016, revised March 2018), D (SOIC-8), "Pin Functions: OPA2197 and
# OPA4197" p.4. One unit: both amplifiers and the supplies.
OPA2197 = Part(
    "OPA2197", "U", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "Dual 36 V precision rail-to-rail op amp, 10 MHz, SOIC-8", "TI SBOS737C p.4",
    left=(_n("3", "+IN_A", IN), _n("2", "-IN_A", IN), None, _n("5", "+IN_B", IN), _n("6", "-IN_B", IN)),
    right=(_n("8", "V+", PI), _n("1", "OUT_A", OUT), None, _n("7", "OUT_B", OUT), _n("4", "V-", PI)),
)

# --- THAT Corporation THAT 1512, document 600031 Rev 09, SO8, Table 1 "Pin Assignments" p.1. Ref is
# the output's reference input ("normally connected to analog ground", p.7).
THAT1512 = Part(
    "THAT1512", "U", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "Low-noise differential audio preamplifier, gain 0.5 + 5 kOhm/RG, SO-8", "THAT 600031 Rev 09 p.1",
    left=(_n("3", "+In", IN), _n("2", "-In", IN), None, _n("1", "RG1", PAS), _n("8", "RG2", PAS)),
    right=(_n("7", "V+", PI), _n("6", "Out", OUT), _n("5", "Ref", IN), None, _n("4", "V-", PI)),
)

# --- TI INA181, SBOS793H (April 2017, revised November 2023), DBV (SOT-23-6), Table 5-1 p.4.
INA181 = Part(
    "INA181", "U", "Package_TO_SOT_SMD:SOT-23-6",
    "Current-sense amplifier, -0.2 to 26 V common mode, fixed gain (A1: 20 V/V), SOT-23-6", "TI SBOS793H p.4",
    left=(_n("3", "IN+", IN), _n("4", "IN-", IN), None, _n("5", "REF", IN)),
    right=(_n("6", "VS", PI), _n("1", "OUT", OUT), None, _n("2", "GND", PI)),
)

# --- TI TPS2553, SLVS841G (November 2008, revised October 2026), DBV (SOT-23-6), Table 5-1 p.4.
# EN active high (TPS2553); FAULT open-drain, low during overcurrent, overtemperature or reverse voltage.
TPS2553 = Part(
    "TPS2553", "U", "Package_TO_SOT_SMD:SOT-23-6",
    "Current-limited power switch, limit set by RILIM (75 mA to 1.7 A), FAULT output, SOT-23-6",
    "TI SLVS841G p.4",
    left=(_n("1", "IN", PI), _n("3", "EN", IN), _n("5", "ILIM", PAS)),
    right=(_n("6", "OUT", PO), _n("4", "FAULT", OC), _n("2", "GND", PI)),
)

# --- TI ESD2CAN24-Q1, SLVSFW5D (April 2022, revised March 2026), DBZ (SOT-23), Table 4-1 p.3.
ESD2CAN24 = Part(
    "ESD2CAN24", "D", "Package_TO_SOT_SMD:SOT-23",
    "Two-channel bidirectional ESD diode, 24 V working, 3 pF, SOT-23", "TI SLVSFW5D p.3",
    left=(_n("1", "IO", PAS), _n("2", "IO", PAS)),
    right=(_n("3", "GND", PAS),),
)

# --- TI OPT4001, SBOS993A (December 2021, revised December 2022), DTS (SOT-5X3, 8 pins), Table 6-2 p.4.
OPT4001 = Part(
    "OPT4001", "U", f"{LIB}:DTS0008A",
    "Ambient light sensor, photopic, I2C, 437.5 ulux to 117 klux (SOT-5X3)", "TI SBOS993A p.4",
    left=(_n("1", "VDD", PI), _n("2", "ADDR", IN), _n("3", "NC", NC), _n("4", "GND", PI)),
    right=(_n("8", "SDA", BI), _n("5", "SCL", IN), _n("7", "INT", BI), _n("6", "NC", NC)),
)

# --- TI TLA2024, SBAS846 (November 2017), RUG (X2QFN-10), "Pin Functions" p.3.
TLA2024 = Part(
    "TLA2024", "U", f"{LIB}:RUG0010A",
    "12-bit delta-sigma converter, 4 inputs, I2C, own reference and gain (X2QFN-10)", "TI SBAS846 p.3",
    left=(_n("8", "VDD", PI), _n("4", "AIN0", IN), _n("5", "AIN1", IN), _n("6", "AIN2", IN), _n("7", "AIN3", IN),
          _n("3", "GND", PI)),
    right=(_n("9", "SDA", BI), _n("10", "SCL", IN), None, _n("1", "ADDR", IN), None, _n("2", "NC", NC)),
)

# --- TI HDC3120, SNAS758A (February 2025, revised June 2025), DEF (WSON-8), "Pin Functions" p.5.
HDC3120 = Part(
    "HDC3120", "U", f"{LIB}:DEF0008A",
    "Humidity and temperature sensor, two outputs that are shares of its supply (WSON-8)", "TI SNAS758A p.5",
    left=(_n("5", "VDD", PI), _n("6", "RESET_EN", IN), _n("7", "HEAT_EN", IN), _n("2", "GND", PI), _n("3", "GND", PI)),
    right=(_n("1", "RH", OUT), _n("4", "TEMP", OUT), None, _n("8", "GND", PI), _n("9", "EP", PAS)),
)

PARTS = (ADS8588S, TPS65131, TPS7A4901, TPS7A3001, TLV3502, TLV9024, AFBR_1624Z, AFBR_2624Z, HFBR_1414TZ, HFBR_2412TZ, IRLML0030,
         OPA2197, THAT1512, INA181, TPS2553, ESD2CAN24, OPT4001,
         TLA2024, HDC3120)


# --------------------------------------------------------------------------------------------------
# Writers
# --------------------------------------------------------------------------------------------------

def _fmt(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _prop(name: str, value: str, x: float, y: float, hide: bool) -> str:
    h = "\n\t\t\t(hide yes)" if hide else ""
    return (f'\t\t(property "{name}" "{_esc(value)}"\n\t\t\t(at {_fmt(x)} {_fmt(y)} 0){h}\n'
            f"\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t)\n\t\t)")


def _pin(p: P, x: float, y: float, rot: int) -> str:
    return (f"\t\t\t(pin {p.etype} line\n\t\t\t\t(at {_fmt(x)} {_fmt(y)} {rot})\n\t\t\t\t(length 2.54)\n"
            f'\t\t\t\t(name "{_esc(p.name)}"\n\t\t\t\t\t(effects\n\t\t\t\t\t\t(font\n\t\t\t\t\t\t\t(size 1.27 1.27)\n'
            f"\t\t\t\t\t\t)\n\t\t\t\t\t)\n\t\t\t\t)\n"
            f'\t\t\t\t(number "{p.number}"\n\t\t\t\t\t(effects\n\t\t\t\t\t\t(font\n\t\t\t\t\t\t\t(size 1.27 1.27)\n'
            f"\t\t\t\t\t\t)\n\t\t\t\t\t)\n\t\t\t\t)\n\t\t\t)")


def _column_y(n: int) -> list[float]:
    top = (n - 1) // 2 * GRID
    return [top - i * GRID for i in range(n)]


def symbol_text(part: Part) -> str:
    longest = max(len(p.name) for p in part.pins())
    half_w = max(5.08, GRID * (int((longest * 1.0 + 2) / 2.54) + 1))
    rows = max(len(part.left), len(part.right))
    ys = _column_y(rows)
    top, bottom = ys[0] + GRID, ys[-1] - GRID
    pins = []
    for side, x, rot in ((part.left, -half_w - GRID, 0), (part.right, half_w + GRID, 180)):
        for p, y in zip(side, ys):
            if p is not None:
                pins.append(_pin(p, x, y, rot))
    fp = part.footprint
    return "\n".join([
        f'\t(symbol "{part.name}"',
        "\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)",
        _prop("Reference", part.ref, -half_w, top + 1.27, False),
        _prop("Value", part.name, -half_w, bottom - 1.27, False),
        _prop("Footprint", fp, 0, bottom - 3.81, True),
        _prop("Datasheet", part.source, 0, bottom - 6.35, True),
        _prop("Description", part.description, 0, 0, True),
        f'\t\t(symbol "{part.name}_0_1"\n\t\t\t(rectangle\n\t\t\t\t(start {_fmt(-half_w)} {_fmt(top)})\n'
        f"\t\t\t\t(end {_fmt(half_w)} {_fmt(bottom)})\n\t\t\t\t(stroke\n\t\t\t\t\t(width 0.254)\n"
        f"\t\t\t\t\t(type default)\n\t\t\t\t)\n\t\t\t\t(fill\n\t\t\t\t\t(type background)\n\t\t\t\t)\n\t\t\t)\n\t\t)",
        f'\t\t(symbol "{part.name}_1_1"',
        "\n".join(pins),
        "\t\t)",
        "\t\t(embedded_fonts no)",
        "\t)",
    ])


def library_text() -> str:
    body = "\n".join(symbol_text(p) for p in PARTS)
    return f'(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "wl-xmultitap-gen")\n\t(generator_version "10.0")\n{body}\n)\n'


# The threaded-ST footprint, AV02-0176EN p.10: two columns of four pins on 2.54 mm, column A
# (pins 1-4) at the body's back, column B (pins 8-5) 2.54 mm nearer the port; the note asks for a
# finished hole of at least 1.02 mm for all eight pins. Origin at pin 1; +X toward the port.
HFBR_PITCH = 2.54
HFBR_DRILL = 1.1
HFBR_PAD = 1.8


def hfbr_pad_positions() -> dict[str, tuple[float, float]]:
    pos = {str(i + 1): (0.0, i * HFBR_PITCH) for i in range(4)}
    pos.update({str(8 - i): (HFBR_PITCH, i * HFBR_PITCH) for i in range(4)})
    return pos


def hfbr_footprint_text() -> str:
    pads = []
    for num, (x, y) in sorted(hfbr_pad_positions().items()):
        shape = "rect" if num == "1" else "circle"
        pads.append(
            f'\t(pad "{num}" thru_hole {shape}\n\t\t(at {_fmt(x)} {_fmt(y)})\n\t\t(size {HFBR_PAD} {HFBR_PAD})\n'
            f'\t\t(drill {HFBR_DRILL})\n\t\t(layers "*.Cu" "*.Mask")\n\t)'
        )
    # Body 12.7 mm wide (p.10, side view) centered on the pin rows; 12.7 mm deep behind the thread.
    cy = 1.5 * HFBR_PITCH
    x0, x1, y0, y1 = -3.81, 8.89, cy - 6.35, cy + 6.35
    return "\n".join([
        '(footprint "HFBR_ST"',
        "\t(version 20241229)",
        '\t(generator "wl-xmultitap-gen")',
        '\t(layer "F.Cu")',
        '\t(descr "Broadcom HFBR-x41xTZ threaded ST port, 8 pins 2.54 mm, AV02-0176EN p.10")',
        '\t(tags "fiber optic ST HFBR Broadcom")',
        f'\t(property "Reference" "REF**"\n\t\t(at {_fmt(cy)} {_fmt(y0 - 1.5)} 0)\n\t\t(layer "F.SilkS")\n'
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t\t(thickness 0.15)\n\t\t\t)\n\t\t)\n\t)",
        f'\t(property "Value" "HFBR_ST"\n\t\t(at {_fmt(cy)} {_fmt(y1 + 1.5)} 0)\n\t\t(layer "F.Fab")\n'
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t\t(thickness 0.15)\n\t\t\t)\n\t\t)\n\t)",
        "\t(attr through_hole)",
        f"\t(fp_rect\n\t\t(start {_fmt(x0)} {_fmt(y0)})\n\t\t(end {_fmt(x1)} {_fmt(y1)})\n"
        '\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill no)\n\t\t(layer "F.Fab")\n\t)',
        f"\t(fp_rect\n\t\t(start {_fmt(x0 - 0.5)} {_fmt(y0 - 0.5)})\n\t\t(end {_fmt(x1 + 0.5)} {_fmt(y1 + 0.5)})\n"
        '\t\t(stroke\n\t\t\t(width 0.05)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill no)\n\t\t(layer "F.CrtYd")\n\t)',
        *pads,
        "\t(embedded_fonts no)",
        ")",
        "",
    ])


# The OPT4001's DTS0008A, SBOS993A p.49 ("EXAMPLE BOARD LAYOUT", 4226132/G): 8 pads 0.72 x 0.3 mm on a
# 0.5 mm pitch, the two rows 1.72 mm apart center to center; pin 1 top left, 1-4 down the left, 5-8 up
# the right (Figure 6-2, top view). Body 1.1-1.3 x 2.0-2.2 mm (p.48). Origin at the center.
DTS_PITCH = 0.5
DTS_ROWS = 1.72
DTS_PAD = (0.72, 0.3)


def dts_pad_positions() -> dict[str, tuple[float, float]]:
    pos = {}
    for i in range(4):
        y = (i - 1.5) * DTS_PITCH
        pos[str(i + 1)] = (-DTS_ROWS / 2, y)
        pos[str(8 - i)] = (DTS_ROWS / 2, y)
    return pos


def dts_footprint_text() -> str:
    pads = []
    for num, (x, y) in sorted(dts_pad_positions().items()):
        pads.append(
            f'\t(pad "{num}" smd roundrect\n\t\t(at {_fmt(x)} {_fmt(y)})\n\t\t(size {_fmt(DTS_PAD[0])} {_fmt(DTS_PAD[1])})\n'
            f'\t\t(layers "F.Cu" "F.Mask" "F.Paste")\n\t\t(roundrect_rratio 0.166667)\n\t)'
        )
    bx, by = 0.6, 1.05  # half the body, 1.2 x 2.1 mm
    cx, cy = 1.47, 1.3  # courtyard: the pads' outer ends plus 0.25 mm
    return "\n".join([
        '(footprint "DTS0008A"',
        "\t(version 20241229)",
        '\t(generator "wl-xmultitap-gen")',
        '\t(layer "F.Cu")',
        '\t(descr "TI DTS0008A (SOT-5X3, 8 pins, 0.5 mm), the land pattern example of SBOS993A p.49")',
        '\t(tags "SOT-5X3 DTS OPT4001")',
        f'\t(property "Reference" "REF**"\n\t\t(at 0 {_fmt(-cy - 0.8)} 0)\n\t\t(layer "F.SilkS")\n'
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 0.6 0.6)\n\t\t\t\t(thickness 0.1)\n\t\t\t)\n\t\t)\n\t)",
        f'\t(property "Value" "DTS0008A"\n\t\t(at 0 {_fmt(cy + 0.8)} 0)\n\t\t(layer "F.Fab")\n'
        "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 0.6 0.6)\n\t\t\t\t(thickness 0.1)\n\t\t\t)\n\t\t)\n\t)",
        "\t(attr smd)",
        f"\t(fp_rect\n\t\t(start {_fmt(-bx)} {_fmt(-by)})\n\t\t(end {_fmt(bx)} {_fmt(by)})\n"
        '\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill no)\n\t\t(layer "F.Fab")\n\t)',
        f"\t(fp_rect\n\t\t(start {_fmt(-cx)} {_fmt(-cy)})\n\t\t(end {_fmt(cx)} {_fmt(cy)})\n"
        '\t\t(stroke\n\t\t\t(width 0.05)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill no)\n\t\t(layer "F.CrtYd")\n\t)',
        f"\t(fp_circle\n\t\t(center {_fmt(-cx + 0.1)} {_fmt(-cy - 0.25)})\n\t\t(end {_fmt(-cx + 0.2)} {_fmt(-cy - 0.25)})\n"
        '\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill yes)\n\t\t(layer "F.SilkS")\n\t)',
        *pads,
        "\t(embedded_fonts no)",
        ")",
        "",
    ])


def _rect(x0, y0, x1, y1, layer: str, width: float) -> str:
    return (f"\t(fp_rect\n\t\t(start {_fmt(x0)} {_fmt(y0)})\n\t\t(end {_fmt(x1)} {_fmt(y1)})\n"
            f'\t\t(stroke\n\t\t\t(width {_fmt(width)})\n\t\t\t(type solid)\n\t\t)\n\t\t(fill no)\n\t\t(layer "{layer}")\n\t)')


def _head(name: str, descr: str, tags: str, attr: str, ref_y: float, val_y: float) -> list[str]:
    font = "\t\t(effects\n\t\t\t(font\n\t\t\t\t(size 1 1)\n\t\t\t\t(thickness 0.15)\n\t\t\t)\n\t\t)\n\t)"
    return [f'(footprint "{name}"', "\t(version 20241229)", '\t(generator "wl-xmultitap-gen")', '\t(layer "F.Cu")',
            f'\t(descr "{descr}")', f'\t(tags "{tags}")',
            f'\t(property "Reference" "REF**"\n\t\t(at 0 {_fmt(ref_y)} 0)\n\t\t(layer "F.SilkS")\n' + font,
            f'\t(property "Value" "{name}"\n\t\t(at 0 {_fmt(val_y)} 0)\n\t\t(layer "F.Fab")\n' + font,
            f"\t(attr {attr})"]


# TDK (EPCOS) B82462G4, the TPS65131's two 4.7 uH inductors (L102, L103; hardware review 2, B-1):
# "Dimensional drawing and layout recommendation", B82462G4 data sheet dated June 2026, p.3 (read
# 2026-12-20): body 6.3 x 6.3 mm max, 3.0 mm max high; two pads 1.5 x 2.4 mm, their outer edges 7 mm
# apart, so their centers 5.5 mm apart. Courtyard: the pads' outer edges in x and the body in y,
# each 0.25 mm out.
B82462G4_BODY = (6.3, 6.3)
B82462G4_PAD = (1.5, 2.4)
B82462G4_SPAN = 7.0


def b82462g4_footprint_text() -> str:
    px = B82462G4_SPAN / 2 - B82462G4_PAD[0] / 2
    bx, by = B82462G4_BODY[0] / 2, B82462G4_BODY[1] / 2
    cx, cy = max(B82462G4_SPAN / 2, bx) + 0.25, max(B82462G4_PAD[1] / 2, by) + 0.25
    pads = [f'\t(pad "{n}" smd rect\n\t\t(at {_fmt(x)} 0)\n\t\t(size {_fmt(B82462G4_PAD[0])} {_fmt(B82462G4_PAD[1])})\n'
            '\t\t(layers "F.Cu" "F.Mask" "F.Paste")\n\t)' for n, x in (("1", -px), ("2", px))]
    return "\n".join([
        *_head("L_TDK_B82462G4", "TDK B82462G4 SMT power inductor, 6.3 x 6.3 x 3.0 mm, layout recommendation of "
               "the B82462G4 data sheet (June 2026) p.3", "inductor TDK EPCOS B82462G4", "smd", -cy - 1.0, cy + 1.0),
        _rect(-bx, -by, bx, by, "F.Fab", 0.1), _rect(-cx, -cy, cx, cy, "F.CrtYd", 0.05),
        *pads, "\t(embedded_fonts no)", ")", ""])


# The buck's inductor, L101, the Bourns SRP3212A-2R2M (hardware review 2, B-1 and XH-023): body 3.2 x
# 2.5 mm (+-0.3), its "Recommended Layout" 3.7 mm overall and 2.8 mm tall with 0.7 to 1.7 mm between
# the pads (Bourns SRP3212A data sheet, REV. 10/26, p.2). Drawn at the middle of that range, 1.2 mm,
# so each pad is 1.25 x 2.8 mm and covers the part's 1.1 mm terminal whole; the stock 1210 pattern it
# stood on (1.25 x 2.65 mm at +-1.4 mm) left a quarter of each terminal off its pad.
SRP3212A_SPAN, SRP3212A_GAP, SRP3212A_H = 3.7, 1.2, 2.8
SRP3212A_BODY_MAX = (3.5, 2.8)


def srp3212a_footprint_text() -> str:
    w = (SRP3212A_SPAN - SRP3212A_GAP) / 2
    bx, by = SRP3212A_BODY_MAX[0] / 2, SRP3212A_BODY_MAX[1] / 2
    cx, cy = max(SRP3212A_SPAN / 2, bx) + 0.25, max(SRP3212A_H / 2, by) + 0.25
    return "\n".join([
        *_head("L_Bourns_SRP3212A", "Bourns SRP3212A shielded power inductor, 3.2 x 2.5 mm, the Recommended "
               "Layout of the SRP3212A data sheet (REV. 10/26) p.2", "inductor Bourns SRP3212A", "smd",
               -cy - 1.0, cy + 1.0),
        _rect(-1.6, -1.25, 1.6, 1.25, "F.Fab", 0.1), _rect(-cx, -cy, cx, cy, "F.CrtYd", 0.05),
        *_smd_pads(SRP3212A_GAP / 2 + w / 2, (w, SRP3212A_H)), "\t(embedded_fonts no)", ")", ""])


# The RP2354A's core regulator parts as Raspberry Pi lay them (hardware review 2, N-2 and N-21): the
# "RP2350A QFN-60 Minimal Design Example" rev R4 (2026-07-03, MIT license; read 2026-12-20), whose
# regulator the RP2350 data sheet (build 2026-11-19) section 6.3.8 asks to follow "as closely as
# possible" (its Figure 26, the Pico 2's).
# - generic_capc1005x50_wide, its CIN and COUT: an 0402 whose pads, 0.47 x 0.55 mm at +-0.515 mm,
#   leave 0.56 mm between them, room for the switching node's track to run out between each
#   capacitor's two pads. Courtyard (the design's own is smaller than its pads): the pads' outer
#   edges 0.2 mm out along it, 0.175 mm across, so two of them stand side by side at 0.94 mm as they
#   do there.
# - abracon_aota-b201610s3r3-101-t, the AOTA-B201610S3R3-101-T (2.0 x 1.6 mm): pads 0.7 x 1.7 mm at
#   +-0.7 mm, courtyard +-1.1 x +-0.9 mm, body +-1.0 x +-0.8 mm, and the polarity dot at pad 1, which
#   the design gives VOUT (+1V1), its pad 2 VREG_LX.
RPI_CAP_PAD = (0.47, 0.55)
RPI_CAP_AT = 0.515
RPI_L_PAD = (0.7, 1.7)
RPI_L_AT = 0.7


def _smd_pads(at: float, size: tuple[float, float], shape: str = "rect") -> list[str]:
    return [f'\t(pad "{n}" smd {shape}\n\t\t(at {_fmt(x)} 0)\n\t\t(size {_fmt(size[0])} {_fmt(size[1])})\n'
            '\t\t(layers "F.Cu" "F.Mask" "F.Paste")\n\t)' for n, x in (("1", -at), ("2", at))]


def _dot(x: float, y: float, r: float, layer: str) -> str:
    return (f"\t(fp_circle\n\t\t(center {_fmt(x)} {_fmt(y)})\n\t\t(end {_fmt(x + r)} {_fmt(y)})\n"
            f'\t\t(stroke\n\t\t\t(width 0.05)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill yes)\n\t\t(layer "{layer}")\n\t)')


def rpi_cap_footprint_text() -> str:
    cx = RPI_CAP_AT + RPI_CAP_PAD[0] / 2 + 0.2
    cy = RPI_CAP_PAD[1] / 2 + 0.175
    return "\n".join([
        *_head("C_0402_1005Metric_RPiWide", "0402 capacitor, the wide-gap land of Raspberry Pi's RP2350A minimal "
               "design R4 (generic_capc1005x50_wide)", "capacitor 0402 RP2350", "smd", -cy - 0.8, cy + 0.8),
        _rect(-0.5, -0.25, 0.5, 0.25, "F.Fab", 0.1), _rect(-cx, -cy, cx, cy, "F.CrtYd", 0.05),
        *_smd_pads(RPI_CAP_AT, RPI_CAP_PAD), "\t(embedded_fonts no)", ")", ""])


def rpi_inductor_footprint_text() -> str:
    return "\n".join([
        *_head("L_Abracon_AOTA-B201610", "Abracon AOTA-B201610S3R3-101-T, 2.0 x 1.6 mm, polarity dot at pad 1; "
               "land of Raspberry Pi's RP2350A minimal design R4", "inductor Abracon AOTA RP2350", "smd", -1.9, 1.9),
        _rect(-1.0, -0.8, 1.0, 0.8, "F.Fab", 0.1), _rect(-1.1, -0.9, 1.1, 0.9, "F.CrtYd", 0.05),
        _dot(-0.7, 0.55, 0.1, "F.Fab"), _dot(-1.45, 0.0, 0.1, "F.SilkS"),
        *_smd_pads(RPI_L_AT, RPI_L_PAD), "\t(embedded_fonts no)", ")", ""])


# The exposed pads' via arrays (hardware review 2, N-1 and N-23), each written over KiCad's own footprint:
# the stock file is read, its exposed pad's paste windows are replaced by windows clear of the vias,
# and the vias are added as through pads of the exposed pad's number (copper only: no mask opening on
# the bottom, so each is tented there; on the top they stand inside the pad's own mask opening).
#
# - The RP2354A's QFN-60 (pad 61): Raspberry Pi's "RP2350A QFN-60 Minimal Design Example" rev R4
#   (2026-07-03, the KiCad board of "Hardware design with RP2350", read 2026-12-20), footprint
#   rpi_rp2350a_vias: nine vias, 0.6 mm pad and 0.25 mm drill, on a 1.2 mm grid at the pad's center,
#   and sixteen paste windows between them, copied here. The RP2350 data sheet (build 2026-11-19)
#   calls the pad the chip's only ground ("Ground connection via central exposed pad", section 14.8)
#   and section 6.3.8.1 asks for a "short-as-possible, low impedance GND path back to the QFN GND pad".
# - The TPS7A4901 and TPS7A3001's HVSSOP-8 (pad 9): TI's land pattern example for the DGN package,
#   SBVS121E pp.30 and 33 (DGN0008D 4225481/A and DGN0008G 4225480/C, identical): six 0.2 mm vias,
#   two in the exposed pad at x = +-0.55 and four at y = +-1.22 under a 2 x 3 mm copper area the mask
#   covers ("METAL COVERED BY SOLDER MASK"), joined to the exposed pad. SBVS121E section 11.1: "Connect
#   the PowerPAD to any internal PCB ground planes using multiple vias directly under the device."
#   Three paste windows clear of the two vias in the pad cover 56 % of it (the stock four, 65 %).
RP2350_VIAS = [(x, y) for x in (-1.2, 0.0, 1.2) for y in (-1.2, 0.0, 1.2)]
RP2350_VIA = (0.6, 0.25)
RP2350_PASTE = [(-1.0, -1.0, -0.25, -0.25), (-1.0, 0.25, -0.25, 1.0), (0.25, -1.0, 1.0, -0.25), (0.25, 0.25, 1.0, 1.0),
                (-1.65, -0.9, -1.25, -0.3), (-1.65, 0.3, -1.25, 0.9), (1.25, -0.9, 1.65, -0.3), (1.25, 0.3, 1.65, 0.9),
                (-0.9, -1.65, -0.3, -1.25), (0.3, -1.65, 0.9, -1.25), (-0.9, 1.25, -0.3, 1.65), (0.3, 1.25, 0.9, 1.65),
                (-1.65, -1.65, -1.4, -1.4), (1.4, -1.65, 1.65, -1.4), (-1.65, 1.4, -1.4, 1.65), (1.4, 1.4, 1.65, 1.65)]
# - The TPS65131's VQFN-24 (pad 25; Task 15g, hardware review 3, M-11): KiCad's ThermalVias variant's
#   nine vias, 0.5 mm pad and 0.2 mm drill at 0.975 mm (TI's RGE land pattern example, SLVS493E), but
#   that footprint's nine 0.61 mm paste windows sit on its vias, so solder wicks down them and leaves
#   voids. Here the windows are the pad's via-free lanes: two strips between the via columns and the
#   pieces of two rows between the via rows, each edge on a via's ring, never over it; 3.28 mm² of
#   the 6.0 mm² pad, 55 % (the stock nine, 3.35 mm², 56 %). An engineering call, not TI's stencil
#   (UNVERIFIED: SLVS493E's stencil drawing not read).
RGE_VIAS = [(x, y) for x in (-0.975, 0.0, 0.975) for y in (-0.975, 0.0, 0.975)]
RGE_VIA = (0.5, 0.2)
RGE_PASTE = [(-0.725, -1.1, -0.25, 1.1), (0.25, -1.1, 0.725, 1.1),
             *((x0, y0, x1, y1) for y0, y1 in ((-0.725, -0.25), (0.25, 0.725))
               for x0, x1 in ((-1.1, -0.725), (-0.25, 0.25), (0.725, 1.1)))]
DGN_VIAS = [(-0.55, 0.0), (0.55, 0.0), (-0.55, -1.22), (0.55, -1.22), (-0.55, 1.22), (0.55, 1.22)]
DGN_VIA = (0.5, 0.2)
# TI's 2 x 3 mm copper area trimmed to 1.8 mm wide (Task 15f's first trial): 0.2 mm narrower, it leaves
# the noise-reduction pin (6), boxed in on the outside by the input capacitor at pins 5 and 8, a
# 0.15 mm way in under the part between the pins and the copper (gen_pcb.LDO_NR_IN); the vias stay.
DGN_COPPER = (1.8, 3.0)
DGN_PASTE = [(-0.7, -0.85, 0.7, -0.3), (-0.7, 0.3, 0.7, 0.85), (-0.2, -0.15, 0.2, 0.15)]
# footprint written -> (stock library, stock footprint, exposed pad, vias, (via pad, drill), paste
# windows, an extra copper-only pad of the exposed pad's number (w, h) or None)
EP_VIAS = {
    "QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm_RP2350Vias": ("Package_DFN_QFN", "QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm",
                                                       "61", RP2350_VIAS, RP2350_VIA, RP2350_PASTE, None),
    "HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm_TIVias": ("Package_SO", "HVSSOP-8-1EP_3x3mm_P0.65mm_EP1.57x1.89mm",
                                                        "9", DGN_VIAS, DGN_VIA, DGN_PASTE, DGN_COPPER),
    "VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm_PasteOffVias": ("Package_DFN_QFN", "VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm",
                                                            "25", RGE_VIAS, RGE_VIA, RGE_PASTE, None),
}


def ep_vias_footprint_text(name: str) -> str:
    lib, stock, ep, vias, (vd, vdrill), paste, copper = EP_VIAS[name]
    text = (footprint_dir() / f"{lib}.pretty" / f"{stock}.kicad_mod").read_text()
    head, n = re.subn(r'^\(footprint "[^"]*"', f'(footprint "{name}"', text, count=1)
    assert n == 1, stock
    # the stock exposed pad's paste windows (unnumbered paste-only pads) go; the windows here replace them
    body, n = re.subn(r'\t\(pad "" smd roundrect\n(?:\t\t.*\n)*?\t\)\n', "", head)
    assert n >= 4, f"{stock}: {n} paste windows"
    assert '(layers "F.Paste")' not in body, stock
    body = re.sub(r'\t\(generator "[^"]*"\)\n\t\(generator_version "[^"]*"\)', '\t(generator "wl-xmultitap-gen")', body)
    body = re.sub(r'\t\(descr "([^"]*)"\)', lambda m: f'\t(descr "{m.group(1)}; vias in the exposed pad (wl-xmultitap '
                  f'hub_lib.EP_VIAS)")', body, count=1)
    new = [f'\t(pad "" smd rect\n\t\t(at {_fmt((x0 + x1) / 2)} {_fmt((y0 + y1) / 2)})\n'
           f'\t\t(size {_fmt(x1 - x0)} {_fmt(y1 - y0)})\n\t\t(layers "F.Paste")\n\t)' for x0, y0, x1, y1 in paste]
    if copper:
        new.append(f'\t(pad "{ep}" smd rect\n\t\t(at 0 0)\n\t\t(size {_fmt(copper[0])} {_fmt(copper[1])})\n'
                   '\t\t(property pad_prop_heatsink)\n\t\t(layers "F.Cu")\n\t\t(zone_connect 2)\n\t)')
    new += [f'\t(pad "{ep}" thru_hole circle\n\t\t(at {_fmt(x)} {_fmt(y)})\n\t\t(size {_fmt(vd)} {_fmt(vd)})\n'
            f'\t\t(drill {_fmt(vdrill)})\n\t\t(property pad_prop_heatsink)\n\t\t(layers "*.Cu")\n'
            '\t\t(remove_unused_layers no)\n\t\t(zone_connect 2)\n\t)' for x, y in vias]
    i = body.index("\t(embedded_fonts")
    return body[:i] + "\n".join(new) + "\n" + body[i:]


# The mics' coupling capacitors, Wurth WCAP-ASNP 865250543005 (hardware review 4, I-1), on the data
# sheet's "Recommended Land Pattern" (revision 002.000, 2022-06-03, p.1): 3.5 x 1.6 mm pads 2.1 mm
# apart; body 6.6 mm square, 5.5 mm high. Bipolar: no polarity mark.
ASNP_PAD, ASNP_GAP, ASNP_BODY = (3.5, 1.6), 2.1, 6.6
ASNP_COURTYARD = (4.7, 3.55)  # half: 0.15 mm past the pads, 0.25 mm past the nominal body


def asnp_footprint_text() -> str:
    b, (cx, cy) = ASNP_BODY / 2, ASNP_COURTYARD
    return "\n".join([
        *_head("C_Wurth_WCAP-ASNP_6.3x5.5", "Wurth WCAP-ASNP bipolar aluminum electrolytic, 6.3 x 5.5 mm, the land of "
               "865250543005's data sheet (rev 002.000, 2022-06-03) p.1", "capacitor electrolytic bipolar", "smd",
               -cy - 1.0, cy + 1.0),
        _rect(-b, -b, b, b, "F.Fab", 0.1), _rect(-cx, -cy, cx, cy, "F.CrtYd", 0.05),
        *_smd_pads((ASNP_GAP + ASNP_PAD[0]) / 2, ASNP_PAD), "\t(embedded_fonts no)", ")", ""])


# The five BNCs, Amphenol RF 31-5431 (customer outline drawing 31-5431 rev L, 2012-10-02, read again 2026-12-25; the
# owner's yes to the change, 2026-12-25). Its recommended layout is the stock B6252HB footprint's land: signal and
# ground pins 2.54 mm apart (0.7 and 0.72 mm, in 0.89 mm holes), two 1.73 mm posts 10.16 mm apart, 5.08 mm in front of
# them (2.01 mm holes). So its pads, silkscreen and courtyard are kept; only the body's face moves, 7.37 mm in front of
# the posts, not 7.62. The 3D model stays the B6252HB's (its face 0.25 mm further forward).
BNC_POSTS, BNC_FACE, BNC_FACE_STOCK = 5.08, 5.08 + 7.37, 12.7  # mm in front of the signal pin


def bnc_footprint_text() -> str:
    stock = "BNC_Amphenol_B6252HB-NPP3G-50_Horizontal"
    text = (footprint_dir() / "Connector_Coaxial.pretty" / f"{stock}.kicad_mod").read_text()
    for old, new, count in (
            (f'(footprint "{stock}"', '(footprint "BNC_Amphenol_31-5431_Horizontal"', 1),
            (f'(property "Value" "{stock}"', '(property "Value" "BNC_Amphenol_31-5431_Horizontal"', 1),
            ('(descr "http://www.farnell.com/datasheets/612848.pdf")',
             '(descr "Amphenol RF 31-5431, its drawing rev L (2012-10-02): the land of the stock '
             'B6252HB-NPP3G-50, the body\'s face 0.25 mm further back")', 1),
            ('(tags "BNC Amphenol Horizontal")', '(tags "BNC Amphenol 31-5431 horizontal")', 1)):
        assert text.count(old) == count, old
        text = text.replace(old, new)
    # the body's face, and the thread's root on it, on F.Fab
    text, n = re.subn(rf"\((start|end) (-?[67]\.35) -{BNC_FACE_STOCK}\)", rf"(\1 \2 -{_fmt(BNC_FACE)})", text)
    assert n == 6, n
    return re.sub(r'\t\(generator "[^"]*"\)\n\t\(generator_version "[^"]*"\)', '\t(generator "wl-xmultitap-gen")', text)


# TI's RUG0010A (X2QFN-10, the TLA2024), "Land pattern example" 4231745/B (03/2026; SBAS846's own package pages): two
# columns 1.35 mm apart, 0.55 mm long pads at 0.5 mm, the corner four 0.25 mm wide and the middle four 0.2; pins 5
# and 10 at the ends, 0.3 x 0.6 mm, 1.8 mm apart. The stencil example's openings are the pads. Body 1.5 x 2.0 mm.
def rug_pads() -> dict[str, tuple[float, float, float, float]]:
    """pin -> (x, y, width, height)"""
    out = {"5": (0.0, 0.9, 0.3, 0.6), "10": (0.0, -0.9, 0.3, 0.6)}
    for i in range(4):
        y, h = (i - 1.5) * 0.5, 0.25 if i in (0, 3) else 0.2
        out[str(i + 1)], out[str(9 - i)] = (-0.675, y, 0.55, h), (0.675, y, 0.55, h)
    return out


# TI's DEF0008A-C01 (WSON-8, the HDC3120), "Example board layout" SNAS758A p.37: 0.6 x 0.25 mm pads at 0.5 mm, columns
# 2.3 mm apart, the thermal pad 1.2 x 1.9 mm; the stencil's opening there 1.13 x 1.71 mm (p.38). Body 2.5 x 2.5 mm.
def def_pads() -> dict[str, tuple[float, float, float, float]]:
    out = {"9": (0.0, 0.0, 1.2, 1.9)}
    for i in range(4):
        y = (i - 1.5) * 0.5
        out[str(i + 1)], out[str(8 - i)] = (-1.15, y, 0.6, 0.25), (1.15, y, 0.6, 0.25)
    return out


DEF_PASTE = (1.13, 1.71)


def _leadless(name: str, descr: str, tags: str, pads: dict, body: tuple, paste: dict | None = None) -> str:
    """A leadless part's footprint: its pads, the body on F.Fab with pin 1's corner cut, and pin 1's dot on the silkscreen."""
    bx, by = body[0] / 2, body[1] / 2
    cx = max(bx, *(abs(x) + w / 2 for x, _, w, _ in pads.values())) + 0.25
    cy = max(by, *(abs(y) + h / 2 for _, y, _, h in pads.values())) + 0.25
    out = []
    for num, (x, y, w, h) in sorted(pads.items(), key=lambda p: int(p[0])):
        own = (paste or {}).get(num)
        layers = '"F.Cu" "F.Mask"' + ("" if own else ' "F.Paste"')
        out.append(f'\t(pad "{num}" smd roundrect\n\t\t(at {_fmt(x)} {_fmt(y)})\n\t\t(size {_fmt(w)} {_fmt(h)})\n'
                   f"\t\t(layers {layers})\n\t\t(roundrect_rratio {_fmt(0.05 / min(w, h))})\n\t)")
        if own:
            out.append(f'\t(pad "" smd rect\n\t\t(at {_fmt(x)} {_fmt(y)})\n\t\t(size {_fmt(own[0])} {_fmt(own[1])})\n'
                       '\t\t(layers "F.Paste")\n\t)')
    c = 0.4
    fab = "\n".join(
        f'\t(fp_line\n\t\t(start {_fmt(a[0])} {_fmt(a[1])})\n\t\t(end {_fmt(b[0])} {_fmt(b[1])})\n'
        '\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(layer "F.Fab")\n\t)'
        for ring in [((-bx + c, -by), (bx, -by), (bx, by), (-bx, by), (-bx, -by + c), (-bx + c, -by))]
        for a, b in zip(ring, ring[1:]))
    dot = (-cx + 0.1, -cy - 0.25)
    return "\n".join([
        *_head(name, descr, tags, "smd", -cy - 1.0, cy + 1.0), fab, _rect(-cx, -cy, cx, cy, "F.CrtYd", 0.05),
        f"\t(fp_circle\n\t\t(center {_fmt(dot[0])} {_fmt(dot[1])})\n\t\t(end {_fmt(dot[0] + 0.1)} {_fmt(dot[1])})\n"
        '\t\t(stroke\n\t\t\t(width 0.1)\n\t\t\t(type solid)\n\t\t)\n\t\t(fill yes)\n\t\t(layer "F.SilkS")\n\t)',
        *out, "\t(embedded_fonts no)", ")", ""])


def rug_footprint_text() -> str:
    return _leadless("RUG0010A", "TI RUG0010A (X2QFN-10, 1.5 x 2.0 mm, 0.5 mm), the land pattern example 4231745/B of SBAS846",
                     "X2QFN RUG TLA2024", rug_pads(), (1.5, 2.0))


def def_footprint_text() -> str:
    return _leadless("DEF0008A", "TI DEF0008A-C01 (WSON-8, 2.5 x 2.5 mm, 0.5 mm, open cavity), the example board layout of SNAS758A p.37",
                     "WSON DEF HDC3120", def_pads(), (2.5, 2.5), {"9": DEF_PASTE})


# Each footprint written here: file name -> text.
def footprints() -> dict[str, str]:
    out = {"HFBR_ST.kicad_mod": hfbr_footprint_text(), "DTS0008A.kicad_mod": dts_footprint_text(),
           "L_TDK_B82462G4.kicad_mod": b82462g4_footprint_text(),
           "C_0402_1005Metric_RPiWide.kicad_mod": rpi_cap_footprint_text(),
           "L_Abracon_AOTA-B201610.kicad_mod": rpi_inductor_footprint_text(),
           "L_Bourns_SRP3212A.kicad_mod": srp3212a_footprint_text(),
           "C_Wurth_WCAP-ASNP_6.3x5.5.kicad_mod": asnp_footprint_text(),
           "BNC_Amphenol_31-5431_Horizontal.kicad_mod": bnc_footprint_text(),
           "RUG0010A.kicad_mod": rug_footprint_text(), "DEF0008A.kicad_mod": def_footprint_text()}
    out.update({f"{name}.kicad_mod": ep_vias_footprint_text(name) for name in EP_VIAS})
    return out


def write(libdir: Path = LIBDIR) -> list[Path]:
    libdir.mkdir(parents=True, exist_ok=True)
    sym = libdir / f"{LIB}.kicad_sym"
    sym.write_text(library_text())
    pretty = libdir / f"{LIB}.pretty"
    pretty.mkdir(exist_ok=True)
    out = [sym]
    for name, text in footprints().items():
        fp = pretty / name
        fp.write_text(text)
        out.append(fp)
    return out


if __name__ == "__main__":
    for path in write():
        print(path.name)
