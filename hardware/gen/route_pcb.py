"""Route a board that gen_pcb.py places, and write the committed board (the plan's Task 15).

    python3 hardware/gen/route_pcb.py hub|amb|air|standin --krt DIR [--krt-python PY] [--try FILE]
    python3 hardware/gen/route_pcb.py hub --krt DIR --finish FILE          # a trial, made the committed board
    python3 hardware/gen/route_pcb.py hub --freerouting JAR --try FILE     # a Freerouting trial
    python3 hardware/gen/route_pcb.py hub --retext OLD NEW                 # a changed description, no routing
    python3 hardware/gen/route_pcb.py hub --carry FILE                     # a changed part in its place, no routing
    python3 hardware/gen/route_pcb.py amb --ground-vias                    # GROUND_VIAS into the routed board, no routing

The routing is KiCadRoutingTools' (MIT, https://github.com/drandyhaas/KiCadRoutingTools), its router
`py_router/route.py` run on the placed board with every net, the board's own rules and nothing
relaxed: `--escalation off` (no rule lowered to fit), `--no-fix-drc-settings` (it writes no rules of
its own into the project). The plane and fill nets reach the zones gen_pcb.py draws (on the hub, the
split ground planes on In1.Cu and In4.Cu and the supply fills); on the two-layer boards, the GND pour on B.Cu. KiCad then fills the zones
(`kicad-cli pcb drc --refill-zones --save-board`) and the board is written to
hardware/<board>/<board>.kicad_pcb, with hardware/<board>/route.json saying how it was made.

Only this script needs the router: the tests, DRC and the fab outputs read the committed board.
The router's own report is not the arbiter; `kicad-cli pcb drc` is (tests/test_layout.py).

The hub is routed on six layers (Task 15d, 2026-12-20; the PI's ruling of 2026-12-19 for six layers and
for router runs), its signals on F.Cu, In2.Cu and B.Cu, its planes and supply fills the zones. Task 15c's
ten trials left 1 to 11 connections open, nearly all at the RP2354A's 0.4 mm pins; Task 15d's generator
lays the MCU's whole fan-out, the ADC's bus to vias, the core regulator's switching node and the star
point's plane vias before the router runs (fanout.py), and after nine more trials, one at a time, the
router's run from the committed generator holds every check: `kicad-cli pcb drc` with the board's own
rules shows no error and no open connection, with schematic parity.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import uuid as uuid_mod
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import coupling  # noqa: E402
import fanout  # noqa: E402
import gen_pcb  # noqa: E402
import kicad_pcb  # noqa: E402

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
LAYERS = {"hub": ["--layers", "F.Cu", "In2.Cu", "B.Cu", "--no-power-tap-neckdown"], "amb": [], "air": [], "standin": []}
UNROUTABLE: dict[str, str] = {}  # a board no router run leaves clean: refused here, unless --try


# Freerouting (GPL-3.0, https://github.com/freerouting/freerouting), the second router the PI's ruling
# of 2026-12-19 asked to be tried on the hub: run headless on KiCad's Specctra DSN of the placed board,
# its session read back by KiCad (pcbnew's ExportSpecctraDSN and ImportSpecctraSES). Pinned to the
# release jar by its SHA-256 (GitHub's release v2.6.0), as wl-touchtrain pins it.
FREEROUTING_JAR_SHA256 = "a2929fe37767a71d119f52ac99a1615a9aa2b0538742fa514ddafd72a7785729"
# Nets routed first, alone, and then locked, before the rest (Task 15e: with the analog regulators
# moved to the analog side, review I-5, +14V runs 100 mm from the boost converter through the star
# point's corridor, and in the second and third trials the router, taking it in its usual order, found
# the way taken by then; -14V too, once its pin 15 had a track into its fill (gen_pcb.hub_plan).
# +5V_A to the expansion header J601, on the digital side, crosses there too, as +-12 V did until 2026-12-25: trials
# 4 and 5, taking them late, laid them on In2.Cu, where the analog classes may not run (board_rules).
# Each list is a run of its own, locked before the next. After the supplies, the other nets that must
# cross there: the ADC's bus to the MCU, the chassis net CASE and the phantom senses (trials 8 and 9,
# taking them with the rest, left ADC_BUSY's escape boxed in by the supplies' vias and CASE's two
# halves apart; trial 10, taking them before the supplies, left +14V no way through).
# Last, the booth's comparators (the booth pass): U901's and U903's 0.65 mm pins, taken with the rest, were
# boxed in by it (five of that trial's six open nets; the sixth, MIC1_SKP, goes with them).
FIRST = {"hub": [["+14V", "-14V", "+5V_A", "+12V_A", "-12V_A"],
                 ["ADC_BUSY", "ADC_CS", "ADC_DOUTA", "ADC_DOUTB", "ADC_FRSTDATA", "ADC_RESET", "ADC_SCLK", "ADC_SCLK_A",
                  "CONVST", "ADC_CONVST", "BOOTH_FAULT_N", "CASE", "MIC1_PHI_OUT", "MIC2_PHI_OUT"],
                 ["BUTTON_LEVEL", "BUTTON_V78", "BUTTON_V12", "BUTTON_V18", "BUTTON_N", "BUTTON_FAULT_N", "LEVER_PRESENT_N",
                  "BUTTON_PRESENT_N", "LEVER_LEVEL", "LEVER_V93", "LEVER_V50", "LEVER_V07", "SUPPLY_VMAX", "SUPPLY_VMIN",
                  "BOOTH_VIN_LOW", "MIC1_SKP"]], "amb": [], "air": [], "standin": []}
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


DANGLING = ("via_dangling", "track_dangling")


def _drop_items(text: str, uuids: set[str]) -> tuple[str, int]:
    """`text` without the top-level segments, arcs and vias whose uuid is in `uuids`."""
    out, i, n = [], 0, 0
    starts = re.compile(r"^\t\((segment|arc|via)\b", re.M)
    for m in starts.finditer(text):
        if m.start() < i:
            continue
        depth, j = 0, m.start() + 1
        while True:  # the item's own closing paren (no string in these items holds a paren)
            c = text[j]
            depth += c == "("
            depth -= c == ")"
            j += 1
            if depth == 0:
                break
        u = re.search(r'\(uuid "([^"]+)"\)', text[m.start():j])
        if u and u.group(1) in uuids:
            out.append(text[i:m.start()])
            i = j + 1 if text[j:j + 1] == "\n" else j
            n += 1
    out.append(text[i:])
    return "".join(out), n


def _bridge_via(text: str, uuid: str) -> str | None:
    """`text` with the via `uuid` replaced by short tracks inside its own copper, from its center to the
    end of each of its net's tracks that ends on it, on that track's layer and at its width; None if
    `uuid` is no via or no track ends on it. A via the router left joining tracks on one layer only
    (DRC's dangling via) carries no current between layers; a track ends on it when a track of its
    width from its center to that end lies wholly within its pad, so the tracks added keep every
    clearance it kept (Task 15f: ADC_FRSTDATA's fan-out via, its
    stub and the router's track 0.06 mm apart under it)."""
    u = text.find(f'(uuid "{uuid}")')
    start = text.rfind("\t(via", 0, u)
    if u < 0 or start < 0 or "\n\t(" in text[start:u]:  # the uuid is another item's, after that via
        return None
    m = re.match(r'\t\(via\s+\(at ([-\d.]+) ([-\d.]+)\)\s+\(size ([\d.]+)\)[^\t]*(?:\t\t[^\n]*\n)*?\t\t\(net ("[^"]*"|\d+)\)',
                 text[start:u])
    if not m:
        return None
    x, y, r, net = float(m.group(1)), float(m.group(2)), float(m.group(3)) / 2, m.group(4)
    seg = re.compile(r'\t\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)\s+\(width ([\d.]+)\)'
                     r'(?:\s+\(locked yes\))?\s+\(layer "([^"]+)"\)\s+\(net ' + re.escape(net) + r'\)')
    ends = {(float(a), float(b), float(w), layer) for s in seg.finditer(text)
            for (a, b), w, layer in (((s.group(1), s.group(2)), s.group(5), s.group(6)),
                                     ((s.group(3), s.group(4)), s.group(5), s.group(6)))
            if math.hypot(math.hypot(float(a) - x, float(b) - y), float(w) / 2) <= r + 1e-6}
    ends = {e for e in ends if math.hypot(e[0] - x, e[1] - y) > 1e-4}
    if not ends:
        return None
    add = "".join(f'\t(segment\n\t\t(start {x:g} {y:g})\n\t\t(end {a:g} {b:g})\n\t\t(width {w:g})\n\t\t(locked yes)\n'
                  f'\t\t(layer "{layer}")\n\t\t(net {net})\n\t\t(uuid "{uuid_mod.uuid4()}")\n\t)\n'
                  for a, b, w, layer in sorted(ends))
    return text[:start] + add + text[start:]


def _trim_stub(text: str, uuid: str) -> list[str]:
    """Each `text` with the track `uuid` cut back from its loose end to the nearest place where another track
    of its net and layer ends on its center line (within 0.05 mm), or a via of its net holds the track's
    whole new end in its copper (the booth pass: BAY_A_SENSE's stub ran 0.08 mm beside its via's center); none if
    `uuid` is no straight track, or neither end is loose, or nothing joins it part way. For a track the
    connection runs through, but not to its end: one text for each end that may be the loose one, since
    a pad may hold the other (the caller asks DRC which opens nothing) (Task 15h: the router joined I2C_SDA's fan-out lane
    0.27 mm short of the lane's end)."""
    seg = re.compile(r'\t\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)\s+\(width ([\d.]+)\)'
                     r'(?:\s+\(locked yes\))?\s+\(layer "([^"]+)"\)\s+\(net ("[^"]*"|\d+)\)\s+\(uuid "([^"]+)"\)')
    segs = list(seg.finditer(text))
    me = next((s for s in segs if s.group(8) == uuid), None)
    if me is None:
        return []
    out = []
    ends = [(float(me.group(1)), float(me.group(2))), (float(me.group(3)), float(me.group(4)))]
    layer, net, half = me.group(6), me.group(7), float(me.group(5)) / 2
    joins = [(float(s.group(i)), float(s.group(i + 1)), 0.05) for s in segs for i in (1, 3)
             if s is not me and s.group(6) == layer and s.group(7) == net]
    for v in re.finditer(r"^\t\(via\b.*?^\t\)", text, re.M | re.S):
        if f"(net {net})" in v.group(0):
            x, y = re.search(r"\(at ([-\d.]+) ([-\d.]+)\)", v.group(0)).groups()
            size = float(re.search(r"\(size ([\d.]+)\)", v.group(0)).group(1))
            joins.append((float(x), float(y), max(0.05, size / 2 - half)))
    length = math.dist(*ends)
    for loose, kept in (ends, ends[::-1]):
        along = []  # each join's distance from the loose end, if it lies on the track
        for x, y, reach in joins:
            s = ((x - loose[0]) * (kept[0] - loose[0]) + (y - loose[1]) * (kept[1] - loose[1])) / length
            off = abs((x - loose[0]) * (kept[1] - loose[1]) - (y - loose[1]) * (kept[0] - loose[0])) / length
            if off <= reach and -0.05 <= s <= length + 0.05:
                along.append(s)
        if along and 0.05 < min(along) < length - 0.05:
            f = min(along) / length
            x, y = (round(loose[i] + f * (kept[i] - loose[i]), 4) for i in (0, 1))
            which = ("start", loose) if loose == ends[0] else ("end", loose)
            i = {"start": 1, "end": 3}[which[0]]
            out.append(text[:me.start(i)] + f"{x:.10g} {y:.10g}" + text[me.end(i + 1):])
    return out


def prune_dangling(board_file: Path, work: Path) -> int:
    """Delete the router's dangling vias and track stubs (Task 15e, review M-4: they act as antennas,
    and a stub on the crystal's line loads it), as DRC finds them, until none is left; then refill.
    Deleting one can leave the track that fed it dangling, so it runs again; each pass refills the
    zones first, since a refill can leave a track's end bare (Task 15e's seventh trial). A pass that
    opens a connection DRC counted closed is undone and its items tried one at a time, each kept out
    only if nothing opens (trial 10 lost all of ADC_FRSTDATA's copper, which the router had joined)."""
    total, held, rpt = 0, None, work / "dangling.json"
    for _ in range(20):
        report = _drc(board_file, rpt, refill=True)
        if held is None:
            held = len(report["unconnected_items"])
        found = [i["uuid"] for v in report["violations"] if v["type"] in DANGLING for i in v["items"]]
        if not found:
            break
        before = board_file.read_text()
        text, n = _drop_items(before, set(found))
        if not n:
            break
        board_file.write_text(text)
        if len(_drc(board_file, rpt, refill=True)["unconnected_items"]) > held:
            board_file.write_text(before)
            n = 0
            for uuid in dict.fromkeys(found):
                keep = board_file.read_text()
                text, k = _drop_items(keep, {uuid})
                if not k:
                    continue
                board_file.write_text(text)
                if len(_drc(board_file, rpt)["unconnected_items"]) > held:
                    # a via the connection runs through on one layer only: its tracks bridged under it
                    # or a track it runs through but not to the end: its loose end cut back
                    bridged = _bridge_via(keep, uuid)
                    for text in [_drop_items(bridged, {uuid})[0]] if bridged else _trim_stub(keep, uuid):
                        board_file.write_text(text)
                        if len(_drc(board_file, rpt)["unconnected_items"]) <= held:
                            n += k
                            break
                    else:
                        board_file.write_text(keep)
                else:
                    n += k
            if not n:
                break
        total += n
    _drc(board_file, rpt, refill=True)
    return total


def _lock(text: str) -> str:
    """`text` with every top-level track and via marked locked, so a later run keeps it."""
    out, i = [], 0
    for m in re.finditer(r"^\t\((segment|arc|via)\b", text, re.M):
        if m.start() < i:
            continue
        depth, j = 0, m.start() + 1
        while True:
            depth += text[j] == "("
            depth -= text[j] == ")"
            j += 1
            if depth == 0:
                break
        item = text[m.start():j]
        if "(locked yes)" not in item:
            item = item.replace("\n\t\t(net ", "\n\t\t(locked yes)\n\t\t(net ", 1)
            assert "(locked yes)" in item, item[:200]
        out.append(text[i:m.start()] + item)
        i = j
    out.append(text[i:])
    return "".join(out)


def _drc(board_file: Path, rpt: Path, refill: bool = False) -> dict:
    """KiCad's DRC report on `board_file`; with `refill`, its zones refilled and saved first."""
    fill = ["--refill-zones", "--save-board"] if refill else []
    subprocess.run(["kicad-cli", "pcb", "drc", *fill, "--severity-all", "--format", "json", "-o", str(rpt),
                    str(board_file)], capture_output=True, text=True)
    return json.loads(rpt.read_text())


def prune_narrow(board_file: Path, work: Path) -> int:
    """Delete the router's tracks narrower than their rule that join nothing the rest of the net does
    not (Task 15e's trials: its plane taps laid a 0.15 mm track under its own 0.5 mm one), each kept
    only if DRC then counts no more unconnected items. A narrow track the net needs stays, and DRC
    reports it."""
    rpt = work / "narrow.json"
    base = _drc(board_file, rpt)
    held = len(base["unconnected_items"])
    narrow = [i["uuid"] for v in base["violations"] if v["type"] == "track_width" for i in v["items"]]
    total = 0
    for uuid in narrow:
        before = board_file.read_text()
        text, n = _drop_items(before, {uuid})
        if not n:
            continue
        board_file.write_text(text)
        if len(_drc(board_file, rpt)["unconnected_items"]) > held:
            board_file.write_text(before)
        else:
            total += n
    return total


# The 0402s round the RP2354A whose pads on a plane keep thermal relief (XH-062), and those planes' nets.
RELIEVED = re.compile(r"C2(0\d|1[0-8])|R201|R213|R214")
RELIEVED_NETS = {"GND", "+3V3"}


def relieve(text: str) -> tuple[str, int]:
    """`text` with each F.Cu track of a plane's net that touches a pad of a RELIEVED part narrowed to
    fanout.RELIEF: the generator's own stubs are that width, and the router lays its class's wider track
    over them. Narrowing a track moves no edge outward, so it keeps every clearance it kept."""
    pads = []  # (net, x, y, half width, half height)
    for f in re.findall(r"^\t\(footprint .*?^\t\)", text, re.M | re.S):
        if not RELIEVED.fullmatch(re.search(r'"Reference" "([^"]+)"', f).group(1)):
            continue
        x, y, r = (float(v or 0) for v in re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", f, re.M).groups())
        for pad in re.findall(r"^\t\t\(pad .*?^\t\t\)", f, re.M | re.S):
            net = re.search(r'\(net (?:\d+ )?"([^"]*)"\)', pad)
            if not net or net.group(1) not in RELIEVED_NETS:
                continue
            lx, ly = map(float, re.search(r"\(at ([-\d.]+) ([-\d.]+)", pad).groups())
            w, h = map(float, re.search(r"\(size ([\d.]+) ([\d.]+)\)", pad).groups())
            if max(w, h) > fanout.SMALL_PAD:
                continue
            px, py = kicad_pcb.place_point(x, y, r, lx, ly)
            pads.append((net.group(1), px, py, *((h, w) if round(r) % 180 else (w, h))))
    n = 0

    def narrow(m: re.Match) -> str:
        nonlocal n
        ax, ay, bx, by, w = (float(m.group(i)) for i in (2, 3, 4, 5, 7))
        if w <= fanout.RELIEF:
            return m.group(0)
        length2 = (bx - ax) ** 2 + (by - ay) ** 2
        for net, px, py, pw, ph in pads:
            if net != m.group(9):
                continue
            s = max(0.0, min(1.0, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / length2)) if length2 else 0.0
            if abs(ax + s * (bx - ax) - px) <= (pw + w) / 2 and abs(ay + s * (by - ay) - py) <= (ph + w) / 2:
                n += 1
                return f"{m.group(1)}{m.group(6)}{fanout.RELIEF:g}{m.group(8)}"
        return m.group(0)

    seg = re.compile(r'(\t\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\))(\s+\(width )([\d.]+)'
                     r'(\)(?:\s+\(locked yes\))?\s+\(layer "F\.Cu"\)\s+\(net (?:\d+ )?"([^"]*)"\))')
    return seg.sub(narrow, text), n


SPREAD_STEPS = [round(0.2 * k, 1) for k in range(1, 8)]  # how far a coupled track's ends move, mm


def spread(board_file: Path, work: Path) -> int:
    """Move aside each sensitive track that coupling.py finds too long beside a noisy one (the router does not
    know that rule): the run between its ends is redrawn parallel to itself, joined to them by short
    tracks along the board's axes, at the least step that clears the finding and that DRC accepts with no new
    error and no new open. Returns how many moved; what no step clears stays, and tests/test_coupling.py
    reports it. The hub only."""
    sys.path.insert(0, str(HARDWARE.parent / "tests"))
    import test_layout

    def score(rpt):
        return sum(v["severity"] == "error" for v in rpt["violations"]), len(rpt["unconnected_items"])

    rpt, moved = work / "spread.json", 0
    seg = re.compile(r'^\t\(segment\s+\(start ([-\d.]+) ([-\d.]+)\)\s+\(end ([-\d.]+) ([-\d.]+)\)\s+\(width ([\d.]+)\)'
                     r'(?:\s+\(locked yes\))?\s+\(layer "([^"]+)"\)\s+\(net "([^"]*)"\)\s+\(uuid "[^"]+"\)\s+\)\n', re.M)
    held = score(_drc(board_file, rpt))
    for finding in coupling.findings(test_layout.read_board(board_file)):
        net = finding.split(" ", 1)[0]
        layer = re.search(r"mm on (\S+),", finding).group(1)
        x, y = map(float, re.search(r"\(([-\d.]+), ([-\d.]+)\)", finding).groups())
        before = board_file.read_text()
        n = len(coupling.findings(test_layout.read_board(board_file)))

        def off(m):  # the finding's point from the track
            a, b = (float(m[1]), float(m[2])), (float(m[3]), float(m[4]))
            return float(fanout.seg_dist(np.array([[x, y]]), np.array([a]), np.array([b]))[0][0])

        me = min((m for m in seg.finditer(before) if m[7] == net and m[6] == layer), key=off)
        a, b = (float(me[1]), float(me[2])), (float(me[3]), float(me[4]))
        dx, dy = b[0] - a[0], b[1] - a[1]
        tries = []
        for s in SPREAD_STEPS:
            for u in ((s, 0.0), (-s, 0.0), (0.0, s), (0.0, -s)):
                for v in ((s, 0.0), (-s, 0.0), (0.0, s), (0.0, -s)):
                    ex, ey = dx + v[0] - u[0], dy + v[1] - u[1]
                    if abs(ex * dy - ey * dx) < 1e-6 and ex * dx + ey * dy > 0 and abs(u[0] * dy - u[1] * dx) > 1e-6:
                        tries.append(((a[0] + u[0], a[1] + u[1]), (b[0] + v[0], b[1] + v[1])))
        for a1, b1 in tries:
            new = "".join(f'\t(segment\n\t\t(start {p[0]:.10g} {p[1]:.10g})\n\t\t(end {q[0]:.10g} {q[1]:.10g})\n'
                          f'\t\t(width {me[5]})\n\t\t(layer "{layer}")\n\t\t(net "{net}")\n'
                          f'\t\t(uuid "{uuid_mod.uuid4()}")\n\t)\n' for p, q in ((a, a1), (a1, b1), (b1, b)))
            board_file.write_text(before[:me.start()] + new + before[me.end():])
            if len(coupling.findings(test_layout.read_board(board_file))) < n:
                got = score(_drc(board_file, rpt, refill=True))
                if got[0] <= held[0] and got[1] <= held[1]:
                    moved += 1
                    break
        else:
            board_file.write_text(before)
    return moved


# Ground vias the router does not lay: it is content when a ground pad is joined to the plane somewhere, and left the
# ambient board's converter 15 mm of track away from it. Each is a stub on F.Cu from a pad's middle through the points
# given, the last of them a via to the GND pour on B.Cu. They go in after the router, so they move no track
# (tests/test_small_boards.py holds every ground pin's length; ground_paths.py prints them).
GROUND_VIAS = {"amb": [
    [("U104", "3"), (25.0, 30.05)], [("U104", "6"), (22.4, 29.0)],   # the converter's two sides
    [("D106", "3"), (24.3, 32.6)], [("J104", "2"), (27.6, 31.8)],    # the spare switch's clamp and its lead's ground
    [("D105", "3"), (24.3, 22.0)], [("D102", "3"), (8.6, 21.3)], [("D103", "3"), (9.9, 27.3)],  # the other clamps
    [("U102", "2"), (29.8, 13.7), (31.2, 13.7)],                     # the regulator
]}
GROUND_STUB = 0.3


def ground_vias(board: str, text: str) -> tuple[str, int]:
    """The board's text with those of GROUND_VIAS it does not yet hold, and how many that were."""
    added, pads = [], kicad_pcb.read_placed_pads(text) if board in GROUND_VIAS else {}
    for (ref, pin), *points in GROUND_VIAS.get(board, ()):
        ids = [str(uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, f"wl-xmultitap/{board}/ground/{ref}.{pin}/{i}"))
               for i in range(len(points) + 1)]
        if ids[-1] in text:
            continue
        row = [pads[ref, pin], *points]
        for i, (a, b) in enumerate(zip(row, row[1:])):
            added.append(f'\t(segment\n\t\t(start {kicad_pcb._fmt(a[0])} {kicad_pcb._fmt(a[1])})\n'
                         f'\t\t(end {kicad_pcb._fmt(b[0])} {kicad_pcb._fmt(b[1])})\n\t\t(width {GROUND_STUB})\n'
                         f'\t\t(layer "F.Cu")\n\t\t(net "GND")\n\t\t(uuid "{ids[i]}")\n\t)\n')
        x, y = points[-1]
        added.append(f'\t(via\n\t\t(at {kicad_pcb._fmt(x)} {kicad_pcb._fmt(y)})\n\t\t(size {fanout.VIA[0]})\n'
                     f'\t\t(drill {fanout.VIA[1]})\n\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "GND")\n\t\t(uuid "{ids[-1]}")\n\t)\n')
    end = text.rstrip().rindex(")")
    return text[:end] + "".join(added) + text[end:], sum(a.startswith("\t(via") for a in added)


def fill(out: Path, work: Path) -> bool:
    run = subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones", "--save-board", "-o",
                          str(work / "fill.rpt"), str(out)], capture_output=True, text=True)
    if run.returncode not in (0, 5):
        print(run.stdout, run.stderr)
    return run.returncode in (0, 5)


