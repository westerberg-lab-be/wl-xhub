# Copied from wl-xtilt (https://github.com/westerberg-lab-be/wl-xtilt), hardware/gen/board_schematic_diff.py
# at commit 649a59d1e23b1509ffcd0c3348b021036482e815, under wl-xtilt's license, Apache-2.0 (the same as this
# repository's code). The plan's Task 15. Everything below this header is that file, byte for byte:
#
#   git -C <wl-xtilt> show 649a59d1e23b1509ffcd0c3348b021036482e815:hardware/gen/board_schematic_diff.py | diff - <(tail -n +13 board_schematic_diff.py)
#
# Do not edit below the header; a fix belongs upstream first, then here, with forked_from.commit
# moved in wl.yaml. tests/test_layout.py reads the two maps it compares: the committed board's
# footprints and KiCad's own netlist of the schematic. The repository was named wl-shook at that commit.
#
#
#
"""Compare what the board says a designator is against what the schematic says.

Deliberately dumb: it takes two {ref: (value, footprint)} maps and reports
differences. Reading those maps out of the real files is the caller's job, so this
logic can be unit-tested without a board on disk.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Disagreement:
    ref: str
    field: str          # "value" | "footprint" | "missing-from-board" | "missing-from-schematic"
    board: str | None
    schematic: str | None


def compare(board: dict, schematic: dict) -> list[Disagreement]:
    out: list[Disagreement] = []
    for ref in sorted(set(board) | set(schematic)):
        if ref not in board:
            out.append(Disagreement(ref, "missing-from-board", None, schematic[ref][0]))
            continue
        if ref not in schematic:
            out.append(Disagreement(ref, "missing-from-schematic", board[ref][0], None))
            continue
        bv, bf = board[ref]
        sv, sf = schematic[ref]
        if bv != sv:
            out.append(Disagreement(ref, "value", bv, sv))
        if bf != sf:
            out.append(Disagreement(ref, "footprint", bf, sf))
    return out
