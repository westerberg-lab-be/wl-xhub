"""What every sheet generator here shares: a deterministic `uid()`, KiCad's symbol and footprint directories, and
`Sheet`, which places a part and names the net on each of its pins.

Connectivity is by global label, the copied kicad_sch.py's convention: every pin gets a label with
its net's name at its own end, or a no-connect flag, and no wires are drawn. A net's name is therefore
the same on every sheet; a net used on one sheet only still carries a name local enough not to
collide (`P5V0_FB`, not `FB`).

Parts sit in rows on a 2.54 mm grid, each in a cell wide enough that no two pins' labels can meet.
"""

from __future__ import annotations

import os
import re
import uuid
from pathlib import Path

import kicad_sch as ks

# The KiCad symbol library: KICAD10_SYMBOL_DIR if set, else the usual install places (macOS, Linux).
_SYMDIRS = [os.environ.get("KICAD10_SYMBOL_DIR", ""), os.environ.get("KICAD_SYMBOL_DIR", ""),
            "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols",
            "/usr/share/kicad/symbols", "/usr/local/share/kicad/symbols"]


def symbol_dir() -> Path:
    for d in _SYMDIRS:
        if d and (Path(d) / "Device.kicad_sym").exists():
            return Path(d)
    raise FileNotFoundError("KiCad's symbol library not found; set KICAD10_SYMBOL_DIR")


def footprint_dir() -> Path:
    """KiCad's footprint library: KICAD10_FOOTPRINT_DIR if set, else the same install places as the symbols'."""
    for d in (os.environ.get("KICAD10_FOOTPRINT_DIR", ""), os.environ.get("KICAD_FOOTPRINT_DIR", ""),
              "/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints",
              "/usr/share/kicad/footprints", "/usr/local/share/kicad/footprints"):
        if d and (Path(d) / "Resistor_SMD.pretty").is_dir():
            return Path(d)
    raise FileNotFoundError("KiCad's footprint library not found; set KICAD10_FOOTPRINT_DIR")


_NAMESPACE = uuid.UUID("6f1c9a52-6d0e-4c4b-9a7e-2a0d5e0b7c11")  # this repository's, fixed once
_counter = [0]
# The seed keeps the project's old name on purpose (wl-xhub until 2026-12-23). It is only the text the uuids are
# made from and is printed nowhere; a new one would change every uuid in the schematics and boards, and with
# them the placement each committed board was routed from (route.json), for no gain. The same holds for the
# "wl-xhub/..." seeds in gen_hub.py and gen_pcb.py.
_prefix = ["wl-xhub"]


def deterministic_uid() -> str:
    _counter[0] += 1
    return str(uuid.uuid5(_NAMESPACE, f"{_prefix[0]}/{_counter[0]}"))


def setup() -> None:
    """Point the copied generator at the symbol library and make its uuids repeat run to run."""
    ks.SYMDIR = symbol_dir()
    ks.uid = deterministic_uid
    restart("wl-xhub")
    ks._SYMLIB_CACHE.clear()


def restart(prefix: str) -> None:
    """Start a project's own uuid sequence, so a sheet added to one project moves no other's uuids."""
    _prefix[0] = prefix
    _counter[0] = 0


GRID = 2.54
PREFIXES = ("R", "C", "L", "D", "Q", "U", "J", "SW", "Y", "NT", "H", "FB", "#PWR", "TP")


def snap(v: float) -> float:
    return round(round(v / GRID) * GRID, 4)


