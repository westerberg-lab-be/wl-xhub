"""The hub's schematic, the stand-in's adapter and the ambient sensor's board, read the way KiCad
reads them (Tasks 12 and 13).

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
AMB = ROOT / "hardware" / "amb" / "amb.kicad_sch"
PINMAP = ROOT / "hardware" / "hub" / "pinmap.toml"
PARTS_MD = ROOT / "docs" / "hardware" / "parts.md"
LOCAL_FP = ROOT / "hardware" / "lib"

# Each project's sheets: the root first, then each child by its file. A child KiCad cannot open
# would still pass ERC, so each is required by name and must hold at least one symbol.
SHEETS = {
    "hub": ["hub.kicad_sch", "power.kicad_sch", "mcu.kicad_sch", "adc.kicad_sch", "link.kicad_sch",
            "edges.kicad_sch", "panel.kicad_sch", "mics.kicad_sch", "analog.kicad_sch", "booth.kicad_sch",
            "ambient.kicad_sch"],
    "standin": ["standin.kicad_sch"],
    "amb": ["amb.kicad_sch"],
}
PROJECTS = {"hub": HUB, "standin": STANDIN, "amb": AMB}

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

CHECKED_PARTS = ["ADS8588S", "RP2354A", "AFBR-1624Z", "AFBR-2624Z", "HFBR-1414TZ", "HFBR-2412TZ", "LM74700",
                 "OPA2197", "THAT1512", "INA181", "TPS2553", "ESD2CAN24", "OPT4001", "PCA9615DP"]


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


# --------------------------------------------------------------------------------------------------
# The front ends (Task 13; design section 5)
# --------------------------------------------------------------------------------------------------

GROUNDS = {"AGND", "GND", "CASE"}
RAILS = GROUNDS | {"+5V0", "+3V3", "+12V_A", "-12V_A", "+12V_PH", "+5V_A", "+14V", "-14V"}
ANALOG_SHEETS = ("/mics/", "/analog/", "/booth/")
FRONT_END_SHEETS = ANALOG_SHEETS + ("/ambient/",)


def ohms(text: str) -> float:
    """A drawn value as a number: "2.15k", "1M", "470u 6.3V", "10p"."""
    scale = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6}
    t = text.split()[0]
    return float(t[:-1]) * scale[t[-1]] if t[-1] in scale else float(t)


def _two(net: Netlist, ref: str, pin: str) -> str:
    """The net at the other end of a two-pin part."""
    return net.net_of(ref, "1" if pin == "2" else "2")


def _on(net: Netlist, name: str, part: str) -> list[tuple]:
    return [n for n in net.nets.get(name, []) if net.parts[n[0]]["part"] == part]


def _resistors(net: Netlist, name: str) -> list[tuple[str, float, str]]:
    """(ref, ohms, far net) for each fitted resistor on a net."""
    return [(r, ohms(net.parts[r]["value"]), _two(net, r, p)) for r, p, _, _ in _on(net, name, "R")
            if net.parts[r]["value"] != "DNP"]


def _connectors(net: Netlist, sheets=FRONT_END_SHEETS) -> list[str]:
    return sorted(r for r, d in net.parts.items() if r.startswith("J") and d["sheet"] in sheets)


def _function(net: Netlist, ref: str) -> str:
    return net.parts[ref]["fields"].get("Function", "")


def _connector(net: Netlist, function: str) -> str:
    found = [r for r in _connectors(net) if _function(net, r) == function]
    assert len(found) == 1, f"connectors for {function!r}: {found}"
    return found[0]


def _follower(net: Netlist, plus_net: str) -> str:
    """The output net of the one OPA2197 follower whose + input is plus_net, the net's only other node."""
    plus = [(r, f) for r, _, f, _ in net.nets[plus_net] if net.parts[r]["part"] == "OPA2197"]
    assert len(plus) == 1 and plus[0][1].startswith("+IN_"), f"{plus_net}: {plus}"
    ref, unit = plus[0][0], plus[0][1][-1]
    pins = {name: num for num, (name, _) in net.pins_of(ref).items()}
    out = net.net_of(ref, pins["OUT_" + unit])
    assert net.net_of(ref, pins["-IN_" + unit]) == out, f"{ref} unit {unit} is not a follower"
    return out


