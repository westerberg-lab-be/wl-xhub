"""The bench stand-in's records (firmware/link/src/record.rs; tools/standin.py): Python and Rust
agree on every byte, through the golden cases both read (tests/fixtures/standin-records.json)
and through random records the Python writes and the Rust reads back
(firmware/link/examples/record.rs); and the PC's side, `Standin` and `read_recording`, on a
simulated port."""

import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import linkref  # noqa: E402
import standin  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "standin-records.json"


def fixture():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def unhexed(rec):
    out = dict(rec)
    for k in ("bytes", "chunks", "data"):
        if k in out:
            out[k] = bytes.fromhex(out[k])
    return out


def rust_records(lines):
    """Run firmware/link/examples/record.rs over records given as bytes, one line of hex each."""
    cargo = shutil.which("cargo")
    assert cargo, "cargo is not on PATH: this test compares the Rust records and cannot run without it"
    proc = subprocess.run(
        [cargo, "run", "--quiet", "--locked", "-p", "xmultitap-link", "--example", "record"],
        input="".join(b.hex() + "\n" for b in lines), capture_output=True, text=True, cwd=ROOT, timeout=900,
    )
    assert proc.returncode == 0, proc.stderr
    return [json.loads(line) for line in proc.stdout.splitlines()]


def random_record(rng):
    kind = rng.choice(list(standin.KINDS))
    t = rng.choice([0, 1, 2**64 - 1, rng.randrange(2**64), rng.randrange(2**32)])
    if kind == "frame":
        return {"kind": kind, "tick_cycle": t, "bytes": rng.randbytes(rng.randint(1, 41))}
    if kind == "bad_frame":
        why = rng.choice(list(standin.WHY))
        fields = {name: rng.randrange(256 if name in ("byte_2", "n_ch", "byte") else 65536)
                  for name in standin.WHY_FIELDS[why]}
        return {"kind": kind, "tick_cycle": t, "why": why, **fields}
    if kind == "edge":
        return {"kind": kind, "line": rng.randrange(2), "lit": rng.random() < 0.5, "cycle": t}
    if kind == "lost":
        return {"kind": kind, **{k: rng.randrange(2**32) for k in ("records", "underruns", "overflows")}}
    if kind in ("samples", "capture"):
        channels, words = rng.randrange(2**16), rng.randrange(4)
        if kind == "capture":
            return {"kind": kind, "channels": 0, "words": 4} if rng.random() < 0.2 else \
                {"kind": kind, "channels": channels, "words": words}
        count = rng.randint(1, standin.frames_per_record(channels, words))
        return {"kind": kind, "tick_cycle": t, "seq": rng.randrange(256), "channels": channels, "words": words,
                "count": count, "data": rng.randbytes(count * standin.bytes_per_frame(channels, words))}
    chunks = bytes(0x20 | rng.randrange(32) for _ in range(rng.randint(1, 16)))
    return {"kind": kind, "tick_cycle": t, "chunks": chunks} if kind == "command" else {"kind": kind, "chunks": chunks}


# --- the format ----------------------------------------------------------------------------------


def test_tool_reproduces_the_fixture():
    assert FIXTURE.read_text(encoding="utf-8") == standin.fixture_json(), "run tools/standin.py fixture --write"
    doc = fixture()
    assert (doc["record_sync"], doc["record_max"], doc["chunks_max"]) == (0x5A, 260, 16)


