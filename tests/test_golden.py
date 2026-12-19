"""The link's golden files (golden/link-v1.1/) and the Python reference that makes them.

`tools/linkref.py` is written from the design's §8 and the plan's Calls alone, never from the Rust;
`tools/make_golden.py` writes `cases.json` from it. The Rust side reproduces every case in
`firmware/link/tests/frame.rs`. Here: the reference reproduces every case, rerunning the maker
changes no byte, and the reference agrees with facts written down outside it (the plan's frame of
Task 1, its pinned command encodings, §8.7's two-bit example, Call 6's slow word, Python's own
CRC).
"""

import binascii
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "golden" / "link-v1.1" / "cases.json"
sys.path.insert(0, str(ROOT / "tools"))

import linkref  # noqa: E402
import make_golden  # noqa: E402

# The plan's Task 1 frame, written out there by hand: counter 5, frame_lo 3, CRC 0x9FA9.
TASK_1_FRAME = bytes.fromhex("a5170800000100ffffff7f6786008064009cff0001a99f")


def golden_cases():
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def slow_words(data):
    """A `slow` case's bytes as its 64 words, each little-endian."""
    assert len(data) == 128
    return [int.from_bytes(data[2 * k : 2 * k + 2], "little") for k in range(64)]


def check_case(case):
    """Assert the reference reproduces one golden case: encode gives the hex, decode the expect."""
    data = bytes.fromhex(case["hex"])
    expect = case["expect"]
    kind = case["kind"]
    if kind == "crc":
        assert linkref.crc16(data) == expect["crc"]
    elif kind == "tick":
        assert len(data) == 1
        assert linkref.decode_tick(data[0]) == expect
        assert linkref.encode_tick(expect["frame_lo"], expect["chunk"]) == data[0]
    elif kind == "frame":
        assert linkref.decode_frame(data) == expect
        if expect["ok"]:
            assert linkref.encode_frame(expect["counter"], expect["frame_lo"], expect["channels"], expect["slow"]) == data
    elif kind == "stream":
        assert linkref.receive(data) == expect
    elif kind == "command":
        assert linkref.judge_command(data) == expect
        # With idle chunks around it, from power-up, the run gives this one verdict.
        assert linkref.read_commands(b"\x00" + data + b"\x00") == [expect]
        if expect["verdict"] == "accepted":
            assert linkref.encode_command(expect) == data
    elif kind == "command_stream":
        assert linkref.read_commands(data) == expect["verdicts"]
    elif kind == "slow":
        # The 64 sub-slots, each little-endian: the state gives them, and reading them gives it back.
        words = slow_words(data)
        state = linkref.slow_state_from_expect(expect)
        assert [linkref.slow_word(state, sub) for sub in range(64)] == words
        assert linkref.slow_state_expect(linkref.read_slow(words)) == expect
    else:
        raise AssertionError(f"unknown kind {kind!r}")


def test_reference_reproduces_every_golden_case():
    cases = golden_cases()
    assert cases, "no golden cases"
    names = [c["name"] for c in cases]
    assert len(names) == len(set(names)), "golden case names must be unique"
    for case in cases:
        assert set(case) == {"name", "kind", "hex", "expect"}, case["name"]
        try:
            check_case(case)
        except AssertionError as e:
            raise AssertionError(f"golden case {case['name']!r}: {e}") from e