def _single_ended_front_end(net: Netlist, inp: str) -> dict:
    """The joystick's front end from its connector net: what loads it, the series resistor, the follower."""
    loads = _resistors(net, inp)
    to_ground = [(v, far) for _, v, far in loads if far in GROUNDS]
    series = [(v, far) for _, v, far in loads if far not in RAILS]
    assert len(series) == 1, f"{inp}: series resistors {series}"
    others = [n for n in net.nets[series[0][1]] if net.parts[n[0]]["part"] != "R"]
    out = _follower(net, series[0][1])
    return {"to_ground": sorted(to_ground), "series": series[0][0], "into": len(others),
            "out": out, "out_parts": sorted(net.parts[r]["part"] for r, _, _, _ in net.nets[out]
                                            if net.parts[r]["part"] not in ("OPA2197", "ADS8588S"))}


def test_shook_has_1M_pulldown_and_one_load(netlists):
    net = netlists["hub"]
    j = _connector(net, "Shook")
    inp = net.net_of(j, "1")
    assert net.net_of(j, "2") == "AGND"
    fe = _single_ended_front_end(net, inp)
    # Its loads: the 1 MOhm to AGND, and a follower's + input behind a series resistor; a resistor
    # into a high-impedance input draws nothing. Besides those, only the ESD diode.
    assert fe["to_ground"] == [(1e6, "AGND")], fe
    assert fe["into"] == 1, fe
    kinds = sorted(net.parts[r]["part"] for r, _, _, _ in net.nets[inp])
    assert kinds == ["Conn_Coaxial", "ESD2CAN24", "R", "R"], kinds
    # The follower drives the first-order filter, whose capacitor is the ADC's input's only other load.
    rs = [(v, far) for _, v, far in _resistors(net, fe["out"])]
    assert len(rs) == 1 and rs[0][1] == "ADC_SHOOK", rs
    caps = [_two(net, r, p) for r, p, _, _ in _on(net, "ADC_SHOOK", "C")]
    assert caps == ["AGND"], caps
    pm = tomllib.loads(PINMAP.read_text())
    assert pm["adc"]["channels"]["2"] == "ADC_SHOOK"


def _tias(net: Netlist) -> dict[str, str]:
    """TIA output net -> its summing junction: an OPA2197 unit whose output returns to its - input
    through a resistor and a capacitor, with its + input on AGND."""
    found = {}
    for ref in net.refs_of("OPA2197"):
        pins = {name: num for num, (name, _) in net.pins_of(ref).items()}
        for u in "AB":
            out, minus = net.net_of(ref, pins["OUT_" + u]), net.net_of(ref, pins["-IN_" + u])
            if out == minus or net.net_of(ref, pins["+IN_" + u]) != "AGND":
                continue
            rf = [r for r, _, far in _resistors(net, out) if far == minus]
            cf = [r for r, p, _, _ in _on(net, out, "C") if _two(net, r, p) == minus]
            if rf and cf:
                found[out] = minus
    return found


