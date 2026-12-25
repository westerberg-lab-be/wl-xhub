"""The assembly drawing sent with the order (XH-080): every fitted part once, legible, its direction marked."""

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hardware" / "gen"))

import assembly_drawing as ad  # noqa: E402

LETTER_PT = 1.9  # the smallest designator, an 0402's, in points: a vector drawing, read enlarged


@pytest.fixture(scope="module")
def drawn():
    items, outline, holes = ad.parts()
    sheets, lettered = ad.pages(items, outline, holes)
    return {p.ref: p for p in items}, sheets, lettered


def test_the_drawing_is_the_boards():
    assert ad.OUT.read_bytes() == ad.build(), "run hardware/gen/assembly_drawing.py"


def test_every_part_is_lettered_once(drawn):
    items, _, lettered = drawn
    refs = set(re.findall(r'\(property "Reference" "([^"]+)"', ad.BOARD.read_text()))
    assert set(items) == {r for r in refs if not re.match(r"(TP|NT|FID|H)\d", r)}
    assert sorted(r for sheet in lettered for r in sheet) == sorted(items)


def test_no_two_designators_meet_and_all_are_on_the_sheet(drawn):
    items, _, lettered = drawn
    bad = []
    for sheet in lettered:
        boxes = sorted(sheet.items())
        for i, (r, a) in enumerate(boxes):
            if a[0] < 10 or a[1] < 20 or a[2] > ad.PAGE[0] - 10 or a[3] > ad.PAGE[1] - 8:
                bad.append(f"{r} off the sheet: {a}")
            if items[r].label[2] * ad.SCALE * ad.PT < LETTER_PT:
                bad.append(f"{r}: {items[r].label[2] * ad.SCALE * ad.PT:.2f} pt")
            bad += [f"{r} meets {q}" for q, b in boxes[i + 1:]
                    if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]]
    assert not bad, "\n".join(bad)


def test_each_direction_is_marked_and_each_bipolar_part_says_so(drawn):
    """The mark is on the pad the schematic makes the cathode, the + or pin 1; the four coupling
    capacitors and the two CG are BP and carry no mark."""
    items, _, _ = drawn
    for ref, p in items.items():
        if ref[0] in "DUQ" or "CP_" in p.lib:
            assert p.pin1, f"{ref}: no mark"
    from test_layout import board
    fps = board("hub")["fps"]
    for ref, p in items.items():
        if p.pin1:
            at = ((p.pin1[0] + p.pin1[2]) / 2, (p.pin1[1] + p.pin1[3]) / 2)
            first = next(q for q in fps[ref]["pads"] if q["num"] in ("1", "A1"))
            assert at == pytest.approx((first["x"], first["y"]), abs=1e-3), f"{ref}: the mark is not on pad 1"
            assert p.mark != "+" or first["net"] == "VBUS", ref
            assert p.mark != "cathode" or fps[ref]["lib_id"].split(":")[1].startswith(("D_", "LED_")), ref
    assert {r for r, p in items.items() if p.bipolar} == {"C707", "C708", "C709", "C720", "C721", "C722"}
    assert not any(p.pin1 for p in items.values() if p.bipolar)
    assert {r for r, p in items.items() if p.mark == "+"} == {"C105", "C106"}


@pytest.mark.parametrize("name", sorted(ad.SMALL))
def test_the_small_boards_drawing(name):
    """One sheet each: the committed drawing is the board's, and every part is lettered once, legible, off every
    other's letters, on the sheet and clear of the notes, with its mark on pad 1."""
    from test_layout import board
    assert ad.out_path(name).read_bytes() == ad.build(name), "run hardware/gen/assembly_drawing.py"
    items, outline, holes = ad.parts(name)
    fps = board(name)["fps"]
    assert {p.ref for p in items} == {r for r in fps if not re.match(r"(TP|NT|FID|H)\d", r)}
    assert len(holes) == sum(r.startswith("H") for r in fps) and holes
    k = ad.SMALL[name].scale
    boxes = sorted(ad.small_sheet(name, items, outline, holes)[1].items())
    assert [r for r, _ in boxes] == sorted(p.ref for p in items)
    for i, (r, a) in enumerate(boxes):
        assert 10 < a[0] and a[2] < ad.NOTES_X - 5 and 20 < a[1] and a[3] < ad.PAGE[1] - 8, f"{r} off the sheet: {a}"
        for q, b in boxes[i + 1:]:
            assert not (a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]), f"{r} meets {q}"
    for p in items:
        assert p.label[2] * k * ad.PT >= LETTER_PT, p.ref
        if p.ref[0] in "DUJ":
            at = ((p.pin1[0] + p.pin1[2]) / 2, (p.pin1[1] + p.pin1[3]) / 2)
            first = next(q for q in fps[p.ref]["pads"] if q["num"] == "1")
            assert at == pytest.approx((first["x"], first["y"]), abs=1e-3), f"{p.ref}: the mark is not on pad 1"
    assert {p.ref for p in items if p.dnp} == ({"R121", "R122"} if name == "amb" else set())
