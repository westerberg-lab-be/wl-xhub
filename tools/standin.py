"""The PC's side of the bench stand-in (design §13 stage 2; plan Task 10): its records, the port,
and recordings.

The stand-in is a Pico 2 that plays wl-sync's board on the bench: it sends the hub its ticks
(with commands from the PC), receives the hub's frames and stamps the photodiode edge lines, and
streams a record of each over USB (`firmware/standin/`). Its records are written here from the
table in `firmware/link/src/record.rs`'s description, independently of the Rust; both read and
write `tests/fixtures/standin-records.json`.

Each record, either way, every field little-endian:

    byte 0       0x5A, the record sync
    byte 1       the kind
    byte 2       n, the payload's length
    bytes 3..    the payload
    last 2       CRC-16/IBM-3740 (the link's, binascii.crc_hqx from 0xFFFF) over bytes 1 to 2 + n

    0x01 FRAME      tick cycle u64, the frame's bytes (1 to 41)
    0x02 BAD_FRAME  tick cycle u64, why u8, a u16, b u16 (why: 1 no sync, 2 short, 3 bad layout
                    a = byte 2, 4 bad n_ch a = n_ch, 5 bad CRC a = got b = want, 6 a dark stop
                    bit a = the byte; unused fields 0)
    0x03 EDGE       line u8 (0 PD1, 1 PD2), level u8 (1 lit), cycle u64
    0x04 COMMAND    cycle of the tick carrying its first chunk u64, the chunks (1 to 16)
    0x05 LOST       records not sent, ticks sent from an empty FIFO, PIO words lost (u32 each),
                    since the last LOST
    0x06 SAMPLES    the first frame's tick cycle u64, its byte 1 u8, channels u16, words u8, count
                    u8, then per frame the named channels (i16 each, in channel order), the slow
                    word and the digital word if named (u16 each); 13 to 255 bytes
    0x81 SEND       (PC to stand-in) a command's chunks (1 to 16), each flag set, bits 7..6 clear
    0x82 CAPTURE    (PC to stand-in) channels u16 (bit k channel k), words u8 (bit 0 the slow word,
                    bit 1 the digital word, bit 2 whole frames, alone and with channels 0)

Cycles are system cycles of the stand-in's 150 MHz clock from the moment its PIO state machines
started: the stand-in's own clock, never a time measured by anything else.

What a record per frame costs: a FRAME record of a 27-byte frame is 40 bytes, and at 50,000
frames a second that is 2.0 MB/s; the Pico 2's USB is Full Speed, 12 Mb/s (RP2350 data sheet,
build f6dffdf503a8, 2026-11-19, §12.7.1, p. 1058, read 2026-12-19) (ARITH). So the stand-in cannot
send every whole frame. **A bench test captures a subset instead** (the ruling on backlog XH-014):
`SUBSETS` names, for each test, the channels and words it reads; `Standin.capture` sends the
CAPTURE, and the stand-in then sends SAMPLES records of up to 255 consecutive frames with only
those. `subset_rate` is the arithmetic that each test's subset fits the USB with margin, and
`tests/test_bench_tools.py` holds every entry of `SUBSETS` to it. Whatever still does not fit is
counted in LOST records, and a bench tool refuses a recording with any LOST record.

Usage:
    python3 tools/standin.py record /dev/cu.usbmodem1 10 bench.rec
    python3 tools/standin.py send /dev/cu.usbmodem1 PD_THRESH 819 2048
    python3 tools/standin.py summary bench.rec
    python3 tools/standin.py fixture --write      (or --check)

The port is opened with the standard library's termios, so on macOS and Linux only.
"""

from __future__ import annotations

import argparse
import binascii
import json
import os
import signal
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "standin-records.json"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import linkref  # noqa: E402

RECORD_SYNC = 0x5A
FRAME_MAX = 41  # the longest data frame (design §8.3): 9 + 2 · 16
CHUNKS_MAX = 16
PAYLOAD_MAX = 255  # the most one length byte says: a SAMPLES record's longest payload
RECORD_MAX = 3 + PAYLOAD_MAX + 2
SAMPLES_HEADER = 13  # cycle 8, byte 1, channels 2, words 1, count 1
SAMPLES_DATA_MAX = PAYLOAD_MAX - SAMPLES_HEADER
SAMPLES_FRAMES_MAX = 255
EDGE_LINES = 2
FLAG = 0x20
WORD_SLOW, WORD_DIGITAL, WHOLE_FRAMES = 1, 2, 4

KINDS = {"frame": 0x01, "bad_frame": 0x02, "edge": 0x03, "command": 0x04, "lost": 0x05, "samples": 0x06,
         "send": 0x81, "capture": 0x82}
