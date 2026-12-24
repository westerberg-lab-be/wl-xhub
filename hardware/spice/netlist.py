"""The hub's netlist as KiCad builds it (Task 14): `kicad-cli sch export netlist` in KiCad's own
s-expression format, read into parts, their pins and the nets. The SPICE benches
(`hardware/spice/gen_benches.py`) take every part and value from here, never from the generator's
Python, so a bench simulates what the schematic draws.

A part KiCad marks "do not populate" is kept, with `dnp` set; the benches leave it out.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HUB_SCH = ROOT / "hardware" / "hub" / "hub.kicad_sch"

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
    if len(stack) != 1 or len(stack[0]) != 1:
        raise ValueError("unbalanced s-expression")
    return stack[0][0]


def _children(node, key: str) -> list:
    return [c for c in node[1:] if isinstance(c, list) and c and c[0] == key]


def _child(node, key: str):
    found = _children(node, key)
    if len(found) != 1:
        raise ValueError(f"expected one ({key} ...) in ({node[0]} ...), found {len(found)}")
    return found[0]


def _value(node, key: str) -> str:
    return _child(node, key)[1]


@dataclass
class Part:
    ref: str
    value: str
    lib: str
    part: str
    sheet: str
    dnp: bool
    pins: dict[str, str] = field(default_factory=dict)  # pin number -> net
    pin_names: dict[str, str] = field(default_factory=dict)  # pin number -> the symbol's pin name


class Netlist:
    def __init__(self, text: str):
        tree = parse_sexpr(text)
        libpins: dict[tuple[str, str], dict[str, str]] = {}
        for lp in _children(_child(tree, "libparts"), "libpart"):
            pins = {}
            if _children(lp, "pins"):
                for p in _children(_child(lp, "pins"), "pin"):
                    pins[_value(p, "num")] = _value(p, "name")
            libpins[(_value(lp, "lib"), _value(lp, "part"))] = pins
        self.parts: dict[str, Part] = {}
        for comp in _children(_child(tree, "components"), "comp"):
            src = _child(comp, "libsource")
            props = {_value(p, "name") for p in _children(comp, "property")}
            lib, part = _value(src, "lib"), _value(src, "part")
            ref = _value(comp, "ref")
            self.parts[ref] = Part(ref, _value(comp, "value"), lib, part, _value(_child(comp, "sheetpath"), "names"),
                                   "dnp" in props, pin_names=dict(libpins.get((lib, part), {})))
        self.nets: dict[str, list[tuple[str, str]]] = {}
        for net in _children(_child(tree, "nets"), "net"):
            name = _value(net, "name")
            nodes = [(_value(n, "ref"), _value(n, "pin")) for n in _children(net, "node")]
            self.nets[name] = nodes
            for ref, pin in nodes:
                self.parts[ref].pins[pin] = name

    def net_of(self, ref: str, pin: str) -> str:
        return self.parts[ref].pins[pin]

    def refs_of(self, part: str) -> list[str]:
        return sorted(r for r, p in self.parts.items() if p.part == part)


def export(sch: Path = HUB_SCH) -> str:
    """KiCad's netlist of a schematic, as text (needs kicad-cli on PATH)."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "net.net"
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out), str(sch)],
                       check=True, capture_output=True, text=True)
        return out.read_text()


def load(sch: Path = HUB_SCH) -> Netlist:
    return Netlist(export(sch))


_SCALE = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "k": 1e3, "M": 1e6, "G": 1e9}


def number(text: str) -> float:
    """A schematic value's leading number: "2.15k" 2150, "470u 25V" 470e-6, "10" 10."""
    t = text.split()[0]
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)([pnuµmkMG]?)", t)
    if not m:
        raise ValueError(f"not a component value: {text!r}")
    return float(m.group(1)) * _SCALE.get(m.group(2), 1.0)