def test_golden_files_are_current():
    """Rerunning make_golden.py changes no byte of cases.json."""
    assert make_golden.render() == GOLDEN.read_text(encoding="utf-8")
    # And the script itself, run as the README says, writes the same bytes and reports no change.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "make_golden.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_golden_holds_the_cases_the_plan_names():
    cases = {c["name"]: c for c in golden_cases()}
    kinds = {c["kind"] for c in cases.values()}
    assert kinds == {"crc", "tick", "frame", "stream", "command", "command_stream", "slow"}

    task1 = cases["frame_task_1"]
    assert bytes.fromhex(task1["hex"]) == TASK_1_FRAME
    assert task1["expect"] == {
        "ok": True,
        "counter": 5,
        "frame_lo": 3,
        "n_ch": 8,
        "channels": [0, 1, -1, 32767, -31129, -32768, 100, -100],
        "not_measured": [5],
        "slow": 0x0100,
    }
    assert cases["frame_all_not_measured"]["expect"]["not_measured"] == list(range(8))
    assert len(bytes.fromhex(cases["frame_n_ch_16"]["hex"])) == 39
    assert cases["frame_n_ch_16"]["expect"]["ok"]
    assert cases["frame_n_ch_7"]["expect"] == {"ok": False, "error": "bad_nch", "n_ch": 7}
    assert cases["frame_n_ch_17"]["expect"] == {"ok": False, "error": "bad_nch", "n_ch": 17}
    assert cases["frame_crc_bit_flipped"]["expect"]["error"] == "bad_crc"
    assert b"\xa5" in bytes.fromhex(cases["frame_payload_holds_a5"]["hex"])[1:]

    stream = cases["stream_idle_two_frames_cut_frame_good"]
    assert [r["ok"] for r in stream["expect"]["results"]] == [True, True, False, True]
    stray = cases["stream_stray_sync_before_frame"]["expect"]["results"]
    assert [r["ok"] for r in stray] == [False, True]
    # The receiver's one count, resync_candidates, is every failed sync candidate (wl-sync,
    # 2026-12-19): the cut frame holding a false sync gives two.
    counts = {n: c["expect"]["resync_candidates"] for n, c in cases.items() if c["kind"] == "stream"}
    assert counts == {
        "stream_idle_two_frames_cut_frame_good": 1,
        "stream_payload_holds_a5": 0,
        "stream_cut_frame_holding_a5_then_good": 2,
        "stream_n_ch_17_then_good": 1,
        "stream_stray_sync_before_frame": 1,
        "stream_n_ch_8_16_8": 0,
        "stream_ends_mid_frame": 0,
    }
    for c in cases.values():
        if c["kind"] == "stream":
            assert set(c["expect"]) == {"results", "resync_candidates"}, c["name"]
    one = cases["stream_payload_holds_a5"]["expect"]["results"]
    assert len(one) == 1 and one[0]["ok"]

    # The plan's four pinned encodings, §8.7's PD_THRESH(819, 2048), and its two-bit error that
    # passes the check (preflight F3): the board's read-back is what catches that one.
    pinned = {
        "command_pd_thresh_4095_4095": ("212f3f3f3f3f2c", 4095, 4095),
        "command_pd_thresh_819_819": ("2123262c393322", 819, 819),
        "command_pd_thresh_64_0": ("21202820202029", 64, 0),
        "command_pd_thresh_819_2048": ("2123262e202038", 819, 2048),
        "command_pd_thresh_819_2048_two_bits_flipped_passes": ("2122262e212038", 563, 2080),
    }
    for name, (hexs, pd1, pd2) in pinned.items():
        assert cases[name]["hex"] == hexs, name
        e = cases[name]["expect"]
        assert (e["verdict"], e["op"], e["pd1"], e["pd2"]) == ("accepted", "PD_THRESH", pd1, pd2), name
    assert cases["command_ping"]["hex"] == "2222"
    assert cases["command_ping"]["expect"]["op"] == "PING"
    whys = {c["expect"].get("why") for c in cases.values() if c["kind"] == "command"}
    assert whys == {None, "unknown_opcode", "bad_length", "bad_check"}

    # The slow word: a distinct value in every field, every field at zero and at the top of its
    # width, the defaults before any unit block or command, and threshold 819 sent by command,
    # which differs from the default only in bit 15 (§8.7).
    slow = {n: c for n, c in cases.items() if c["kind"] == "slow"}
    assert set(slow) == {
        "slow_distinct_fields",
        "slow_all_zero",
        "slow_every_field_full",
        "slow_defaults_no_unit_block",
        "slow_threshold_819_set_by_command",
        "slow_after_a_rejection",
    }
    w = {n: slow_words(bytes.fromhex(c["hex"])) for n, c in slow.items()}
    assert w["slow_all_zero"] == [0x0100] + [0] * 63
    full = [0xFFFF] * 24 + [0] * 40
    full[0], full[8], full[11], full[12], full[15], full[16], full[17], full[18] = (
        0x01FF, 0x01FF, 0x8FFF, 0x8FFF, 0x00FF, 0x000F, 0, 0)
    assert w["slow_every_field_full"] == full
    assert w["slow_defaults_no_unit_block"][2:5] == [0xFFFF, 0xFFFF, 0xFFFF]
    assert w["slow_defaults_no_unit_block"][11:14] == [0x8333, 0x8333, 0x0000]
    assert w["slow_threshold_819_set_by_command"][11:13] == [0x0333, 0x0333]

    # Every tick byte for frame_lo 0-3 with chunks 0x00, 0x1F and 0x20-0x3F, at least.
    ticks = {bytes.fromhex(c["hex"])[0] for c in cases.values() if c["kind"] == "tick"}
    for frame_lo in range(4):
        for chunk in [0x00, 0x1F, *range(0x20, 0x40)]:
            assert frame_lo << 6 | chunk in ticks