def test_comparator_watches_the_tia_before_the_filter(netlists):
    net = netlists["hub"]
    tias = _tias(net)
    assert len(tias) == 2, f"TIAs: {sorted(tias)}"
    pm = tomllib.loads(PINMAP.read_text())
    adc_nets = set(pm["adc"]["channels"].values())
    watched = set()
    for cmp_ref in net.refs_of("TLV3502"):
        for num, (name, _) in net.pins_of(cmp_ref).items():
            if not name.startswith("+IN"):
                continue
            node = net.net_of(cmp_ref, num)
            # The comparator's input divider: its upper resistor's far end is a TIA's output itself.
            sources = [far for _, _, far in _resistors(net, node) if far in tias]
            assert len(sources) == 1, f"{cmp_ref} {name} on {node}: fed from {sources}, not one TIA output"
            # Only the 100 pF against the clock lines' kicks (Task 15j): through the divider's 6 kohm it
            # delays an edge by under a microsecond (design section 5.4), where the filter would by 10.
            caps = [r for r, _, _, _ in _on(net, node, "C")]
            assert [net.parts[r]["value"] for r in caps] == ["100p"] and _two(net, caps[0], "1") in (node, "GND")
            (_, r_top, _), = [x for x in _resistors(net, node) if x[2] in tias]
            (_, r_low, _), = [x for x in _resistors(net, node) if x[2] in ("AGND", "GND")] or [(0, float("inf"), 0)]
            assert 1 / (1 / r_top + 1 / r_low) * (100e-12 + 10e-12) < 1e-6, node
            watched.add(sources[0])
    assert watched == set(tias), f"TIAs no comparator watches: {sorted(set(tias) - watched)}"
    for out in tias:
        assert out not in adc_nets, f"{out} goes straight to the ADC, unfiltered"
        # The ADC sees it only through the filter: a resistor, a second, and the follower driving the ADC.
        nxt = [far for _, _, far in _resistors(net, out) if far != tias[out] and not _on(net, far, "TLV3502")]
        assert len(nxt) == 1, f"{out}: {nxt}"
        plus = [far for _, _, far in _resistors(net, nxt[0]) if far != out]
        assert len(plus) == 1, f"{nxt[0]}: {plus}"
        assert _follower(net, plus[0]) in adc_nets, f"{out}'s filter does not reach the ADC"


def test_every_analog_connector_is_protected(netlists):
    net = netlists["hub"]
    checked = 0
    for j in _connectors(net):
        analog = net.parts[j]["sheet"] in ANALOG_SHEETS
        for pin in net.pins_of(j):
            name = net.net_of(j, pin)
            if name in GROUNDS or name.startswith("unconnected-"):
                continue
            checked += 1
            # ESD: a diode at the connector, on the net itself.
            assert _on(net, name, "ESD2CAN24"), f"{j} pin {pin} ({name}): no ESD diode"
            if not analog:
                continue
            # +-15 V: walk from the connector through resistors under 1 kOhm and through capacitors;
            # an IC pin reached that way must be one that is meant to take it.
            seen, todo = {name}, [(name, False)]
            while todo:
                here, blocked = todo.pop()
                for ref, p, func, _ in net.nets[here]:
                    part = net.parts[ref]["part"]
                    if part in ("R", "C", "CP", "C_Polarized"):
                        far = _two(net, ref, p)
                        if far in RAILS or far in seen:
                            continue
                        if part == "R" and net.parts[ref]["value"] != "DNP" and ohms(net.parts[ref]["value"]) >= 1e3:
                            continue  # current-limited from here on
                        seen.add(far)
                        todo.append((far, blocked or part != "R"))
                    elif part in ("ESD2CAN24", "D", "BAT54S") or ref == j:
                        continue
                    elif part == "TestPoint":  # a bare pad for a probe (Task 15e, M-7): no part to harm
                        continue
                    elif part == "D_Schottky":  # the feed's clamp from AGND (review 4, I-1), nothing else
                        assert func == "K" and _two(net, ref, p) == "AGND", f"{name}: {ref} {func} on {here}"
                    elif part == "TPS2553":
                        assert func == "OUT", f"{name}: {ref} {func}"  # the current-limited supply itself
                    elif part == "INA181":
                        # The phantom sense: its input sits on the feed's node, held to +12V_PH by the shunt.
                        shunt = [v for _, v, far in _resistors(net, here) if far == "+12V_PH"]
                        assert shunt and shunt[0] <= 10, f"{name}: {ref} on {here}"
                    elif part == "THAT1512":
                        # Behind the blocking capacitor, with THAT's clamps to both supplies (600031 Fig. 5).
                        diodes = [_two(net, r, pp) for r, pp, _, _ in _on(net, here, "D")]
                        assert blocked and {"+12V_A", "-12V_A"} <= set(diodes), f"{here}: clamps {diodes}"
                    else:
                        raise AssertionError(f"{j} pin {pin} ({name}) reaches {ref} {part} {func} on {here} unprotected")
    assert checked >= 14, checked


