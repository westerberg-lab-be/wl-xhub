"""Generate the hub's SPICE benches (Task 14) from the netlist KiCad exports, never from a hand copy.

Each bench takes a region of `hardware/hub/hub.kicad_sch` as KiCad's own netlist gives it
(`netlist.py`): every part and value, pin by pin, from the nets a bench names outward until a rail,
a ground or a cut. A part the region reaches must have a model here (`SPECS`) or the generator
stops: nothing is left out quietly. Connectors are the bench's terminals: the bench drives their
nets. Parts marked "do not populate" are left out. Grounds (AGND, GND, CASE) are the simulator's
node 0: the hub joins AGND and GND at one star point (design section 11), which a bench cannot see.

The benches (`hardware/spice/benches/`, written by this file, never by hand):

- `mic1_front.cir`, `mic1_back.cir`: XLR 1 to the ADC's code in two halves cut at the THAT 1512's
  output (ngspice will not solve THAT's and TI's models together; see `bench_mic_front`): the phantom
  feed and its 4.8 mA load, the input network and the THAT (`.op`, `.ac`); then the Sallen-Key and the
  ADC's own filter (`.ac`).
- `tilt.cir`: the Tilt BNC to the ADC's code (`.dc` sweep for the buffer's gain; `.tran` of a
  cable pulled from 5 V for the open input's settling).
- `joystick.cir`: joystick X, Y and the lever's position to their codes (`.ac`, for group delay).
- `pd1.cir`: photodiode 1, its TIA, filter and edge comparator (`.noise` at the TIA's output; then
  `.tran` of a 1 ms ramp through the threshold with that noise added).
- `booth.cir`: the booth's lever and button, each fault of its cable in turn (`.tran`), for the time from
  the fault to its line against the time to a false level at the MCU pin or in the lever's code.
- `mic_fault.cir`: -15 V put suddenly on every mic pin, and how far -12V_A and -14V follow (`.tran`).
- `swap_a.cir`, `swap_b.cir`: sheet "power" whole, at the full estimated load (`LOADS`), the
  supplying pack pulled (`.tran`).

Rails a bench does not simulate are ideal sources at their set points, computed from the
regulators' feedback dividers in the same netlist and each data sheet's reference (`rail_voltages`).

    python3 hardware/spice/gen_benches.py           # write (needs kicad-cli)
    python3 hardware/spice/gen_benches.py --check   # change nothing; exit 1 if a bench is not current
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import models  # noqa: E402
import netlist as nl  # noqa: E402

sys.path.insert(0, str(HERE.parent / "gen"))
import sheet_booth  # noqa: E402  (the button's two resistors, which stand in the cable's far end)

BENCHES = HERE / "benches"
GROUNDS = {"AGND", "GND", "CASE"}
ADC_FC = "16k"  # SBAS642A p.9, the on-chip filter's -3 dB on +-5 V, typical (no limits given)


# ------------------------------------------------------------------------------------------------
# The parts a bench may meet, by (library, symbol): how each splits into units, and its model.
# ------------------------------------------------------------------------------------------------

@dataclass
class Spec:
    units: dict[str, list[str]]  # unit name -> its pins, in the model's port order
    model: str  # subcircuit name
    source: str  # "maker:<key>" or "standin"
    fixed: dict[str, str] = field(default_factory=dict)  # model port position -> pin whose net it takes
    params: str = ""


def _opamp_units() -> dict[str, list[str]]:
    # OPAx197: IN+ IN- VCC VEE OUT (TI's subcircuit line).
    return {"A": ["3", "2", "8", "4", "1"], "B": ["5", "6", "8", "4", "7"]}


def _cmp_units() -> dict[str, list[str]]:
    # TLV3501: IN+ IN- SHDN V+ V- OUT. SHDN takes V-'s net (pin 5): enabled, below (V+) - 1.7 V.
    return {"A": ["1", "2", "5", "8", "5", "7"], "B": ["3", "4", "5", "8", "5", "6"]}


SPECS: dict[tuple[str, str], Spec] = {
    ("wl-xmultitap", "OPA2197"): Spec(_opamp_units(), "OPAx197", "maker:opa197"),
    # THAT1512: +In RG1 RG2 -In REF OUT V+ V- (THAT's subcircuit line).
    ("wl-xmultitap", "THAT1512"): Spec({"": ["3", "1", "8", "2", "5", "6", "7", "4"]}, "THAT1512", "maker:that1512"),
    ("wl-xmultitap", "TLV3502"): Spec(_cmp_units(), "TLV3501", "maker:tlv3501"),
    # TI's LDO subcircuits: PwPd EN FB IN NC NR DNC OUT GND.
    ("wl-xmultitap", "TPS7A4901"): Spec({"": ["9", "5", "2", "8", "3", "6", "7", "1", "4"]}, "TPS7A4901_TRANS",
                                   "maker:tps7a4901"),
    ("wl-xmultitap", "TPS7A3001"): Spec({"": ["9", "5", "2", "8", "3", "6", "7", "1", "4"]}, "TPS7A3001_TRANS",
                                   "maker:tps7a3001"),
    ("wl-xmultitap", "IRLML0030"): Spec({"": ["3", "1", "2"]}, "IRLML0030_SI", "standin"),
    ("wl-xmultitap", "HFBR-1414TZ"): Spec({"": ["2", "3"]}, "HFBR1414_SI", "standin"),
    ("wl-xmultitap", "ESD2CAN24"): Spec({"": ["1", "2", "3"]}, "ESD2CAN24_SI", "standin"),
    ("wl-xmultitap", "TLV9024"): Spec({"1": ["5", "4", "3", "12", "2"], "2": ["7", "6", "3", "12", "1"],
                                       "3": ["9", "8", "3", "12", "14"], "4": ["11", "10", "3", "12", "13"]},
                                      "TLV9024_SI", "standin"),
    ("Diode", "BAT54S"): Spec({"": ["1", "2", "3"]}, "BAT54S_SI", "standin"),
    ("wl-xmultitap", "INA181"): Spec({"": ["3", "4", "2"]}, "INA181_IN_SI", "standin"),
    ("Power_Management", "LM74700"): Spec({"": ["1", "2", "3", "4", "5", "6"]}, "LM74700_SI", "standin"),
    ("Regulator_Switching", "TPS62913"): Spec({"": [str(i) for i in range(1, 11)]}, "TPS62913_SI", "standin"),
    ("wl-xmultitap", "TPS65131"): Spec({"": [str(i) for i in range(1, 26)]}, "TPS65131_SI", "standin"),
    ("Regulator_Linear", "TPS7A20xxxDBV"): Spec({"": ["1", "2", "3", "4", "5"]}, "TPS7A2033_SI", "standin"),
}
DIODES = {"1N4004GP": "D_RECT_SI", "1N4148W": "D_SIG_SI", "DFLS140": "D_SCHOTTKY_SI",
          "MBR0520L": "D_SCHOTTKY_SI", "SMBJ12A": "D_TVS12_SI"}
DIODE_SYMBOLS = ("D", "D_Schottky", "D_Zener")
TWO_PIN = {("Device", "R"): "R", ("Device", "C"): "C", ("Device", "C_Polarized"): "C", ("Device", "L"): "L"}


def is_terminal(p: nl.Part) -> bool:
    """A connector, or a test point (Task 15e): a bare pad, open on every bench."""
    return p.ref.startswith(("J", "TP"))


def is_adc(p: nl.Part) -> bool:
    return p.part == "ADS8588S"


def units_of(p: nl.Part) -> dict[str, list[str]]:
    if is_adc(p):
        names = {v: k for k, v in p.pin_names.items()}
        return {str(n): [names[f"AIN_{n}P"], names[f"AIN_{n}GND"]] for n in range(1, 9)}
    spec = SPECS.get((p.lib, p.part))
    if spec is not None:
        return spec.units
    if (p.lib, p.part) in TWO_PIN or p.part in DIODE_SYMBOLS:
        return {"": ["1", "2"]}
    raise KeyError(f"{p.ref} ({p.lib}:{p.part}, {p.value}) on sheet {p.sheet} has no model in gen_benches.py")


def unit_of(p: nl.Part, pin: str) -> str | None:
    for name, pins in units_of(p).items():
        if pin in pins:
            return name
    return None  # a pin of no unit (an unused half's input never reached, a no-connect)


# ------------------------------------------------------------------------------------------------
# Regions
# ------------------------------------------------------------------------------------------------

@dataclass
class Region:
    units: set[tuple[str, str]] = field(default_factory=set)
    terminals: set[str] = field(default_factory=set)
    nets: set[str] = field(default_factory=set)


def region(net: nl.Netlist, seeds: list[str], stops: set[str], skip: set[str] = frozenset()) -> Region:
    """Every unit reachable from the seed nets without crossing a stop net or a connector, nor
    entering a part in `skip` (a bench that drives that part's output itself)."""
    r = Region()
    frontier = list(seeds)
    for s in seeds:
        if s not in net.nets:
            raise KeyError(f"no net {s} in the netlist")
    while frontier:
        n = frontier.pop()
        if n in r.nets or n in stops or n in GROUNDS:
            continue
        r.nets.add(n)
        for ref, pin in net.nets[n]:
            p = net.parts[ref]
            if p.dnp:
                continue
            if is_terminal(p):
                r.terminals.add(ref)
                continue
            if ref in skip:
                continue
            u = unit_of(p, pin)
            if u is None or (ref, u) in r.units:
                continue
            r.units.add((ref, u))
            for q in units_of(p)[u]:
                frontier.append(p.pins[q])
    return r


def sheet_region(net: nl.Netlist, sheet: str) -> Region:
    r = Region()
    for ref, p in net.parts.items():
        if p.sheet != sheet or p.dnp:
            continue
        if is_terminal(p):
            r.terminals.add(ref)
            continue
        for u, pins in units_of(p).items():
            r.units.add((ref, u))
            r.nets.update(p.pins[q] for q in pins)
    return r


# ------------------------------------------------------------------------------------------------
# Nodes and lines
# ------------------------------------------------------------------------------------------------

def node(name: str) -> str:
    if name in GROUNDS:
        return "0"
    t = name.replace("+", "P").replace("-", "M") if name[:1] in "+-" else name
    return "N_" + re.sub(r"[^A-Za-z0-9]", "_", t)


def code_node(adc_net: str) -> str:
    return "CODE_" + node(adc_net)[2:]


def _num(text: str) -> str:
    return f"{nl.number(text):.6g}"


def lines_for(net: nl.Netlist, ref: str, unit: str, params: dict[str, str]) -> list[str]:
    p = net.parts[ref]
    n = [node(p.pins[q]) for q in units_of(p)[unit]]
    tag = f"{ref}{unit}"
    if is_adc(p):
        return [f"X{ref}_{unit} {n[0]} {n[1]} {code_node(p.pins[units_of(p)[unit][0]])} ADS8588S_AIN params: FC={ADC_FC}"]
    kind = TWO_PIN.get((p.lib, p.part))
    if kind:
        return [f"{kind}{ref} {n[0]} {n[1]} {_num(p.value)}"]
    if p.part in DIODE_SYMBOLS:
        if p.value not in DIODES:
            raise KeyError(f"{ref}: no diode stand-in for {p.value}")
        return [f"D{ref} {n[1]} {n[0]} {DIODES[p.value]}"]  # pin 2 anode, pin 1 cathode
    spec = SPECS[(p.lib, p.part)]
    extra = f" params: {params[ref]}" if ref in params else ""
    return [f"X{tag} {' '.join(n)} {spec.model}{extra}"]


def model_of(net: nl.Netlist, ref: str) -> str:
    p = net.parts[ref]
    if is_adc(p):
        return "stand-in ADS8588S_AIN"
    if (p.lib, p.part) in TWO_PIN:
        return "ideal"
    if p.part in DIODE_SYMBOLS:
        return f"stand-in {DIODES[p.value]}"
    spec = SPECS[(p.lib, p.part)]
    if spec.source == "standin":
        return f"stand-in {spec.model}"
    return f"maker {spec.model} ({spec.source.split(':')[1]})"


def includes_for(net: nl.Netlist, refs: set[str]) -> list[str]:
    keys = set()
    for ref in refs:
        p = net.parts[ref]
        spec = SPECS.get((p.lib, p.part))
        if spec is not None and spec.source.startswith("maker:"):
            keys.add(spec.source.split(":")[1])
    out = [".include ../standins.lib"]
    for m in models.MAKER_MODELS:
        if m.key in keys:
            out.append(f".include ../models/fetched/{m.key}/{m.member}")
    return out


# ------------------------------------------------------------------------------------------------
# Rails: set points from the netlist's dividers
# ------------------------------------------------------------------------------------------------

# Each regulator's reference, from its data sheet (docs/hardware/parts.md, "The rails").
VREF = {
    "TPS7A4901": 1.194,  # SBVS121E Equation 2 (p.14) and "Adjustable Output: 1.194 V to 33 V" (p.1)
    "TPS7A3001": -1.179,  # SBVS125D p.7, VREF typical
    "TPS62913": 0.8,  # SLVSFP4B p.6, VFB typical
}


def _divider(net: nl.Netlist, out: str, fb: str, low: str) -> tuple[float, float]:
    """(R from out to fb, R from fb to low), each the one resistor the netlist draws there."""
    def between(a, b):
        ends = [{a, b}] if b not in GROUNDS else [{a, g} for g in GROUNDS]  # a ground is any ground
        rs = [r for r, p in net.parts.items() if p.part == "R" and not p.dnp and set(p.pins.values()) in ends]
        if len(rs) != 1:
            raise ValueError(f"want one resistor between {a} and {b}, found {rs}")
        return nl.number(net.parts[rs[0]].value)
    return between(out, fb), between(fb, low)


def setpoint(net: nl.Netlist, ref: str) -> tuple[str, float]:
    """(output net, set point in volts) of a regulator, from its feedback divider."""
    p = net.parts[ref]
    names = {v: k for k, v in p.pin_names.items()}
    if p.part in ("TPS7A4901", "TPS7A3001"):
        out, fb = p.pins[names["OUT"]], p.pins[names["FB"]]
        top, bot = _divider(net, out, fb, "GND")
        return out, VREF[p.part] * (1 + top / bot)
    if p.part == "TPS62913":
        out, fb = p.pins[names["VO"]], p.pins[names["FB"]]
        top, bot = _divider(net, out, fb, "GND")
        return out, VREF[p.part] * (1 + top / bot)
    if p.part == "TPS7A20xxxDBV":
        return p.pins[names["OUT"]], 3.3  # TPS7A2033, fixed (SBVS338H)
    raise KeyError(ref)


def tps65131_setpoints(net: nl.Netlist, ref: str) -> tuple[float, float]:
    """VPOS = VREF (1 + R1/R2), VNEG = -VREF R3/R4, VREF 1.213 V (SLVS493E Equations 1-2, p.13)."""
    p = net.parts[ref]
    names = {v: k for k, v in p.pin_names.items()}
    vpos, fbp = p.pins[names["VPOS"]], p.pins[names["FBP"]]
    vneg, fbn, vref = p.pins[names["VNEG"]], p.pins[names["FBN"]], p.pins[names["VREF"]]
    r1, r2 = _divider(net, vpos, fbp, "GND")
    r3, r4 = _divider(net, vneg, fbn, vref)
    return 1.213 * (1 + r1 / r2), -1.213 * r3 / r4


def rail_voltages(net: nl.Netlist) -> dict[str, float]:
    out = {}
    for part in ("TPS7A4901", "TPS7A3001", "TPS62913", "TPS7A20xxxDBV"):
        for ref in net.refs_of(part):
            rail, v = setpoint(net, ref)
            out[rail] = v
    for ref in net.refs_of("TPS65131"):
        vp, vn = tps65131_setpoints(net, ref)
        names = {v: k for k, v in net.parts[ref].pin_names.items()}
        out[net.parts[ref].pins[names["VPOS"]]] = vp
        out[net.parts[ref].pins[names["VNEG"]]] = vn
    return out


# ------------------------------------------------------------------------------------------------
# Writing a bench
# ------------------------------------------------------------------------------------------------

HEADER = """* @generated by hardware/spice/gen_benches.py from KiCad's netlist of hardware/hub/hub.kicad_sch:
* do not edit by hand. `python3 hardware/spice/gen_benches.py --check` says whether it is current.
* SIMULATION, not measurement: what these parts and models predict, not what a hub does."""


def circuit(net: nl.Netlist, r: Region, params: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """(the region's element lines, a parts list for the header)."""
    params = params or {}
    body, parts = [], []
    keyed = []
    for ref, unit in r.units:
        for line in lines_for(net, ref, unit, params):
            # Subcircuit instances last, ordered by model name: ngspice-47 found no operating point
            # for the mic bench with the THAT 1512 instanced before TI's OPAx197 (singular matrix
            # inside the op amp's model), and one at once the other way round (Task 14).
            model = line.split(" params:")[0].split()[-1] if line.startswith("X") else ""
            keyed.append(((model, _refkey(ref), unit), line))
    body = [line for _, line in sorted(keyed)]
    for ref in sorted({ref for ref, _ in r.units}, key=_refkey):
        p = net.parts[ref]
        if (p.lib, p.part) in TWO_PIN:
            continue
        parts.append(f"*   {ref} {p.value} ({p.part}): {model_of(net, ref)}")
    return body, parts


def _refkey(ref: str):
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)


def _check_nodes(r: Region) -> None:
    seen: dict[str, str] = {}
    for n in r.nets:
        k = node(n)
        if k in seen and seen[k] != n and not {seen[k], n} <= GROUNDS:  # the grounds are all node 0
            raise ValueError(f"nets {seen[k]} and {n} map to one node {k}")
        seen[k] = n


def deck(title: str, net: nl.Netlist, r: Region, about: list[str], stimulus: list[str], control: list[str],
         rails: dict[str, float], params: dict[str, str] | None = None, options: list[str] = ()) -> str:
    _check_nodes(r)
    body, parts = circuit(net, r, params)
    used_rails = sorted(n for n in rails if any(node(n) in line.split() for line in body))
    out = [f"{title}", HEADER, "*"]
    out += [f"* {line}" if line else "*" for line in about]
    out += ["*", "* Parts and the model each runs on (resistors, capacitors and inductors are ideal, at their drawn value):"]
    out += parts
    if r.terminals:
        out.append("* Terminals (the bench drives their nets): " + ", ".join(
            f"{t} ({net.parts[t].value})" for t in sorted(r.terminals, key=_refkey)))
    out += includes_for(net, {ref for ref, _ in r.units})
    out += ["", "* --- the region, from the netlist ---"] + body
    if used_rails:
        out += ["", "* --- rails at their set points (from the regulators' dividers in the netlist) ---"]
        out += [f"V{node(n)} {node(n)} 0 {v:.6g}" for n, v in rails.items() if n in used_rails]
    out += ["", "* ngspice's rshunt: 1 TOhm from every node to ground, so a node joined only through capacitors (the",
            "* mic's RF network's middle node) has a DC solution. It is below every leakage a part here has.",
            ".options rshunt=1e12", *options]
    out += ["", "* --- the bench ---"] + stimulus + ["", ".control"] + control + [".endc", ".end", ""]
    return "\n".join(out)


# ------------------------------------------------------------------------------------------------
# The benches
# ------------------------------------------------------------------------------------------------

# For the two benches with comparators: ngspice-47's trapezoidal default ran them on macOS (arm64), but on Linux
# (amd64) it found no time step at a comparator's edge (2026-12-23). Gear's gives the same results on both.
GEAR = ["* Gear's integration, not the trapezoidal default, which on Linux (amd64) finds no time step at a",
        "* comparator's edge.", ".options method=gear"]

ANALOG_RAILS = {"+12V_A", "-12V_A", "+12V_PH", "+5V_A", "+5V0", "+3V3", "+14V", "-14V", "VBUS"}

# The mic, stood in for (Earthworks M23 G2: 4.8 mA at P12 per its data sheet, read 2026-12-19,
# design section 5.1): a sink of half that current on each leg, and the signal, 1 V differential,
# behind an output impedance the maker does not publish (UNVERIFIED; 100 ohm a leg, the builder's
# stand-in).
MIC_MA = 4.8
MIC_ROUT = 100.0

# The photodiode, stood in for: a current source and its capacitance. 1 nF is the most
# tools/frontend_response.py takes (FDS100 380 pF plus about 6 m of coax), the noisiest case.
PD_CIN = "1n"
PD_THRESH_CODE = 819  # PD_THRESH's default (design section 8.5, Task 8): 0.5 mV a code at the DAC
PD_PEAK_V = 2.0  # the ramp's top at the TIA's output, about peak white (design section 5.4)


def _that_of(net, out_net: str) -> str:
    refs = [ref for ref, p in net.parts.items() if p.part == "THAT1512" and out_net in p.pins.values()]
    if len(refs) != 1:
        raise ValueError(f"want one THAT 1512 on {out_net}, found {refs}")
    return refs[0]


def _sk_input_r(net, pre: str) -> tuple[str, float]:
    """The Sallen-Key's input resistor on the THAT's output: the least the back half loads it with."""
    rs = [ref for ref, p in net.parts.items() if p.part == "R" and not p.dnp and pre in p.pins.values()]
    if len(rs) != 1:
        raise ValueError(f"want one resistor on {pre}, found {rs}")
    return rs[0], nl.number(net.parts[rs[0]].value)


# Why the mic chain is two benches: ngspice-47 finds no operating point for THAT's THAT1512 macro
# model and TI's OPAx197 model in one circuit, joined or not (every gmin and source stepping fails;
# each converges alone). So the chain is cut at the THAT's output, MIC1_PRE: the front half ends in
# the THAT loaded by the Sallen-Key's input resistor to ground, the heaviest the back half can load
# it (at high frequency, where C712 ties that resistor's far end to the follower's output, its
# load is less); the back half starts from an ideal source at MIC1_PRE. The chain is their product.


def bench_mic_front(net, rails):
    pre = "MIC1_PRE"
    r = region(net, ["MIC1_HOT", "MIC1_COLD"], ANALOG_RAILS | {pre})
    rref, rval = _sk_input_r(net, pre)
    leg = MIC_MA / 2 * 1e-3
    stim = [
        f"* The back half's load on the THAT's output: {rref}'s {rval:g} ohm to ground (see gen_benches.py).",
        f"Rload_pre {node(pre)} 0 {rval:g}",
        f"* The mic: {MIC_MA} mA in all from the phantom, {MIC_MA / 2} mA a leg to pin 1, and the signal",
        "* (1 V differential) through a large capacitor behind its output impedance, so it sets no DC.",
        f"Imic_h {node('MIC1_HOT')} 0 {leg}",
        f"Imic_c {node('MIC1_COLD')} 0 {leg}",
        f"Rmic_h {node('MIC1_HOT')} sig_h {MIC_ROUT}",
        f"Rmic_c {node('MIC1_COLD')} sig_c {MIC_ROUT}",
        "Cmic_h sig_h vac_h 1",
        "Cmic_c sig_c vac_c 1",
        "Vsig_h vac_h 0 dc 0 ac 0.5",
        "Vsig_c vac_c 0 dc 0 ac -0.5",
    ]
    ctl = [
        "set wr_singlescale", "set wr_vecnames", "option numdgt=9",
        "op",
        f"wrdata mic1_op.data v({node('MIC1_HOT')}) v({node('MIC1_COLD')}) v({node('MIC1_PH')}) v({node(pre)})",
        "alter Imic_h dc=0", "alter Imic_c dc=0",
        "op",
        f"wrdata mic1_open.data v({node('MIC1_HOT')}) v({node('MIC1_COLD')})",
        f"alter Imic_h dc={leg}", f"alter Imic_c dc={leg}",
        "ac dec 100 1 1meg",
        f"wrdata mic1_front_ac.data v({node(pre)})",
    ]
    about = [
        "Mic 1, front half: XLR to the THAT 1512's output (design section 5.1). `.op` with the mic's 4.8 mA,",
        "then with none (the open-circuit phantom); `.ac` from 1 Hz to 1 MHz, the signal 1 V differential at",
        "the mic. The INA181 phantom sense is its inputs' bias current only (stand-in INA181_IN_SI).",
        "Ngspice-47 solves the THAT's and TI's op amp models only apart, so the chain is two benches, cut",
        "at MIC1_PRE; mic1_back.cir is the other half.",
    ]
    return deck("wl-xmultitap bench: mic 1, XLR to the THAT 1512", net, r, about, stim, ctl, rails)


def bench_mic_back(net, rails):
    pre = "MIC1_PRE"
    r = region(net, [pre], ANALOG_RAILS, skip={_that_of(net, pre)})
    code = code_node("ADC_MIC1")
    stim = ["* The THAT's output, stood in for by an ideal source (mic1_front.cir is that half).",
            f"Vpre {node(pre)} 0 dc 0 ac 1"]
    ctl = [
        "set wr_singlescale", "set wr_vecnames", "option numdgt=9",
        "ac lin 2 0 1",
        f"wrdata mic1_back_dc.data v({code})",
        "ac dec 100 1 1meg",
        f"wrdata mic1_back_ac.data v({code})",
        "ac lin 401 0 20k",
        f"wrdata mic1_back_lin.data v({code})",
    ]
    about = [
        "Mic 1, back half: the THAT's output (MIC1_PRE) to the ADC's code: the Sallen-Key and the ADC's own",
        f"filter, the stand-in ADS8588S_AIN at {ADC_FC} (SBAS642A p.9, typical). `.ac` at 0 and 1 Hz, from 1 Hz",
        "to 1 MHz, and 0 to 20 kHz in 50 Hz steps (the analog response the mic FIR equalizes, Call 15).",
    ]
    return deck("wl-xmultitap bench: mic 1, THAT 1512 to the ADC", net, r, about, stim, ctl, rails)


def bench_tilt(net, rails):
    r = region(net, ["TILT_IN"], ANALOG_RAILS)
    stim = [
        "* Tilt, stood in for: a source at the BNC through a contact that opens at 1 ms (the cable pulled).",
        "Vtilt src 0 dc 5",
        f"Spull src {node('TILT_IN')} pull 0 SW_PULL",
        "Vpull pull 0 pwl(0 1 1m 1 1.001m 0)",
        ".model SW_PULL SW(Ron=1m Roff=1e15 Vt=0.5 Vh=0.1)",
    ]
    code = code_node("ADC_TILT")
    ctl = [
        "set wr_singlescale", "set wr_vecnames", "option numdgt=9",
        "dc Vtilt 0.25 5 0.25",
        f"wrdata tilt_dc.data v({node('TILT_IN')}) v({node('TILT_BUF')}) v({code})",
        "tran 10u 100m 0 10u",
        f"wrdata tilt_open.data v({node('TILT_IN')}) v({node('TILT_BUF')}) v({code})",
    ]
    about = [
        "Tilt, BNC to the ADC's code (design section 5.2): a `.dc` sweep from 0.25 to 5 V for the buffer's gain,",
        "then `.tran` from 5 V with the cable pulled at 1 ms, to 100 ms, for the open input's settling.",
    ]
    return deck("wl-xmultitap bench: Tilt", net, r, about, stim, ctl, rails)


JOYSTICK_INPUTS = {"JOYX_IN": "ADC_JOYX", "JOYY_IN": "ADC_JOYY", "LEVER_POS": "ADC_LEVER"}


def bench_joystick(net, rails):
    # the lever's windows (sheet "booth") are 10 kOhm and a comparator's input off its wire: left out
    r = region(net, list(JOYSTICK_INPUTS), ANALOG_RAILS | {"LEVER_LEVEL"})
    stim = ["* Each input driven by an ideal source, 1 V at AC."]
    stim += [f"Vin_{node(i)[2:]} {node(i)} 0 dc 0 ac 1" for i in JOYSTICK_INPUTS]
    vecs = " ".join(f"v({code_node(a)})" for a in JOYSTICK_INPUTS.values())
    ctl = ["set wr_singlescale", "set wr_vecnames", "option numdgt=9",
           "ac lin 201 1 201", f"wrdata joystick_ac.data {vecs}"]
    about = [
        "Joystick X, Y and the lever's position, input to the ADC's code (design sections 5.3, 5.6): `.ac` from",
        "1 to 201 Hz in 1 Hz steps, for the group delay. Their anti-alias is the ADC's own filter (Task 13).",
    ]
    return deck("wl-xmultitap bench: joystick and lever", net, r, about, stim, ctl, rails)


def bench_pd(net, rails):
    r = region(net, ["PD1_IN"], ANALOG_RAILS | {"PD1_THR"})
    thr = PD_THRESH_CODE * 2.048 / 4096  # MCP4728, internal reference, gain 1 (DS22187E p.4)
    ipk = PD_PEAK_V / nl.number(net.parts[_tia_rf(net)].value)
    stim = [
        f"* The photodiode, stood in for: its current (cathode on the BNC's centre, so light draws current",
        f"* from the TIA's input) and {PD_CIN} of capacitance. The threshold: PD_THRESH {PD_THRESH_CODE}, the",
        f"* default, {thr:.6g} V from the DAC (stand-in source; the MCP4728 is not simulated).",
        f"Cpd {node('PD1_IN')} 0 {PD_CIN}",
        f"Vthr {node('PD1_THR')} 0 {thr:.6g}",
        f"* The ramp: 0.5 ms dark, 1 ms up to {PD_PEAK_V} V at the TIA, 1 ms held, 1 ms down, 0.5 ms dark.",
        f"Ipd {node('PD1_IN')} 0 dc 0 ac 1 pwl(0 0 0.5m 0 1.5m {ipk:.6g} 2.5m {ipk:.6g} 3.5m 0 4m 0)",
        "* The TIA's noise, added as a white current at its input: NA amps rms over 1 / (2 x 40 ns),",
        "* set below from the `.noise` analysis so the noise at the TIA's output is at least its own.",
        ".param NA=1e-12",
        f"Inoise {node('PD1_IN')} 0 dc 0 trnoise({{NA}} 40n 0 0)",
    ]
    ctl = [
        "set wr_singlescale", "set wr_vecnames", "option numdgt=9",
        f"noise v({node('PD1_TIA')}) Ipd dec 50 1 100meg 1",
        "setplot noise2",
        "let vn_total = onoise_total",
        "setplot noise1",
        "wrdata pd1_noise_density.data onoise_spectrum",
        "setplot noise2",
        "echo RESULT vn_total $&vn_total",
        # The current noise that puts at least the TIA's own rms at its output, over the trnoise band:
        # out rms = NA x Rf x sqrt(f_tia / f_noise), f_tia the TIA's noise bandwidth (pi/2 x its
        # 88 kHz pole) and f_noise = 1/(2 x 40 ns): so NA = 2 x vn / (Rf sqrt(f_tia / f_noise)), with
        # a factor 2 against the estimate's error. The test measures the result.
        f"let na = 2 * vn_total / ({nl.number(net.parts[_tia_rf(net)].value):.6g} * sqrt(1.5708 * 88e3 / 12.5e6))",
        "echo RESULT na $&na",
        "alterparam NA = $&na",
        "reset",
        "tran 40n 4m 0 40n",
        # The edges, counted here (the waveform is a million points): the LED driver's gate across
        # half the 3.3 V supply, rising and falling; and the TIA's noise, dark, before the ramp.
        f"let hi = v({node('EDGE1_GATE')}) gt 1.65",
        "let n = length(hi)",
        "let step = hi[1,n-1] - hi[0,n-2]",
        "let rises = mean(step gt 0.5) * (n - 1)",
        "let falls = mean(step lt -0.5) * (n - 1)",
        f"meas tran first_rise when v({node('EDGE1_GATE')})=1.65 rise=1",
        f"meas tran tia_at_rise find v({node('PD1_TIA')}) when v({node('EDGE1_GATE')})=1.65 rise=1",
        f"meas tran tia_avg avg v({node('PD1_TIA')}) from=50u to=450u",
        f"meas tran tia_rms rms v({node('PD1_TIA')}) from=50u to=450u",
        "let tia_noise = sqrt(tia_rms^2 - tia_avg^2)",
        *[f"echo RESULT {v} $&{v}" for v in ("rises", "falls", "first_rise", "tia_at_rise", "tia_noise")],
    ]
    about = [
        "Photodiode 1: BNC, TIA, filter, the edge comparator and its LED driver (design section 5.4). `.noise`",
        "at the TIA's output (the op amps' and resistors' noise, TI's model and the resistors), then a `.tran`",
        "of a slow ramp through the threshold with that noise, for the comparator's edges.",
    ]
    return deck("wl-xmultitap bench: photodiode 1", net, r, about, stim, ctl, rails, options=GEAR)


FAULT_AT = 100e-6


def bench_mic_fault(net, rails):
    """A stiff -15 V put suddenly on both pins of both mics (hardware review 5, m-3)."""
    def on(rail):
        """The capacitance from a rail to ground, all its fitted capacitors, in farads."""
        return sum(nl.number(p.value) for p in net.parts.values() if p.part == "C" and not p.dnp
                   and rail in p.pins.values() and set(p.pins.values()) - {rail} <= GROUNDS)
    body = []
    for mic, sheet in ((1, ("D702", "D703", "D704", "D705")), (2, ("D709", "D710", "D711", "D712"))):
        for leg, inp in (("HOT", "INP"), ("COLD", "INM")):
            pin, cap, amp = (node(f"MIC{mic}_{n}") for n in (leg, f"{leg}_C", inp))
            for a, b, part in ((pin, cap, "C"), (cap, amp, "R")):
                refs = [k for k, p in net.parts.items() if p.part == part and {node(x) for x in p.pins.values()} == {a, b}]
                assert len(refs) == 1, (a, b, refs)
                v = nl.number(net.parts[refs[0]].value)
                # the coupling capacitor at its +20 %, charged to the phantom feed's 12 V as in use
                body.append(f"C{refs[0]} {a} {b} {1.2 * v:.6g} ic={rails['+12V_PH']:.6g}" if part == "C"
                            else f"R{refs[0]} {a} {b} {v:.6g}")
            low = [k for k in sheet if net.parts[k].pins["1"] == f"MIC{mic}_{inp}" and net.parts[k].pins["2"] == "-12V_A"]
            assert len(low) == 1, (mic, inp, low)
            body += lines_for(net, low[0], "", {})
            body += [f"V{mic}{leg} {pin} 0 pwl(0 {rails['+12V_PH']:.6g} {FAULT_AT:.6g} {rails['+12V_PH']:.6g} "
                     f"{FAULT_AT + 1e-7:.7g} -15)"]
    guards = [k for k, p in net.parts.items() if p.part in DIODE_SYMBOLS
              and "-12V_A" in p.pins.values() and set(p.pins.values()) <= GROUNDS | {"-12V_A", "-14V"}]
    assert len(guards) == 2, guards
    for k in guards:
        body += lines_for(net, k, "", {})
    load = sum(ma for rail, ma, _ in LOADS if rail == "-12V_A") / 1000
    for rail in ("-12V_A", "-14V"):
        body.append(f"Crail_{node(rail)[2:]} {node(rail)} 0 {on(rail):.6g} ic={rails[rail]:.6g}")
    body.append(f"Rload {node('-12V_A')} 0 {abs(rails['-12V_A']) / load:.6g}")
    ctl = ["tran 1u 20m uic"]
    for name, rail in (("m12", "-12V_A"), ("m14", "-14V")):
        ctl += [f"meas tran {name} min v({node(rail)})", f"echo RESULT {name} $&{name}"]
    ctl += [f"let above = v({node('-14V')}) - v({node('-12V_A')})", "meas tran ldo max above", "echo RESULT ldo $&ldo",
            "meas tran back when above=0.3 fall=last", f"let ldo_ms = (back - {FAULT_AT:.6g}) * 1000",
            "echo RESULT ldo_ms $&ldo_ms"]
    text = [
        "* wl-xmultitap bench: a sudden -15 V on both mics", HEADER, "*",
        "* Both pins of both XLRs go from the phantom feed's 12 V to a stiff -15 V in 0.1 us, the hub on (hardware",
        "* review 5, m-3): each leg's coupling capacitor (+20 %), its 10 ohm and its lower clamp, the capacitance",
        "* on -12V_A and -14V as the netlist sums it, -12V_A's own load, and the two guards. Left out, each on the",
        "* safe side or noted: the capacitors' resistance; the regulators, which can only pull their rails back up",
        "* toward ground by the load; U108's body diode, which would only help D104. The TVS stands at its",
        "* highest breakdown (standins.lib).", "*", ".include ../standins.lib", *body, ".control",
        *ctl, ".endc", ".end"]
    return "\n".join(text) + "\n"


# The booth's cable and what hangs on it, stood in for (design section 5.6's rules for the lever's sensor and
# the button's two resistors, at their limits): 5 m, 1 ohm and 500 pF a wire (the builder's figures for a
# shielded cable's 28 AWG wires, UNVERIFIED); a ratiometric sensor drawing 5 mA behind 100 nF, 100 ohm out.
BOOTH_WIRE_R, BOOTH_WIRE_C = 1.0, "500p"
BOOTH_SENSOR_R, BOOTH_SENSOR_C, BOOTH_SENSOR_OUT = 1000.0, "100n", 100.0
BOOTH_AT = 50e-6  # each fault comes this long into its run
# case -> (the lever's position, a fraction of its supply; the button; the switches that act at BOOTH_AT;
# the run after it, s). A wire's switch opens; a short's closes. "all" is a plug's pull, its reverse the plug-in.
BOOTH_CASES = {
    "supply_short_sensor": (0.5, "released", ("s_sup_ret",), 200e-6),
    "supply_short_hub": (0.5, "released", ("s_hub_ret",), 200e-6),
    "supply_dead": (0.5, "released", ("o_feed",), 12e-3),
    "supply_open": (0.5, "released", ("o_sup",), 300e-6),
    "supply_open_high": (0.9, "released", ("o_sup",), 300e-6),
    "sense_open": (0.5, "released", ("o_sense",), 200e-6),
    "return_open": (0.5, "released", ("o_ret",), 300e-6),
    "return_open_low": (0.1, "released", ("o_ret",), 300e-6),
    "position_open": (0.5, "released", ("o_pos",), 200e-6),
    "position_open_high": (0.9, "released", ("o_pos",), 200e-6),
    "position_short": (0.5, "released", ("s_pos_ret",), 200e-6),
    "position_to_supply": (0.5, "released", ("s_pos_sup",), 200e-6),
    "lever_unplugged": (0.9, "released", ("o_sup", "o_sense", "o_ret", "o_pos", "o_lpres"), 300e-6),
    "lever_plugged": (0.5, "released", ("c_sup", "c_sense", "c_ret", "c_pos", "c_lpres"), 1e-3),
    "button_short": (0.5, "pressed", ("s_btn_gnd",), 100e-6),
    "button_open": (0.5, "released", ("o_btn",), 100e-6),
    "button_return_open": (0.5, "released", ("o_bret",), 100e-6),
    "button_unplugged": (0.5, "released", ("o_btn", "o_bret", "o_bpres"), 100e-6),
    "button_to_supply": (0.5, "released", ("s_btn_sup",), 100e-6),
    "press": (0.5, "released", ("contact",), 100e-6),
    "release": (0.5, "pressed", ("contact",), 100e-6),
    "film_wet": (0.5, "released", ("s_film_wet",), 100e-6),
    "film_damp": (0.5, "released", ("s_film_damp",), 100e-6),
}
BOOTH_FILMS = {"s_film_wet": 600.0, "s_film_damp": 3300.0}  # a wet film from the button's wire to its return, ohm
BOOTH_VECS = ("BUTTON_N", "BUTTON_FAULT_N", "BOOTH_FAULT_N", "LEVER_PRESENT_N", "BUTTON_PRESENT_N",
              "BUTTON_LEVEL", "BOOTH_5V", "BOOTH_VIN")


def bench_booth(net, rails):
    seeds = ["BOOTH_BUTTON", "BOOTH_BUTTON_PRES", "BOOTH_LEVER_PRES", "BOOTH_5V", "BOOTH_5V_SENSE", "LEVER_POS"]
    feed = [k for k, p in net.parts.items() if p.part == "R" and set(p.pins.values()) == {"+12V_A", "BOOTH_VIN"}]
    if len(feed) != 1:
        raise ValueError(f"want one resistor from +12V_A to BOOTH_VIN, found {feed}")
    r = region(net, seeds, ANALOG_RAILS, skip={*net.refs_of("RP2354A"), *feed})
    hub = {n: node(n) for n in seeds}
    bseries, bacross = (nl.number(v) for v in (sheet_booth.BUTTON_SERIES, sheet_booth.BUTTON_ACROSS))
    wires = {"o_sup": ("BOOTH_5V", "far_sup"), "o_sense": ("BOOTH_5V_SENSE", "far_sup"), "o_ret": (None, "far_ret"),
             "o_pos": ("LEVER_POS", "far_pos"), "o_lpres": ("BOOTH_LEVER_PRES", "far_ret"),
             "o_btn": ("BOOTH_BUTTON", "far_btn"), "o_bret": (None, "far_bret"),
             "o_bpres": ("BOOTH_BUTTON_PRES", "far_bret")}
    shorts = {"s_sup_ret": ("far_sup", "far_ret"), "s_hub_ret": (hub["BOOTH_5V"], "0"),
              "s_pos_ret": ("far_pos", "far_ret"), "s_pos_sup": ("far_pos", "far_sup"),
              "s_btn_gnd": ("far_btn", "far_bret"), "s_btn_sup": ("far_btn", "far_sup"),
              **{k: ("far_btn", f"film_{k}") for k in BOOTH_FILMS}}
    stim = [f"* The cable: each wire a switch, {BOOTH_WIRE_R:g} ohm and {BOOTH_WIRE_C}; a fault opens or closes a switch.",
            ".model SW_W SW(Ron=10m Roff=1e10 Vt=0.5 Vh=0.05)",
            f"* Its control: before to after at {BOOTH_AT:g} s, set for each case below (alterparam, reset).",
            ".param POS=0.5"]
    for k in [*wires, *shorts, "o_feed", "contact"]:
        stim += [f".param {k}_0={0 if k in shorts or k == 'contact' else 1} {k}_1={0 if k in shorts or k == 'contact' else 1}",
                 f"V{k} g_{k} 0 pwl(0 {{{k}_0}} {BOOTH_AT:g} {{{k}_0}} {BOOTH_AT + 1e-8:.8g} {{{k}_1}})"]
    for k, (a, b) in wires.items():
        a = hub[a] if a else "0"
        stim += [f"S{k} {a} w_{k} g_{k} 0 SW_W", f"Rw_{k} w_{k} {b} {BOOTH_WIRE_R:g}"]
        if a != "0":
            stim.append(f"Cw_{k} {a} 0 {BOOTH_WIRE_C}")
    for k, (a, b) in shorts.items():
        stim.append(f"S{k} {a} {b} g_{k} 0 SW_W")
    stim += [f"* The lever's supply resistor ({feed[0]}), cut for the dead supply.",
             f"So_feed {node('+12V_A')} feed_x g_o_feed 0 SW_W",
             f"Rfeed feed_x {node('BOOTH_VIN')} {nl.number(net.parts[feed[0]].value):g}",
             "* The lever's sensor, ratiometric; the button with its two resistors.",
             f"Rsens far_sup far_ret {BOOTH_SENSOR_R:g}", f"Csens far_sup far_ret {BOOTH_SENSOR_C}",
             "Bsens so far_ret V = {POS} * V(far_sup,far_ret)", f"Rsout so far_pos {BOOTH_SENSOR_OUT:g}",
             f"Rb1 far_btn b_x {bseries:g}", f"Rb2 b_x far_bret {bacross:g}", "Scontact b_x far_bret g_contact 0 SW_W",
             *(f"R{k} film_{k} far_bret {r:g}" for k, r in BOOTH_FILMS.items())]
    ctl = ["set wr_singlescale", "set wr_vecnames", "option numdgt=8"]
    vecs = " ".join([*(f"v({node(v)})" for v in BOOTH_VECS), f"v({code_node('ADC_LEVER')})"])
    names = [*wires, *shorts, "o_feed", "contact"]
    # the button's contact is normally closed: closed at rest, opened by a press (design section 5.6)
    for case, (pos, button, acts, run) in BOOTH_CASES.items():
        state = {k: [0, 0] if k in shorts else [1, 1] for k in names}
        state["contact"] = [0, 0] if button == "pressed" else [1, 1]
        for a in acts:
            k = "o_" + a[2:] if a.startswith("c_") else a
            before = 0 if a.startswith("c_") else state[k][0]
            state[k] = [before, 1 - before]
        ctl.append(f"alterparam POS = {pos}")
        for k, (v0, v1) in state.items():
            ctl += [f"alterparam {k}_0 = {v0}", f"alterparam {k}_1 = {v1}"]
        step = 0.2e-6 if run <= 1e-3 else 5e-6
        ctl += ["reset", f"tran {step:g} {BOOTH_AT + run:.6g} 0 {step:g}", f"wrdata booth_{case}.data {vecs}"]
    about = ["The booth's lever and button (design section 5.6), each fault of their cable in turn, from the hub's",
             "connector to the MCU's pins and the lever's code. The cable, the sensor and the button's resistors are stood",
             "in for at the limits design section 5.6 sets (BOOTH_WIRE_R and on in gen_benches.py). Each case is one `.tran`."]
    return deck("wl-xmultitap bench: the booth's lever and button, and their cable's faults", net, r, about, stim, ctl,
                {k: v for k, v in rails.items() if k != "BOOTH_5V"}, options=GEAR)  # the lever's own regulator is in the bench


def _tia_rf(net) -> str:
    rs = [ref for ref, p in net.parts.items()
          if p.part == "R" and not p.dnp and set(p.pins.values()) == {"PD1_TIA", "PD1_SJ"}]
    if len(rs) != 1:
        raise ValueError(f"want one fitted resistor from PD1_TIA to PD1_SJ, found {rs}")
    return rs[0]


# The full estimated load, per rail (Task 14): each part at its data sheet's maximum where one is
# given, else as noted; read 2026-12-19/20 (docs/hardware/parts.md). The swap bench draws these.
LOADS = (
    ("+3V3", 50.0, "RP2350, both cores and the PIO at 150 MHz: UNVERIFIED, the builder's figure (its data "
                   "sheet gives typical cases only, Table 1693 p.1344: 51.1 mW for hello_serial)"),
    ("+3V3", 31.0, "AFBR-1624Z, ICCT maximum (AV02-4369EN p.9)"),
    ("+3V3", 30.0, "AFBR-2624Z, ICCR maximum (AV02-4369EN, receiver electrical characteristics)"),
    ("+3V3", 10.0, "TLV3502, 5 mA maximum a channel, two (SBOS321E p.5)"),
    ("+3V3", 1.4, "MCP4728, IDD maximum (DS22187E p.3)"),
    ("+3V3", 0.3, "ADS8588S DVDD, maximum (SBAS642A p.10)"),
    ("+3V3", 1.4, "I2C pull-ups, 2 x 4.7 kOhm, both low (ARITH)"),
    ("+3V3", 1.4, "status LED, 1 kOhm from a GPIO (ARITH, about 1.9 V across the LED)"),
    ("+5V0", 171.0, "edge LEDs, both lit, 85.5 mA each at the most (parts.md, Edges, ARITH)"),
    ("+3V3", 4.0, "the booth's button loop, dividers and pull-ups with every line low, and a TLV9024 (ARITH)"),
    ("+5V0", 150.0, "ambient cable's TPS2553 at its current limit's maximum, RILIM 210 kOhm (SLVS841G p.7)"),
    ("+12V_A", 31.4, "OPA2197 x 6, 1.3 mA maximum an amplifier (SBOS737C p.8), and THAT 1512 x 2, 7.9 mA "
                     "maximum (600031 Rev 09 p.2)"),
    ("+12V_A", 31.0, "the lever's supply with its cable shorted, 12.05 V over 390 ohm (ARITH)"),
    ("-12V_A", 31.4, "the op amps and preamplifiers, on the negative rail"),
    ("+12V_PH", 9.9, "two mics at 4.8 mA (design section 5.1) and the INA181s' 75 uA bias currents (SBOS793H p.8)"),
    ("+5V_A", 24.0, "ADS8588S AVDD, IAVDD_DYN maximum (SBAS642A p.10)"),
    ("+5V_A", 0.52, "INA181 x 2, IQ 260 uA maximum (SBOS793H p.8), on +5V_A since Task 15e (review I-4)"),
    ("+5V_A", 0.7, "the booth's supply divider and a TLV9024 (ARITH; SNOSDA3H p.10)"),
)
# The packs, stood in for: two cells in series (XH-010; no NP-F data sheet read). The internal
# resistance is the builder's figure, UNVERIFIED.
PACK_FULL_V = 8.4
PACK_LOW_V = (7.2, 6.6)  # nominal 3.6 V a cell, and XH-010's "critical" placeholder 6.60 V
PACK_R = 0.2
# Each bay's cable (case design section 7, hardware review 4, I-3): the 0.39 ohm +5 % resistor and the
# 3 A fuse's 31.1 mOhm typical cold resistance (Littelfuse ATOF data sheet, 09/27/2024, p.2). (ARITH)
CABLE_R = 0.39 * 1.05 + 0.0311
PULL_AT, PULL_AT_S = "2m", 2e-3
# The buck's EN/SYNC falling threshold at its maximum, so the bench turns it off at the highest bus
# voltage it could (SLVSFP4B p.5: VL_EN 0.87 0.90 0.93 V).
VEN_OFF = 0.93
BUCK_RL = 0.1  # the 2.2 uH inductor's resistance: UNVERIFIED (XH-023), the builder's figure
BUCK_EFF, BOOST_EFF = 0.85, 0.75  # UNVERIFIED, the builder's conservative figures (standins.lib)


def bench_swap(net, rails, pulled: str):
    r = sheet_region(net, "/power/")
    other = "B" if pulled == "A" else "A"
    params = {}
    for ref in net.refs_of("TPS62913"):
        _, v = setpoint(net, ref)
        params[ref] = f"VSET={v:.6g} VEN_OFF={VEN_OFF} RL={BUCK_RL} EFF={BUCK_EFF}"
    for ref in net.refs_of("TPS65131"):
        vp, vn = tps65131_setpoints(net, ref)
        params[ref] = f"VPOS_SET={vp:.6g} VNEG_SET={vn:.6g} EFF={BOOST_EFF}"
    stim = [f"* The packs: {pulled} supplying at {PACK_FULL_V} V and pulled at {PULL_AT}; {other} present at .param VLOW."]
    stim += [f".param VLOW={PACK_LOW_V[0]}"]
    for bay, v in ((pulled, f"{PACK_FULL_V}"), (other, "{VLOW}")):
        stim += [f"Vpack_{bay} cell_{bay} 0 dc {v}", f"Rpack_{bay} cell_{bay} contact_{bay} {PACK_R + CABLE_R:.4g}"]
    stim += [f"Spull contact_{pulled} {node('BAY_' + pulled)} pull 0 SW_PULL",
             f"Vpull pull 0 pwl(0 1 {PULL_AT} 1 {PULL_AT_S + 1e-6:.6g} 0)",
             f"Rcontact contact_{other} {node('BAY_' + other)} 1m",
             ".model SW_PULL SW(Ron=1m Roff=1e12 Vt=0.5 Vh=0.1)",
             "* The full estimated load (LOADS in gen_benches.py): constant currents while each rail is above",
             "* half its set point, falling in proportion below that (so the operating point can be found;",
             "* the test holds every rail far above its knee)."]
    setpoints = rail_voltages(net)
    totals: dict[str, float] = {}
    for rail, ma, _ in LOADS:
        totals[rail] = totals.get(rail, 0.0) + ma
    for rail, ma in totals.items():
        knee = 0.5 * setpoints[rail]
        sign = 1 if knee > 0 else -1
        stim.append(f"Bload_{node(rail)[2:]} {node(rail)} 0 I = {sign * ma / 1000:.6g} * "
                    f"min(max(V({node(rail)}) / {knee:.6g}, 0), 1)")

    watch = ["VBUS", "+5V0", "+14V", "-14V", "+3V3", "+12V_A", "+12V_PH", "+5V_A", "-12V_A", "P5V0_EN"]
    vecs = " ".join(f"v({node(n)})" for n in watch)
    ctl = ["set wr_singlescale", "set wr_vecnames", "option numdgt=9"]
    for i, low in enumerate(PACK_LOW_V):
        ctl += [f"alterparam VLOW = {low}", "reset", "tran 1u 10m 0 1u",
                f"wrdata swap_{pulled.lower()}_{i}.data {vecs} i(Vpack_{pulled}) i(Vpack_{other})"]
    about = [f"Sheet power, the pack swap (design section 9): bay {pulled} supplies (it is the higher pack) and is pulled",
             f"at {PULL_AT}; bay {other} stays, at each of {', '.join(str(v) for v in PACK_LOW_V)} V. To 10 ms.",
             f"Each pack {PACK_R} ohm inside and its cable's fuse and resistor, {CABLE_R:.3g} ohm.",
             "Loads per rail (mA, LOADS): " + ", ".join(f"{k} {v:g}" for k, v in totals.items()) + "."]
    # Every rail is made on this sheet, by the parts the bench runs: none is an ideal source here.
    return deck(f"wl-xmultitap bench: pack swap, bay {pulled} pulled", net, r, about, stim, ctl, {}, params)


def build(net: nl.Netlist | None = None) -> dict[Path, str]:
    net = net or nl.load()
    rails = rail_voltages(net)
    return {
        BENCHES / "mic1_front.cir": bench_mic_front(net, rails),
        BENCHES / "mic1_back.cir": bench_mic_back(net, rails),
        BENCHES / "tilt.cir": bench_tilt(net, rails),
        BENCHES / "joystick.cir": bench_joystick(net, rails),
        BENCHES / "pd1.cir": bench_pd(net, rails),
        BENCHES / "booth.cir": bench_booth(net, rails),
        BENCHES / "mic_fault.cir": bench_mic_fault(net, rails),
        BENCHES / "swap_a.cir": bench_swap(net, rails, "A"),
        BENCHES / "swap_b.cir": bench_swap(net, rails, "B"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 if a bench is not current")
    args = ap.parse_args(argv)
    files = build()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text() != text]
    for p in stale:
        print(("not current: " if args.check else "wrote ") + str(p.relative_to(HERE.parents[1])))
        if not args.check:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(files[p])
    if not stale:
        print(f"{len(files)} benches current")
    return 1 if (args.check and stale) else 0


if __name__ == "__main__":
    sys.exit(main())
