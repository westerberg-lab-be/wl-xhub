"""The files that go to PCBWay (the plan's Task 17): current, complete, and every part known."""

import csv
import re
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hardware" / "gen"))

import export_fab  # noqa: E402
import gen_fab  # noqa: E402

PARTS_MD = ROOT / "docs" / "hardware" / "parts.md"
COPPER = {"hub": 6, "amb": 2, "air": 2, "standin": 2}


def _bom(board):
    return list(csv.DictReader((ROOT / "hardware" / board / "fab" / f"{board}-bom-pcbway.csv").open()))


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_fab_outputs_are_current(board):
    assert not gen_fab.stale(board), "run python3 hardware/gen/gen_fab.py"


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_every_copper_layer_is_in_the_zip(board):
    fab = ROOT / "hardware" / board / "fab"
    with zipfile.ZipFile(fab / f"{board}-gerber.zip") as z:
        names = z.namelist()
        assert all(z.read(n) == (fab / "gerber" / n).read_bytes() for n in names)
    assert len([n for n in names if "_Cu." in n]) == COPPER[board], names
    assert {f"{board}-PTH.drl", f"{board}-NPTH.drl", f"{board}-Edge_Cuts.gm1"} <= set(names)


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_bom_has_no_blank_mpn_or_substitute(board):
    rows = _bom(board)
    assert rows
    for r in rows:
        assert r["MPN"] and r["Manufacturer"] and r["Description"] and r["Package"], r
        assert r["Substitutes"] in ("Yes", "No") and r["Type"] in ("SMD", "THT"), r
    # every fitted part of the schematic, once; the quantity is the designators' count but for the sockets
    refs = [x for r in rows for x in r["Designator"].split(",")]
    want = [p["Reference"] for p in gen_fab.fitted(ROOT / "hardware" / board / f"{board}.kicad_sch")]
    assert sorted(refs) == sorted(want)
    each = dict(gen_fab.SOCKETED.values())
    assert all(int(r["Qty"]) == len(r["Designator"].split(",")) * each.get(r["MPN"], 1) for r in rows)


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_every_bom_mpn_is_in_parts_md(board):
    """Each part is named in parts.md by its part number, or, for the generic resistors, by its series
    there: `RC0603FR-07` and the rest."""
    text = PARTS_MD.read_text(encoding="utf-8")
    missing = [r["MPN"] for r in _bom(board) if not re.search(rf"(?<![\w-]){re.escape(r['MPN'])}(?![\w-])", text)]
    assert not missing, missing


def test_nothing_in_the_parts_list_is_unused():
    used = {r["MPN"] for b in gen_fab.BOARDS for r in _bom(b)} | set(gen_fab.SOCKETED)
    assert used == set(gen_fab.parts_bought())


def test_only_generic_parts_may_be_substituted():
    """Yes only where the Description is the whole specification: thick-film resistors, ceramic
    capacitors with their dielectric, plain pin headers and sockets."""
    for mpn, r in gen_fab.parts_bought().items():
        generic = re.fullmatch(r"RC\d{4}F[RK]-07\w+", mpn) or re.search(r"\((C0G|X7R) required", r["Description"]) \
            or re.match(r"(Pin header|Socket strip),", r["Description"])
        assert (r["Substitutes"] == "Yes") == bool(generic), r


def test_a_part_without_a_number_stops_the_run():
    part = {"Reference": "R1", "Value": "1k", "Footprint": "a:b", "MPN": "", "Manufacturer": ""}
    with pytest.raises(export_fab.FabError, match="no MPN"):
        gen_fab.bom([part], {"R1": "SMD"})
    with pytest.raises(export_fab.FabError, match="no row"):
        gen_fab.bom([{**part, "MPN": "RC0603FR-071KL", "Manufacturer": "Somebody"}], {"R1": "SMD"})


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_readme_carries_the_order_rules(board):
    """The lab's standard order, and the one combination PCBWay's form must not get."""
    text = " ".join((ROOT / "hardware" / board / "fab" / "README.md").read_text(encoding="utf-8").split())
    for words in ("PCBWay", "5 boards", "1 assembled", "Turnkey",
                  "Never choose \"Via in pad\" together with \"All vias filled with resin and capped\""):
        assert words in text, words


@pytest.mark.parametrize("board", gen_fab.BOARDS)
def test_the_readme_counts_the_bom(board):
    """The order form's "Unique parts" figures in fab/README.md are the BOM's: lines, and parts and lines by type."""
    rows, readme = _bom(board), (ROOT / "hardware" / board / "fab" / "README.md").read_text()
    said = re.search(r"Unique parts; SMD, through-hole \| (.+?) \|", readme).group(1)
    smd, tht = ([int(r["Qty"]) for r in rows if (r["Type"] == "SMD") is s] for s in (True, False))
    assert [int(n) for n in re.findall(r"\d+", said)] == [len(rows), sum(smd), len(smd), sum(tht), len(tht)], said