def test_record_round_trips():
    """Every golden case in Python and in Rust: each good record's bytes written and read back by
    both, each bad one refused by both for the same reason; then 2000 random records the Python
    writes, which the Rust reads to the same fields and writes to the same bytes."""
    cases = fixture()["cases"]
    goods = [c for c in cases if "record" in c]
    assert len(goods) >= 12 and len(cases) > len(goods)
    kinds = {c["record"]["kind"] for c in goods}
    assert kinds == set(standin.KINDS)
    assert {c["record"]["why"] for c in goods if c["record"]["kind"] == "bad_frame"} == set(standin.WHY)
    assert {c["error"] for c in cases if "error" in c} == {
        "no_sync", "bad_crc", "unknown_kind", "bad_length", "bad_value", "short"}
    for c in cases:
        data = bytes.fromhex(c["hex"])
        if "record" in c:
            rec = unhexed(c["record"])
            assert standin.encode_record(rec) == data, c["name"]
            assert standin.decode_record(data) == (rec, len(data)), c["name"]
        else:
            with pytest.raises(standin.RecordError) as e:
                standin.decode_record(data)
            assert e.value.reason == c["error"], c["name"]
    rng = random.Random(0x5EC0)
    records = [random_record(rng) for _ in range(2000)]
    encoded = [standin.encode_record(r) for r in records]
    lines = [bytes.fromhex(c["hex"]) for c in cases] + encoded
    rust = rust_records(lines)
    assert len(rust) == len(lines)
    for c, got in zip(cases, rust):
        if "record" in c:
            assert got == {"record": c["record"], "used": len(c["hex"]) // 2, "hex": c["hex"]}, c["name"]
        else:
            assert got == {"error": c["error"]}, c["name"]
    for r, data, got in zip(records, encoded, rust[len(cases):]):
        assert got == {"record": standin._hexed(r), "used": len(data), "hex": data.hex()}, r


def test_every_one_bit_error_is_caught():
    for c in (c for c in fixture()["cases"] if "record" in c):
        data = bytes.fromhex(c["hex"])
        for i in range(len(data)):
            for bit in range(8):
                bad = bytearray(data)
                bad[i] ^= 1 << bit
                try:
                    _, n = standin.decode_record(bytes(bad))
                except standin.RecordError:
                    continue
                assert n != len(data), f"{c['name']}: byte {i} bit {bit}"


def test_the_encoder_refuses_what_the_stand_in_could_not_read():
    for rec in [
        {"kind": "frame", "tick_cycle": 0, "bytes": b""},
        {"kind": "frame", "tick_cycle": 0, "bytes": b"\xa5" * 42},
        {"kind": "frame", "tick_cycle": 2**64, "bytes": b"\xa5"},
        {"kind": "edge", "line": 2, "lit": True, "cycle": 0},
        {"kind": "edge", "line": 0, "lit": 1, "cycle": 0},
        {"kind": "command", "tick_cycle": 0, "chunks": b"\x21\x01"},
        {"kind": "send", "chunks": b""},
        {"kind": "send", "chunks": b"\x21" * 17},
        {"kind": "bad_frame", "tick_cycle": 0, "why": "bad_nch", "n_ch": 256},
        {"kind": "lost", "records": -1, "underruns": 0, "overflows": 0},
        {"kind": "start", "tick_cycle": 0},
        {"kind": "capture", "channels": 1, "words": 4},
        {"kind": "capture", "channels": 0, "words": 8},
        {"kind": "samples", "tick_cycle": 0, "seq": 0, "channels": 3, "words": 0, "count": 2, "data": bytes(6)},
        {"kind": "samples", "tick_cycle": 0, "seq": 0, "channels": 3, "words": 0, "count": 61, "data": bytes(244)},
        {"kind": "samples", "tick_cycle": 0, "seq": 0, "channels": 0, "words": 4, "count": 1, "data": b""},
        {"kind": "samples", "tick_cycle": 0, "seq": 256, "channels": 0, "words": 0, "count": 1, "data": b""},
    ]:
        with pytest.raises(ValueError):
            standin.encode_record(rec)


def test_the_reader_finds_every_record_in_a_stream():
    goods = [c for c in fixture()["cases"] if "record" in c]
    first = bytes.fromhex(goods[0]["hex"])
    corrupt = first[:-1] + bytes([first[-1] ^ 0x40])
    stream = b"\x00\x5a\x07\xff\x13" + b"".join(bytes.fromhex(c["hex"]) for c in goods) + corrupt + first
    reader = standin.RecordReader()
    got = []
    for k in range(0, len(stream), 7):  # in pieces, as a port gives them
        got += reader.feed(stream[k:k + 7])
    assert got == [unhexed(c["record"]) for c in goods] + [unhexed(goods[0]["record"])]
    assert reader.failed >= 2 and not reader.buf


# --- the PC's side -------------------------------------------------------------------------------


class FakePort:
    """A port: `read` gives what the stand-in sent, in the pieces given, then nothing; `write`
    keeps what the PC sent. Each read moves the clock on."""

    def __init__(self, pieces, clock):
        self.pieces = list(pieces)
        self.written = bytearray()
        self.clock = clock
        self.closed = False

    def read(self, n):
        self.clock.t += 0.01
        if not self.pieces:
            return b""
        piece = self.pieces.pop(0)
        assert len(piece) <= n
        return piece

    def write(self, data):
        self.written += data
        return len(data)

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def session_bytes():
    frame = linkref.encode_frame(1, 2, [0] * 9, 0, version="1.2")
    recs = [
        {"kind": "frame", "tick_cycle": 2948, "bytes": frame},
        {"kind": "edge", "line": 0, "lit": True, "cycle": 3001},
        {"kind": "command", "tick_cycle": 5948, "chunks": linkref.encode_command({"op": "PING"}, version="1.2")},
        {"kind": "bad_frame", "tick_cycle": 5948, "why": "bad_crc", "got": 1, "want": 2},
        {"kind": "lost", "records": 4, "underruns": 0, "overflows": 1},
        {"kind": "edge", "line": 1, "lit": False, "cycle": 9000},
        {"kind": "frame", "tick_cycle": 8948, "bytes": frame},
    ]
    return recs, b"".join(standin.encode_record(r) for r in recs)


def test_standin_gives_frames_and_edges_apart():
    recs, data = session_bytes()
    clock = Clock()
    port = FakePort([data[k:k + 11] for k in range(0, len(data), 11)], clock)
    s = standin.Standin(port, clock=clock)
    edges = s.edges(timeout=0.5)
    assert next(edges) == recs[1]
    frames = list(s.frames(timeout=0.5))
    assert frames == [recs[0], recs[3], recs[6]]
    assert list(edges) == [recs[5]]
    assert s.commands == [recs[2]]
    assert s.lost == {"records": 4, "underruns": 0, "overflows": 1}


def test_send_writes_a_send_record():
    clock = Clock()
    port = FakePort([], clock)
    s = standin.Standin(port, clock=clock)
    chunks = s.send({"op": "PD_THRESH", "pd1": 819, "pd2": 2048})
    assert chunks == linkref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 2048}, version="1.2")
    assert standin.decode_record(bytes(port.written)) == ({"kind": "send", "chunks": chunks}, len(port.written))
    s.send(b"\x22\x22")  # PING, by its chunks
    with pytest.raises(ValueError):
        s.send(b"\x02")  # no flag: not a command chunk
    with pytest.raises(ValueError):
        s.send({"op": "PD_THRESH", "pd1": 4096, "pd2": 0})
    s.close()
    assert port.closed