def finish(board: str, out: Path, work: Path) -> None:
    """What follows the router's own runs and the fill: prune, and on the hub spread, then prune again."""
    print(f"pruned {prune_narrow(out, work)} narrow tracks the net does not need")
    print(f"pruned {prune_dangling(out, work)} dangling vias and track stubs")
    if board == "hub" and (moved := spread(out, work)):
        print(f"moved {moved} sensitive tracks away from noisy ones (coupling.py)")
        print(f"pruned {prune_dangling(out, work)} more")


def commit(board: str, out: Path, placed: str, krt: Path) -> None:
    """Make the routed board `out` the committed one, and say in route.json how it was made."""
    head = subprocess.run(["git", "-C", str(krt), "rev-parse", "HEAD"], capture_output=True, text=True, check=True)
    dest = HARDWARE / board / f"{board}.kicad_pcb"
    shutil.copy(out, dest)
    stamp = {
        "router": "KiCadRoutingTools py_router/route.py",
        "router_commit": head.stdout.strip(),
        "router_args": ROUTER_ARGS + LAYERS[board],
        "routed_first": FIRST[board],
        "placed_sha256": hashlib.sha256(placed.encode()).hexdigest(),
        "zones_filled_by": "kicad-cli pcb drc --refill-zones --save-board",
    }
    (HARDWARE / board / "route.json").write_text(json.dumps(stamp, indent=2) + "\n")
    print(f"wrote {dest.relative_to(HARDWARE.parent)}")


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
        log = ""
        for i, nets in enumerate(FIRST[board]):
            first = work / f"first{i}" / f"{board}.kicad_pcb"
            first.parent.mkdir()
            for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
                shutil.copy(HARDWARE / board / name, first.parent / name)
            args = [python, str(krt / "py_router" / "route.py"), str(src), str(first), *ROUTER_ARGS, *LAYERS[board]]
            k = args.index("--nets")
            assert args[k + 1] == "*"
            args[k + 1:k + 2] = nets
            run = subprocess.run(args, cwd=krt, capture_output=True, text=True)
            log += run.stdout + run.stderr
            print("first:", " ".join(nets))
            print("\n".join(line for line in (run.stdout + run.stderr).splitlines()
                            if "Single-ended:" in line or "Multi-point:" in line))
            if run.returncode != 0 or not first.exists():
                print(log[-3000:])
                print(f"the router's first run stopped (exit {run.returncode}); nothing written")
                return 1
            src.write_text(_lock(first.read_text()))
        args = [python, str(krt / "py_router" / "route.py"), str(src), str(out), *ROUTER_ARGS, *LAYERS[board]]
        run = subprocess.run(args, cwd=krt, capture_output=True, text=True)
        log += run.stdout + run.stderr
        (work / "route.log").write_text(log)
        print("\n".join(line for line in log.splitlines() if "Single-ended:" in line or "Multi-point:" in line))
        if run.returncode != 0 or not out.exists():
            print(log[-3000:])
            print(f"the router stopped (exit {run.returncode}); nothing written")
            return 1
        # The project files the router may have rewritten go back to ours before KiCad fills.
        for name in (f"{board}.kicad_pro", f"{board}.kicad_dru"):
            shutil.copy(HARDWARE / board / name, out.parent / name)
        if board == "hub":
            text, relieved = relieve(out.read_text())
            out.write_text(text)
            print(f"narrowed {relieved} tracks at the RP2354A's small parts (XH-062)")
        text, grounds = ground_vias(board, out.read_text())
        if grounds:
            out.write_text(text)
            print(f"added {grounds} ground vias")
        if not fill(out, work):
            return 1
        finish(board, out, work)
        if scratch is not None:
            shutil.copy(out, scratch)
            Path(scratch).with_suffix(".sha256").write_text(hashlib.sha256(placed.encode()).hexdigest() + "\n")
            shutil.copy(work / "route.log", Path(scratch).with_suffix(".log"))
            print(f"wrote {scratch} (a trial: not the committed board)")
            return 0
        commit(board, out, placed, krt)
    return 0


