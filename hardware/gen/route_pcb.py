"""Route a board that gen_pcb.py places, and write the committed board (the plan's Task 15).

    python3 hardware/gen/route_pcb.py hub|amb|standin --krt DIR [--krt-python PY] [--try FILE]
    python3 hardware/gen/route_pcb.py hub --freerouting JAR --try FILE     # a Freerouting trial

The routing is KiCadRoutingTools' (MIT, https://github.com/drandyhaas/KiCadRoutingTools), its router
`py_router/route.py` run on the placed board with every net, the board's own rules and nothing
relaxed: `--escalation off` (no rule lowered to fit), `--no-fix-drc-settings` (it writes no rules of
its own into the project). The plane and fill nets reach the zones gen_pcb.py draws (on the hub, the
split ground planes on In1.Cu and In4.Cu and the supply fills); on the two-layer boards, the GND pour on B.Cu. KiCad then fills the zones
(`kicad-cli pcb drc --refill-zones --save-board`) and the board is written to
hardware/<board>/<board>.kicad_pcb, with hardware/<board>/route.json saying how it was made.

Only this script needs the router: the tests, DRC and the fab outputs read the committed board.
The router's own report is not the arbiter; `kicad-cli pcb drc` is (tests/test_layout.py).

The hub does not route clean yet (XH-037). Task 15c moved it to six layers (the PI's ruling of
2026-12-19) and re-placed it; the router takes its signals on F.Cu, In2.Cu and B.Cu, its planes and
supply fills being the zones. Ten trials (2026-12-20), each held to `kicad-cli pcb drc` with the board's
own rules: the best, trial 9 from the committed generator, had no DRC error and one connection open
(BUTTON_N at the RP2354A's pin 29); the others 3 to 11 open, nearly all at the RP2354A's 0.4 mm pins.
Task 15b's four-layer trials had left 13 to 44 open. The hub's committed board is gen_pcb.py's
placement, unrouted, and this script refuses to write it until XH-037 is closed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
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
# The hub's signals on F.Cu, In2.Cu and B.Cu (six layers, Task 15c): In1.Cu and In4.Cu are the split
# ground planes and In3.Cu the supply fills, in the via span but closed to tracks. The analog classes
# keep off In2.Cu and the ADC's lines off the split away from the star point: the router reads both
# from the board's own rule file (board_rules.py) and honours them, and DRC holds them.
# On the hub no power tap is necked down: the router necks to the layer's default width (0.15 mm),
# under every class and neck rule of board_rules.py; the MCU's supply pins and the fine-pitch parts'
# plane pins are joined by gen_pcb.py's generated copper (fanout.py) instead.
LAYERS = {"hub": ["--layers", "F.Cu", "In2.Cu", "B.Cu", "--no-power-tap-neckdown"], "amb": [], "standin": []}
UNROUTABLE = {"hub": "XH-037: no router run of the hub is DRC-clean yet; gen_pcb.py writes its placed board"}


# Freerouting (GPL-3.0, https://github.com/freerouting/freerouting), the second router the PI's ruling
# of 2026-12-19 asked to be tried on the hub: run headless on KiCad's Specctra DSN of the placed board,
# its session read back by KiCad (pcbnew's ExportSpecctraDSN and ImportSpecctraSES). Pinned to the
# release jar by its SHA-256 (GitHub's release v2.6.0), as wl-touchtrain pins it.
FREEROUTING_JAR_SHA256 = "a2929fe37767a71d119f52ac99a1615a9aa2b0538742fa514ddafd72a7785729"
FREEROUTING_VERSION = "2.6.0"
FREEROUTING_ARGS = [
    "--router.autorouter.max_passes=100",
    # No via in an SMD pad or touching one (2.6 does not read the DSN's via_at_smd), no fan-out (it
    # sets a via against every SMD pin), and no automatic neck-down (it thins tracks below the classes).
    "--router.autorouter.via_in_pad=false", "--router.autorouter.via_touching_pad=false",
    "--router.fanout.enabled=false", "--router.automatic_neckdown=false",
    "--router.autorouter.start_necked=false",
    "--router.autorouter.fallback_strategies=direct-first,no-fanout,continue-no-neck",
    "--router.autorouter.item_order_seed=0", "--router.autorouter.max_threads=4",
]
_PCBNEW = """import sys, pcbnew
mode, board, other = sys.argv[1:4]
b = pcbnew.LoadBoard(board)
if mode == "dsn":
    ok = pcbnew.ExportSpecctraDSN(b, other)