class Sheet:
    """One .kicad_sch file. `index` sets its reference numbers: sheet 2's resistors are R201, ...."""

    WIDTH = 760.0  # mm of a row before wrapping

    def __init__(self, project: str, index: int, instance_path_prefix: str | None = None):
        self.sch = ks.Sch(project=project, instance_path_prefix=instance_path_prefix,
                          ref_start={p: 100 * index for p in PREFIXES})
        self.x0, self.y0 = 25.4, 38.1
        self.x, self.y = self.x0, self.y0
        self.row_h = 0.0
        self.flagged: set[str] = set()
        self.project = project

    # -- layout ------------------------------------------------------------------------------------
    def _cell(self, pins: dict) -> tuple[float, float]:
        xs = [p.x for p in pins.values()] or [0.0]
        ys = [p.y for p in pins.values()] or [0.0]
        w = (max(xs) - min(xs)) + 55.88
        h = (max(ys) - min(ys)) + 20.32
        if self.x + w > self.WIDTH:
            self.x, self.y = self.x0, self.y + self.row_h
            self.row_h = 0.0
        px, py = snap(self.x - min(xs) + 2.54), snap(self.y + max(ys) + 7.62)
        self.x += w
        self.row_h = max(self.row_h, h)
        return px, py

    def newline(self) -> None:
        self.x, self.y = self.x0, self.y + self.row_h + 10.16
        self.row_h = 0.0

    # -- parts -------------------------------------------------------------------------------------
    def part(self, lib: str, sym: str, value: str, nets: dict[str, str | None], footprint: str = "",
             prefix: str = "U", props: dict[str, str] | None = None, ref: str | None = None,
             unit: int = 1, dnp: bool = False) -> str:
        """Place lib:sym with every pin named in `nets` (pin number -> net, None = no connect).

        Every pin of the symbol must be listed: a pin left out is a mistake, not a default. `dnp`
        marks a position drawn and laid out but not fitted (KiCad's "Do Not Populate").
        """
        block = self.sch.lib_symbol_blocks[self.sch.ensure_lib_symbol(lib, sym)]
        pins = ks.unit_pins(block, sym, unit)
        missing = set(pins) - set(nets)
        extra = set(nets) - set(pins)
        assert not missing and not extra, f"{lib}:{sym}: pins not given {sorted(missing)}, unknown {sorted(extra)}"
        if self.project in ORDERED and lib == "Device" and sym in PASSIVE_SYMBOLS and not dnp \
                and "MPN" not in (props or {}):
            props = {"MPN": passive_mpn(sym, value, footprint, props or {}), **(props or {})}
        if props and "MPN" in props:  # hardware review 3, BL-1: the part number alone, and its maker
            assert MPN_FORM.fullmatch(props["MPN"]), f"{props['MPN']!r}: an MPN field holds the part number only (notes go in Note)"
            props = {**props, "Manufacturer": props.get("Manufacturer") or manufacturer(props["MPN"])}
        x, y = self._cell(pins)
        ref = ref or self.sch.next_ref(prefix)
        self.sch.place(lib, sym, ref, value, x, y, unit=unit, footprint=footprint, extra_props=props, dnp=dnp)
        if prefix in NOT_BOUGHT:  # a bare pad, a net tie, the case stud: on the board, never in the BOM
            assert self.sch.body[-1].count("(in_bom yes)") == 1
            self.sch.body[-1] = self.sch.body[-1].replace("(in_bom yes)", "(in_bom no)")
        for num, pin in pins.items():
            px, py = ks.pin_pos(x, y, pin)
            net = nets[num]
            if net is None:
                self.sch.no_connect(px, py)
            else:
                self.sch.label(net, px, py)
        return ref

    def two(self, sym: str, value: str, a: str, b: str, footprint: str, prefix: str,
            props: dict[str, str] | None = None, lib: str = "Device") -> str:
        return self.part(lib, sym, value, {"1": a, "2": b}, footprint, prefix, props)

    def r(self, value: str, a: str, b: str, footprint: str = "Resistor_SMD:R_0603_1608Metric",
          props: dict[str, str] | None = None, dnp: bool = False) -> str:
        return self.part("Device", "R", value, {"1": a, "2": b}, footprint, "R", props, dnp=dnp)

    def c(self, value: str, a: str, b: str, footprint: str = "Capacitor_SMD:C_0603_1608Metric",
          props: dict[str, str] | None = None) -> str:
        return self.two("C", value, a, b, footprint, "C", props)

    def cp(self, value: str, plus: str, minus: str, footprint: str) -> str:
        return self.two("C_Polarized", value, plus, minus, footprint, "C")

    def l(self, value: str, a: str, b: str, footprint: str, props: dict[str, str] | None = None) -> str:
        return self.two("L", value, a, b, footprint, "L", props)

    def flag(self, net: str) -> None:
        """A PWR_FLAG on `net`: for a supply that no power_out pin drives (see kicad_sch.power_flag)."""
        assert net not in self.flagged
        self.flagged.add(net)
        px, py = self._cell({})
        self.sch.power_flag(net, px, py)

    def note(self, *lines: str) -> None:
        self.newline()
        for i, line in enumerate(lines):
            self.sch.text(line, self.x0, snap(self.y + i * 5.08))
        self.y += len(lines) * 5.08 + 5.08

    def render(self, paper: str = "A0") -> str:
        return self.sch.render(paper)


