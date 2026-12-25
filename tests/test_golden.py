"""The link's golden files (golden/link-v1.1/, link-v1.2/, link-v1.3/) and the Python reference that makes them.

`tools/linkref.py` is written from the design's §8 and the plan's Calls alone, never from the Rust;
`tools/make_golden.py` writes each folder's `cases.json` from it. The Rust side reproduces every
v1.3 case in `firmware/link/tests/frame.rs` (the hub speaks v1.3 only). Here: the reference
reproduces every case of the three folders, rerunning the maker changes no byte of any, v1.1's and
v1.2's files are the ones frozen, and the reference agrees with facts written down outside it (the
plan's frame of Task 1, its pinned command encodings, §8.5's LEVER_THRESH encodings, §8.7's
two-bit example, Call 6's slow word, Python's own CRC).
"""

import binascii
import hashlib
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = {
    "1.1": ROOT / "golden" / "link-v1.1" / "cases.json",
    "1.2": ROOT / "golden" / "link-v1.2" / "cases.json",
    "1.3": ROOT / "golden" / "link-v1.3" / "cases.json",
}
sys.path.insert(0, str(ROOT / "tools"))

import linkref  # noqa: E402
import make_golden  # noqa: E402

# The plan's Task 1 frame, written out there by hand: counter 5, frame_lo 3, CRC 0x9FA9.
TASK_1_FRAME = bytes.fromhex("a5170800000100ffffff7f6786008064009cff0001a99f")

# golden/link-v1.1/cases.json as it was when Task 5b began (commit 7b82e2e): final for v1.1 and
# frozen. A change to any byte of it fails here, whatever the maker says.
V1_1_SHA256 = "1c24432de21a0269cad956205a89680642b583836524c1122cb6b084e5aa4f40"

# golden/link-v1.2/cases.json as wl-sync's decoder matched it (394 of 394): frozen when v1.3 was made.
V1_2_SHA256 = "5e93fa66c91a6d30a29c7ace7d891d2462b3dc9091aeca064e6914365d947072"

V11 = "1.1"
V12 = "1.2"
V13 = "1.3"


def golden_cases(version):
    return json.loads(GOLDEN[version].read_text(encoding="utf-8"))


def slow_words(data):
    """A `slow` case's bytes as its 64 words, each little-endian."""
    assert len(data) == 128
    return [int.from_bytes(data[2 * k : 2 * k + 2], "little") for k in range(64)]


def check_case(case, version):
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
        assert linkref.decode_frame(data, version=version) == expect
        if expect["ok"]:
            extra = {} if version == V11 else {"digital": expect["digital"], "layout": expect["layout"]}
            assert linkref.encode_frame(expect["counter"], expect["frame_lo"], expect["channels"], expect["slow"],
                                        version=version, **extra) == data
    elif kind == "stream":
        assert linkref.receive(data, version=version) == expect
    elif kind == "command":
        assert linkref.judge_command(data, version=version) == expect
        # With idle chunks around it, from power-up, the run gives this one verdict.
        assert linkref.read_commands(b"\x00" + data + b"\x00", version=version) == [expect]
        if expect["verdict"] == "accepted":
            assert linkref.encode_command(expect, version=version) == data
    elif kind == "command_stream":
        assert linkref.read_commands(data, version=version) == expect["verdicts"]
    elif kind == "slow":
        # The 64 sub-slots, each little-endian: the state gives them, and reading them gives it back.
        words = slow_words(data)
        state = linkref.slow_state_from_expect(expect, version=version)
        assert [linkref.slow_word(state, sub, version=version) for sub in range(64)] == words
        assert linkref.slow_state_expect(linkref.read_slow(words, version=version), version=version) == expect
    elif kind == "version" and version == V13:
        frame = linkref.decode_frame(data, version=version)
        assert frame["ok"] and frame["counter"] == 0
        assert linkref.version_accepted(frame["slow"] >> 8) == expect
    elif kind == "debounce" and version != V11:
        raws = linkref.decode_booth_raws(data)
        assert b"".join(linkref.encode_booth_raw(*r) for r in raws) == data
        changes = [(c["frame"], c["threshold"], c["hysteresis"]) for c in expect["lever_thresh_at"]]
        words, lever_nm = linkref.debounce(expect["lockout_100us"], expect["threshold"], expect["hysteresis"], raws,
                                           changes)
        assert (words, lever_nm) == (expect["words"], expect["lever_nm"])
        assert len(words) == len(raws)
    else:
        raise AssertionError(f"unknown kind {kind!r} in format v{version}")


