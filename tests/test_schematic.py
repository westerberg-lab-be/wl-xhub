"""The hub's schematic and the stand-in's adapter, read the way KiCad reads them (Task 12).

Everything here asks `kicad-cli` for the facts: the electrical rules check as JSON, and the netlist
KiCad itself builds from the generated files (`sch export netlist`, its own s-expression format).
Nothing reads the .kicad_sch text with a pattern: a sheet KiCad cannot find is reported by it as an
empty sheet with no violations (wl-sync found this), so every check below also counts what KiCad
saw: the sheets, the symbols on each, the nets.

The pin tables in docs/hardware/parts.md are the data sheets' tables as read; the symbols are
hardware/gen/hub_lib.py's (or KiCad's own); the footprints are KiCad's (or hub_lib.py's). Each pair
is held to the third.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HUB = ROOT / "hardware" / "hub" / "hub.kicad_sch"
STANDIN = ROOT / "hardware" / "standin" / "standin.kicad_sch"
PINMAP = ROOT / "hardware" / "hub" / "pinmap.toml"
PARTS_MD = ROOT / "docs" / "hardware" / "parts.md"
LOCAL_FP = ROOT / "hardware" / "lib"

# Each project's sheets: the root first, then each child by its file. A child KiCad cannot open
# would still pass ERC, so each is required by name and must hold at least one symbol.
SHEETS = {
    "hub": ["hub.kicad_sch", "power.kicad_sch", "mcu.kicad_sch", "adc.kicad_sch", "link.kicad_sch",
            "edges.kicad_sch", "panel.kicad_sch"],
    "standin": ["standin.kicad_sch"],
}
PROJECTS = {"hub": HUB, "standin": STANDIN}

DRIVING = {"output", "bidirectional", "tri_state", "power_out", "open_collector", "open_emitter"}

pytestmark = pytest.mark.kicad


# --------------------------------------------------------------------------------------------------
# A small s-expression reader for KiCad's own output (netlist and footprint files)
# --------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse_sexpr(text: str):
    stack: list[list] = [[]]
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"cannot read s-expression at {pos}: {text[pos:pos + 40]!r}")
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(re.sub(r"\\(.)", r"\1", m.group(3)))
        else:
            stack[-1].append(m.group(4))
    assert len(stack) == 1 and len(stack[0]) == 1, "unbalanced s-expression"
    return stack[0][0]


def children(node, key: str) -> list:
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == key]


def child(node, key: str):
    found = children(node, key)
    assert len(found) == 1, f"expected one ({key} ...) in ({node[0]} ...), found {len(found)}"
    return found[0]


def value(node, key: str) -> str:
    return child(node, key)[1]


class Netlist:
    def __init__(self, tree):
        self.parts = {}  # ref -> {"value", "footprint", "lib", "part", "sheet", "fields"}
        for comp in children(child(tree, "components"), "comp"):
            ref = value(comp, "ref")
            src = child(comp, "libsource")
            fields = {}
            for f in children(child(comp, "fields"), "field") if children(comp, "fields") else []:
                fields[value(f, "name")] = f[2] if len(f) > 2 and isinstance(f[2], str) else ""
            self.parts[ref] = {
                "value": value(comp, "value"),
                "footprint": value(comp, "footprint") if children(comp, "footprint") else "",
                "lib": value(src, "lib"),
                "part": value(src, "part"),
                "sheet": value(child(comp, "sheetpath"), "names"),
                "fields": fields,
            }
        self.libpins = {}  # (lib, part) -> {num: (name, type)}
        for lp in children(child(tree, "libparts"), "libpart"):
            pins = {}
            if children(lp, "pins"):
                for p in children(child(lp, "pins"), "pin"):
                    pins[value(p, "num")] = (value(p, "name"), value(p, "type"))
            self.libpins[(value(lp, "lib"), value(lp, "part"))] = pins
        self.nets = {}  # name -> [(ref, pin, pinfunction, pintype)]
        for net in children(child(tree, "nets"), "net"):
            nodes = []
            for n in children(net, "node"):
                # The pin's name from its symbol (the node's own "pinfunction" appends the number).
                ref, pin = value(n, "ref"), value(n, "pin")
                d = self.parts[ref]
                func = self.libpins[(d["lib"], d["part"])].get(pin, ("", ""))[0]
                nodes.append((ref, pin, func, value(n, "pintype")))
            self.nets[value(net, "name")] = nodes
        self.sheets = [value(child(s, "title_block"), "source") for s in children(child(tree, "design"), "sheet")]
        self.pin_net = {(r, p): name for name, nodes in self.nets.items() for r, p, _, _ in nodes}

    def refs_of(self, part: str) -> list[str]:
        return sorted(r for r, d in self.parts.items() if d["part"] == part)

    def net_of(self, ref: str, pin: str) -> str:
        return self.pin_net[(ref, pin)]

    def pins_of(self, ref: str) -> dict[str, tuple[str, str]]:
        d = self.parts[ref]
        return self.libpins[(d["lib"], d["part"])]


def _kicad(*args: str) -> None:
    subprocess.run(["kicad-cli", *args], check=True, capture_output=True, text=True)


@pytest.fixture(scope="module")
def netlists(tmp_path_factory) -> dict[str, Netlist]:
    out = {}
    for name, sch in PROJECTS.items():
        path = tmp_path_factory.mktemp("net") / f"{name}.net"
        _kicad("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(path), str(sch))
        out[name] = Netlist(parse_sexpr(path.read_text()))
    return out


# --------------------------------------------------------------------------------------------------
# The electrical rules check
# --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("project", sorted(PROJECTS))
def test_erc_is_clean(project, netlists, tmp_path):
    report = tmp_path / "erc.json"
    _kicad("sch", "erc", "--format", "json", "--severity-all", "-o", str(report), str(PROJECTS[project]))
    erc = json.loads(report.read_text())
    errors = [(s["path"], v["description"], [i.get("description") for i in v.get("items", [])])
              for s in erc["sheets"] for v in s["violations"] if v["severity"] == "error"]
    assert errors == [], f"{len(errors)} ERC errors: {errors[:10]}"
    # The parser saw every sheet, and something on each.
    assert len(erc["sheets"]) == len(SHEETS[project])
    net = netlists[project]
    assert sorted(net.sheets) == sorted(SHEETS[project])
    assert len(net.parts) > 0
    on_sheet = {d["sheet"] for d in net.parts.values()}
    want = {f"/{Path(f).stem}/" for f in SHEETS[project][1:]} or {"/"}
    assert want <= on_sheet, f"sheets holding no symbol: {sorted(want - on_sheet)}"


# --------------------------------------------------------------------------------------------------
# The MCU's pin map
# --------------------------------------------------------------------------------------------------

def _gpio_pin(pins: dict, n: int) -> str:
    found = [num for num, (name, _) in pins.items() if re.fullmatch(rf"GPIO{n}(?:[/_]ADC\d)?", name)]
    assert len(found) == 1, f"GPIO{n}: {found}"
    return found[0]


def test_pinmap_matches_the_netlist(netlists):
    net = netlists["hub"]
    pm = tomllib.loads(PINMAP.read_text())
    mcu = pm["mcu"]["ref"]
    assert net.parts[mcu]["part"] == pm["mcu"]["part"]
    pins = net.pins_of(mcu)
    mcu_nets: dict[str, set[str]] = {}
    for (ref, pin), name in net.pin_net.items():
        if ref == mcu and not name.startswith("unconnected-"):
            mcu_nets.setdefault(name, set()).add(pin)
    listed = set()
    for name, n in pm["gpio"].items():
        pin = _gpio_pin(pins, n)
        assert net.net_of(mcu, pin) == name, f"{name}: GPIO{n} (pin {pin}) is on {net.net_of(mcu, pin)}"
        assert mcu_nets[name] == {pin}, f"{name}: MCU pins {sorted(mcu_nets[name])}"
        listed.add(name)
    for name, want in pm["fixed"].items():
        assert mcu_nets.get(name) == {str(p) for p in want}, f"{name}: {sorted(mcu_nets.get(name, ()))}"
        listed.add(name)
    assert set(mcu_nets) == listed, f"MCU nets not in pinmap.toml: {sorted(set(mcu_nets) - listed)}"
    # The ADC's channels, by link channel number (design section 6): each on its AIN_nP pin.
    adc = pm["adc"]["ref"]
    adc_pins = net.pins_of(adc)
    for ch, name in pm["adc"]["channels"].items():
        want = f"AIN_{pm['adc']['input'][ch]}P"
        pin = [num for num, (pname, _) in adc_pins.items() if pname == want]
        assert len(pin) == 1 and net.net_of(adc, pin[0]) == name, f"channel {ch}: {want} is not on {name}"


# --------------------------------------------------------------------------------------------------
# The edges and CONVST
# --------------------------------------------------------------------------------------------------

def _others(net: Netlist, name: str, ref: str, pin: str) -> list[tuple]:
    return [n for n in net.nets[name] if (n[0], n[1]) != (ref, pin)]


def test_edge_transmitters_are_driven_only_by_comparators(netlists):
    net = netlists["hub"]
    txs = net.refs_of("HFBR-1414TZ")
    assert len(txs) == 2
    comparator_outputs = set()
    for tx in txs:
        # The LED's cathode goes to one FET's drain and nothing else.
        cathode = _others(net, net.net_of(tx, "3"), tx, "3")
        assert len(cathode) == 1, f"{tx} cathode: {cathode}"
        fet, dpin = cathode[0][:2]
        assert net.parts[fet]["part"] == "IRLML0030" and dpin == "3", cathode
        assert net.net_of(fet, "2") == "GND"
        # The anode: the three anode pins and one resistor, whose far end is +5V0.
        anode = net.net_of(tx, "2")
        assert {net.net_of(tx, p) for p in ("2", "6", "7")} == {anode}
        resistors = [n for n in net.nets[anode] if n[0] != tx]
        assert len(resistors) == 1 and net.parts[resistors[0][0]]["lib"] == "Device", resistors
        r, rpin = resistors[0][:2]
        assert net.net_of(r, "1" if rpin == "2" else "2") == "+5V0"
        # The FET's gate: one comparator output, and resistors either to GND (the pull-down) or back to
        # that comparator's own +IN (the hysteresis); no other pin at all.
        gate = net.net_of(fet, "1")
        others = _others(net, gate, fet, "1")
        drivers = [(ref, func) for ref, _, func, _ in others if net.parts[ref]["part"] == "TLV3502"]
        assert len(drivers) == 1 and drivers[0][1] in ("OUT_A", "OUT_B"), f"{gate}: drivers {drivers}"
        cmp_ref, out = drivers[0]
        plus = [num for num, (name, _) in net.pins_of(cmp_ref).items() if name == "+IN_" + out[-1]]
        allowed = {"GND", net.net_of(cmp_ref, plus[0])}
        for ref, pin, func, _ in others:
            if ref == cmp_ref:
                continue
            assert net.parts[ref]["part"] == "R", f"{gate}: {ref} ({net.parts[ref]['part']}) pin {pin}"
            far = net.net_of(ref, "1" if pin == "2" else "2")
            assert far in allowed, f"{ref} joins {gate} to {far}"
        comparator_outputs.add(drivers[0])
    assert len(comparator_outputs) == 2


def test_convst_has_one_driver(netlists):
    net = netlists["hub"]
    pm = tomllib.loads(PINMAP.read_text())
    mcu = pm["mcu"]["ref"]
    nodes = net.nets["CONVST"]
    drivers = [(r, p) for r, p, _, t in nodes if t in DRIVING]
    assert drivers == [(mcu, _gpio_pin(net.pins_of(mcu), pm["gpio"]["CONVST"]))], drivers
    adc = pm["adc"]["ref"]
    assert {f for r, _, f, _ in nodes if r == adc} == {"CONVSTA", "CONVSTB"}


# --------------------------------------------------------------------------------------------------
# Symbols, footprints and the data sheets' pin tables
# --------------------------------------------------------------------------------------------------

CHECKED_PARTS = ["ADS8588S", "RP2354A", "AFBR-1624Z", "AFBR-2624Z", "HFBR-1414TZ", "HFBR-2412TZ", "LM74700"]


def _footprint_dirs() -> list[Path]:
    dirs = [Path(os.environ[v]) for v in ("KICAD10_FOOTPRINT_DIR", "KICAD_FOOTPRINT_DIR") if os.environ.get(v)]
    dirs += [Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints"),
             Path("/usr/share/kicad/footprints"), Path("/usr/local/share/kicad/footprints")]
    return dirs


def footprint_pads(fp: str) -> set[str]:
    lib, name = fp.split(":")
    roots = [LOCAL_FP] if lib == "wl-xhub" else _footprint_dirs()
    for root in roots:
        path = root / f"{lib}.pretty" / f"{name}.kicad_mod"
        if path.exists():
            tree = parse_sexpr(path.read_text())
            return {p[1] for p in children(tree, "pad") if p[1] != ""}
    raise FileNotFoundError(f"{fp} not found in {roots}")


def _norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9+-]", "", name.replace("~{", "").replace("}", "").replace("−", "-").upper())


def parts_md_pin_tables() -> dict[str, dict[str, str]]:
    tables, current = {}, None
    for line in PARTS_MD.read_text().splitlines():
        m = re.match(r"#### Pins: (\S+)", line)
        if m:
            current = tables.setdefault(m.group(1), {})
            continue
        if current is not None:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if line.startswith("|") and cells[0].isalnum() and cells[0] != "Pin":
                assert cells[0] not in current, f"pin {cells[0]} listed twice"
                current[cells[0]] = cells[1]
            elif not line.startswith("|") and current:
                current = None
    return tables


def test_symbol_pins_match_footprint_pads(netlists):
    tables = parts_md_pin_tables()
    seen = set()
    for net in netlists.values():
        for ref, d in net.parts.items():
            if d["part"] not in CHECKED_PARTS:
                continue
            seen.add(d["part"])
            pins = net.pins_of(ref)
            pads = footprint_pads(d["footprint"])
            assert set(pins) == pads, f"{ref} {d['part']}: symbol {sorted(set(pins) - pads)}, pads {sorted(pads - set(pins))}"
            table = tables[d["part"]]
            assert set(table) == set(pins), f"{d['part']}: parts.md {sorted(set(table) ^ set(pins))}"
            for num, (name, _) in pins.items():
                assert _norm(name) == _norm(table[num]), f"{d['part']} pin {num}: symbol {name!r}, parts.md {table[num]!r}"
    assert seen == set(CHECKED_PARTS), f"not drawn: {sorted(set(CHECKED_PARTS) - seen)}"


# --------------------------------------------------------------------------------------------------
# No light but the rear status LED (design section 10)
# --------------------------------------------------------------------------------------------------

def _is_led(d: dict) -> bool:
    return (d["lib"] == "Device" and d["part"].startswith("LED")) or d["footprint"].startswith(("LED_SMD:", "LED_THT:"))


def test_no_led_but_the_rear_status_led(netlists):
    net = netlists["hub"]
    leds = [r for r, d in net.parts.items() if _is_led(d)]
    assert len(leds) == 1, f"LEDs: {leds}"
    led = leds[0]
    assert net.parts[led]["fields"].get("Function") == "rear status"
    # One switch in its path, and opening it leaves the LED with no return: K -> switch -> GND.
    switches = set()
    for pin in net.pins_of(led):
        for ref, _, _, _ in _others(net, net.net_of(led, pin), led, pin):
            if net.parts[ref]["part"].startswith("SW_"):
                switches.add(ref)
    assert len(switches) == 1, f"switches beside {led}: {sorted(switches)}"
    sw = switches.pop()
    sw_nets = {net.net_of(sw, p) for p in net.pins_of(sw)}
    assert net.net_of(led, "1") in sw_nets and "GND" in sw_nets
    assert net.net_of(led, "1") != "GND"


# --------------------------------------------------------------------------------------------------
# The generated files are the generator's
# --------------------------------------------------------------------------------------------------

def test_generated_files_are_current():
    run = subprocess.run([sys.executable, str(ROOT / "hardware" / "gen" / "gen_hub.py"), "--check"],
                         capture_output=True, text=True)
    assert run.returncode == 0, run.stdout + run.stderr
