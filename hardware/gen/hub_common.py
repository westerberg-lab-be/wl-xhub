"""What every sheet generator here shares: a deterministic `uid()`, the KiCad symbol directory, and
`Sheet`, which places a part and names the net on each of its pins.

Connectivity is by global label, the copied kicad_sch.py's convention: every pin gets a label with
its net's name at its own end, or a no-connect flag, and no wires are drawn. A net's name is therefore
the same on every sheet; a net used on one sheet only still carries a name local enough not to
collide (`P5V0_FB`, not `FB`).

Parts sit in rows on a 2.54 mm grid, each in a cell wide enough that no two pins' labels can meet.
"""

from __future__ import annotations

import os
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


_NAMESPACE = uuid.UUID("6f1c9a52-6d0e-4c4b-9a7e-2a0d5e0b7c11")  # this repository's, fixed once
_counter = [0]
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
        x, y = self._cell(pins)
        ref = ref or self.sch.next_ref(prefix)
        self.sch.place(lib, sym, ref, value, x, y, unit=unit, footprint=footprint, extra_props=props, dnp=dnp)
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