# -- what PCBWay's turnkey assembly buys (hardware review 3, BL-1) -------------------------------
# PCBWay buys every part by its MPN and its maker (the order is 5 boards, 1 assembled), so on every board
# (the stand-in too since Task 15j) an MPN field holds an orderable part number and nothing
# else (a note goes in the symbol's Note field), and every part with one carries its Manufacturer. A bare
# test pad, a net tie and the case stud are on the board but bought by no one: out of the BOM.
ORDERED = ("hub", "amb", "air", "standin")
NOT_BOUGHT = ("TP", "NT", "H")
# A maker's part number: letters, digits and - / . , and at most one space before a last block (C&K's
# "KMR211NG LFS" is written so by its maker and by DigiKey). A note ("(UNVERIFIED ...)", "; a harness
# ...") cannot pass.
MPN_FORM = re.compile(r"[A-Z0-9][A-Za-z0-9\-/.]*(?: [A-Z0-9]+)?")
# The maker of each part number, by its prefix, as each maker's own data sheet or DigiKey's record of the
# part names it (read 2026-12-20 and 2026-12-21). The first prefix that matches wins.
MAKERS = (
    ("GCM", "Murata Electronics"), ("GRM", "Murata Electronics"), ("ZRB", "Murata Electronics"),
    ("LQM", "Murata Electronics"), ("C0603C", "KEMET"), ("KAM05", "KYOCERA AVX"), ("RC0", "YAGEO"),
    ("RC2010", "YAGEO"), ("RC1206", "YAGEO"), ("ERA-", "Panasonic Electronic Components"),
    ("EEE-", "Panasonic Electronic Components"), ("EEU-", "Panasonic Electronic Components"),
    ("ECE-", "Panasonic Electronic Components"), ("HRG3216", "Susumu"),
    ("ADS8588S", "Texas Instruments"), ("TPS", "Texas Instruments"), ("INA181", "Texas Instruments"),
    ("OPA2197", "Texas Instruments"), ("TLV3502", "Texas Instruments"), ("TLV9024", "Texas Instruments"), ("ESD2CAN24", "Texas Instruments"),
    ("LM74700", "Texas Instruments"), ("OPT4001", "Texas Instruments"), ("TLA2024", "Texas Instruments"), ("HDC3120", "Texas Instruments"), ("1512S08", "THAT Corporation"),
    ("ABM8-", "Abracon"), ("AOTA-", "Abracon"), ("AFBR-", "Broadcom"), ("HFBR-", "Broadcom"),
    ("APT1608", "Kingbright"), ("B6252HB", "Amphenol RF"), ("RJHSE", "Amphenol ICC"),
    ("B82462", "TDK Electronics"), ("DFLS140", "Diodes Incorporated"), ("MBR0520", "onsemi"),
    ("SMBJ12A-E3", "Vishay General Semiconductor"), ("1N4148W-7", "Diodes Incorporated"),
    ("BAT54S-7", "Diodes Incorporated"), ("1N4004GP", "Vishay General Semiconductor"),
    ("IRLML0030", "Infineon Technologies"), ("MCP4728", "Microchip Technology"), ("NC3FAAH2", "Neutrik"),
    ("PCA9615", "NXP Semiconductors"), ("RP2354A", "Raspberry Pi"), ("SC1631", "Raspberry Pi"), ("SRP3212A", "Bourns"),
    ("USBLC6", "STMicroelectronics"), ("B4B-XH", "JST"), ("SM03B-SRSS", "JST"), ("BM09B-GHS", "JST"),
    ("SM02B-GHS", "JST"), ("SM03B-GHS", "JST"), ("SM04B-GHS", "JST"), ("SM04B-SRSS", "JST"),
    ("USB4105", "GCT"), ("61301221121", "Wurth Elektronik"), ("8652505", "Wurth Elektronik"), ("KMR2", "C&K"), ("CHS-01", "Nidec Components"),
)


def manufacturer(mpn: str) -> str:
    """The maker of `mpn` (MAKERS); a part number no prefix names is a mistake, not a blank."""
    for prefix, maker in MAKERS:
        if mpn.startswith(prefix):
            return maker
    raise KeyError(f"{mpn}: no maker in hub_common.MAKERS")