@pytest.mark.parametrize("version", [V11, V12, V13])
def test_reference_reproduces_every_golden_case(version):
    cases = golden_cases(version)
    assert cases, "no golden cases"
    names = [c["name"] for c in cases]
    assert len(names) == len(set(names)), "golden case names must be unique"
    for case in cases:
        assert set(case) == {"name", "kind", "hex", "expect"}, case["name"]
        try:
            check_case(case, version)
        except AssertionError as e:
            raise AssertionError(f"golden case {case['name']!r}: {e}") from e


@pytest.mark.parametrize("version", [V11, V12, V13])
def test_golden_files_are_current(version):
    """Rerunning make_golden.py changes no byte of any cases.json."""
    assert make_golden.render(version) == GOLDEN[version].read_text(encoding="utf-8")


def test_make_golden_check_covers_every_folder():
    # The script itself, run as the READMEs say, checks each file and reports no change.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "make_golden.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "golden/link-v1.1/cases.json is current" in proc.stdout
    assert "golden/link-v1.2/cases.json is current" in proc.stdout
    assert "golden/link-v1.3/cases.json is current" in proc.stdout


def test_v1_1_golden_is_frozen():
    """v1.1's set is final (Task 4): its bytes are the ones pinned at Task 5b's start."""
    assert hashlib.sha256(GOLDEN[V11].read_bytes()).hexdigest() == V1_1_SHA256
    assert len(golden_cases(V11)) == 314


def test_v1_2_golden_is_frozen():
    assert hashlib.sha256(GOLDEN[V12].read_bytes()).hexdigest() == V1_2_SHA256
    assert len(golden_cases(V12)) == 394


def test_golden_holds_the_cases_the_plan_names():
    cases = {c["name"]: c for c in golden_cases(V11)}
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
    # In v1.1, opcode 3 is unknown (LEVER_THRESH is v1.2's).
    assert cases["command_opcode_3"]["expect"]["why"] == "unknown_opcode"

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


