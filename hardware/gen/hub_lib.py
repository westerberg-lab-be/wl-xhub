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
- (Task 13) TPS2553, ESD2CAN24, OPT4001: no symbol in the library.

The HFBR parts' threaded-ST footprint is written here too (KiCad has none): AV02-0176EN p.10. So is
the OPT4001's DTS0008A land pattern (SBOS993A p.49): KiCad's SOT-583-8 puts its pad rows 1.48 mm
apart, the data sheet's example 1.72 mm.

    python3 hardware/gen/hub_lib.py        # writes hardware/lib/wl-xhub.kicad_sym and .pretty/
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

LIB = "wl-xhub"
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
    "TPS65131", "U", "Package_DFN_QFN:VQFN-24-1EP_4x4mm_P0.5mm_EP2.45x2.45mm_ThermalVias",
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

PARTS = (ADS8588S, TPS65131, TPS7A4901, TPS7A3001, TLV3502, AFBR_1624Z, AFBR_2624Z, HFBR_1414TZ, HFBR_2412TZ, IRLML0030,
         OPA2197, THAT1512, INA181, TPS2553, ESD2CAN24, OPT4001)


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
    return f'(kicad_symbol_lib\n\t(version 20251024)\n\t(generator "wl-xhub-gen")\n\t(generator_version "10.0")\n{body}\n)\n'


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
        '\t(generator "wl-xhub-gen")',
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
        '\t(generator "wl-xhub-gen")',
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


# Each footprint written here: file name -> text.
def footprints() -> dict[str, str]:
    return {"HFBR_ST.kicad_mod": hfbr_footprint_text(), "DTS0008A.kicad_mod": dts_footprint_text()}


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
