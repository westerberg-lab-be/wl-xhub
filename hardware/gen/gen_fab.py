"""The files PCBWay needs to make and assemble this repository's boards (the plan's Task 17).

    python3 hardware/gen/gen_fab.py [hub|amb|air|standin ...] [--check]

Writes, for each board, from its committed board and schematic, into hardware/<board>/fab/:

    gerber/<board>-*.g*            the Gerbers, every copper layer the board has (six on the hub),
                                   pastes, silkscreens, masks, outline, and the job file
    gerber/<board>-*.drl, -drl_map.gbr   Excellon drill files, plated and unplated, and their maps
    <board>-gerber.zip             gerber/ zipped, the one file PCBWay's quote form takes
    <board>-pos.csv                KiCad's position file, every placed footprint (mm)
    <board>-bom-pcbway.csv         the turnkey BOM: Line#, Qty, Designator, MPN, Manufacturer,
                                   Description, Package, Type (SMD/THT), Substitutes (Yes/No)
    <board>-cpl-pcbway.csv         the centroid: Designator, Mid X, Mid Y, Layer, Rotation, the BOM's
                                   SMD parts only

`--check` writes nothing and exits 1 if a committed file differs. The plotting is export_fab.py's (wl-sync's,
copied and pinned), pointed at each board's own layers by fab_layers.py; every write-time stamp is
fixed, so the same board gives the same bytes. The zones are plotted as the board file holds them.

The BOM's part numbers and makers are the schematic's own MPN and Manufacturer fields; what the
schematic does not hold, the Description and whether PCBWay may offer a substitute, is
hardware/gen/parts_bought.csv, one row per part number. A fitted part without an MPN, a part number
with no row there, or a row whose maker differs from the schematic's, stops the run. The rule for
Substitutes: Yes for 1 % resistors, ceramic capacitors and plain headers, whose Description is the
whole specification; No for everything else (the +-14 V rails' 4.7 and 10 uF 1206 capacitors, whose
capacitance under voltage no Description gives, ICs, optics, diodes, inductors, 0.1 % resistors,
electrolytics, connectors that meet a panel or a mate). Positions the schematic marks DNP, and test
pads, net ties, fiducials, holes and the case stud (`hub_common.NOT_BOUGHT`), are on no line.

A part that stands in sockets is bought by the lab, and PCBWay buys and solders the sockets (SOCKETED).
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import export_fab  # noqa: E402
import fab_layers  # noqa: E402

HARDWARE = HERE.parent
BOARDS = ("hub", "amb", "air", "standin")
PARTS = HERE / "parts_bought.csv"
BOM_HEADER = ["Line#", "Qty", "Designator", "MPN", "Manufacturer", "Description", "Package", "Type", "Substitutes"]
CPL_HEADER = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
# The Pico 2 plugs into two 1 x 20 sockets, which are what is soldered: part -> (what is, how many each).
SOCKETED = {"SC1631": ("PPTC201LFBN-RC", 2)}


def parts_bought() -> dict[str, dict]:
    rows = list(csv.DictReader(io.StringIO(PARTS.read_text())))
    out = {r["MPN"]: r for r in rows}
    assert len(out) == len(rows), "parts_bought.csv: a part number twice"
    for r in rows:
        if r["Substitutes"] not in ("Yes", "No") or not r["Description"] or not r["Manufacturer"]:
            raise export_fab.FabError(f"parts_bought.csv: {r['MPN']}: a blank field, or Substitutes not Yes or No")
    return out


def fitted(sch: Path) -> list[dict]:
    """One row per fitted, bought symbol of the schematic: Reference, Footprint, MPN, Manufacturer."""
    fields = "Reference,Value,Footprint,MPN,Manufacturer,${DNP}"
    with tempfile.TemporaryDirectory() as t:
        f = Path(t) / "bom.csv"
        export_fab.kicad_cli("sch", "export", "bom", "--output", str(f), "--fields", fields, "--labels",
                             fields.replace("${DNP}", "DNP"), "--group-by", "", str(sch))
        return [r for r in csv.DictReader(io.StringIO(f.read_text())) if not r["DNP"]]


def bom(parts: list[dict], types: dict[str, str]) -> list[list]:
    """PCBWay's turnkey BOM, one line per part number, in order of its first designator."""
    bought = parts_bought()
    key = export_fab._key
    lines: dict[str, dict] = {}
    for p in sorted(parts, key=lambda p: key(p["Reference"])):
        ref, mpn, maker = p["Reference"], p["MPN"], p["Manufacturer"]
        if not mpn:
            raise export_fab.FabError(f"{ref} ({p['Value']}): fitted, and no MPN in the schematic")
        if mpn not in bought or bought[mpn]["Manufacturer"] != maker:
            raise export_fab.FabError(f"{ref}: {mpn} of {maker!r} has no row in parts_bought.csv")
        mpn, each = SOCKETED.get(mpn, (mpn, 1))
        fp = p["Footprint"].split(":", 1)[-1]
        line = lines.setdefault(mpn, {"refs": [], "qty": 0, "fps": [], "type": types[ref]})
        if line["type"] != types[ref]:
            raise export_fab.FabError(f"{mpn}: one part number both SMD and through-hole")
        if fp not in line["fps"]:  # one part on two lands (the MCU's 0402s on Raspberry Pi's): both named
            line["fps"].append(fp)
        line["refs"].append(ref)
        line["qty"] += each
    return [[i, v["qty"], ",".join(v["refs"]), mpn, bought[mpn]["Manufacturer"], bought[mpn]["Description"],
             " / ".join(v["fps"]), v["type"], bought[mpn]["Substitutes"]] for i, (mpn, v) in enumerate(lines.items(), 1)]