def test_v1_2_golden_holds_the_cases_the_plan_names():
    cases = {c["name"]: c for c in golden_cases(V12)}
    kinds = {c["kind"] for c in cases.values()}
    assert kinds == {"crc", "tick", "frame", "stream", "command", "command_stream", "slow", "debounce"}
    e = {n: c["expect"] for n, c in cases.items()}
    size = {n: len(bytes.fromhex(c["hex"])) for n, c in cases.items()}

    # Frames: 9 + 2 n_ch bytes with both words, 7 + 2 n_ch with one.
    assert size["frame_9_channels"] == 27 and e["frame_9_channels"]["n_ch"] == 9
    assert size["frame_task_1_channels_n_ch_8"] == 25 and e["frame_task_1_channels_n_ch_8"]["ok"]
    assert e["frame_task_1_channels_n_ch_8"]["channels"] == [0, 1, -1, 32767, -31129, -32768, 100, -100]
    assert size["frame_n_ch_16"] == 41 and e["frame_n_ch_16"]["ok"]
    for name, code in [("frame_channel_8_at_0", 0), ("frame_channel_8_at_16384", 16384),
                       ("frame_channel_8_at_32767", 32767), ("frame_channel_8_at_minus_31129", -31129)]:
        assert e[name]["ok"] and e[name]["channels"][8] == code, name
    nm8 = e["frame_channel_8_not_measured"]
    # Task 1's channels hold channel 5 not measured too.
    assert nm8["not_measured"] == [5, 8] and nm8["digital"] == 0x0100 and nm8["inputs"][0] == "not_measured"
    assert e["frame_n_ch_7"] == {"ok": False, "error": "bad_nch", "n_ch": 7}
    assert e["frame_n_ch_17"] == {"ok": False, "error": "bad_nch", "n_ch": 17}
    assert e["frame_crc_bit_flipped"]["error"] == "bad_crc"
    for name, layout, slow, digital in [("frame_layout_10_slow_word_only", "slow_only", 0x1234, 0),
                                        ("frame_layout_11_digital_word_only", "digital_only", 0, 1)]:
        assert size[name] == 25, name
        assert (e[name]["layout"], e[name]["slow"], e[name]["digital"]) == (layout, slow, digital), name
        assert bytes.fromhex(cases[name]["hex"])[2] >> 6 == {"slow_only": 0b10, "digital_only": 0b11}[layout]
    assert e["frame_layout_10_slow_word_only"]["inputs"] is None
    for name in ("frame_layout_01_bad", "frame_byte_2_bit_5_set"):
        assert e[name]["error"] == "bad_layout", name
    defined = {
        "frame_lever_pressed": ["pressed", "released"],
        "frame_button_pressed": ["released", "pressed"],
        "frame_lever_not_measured": ["not_measured", "released"],
        "frame_button_not_measured": ["released", "not_measured"],
        "frame_both_pressed": ["pressed", "pressed"],
        "frame_both_not_measured": ["not_measured", "not_measured"],
        "frame_lever_state_bit_under_not_measured": ["not_measured", "released"],
    }
    for name, inputs in defined.items():
        assert e[name]["ok"] and e[name]["inputs"] == inputs and not e[name]["unknown"], name
    assert e["frame_lever_state_bit_under_not_measured"]["digital"] == 0x0101
    for bit in [2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15]:
        r = e[f"frame_reserved_bit_{bit}"]
        assert r["ok"] and r["digital"] == 1 << bit and r["unknown"], bit
        assert r["inputs"] == ["released", "released"], bit
    allr = e["frame_all_reserved_bits_lever_pressed"]
    assert allr["ok"] and allr["unknown"] and allr["digital"] == 0xFCFD and allr["inputs"] == ["pressed", "released"]

    # Streams.
    oks = {n: [r["ok"] for r in x["results"]] for n, x in e.items() if cases[n]["kind"] == "stream"}
    assert oks["stream_reserved_bits_interleaved"] == [True] * 6
    assert e["stream_reserved_bits_interleaved"]["unknown_inputs"] == 3
    assert e["stream_reserved_bits_interleaved"]["resync_candidates"] == 0
    assert oks["stream_reserved_bit_with_bad_crc"] == [True, False, True]
    assert e["stream_reserved_bit_with_bad_crc"]["unknown_inputs"] == 0
    assert True not in oks["stream_v1_1_frame_to_v1_2_receiver"]
    assert oks["stream_alternating_10_11"] == [True] * 6
    assert [r["layout"] for r in e["stream_alternating_10_11"]["results"]] == ["slow_only", "digital_only"] * 3
    false_sync = e["stream_false_sync_layout_01_then_good"]["results"]
    assert [r["ok"] for r in false_sync] == [False, True] and false_sync[0]["error"] == "bad_layout"
    for n in oks:
        assert set(e[n]) == {"results", "resync_candidates", "unknown_inputs"}, n

    # LEVER_THRESH, pinned by the design (§8.5, ARITH); opcode 3 judged by Call 5's order.
    pinned = {
        "command_lever_thresh_16384_1638": ("233020202133262d", 16384, 1638),
        "command_lever_thresh_32767_32767": ("233f3f3f3f3f3f3d", 32767, 32767),
        "command_lever_thresh_0_0": ("2320202020202023", 0, 0),
    }
    for name, (hexs, t, h) in pinned.items():
        assert cases[name]["hex"] == hexs, name
        assert (e[name]["verdict"], e[name]["op"], e[name]["threshold"], e[name]["hysteresis"], e[name]["opcode"]) == (
            "accepted", "LEVER_THRESH", t, h, 3), name
    assert e["command_lever_thresh_5_payload_chunks"]["why"] == "bad_length"
    assert e["command_lever_thresh_7_payload_chunks"]["why"] == "bad_length"
    assert e["command_lever_thresh_wrong_check"]["why"] == "bad_check"
    assert e["command_opcode_4"]["why"] == "unknown_opcode"
    assert cases["command_pd_thresh_819_2048_two_bits_flipped_passes"]["hex"] == "2122262e212038"

    # The slow word: version 0x12, the lockout in 17, the lever in 24-25, channels 8-15 in 26-28.
    w = {n: slow_words(bytes.fromhex(c["hex"])) for n, c in cases.items() if c["kind"] == "slow"}
    for name, words in w.items():
        assert words[0] >> 8 == 0x12, name
    assert w["slow_all_zero"] == [0x1200] + [0] * 63
    assert [w[n][17] for n in ("slow_lockout_50_the_default", "slow_lockout_1", "slow_lockout_1000")] == [50, 1, 1000]
    assert w["slow_lever_defaults"][24:26] == [0xC000, 0x0666]
    assert w["slow_lever_16384_1638_set_by_command"][24:26] == [0x4000, 0x0666]
    assert w["slow_channel_8_not_measured_absent"][26] == 0x0001
    assert w["slow_channel_8_clipped"][26] == 0x0100
    assert [w[f"slow_channel_8_not_measured_{r}"][27] for r in ("absent", "supply_fault", "adc_fault")] == [1, 2, 4]
    full = w["slow_every_field_full"]
    assert full[17] == 0xFFFF and full[24:29] == [0xFFFF, 0x7FFF, 0xFFFF, 0xFFFF, 0xFFFF] and full[18] == 0

    # The debounce cases: one word and one cause per frame, lockout 1 but for the default once.
    deb = {n: x for n, x in e.items() if cases[n]["kind"] == "debounce"}
    assert len(deb) >= 15
    for n, x in deb.items():
        assert set(x) == {"lockout_100us", "threshold", "hysteresis", "lever_thresh_at", "words", "lever_nm"}, n
        assert len(x["words"]) == len(x["lever_nm"]) == size[n] // 3, n
    assert sorted(x["lockout_100us"] for x in deb.values()).count(0) == 1
    assert {x["lockout_100us"] for x in deb.values()} == {0, 1}
    # Measured again, an input starts a lockout (§8.8): the button pressed at its re-measure (15)
    # and opened at once is released at 15 + N = 20, not 16.
    again = deb["debounce_button_measured_again_starts_a_lockout"]["words"]
    assert again[15:21] == [2, 2, 2, 2, 2, 0] and again[10:15] == [0x0200] * 5