def test_reference_crc_is_ibm_3740():
    assert linkref.crc16(b"123456789") == 0x29B1
    assert linkref.crc16(b"") == 0xFFFF
    rng = random.Random(0x60D)
    for _ in range(500):
        data = rng.randbytes(rng.randint(0, 64))
        assert linkref.crc16(data) == binascii.crc_hqx(data, 0xFFFF)


def test_reference_decodes_the_plans_task_1_frame():
    got = linkref.decode_frame(TASK_1_FRAME)
    assert got["ok"] and got["counter"] == 5 and got["frame_lo"] == 3 and got["slow"] == 0x0100
    assert got["channels"] == [0, 1, -1, 32767, -31129, -32768, 100, -100]
    assert linkref.encode_frame(5, 3, got["channels"], 0x0100) == TASK_1_FRAME


@pytest.mark.parametrize("n_ch", range(0, 40))
def test_reference_frame_is_7_plus_2_n_ch_bytes_and_8_to_16_are_good(n_ch):
    frame = linkref.encode_frame(1, 2, [7] * n_ch, 0x1234)
    assert len(frame) == 7 + 2 * n_ch
    got = linkref.decode_frame(frame)
    if 8 <= n_ch <= 16:
        assert got["ok"] and got["n_ch"] == n_ch
    else:
        assert got == {"ok": False, "error": "bad_nch", "n_ch": n_ch}


def test_reference_receiver_resyncs_after_garbage():
    """1000 random bytes, then a golden stream: the stream's results come out whole, in order."""
    cases = {c["name"]: c for c in golden_cases()}
    stream = cases["stream_idle_two_frames_cut_frame_good"]
    tail = bytes.fromhex(stream["hex"])
    want = stream["expect"]["results"]
    for seed in range(200):
        garbage = random.Random(seed).randbytes(1000)
        got = linkref.receive(garbage + tail)["results"]
        assert got[len(got) - len(want):] == want, seed
        frames = [r for r in got if r["ok"]]
        assert frames == [r for r in want if r["ok"]], seed


def test_reference_command_encodings_are_the_plans():
    """The plan's Task 3 pins these four; §8.7 gives the PD_THRESH(819, 2048) chunks."""
    pinned = {
        "21 2f 3f 3f 3f 3f 2c": {"op": "PD_THRESH", "pd1": 4095, "pd2": 4095},
        "21 23 26 2c 39 33 22": {"op": "PD_THRESH", "pd1": 819, "pd2": 819},
        "21 20 28 20 20 20 29": {"op": "PD_THRESH", "pd1": 64, "pd2": 0},
        "22 22": {"op": "PING"},
        "21 23 26 2e 20 20 38": {"op": "PD_THRESH", "pd1": 819, "pd2": 2048},
    }
    for hexs, cmd in pinned.items():
        assert linkref.encode_command(cmd) == bytes.fromhex(hexs), cmd
    # Every chunk of a command is flagged (bit 5 set), so none can look idle.
    for pd1 in range(4096):
        chunks = linkref.encode_command({"op": "PD_THRESH", "pd1": pd1, "pd2": 4095 - pd1})
        assert len(chunks) == 7 and all(c & 0x20 for c in chunks)
        assert (sum(c & 0x1F for c in chunks[:-1]) - (chunks[-1] & 0x1F)) % 32 == 0