def test_the_noise_tests_command_from_the_shell(monkeypatch, capsys):
    port = FakePort([], Clock())
    monkeypatch.setattr(standin, "open_standin", lambda _: standin.Standin(port, clock=Clock()))
    assert standin.main(["send", "port", "SLOW_BUS", "3", "90"]) == 0
    assert "243a3a38" in capsys.readouterr().out
    assert standin.decode_record(bytes(port.written))[0] == {"kind": "send", "chunks": bytes.fromhex("243a3a38")}
    with pytest.raises(ValueError):
        standin.main(["send", "port", "SLOW_BUS", "0", "90"])


def test_a_recording_reads_back_and_says_when_it_is_not_whole(tmp_path):
    recs, data = session_bytes()
    clock = Clock()
    s = standin.Standin(FakePort([data[:50], data[50:]], clock), clock=clock)
    path = tmp_path / "bench.rec"
    assert s.record(path, 0.05) == len(data)
    rec = standin.read_recording(path)
    assert rec.frames == [recs[0], recs[3], recs[6]]
    assert rec.edges == [recs[1], recs[5]]
    assert rec.commands == [recs[2]]
    assert rec.lost == {"records": 4, "underruns": 0, "overflows": 1}
    assert not rec.complete  # four records the USB did not take, and a PIO word lost
    clean = b"".join(standin.encode_record(r) for r in recs if r["kind"] != "lost")
    path.write_bytes(clean)
    assert standin.read_recording(path).complete
    path.write_bytes(clean[:-3])  # cut off
    cut = standin.read_recording(path)
    assert cut.incomplete and not cut.complete
    path.write_bytes(clean[:20] + bytes([clean[20] ^ 1]) + clean[21:])  # one bit wrong
    bad = standin.read_recording(path)
    assert bad.failed and not bad.complete and len(bad.frames) == 2


def test_the_command_line_summary_and_fixture_check(tmp_path, capsys):
    recs, data = session_bytes()
    path = tmp_path / "bench.rec"
    path.write_bytes(data)
    assert standin.main(["summary", str(path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"frames": 2, "sampled_frames": 0, "bad_frames": 1, "edges": 2, "commands": 1,
                   "lost": {"records": 4, "underruns": 0, "overflows": 1},
                   "failed": 0, "skipped": 0, "incomplete": 0, "complete": False}
    assert standin.main(["fixture", "--check"]) == 0