# -- the hub's passives' part numbers (Task 15e, review M-10) --------------------------------------
# Every fitted resistor, capacitor and inductor on the hub (and, since review 3, the ambient sensor's
# board) carries a manufacturer's part number, read from DigiKey's product records on 2026-12-20
# (each "Active"): a sheet names one only where the
# part is special (the switchers' inductors). Resistors: Yageo RC series, 1 % thick film (a 1 % part
# where the sheet asks no tolerance); 0.1 %: Panasonic ERA-3AEB thin film. Capacitors: Murata GCM/GRM
# X7R or C0G (KEMET C0G below 10 pF and at 10 pF and 47 pF, Murata's being "not for new designs"),
# each rated above its highest net (25 V or 50 V on the +-14 V and pack nets). The two that had no
# orderable part (the P12 feed resistors and CG) have one since review 3's BL-1, below.
PASSIVE_SYMBOLS = ("R", "C", "C_Polarized", "L")
_YAGEO = {"Resistor_SMD:R_0603_1608Metric": "RC0603FR-07{}L", "Resistor_SMD:R_0402_1005Metric": "RC0402FR-07{}L"}
_PRECISE = {("10.2k", "Resistor_SMD:R_0603_1608Metric"): "ERA-3AEB1022V",
            ("14.7k", "Resistor_SMD:R_0603_1608Metric"): "ERA-3AEB1472V",
            ("49.9k", "Resistor_SMD:R_0603_1608Metric"): "ERA-3AEB4992V",
            ("150", "Resistor_SMD:R_0603_1608Metric"): "ERA-3AEB151V",
            # The P12 feed, two in series a leg (Task 15h): Susumu HRG3216P (thin film, 0.1 %, 1.0 W to
            # 70 C, 200 V; Susumu HRG series catalog pp. 31-32, read 2026-12-21), DigiKey "Active", 750 in
            # stock on 2026-12-21. A pin driven to -15 V puts 0.52 W in each (ARITH);
            # review 3's 1/4 W RG3216P took that leg's 1.04 W only for its 5 s overload rating.
            ("340", "Resistor_SMD:R_1206_3216Metric"): "HRG3216P-3400-B-T1"}
_OTHER_R = {("43", "Resistor_SMD:R_2010_5025Metric"): "RC2010FK-0743RL",
            # the booth's two (design 5.6): the lever's supply resistor, 0.37 W with its cable shorted (ARITH) of
            # the 2010's 0.75; the button's pull-up, 0.15 W at -15 V of the 1206's 0.25
            ("390", "Resistor_SMD:R_2010_5025Metric"): "RC2010FK-07390RL",
            ("2.2k", "Resistor_SMD:R_1206_3216Metric"): "RC1206FR-072K2L",
            ("1.4k", "Resistor_SMD:R_1206_3216Metric"): "RC1206FR-071K4L"}
