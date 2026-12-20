"""P2, a full discharge per pack type (design §13 stage 4, §9): the runtime, and the
voltage-to-charge table that replaces the provisional warnings (`firmware/core/src/battery.rs`,
plan Call 10, backlog XH-010).

The stand-in records with `tools/standin.py record --test p2` (the slow word of every frame)
from a full pack, alone in its bay (`--bay A` or `B`), to the moment its protection cuts it off.
The bay's voltage is sub-slot 6 or 7 (mV), its presence sub-slot 8 (bit 0 bay A present, bit 4 bay
B, Call 6). The runtime is from the run's first frame to the last reading with the pack present;
the run must end with the pack absent (a whole discharge) and begin with it present.

Charge at a moment is the share of the runtime still to come, at the hub's own load. The table
takes the voltage at each 5 % of charge, 100 % to 0 % (a straight line fitted to the readings
within 0.5 % of the runtime around that moment, read at it, so the ends, which have readings on
one side only, are not pulled inward; the 5 % step and the 0.5 % window are the builder's call,
UNVERIFIED), then keeps only points whose voltage rises with charge, as `ChargeTable` requires
(at least two points, voltages strictly rising, charge never falling, at most 100 %). It is
written in `ChargeTable`'s form for Task 21 to commit. §13 sets no limit: the verdict is MEASURED.
(At the stand-in's subset this is about 107 kB/s, so a 20 h discharge records about 7.7 GB, ARITH.)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

STEP_PCT = 5  # UNVERIFIED: the builder's call
WINDOW = 0.005  # UNVERIFIED: the builder's call, a share of the runtime
SUBS = {"A": 6, "B": 7}  # sub-slots: bay voltage, mV (Call 6)
PRESENT = {"A": 1 << 0, "B": 1 << 4}  # sub-slot 8 (Call 6)


def table_rust(points: list, pack: str) -> str:
    body = ", ".join(f"({mv}, {pct})" for mv, pct in points)
    return (f"/// {pack}: measured by test P2 (tools/p2_discharge.py).\n"
            f"pub const MEASURED: ChargeTable = ChargeTable {{ points: &[{body}], provisional: false }};")


def analyze(path, bay: str, pack: str) -> tuple[bench.Outcome, list]:
    run = bench.load_unbroken(path, 0.0, "", slow=True)
    rows_v, mv = run.slow_series(SUBS[bay])
    rows_p, bits = run.slow_series(8)
    present = (bits.astype(int) & PRESENT[bay]) != 0
    if not len(present) or not present[0]:
        raise bench.Refused(f"bay {bay} holds no pack at the start")
    if present[-1]:
        raise bench.Refused(f"bay {bay}'s pack is still present at the end: not a whole discharge")
    t = run.t()
    end = t[rows_p[np.nonzero(present)[0][-1]]]
    sel = t[rows_v] <= end
    tv, v = t[rows_v][sel], mv[sel].astype(float)
    v_on, tv = v[v > 0], tv[v > 0]
    if end <= 0 or len(v_on) < 2:
        raise bench.Refused("too few voltage readings with the pack present")
    points = []
    for pct in range(0, 101, STEP_PCT):
        at = (1 - pct / 100) * end
        sel = np.abs(tv - at) <= WINDOW * end
        if np.count_nonzero(sel) >= 2:
            slope, icept = np.polyfit(tv[sel] - at, v_on[sel], 1)
            points.append((int(round(float(icept))), pct))
    kept = []
    for mv_, pct in points:
        if not kept or (mv_ > kept[-1][0] and pct >= kept[-1][1]):
            kept.append((mv_, pct))
    if len(kept) < 2:
        raise bench.Refused("fewer than two table points rise with charge")
    hours = end / 3600
    values = {"runtime_s": float(end), "points": kept}
    lines = [f"pack {pack} in bay {bay}: runtime {hours:.3f} h ({end:.1f} s) to cut-off",
             f"table, {len(kept)} points (mV, %): " + ", ".join(f"({a}, {b})" for a, b in kept),
             "dropped (not rising with charge): " + (", ".join(f"({a}, {b})" for a, b in points if (a, b) not in kept)
                                                     or "none"),
             "as ChargeTable:", "", "```rust", table_rust(kept, pack), "```"]
    limits = ["none in §13: the runtime (about 20 h, ARITH, §9) and the table are recorded",
              f"points every {STEP_PCT} %, each a line fitted within ±{WINDOW:.1%} of the runtime (UNVERIFIED: "
              "the builder's call)"]
    return bench.Outcome(bench.MEASURED, lines, [], values, limits), kept


def main(argv=None) -> int:
    ap = bench.parser(__doc__)
    ap.add_argument("--bay", choices=["A", "B"], default="A")
    ap.add_argument("--pack", default="not named", help="the pack type, by model")
    ap.add_argument("--table", help="also write the table's points here, as JSON")
    a = ap.parse_args(argv)

    def run():
        outcome, kept = analyze(a.recording, a.bay, a.pack)
        if a.table:
            Path(a.table).write_text(json.dumps({"pack": a.pack, "points": kept}) + "\n", encoding="utf-8")
        return outcome

    return bench.finish(Path(__file__).name, "p2", f"discharge, {a.pack}", "§13 P2", a, [a.recording], run)


if __name__ == "__main__":
    sys.exit(main())