def _part_span(text: str, ref: str) -> tuple[int, int]:
    """Where the footprint of part `ref` stands in a board file"""
    start = text.rindex("\n\t(footprint ", 0, text.index(f'(property "Reference" "{ref}"')) + 2
    return start, start + len(kicad_pcb._find_balanced(text, start))


def retext_part(routed: str, placed: str, stamp: dict, ref: str, *texts: str) -> str:
    """`retext` within one part's footprint, for a text that stands elsewhere too (a hole's size)."""
    (a, b), (c, d) = _part_span(placed, ref), _part_span(routed, ref)
    new = placed[a:b]
    for old_text, new_text in zip(texts[::2], texts[1::2], strict=True):
        new = new.replace(new_text, old_text)
    part_stamp = {"placed_sha256": hashlib.sha256(new.encode()).hexdigest()}
    if hashlib.sha256((placed[:a] + new + placed[b:]).encode()).hexdigest() != stamp["placed_sha256"]:
        raise ValueError(f"the placement differs from the routed one by more than {texts} in {ref}: route again")
    return routed[:c] + retext(routed[c:d], placed[a:b], part_stamp, *texts) + routed[d:]


def retext(routed: str, placed: str, stamp: dict, *texts: str) -> str:
    """The routed board with each text `old` made `new` (texts: old, new, old, new ...), where that is all that changed in its placement since
    it was routed: the present placement with `new` put back to `old` must be, by its SHA-256 in
    route.json, the one the board was routed from. So no track, pad or outline can have moved."""
    pairs, before = list(zip(texts[::2], texts[1::2], strict=True)), placed
    for old, new in pairs:
        before = before.replace(new, old)
    if hashlib.sha256(before.encode()).hexdigest() != stamp["placed_sha256"]:
        raise ValueError(f"the placement differs from the routed one by more than {pairs}: route again")
    for old, new in pairs:
        if not old or not before.count(old) == placed.count(new) == routed.count(old):
            raise ValueError(f"{old!r} is not in the routed board as often as in the placement")
        routed = routed.replace(old, new)
    return routed