def test_xlr_pin1_and_bnc_shells_meet_the_star_point(netlists):
    net = netlists["hub"]
    xlrs = net.refs_of("XLR3_Ground")
    bncs = net.refs_of("Conn_Coaxial")
    assert len(xlrs) == 2 and len(bncs) == 5, (xlrs, bncs)
    for j in xlrs:
        assert net.net_of(j, "1") == "AGND" and net.net_of(j, "G") == "CASE", j
    for j in bncs:
        assert net.net_of(j, "2") == "AGND", j
    for j in net.refs_of("RJ45_Shielded"):
        assert net.net_of(j, "SH") == "CASE", j
    # AGND meets GND and CASE at the net ties and through no other part.
    ties = set()
    for ref, d in net.parts.items():
        if len(net.pins_of(ref)) != 2:
            continue  # a two-pin part is what could bridge them; an IC's ground pins are its own
        nets = {net.net_of(ref, p) for p in net.pins_of(ref) if (ref, p) in net.pin_net}
        if "AGND" in nets and nets & {"GND", "CASE"}:
            assert d["part"] == "NetTie_2", f"{ref} {d['part']} joins AGND to {sorted(nets & {'GND', 'CASE'})}"
            ties.add(ref)
    assert len(ties) == 2, ties


def _parts_md_number(pattern: str) -> float:
    m = re.findall(pattern, PARTS_MD.read_text())
    assert len(m) == 1, f"parts.md: {pattern!r} found {len(m)} times"
    return float(m[0])


def test_mic_gain_is_34_within_2_percent(netlists):
    net = netlists["hub"]
    # parts.md quotes the 1512's gain equation, AV = <a> + <b> kOhm / RG (THAT 600031 Rev 09, p.3).
    a = _parts_md_number(r"AV = ([0-9.]+) \+ [0-9.]+ kOhm / RG")
    b = _parts_md_number(r"AV = [0-9.]+ \+ ([0-9.]+) kOhm / RG") * 1e3
    pres = net.refs_of("THAT1512")
    assert len(pres) == 2
    for u in pres:
        rg1, rg2 = net.net_of(u, "1"), net.net_of(u, "8")
        # RG1 -> RG -> CG -> RG2: one resistor and one capacitor in series, and no other path.
        rs = [(v, far) for _, v, far in _resistors(net, rg1)]
        assert len(rs) == 1, f"{u} RG1: {rs}"
        rg, mid = rs[0]
        caps = [_two(net, r, p) for r, p, _, _ in _on(net, mid, "C")]
        assert caps == [rg2], f"{u}: CG {caps}"
        gain = a + b / rg
        assert abs(gain / 34 - 1) <= 0.02, f"{u}: gain {gain:.2f} with RG {rg}"
        assert net.net_of(u, "5") == "AGND"  # Ref: "normally connected to analog ground" (p.7)


def test_phantom_feed_matches_parts_md(netlists):
    net = netlists["hub"]
    feed = _parts_md_number(r"P12 feed: ([0-9.]+) ohm per leg")
    shunt = _parts_md_number(r"phantom current sense: ([0-9.]+) ohm shunt")
    rail = re.findall(r"P12 feed: [0-9.]+ ohm per leg from ([+\w]+)", PARTS_MD.read_text())
    assert rail == ["+12V_PH"], rail
    for j in net.refs_of("XLR3_Ground"):
        nodes = set()
        for pin in ("2", "3"):
            # Each leg is two equal resistors in series (Task 15h), meeting at a node nothing else joins.
            fr = [(v, far) for _, v, far in _resistors(net, net.net_of(j, pin)) if v < 1e3]
            assert len(fr) == 1, f"{j} pin {pin}: {fr}"
            half, mid = fr[0]
            on_mid = _resistors(net, mid)
            assert len(on_mid) == 2 and len(net.nets[mid]) == 2, f"{j} pin {pin}: {mid} {net.nets[mid]}"
            rest = [(v, far) for _, v, far in on_mid if far != net.net_of(j, pin)]
            assert len(rest) == 1 and rest[0][0] == half and half + rest[0][0] == feed, f"{j} pin {pin}: {fr} {rest}"
            nodes.add(rest[0][1])
        assert len(nodes) == 1, f"{j}: the legs are fed from {nodes}"
        node = nodes.pop()
        sh = [v for _, v, far in _resistors(net, node) if far == "+12V_PH"]
        assert sh == [shunt], f"{j}: shunt {sh}"
        ina = _on(net, node, "INA181")
        assert len(ina) == 1 and ina[0][2] == "IN-", ina
        assert net.net_of(ina[0][0], "3") == "+12V_PH"