def centroid(lines: list[list], pos: list[dict]) -> list[list]:
    at = {p["Ref"]: p for p in pos}
    refs = sorted((r for line in lines if line[7] == "SMD" for r in line[2].split(",")), key=export_fab._key)
    lost = [r for r in refs if r not in at]
    if lost:
        raise export_fab.FabError(f"in the BOM but not in the position file: {lost}")
    return [[r, f"{float(at[r]['PosX']):.4f}mm", f"{float(at[r]['PosY']):.4f}mm",
             "Top" if at[r]["Side"] == "top" else "Bottom", f"{float(at[r]['Rot']):g}"] for r in refs]


def export(board: str, out: Path) -> list[str]:
    """Every fab file of `board` into `out`; returns their names, relative to it."""
    path = HARDWARE / board / f"{board}.kicad_pcb"
    names = [f"gerber/{n}" for n in fab_layers.plot(board, out)]
    export_fab.zip_gerbers(out / "gerber", out / f"{board}-gerber.zip")
    pos = export_fab.positions(path, out / f"{board}-pos.csv")
    lines = bom(fitted(path.with_suffix(".kicad_sch")), export_fab.footprint_types(path.read_text()))
    export_fab.write_csv(out / f"{board}-bom-pcbway.csv", BOM_HEADER, lines)
    export_fab.write_csv(out / f"{board}-cpl-pcbway.csv", CPL_HEADER, centroid(lines, pos))
    return sorted(names + [f"{board}-{f}" for f in ("gerber.zip", "pos.csv", "bom-pcbway.csv", "cpl-pcbway.csv")])


def stale(board: str) -> list[str]:
    """The committed fab files of `board` that differ from a fresh export, are missing, or are extra."""
    fab = HARDWARE / board / "fab"
    with tempfile.TemporaryDirectory() as t:
        names = export(board, Path(t))
        bad = [n for n in names if not (fab / n).exists() or (fab / n).read_bytes() != (Path(t) / n).read_bytes()]
    extra = {f"gerber/{p.name}" for p in (fab / "gerber").glob("*")} - set(names)
    return sorted(bad) + sorted(f"{n} (not written any more)" for n in extra)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("board", nargs="*", help=f"any of {', '.join(BOARDS)} (default: all)")
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 if a committed file is stale")
    a = ap.parse_args(argv)
    unknown = set(a.board) - set(BOARDS)
    if unknown:
        ap.error(f"no such board: {sorted(unknown)}")
    code = 0
    for board in a.board or BOARDS:
        if a.check:
            bad = stale(board)
            print(f"{board}: " + ("current" if not bad else "STALE: " + ", ".join(bad)))
            code |= bool(bad)
            continue
        fab = HARDWARE / board / "fab"
        for old in (fab / "gerber").glob("*"):
            old.unlink()
        fab.mkdir(exist_ok=True)
        print(f"{board}: {len(export(board, fab))} files in {fab.relative_to(HARDWARE.parent)}")
    return code


if __name__ == "__main__":
    sys.exit(main())