_TRACKS = ("segment", "arc", "via")


def _items(text: str) -> list[str]:
    """The board file's top-level items, each net by its name alone and no net table, as KiCad 10 writes them."""
    found = kicad_pcb._split_children(text[text.index("(kicad_pcb"):].rstrip())
    table = {m[1]: m[2] for i in found if (m := re.fullmatch(r'\(net (\d+) ("[^"]*")\)', i))}
    named = [re.sub(r'\(net \d+ ("[^"]*")\)', r"(net \1)", i) for i in found if not re.match(r"\(net \d", i)]
    return [re.sub(r"\(net (\d+)\)", lambda m: f"(net {table[m[1]]})", i) for i in named]


def _tag(item: str) -> str:
    return re.match(r"\((\w+)", item)[1]


def _bare(item: str) -> str:
    """An item without its uuids, which count up through the file and so move with any part before it."""
    return re.sub(r'\s*\(uuid "[^"]*"\)', "", item)


def _ref(footprint: str) -> str:
    return re.search(r'\(property "Reference" "([^"]+)"', footprint)[1]


def _pads(footprint: str) -> dict[str, tuple[tuple[float, float], str | None]]:
    """pad -> (its place on the board, its net)"""
    places = kicad_pcb.read_placed_pads(footprint)
    nets = {}
    for pad in (c for c in kicad_pcb._split_children(footprint) if _tag(c) == "pad"):
        net = re.search(r'\(net "([^"]*)"\)', pad)
        nets[re.match(r'\(pad "([^"]*)"', pad)[1]] = net[1] if net else None
    return {num: (xy, nets[num]) for (_, num), xy in places.items()}


