"""The hub's Gerbers and drill files, six copper layers (Task 15c), through export_fab.py.

    python3 hardware/gen/fab_layers.py hub --out DIR

export_fab.py is wl-sync's, copied byte for byte and pinned by its hash (tests/test_hardware_docs.py),
and it plots the four copper layers of wl-sync's breakout. Its plotting reads its module's layer
list, file names and board name when it runs, so this sets them from outside (`configure`) for a
board of this repository: every copper layer the board declares, the inner ones with KiCad's Protel
extensions (In<n>_Cu.g<n>), and the same paste, silkscreen, mask and outline layers. Only the
Gerbers and the drill files are made here; gen_fab.py makes the whole order from them, the BOM and
the placement files too.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import export_fab  # noqa: E402

HARDWARE = HERE.parent
OTHER = ["F.Paste", "B.Paste", "F.Silkscreen", "B.Silkscreen", "F.Mask", "B.Mask", "Edge.Cuts"]
FIXED = {"F.Cu": "F_Cu.gtl", "B.Cu": "B_Cu.gbl"}


def copper_layers(board_text: str) -> list[str]:
    """The copper layers the board file declares, in KiCad's order (F.Cu, In1.Cu, ..., B.Cu)."""
    head = board_text[board_text.index("(layers"):board_text.index("(setup")]
    names = re.findall(r'\(\d+ "((?:F|B|In\d+)\.Cu)"', head)
    inner = sorted((n for n in names if n.startswith("In")), key=lambda n: int(n[2:-3]))
    return ["F.Cu", *inner, "B.Cu"]


def configure(board: str, path: Path | None = None) -> Path:
    """Point export_fab's plotting at `path` (by default hardware/<board>/<board>.kicad_pcb), named
    `board`; returns the board's path."""
    path = path or HARDWARE / board / f"{board}.kicad_pcb"
    copper = copper_layers(path.read_text())
    gerbers = {layer: FIXED.get(layer) or f"{layer.replace('.', '_')}.g{layer[2:-3]}" for layer in copper}
    gerbers.update({k: v for k, v in export_fab.GERBERS.items() if k in OTHER})
    export_fab.NAME = board
    export_fab.BOARD = path
    export_fab.LAYERS = copper + OTHER
    export_fab.GERBERS = gerbers
    export_fab.GERBER_FILES = [f"{board}-{g}" for g in gerbers.values()] + [f"{board}-job.gbrjob"]
    export_fab.DRILL_FILES = [f"{board}-{d}" for d in export_fab.DRILLS]
    return path


def plot(board: str, out: Path, path: Path | None = None) -> list[str]:
    """The Gerbers and drill files of `board` into `out`/gerber; returns their names."""
    path = configure(board, path)
    gdir = out / "gerber"
    gdir.mkdir(parents=True, exist_ok=True)
    export_fab.gerbers(path, gdir)
    export_fab.drills(path, gdir)
    return sorted(export_fab.GERBER_FILES + export_fab.DRILL_FILES)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("board", choices=["hub", "amb", "air", "standin"])
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    for name in plot(a.board, a.out):
        print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
