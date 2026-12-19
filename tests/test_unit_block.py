"""The unit block's writer, tools/unit_block.py (the plan's Call 9, preflight F8), against the
fixture the Rust also reads (tests/fixtures/unit-block.json; firmware/core/tests/unit.rs), against
the layout assembled here by hand, and as the command the bring-up tasks run."""

import binascii
import json
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "unit-block.json"
sys.path.insert(0, str(ROOT / "tools"))

import unit_block  # noqa: E402


def fixture_cases():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]


def test_tool_reproduces_the_fixture():
    cases = fixture_cases()
    names = {c["name"] for c in cases}
    assert len(names) == len(cases) >= 5
    for c in cases:
        fields = {k: c[k] for k in ("unit_id", "shook", "tick_to_sample_ns")}
        data = bytes.fromhex(c["hex"])
        assert unit_block.to_bytes(c["unit_id"], tuple(c["shook"]), c["tick_to_sample_ns"]) == data, c["name"]
        assert unit_block.from_bytes(data) == fields, c["name"]
    # Uncalibrated, calibrated, both window edges, a negative raw code, the highest ID.
    shooks = [tuple(c["shook"]) for c in cases]
    assert (819, 26214) in shooks and (830, 26180) in shooks
    assert (819 - 1638, 26214 + 1638) in shooks and (819 + 1638, 26214 - 1638) in shooks
    assert 0xFFFF_FFFE in {c["unit_id"] for c in cases}


def test_the_layout_by_hand():
    # Unit 7, Shook raw 830 at 0.125 V and 26180 at 4.000 V, delay 240 ns, from the layout in
    # Call 9's docstring, without the tool's struct format.
    body = (
        b"XHUB"
        + bytes([1, 0])
        + (7).to_bytes(4, "little")
        + (830).to_bytes(2, "little", signed=True)
        + (26180).to_bytes(2, "little", signed=True)
        + (240).to_bytes(2, "little")
        + bytes(14)
    )
    assert len(body) == 30
    data = body + binascii.crc_hqx(body, 0xFFFF).to_bytes(2, "little")
    assert unit_block.to_bytes(7, (830, 26180), 240) == data
    assert data.hex() == next(c["hex"] for c in fixture_cases() if c["name"] == "unit_7_calibrated")
    assert unit_block.crc16(b"123456789") == 0x29B1  # the link's CRC, IBM-3740


def test_round_trip_and_every_flipped_byte():
    rng = random.Random(0x0B10C)
    for _ in range(200):
        uid = rng.randrange(0, 0xFFFF_FFFF)
        shook = (819 + rng.randint(-1638, 1638), 26214 + rng.randint(-1638, 1638))
        delay = rng.randrange(0, 0x10000)
        data = unit_block.to_bytes(uid, shook, delay)
        assert len(data) == 32
        assert unit_block.from_bytes(data) == {"unit_id": uid, "shook": list(shook), "tick_to_sample_ns": delay}
        i, flip = rng.randrange(32), rng.randrange(1, 256)
        bad = bytearray(data)
        bad[i] ^= flip
        assert unit_block.from_bytes(bad) is None, (i, flip)
    data = unit_block.to_bytes(7, (830, 26180), 240)
    for i in range(32):
        for flip in (0x01, 0x80, 0xFF):
            bad = bytearray(data)
            bad[i] ^= flip
            assert unit_block.from_bytes(bad) is None, (i, flip)
    assert unit_block.from_bytes(b"\xff" * 32) is None  # erased flash
    assert unit_block.from_bytes(bytes(32)) is None
    assert unit_block.from_bytes(data[:31]) is None


def reseal(body):
    return body + binascii.crc_hqx(body, 0xFFFF).to_bytes(2, "little")


def test_reader_refuses_a_sealed_block_that_makes_no_sense():
    body = unit_block.to_bytes(7, (830, 26180), 240)[:30]
    assert unit_block.from_bytes(reseal(body)) is not None
    for what, change in [
        ("magic", lambda b: b.__setitem__(0, ord("Y"))),
        ("version", lambda b: b.__setitem__(4, 2)),
        ("byte 5", lambda b: b.__setitem__(5, 1)),
        ("reserved", lambda b: b.__setitem__(29, 0x80)),
        ("unit ID 0xFFFFFFFF", lambda b: b.__setitem__(slice(6, 10), b"\xff" * 4)),
        ("points swapped", lambda b: b.__setitem__(slice(10, 14), bytes(b[12:14]) + bytes(b[10:12]))),
        ("point outside", lambda b: b.__setitem__(slice(10, 12), (819 + 1639).to_bytes(2, "little"))),
    ]:
        b = bytearray(body)
        change(b)
        assert unit_block.from_bytes(reseal(bytes(b))) is None, what


@pytest.mark.parametrize(
    "uid, shook, delay",
    [
        (0xFFFF_FFFF, (819, 26214), 0),  # "no valid unit block"
        (-1, (819, 26214), 0),
        (1 << 32, (819, 26214), 0),
        (1, (819 - 1639, 26214), 0),
        (1, (819, 26214 + 1639), 0),
        (1, (26214, 819), 0),  # swapped
        (1, (819, 26214), 0x10000),
        (1, (819, 26214), -1),
    ],
)
def test_writer_refuses_a_block_the_firmware_would_refuse(uid, shook, delay):
    with pytest.raises(ValueError):
        unit_block.to_bytes(uid, shook, delay)


def test_the_command_writes_updates_and_reads(tmp_path, capsys):
    path = tmp_path / "unit-3.bin"
    assert unit_block.main(["write", "--unit-id", "3", "--out", str(path)]) == 0
    assert unit_block.from_bytes(path.read_bytes()) == {"unit_id": 3, "shook": [819, 26214], "tick_to_sample_ns": 0xFFFF}
    # Task 20 adds the Shook points, Task 22 the delay; each keeps what was there.
    assert unit_block.main(["write", "--base", str(path), "--shook", "830", "26180", "--out", str(path)]) == 0
    assert unit_block.main(["write", "--base", str(path), "--delay-ns", "240", "--out", str(path)]) == 0
    assert unit_block.from_bytes(path.read_bytes()) == {"unit_id": 3, "shook": [830, 26180], "tick_to_sample_ns": 240}
    capsys.readouterr()
    assert unit_block.main(["read", str(path)]) == 0
    out = capsys.readouterr().out
    assert "unit ID 3" in out and "830" in out and "240 ns" in out
    erased = tmp_path / "erased.bin"
    erased.write_bytes(b"\xff" * 32)
    assert unit_block.main(["read", str(erased)]) == 1
    assert "no valid unit block" in capsys.readouterr().out
    # A mistake is refused, and nothing is written.
    bad = tmp_path / "bad.bin"
    with pytest.raises(SystemExit):
        unit_block.main(["write", "--unit-id", "3", "--shook", "26180", "830", "--out", str(bad)])
    with pytest.raises(SystemExit):
        unit_block.main(["write", "--out", str(bad)])
    with pytest.raises(SystemExit):
        unit_block.main(["write", "--base", str(erased), "--unit-id", "3", "--out", str(bad)])
    assert not bad.exists()