else:
    ok = pcbnew.ImportSpecctraSES(b, other) and pcbnew.SaveBoard(board, b)
sys.exit(0 if ok else 1)
"""


def freeroute(board: str, jar: Path, kicad_python: str, scratch: Path) -> int:
    """Route `board` with Freerouting into `scratch` (a trial; its log beside it)."""
    if hashlib.sha256(jar.read_bytes()).hexdigest() != FREEROUTING_JAR_SHA256:
        print(f"{jar} is not freerouting-{FREEROUTING_VERSION}.jar")
        return 2
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
            shutil.copy(HARDWARE / board / name, work / name)
        pcb = work / f"{board}.kicad_pcb"
        pcb.write_text(gen_pcb.build(board))
        helper = work / "pcbnew_io.py"
        helper.write_text(_PCBNEW)
        dsn, ses = work / f"{board}.dsn", work / f"{board}.ses"
        subprocess.run([kicad_python, str(helper), "dsn", str(pcb), str(dsn)], check=True)
        # Specctra has no keepout for some nets only: KiCad exports the analog area (a rule area for
        # digital nets, board_rules.py) as a keepout for every net, which would shut the analog nets
        # out of their own area. It is taken out of the DSN; DRC holds the rule on what comes back.
        text = dsn.read_text()
        text, n = re.subn(r'\(keepout "[^"]*" \(polygon [^()]*\)\)', "", text)
        dsn.write_text(text)
        print(f"DSN: {n} rule-area keepouts taken out (DRC holds them)")
        with open(Path(scratch).with_suffix(".log"), "w") as fh:
            subprocess.run(["java", "-jar", str(jar), "-de", str(dsn), "-do", str(ses), *FREEROUTING_ARGS],
                           stdout=fh, stderr=subprocess.STDOUT, cwd=work)
        if not ses.exists():
            print("Freerouting wrote no session; nothing written")
            return 1
        subprocess.run([kicad_python, str(helper), "ses", str(pcb), str(ses)], check=True)
        subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board", "-o", str(work / "fill.rpt"),
                        str(pcb)], capture_output=True, text=True)
        shutil.copy(pcb, scratch)
        shutil.copy(dsn, Path(scratch).with_suffix(".dsn"))
        print(f"wrote {scratch} (a Freerouting trial: not the committed board)")
    return 0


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
            shutil.copy(work / "route.log", Path(scratch).with_suffix(".log"))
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
    ap.add_argument("--krt", type=Path, help="a KiCadRoutingTools checkout, its router built")
    ap.add_argument("--krt-python", default=sys.executable, help="a Python with numpy, scipy and shapely")
    ap.add_argument("--try", dest="scratch", type=Path, metavar="FILE",
                    help="write the routed board to FILE only (a trial; a board in UNROUTABLE needs it)")
    ap.add_argument("--freerouting", type=Path, metavar="JAR",
                    help="a trial with Freerouting's jar instead (needs --try)")
    ap.add_argument("--kicad-python", default="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework"
                    "/Versions/Current/bin/python3", help="a Python with KiCad's pcbnew (for --freerouting)")
    a = ap.parse_args(argv)
    if a.freerouting:
        if a.scratch is None:
            ap.error("--freerouting writes a trial only: give --try FILE")
        return freeroute(a.board, a.freerouting.resolve(), a.kicad_python, a.scratch)
    if a.board in UNROUTABLE and a.scratch is None:
        print(f"{a.board}: {UNROUTABLE[a.board]}", file=sys.stderr)
        return 2
    if a.krt is None:
        ap.error("--krt is required")
    return route(a.board, a.krt.resolve(), a.krt_python, a.scratch)


if __name__ == "__main__":
    sys.exit(main())