# TPS62913 (SLVSFP4B p.5), minimum, typical, maximum: EN's thresholds, and the leakages that move them.
EN_ON, EN_OFF = (0.97, 1.01, 1.04), (0.87, 0.90, 0.93)
EN_LEAK, PG_LEAK = 160e-9, 500e-9  # IEN,LKG and IPG,LKG, maximum
EN_PULLDOWN = (500e3, 330e3)  # RPD inside EN/SYNC while the buck is off, typical and minimum
# The greatest load, every part at its maximum, and what lies between a pack's cells and VBUS (design
# section 9; hardware/spice/gen_benches.py's LOADS, PACK_R and CABLE_R at their greatest with the FET).
LOCKOUT_LOAD_W, LOCKOUT_LOOP_R = 5.96, 0.79
CRITICAL_V = 6.60  # firmware/core/src/battery.rs PROVISIONAL


def _pack_for(bus: float) -> float:
    """The pack voltage behind LOCKOUT_LOOP_R that leaves `bus` at the greatest load."""
    return bus + LOCKOUT_LOAD_W / bus * LOCKOUT_LOOP_R


def test_the_lockout_stops_below_critical_and_restarts_only_on_a_better_pack(netlists):
    """(Task 15j; hardware review 5, m-4) The hub turns itself off below the "critical" warning at any
    load and with every part at its worst, never draws a pack under 2.5 V a cell, and, once off, waits
    for more than an empty pack recovers to: PG pulls the divider down through R122 while the buck is off."""
    net = netlists["hub"]
    (buck,) = net.refs_of("TPS62913")
    pins = {name: num for num, (name, _) in net.pins_of(buck).items()}
    en, pg = net.net_of(buck, pins["EN/SYNC"]), net.net_of(buck, pins["PG"])
    r = {far: (ref, v) for ref, v, far in _resistors(net, en)}
    assert set(r) == {"VBUS", "GND", pg}, r
    assert {x[0] for x in net.nets[pg]} == {buck, r[pg][0]}, "PG drives the hysteresis resistor alone"
    for far in ("VBUS", "GND"):
        assert net.parts[r[far][0]]["fields"]["Tolerance"] == "0.1%", far
    top, low, hys = r["VBUS"][1], r["GND"][1], r[pg][1]
    tol, htol = 1.001, 1.01

    def bus(vth, t, b, leak):
        return vth * (1 + t / b) + t * leak

    off = (bus(EN_OFF[0], top / tol, low * tol, -EN_LEAK), bus(EN_OFF[1], top, low, 0),
           bus(EN_OFF[2], top * tol, low / tol, EN_LEAK + PG_LEAK))

    def par(k, h, pulldown):
        return 1 / (1 / (low * k) + 1 / (hys * h) + pulldown)

    on = (bus(EN_ON[0], top / tol, par(tol, htol, 0), -EN_LEAK), bus(EN_ON[1], top, par(1, 1, 1 / EN_PULLDOWN[0]), 0),
          bus(EN_ON[2], top * tol, par(1 / tol, 1 / htol, 1 / EN_PULLDOWN[1]), EN_LEAK))
    # 1. it never stops before "critical" has shown: a pack at rest whose reading, 3 % high at worst, is only
    #    just above 6.60 V still carries the greatest load put on it at once
    lowest_running = _pack_for(off[2])
    assert lowest_running < CRITICAL_V / 1.03, (off, lowest_running)
    # 2. it never takes a pack under 2.5 V a cell, even at no load (the bus then is the pack)
    assert off[0] / 2 >= 2.5, off
    # 3. once off, the pack comes back at most to what stopped it at the greatest load: 0.3 V to spare for
    #    the cells' own recovery
    assert on[0] - lowest_running >= 0.3, (on, lowest_running)
    # 4. a pack at its nominal 7.2 V starts a typical hub
    assert on[1] < 7.2
    text = " ".join((ROOT / "docs" / "hardware" / "parts.md").read_text(encoding="utf-8").split())
    said = "off at {:.2f} V typical ({:.2f} to {:.2f}), on at {:.2f} V typical ({:.2f} to {:.2f})".format(
        off[1], off[0], off[2], on[1], on[0], on[2])
    assert said in text, said