def test_v1_3_golden_holds_a_case_for_the_version_rule_and_every_new_word():
    """What the rule agreed with wl-sync asks for (§8.8): v1.3 accepted, a major 2 and `0x01` refused,
    every new word measured and not measured."""
    cases = {c["name"]: c for c in golden_cases(V13)}
    assert {c["kind"] for c in cases.values()} == {
        "crc", "tick", "frame", "stream", "command", "command_stream", "slow", "debounce", "version"}
    e = {n: c["expect"] for n, c in cases.items()}
    assert e["version_1_3_accepted"] == {"major": 1, "minor": 3, "accepted": True}
    assert e["version_2_3_refused"] == {"major": 2, "minor": 3, "accepted": False}
    assert e["version_0x01_the_old_form_refused"] == {"major": 0, "minor": 1, "accepted": False}
    # A version case is a good frame in every other way: only the version refuses it.
    frame = bytes.fromhex(cases["version_2_3_refused"]["hex"])
    assert len(frame) == 27 and linkref.decode_frame(frame, version=V13)["slow"] == 0x2301

    # v1.2's bytes are v1.3's, but for the slow words: every case of the kinds v1.3 leaves alone.
    old = {c["name"]: c for c in golden_cases(V12)}
    for kind in ("crc", "tick", "frame", "stream", "debounce"):
        assert [c for c in cases.values() if c["kind"] == kind] == [c for c in old.values() if c["kind"] == kind]

    w = {n: slow_words(bytes.fromhex(c["hex"])) for n, c in cases.items() if c["kind"] == "slow"}
    for name, words in w.items():
        assert words[0] >> 8 == 0x13 and words[36:] == [0] * 28, name
        if name in old:  # v1.2's words are as they were; the version alone moves
            before = slow_words(bytes.fromhex(old[name]["hex"]))
            assert words[1:18] == before[1:18] and words[19:29] == before[19:29], name
    measured, none = w["slow_climate_measured"], w["slow_climate_none_since_start"]
    not_measured = {29: 0x8000, 30: 0x8000, 31: 0xFFFF, 32: 0x0011, 33: 0x001F, 34: 0x001F, 35: 0xFFFF}
    for sub, word in not_measured.items():
        assert none[sub] == word != measured[sub], sub
    assert (measured[18], w["slow_bus_not_known"][18]) == (0x0100, 0x8000)
    for sub in (33, 34):
        name = {33: "door", 34: "spare"}[sub]
        states = {w[f"slow_{name}_{s}"][sub] & 0xFF for s in ("closed", "open", "cut", "shorted", "not_known")}
        assert states == {1, 2, 3, 4, 5}
        assert {w[f"slow_{name}_not_measured_{r}"][sub] & 0xFF for r in ("absent", "fault", "stale", "bus_stopped")} == {
            0x1F, 0x2F, 0x3F, 0x7F}
    air = {r: w[f"slow_air_not_measured_{r}"] for r in ("absent", "fault", "stale", "bus_stopped", "implausible")}
    assert [x[32] for x in air.values()] == [0x11, 0x22, 0x33, 0x77, 0x88]
    assert all(x[29:31] == [0x8000, 0x8000] for x in air.values())

    # SLOW_BUS, opcode 4: worked out by hand in §8.5.
    assert cases["command_slow_bus_stopped_90_s"]["hex"] == "243a3a38"
    assert e["command_slow_bus_mode_0"]["why"] == "bad_check"
    assert e["command_opcode_5"]["why"] == "unknown_opcode"


