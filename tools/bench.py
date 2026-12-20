"""What the bench tools share (design §13; plan Task 11): reading a stand-in recording into one row
per frame, judging whether a run is unbroken, the scope's and NI's CSV files, A-weighting, rms,
percentiles, and the record each test writes with its pass line.

Each test is one script, `tools/<test>_*.py`. It reads a stand-in recording (`tools/standin.py
record --test <test>`, which captures only that test's subset, `standin.SUBSETS`) or, where §13
says a scope or the NI measures, a CSV; computes §13's quantity; and writes a record (for
`docs/measurements/unit-<n>/<date>-<test>.md`, plan "Speeds and other figures") that ends in one
line: PASS, FAIL, MEASURED (a quantity §13 sets no limit on), or REFUSED. **A script never writes
PASS from an empty, short or broken input**: a recording with any LOST record, a record that failed
its CRC, a cut end, or a frame missing where the test needs every frame is REFUSED. Exit codes:
0 PASS or MEASURED, 1 FAIL, 2 REFUSED.

Every limit a script applies names its source: a section of the design, the plan, or a data sheet.
A number from none of these is marked UNVERIFIED where it is defined, as the builder's call.

The tools are proved on recordings the simulator makes with a known answer
(`firmware/standin/examples/sim_recording.rs`, through `tests/test_bench_tools.py`); none has
read a recording from hardware yet.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import hashlib
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import linkref  # noqa: E402
import standin  # noqa: E402

CYCLE_HZ = 150_000_000  # the stand-in's system clock (tools/standin.py: cycles of its 150 MHz)
TICK_PERIOD_CYCLES = 3000  # one frame period of that clock (xhub_pio::standin::TICK_PERIOD_CYCLES)
FRAME_HZ = 50_000  # frames a second (design §8)
CODE_V = 5.0 / 32768  # a channel code's volts (design §8.3)
NOT_MEASURED = -32768  # 0x8000 (design §8.3)
CLAMP_MIN = -31129  # the lowest real sample (design §8.3, plan Call 7)
RAIL_MAX = 32767
SENTINEL_BAND_V = -4.90  # at or below: "not measured" at the board's outputs (design §11, §14)
SLOW_SUBS = 64  # sub-slots, one per frame by the counter (design §8.4)

PASS, FAIL, MEASURED, REFUSED = "PASS", "FAIL", "MEASURED", "REFUSED"
EXIT = {PASS: 0, MEASURED: 0, FAIL: 1, REFUSED: 2}


class Refused(Exception):
    """The input cannot support a verdict: empty, short, broken, or missing something the test
    needs. The message says which."""


@dataclass
class Outcome:
    """What a script found: its verdict, the record's result lines, the reasons behind a FAIL or
    REFUSED, its numbers (for the tests), and the limits it applied with their sources."""

    verdict: str
    lines: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    values: dict = field(default_factory=dict)
    limits: list = field(default_factory=list)


def judged(failures: list, lines: list, values: dict, limits: list) -> Outcome:
    return Outcome(FAIL if failures else PASS, lines, failures, values, limits)


# --- a stand-in recording, one row per frame -------------------------------------------------------


@dataclass
class Run:
    """A stand-in recording as rows of frames, in tick order. `index` is each frame's tick, counted
    from the first frame's (so a frame missing between two shows as a step of 2); `seq` its byte 1;
    `channels` the channels every frame carries; `slow` and `digital` the words, if every frame
    carries them. `problems` lists whatever keeps the run from being unbroken."""

    name: str
    sha256: str
    size: int
    recording: standin.Recording
    first_cycle: int = 0
    index: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))
    seq: np.ndarray = field(default_factory=lambda: np.zeros(0, np.uint8))
    channels: dict = field(default_factory=dict)
    slow: np.ndarray | None = None
    digital: np.ndarray | None = None
    bad_frames: list = field(default_factory=list)
    problems: list = field(default_factory=list)

    @property
    def frames(self) -> int:
        return len(self.index)

    @property
    def seconds(self) -> float:
        """The span the frames cover, first to last tick plus one period."""
        return 0.0 if not self.frames else (int(self.index[-1]) + 1) / FRAME_HZ

    @property
    def missing(self) -> int:
        """Frames missing between the first and the last."""
        return 0 if not self.frames else int(self.index[-1]) + 1 - self.frames

    def t(self) -> np.ndarray:
        """Each frame's tick, seconds from the first frame's."""
        return self.index / FRAME_HZ

    def cycle_s(self, cycle: int) -> float:
        """A stand-in cycle (an EDGE's, a COMMAND's) as seconds from the first frame's tick."""
        return (cycle - self.first_cycle) / CYCLE_HZ

    def require_unbroken(self) -> None:
        if self.problems:
            raise Refused("the run is broken: " + "; ".join(self.problems))

    def require_seconds(self, seconds: float, source: str) -> None:
        if self.seconds < seconds:
            raise Refused(f"the run holds {self.seconds:.3f} s of frames; this test needs {seconds:g} s ({source})")

    def slow_series(self, sub: int) -> tuple[np.ndarray, np.ndarray]:
        """The frames carrying slow-word sub-slot `sub`: their rows and the words."""
        if self.slow is None:
            raise Refused("the recording does not carry the slow word")
        rows = np.nonzero((self.seq >> 2) == sub)[0]
        return rows, self.slow[rows]