def test_the_mic_rails_are_held_through_a_fault(netlists):
    """(Task 15j; hardware review 5, m-2 and m-3) +12V_PH returns to +14V through a Schottky, so +15 V on
    a pin of a hub that is off cannot stand U106's output over its input; -12V_A returns to -14V the same
    way, and a 12 V TVS from AGND holds it when a mic pin goes to -15 V at once."""
    net = netlists["hub"]
    for part, anode, cathode in (("MBR0520L", "+12V_PH", "+14V"), ("DFLS140", "-14V", "-12V_A"),
                                 ("SMBJ12A", "-12V_A", "AGND")):
        got = [r for r, p in net.parts.items() if p["value"] == part
               and (net.net_of(r, "2"), net.net_of(r, "1")) == (anode, cathode)]
        assert len(got) == 1, (part, anode, cathode, got)


def test_a_held_minus_15_v_harms_no_mic_part(netlists):
    """(Review 4's I-1, design section 5) Each XLR leg reaches its preamplifier through one bipolar
    capacitor rated above 15 V, so -15 V held on a pin never reverse-biases a polarized one; and each
    feed's node has a Schottky from AGND, cathode on the node, for the same fault with the hub off."""
    net = netlists["hub"]
    for j in net.refs_of("XLR3_Ground"):
        for pin in ("2", "3"):
            node = net.net_of(j, pin)
            assert not _on(net, node, "C_Polarized"), f"{j} pin {pin}: a polarized capacitor"
            series = [r for r, _, _, _ in _on(net, node, "C") if net.parts[r]["value"].startswith("22u")]
            assert len(series) == 1, f"{j} pin {pin}: {series}"
            part = net.parts[series[0]]
            assert part["value"] == "22u 35V bipolar" and part["fields"]["MPN"] == "865250543005", part
            fr = [far for _, v, far in _resistors(net, node) if v < 1e3]
            mid = [far for _, v, far in _resistors(net, fr[0]) if far != node]
            clamps = [r for r, pp, _, _ in _on(net, mid[0], "D_Schottky") if pp == "1" and net.net_of(r, "2") == "AGND"]
            assert len(clamps) == 1, f"{j} pin {pin}: {mid} clamped by {clamps}"


def _booth(net: Netlist) -> tuple[str, dict[str, str]]:
    j = _connector(net, "booth: lever and button")
    return j, {p: net.net_of(j, p) for p in net.pins_of(j)}


def booth_pinout() -> dict[str, tuple[str, str]]:
    """parts.md's "The booth connector" table: pin -> (signal, net)."""
    rows, on = {}, False
    for line in PARTS_MD.read_text().splitlines():
        if line.startswith("#### Booth connector pinout"):
            on = True
            continue
        if on:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if line.startswith("|") and cells[0].isalnum() and cells[0] != "Pin":
                rows[cells[0]] = (cells[1], cells[2].strip("`"))
            elif not line.startswith("|") and rows:
                break
    return rows


def _switch_out(net: Netlist, name: str) -> str:
    sw = _on(net, name, "TPS2553")
    assert len(sw) == 1 and sw[0][2] == "OUT", f"{name}: {sw}"
    return sw[0][0]