def test_reference_version_rule_for_every_byte():
    for b in range(256):
        assert linkref.version_accepted(b)["accepted"] == (0x12 <= b <= 0x1F), hex(b)


def test_reference_slow_bus_round_trips_and_is_v1_3s():
    for mode in (1, 2, 3):
        for seconds in range(256):
            cmd = {"op": "SLOW_BUS", "mode": mode, "seconds": seconds}
            got = linkref.judge_command(linkref.encode_command(cmd, version=V13), version=V13)
            assert (got["verdict"], got["mode"], got["seconds"]) == ("accepted", mode, seconds)
    for bad in ((0, 5), (4, 5), (1, 256)):
        with pytest.raises(ValueError):
            linkref.encode_command({"op": "SLOW_BUS", "mode": bad[0], "seconds": bad[1]}, version=V13)
    with pytest.raises(ValueError):
        linkref.encode_command({"op": "SLOW_BUS", "mode": 3, "seconds": 5}, version=V12)
    assert linkref.judge_command(bytes.fromhex("243a3a38"), version=V12)["why"] == "unknown_opcode"


def test_reference_crc_is_ibm_3740():
    assert linkref.crc16(b"123456789") == 0x29B1
    assert linkref.crc16(b"") == 0xFFFF
    rng = random.Random(0x60D)
    for _ in range(500):
        data = rng.randbytes(rng.randint(0, 64))
        assert linkref.crc16(data) == binascii.crc_hqx(data, 0xFFFF)


def test_reference_decodes_the_plans_task_1_frame():
    got = linkref.decode_frame(TASK_1_FRAME, version=V11)
    assert got["ok"] and got["counter"] == 5 and got["frame_lo"] == 3 and got["slow"] == 0x0100
    assert got["channels"] == [0, 1, -1, 32767, -31129, -32768, 100, -100]
    assert linkref.encode_frame(5, 3, got["channels"], 0x0100, version=V11) == TASK_1_FRAME
    # The same frame read as v1.2 is two bytes short of its length.
    assert linkref.decode_frame(TASK_1_FRAME, version=V12) == {"ok": False, "error": "short"}