def test_reference_slow_word_is_call_6():
    """A state with a distinct value in every field, and the words Call 6 gives for it."""
    s = linkref.SlowState(
        fw=(2, 3, 4),
        unit_id=0x89AB_CDEF,
        tick_to_sample_ns=0x0123,
        fir_delay_100ns=0x0045,
        bay_mv=(7400, 7210),
        power_bits=0x1A5,
        charge_pct=(81, 0xFF),
        temp_decic=-125,
        thresholds=((819, True), (2048, False)),
        ack={"opcode": 1, "check": 24, "result": 0, "accepted": 9},
        amb_exponent=0xB,
        amb_mantissa=0xC_D0E1,
        amb_conv=0x7,
        nm_flags=0x21,
        clip_flags=0x80,
        reasons=(1, 0, 6, 2, 0, 3, 4, 5),
        lost_ticks=17,
        rejected=200,
        phantom_100ua=(48, 300),
    )
    want = {
        0: 0x0102,
        1: 0x0304,
        2: 0xCDEF,
        3: 0x89AB,
        4: 0x0123,
        5: 0x0045,
        6: 7400,
        7: 7210,
        8: 0x01A5,
        9: 0xFF51,
        10: 0xFF83,
        11: 0x8333,
        12: 0x0800,
        13: (1 << 11) | (24 << 6) | (0 << 4) | 9,
        14: 0xD0E1,
        15: 0x00BC,
        16: 0x0007,
        19: 0x8021,
        20: 0x2601,
        21: 0x5430,
        22: (200 << 8) | 17,
        23: (255 << 8) | 48,
    }
    for sub in range(64):
        assert linkref.slow_word(s, sub) == want.get(sub, 0x0000), sub


def test_reference_no_single_bit_error_applies_a_different_threshold():
    """PD_THRESH(819, 2048) amid idle chunks, each bit of each chunk flipped in turn: no verdict
    accepts a PD_THRESH with other values. (Two bits can: §8.7's example, a golden case.)"""
    good = bytes(3) + linkref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 2048}) + bytes(3)
    assert len(good) == 13
    for k in range(13):
        for bit in range(6):
            chunks = bytearray(good)
            chunks[k] ^= 1 << bit
            for v in linkref.read_commands(bytes(chunks)):
                if v["verdict"] == "accepted" and v["op"] == "PD_THRESH":
                    assert (v["pd1"], v["pd2"]) == (819, 2048), (k, bit, v)


def test_reference_agrees():
    """The reference gives the same 64 words for every golden slow-word state."""
    slow = [c for c in golden_cases() if c["kind"] == "slow"]
    assert len(slow) == 6
    for c in slow:
        state = linkref.slow_state_from_expect(c["expect"])
        got = b"".join(linkref.slow_word(state, sub).to_bytes(2, "little") for sub in range(64))
        assert got.hex() == c["hex"], c["name"]


def random_slow_state(rng):
    """A state whose every field fits its sub-slot's width (preflight F4d)."""
    bits = rng.getrandbits
    return linkref.SlowState(
        fw=(bits(8), bits(8), bits(8)),
        unit_id=bits(32),
        tick_to_sample_ns=bits(16),
        fir_delay_100ns=bits(16),
        bay_mv=(bits(16), bits(16)),
        power_bits=bits(9),
        charge_pct=(bits(8), bits(8)),
        temp_decic=bits(16) - 32768,
        thresholds=((bits(12), bool(bits(1))), (bits(12), bool(bits(1)))),
        ack={"opcode": bits(5), "check": bits(5), "result": bits(2), "accepted": bits(4)},
        amb_exponent=bits(4),
        amb_mantissa=bits(20),
        amb_conv=bits(4),
        nm_flags=bits(8),
        clip_flags=bits(8),
        reasons=tuple(bits(4) for _ in range(8)),
        lost_ticks=bits(8),
        rejected=bits(8),
        phantom_100ua=(bits(8), bits(8)),
    )


def test_reference_read_slow_inverts_slow_word():
    rng = random.Random(0x510D)
    for _ in range(1000):
        s = random_slow_state(rng)
        words = [linkref.slow_word(s, sub) for sub in range(64)]
        assert linkref.read_slow(words) == s
        assert linkref.slow_state_from_expect(linkref.slow_state_expect(s)) == s