def test_booth_inputs_are_pulled_up_protected_and_in_series(netlists):
    net = netlists["hub"]
    pm = tomllib.loads(PINMAP.read_text())
    mcu = pm["mcu"]["ref"]
    rows = booth_pinout()
    inputs = [p for p, (sig, _) in rows.items() if sig in ("button contact", "lever presence", "button presence")]
    assert len(inputs) == 3, rows
    _, pins = _booth(net)
    supply = pins[[p for p, (sig, _) in rows.items() if sig == "lever supply"][0]]
    for p in inputs:
        name = pins[p]
        assert _on(net, name, "ESD2CAN24"), f"{name}: no ESD"
        rs = _resistors(net, name)
        ups = [v for _, v, far in rs if far == supply]
        series = [(v, far) for _, v, far in rs if far != supply]
        assert len(ups) == 1 and len(series) == 1, f"{name}: {rs}"
        _switch_out(net, supply)
        v, mcu_net = series[0]
        assert v >= 4.7e3, f"{name}: {v} ohm in series"
        assert mcu_net in pm["gpio"], f"{mcu_net} is not in pinmap.toml"
        others = {net.parts[r]["part"] for r, _, _, _ in net.nets[mcu_net]} - {"R"}
        assert others <= {"RP2354A", "BAT54S"}, f"{mcu_net}: {others}"
        assert (mcu, _gpio_pin(net.pins_of(mcu), pm["gpio"][mcu_net])) in {(r, pp) for r, pp, _, _ in net.nets[mcu_net]}


def test_booth_supply_is_current_limited_and_its_fault_reaches_the_mcu(netlists):
    net = netlists["hub"]
    pm = tomllib.loads(PINMAP.read_text())
    mcu = pm["mcu"]["ref"]
    rows = booth_pinout()
    j, pins = _booth(net)
    supply = pins[[p for p, (sig, _) in rows.items() if sig == "lever supply"][0]]
    sw = _switch_out(net, supply)
    assert net.net_of(sw, "1") == "+5V0"  # IN: 5.0 V at most to the sensor (design section 5.6)
    rilim = [v for _, v, far in _resistors(net, net.net_of(sw, "5")) if far == "GND"]
    limit = _parts_md_number(r"booth switch: RILIM ([0-9.]+) kOhm") * 1e3
    assert rilim == [limit], rilim
    # Its loads: the lever's sensor (the connector's supply pin) and the three pull-ups.
    assert (j, [p for p, (sig, _) in rows.items() if sig == "lever supply"][0]) in {(r, p) for r, p, _, _ in net.nets[supply]}
    assert len(_resistors(net, supply)) == 3
    fault = net.net_of(sw, "4")
    assert fault in pm["gpio"], f"{fault} is not in pinmap.toml"
    assert (mcu, _gpio_pin(net.pins_of(mcu), pm["gpio"][fault])) in {(r, p) for r, p, _, _ in net.nets[fault]}
    assert [far for _, _, far in _resistors(net, fault)] == ["+3V3"], "FAULT is open drain: one pull-up"


def test_lever_position_has_the_joystick_front_end(netlists):
    net = netlists["hub"]
    pm = tomllib.loads(PINMAP.read_text())
    rows = booth_pinout()
    _, pins = _booth(net)
    lever = _single_ended_front_end(net, pins[[p for p, (sig, _) in rows.items() if sig == "lever position"][0]])
    for axis in ("X", "Y"):
        joy = _single_ended_front_end(net, net.net_of(_connector(net, f"joystick {axis}"), "1"))
        assert {k: v for k, v in joy.items() if k != "out"} == {k: v for k, v in lever.items() if k != "out"}, \
            (axis, joy, lever)
        assert joy["to_ground"][0][0] >= 100e3  # design section 5.3
        assert joy["out_parts"] == [], f"joystick {axis}: a filter after the follower: {joy['out_parts']}"
    assert lever["out"] == pm["adc"]["channels"]["8"], lever
    adc = pm["adc"]["ref"]
    want = f"AIN_{pm['adc']['input']['8']}P"
    assert [f for r, _, f, _ in net.nets[lever["out"]] if r == adc] == [want]


