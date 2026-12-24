"""P2, a full discharge per pack type (design §13 stage 4, §9): the runtime, and the
voltage-to-charge table that replaces the provisional warnings (`firmware/core/src/battery.rs`,
plan Call 10, backlog XH-010).

The stand-in records with `tools/standin.py record --test p2` (the slow word of every frame) from a
full pack in its bay (`--bay A` or `B`). The bay's voltage is sub-slot 6 or 7 (mV), its state sub-slot 8
(bits 0 to 3 bay A present, supplying, low, critical; bits 4 to 7 bay B, Call 6). The runtime is from the
run's first frame to the last reading with the pack present, and the run must hold the discharge's end,
which comes in one of two ways:

- **the hub stops** (the pack alone: at its lockout, near 5.30 V, or when the pack cuts off). The frames then
  end, or break off for 0.1 s or more: a hub that starts again waits that long for its ADC's supply before
  its first frame (`firmware/hub/src/selfcheck.rs`, SUPPLY_WAIT_NS). The last reading must say
  "critical", since a pulled fiber looks the same. And the recording must show it went on: frames after
  the break, or the PING `standin.py` sends at a P2 recording's end, whose COMMAND record must come 1 s or
  more after the last frame (the builder's call, UNVERIFIED). BAD_FRAME records after the last good frame
  are the frame the stop cut through. Frames after the stop are a hub that started again: said, never
  used, and to be cured before a session (docs/bring-up.md step 5.10);
- **the bay reads absent** while the other pack carries the hub.

Up to that end the run must be unbroken. **The recording is read as a stream, twice** (once for the end, once
for the table), so the memory used does not grow with it: a 20 h discharge is about 7.7 GB (ARITH).

Charge at a moment is the share of the runtime still to come, at the hub's own load. The table
takes the voltage at each 5 % of charge, 100 % to 0 % (a straight line fitted to the readings
within 0.5 % of the runtime around that moment, read at it, so the ends, which have readings on
one side only, are not pulled inward; the 5 % step and the 0.5 % window are the builder's call,
UNVERIFIED), then keeps only points whose voltage rises with charge, as `ChargeTable` requires
(at least two points, voltages strictly rising, charge never falling, at most 100 %). It is
written in `ChargeTable`'s form for Task 21 to commit. §13 sets no limit: the verdict is MEASURED.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bench  # noqa: E402

STEP_PCT = 5  # UNVERIFIED: the builder's call
WINDOW = 0.005  # UNVERIFIED: the builder's call, a share of the runtime
SUBS = {"A": 6, "B": 7}  # sub-slots: bay voltage, mV (Call 6)
PRESENT = {"A": 1 << 0, "B": 1 << 4}  # sub-slot 8 (Call 6)
CRITICAL = {"A": 1 << 3, "B": 1 << 7}  # sub-slot 8 (Call 6)
STOP_FRAMES = bench.FRAME_HZ // 10  # frames missing that a restart takes at least: 0.1 s (see above)
WENT_ON_S = 1.0  # UNVERIFIED: the builder's call


@dataclass
class End:
    """Where a discharge ended: frames counted from the run's first."""

    last_present: int = -1  # the last reading of sub-slot 8 with the pack present
    present: bool = False  # and whether the last reading of all still had it
    critical: bool = False  # whether that one said "critical"
    critical_from: int | None = None  # the first that did
    last_mv: int = 0  # the last voltage above 0
    last_frame: int = -1  # the last frame before the stop
    back_after: int | None = None  # frames from it to the next one, if the hub started again
    bad_within: int = 0  # BAD_FRAME records between frames before the stop
    missing_within: int = 0
    readings: int = 0


def find_end(run: bench.Stream, bay: str) -> End:
    """The discharge's end, in one pass over the run."""
    e = End()
    for block in run:
        if e.back_after is not None:
            continue  # after the stop: only the stream's own counts go on
        steps = np.diff(block.index, prepend=e.last_frame)
        breaks = np.nonzero(steps > STOP_FRAMES)[0]
        n = int(breaks[0]) if len(breaks) else len(steps)
        if n:
            e.missing_within += int(np.sum(steps[:n] - 1))
            e.bad_within += block.bad_before
            e.last_frame = int(block.index[n - 1])
            _, mv = block.slow_series(SUBS[bay], slice(n))
            if np.any(mv):
                e.last_mv = int(mv[mv > 0][-1])
            at, bits = block.slow_series(8, slice(n))
            here = (bits & PRESENT[bay]) != 0
            if len(at) and not e.readings and not here[0]:
                raise bench.Refused(f"bay {bay} holds no pack at the start")
            e.readings += len(at)
            if len(at):
                e.present = bool(here[-1])
            if np.any(here):
                e.last_present = int(at[here][-1])
                low = (bits[here] & CRITICAL[bay]) != 0
                e.critical = bool(low[-1])
                if e.critical_from is None and np.any(low):
                    e.critical_from = int(at[here][low][0])
        if len(breaks):
            e.back_after = int(steps[n])
    return e