KIND_NAMES = {v: k for k, v in KINDS.items()}
LENGTHS = {  # payload bytes each kind takes, inclusive
    "frame": (9, 8 + FRAME_MAX),
    "bad_frame": (13, 13),
    "edge": (10, 10),
    "command": (9, 8 + CHUNKS_MAX),
    "lost": (12, 12),
    "samples": (SAMPLES_HEADER, PAYLOAD_MAX),
    "send": (1, CHUNKS_MAX),
    "capture": (3, 3),
}
WHY = {"no_sync": 1, "short": 2, "bad_layout": 3, "bad_nch": 4, "bad_crc": 5, "dark_stop_bit": 6}
WHY_NAMES = {v: k for k, v in WHY.items()}
WHY_FIELDS = {"no_sync": (), "short": (), "bad_layout": ("byte_2",), "bad_nch": ("n_ch",),
              "bad_crc": ("got", "want"), "dark_stop_bit": ("byte",)}


class RecordError(ValueError):
    """Bytes that are not a record; `reason` is short, no_sync, unknown_kind, bad_length, bad_crc
    or bad_value."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}{': ' + detail if detail else ''}")
        self.reason = reason


def crc16(data: bytes) -> int:
    return binascii.crc_hqx(data, 0xFFFF)


def next_seq(seq: int) -> int:
    """Byte 1 of the frame after one with this byte 1: the 6-bit counter one on (it advances once
    per frame sent, design §8.3) and frame_lo one on (the next tick's)."""
    return ((seq >> 2) + 1) % 64 << 2 | (seq + 1) % 4


def subset_valid(channels: int, words: int) -> bool:
    """Whether a CAPTURE may carry this subset: no word bit past 2, and whole frames alone."""
    if not (0 <= channels < 1 << 16 and 0 <= words < 1 << 8):
        return False
    if words & WHOLE_FRAMES:
        return words == WHOLE_FRAMES and channels == 0
    return words & ~(WORD_SLOW | WORD_DIGITAL) == 0


def bytes_per_frame(channels: int, words: int) -> int:
    """The bytes one frame takes in a SAMPLES record of this subset."""
    return 2 * (bin(channels).count("1") + bool(words & WORD_SLOW) + bool(words & WORD_DIGITAL))


def frames_per_record(channels: int, words: int) -> int:
    """The most frames one SAMPLES record of this subset carries."""
    per = bytes_per_frame(channels, words)
    return SAMPLES_FRAMES_MAX if per == 0 else min(SAMPLES_FRAMES_MAX, SAMPLES_DATA_MAX // per)


def _chunks_ok(chunks: bytes) -> bool:
    return 1 <= len(chunks) <= CHUNKS_MAX and all(b & 0xE0 == FLAG for b in chunks)


def _u(value, bits: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value < 1 << bits:
        raise ValueError(f"{name} {value!r} is not a {bits}-bit unsigned value")
    return value


def encode_record(rec: dict) -> bytes:
    """The bytes of one record; a ValueError for a record the stand-in could not read back."""
    kind = rec["kind"]
    if kind == "frame":
        data = bytes(rec["bytes"])
        if not 1 <= len(data) <= FRAME_MAX:
            raise ValueError(f"a frame of {len(data)} bytes")
        payload = _u(rec["tick_cycle"], 64, "tick_cycle").to_bytes(8, "little") + data
    elif kind == "bad_frame":
        why = rec["why"]
        if why not in WHY:
            raise ValueError(f"why {why!r}")
        values = [_u(rec[f], 16, f) for f in WHY_FIELDS[why]]
        if why in ("bad_layout", "bad_nch", "dark_stop_bit") and values[0] > 0xFF:
            raise ValueError(f"{WHY_FIELDS[why][0]} is a byte")
        a, b = (values + [0, 0])[:2]
        payload = (_u(rec["tick_cycle"], 64, "tick_cycle").to_bytes(8, "little") + bytes([WHY[why]])
                   + a.to_bytes(2, "little") + b.to_bytes(2, "little"))
    elif kind == "edge":
        if rec["line"] not in range(EDGE_LINES) or not isinstance(rec["lit"], bool):
            raise ValueError(f"edge line {rec['line']!r}, lit {rec['lit']!r}")
        payload = bytes([rec["line"], int(rec["lit"])]) + _u(rec["cycle"], 64, "cycle").to_bytes(8, "little")
    elif kind == "command":
        chunks = bytes(rec["chunks"])
        if not _chunks_ok(chunks):
            raise ValueError(f"not 1 to {CHUNKS_MAX} command chunks: {chunks.hex()}")
        payload = _u(rec["tick_cycle"], 64, "tick_cycle").to_bytes(8, "little") + chunks
    elif kind == "lost":
        payload = b"".join(_u(rec[k], 32, k).to_bytes(4, "little") for k in ("records", "underruns", "overflows"))
    elif kind == "send":
        chunks = bytes(rec["chunks"])
        if not _chunks_ok(chunks):
            raise ValueError(f"not 1 to {CHUNKS_MAX} command chunks: {chunks.hex()}")
        payload = chunks
    elif kind == "samples":
        channels, words, count = _u(rec["channels"], 16, "channels"), _u(rec["words"], 8, "words"), rec["count"]
        data = bytes(rec["data"])
        if not subset_valid(channels, words) or words & WHOLE_FRAMES:
            raise ValueError(f"no SAMPLES record of channels {channels:#06x}, words {words:#04x}")
        if not 1 <= count <= frames_per_record(channels, words) or len(data) != count * bytes_per_frame(channels, words):
            raise ValueError(f"{count} frames in {len(data)} bytes")
        payload = (_u(rec["tick_cycle"], 64, "tick_cycle").to_bytes(8, "little") + bytes([_u(rec["seq"], 8, "seq")])
                   + channels.to_bytes(2, "little") + bytes([words, count]) + data)
    elif kind == "capture":
        channels, words = _u(rec["channels"], 16, "channels"), _u(rec["words"], 8, "words")
        if not subset_valid(channels, words):
            raise ValueError(f"no CAPTURE of channels {channels:#06x}, words {words:#04x}")
        payload = channels.to_bytes(2, "little") + bytes([words])
    else:
        raise ValueError(f"kind {kind!r}")
    body = bytes([KINDS[kind], len(payload)]) + payload
    return bytes([RECORD_SYNC]) + body + crc16(body).to_bytes(2, "little")


def decode_record(data: bytes) -> tuple[dict, int]:
    """One record from the start of `data`, and its length; RecordError otherwise. Judged in
    order: short, no_sync, short, unknown_kind, bad_length, short, bad_crc, bad_value."""
    if not data:
        raise RecordError("short")
    if data[0] != RECORD_SYNC:
        raise RecordError("no_sync", f"{data[0]:#04x}")
    if len(data) < 3:
        raise RecordError("short")
    code, n = data[1], data[2]
    if code not in KIND_NAMES:
        raise RecordError("unknown_kind", f"{code:#04x}")
    kind = KIND_NAMES[code]
    lo, hi = LENGTHS[kind]
    if not lo <= n <= hi:
        raise RecordError("bad_length", f"{kind} of {n}")
    if len(data) < 5 + n:
        raise RecordError("short")
    got = int.from_bytes(data[3 + n:5 + n], "little")
    want = crc16(data[1:3 + n])
    if got != want:
        raise RecordError("bad_crc", f"got {got:#06x}, want {want:#06x}")
    p = data[3:3 + n]

    def le(i, k):
        return int.from_bytes(p[i:i + k], "little")

    if kind == "frame":
        rec = {"kind": kind, "tick_cycle": le(0, 8), "bytes": bytes(p[8:])}
    elif kind == "bad_frame":
        why, a, b = p[8], le(9, 2), le(11, 2)
        if why not in WHY_NAMES:
            raise RecordError("bad_value", f"why {why}")
        name = WHY_NAMES[why]
        names = WHY_FIELDS[name]
        values = (a, b)
        if any(values[i] for i in range(len(names), 2)) or (name in ("bad_layout", "bad_nch", "dark_stop_bit") and a > 0xFF):
            raise RecordError("bad_value", f"{name} with a {a}, b {b}")
        rec = {"kind": kind, "tick_cycle": le(0, 8), "why": name, **dict(zip(names, values))}
    elif kind == "edge":
        if p[0] >= EDGE_LINES or p[1] > 1:
            raise RecordError("bad_value", f"line {p[0]}, level {p[1]}")
        rec = {"kind": kind, "line": p[0], "lit": p[1] == 1, "cycle": le(2, 8)}
    elif kind == "lost":
        rec = {"kind": kind, "records": le(0, 4), "underruns": le(4, 4), "overflows": le(8, 4)}
    elif kind == "samples":
        channels, words, count, data = le(9, 2), p[11], p[12], bytes(p[SAMPLES_HEADER:])
        if (not subset_valid(channels, words) or words & WHOLE_FRAMES
                or not 1 <= count <= frames_per_record(channels, words)
                or len(data) != count * bytes_per_frame(channels, words)):
            raise RecordError("bad_value", f"{count} frames of channels {channels:#06x}, words {words:#04x} "
                                           f"in {len(data)} bytes")
        rec = {"kind": kind, "tick_cycle": le(0, 8), "seq": p[8], "channels": channels, "words": words,
               "count": count, "data": data}
    elif kind == "capture":
        channels, words = le(0, 2), p[2]
        if not subset_valid(channels, words):
            raise RecordError("bad_value", f"capture of channels {channels:#06x}, words {words:#04x}")
        rec = {"kind": kind, "channels": channels, "words": words}
    else:
        chunks = bytes(p[8:] if kind == "command" else p)
        if not _chunks_ok(chunks):
            raise RecordError("bad_value", f"chunks {chunks.hex()}")
        rec = {"kind": kind, "chunks": chunks}
        if kind == "command":
            rec = {"kind": kind, "tick_cycle": le(0, 8), "chunks": chunks}
    return rec, 5 + n


class RecordReader:
    """Records from a byte stream, as the stand-in's own receiver reads them: bytes before a 0x5A
    are skipped; after a failed record, reading resumes at the byte after its 0x5A, so a corrupted
    record never swallows the good one behind it. `failed` counts the failures."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.failed = 0
        self.skipped = 0

    def feed(self, data: bytes) -> list[dict]:
        self.buf += data
        out = []
        while True:
            k = self.buf.find(RECORD_SYNC)
            if k < 0:
                self.skipped += len(self.buf)
                self.buf.clear()
                return out
            self.skipped += k
            del self.buf[:k]
            try:
                rec, n = decode_record(bytes(self.buf[:RECORD_MAX]))
            except RecordError as e:
                if e.reason == "short":
                    return out
                self.failed += 1
                del self.buf[:1]
                continue
            out.append(rec)
            del self.buf[:n]


def command_chunks(command) -> bytes:
    """A command's chunks: a dict as `linkref.encode_command` takes it (format v1.3), e.g.
    {"op": "PD_THRESH", "pd1": 819, "pd2": 2048}, or the chunks themselves as bytes."""
    if isinstance(command, dict):
        return linkref.encode_command(command, version="1.3")
    chunks = bytes(command)
    if not _chunks_ok(chunks):
        raise ValueError(f"not 1 to {CHUNKS_MAX} command chunks (flag set, bits 7..6 clear): {chunks.hex()}")
    return chunks


# --- the capture subsets (the ruling on backlog XH-014) ----------------------------------------


@dataclass(frozen=True)
class Subset:
    """What one bench test reads of each frame: channels (0-15) and words. `None` in `SUBSETS`
    means the test reads no stand-in recording (a scope's or the NI's file instead)."""

    channels: tuple = ()
    slow: bool = False
    digital: bool = False
    why: str = ""

    @property
    def mask(self) -> int:
        return sum(1 << c for c in self.channels)

    @property
    def words(self) -> int:
        return (WORD_SLOW if self.slow else 0) | (WORD_DIGITAL if self.digital else 0)


MICS = (0, 1)
SUBSETS = {
    "a1": Subset(MICS, slow=True, why="the two mics' samples; why a mic is not measured, sub-slots 20 and 23 "
                                      "(design §13 A1)"),
    "a2": Subset(MICS, slow=True, why="the same (§13 A2)"),
    "a3": Subset((2,), why="the Tilt channel (§13 A3)"),
    "a4": Subset((5, 6), slow=True, why="both PD waveforms; the thresholds in force and the ack, "
                                         "sub-slots 11-13 (§13 A4); edges come as EDGE records"),
    "a5": Subset((7,), slow=True, why="ambient light and its raw result and conversion time, sub-slots "
                                      "14-16 (§13 A5)"),
    "a6": Subset((8,), slow=True, digital=True, why="the lever's position, the digital word, the "
                                                    "lockout (17) and the lever's setting (24-25) (§13 A6)"),
    "l1": Subset((), why="the frame counter alone: L1 counts the frames that fail (§13 L1)"),
    "p1": Subset((), slow=True, why="the packs' bits, sub-slot 8, and the counter for every frame (§13 P1)"),
    "p2": Subset((), slow=True, why="the bays' voltages and bits, sub-slots 6-9 (§13 P2)"),
    "b1": Subset(MICS, slow=True, why="the same (§13 B1)"),
    "l2": None, "l3": None, "l4": None, "b2": None, "b3": None, "frame_budget": None,
}

# The tests whose recording must show it went on after the hub's last frame (P2: the hub stops).
PINGED = ("p2",)

FRAME_RATE = 50_000  # frames a second (design §8)
# What one Full Speed bulk endpoint carries at most: 19 transactions of 64 bytes in each 1 ms frame
# (the USB 2.0 specification's frame budget for Full Speed bulk transfers, as commonly quoted;
# the specification itself not read: UNVERIFIED). The bench run measures what the stand-in
# really sustains (backlog XH-017).
FS_BULK_BYTES_PER_S = 19 * 64 * 1000
# [call] A subset must leave at least half of that unused (UNVERIFIED: the builder's margin, from
# no source), for the edge and command records, the CDC class's own traffic and the PC's latency.
SUBSET_MARGIN = 2.0


def subset_rate(channels: int, words: int, frame_rate: int = FRAME_RATE) -> float:
    """Bytes a second the stand-in sends for one subset, in full SAMPLES records (ARITH): each
    record 5 bytes of framing, the 13-byte header and its frames."""
    n = frames_per_record(channels, words)
    return frame_rate * (5 + SAMPLES_HEADER + n * bytes_per_frame(channels, words)) / n


READ_PIECE = 1 << 16  # bytes of a recording read at a time


@dataclass
class Recording:
    """Every record of a recording, by kind, in order; and what could not be read."""

    frames: list = field(default_factory=list)  # FRAME, BAD_FRAME and SAMPLES records, in order
    edges: list = field(default_factory=list)
    commands: list = field(default_factory=list)
    lost: dict = field(default_factory=lambda: {"records": 0, "underruns": 0, "overflows": 0})
    failed: int = 0  # records that failed their CRC or their fields
    skipped: int = 0  # bytes outside any record
    incomplete: int = 0  # bytes of a record cut off at the end

    @property
    def complete(self) -> bool:
        """Nothing lost, nothing corrupt, nothing cut: the only kind of recording a bench tool
        should call whole."""
        return not any(self.lost.values()) and not self.failed and not self.incomplete

    def add(self, rec: dict) -> None:
        kind = rec["kind"]
        if kind in ("frame", "bad_frame", "samples"):
            self.frames.append(rec)
        elif kind == "edge":
            self.edges.append(rec)
        elif kind == "command":
            self.commands.append(rec)
        elif kind == "lost":
            for k in self.lost:
                self.lost[k] += rec[k]


def records(path, reader: RecordReader):
    """A recording's records one after another, read in pieces: only a piece of the file is held.
    `reader` is the caller's, to ask what failed, was skipped or was cut off once they are done."""
    with open(path, "rb") as fh:
        while data := fh.read(READ_PIECE):
            yield from reader.feed(data)


def read_recording(path) -> Recording:
    """A file `Standin.record` wrote, every record held: for short recordings."""
    reader = RecordReader()
    rec = Recording()
    for r in records(path, reader):
        rec.add(r)
    rec.failed, rec.skipped, rec.incomplete = reader.failed, reader.skipped, len(reader.buf)
    return rec


SETTLE_S = 1.0  # [call] dropped before a recording starts (UNVERIFIED: the builder's); the ring is 64 KiB
PING_S = 1.0  # [call] the longest wait for the closing PING's COMMAND record (UNVERIFIED: the builder's)


class Standin:
    """The stand-in on an open stream (a port from `open_standin`, or anything with `read(n)`
    giving what has arrived, possibly nothing, and `write(data)`).

    `frames()` and `edges()` each give their kind's records as they arrive, keeping the other
    kinds for the other; `lost` and `commands` gather as they pass."""

    READ = 4096

    def __init__(self, stream, *, clock=time.monotonic) -> None:
        self.stream = stream
        self.clock = clock
        self.reader = RecordReader()
        self._frames: deque = deque()
        self._edges: deque = deque()
        self.commands: list = []
        self.lost = {"records": 0, "underruns": 0, "overflows": 0}

    def _pump(self) -> bytes:
        data = self.stream.read(self.READ) or b""
        for rec in self.reader.feed(data):
            kind = rec["kind"]
            if kind in ("frame", "bad_frame", "samples"):
                self._frames.append(rec)
            elif kind == "edge":
                self._edges.append(rec)
            elif kind == "command":
                self.commands.append(rec)
            elif kind == "lost":
                for k in self.lost:
                    self.lost[k] += rec[k]
        return data

    def _records(self, queue: deque, timeout):
        quiet_since = self.clock()
        while True:
            while queue:
                yield queue.popleft()
                quiet_since = self.clock()
            if self._pump():
                continue
            if timeout is not None and self.clock() - quiet_since >= timeout:
                return

    def frames(self, timeout: float | None = None):
        """FRAME, BAD_FRAME and SAMPLES records as they come; ends after `timeout` seconds with
        none."""
        return self._records(self._frames, timeout)

    def edges(self, timeout: float | None = None):
        """EDGE records as they come; ends after `timeout` seconds with none."""
        return self._records(self._edges, timeout)

    def send(self, command) -> bytes:
        """Queue a command on the stand-in's ticks; give the chunks sent."""
        chunks = command_chunks(command)
        self.stream.write(encode_record({"kind": "send", "chunks": chunks}))
        return chunks

    def capture(self, subset: Subset | None) -> bytes:
        """Ask the stand-in for this subset of each frame from now on (`None`: whole frames, as at
        power-up); give the record sent."""
        if subset is None:
            rec = {"kind": "capture", "channels": 0, "words": WHOLE_FRAMES}
        else:
            rec = {"kind": "capture", "channels": subset.mask, "words": subset.words}
        data = encode_record(rec)
        self.stream.write(data)
        return data

    def record(self, path, seconds: float, *, settle: float = 0.0, stop=lambda: False, ping: bool = False) -> int:
        """Write what the stand-in sends for `seconds`, or until `stop()`, to `path`, as it came; give
        the count of bytes. `read_recording` reads the file.

        **It starts and ends between records.** What comes in the first `settle` seconds is read and
        dropped: with no one reading, the stand-in has filled its ring with whole frames and counts what
        did not fit, and that LOST record would have every bench tool refuse the run. A record that the
        end cuts through is left out.

        With `ping`, a PING goes out at the end and the recording runs on until its COMMAND record is in
        (a second at most): that shows the stand-in was still recording when the last frame was long past."""
        reader = RecordReader()
        until = self.clock() + settle
        while self.clock() < until:
            reader.feed(self.stream.read(self.READ) or b"")
        with open(path, "wb") as out:
            n = out.write(bytes(reader.buf))

            def take() -> list:
                nonlocal n
                data = self.stream.read(self.READ) or b""
                n += out.write(data)
                return reader.feed(data)

            end = self.clock() + seconds
            while self.clock() < end and not stop():
                take()
            if ping:
                self.send({"op": "PING"})
                end = self.clock() + PING_S
                while self.clock() < end and not any(r["kind"] == "command" for r in take()):
                    pass
            n -= len(reader.buf)
            out.truncate(n)
        return n

    def close(self) -> None:
        self.stream.close()


def open_standin(port: str) -> Standin:
    """Open the stand-in's USB serial port, raw, reads returning within 0.1 s (macOS, Linux)."""
    import termios
    import tty

    fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
    tty.setraw(fd)
    attrs = termios.tcgetattr(fd)
    attrs[6][termios.VMIN], attrs[6][termios.VTIME] = 0, 1
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return Standin(os.fdopen(fd, "r+b", buffering=0))


# --- the golden cases ----------------------------------------------------------------------------


def _hexed(rec: dict) -> dict:
    return {k: (v.hex() if isinstance(v, bytes) else v) for k, v in rec.items()}


def _raw(kind: int, payload: bytes) -> bytes:
    """A record with any kind and payload, its CRC correct: for the cases that must be refused."""
    body = bytes([kind, len(payload)]) + payload
    return bytes([RECORD_SYNC]) + body + crc16(body).to_bytes(2, "little")


def fixture_cases() -> list[dict]:
    """The cases `tests/fixtures/standin-records.json` holds: good records with their bytes, and
    bytes both sides must refuse, with the reason."""
    v12 = linkref.encode_frame(5, 3, [0, 1, -1, 32767, -31129, -32768, 100, -100, 16384], 0x0100,
                               version="1.2", digital=0x0003)
    longest = linkref.encode_frame(63, 0, list(range(-8, 8)), 0xFFFF, version="1.2", digital=0x0300)
    assert len(v12) == 27 and len(longest) == FRAME_MAX
    pd = linkref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 2048}, version="1.2")
    lever = linkref.encode_command({"op": "LEVER_THRESH", "threshold": 16384, "hysteresis": 1638}, version="1.2")
    ping = linkref.encode_command({"op": "PING"}, version="1.2")
    top = 2**64 - 1
    good = [
        ("frame_v1_2_nine_channels", {"kind": "frame", "tick_cycle": 2948, "bytes": v12}),
        ("frame_the_longest", {"kind": "frame", "tick_cycle": top, "bytes": longest}),
        ("frame_of_one_byte", {"kind": "frame", "tick_cycle": 0, "bytes": b"\xa5"}),
        ("bad_frame_no_sync", {"kind": "bad_frame", "tick_cycle": 5948, "why": "no_sync"}),
        ("bad_frame_short", {"kind": "bad_frame", "tick_cycle": 8948, "why": "short"}),
        ("bad_frame_bad_layout", {"kind": "bad_frame", "tick_cycle": 11948, "why": "bad_layout", "byte_2": 0x49}),
        ("bad_frame_bad_nch", {"kind": "bad_frame", "tick_cycle": 14948, "why": "bad_nch", "n_ch": 17}),
        ("bad_frame_bad_crc", {"kind": "bad_frame", "tick_cycle": top, "why": "bad_crc", "got": 0x1234, "want": 0xABCD}),
        ("bad_frame_dark_stop_bit", {"kind": "bad_frame", "tick_cycle": 1 << 40, "why": "dark_stop_bit", "byte": 0xA5}),
        ("edge_pd1_lit", {"kind": "edge", "line": 0, "lit": True, "cycle": 101}),
        ("edge_pd2_dark", {"kind": "edge", "line": 1, "lit": False, "cycle": (1 << 40) + 3}),
        ("edge_at_the_top", {"kind": "edge", "line": 1, "lit": True, "cycle": top}),
        ("command_pd_thresh_819_2048", {"kind": "command", "tick_cycle": 32948, "chunks": pd}),
        ("command_lever_thresh_defaults", {"kind": "command", "tick_cycle": 35948, "chunks": lever}),
        ("command_sixteen_chunks", {"kind": "command", "tick_cycle": 1, "chunks": b"\x3f" * 16}),
        ("lost_counts", {"kind": "lost", "records": 1, "underruns": 2, "overflows": 3}),
        ("lost_at_the_top", {"kind": "lost", "records": 2**32 - 1, "underruns": 0, "overflows": 2**32 - 1}),
        ("send_ping", {"kind": "send", "chunks": ping}),
        ("send_one_chunk", {"kind": "send", "chunks": b"\x20"}),
        ("send_lever_thresh_defaults", {"kind": "send", "chunks": lever}),
        ("samples_two_mics_one_frame", {"kind": "samples", "tick_cycle": 2948, "seq": 0x17, "channels": 0b11,
                                        "words": 0, "count": 1, "data": bytes.fromhex("0180ff7f")}),
        ("samples_two_mics_sixty_frames", {"kind": "samples", "tick_cycle": top, "seq": 0xFF, "channels": 0b11,
                                           "words": 0, "count": 60, "data": bytes(range(240))}),
        ("samples_lever_slow_and_digital", {"kind": "samples", "tick_cycle": 5948, "seq": 2, "channels": 1 << 8,
                                            "words": WORD_SLOW | WORD_DIGITAL, "count": 2,
                                            "data": bytes.fromhex("0040" "1200" "0300" "0000" "1800" "0001")}),
        ("samples_counter_only", {"kind": "samples", "tick_cycle": 0, "seq": 0, "channels": 0, "words": 0,
                                  "count": 255, "data": b""}),
        ("samples_every_channel", {"kind": "samples", "tick_cycle": 1, "seq": 9, "channels": 0xFFFF,
                                   "words": WORD_SLOW | WORD_DIGITAL, "count": 6, "data": bytes(216)}),
        ("capture_two_mics", {"kind": "capture", "channels": 0b11, "words": 0}),
        ("capture_lever_with_words", {"kind": "capture", "channels": 1 << 8, "words": WORD_SLOW | WORD_DIGITAL}),
        ("capture_whole_frames", {"kind": "capture", "channels": 0, "words": WHOLE_FRAMES}),
    ]
    cases = [{"name": n, "hex": encode_record(r).hex(), "record": _hexed(r)} for n, r in good]
    frame = encode_record(good[0][1])
    t8 = (5).to_bytes(8, "little")
    bad = [
        ("refused_no_sync", b"\xa5" + frame[1:], "no_sync"),
        ("refused_crc_flipped", frame[:-1] + bytes([frame[-1] ^ 0x01]), "bad_crc"),
        ("refused_a_payload_bit_flipped", frame[:20] + bytes([frame[20] ^ 0x10]) + frame[21:], "bad_crc"),
        ("refused_unknown_kind", _raw(0x07, b"\x00" * 4), "unknown_kind"),
        ("refused_kind_0x83", _raw(0x83, b"\x21"), "unknown_kind"),
        ("refused_edge_of_nine_bytes", _raw(0x03, b"\x00" * 9), "bad_length"),
        ("refused_frame_with_no_bytes", _raw(0x01, t8), "bad_length"),
        ("refused_send_of_seventeen", _raw(0x81, b"\x21" * 17), "bad_length"),
        ("refused_send_of_none", _raw(0x81, b""), "bad_length"),
        ("refused_edge_line_2", _raw(0x03, b"\x02\x01" + t8), "bad_value"),
        ("refused_edge_level_2", _raw(0x03, b"\x00\x02" + t8), "bad_value"),
        ("refused_command_chunk_without_flag", _raw(0x04, t8 + b"\x21\x01"), "bad_value"),
        ("refused_send_chunk_with_bit_6", _raw(0x81, b"\x61"), "bad_value"),
        ("refused_bad_frame_why_7", _raw(0x02, t8 + b"\x07" + b"\x00" * 4), "bad_value"),
        ("refused_bad_frame_why_0", _raw(0x02, t8 + b"\x00" + b"\x00" * 4), "bad_value"),
        ("refused_no_sync_with_a_value", _raw(0x02, t8 + b"\x01\x01\x00\x00\x00"), "bad_value"),
        ("refused_bad_layout_wider_than_a_byte", _raw(0x02, t8 + b"\x03\x00\x01\x00\x00"), "bad_value"),
        ("refused_bad_nch_with_b", _raw(0x02, t8 + b"\x04\x11\x00\x01\x00"), "bad_value"),
        ("refused_samples_with_no_frames", _raw(0x06, t8 + b"\x00\x03\x00\x00\x00"), "bad_value"),
        ("refused_samples_a_frame_short", _raw(0x06, t8 + b"\x00\x03\x00\x00\x02" + bytes(6)), "bad_value"),
        ("refused_samples_a_byte_long", _raw(0x06, t8 + b"\x00\x03\x00\x00\x01" + bytes(5)), "bad_value"),
        ("refused_samples_of_whole_frames", _raw(0x06, t8 + b"\x00\x00\x00\x04\x01"), "bad_value"),
        ("refused_samples_word_bit_3", _raw(0x06, t8 + b"\x00\x00\x00\x08\x01"), "bad_value"),
        ("refused_samples_count_sixty_one", _raw(0x06, t8 + b"\x00\x03\x00\x00\x3d" + bytes(240)), "bad_value"),
        ("refused_samples_header_short", _raw(0x06, t8 + b"\x00\x03\x00\x00"), "bad_length"),
        ("refused_capture_whole_with_a_channel", _raw(0x82, b"\x01\x00\x04"), "bad_value"),
        ("refused_capture_whole_with_a_word", _raw(0x82, b"\x00\x00\x05"), "bad_value"),
        ("refused_capture_word_bit_7", _raw(0x82, b"\x00\x00\x80"), "bad_value"),
        ("refused_capture_of_two_bytes", _raw(0x82, b"\x03\x00"), "bad_length"),
        ("short_header_only", frame[:3], "short"),
        ("short_one_byte_missing", frame[:-1], "short"),
    ]
    cases += [{"name": n, "hex": b.hex(), "error": e} for n, b, e in bad]
    return cases


def fixture_json() -> str:
    doc = {
        "note": "Records of the bench stand-in (firmware/link/src/record.rs; tools/standin.py), "
                "written by `python3 tools/standin.py fixture --write`. Rust and Python must both "
                "write each good case's bytes and read them back, and refuse each bad case for its reason.",
        "record_sync": RECORD_SYNC,
        "record_max": RECORD_MAX,
        "chunks_max": CHUNKS_MAX,
        "cases": fixture_cases(),
    }
    return json.dumps(doc, indent=1) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record", help="write what the stand-in sends for some seconds, or until Ctrl-C")
    r.add_argument("--test", choices=sorted(k for k, v in SUBSETS.items() if v is not None),
                   help="capture only what this bench test reads (SUBSETS); without it, whole frames")
    r.add_argument("port")
    r.add_argument("seconds", type=float)
    r.add_argument("out")
    s = sub.add_parser("send", help="queue one command on the stand-in's ticks")
    s.add_argument("port")
    s.add_argument("op", choices=sorted(linkref.OPCODES))
    s.add_argument("values", type=int, nargs="*")
    m = sub.add_parser("summary", help="count what a recording holds")
    m.add_argument("path")
    f = sub.add_parser("fixture", help="write or check tests/fixtures/standin-records.json")
    f.add_argument("--write", action="store_true")
    f.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "fixture":
        text = fixture_json()
        if a.write:
            FIXTURE.write_text(text, encoding="utf-8")
            return 0
        current = FIXTURE.exists() and FIXTURE.read_text(encoding="utf-8") == text
        print("current" if current else f"{FIXTURE.relative_to(ROOT)} is not what the tool writes")
        return 0 if current else 1
    if a.cmd == "summary":
        reader, rec, count = RecordReader(), Recording(), dict.fromkeys([*KINDS, "sampled"], 0)
        for x in records(a.path, reader):  # counted, not held: a recording may be hours long
            count[x["kind"]] += 1
            if x["kind"] == "samples":
                count["sampled"] += x["count"]
            elif x["kind"] == "lost":
                rec.add(x)
        rec.failed, rec.skipped, rec.incomplete = reader.failed, reader.skipped, len(reader.buf)
        print(json.dumps({"frames": count["frame"], "sampled_frames": count["sampled"],
                          "bad_frames": count["bad_frame"], "edges": count["edge"], "commands": count["command"],
                          "lost": rec.lost, "failed": rec.failed, "skipped": rec.skipped,
                          "incomplete": rec.incomplete, "complete": rec.complete}))
        return 0
    standin = open_standin(a.port)
    try:
        if a.cmd == "record":
            standin.capture(SUBSETS[a.test] if a.test else None)
            # Ctrl-C ends the recording as the time does: a day's run is not lost to it.
            asked = []
            signal.signal(signal.SIGINT, lambda *_: asked.append(True))
            n = standin.record(a.out, a.seconds, settle=SETTLE_S, stop=lambda: bool(asked), ping=a.test in PINGED)
            print(f"{n} bytes to {a.out}")
        else:
            keys = {"PD_THRESH": ("pd1", "pd2"), "LEVER_THRESH": ("threshold", "hysteresis"), "PING": (),
                    "SLOW_BUS": ("mode", "seconds")}[a.op]
            if len(a.values) != len(keys):
                ap.error(f"{a.op} takes {len(keys)} values")
            chunks = standin.send({"op": a.op, **dict(zip(keys, a.values))})
            print(f"sent {chunks.hex()}")
    finally:
        standin.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