def test_each_booth_input_has_a_presence_pin(netlists):
    net = netlists["hub"]
    rows = booth_pinout()
    _, pins = _booth(net)
    # The table and the netlist agree, pin for pin.
    assert set(rows) == {p for p in pins if p != "MP"}, (sorted(rows), sorted(pins))
    for p, (sig, name) in rows.items():
        got = pins[p] if not pins[p].startswith("unconnected-") else "-"
        assert got == name, f"pin {p} ({sig}): parts.md {name}, netlist {got}"
    sigs = {sig: p for p, (sig, _) in rows.items()}
    for which in ("lever", "button"):
        presence = pins[sigs[f"{which} presence"]]
        ret = pins[sigs[f"{which} return"]]
        assert ret in GROUNDS, f"{which} return: {ret}"
        assert presence not in GROUNDS and presence != pins[sigs["button contact"]], which
        # A presence pin is a pulled-up input: open reads not measured.
        assert any(far == pins[sigs["lever supply"]] for _, _, far in _resistors(net, presence)), which


# --------------------------------------------------------------------------------------------------
# The bill of materials PCBWay's turnkey assembly buys from (hardware review 3, BL-1)
# --------------------------------------------------------------------------------------------------

# The boards PCBWay assembles (the order is 5 boards, 1 assembled, of each): their BOM as kicad-cli writes it.
ORDERED = {"hub": HUB, "amb": AMB, "standin": STANDIN}
# A part number as its maker writes it: letters, digits, - / . and at most one space before a last block
# (C&K's "KMR211NG LFS"). A note in the field ("(UNVERIFIED, ...)", "; a harness ...") cannot pass.
MPN_FORM = re.compile(r"[A-Z0-9][A-Za-z0-9\-/.]*(?: [A-Z0-9]+)?")
# On the board but bought by no one: a bare test pad, a net tie, the case stud, a fiducial.
NOT_BOUGHT = re.compile(r"^(TP|NT|H|FID)\d+$")


def bom(project: str, tmp_path: Path) -> list[dict[str, str]]:
    """kicad-cli's BOM of `project`, one row per symbol (DNP rows marked), with the fields PCBWay asks for."""
    out = tmp_path / f"{project}-bom.csv"
    _kicad("sch", "export", "bom", "--fields", "Reference,Value,Footprint,MPN,Manufacturer,Note,${DNP}",
           "--labels", "Reference,Value,Footprint,MPN,Manufacturer,Note,DNP", "--group-by", "",
           "-o", str(out), str(ORDERED[project]))
    import csv
    with out.open(newline="") as fh:
        return list(csv.DictReader(fh))


@pytest.mark.parametrize("project", sorted(ORDERED))
def test_bom_is_turnkey_ready(project, tmp_path):
    """(Review 3, BL-1) Every fitted line of the BOM carries one part number in its MPN field and its
    maker in Manufacturer; no test pad, net tie, case stud or fiducial is in it; and the BOM holds every
    fitted part of the netlist that is not one of those, so a part cannot leave the order unseen."""
    rows = bom(project, tmp_path)
    fitted = [r for r in rows if not r["DNP"].strip()]
    assert fitted, f"{project}: an empty BOM"
    bad = [f"{r['Reference']}: MPN {r['MPN']!r}" for r in fitted if not MPN_FORM.fullmatch(r["MPN"])]
    bad += [f"{r['Reference']}: no Manufacturer" for r in fitted if not r["Manufacturer"].strip()]
    bad += [f"{r['Reference']}: in the BOM, but bought by no one" for r in rows if NOT_BOUGHT.match(r["Reference"])]
    makers: dict[str, set[str]] = {}
    for r in fitted:
        makers.setdefault(r["MPN"], set()).add(r["Manufacturer"])
    bad += [f"{m}: {sorted(v)}" for m, v in makers.items() if len(v) > 1]
    net = tmp_path / f"{project}.net"
    _kicad("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(net), str(ORDERED[project]))
    parts = Netlist(parse_sexpr(net.read_text())).parts
    every = {ref for ref in parts if not NOT_BOUGHT.match(ref)}
    missing = every - {r["Reference"] for r in rows}
    bad += [f"{ref}: a part of the schematic missing from the BOM" for ref in sorted(missing)]
    assert not bad, "\n".join(bad)