class Lines:
    """The table's straight lines, fitted a block at a time: for each moment, only sums are kept."""

    def __init__(self, end: int) -> None:
        self.end = end
        self.pcts = list(range(0, 101, STEP_PCT))
        self.at = [(1 - pct / 100) * end for pct in self.pcts]
        self.sums = np.zeros((len(self.pcts), 5))  # n, x, y, xx, xy: x in seconds from the moment, y in mV

    def add(self, index: np.ndarray, mv: np.ndarray) -> None:
        half = WINDOW * self.end
        for k, at in enumerate(self.at):
            if not len(index) or index[-1] < at - half or index[0] > at + half:
                continue
            sel = np.abs(index - at) <= half
            x, y = (index[sel] - at) / bench.FRAME_HZ, mv[sel].astype(float)
            self.sums[k] += (len(x), x.sum(), y.sum(), (x * x).sum(), (x * y).sum())

    def points(self) -> list:
        """(mV, %) at each moment with two readings or more: the least-squares line, read at the moment."""
        out = []
        for pct, (n, x, y, xx, xy) in zip(self.pcts, self.sums):
            if n >= 2:
                out.append((int(round((y * xx - x * xy) / (n * xx - x * x))), pct))
        return out


def table_rust(points: list, pack: str) -> str:
    body = ", ".join(f"({mv}, {pct})" for mv, pct in points)
    return (f"/// {pack}: measured by test P2 (tools/p2_discharge.py).\n"
            f"pub const MEASURED: ChargeTable = ChargeTable {{ points: &[{body}], provisional: false }};")


def how_it_ended(run: bench.Stream, e: End, bay: str) -> tuple[str, list]:
    """The discharge's end in words, and what must be known about it; REFUSED if the run does not hold one."""
    where = f"{(e.last_frame + 1) / bench.FRAME_HZ:.3f} s into the run"
    broken = [p for p in run.problems if "BAD_FRAME" not in p and "missing between" not in p]
    if e.bad_within:
        broken.append(f"{e.bad_within} BAD_FRAME records before the end")
    if e.missing_within:
        broken.append(f"{e.missing_within} frames missing before the end")
    if broken:
        raise bench.Refused("the run is broken: " + "; ".join(broken))
    if not e.present:
        return f"bay {bay} read absent", []
    tail = 0.0  # how long the recording is known to have gone on after the last frame
    if e.back_after is not None:
        tail = e.back_after / bench.FRAME_HZ
    elif run.last_command_cycle is not None:
        tail = (run.last_command_cycle - run.first_cycle) / bench.CYCLE_HZ - e.last_frame / bench.FRAME_HZ
    if e.back_after is None and tail < WENT_ON_S:
        raise bench.Refused(f"bay {bay}'s pack is still present at the end, and nothing shows that the hub stopped "
                            f"rather than the recording: not a whole discharge. After the hub stops, let "
                            f"`standin.py record --test p2` run on for some seconds and end it with Ctrl-C: it "
                            f"closes the recording with a PING")
    if not e.critical:
        raise bench.Refused(f"the frames stop {where} with bay {bay} at {e.last_mv} mV and its \"critical\" bit "
                            f"clear: a pulled fiber or a fault, not the end of a discharge")
    warned = (e.last_frame - e.critical_from) / bench.FRAME_HZ
    text = (f"the hub stopped, its last reading {e.last_mv} mV; \"critical\" first showed {warned:.1f} s "
            f"before" + (f"; {run.bad_frames} BAD_FRAME records after its last frame" if run.bad_frames else ""))
    if e.back_after is None:
        return text + f"; no frame in the {tail:.1f} s recorded after it", []
    return text, [f"THE HUB STARTED AGAIN: a frame {tail:.3f} s after its stop. A pack that recovers past the start "
                  "voltage makes a hub start and stop by itself: raise the start voltage before any session "
                  "(docs/bring-up.md step 5.10). The table uses the time before the stop only"]


def analyze(path, bay: str, pack: str) -> tuple[bench.Outcome, list]:
    run = bench.Stream(path, slow=True)
    e = find_end(run, bay)
    if not run.frames:
        raise bench.Refused("the recording holds no frames" + (": " + "; ".join(run.problems) if len(run.problems) > 1 else ""))
    ended, warnings = how_it_ended(run, e, bay)
    lines_ = Lines(e.last_present)
    readings = 0
    for block in bench.Stream(path, slow=True):
        if block.index[0] > e.last_present:
            break
        at, mv = block.slow_series(SUBS[bay])
        on = (at <= e.last_present) & (mv > 0)
        lines_.add(at[on], mv[on])
        readings += int(np.sum(on))
    end = e.last_present / bench.FRAME_HZ
    if end <= 0 or readings < 2:
        raise bench.Refused("too few voltage readings with the pack present")
    points = lines_.points()
    kept = []
    for mv_, pct in points:
        if not kept or (mv_ > kept[-1][0] and pct >= kept[-1][1]):
            kept.append((mv_, pct))
    if len(kept) < 2:
        raise bench.Refused("fewer than two table points rise with charge")
    hours = end / 3600
    values = {"runtime_s": float(end), "points": kept, "last_mv": e.last_mv, "restarted": e.back_after is not None}
    lines = [f"pack {pack} in bay {bay}: runtime {hours:.3f} h ({end:.1f} s) to its end",
             f"the end: {ended}",
             f"table, {len(kept)} points (mV, %): " + ", ".join(f"({a}, {b})" for a, b in kept),
             "dropped (not rising with charge): " + (", ".join(f"({a}, {b})" for a, b in points if (a, b) not in kept)
                                                     or "none"),
             "as ChargeTable:", "", "```rust", table_rust(kept, pack), "```"]
    limits = ["none in §13: the runtime (about 20 h, ARITH, §9) and the table are recorded",
              f"points every {STEP_PCT} %, each a line fitted within ±{WINDOW:.1%} of the runtime (UNVERIFIED: "
              "the builder's call)"]
    return bench.Outcome(bench.MEASURED, lines, warnings, values, limits), kept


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