def file_facts(path) -> tuple[str, str, int]:
    data = Path(path).read_bytes()
    return Path(path).name, hashlib.sha256(data).hexdigest(), len(data)


def load_run(path, channels=(), slow=False, digital=False) -> Run:
    """Read a recording into rows of the frames it holds, FRAME and SAMPLES records alike. Every
    frame must carry `channels` and the words asked for: a recording captured for another test is
    REFUSED, never read as zeros. A frame of the same tick twice is a problem, as are LOST records,
    records that failed, a cut end, BAD_FRAME records and frames missing between the first and
    the last; each test decides which it can stand (most stand none)."""
    name, sha, size = file_facts(path)
    rec = standin.read_recording(path)
    run = Run(name, sha, size, rec)
    cycles, seqs, chans, slows, digis = [], [], {c: [] for c in channels}, [], []
    for r in rec.frames:
        if r["kind"] == "bad_frame":
            run.bad_frames.append(r)
            continue
        if r["kind"] == "frame":
            f = linkref.decode_frame(r["bytes"], version="1.2")
            if not f["ok"]:
                raise Refused(f"a FRAME record holds no good frame ({f['error']})")
            have_slow, have_digital = linkref._carries(f["layout"])
            for c in channels:
                if c >= f["n_ch"]:
                    raise Refused(f"a frame of {f['n_ch']} channels has no channel {c}")
                chans[c].append(f["channels"][c])
            if (slow and not have_slow) or (digital and not have_digital):
                raise Refused("a frame's layout lacks a word this test reads")
            cycles.append(r["tick_cycle"])
            seqs.append(f["counter"] << 2 | f["frame_lo"])
            slows.append(f["slow"])
            digis.append(f["digital"])
            continue
        # SAMPLES: the named channels in channel order, then the slow and digital words.
        mask, words, count = r["channels"], r["words"], r["count"]
        named = [k for k in range(16) if mask >> k & 1]
        missing = [c for c in channels if c not in named]
        if missing or (slow and not words & standin.WORD_SLOW) or (digital and not words & standin.WORD_DIGITAL):
            raise Refused(f"the recording's subset (channels {named}, words {words}) lacks what this test reads")
        cols = len(named) + bool(words & standin.WORD_SLOW) + bool(words & standin.WORD_DIGITAL)
        a = np.frombuffer(r["data"], dtype="<u2").reshape(count, cols) if cols else np.zeros((count, 0), np.uint16)
        for c in channels:
            chans[c].extend(a[:, named.index(c)].astype(np.int16).tolist())
        at = len(named)
        if words & standin.WORD_SLOW:
            slows.extend(a[:, at].tolist())
            at += 1
        else:
            slows.extend([0] * count)
        digis.extend(a[:, at].tolist() if words & standin.WORD_DIGITAL else [0] * count)
        s = r["seq"]
        for i in range(count):
            cycles.append(r["tick_cycle"] + i * TICK_PERIOD_CYCLES)
            seqs.append(s)
            s = standin.next_seq(s)
    if cycles:
        order = np.argsort(np.asarray(cycles, dtype=np.uint64), kind="stable")
        cyc = np.asarray(cycles, dtype=np.uint64)[order]
        run.first_cycle = int(cyc[0])
        offsets = cyc - cyc[0]
        if np.any(offsets % TICK_PERIOD_CYCLES):
            raise Refused("frame ticks that are not whole periods apart")
        run.index = (offsets // TICK_PERIOD_CYCLES).astype(np.int64)
        run.seq = np.asarray(seqs, dtype=np.uint8)[order]
        run.channels = {c: np.asarray(v, dtype=np.int16)[order] for c, v in chans.items()}
        run.slow = np.asarray(slows, dtype=np.uint16)[order] if slow else None
        run.digital = np.asarray(digis, dtype=np.uint16)[order] if digital else None
        if np.any(np.diff(run.index) == 0):
            run.problems.append("a tick's frame recorded twice")
    lost = rec.lost
    if any(lost.values()):
        run.problems.append(f"LOST records: {lost['records']} records not sent, {lost['underruns']} ticks "
                            f"from an empty FIFO, {lost['overflows']} PIO words lost")
    if rec.failed:
        run.problems.append(f"{rec.failed} records failed their CRC or fields")
    if rec.incomplete:
        run.problems.append(f"the recording ends {rec.incomplete} bytes into a record")
    if run.bad_frames:
        run.problems.append(f"{len(run.bad_frames)} BAD_FRAME records")
    if run.missing:
        run.problems.append(f"{run.missing} frames missing between the first and the last")
    if not run.frames:
        run.problems.append("no frames")
    return run


def load_unbroken(path, minimum_s: float, source: str, **need) -> Run:
    """`load_run`, then REFUSED unless the run is whole and at least `minimum_s` long."""
    run = load_run(path, **need)
    if not run.frames:
        raise Refused("the recording holds no frames")
    run.require_unbroken()
    run.require_seconds(minimum_s, source)
    return run


def segment(run: Run, from_s: float, to_s: float, minimum_s: float, what: str) -> np.ndarray:
    """The rows of frames from `from_s` to `to_s` (seconds from the first frame), which must lie in
    the run and span at least `minimum_s`."""
    if to_s - from_s < minimum_s:
        raise Refused(f"{what}: {to_s - from_s:.3f} s, shorter than {minimum_s:g} s")
    if from_s < 0 or to_s > run.seconds:
        raise Refused(f"{what}: {from_s:g}-{to_s:g} s is outside the run (0-{run.seconds:.3f} s)")
    t = run.t()
    return np.nonzero((t >= from_s) & (t < to_s))[0]


# --- CSV files from a scope or the NI --------------------------------------------------------------


def read_csv(path, columns) -> dict:
    """Named float columns of a CSV with a header row; REFUSED if empty, a column is missing, or a
    cell is not a number."""
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise Refused(f"{Path(path).name} is empty")
    head = [h.strip() for h in rows[0]]
    absent = [c for c in columns if c not in head]
    if absent:
        raise Refused(f"{Path(path).name} has no column {', '.join(absent)} (it has {', '.join(head)})")
    out = {}
    try:
        for c in columns:
            k = head.index(c)
            out[c] = np.array([float(r[k]) for r in rows[1:] if r], dtype=float)
    except (ValueError, IndexError) as e:
        raise Refused(f"{Path(path).name}: a cell that is not a number ({e})") from e
    if not len(out[columns[0]]):
        raise Refused(f"{Path(path).name} has no rows")
    return out


def write_csv(path, columns: dict) -> None:
    """Write named columns as a CSV (the format `read_csv` reads)."""
    names = list(columns)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(names)
        for row in zip(*(columns[n] for n in names)):
            w.writerow([repr(float(x)) for x in row])


# --- arithmetic ------------------------------------------------------------------------------------


def rms(x) -> float:
    x = np.asarray(x, dtype=float)
    return float(np.sqrt(np.mean(x * x)))


def percentile(values, p: float) -> float:
    """The nearest-rank percentile: the smallest value with at least p % of the values at or below
    it (the value at rank ceil(p / 100 · N) in ascending order)."""
    v = np.sort(np.asarray(values, dtype=float))
    if not len(v):
        raise Refused("no values")
    rank = max(1, math.ceil(p / 100 * len(v) - 1e-9))
    return float(v[rank - 1])


# A-weighting, IEC 61672-1:2013 Annex E: the pole frequencies 20.6, 107.7, 737.9 and 12194 Hz and
# the 2.00 dB that puts 1 kHz at 0 dB, as the standard's equations are commonly reproduced. The
# standard's own text was not read for this tool (UNVERIFIED); tests/test_bench_tools.py checks
# the curve against the standard's tabulated weightings at 20 Hz, 100 Hz, 1 kHz, 10 kHz and 20 kHz
# as commonly quoted (UNVERIFIED likewise).
A_POLES_HZ = (20.6, 107.7, 737.9, 12194.0)
A_1KHZ_DB = 2.00


def a_weight(f) -> np.ndarray:
    """The A-weighting's linear gain at frequencies `f`, Hz (1.0 at 1 kHz)."""
    f2 = np.asarray(f, dtype=float) ** 2
    p1, p2, p3, p4 = (p * p for p in A_POLES_HZ)
    ra = p4 * f2 * f2 / ((f2 + p1) * np.sqrt((f2 + p2) * (f2 + p3)) * (f2 + p4))
    return ra * 10 ** (A_1KHZ_DB / 20)


def a_weighted_rms(x, fs: float, band=(20.0, 20_000.0)) -> float:
    """The A-weighted rms of `x` within `band` (Hz, inclusive): the mean removed, a Hann window,
    the power spectral density from one FFT of the whole record, weighted and summed over the
    band's bins (Parseval)."""
    x = np.asarray(x, dtype=float)
    x = x - x.mean()
    n = len(x)
    w = np.hanning(n)
    spec = np.fft.rfft(x * w)
    psd = np.abs(spec) ** 2 / (fs * np.sum(w * w))
    psd[1:-1] *= 2  # one-sided
    f = np.fft.rfftfreq(n, 1 / fs)
    sel = (f >= band[0]) & (f <= band[1])
    return float(np.sqrt(np.sum(psd[sel] * a_weight(f[sel]) ** 2) * fs / n))


def tone_rms(x, t, hz: float) -> float:
    """The rms of the sinusoid at `hz` in samples `x` at times `t`: a least-squares fit of a sine,
    a cosine and a constant."""
    w = 2 * math.pi * hz * np.asarray(t, dtype=float)
    a = np.column_stack([np.sin(w), np.cos(w), np.ones_like(w)])
    coef, *_ = np.linalg.lstsq(a, np.asarray(x, dtype=float), rcond=None)
    return float(math.hypot(coef[0], coef[1]) / math.sqrt(2))


def alias_hz(hz: float, fs: float = FRAME_HZ) -> float:
    """Where a tone at `hz` lands after sampling at `fs`: folded into 0 to fs/2."""
    return abs(hz - round(hz / fs) * fs)


# --- the record ------------------------------------------------------------------------------------


def parser(doc: str, inputs: str = "recording") -> argparse.ArgumentParser:
    """Every script's arguments: its input, and what the record names."""
    ap = argparse.ArgumentParser(description=doc.split("\n\n")[0])
    ap.add_argument(inputs, help="the stand-in recording (tools/standin.py record --test ...) or CSV")
    ap.add_argument("--unit", default="not set", help="the hub's unit number, as on its label")
    ap.add_argument("--firmware", default="not given", help="the hub firmware's commit")
    ap.add_argument("--instruments", default="not named", help="the instruments by model")
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="the record's date (local)")
    ap.add_argument("--out", help="write the record here (docs/measurements/unit-<n>/<date>-<test>.md); "
                                   "without it, print it")
    return ap