def carry(routed: str, before: str, placed: str, stamp: dict) -> tuple[str, list[str], list[str]]:
    """The routed board with what changed from the placement `before`, the one it was routed from, to `placed`: a part's
    footprint and nets, in its place with its pads where they were, and generated tracks and vias added. The tracks
    that end on a pad under a net it no longer has are taken out; `prune_dangling` then takes out the rest of each, and only
    after that may the new copper go in (`add`): it can cross what the old nets leave. Anything else that changed wants a
    new route. Returns the text, the parts and the new copper."""
    if hashlib.sha256(before.encode()).hexdigest() != stamp["placed_sha256"]:
        raise ValueError("the board was not routed from that placement")
    old, new = _items(before), _items(placed)
    was, now = {_bare(i) for i in old}, {_bare(i) for i in new}
    gone, come = [i for i in old if _bare(i) not in now], [i for i in new if _bare(i) not in was]
    parts = {_ref(i): i for i in come if _tag(i) == "footprint"}
    copper = [i for i in come if _tag(i) in _TRACKS]
    if len(parts) + len(copper) != len(come) or [_tag(i) for i in gone] != ["footprint"] * len(parts) \
            or {_ref(i) for i in gone} != set(parts):
        raise ValueError("more changed than a part in its place and copper added: route again")
    ends = []  # (net, place) no longer joined
    for item in gone:
        a, b = _pads(item), _pads(parts[_ref(item)])
        spot = [next(kicad_pcb._child_at(c) for c in kicad_pcb._split_children(i) if _tag(c) == "at") for i in (item, parts[_ref(item)])]
        if spot[0] != spot[1] or set(a) != set(b) or any(math.dist(a[n][0], b[n][0]) > 1e-3 for n in a):
            raise ValueError(f"{_ref(item)}: it or its pads moved: route again")
        ends += [(net, xy) for n, (xy, net) in a.items() if net and net != b[n][1]]
    taken = set(re.findall(r'\(uuid "([^"]+)"\)', routed))  # the generator counts its uuids up, so a new item's may be another's

    def fresh(item):
        return re.sub(r'\(uuid "([^"]+)"\)', lambda m: m[0] if m[1] not in taken else
                      f'(uuid "{uuid_mod.uuid5(uuid_mod.NAMESPACE_URL, "wl-xmultitap/carried/" + stamp["placed_sha256"] + m[1])}")', item)

    drop = set()
    for item in _items(routed):
        if _tag(item) == "footprint" and _ref(item) in parts:
            start, stop = _part_span(routed, _ref(item))
            routed = routed[:start] + fresh(parts[_ref(item)]) + routed[stop:]
        elif _tag(item) in ("segment", "arc") and (net := re.search(r'\(net "([^"]*)"\)', item)):
            at = [(float(x), float(y)) for x, y in re.findall(r"\((?:start|end) ([-\d.]+) ([-\d.]+)\)", item)]
            if any(n == net[1] and math.dist(xy, e) < 0.3 for n, xy in ends for e in at):
                drop.add(re.search(r'\(uuid "([^"]+)"\)', item)[1])
    routed, _ = _drop_items(routed, drop)
    return routed, sorted(parts), [fresh(i) for i in copper]