def test_reference_takes_no_default_version():
    for call in (lambda: linkref.decode_frame(TASK_1_FRAME), lambda: linkref.receive(TASK_1_FRAME),
                 lambda: linkref.judge_command(b"\x22\x22"), lambda: linkref.read_commands(b"\x00"),
                 lambda: linkref.encode_command({"op": "PING"})):
        with pytest.raises(TypeError):
            call()
    with pytest.raises(ValueError):
        linkref.decode_frame(TASK_1_FRAME, version="1.0")


@pytest.mark.parametrize("n_ch", range(0, 40))
def test_reference_frame_is_7_plus_2_n_ch_bytes_and_8_to_16_are_good(n_ch):
    frame = linkref.encode_frame(1, 2, [7] * n_ch, 0x1234, version=V11)
    assert len(frame) == 7 + 2 * n_ch
    got = linkref.decode_frame(frame, version=V11)
    if 8 <= n_ch <= 16:
        assert got["ok"] and got["n_ch"] == n_ch
    else:
        assert got == {"ok": False, "error": "bad_nch", "n_ch": n_ch}


@pytest.mark.parametrize("n_ch", range(0, 32))
def test_reference_v1_2_frame_is_9_plus_2_n_ch_bytes_or_7_with_one_word(n_ch):
    full = linkref.encode_frame(1, 2, [7] * n_ch, 0x1234, version=V12, digital=0x0003)
    slow = linkref.encode_frame(1, 2, [7] * n_ch, 0x1234, version=V12, layout="slow_only")
    digital = linkref.encode_frame(1, 2, [7] * n_ch, 0, version=V12, digital=0x0201, layout="digital_only")
    assert (len(full), len(slow), len(digital)) == (9 + 2 * n_ch, 7 + 2 * n_ch, 7 + 2 * n_ch)
    for frame, layout, words in [(full, "full", (0x1234, 3)), (slow, "slow_only", (0x1234, 0)),
                                 (digital, "digital_only", (0, 0x0201))]:
        got = linkref.decode_frame(frame, version=V12)
        if 8 <= n_ch <= 16:
            assert got["ok"] and got["n_ch"] == n_ch and got["layout"] == layout
            assert (got["slow"], got["digital"]) == words
        else:
            assert got == {"ok": False, "error": "bad_nch", "n_ch": n_ch}


def test_reference_layout_flag_is_judged_at_byte_2():
    """Every byte 2, from three bytes: `01` or bit 5 set is bad_layout, then n_ch outside 8-16."""
    for b in range(256):
        got = linkref.decode_frame(bytes([0xA5, 0x00, b]), version=V12)
        if b >> 6 == 0b01 or b & 0x20:
            assert got == {"ok": False, "error": "bad_layout", "byte_2": b}, b
        elif not 8 <= b & 0x1F <= 16:
            assert got == {"ok": False, "error": "bad_nch", "n_ch": b & 0x1F}, b
        else:
            assert got == {"ok": False, "error": "short"}, b


def test_reference_reserved_bits_are_counted_never_bad():
    frames = b""
    for k, word in enumerate([1 << b for b in range(16) if not 0x0303 >> b & 1] + [0xFCFC]):
        frames += linkref.encode_frame(k, k % 4, [k] * 9, 0x0100, version=V12, digital=word | 0x0001)
    got = linkref.receive(frames, version=V12)
    assert [r["ok"] for r in got["results"]] == [True] * 13
    assert [r["inputs"] for r in got["results"]] == [["pressed", "released"]] * 13
    assert (got["unknown_inputs"], got["resync_candidates"]) == (13, 0)


@pytest.mark.parametrize("version", [V11, V12, V13])
def test_reference_receiver_resyncs_after_garbage(version):
    """1000 random bytes, then a golden stream: the stream's results come out whole, in order."""
    cases = {c["name"]: c for c in golden_cases(version)}
    stream = cases["stream_idle_two_frames_cut_frame_good"]
    tail = bytes.fromhex(stream["hex"])
    want = stream["expect"]["results"]
    for seed in range(200):
        garbage = random.Random(seed).randbytes(1000)
        got = linkref.receive(garbage + tail, version=version)["results"]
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
    for version in (V11, V12):
        for hexs, cmd in pinned.items():
            assert linkref.encode_command(cmd, version=version) == bytes.fromhex(hexs), cmd
    # Every chunk of a command is flagged (bit 5 set), so none can look idle.
    for pd1 in range(4096):
        chunks = linkref.encode_command({"op": "PD_THRESH", "pd1": pd1, "pd2": 4095 - pd1}, version=V11)
        assert len(chunks) == 7 and all(c & 0x20 for c in chunks)
        assert (sum(c & 0x1F for c in chunks[:-1]) - (chunks[-1] & 0x1F)) % 32 == 0


