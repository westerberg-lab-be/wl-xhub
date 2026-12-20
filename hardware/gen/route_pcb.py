"""Route a board that gen_pcb.py places, and write the committed board (the plan's Task 15).

    python3 hardware/gen/route_pcb.py hub|amb|standin --krt DIR [--krt-python PY]

The routing is KiCadRoutingTools' (MIT, https://github.com/drandyhaas/KiCadRoutingTools), its router
`py_router/route.py` run on the placed board with every net, the board's own rules and nothing
relaxed: `--escalation off` (no rule lowered to fit), `--no-fix-drc-settings` (it writes no rules of
its own into the project). The plane nets (GND, AGND) reach the split planes gen_pcb.py draws on
the inner layers; on the two-layer boards, the GND pour on B.Cu. KiCad then fills the zones
(`kicad-cli pcb drc --refill-zones --save-board`) and the board is written to
hardware/<board>/<board>.kicad_pcb, with hardware/<board>/route.json saying how it was made.

Only this script needs the router: the tests, DRC and the fab outputs read the committed board.
The router's own report is not the arbiter; `kicad-cli pcb drc` is (tests/test_layout.py).

The hub does not route clean yet (XH-037): its power and rail pins on the TPS62913, the TPS65131
and the RP2354A are narrower than their classes, the router reads no courtyard-scoped neck rule, and
its best run (F.Cu, In2.Cu and B.Cu, then a 0.05 mm grid on what failed) left 19 connections open,
all on power and rail nets. Its committed board is gen_pcb.py's placement, unrouted, and this script
refuses it until XH-037 is closed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import gen_pcb  # noqa: E402

HARDWARE = HERE.parent
# Every net, no rule relaxed, and no via in a pad or its paste opening (solder would wick down it):
# --same-net-pad-clearance keeps each via 0.1 mm off its own net's pads.
ROUTER_ARGS = ["--nets", "*", "--escalation", "off", "--no-fix-drc-settings", "--same-net-pad-clearance", "0.1"]
# The hub's signals on F.Cu, In2.Cu and B.Cu (In2's two pours fill round them); In1 stays the solid
# split plane under every signal on F.Cu.
LAYERS = {"hub": ["--layers", "F.Cu", "In2.Cu", "B.Cu"], "amb": [], "standin": []}
UNROUTABLE = {"hub": "XH-037: the hub is routed by hand; gen_pcb.py writes its placed board"}


def route(board: str, krt: Path, python: str, scratch: Path | None = None) -> int:
    """Route `board`; write the committed board and route.json, or with `scratch` only that file."""
    placed = gen_pcb.build(board)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
            shutil.copy(HARDWARE / board / name, work / name)
        src = work / f"{board}.kicad_pcb"
        src.write_text(placed)
        out = work / "routed" / f"{board}.kicad_pcb"
        out.parent.mkdir()
        for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
            shutil.copy(HARDWARE / board / name, out.parent / name)
        args = [python, str(krt / "py_router" / "route.py"), str(src), str(out), *ROUTER_ARGS, *LAYERS[board]]
        run = subprocess.run(args, cwd=krt, capture_output=True, text=True)
        log = run.stdout + run.stderr
        (work / "route.log").write_text(log)
        print("\n".join(line for line in log.splitlines() if "Single-ended:" in line or "Multi-point:" in line))
        if run.returncode != 0 or not out.exists():
            print(log[-3000:])
            print(f"the router stopped (exit {run.returncode}); nothing written")
            return 1
        # The project files the router may have rewritten go back to ours before KiCad fills.
        for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
            shutil.copy(HARDWARE / board / name, out.parent / name)
        fill = subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board", "-o",
                               str(work / "fill.rpt"), str(out)], capture_output=True, text=True)
        if fill.returncode not in (0, 5):
            print(fill.stdout, fill.stderr)
            return 1
        if scratch is not None:
            shutil.copy(out, scratch)
            print(f"wrote {scratch} (a trial: not the committed board)")
            return 0
        commit = subprocess.run(["git", "-C", str(krt), "rev-parse", "HEAD"], capture_output=True,
                                text=True, check=True).stdout.strip()
        dest = HARDWARE / board / f"{board}.kicad_pcb"
        shutil.copy(out, dest)
        stamp = {
            "router": "KiCadRoutingTools py_router/route.py",
            "router_commit": commit,
            "router_args": ROUTER_ARGS + LAYERS[board],
            "placed_sha256": hashlib.sha256(placed.encode()).hexdigest(),
            "zones_filled_by": "kicad-cli pcb drc --refill-zones --save-board",
        }
        (HARDWARE / board / "route.json").write_text(json.dumps(stamp, indent=2) + "\n")
        print(f"wrote {dest.relative_to(HARDWARE.parent)}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("board", choices=sorted(gen_pcb.PLANS))
    ap.add_argument("--krt", type=Path, required=True, help="a KiCadRoutingTools checkout, its router built")
    ap.add_argument("--krt-python", default=sys.executable, help="a Python with numpy, scipy and shapely")
    ap.add_argument("--try", dest="scratch", type=Path, metavar="FILE",
                    help="write the routed board to FILE only (a trial; a board in UNROUTABLE needs it)")
    a = ap.parse_args(argv)
    if a.board in UNROUTABLE and a.scratch is None:
        print(f"{a.board}: {UNROUTABLE[a.board]}", file=sys.stderr)
        return 2
    return route(a.board, a.krt.resolve(), a.krt_python, a.scratch)


if __name__ == "__main__":
    sys.exit(main())