def add(text: str, copper: list[str]) -> str:
    end = text.rstrip().rindex(")")
    return text[:end] + "".join(f"\t{i}\n" for i in copper) + text[end:]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("board", choices=sorted(gen_pcb.PLANS))
    ap.add_argument("--krt", type=Path, help="a KiCadRoutingTools checkout, its router built")
    ap.add_argument("--krt-python", default=sys.executable, help="a Python with numpy, scipy and shapely")
    ap.add_argument("--try", dest="scratch", type=Path, metavar="FILE",
                    help="write the routed board to FILE only (a trial; a board in UNROUTABLE needs it)")
    ap.add_argument("--finish", type=Path, metavar="FILE",
                    help="take a board --try wrote from the present placement, finish it and commit it")
    ap.add_argument("--retext", nargs="+", metavar="OLD NEW",
                    help="carry changed texts (pairs) of the placement into the committed board, which is not re-routed")
    ap.add_argument("--part", metavar="REF", help="with --retext: within this part's footprint only")
    ap.add_argument("--carry", type=Path, metavar="FILE",
                    help="carry a changed part, and generated copper added, into the committed board, which is not "
                         "re-routed; FILE is gen_pcb.build's text that board was routed from")
    ap.add_argument("--ground-vias", action="store_true",
                    help="add the missing ones of GROUND_VIAS to the committed board, which is not re-routed, and refill")
    ap.add_argument("--freerouting", type=Path, metavar="JAR",
                    help="a trial with Freerouting's jar instead (needs --try)")
    ap.add_argument("--kicad-python", default="/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework"
                    "/Versions/Current/bin/python3", help="a Python with KiCad's pcbnew (for --freerouting)")
    a = ap.parse_args(argv)
    if a.retext:
        dest, stamp_file = HARDWARE / a.board / f"{a.board}.kicad_pcb", HARDWARE / a.board / "route.json"
        placed, stamp = gen_pcb.build(a.board), json.loads(stamp_file.read_text())
        try:
            text = retext_part(dest.read_text(), placed, stamp, a.part, *a.retext) if a.part else \
                retext(dest.read_text(), placed, stamp, *a.retext)
        except ValueError as e:
            ap.error(str(e))
        stamp["placed_sha256"] = hashlib.sha256(placed.encode()).hexdigest()
        dest.write_text(text)
        stamp_file.write_text(json.dumps(stamp, indent=2) + "\n")
        return 0
    if a.carry:
        dest, stamp_file = HARDWARE / a.board / f"{a.board}.kicad_pcb", HARDWARE / a.board / "route.json"
        placed, stamp = gen_pcb.build(a.board), json.loads(stamp_file.read_text())
        try:
            text, parts, copper = carry(dest.read_text(), a.carry.read_text(), placed, stamp)
        except ValueError as e:
            ap.error(str(e))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / dest.name
            out.write_text(text)
            for ext in ("kicad_pro", "kicad_dru"):
                shutil.copy(dest.with_suffix(f".{ext}"), out.with_suffix(f".{ext}"))
            pruned = 0
            while n := prune_dangling(out, Path(tmp)):
                pruned += n
            out.write_text(add(out.read_text(), copper))
            if not fill(out, Path(tmp)):
                return 1
            shutil.copy(out, dest)
        stamp["placed_sha256"] = hashlib.sha256(placed.encode()).hexdigest()
        stamp_file.write_text(json.dumps(stamp, indent=2) + "\n")
        print(f"carried {', '.join(parts)}; pruned {pruned} tracks and vias left dangling")
        return 0
    if a.ground_vias:
        dest = HARDWARE / a.board / f"{a.board}.kicad_pcb"
        text, n = ground_vias(a.board, dest.read_text())
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / dest.name
            out.write_text(text)
            for ext in ("kicad_pro", "kicad_dru"):
                shutil.copy(dest.with_suffix(f".{ext}"), out.with_suffix(f".{ext}"))
            if n and not fill(out, Path(tmp)):
                return 1
            if n:
                shutil.copy(out, dest)
        print(f"added {n} ground vias")
        return 0
    if a.freerouting:
        if a.scratch is None:
            ap.error("--freerouting writes a trial only: give --try FILE")
        return freeroute(a.board, a.freerouting.resolve(), a.kicad_python, a.scratch)
    if a.board in UNROUTABLE and a.scratch is None:
        print(f"{a.board}: {UNROUTABLE[a.board]}", file=sys.stderr)
        return 2
    if a.krt is None:
        ap.error("--krt is required")
    if a.finish:
        placed = gen_pcb.build(a.board)
        if a.finish.with_suffix(".sha256").read_text().strip() != hashlib.sha256(placed.encode()).hexdigest():
            ap.error(f"{a.finish} was routed from another placement: route again")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / f"{a.board}.kicad_pcb"
            shutil.copy(a.finish, out)
            for ext in ("kicad_pro", "kicad_dru"):
                shutil.copy(HARDWARE / a.board / f"{a.board}.{ext}", out.with_suffix(f".{ext}"))
            finish(a.board, out, Path(tmp))
            commit(a.board, out, placed, a.krt.resolve())
        return 0
    return route(a.board, a.krt.resolve(), a.krt_python, a.scratch)


if __name__ == "__main__":
    sys.exit(main())