def test_reference_lever_thresh_is_section_8_5s():
    """§8.5's three encodings (ARITH); every threshold with hysteresis 32767 - threshold round-trips;
    LEVER_THRESH does not exist in v1.1."""
    pinned = {
        "23 30 20 20 21 33 26 2d": (16384, 1638),
        "23 3f 3f 3f 3f 3f 3f 3d": (32767, 32767),
        "23 20 20 20 20 20 20 23": (0, 0),
    }
    for hexs, (t, h) in pinned.items():
        cmd = {"op": "LEVER_THRESH", "threshold": t, "hysteresis": h}
        assert linkref.encode_command(cmd, version=V12) == bytes.fromhex(hexs)
    for t in range(32768):
        cmd = {"op": "LEVER_THRESH", "threshold": t, "hysteresis": 32767 - t}
        run = linkref.encode_command(cmd, version=V12)
        assert len(run) == 8 and all(c & 0x20 for c in run)
        got = linkref.judge_command(run, version=V12)
        assert (got["verdict"], got["threshold"], got["hysteresis"]) == ("accepted", t, 32767 - t)
    with pytest.raises(ValueError):
        linkref.encode_command({"op": "LEVER_THRESH", "threshold": 0, "hysteresis": 0}, version=V11)
    with pytest.raises(ValueError):
        linkref.encode_command({"op": "LEVER_THRESH", "threshold": 32768, "hysteresis": 0}, version=V12)
    assert linkref.judge_command(bytes.fromhex("233020202133262d"), version=V11)["why"] == "unknown_opcode"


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
        assert linkref.slow_word(s, sub, version=V11) == want.get(sub, 0x0000), sub


def test_reference_no_single_bit_error_applies_a_different_threshold():
    """PD_THRESH(819, 2048) amid idle chunks, each bit of each chunk flipped in turn: no verdict
    accepts a PD_THRESH with other values. (Two bits can: §8.7's example, a golden case.)"""
    good = bytes(3) + linkref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 2048}, version=V11) + bytes(3)
    assert len(good) == 13
    for k in range(13):
        for bit in range(6):
            chunks = bytearray(good)
            chunks[k] ^= 1 << bit
            for v in linkref.read_commands(bytes(chunks), version=V11):
                if v["verdict"] == "accepted" and v["op"] == "PD_THRESH":
                    assert (v["pd1"], v["pd2"]) == (819, 2048), (k, bit, v)


def test_reference_no_single_bit_error_applies_a_different_lever_setting():
    good = bytes(3) + linkref.encode_command({"op": "LEVER_THRESH", "threshold": 16384, "hysteresis": 1638},
                                             version=V12) + bytes(3)
    assert len(good) == 14
    accepted = 0
    for k in range(14):
        for bit in range(6):
            chunks = bytearray(good)
            chunks[k] ^= 1 << bit
            for v in linkref.read_commands(bytes(chunks), version=V12):
                if v["verdict"] == "accepted" and v["op"] == "LEVER_THRESH":
                    assert (v["threshold"], v["hysteresis"]) == (16384, 1638), (k, bit, v)
                    accepted += 1
    assert accepted == 34  # as PD_THRESH's: flips in idle data bits, and flags set outside the run


def test_reference_agrees():
    """The reference gives the same 64 words for every golden slow-word state, in every version."""
    for version, count in ((V11, 6), (V12, 15), (V13, 49)):
        slow = [c for c in golden_cases(version) if c["kind"] == "slow"]
        assert len(slow) == count
        for c in slow:
            state = linkref.slow_state_from_expect(c["expect"], version=version)
            got = b"".join(linkref.slow_word(state, sub, version=version).to_bytes(2, "little") for sub in range(64))
            assert got.hex() == c["hex"], c["name"]