_CAPS = {
    ("100n", "Capacitor_SMD:C_0603_1608Metric"): "GCM188R71H104KA57D",
    ("100n", "Capacitor_SMD:C_0402_1005Metric"): "GRM155R71C104KA88D",
    ("10n", "Capacitor_SMD:C_0603_1608Metric"): "GCM188R71H103KA37D",
    ("4.7n", "Capacitor_SMD:C_0603_1608Metric"): "GCM188R71H472KA37D",
    ("220n", "Capacitor_SMD:C_0603_1608Metric"): "GRM188R71H224KAC4D",
    ("1u", "Capacitor_SMD:C_0603_1608Metric"): "GCM188R71E105KA64D",
    ("1u", "Capacitor_SMD:C_0805_2012Metric"): "GCM21BR71H105KA03L",
    ("1u", "Capacitor_SMD:C_0402_1005Metric"): "KAM05CR71A105KH",  # KYOCERA AVX data sheet (2023-12-19): 0402, X7R, 10 V, 1.0 x 0.5 mm
    ("4.7u", "Capacitor_SMD:C_0402_1005Metric"): "ZRB15XR61A475ME01D",
    ("4.7u", "wl-xmultitap:C_0402_1005Metric_RPiWide"): "ZRB15XR61A475ME01D",
    ("4.7u", "Capacitor_SMD:C_0805_2012Metric"): "GRM21BR71C475KE51L",
    ("10u", "Capacitor_SMD:C_0805_2012Metric"): "GRM21BZ71C106KE15L",
    ("4.7u 25V", "Capacitor_SMD:C_1206_3216Metric"): "GCM31CR71E475KA55K",
    ("10u 25V", "Capacitor_SMD:C_1206_3216Metric"): "GRM31CR71E106KA12L",
    ("22u 10V", "Capacitor_SMD:C_1210_3225Metric"): "GCM32ER71A226KE12L",
    ("6.8p", "Capacitor_SMD:C_0603_1608Metric"): "C0603C689D5GACTU",
    ("7.5p", "Capacitor_SMD:C_0603_1608Metric"): "C0603C759D5GACTU",
    ("10p", "Capacitor_SMD:C_0603_1608Metric"): "C0603C100J5GACTU",
    ("15p", "Capacitor_SMD:C_0402_1005Metric"): "GRM1555C1H150JA01D",
    ("47p", "Capacitor_SMD:C_0603_1608Metric"): "C0603C470J5GACTU",
    # 100 pF (Task 15j): GCM1885C1H101JA16D, C0G, 5 %, 50 V; DigiKey "Active", 2026-12-23
    ("100p", "Capacitor_SMD:C_0603_1608Metric"): "GCM1885C1H101JA16D",
    ("470p", "Capacitor_SMD:C_0603_1608Metric"): "GCM1885C1H471JA16D",
    ("1n", "Capacitor_SMD:C_0603_1608Metric"): "GCM1885C1H102JA16D",
    ("2.2n", "Capacitor_SMD:C_0603_1608Metric"): "GCM1885C1H222JA16D",
    ("3.3n", "Capacitor_SMD:C_0603_1608Metric"): "GCM1885C1H332JA16D",
    ("150n", "Capacitor_SMD:C_1206_3216Metric"): "GRM31C5C1H154JE02L",
    ("470u 25V", "Capacitor_THT:CP_Radial_D10.0mm_P5.00mm"): "EEU-FR1E471",
    # Review 4, I-1: the mics' coupling capacitors, bipolar. Wurth WCAP-ASNP 865250543005 (data sheet
    # revision 002.000, 2022-06-03, status Valid): 22 uF +-20 %, 35 V, 6.3 x 5.5 mm; DigiKey "Active",
    # 20,819 in stock on 2026-12-23.
    ("22u 35V bipolar", "wl-xmultitap:C_Wurth_WCAP-ASNP_6.3x5.5"): "865250543005",
    # Review 3, BL-1: THAT's CG, a bipolar electrolytic. Panasonic SU ECE-A1AN471U, 470 uF +-20 %, 10 V,
    # bipolar, 10 x 16 mm radial on 5.0 mm, DigiKey "Active", 455 in stock on 2026-12-21.
    ("470u 10V bipolar", "Capacitor_THT:C_Radial_D10.0mm_H16.0mm_P5.00mm"): "ECE-A1AN471U",
}
# Each inductor on its maker's land pattern (hardware review 2, B-1; XH-023): L101 on Bourns' (hub_lib),
# the link filters' LQM21PN on the stock 0805 (1.25 mm between 0.875 x 1.2 mm pads, 3.0 mm overall),
# which is Murata's "recommended land dimensions" (1.2 mm between, 3.0 to 4.0 mm overall, 1.0 mm wide;
# LQM21PN_C0 reference specification JELF243B_0014R-01, section 12.1).
_INDUCTORS = {("2.2u", "wl-xmultitap:L_Bourns_SRP3212A"): "SRP3212A-2R2M",
              ("1u", "Inductor_SMD:L_0805_2012Metric"): "LQM21PN1R0MC0D"}


def _r_code(value: str) -> str:
    """Yageo's resistance code: 10 -> 10R, 2.2k -> 2K2, 10k -> 10K, 1.21M -> 1M21."""
    for unit in ("k", "M"):
        if value.endswith(unit) or unit in value:
            a, _, b = value.partition(unit)
            return a.replace(".", unit.upper()) + b if "." in a else a + unit.upper() + b
    return value.replace(".", "R") if "." in value else value + "R"


def passive_mpn(sym: str, value: str, footprint: str, props: dict[str, str]) -> str:
    """The part number of a hub passive (above); a passive not in the tables is a mistake."""
    if sym == "R":
        if props.get("Tolerance") == "0.1%":
            return _PRECISE[(value, footprint)]
        if (value, footprint) in _OTHER_R:
            return _OTHER_R[(value, footprint)]
        return _YAGEO[footprint].format(_r_code(value))
    if sym in ("C", "C_Polarized"):
        return _CAPS[(value, footprint)]
    return _INDUCTORS[(value, footprint)]