def record_text(tool: str, test: str, title: str, section: str, args, files: list, outcome: Outcome) -> str:
    """The record: what was measured, on which unit, from which files (by name and SHA-256 only, so
    no path leaves the bench PC), the results, the limits with their sources, and the result line."""
    head = [f"# {test.upper()} {title}: unit {args.unit}, {args.date}", "",
            f"- Design: {section}",
            f"- Unit: {args.unit}; hub firmware: {args.firmware}; instruments: {args.instruments}",
            f"- Tool: `tools/{tool}`"]
    for f in files:
        name, sha, size = file_facts(f)
        head.append(f"- Input: `{name}`, {size} bytes, SHA-256 {sha}")
    body = ["", "## Results", ""] + [f"- {line}" for line in outcome.lines]
    if outcome.limits:
        body += ["", "## Limits applied", ""] + [f"- {line}" for line in outcome.limits]
    if outcome.reasons:
        body += ["", "## Why", ""] + [f"- {line}" for line in outcome.reasons]
    if outcome.verdict == MEASURED:
        result = "**Result: MEASURED** (§13 sets no limit on this quantity)"
    else:
        result = f"**Result: {outcome.verdict}**"
    return "\n".join(head + body + ["", result, ""])


def finish(tool: str, test: str, title: str, section: str, args, files: list, analyze) -> int:
    """Run `analyze()`, turn a Refused into a REFUSED outcome, write the record, and give the exit
    code. A file that is not there is REFUSED too."""
    try:
        missing = [str(f) for f in files if not Path(f).is_file()]
        if missing:
            raise Refused(f"no such file: {', '.join(Path(m).name for m in missing)}")
        outcome = analyze()
    except Refused as e:
        outcome = Outcome(REFUSED, ["no verdict: the input cannot support one"], [str(e)])
    present = [f for f in files if Path(f).is_file()]
    text = record_text(tool, test, title, section, args, present, outcome)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        print(text)
    return EXIT[outcome.verdict]