def random_slow_state(rng, version):
    """A state whose every field fits its sub-slot's width (preflight F4d)."""
    bits = rng.getrandbits
    channels = 8 if version == V11 else 16
    extra = {} if version == V11 else {"booth_lockout_100us": bits(16),
                                       "lever": (bits(15), bits(15), bool(bits(1)))}
    if version == V13:
        mode = bits(2)
        extra["climate"] = linkref.Climate(
            bus_mode=mode, bus_seconds=bits(8), temp_centic=bits(16) - 32768, rh_centipct=bits(16) - 32768,
            air_count=bits(8), air_age_s=bits(8), air_reasons=(bits(4), bits(4)),
            switches=tuple(linkref.Switch(bits(4), bits(4), bits(8), bits(8)) for _ in range(2)))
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
        nm_flags=bits(channels),
        clip_flags=bits(channels),
        reasons=tuple(bits(4) for _ in range(channels)),
        lost_ticks=bits(8),
        rejected=bits(8),
        phantom_100ua=(bits(8), bits(8)),
        **extra,
    )


@pytest.mark.parametrize("version", [V11, V12, V13])
def test_reference_read_slow_inverts_slow_word(version):
    rng = random.Random(0x510D)
    for _ in range(1000):
        s = random_slow_state(rng, version)
        words = [linkref.slow_word(s, sub, version=version) for sub in range(64)]
        assert linkref.read_slow(words, version=version) == s
        assert linkref.slow_state_from_expect(linkref.slow_state_expect(s, version=version), version=version) == s
        reserved = [17, 18, *range(24, 64)] if version == V11 else [
            18, *range(29, 64)] if version == V12 else range(36, 64)
        assert all(words[sub] == 0 for sub in reserved)
        assert words[0] >> 8 == {V11: 0x01, V12: 0x12, V13: 0x13}[version]


def test_reference_comparator_edges():
    """Sets at the threshold, clears at threshold - hysteresis, holds between (§5.6)."""
    for t in (1, 1638, 16384, 32767):
        for h in (0, 1, 1638, 32767):
            assert linkref.comparator(t, h, [t - 1, t]) == [False, True], (t, h)
            low = t - h
            # From pressed: one above the clearing level holds (unless that is the threshold
            # itself, which sets); the clearing level clears (unless it is the threshold: h = 0).
            assert linkref.comparator(t, h, [t, low + 1])[-1] is True, (t, h)
            assert linkref.comparator(t, h, [t, low])[-1] is (h == 0), (t, h)
            for code in range(max(low + 1, -32768), t, max(1, (t - low) // 50)):
                assert linkref.comparator(t, h, [t, code]) == [True, True], (t, h, code)
                assert linkref.comparator(t, h, [code]) == [False], (t, h, code)


def test_reference_debounce_bit_8_mirrors_channel_8():
    rng = random.Random(0xB178)
    for _ in range(200):
        raws = []
        for _ in range(300):
            raws.append((None if rng.random() < 0.03 else rng.randint(-31129, 32767), rng.random() < 0.5,
                         rng.random() > 0.05, rng.random() > 0.05, rng.random() > 0.02))
        words, lever_nm = linkref.debounce(rng.choice([0, 1, 2]), rng.randint(0, 32767), rng.randint(0, 32767), raws)
        for (code, _, lever_present, _, supply_ok), w, nm in zip(raws, words, lever_nm):
            assert (w >> 8 & 1 == 1) == (nm is not None)
            if nm is not None:
                assert w & 1 == 0
            assert w & ~0x0303 == 0
            # A frame with no reading on channel 8 is never measured. An open presence pin is the lever's cause,
            # whatever its fault line says; a fault with the plug in is a fault.
            if code is None:
                assert nm is not None
            if not supply_ok:
                assert nm == ("supply_fault" if lever_present else "absent") and w >> 9 & 1 == 1
            elif not lever_present:
                assert nm == "absent"
