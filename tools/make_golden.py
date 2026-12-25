"""Write the link's golden files, golden/link-v1.1/, link-v1.2/ and link-v1.3/, from the Python reference.

    python3 tools/make_golden.py           # write the cases.json files (says whether a byte changed)
    python3 tools/make_golden.py --check   # change nothing; exit 1 if any is not current

Every case is computed by `tools/linkref.py` (written from the design's §8 alone) from the fixed
inputs below: no randomness, no clock, no file but this one and the reference, so a rerun writes
the same bytes. Each case is `{"name", "kind", "hex", "expect"}`; each folder's README.md says
what each kind means and how a decoder is held to it.

v1.1's set is final and frozen: its builders below are kept as they were when it was made, each
calling the reference with `version="1.1"`, and `--check` proves its bytes unchanged. v1.2's set
stands alone: it remakes every v1.1 kind for v1.2 and adds the digital word's cases and the
`debounce` kind, and is frozen too. v1.3's set stands alone in the same way: v1.2's inputs judged as
v1.3, and the cases of its new words, SLOW_BUS and the rule for versions. A set changes only with a new format version, in a new folder.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import linkref as ref

ROOT = Path(__file__).resolve().parents[1]
OUTS = {
    "1.1": ROOT / "golden" / "link-v1.1" / "cases.json",
    "1.2": ROOT / "golden" / "link-v1.2" / "cases.json",
    "1.3": ROOT / "golden" / "link-v1.3" / "cases.json",
}
V11 = "1.1"
V12 = "1.2"
V13 = "1.3"

# The plan's Task 1 frame, written out there by hand; the reference must give the same bytes.
TASK_1_HEX = "a5170800000100ffffff7f6786008064009cff0001a99f"
TASK_1_CHANNELS = [0, 1, -1, 32767, -31129, -32768, 100, -100]
NM = ref.NOT_MEASURED


def case(name: str, kind: str, data: bytes, expect: dict) -> dict:
    return {"name": name, "kind": kind, "hex": data.hex(), "expect": expect}


def flagged(*values: int) -> bytes:
    """A run of flagged chunks with these 5-bit data values."""
    return bytes(ref.FLAG | v for v in values)


# ==================================================================================================
# Format v1.1: final and frozen (Task 4). Kept as it was; only `version="1.1"` is passed.
# ==================================================================================================
def frame_holding_a5() -> bytes:
    """A good frame whose channel bytes, seq and slow word hold 0xA5 (seq 0xA5 is counter 41,
    frame_lo 1); n_ch cannot be 0xA5 in a good frame."""
    return ref.encode_frame(41, 1, [-23131, 165, -23296, 0, 1, 2, 3, 4], 0xA5A5, version=V11)


def frame_case(name: str, data: bytes) -> dict:
    return case(name, "frame", data, ref.decode_frame(data, version=V11))


def stream_case(name: str, data: bytes) -> dict:
    return case(name, "stream", data, ref.receive(data, version=V11))


def crc_cases() -> list[dict]:
    task1 = bytes.fromhex(TASK_1_HEX)
    inputs = [
        ("crc_check_value", b"123456789"),  # the catalogue's check input: 0x29B1
        ("crc_empty", b""),  # the initial value, no final XOR: 0xFFFF
        ("crc_one_zero_byte", b"\x00"),
        ("crc_task_1_frame_span", task1[1:21]),  # bytes 1-20 of Task 1's frame: 0x9FA9
        ("crc_thirty_ff_bytes", b"\xff" * 30),  # an erased flash block (Task 5's unit block)
    ]
    return [case(name, "crc", data, {"crc": ref.crc16(data)}) for name, data in inputs]


def tick_cases() -> list[dict]:
    """Every tick byte, 0x00-0xFF: frame_lo 0-3 with each of the 64 chunks."""
    return [case(f"tick_{b:02x}", "tick", bytes([b]), ref.decode_tick(b)) for b in range(256)]


def frame_cases() -> list[dict]:
    task1 = ref.encode_frame(5, 3, TASK_1_CHANNELS, 0x0100, version=V11)
    assert task1.hex() == TASK_1_HEX, "the reference does not give the plan's Task 1 frame"

    n16 = [-31129, 32767, 0, 1, -1, 1000, -1000, 12345, 8, 9, -10, 11, -12, 13, NM, 32767]

    crc_flipped = bytearray(task1)
    crc_flipped[22] ^= 0x01  # bit 0 of the CRC's high byte
    data_flipped = bytearray(task1)
    data_flipped[9] ^= 0x10  # one bit of channel 3

    return [
        frame_case("frame_task_1", task1),
        frame_case("frame_all_not_measured", ref.encode_frame(63, 2, [NM] * 8, 0x00FF, version=V11)),
        frame_case("frame_n_ch_16", ref.encode_frame(0, 0, n16, 0x1234, version=V11)),
        frame_case("frame_payload_holds_a5", frame_holding_a5()),
        frame_case("frame_n_ch_0", ref.encode_frame(2, 1, [], 0x0000, version=V11)),
        frame_case("frame_n_ch_7", ref.encode_frame(1, 1, TASK_1_CHANNELS[:7], 0x0100, version=V11)),
        frame_case("frame_n_ch_17", ref.encode_frame(1, 1, TASK_1_CHANNELS * 2 + [7], 0x0100, version=V11)),
        # n_ch is judged before the length: three bytes are enough to refuse 255.
        frame_case("frame_n_ch_255_judged_before_length", bytes([ref.SYNC, 0x00, 255])),
        frame_case("frame_crc_bit_flipped", bytes(crc_flipped)),
        frame_case("frame_data_bit_flipped", bytes(data_flipped)),
        frame_case("frame_short", task1[:22]),
        frame_case("frame_no_sync", bytes([ref.IDLE]) + task1[1:]),
    ]


def stream_cases() -> list[dict]:
    idle = bytes([ref.IDLE])

    def frame(counter: int, n_ch: int = 8) -> bytes:
        # Values free of 0xA5 bytes, distinct per frame, so each frame is plainly itself.
        channels = [(counter * 0x0101 + 0x1111 * k) % 0x8000 - 0x4000 for k in range(n_ch)]
        data = ref.encode_frame(counter % 64, counter % 4, channels, 0x0100 + counter, version=V11)
        assert ref.SYNC not in data[1:], counter
        return data

    a, b, c, d = frame(6), frame(7), frame(8), frame(9)
    main = idle * 8 + a + b + c[:12] + d  # no idle after the cut frame (preflight F5c)

    # A cut frame whose channel 0 is 0x00A5: scanning its bytes again meets a false sync, whose
    # "n_ch" (channel 1's low byte, 2) is refused at once; the good frame behind is still found.
    cut = ref.encode_frame(10, 2, [0x00A5, 0x0302, 0, 0, 0, 0, 0, 0], 0x0000, version=V11)[:9]
    bad17 = ref.encode_frame(11, 3, [0x0102 * (k + 1) for k in range(17)], 0x0000, version=V11)
    assert ref.SYNC not in bad17[1:]

    cases = [
        stream_case("stream_idle_two_frames_cut_frame_good", main),
        stream_case("stream_payload_holds_a5", idle * 4 + frame_holding_a5() + idle * 4),
        stream_case("stream_cut_frame_holding_a5_then_good", idle * 4 + cut + frame(12)),
        stream_case("stream_n_ch_17_then_good", idle * 4 + bad17 + frame(13)),
        # A stray 0xA5 right before a frame: the frame's own 0xA5 and seq are the stray's "seq" and
        # "n_ch" (seq 0x4f, outside 8-16), so the stray is refused at once and the frame is found
        # from the byte after it, not three bytes on.
        stream_case("stream_stray_sync_before_frame", idle * 4 + bytes([ref.SYNC]) + frame(19) + idle * 4),
        stream_case("stream_n_ch_8_16_8", frame(14) + frame(15, 16) + frame(16)),
        stream_case("stream_ends_mid_frame", idle * 4 + frame(17) + frame(18)[:10]),
    ]
    oks = {c["name"]: [r["ok"] for r in c["expect"]["results"]] for c in cases}
    for c in cases:  # every failed candidate is counted, and nothing else
        assert c["expect"]["resync_candidates"] == oks[c["name"]].count(False), c["name"]
    assert oks["stream_idle_two_frames_cut_frame_good"] == [True, True, False, True]
    assert oks["stream_payload_holds_a5"] == [True]
    assert oks["stream_cut_frame_holding_a5_then_good"] == [False, False, True]
    assert oks["stream_n_ch_17_then_good"] == [False, True]
    assert oks["stream_stray_sync_before_frame"] == [False, True]
    assert oks["stream_n_ch_8_16_8"] == [True, True, True]
    assert oks["stream_ends_mid_frame"] == [True]
    return cases


def command_case(name: str, run: bytes) -> dict:
    return case(name, "command", run, ref.judge_command(run, version=V11))


def command_cases() -> list[dict]:
    """One run of flagged chunks each, with the hub's verdict when idle chunks surround it."""
    pd = lambda pd1, pd2: ref.encode_command({"op": "PD_THRESH", "pd1": pd1, "pd2": pd2}, version=V11)  # noqa: E731
    ping = ref.encode_command({"op": "PING"}, version=V11)

    # §8.7's example: PD_THRESH(819, 2048) with bit 0 of its second and fifth chunks flipped
    # passes the mod-32 check and sets 563 and 2080. The board's read-back is what catches it.
    two_bits = bytearray(pd(819, 2048))
    two_bits[1] ^= 0x01
    two_bits[4] ^= 0x01

    pd_819 = pd(819, 819)
    wrong_check = pd_819[:-1] + bytes([pd_819[-1] ^ 0x01])
    # The pad bit is bit 4 of the first payload chunk; the check is recomputed so only the pad is wrong.
    pad_values = [pd_819[0] & 0x1F, (pd_819[1] & 0x1F) | 0x10, *(c & 0x1F for c in pd_819[2:-1])]
    pad_set = flagged(*pad_values, sum(pad_values) % 32)

    cases = [
        command_case("command_pd_thresh_4095_4095", pd(4095, 4095)),
        command_case("command_pd_thresh_819_819", pd_819),
        command_case("command_pd_thresh_64_0", pd(64, 0)),
        command_case("command_ping", ping),
        command_case("command_pd_thresh_819_2048", pd(819, 2048)),
        command_case("command_pd_thresh_0_0", pd(0, 0)),
        command_case("command_pd_thresh_4095_0", pd(4095, 0)),
        command_case("command_pd_thresh_819_2048_two_bits_flipped_passes", bytes(two_bits)),
        # Unknown opcodes, whatever the run's length or check.
        command_case("command_opcode_0", flagged(0, 0)),
        command_case("command_opcode_0_pd_thresh_length", flagged(0, 1, 2, 3, 4, 5, 15)),
        command_case("command_opcode_3", flagged(3, 3)),
        command_case("command_opcode_31", flagged(31, 31)),
        command_case("command_opcode_5_run_of_40", flagged(5, *(k % 32 for k in range(38)), 9)),
        # Wrong lengths of known opcodes.
        command_case("command_ping_alone", flagged(2)),
        command_case("command_ping_with_a_payload_chunk", flagged(2, 0, 2)),
        command_case("command_pd_thresh_alone", flagged(1)),
        command_case("command_pd_thresh_4_payload_chunks", flagged(1, 3, 6, 12, 25, 15)),
        command_case("command_pd_thresh_6_payload_chunks", flagged(1, 3, 6, 12, 25, 19, 0, 2)),
        # 263 chunks: a length counted in a byte that wraps would read 7 and might pass.
        command_case("command_pd_thresh_run_of_263", pd_819[:1] + flagged(*([0] * 261)) + pd_819[-1:]),
        # Wrong checks.
        command_case("command_ping_wrong_check", flagged(2, 3)),
        command_case("command_pd_thresh_wrong_check", wrong_check),
        command_case("command_pd_thresh_pad_bit_set", pad_set),
    ]
    whys = {c["name"]: c["expect"].get("why", c["expect"]["verdict"]) for c in cases}
    assert cases[7]["expect"] == {"verdict": "accepted", "op": "PD_THRESH", "pd1": 563, "pd2": 2080,
                                  "opcode": 1, "check": 24, "result": 0}
    assert bytes(two_bits).hex() == "2122262e212038"
    assert [whys[c["name"]] for c in cases[8:13]] == ["unknown_opcode"] * 5
    assert [whys[c["name"]] for c in cases[13:19]] == ["bad_length"] * 6
    assert [whys[c["name"]] for c in cases[19:]] == ["bad_check"] * 3
    return cases


def command_stream_case(name: str, chunks: bytes) -> dict:
    return case(name, "command_stream", chunks, {"verdicts": ref.read_commands(chunks, version=V11)})


def command_stream_cases() -> list[dict]:
    """Tick chunks from power-up (a fresh parser), with every verdict the hub gives."""
    pd_819 = ref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 819}, version=V11)
    ping = ref.encode_command({"op": "PING"}, version=V11)
    pd_64 = ref.encode_command({"op": "PD_THRESH", "pd1": 64, "pd2": 0}, version=V11)
    cases = [
        # Started partway through a command: its tail is ignored until an idle chunk.
        command_stream_case("command_stream_starts_mid_command", pd_819[2:] + b"\x00" + ping + b"\x00"),
        # Started at a command's first chunk: still no idle before it, so it is ignored too.
        command_stream_case("command_stream_starts_at_a_command", pd_819 + b"\x00\x00" + ping + b"\x00"),
        # Idle chunks with any data bits; one idle chunk between commands is enough.
        command_stream_case("command_stream_idle_data_bits_ignored",
                            b"\x1f" + pd_819 + b"\x15" + ping + b"\x0a" + pd_64 + b"\x1f"),
        # A rejected command does not stop the next.
        command_stream_case("command_stream_rejection_then_command", b"\x00" + flagged(3, 3) + b"\x00" + ping + b"\x00"),
        # A run the sequence ends inside gives nothing.
        command_stream_case("command_stream_ends_inside_a_run", b"\x00" + ping + b"\x00" + pd_819),
        command_stream_case("command_stream_all_idle", bytes(range(0x20)) * 2),
    ]
    counts = [len(c["expect"]["verdicts"]) for c in cases]
    assert counts == [1, 1, 3, 2, 1, 0], counts
    return cases


def slow_case(name: str, s: ref.SlowState) -> dict:
    """The 64 sub-slots in order, each little-endian, and the state they report."""
    words = [ref.slow_word(s, sub, version=V11) for sub in range(64)]
    assert ref.read_slow(words, version=V11) == s, f"{name}: a field does not fit its sub-slot"
    data = b"".join(w.to_bytes(2, "little") for w in words)
    return case(name, "slow", data, ref.slow_state_expect(s, version=V11))


def slow_state(**fields) -> ref.SlowState:
    """A slow-word state: every field zero, but for those given."""
    zero = dict(fw=(0, 0, 0), unit_id=0, tick_to_sample_ns=0, fir_delay_100ns=0, bay_mv=(0, 0), power_bits=0,
                charge_pct=(0, 0), temp_decic=0, thresholds=((0, False), (0, False)),
                ack={"opcode": 0, "check": 0, "result": 0, "accepted": 0}, amb_exponent=0, amb_mantissa=0,
                amb_conv=0, nm_flags=0, clip_flags=0, reasons=(0,) * 8, lost_ticks=0, rejected=0,
                phantom_100ua=(0, 0))
    return ref.SlowState(**{**zero, **fields})


def slow_cases() -> list[dict]:
    """States whose every field fits its sub-slot's width (preflight F4d), so the words give each
    one back exactly."""
    distinct = slow_state(
        fw=(2, 3, 4), unit_id=0x89AB_CDEF, tick_to_sample_ns=0x0123, fir_delay_100ns=0x0045, bay_mv=(7400, 7210),
        power_bits=0x1A5, charge_pct=(81, 0xFF), temp_decic=-125, thresholds=((819, True), (2048, False)),
        ack={"opcode": 1, "check": 24, "result": 0, "accepted": 9}, amb_exponent=0xB, amb_mantissa=0xC_D0E1,
        amb_conv=0x7, nm_flags=0x21, clip_flags=0x80, reasons=(1, 0, 6, 2, 0, 3, 4, 5), lost_ticks=17,
        rejected=200, phantom_100ua=(48, 201))
    full = slow_state(
        fw=(255, 255, 255), unit_id=0xFFFF_FFFF, tick_to_sample_ns=0xFFFF, fir_delay_100ns=0xFFFF,
        bay_mv=(0xFFFF, 0xFFFF), power_bits=0x1FF, charge_pct=(255, 255), temp_decic=-1,
        thresholds=((4095, True), (4095, True)), ack={"opcode": 31, "check": 31, "result": 3, "accepted": 15},
        amb_exponent=15, amb_mantissa=0xF_FFFF, amb_conv=15, nm_flags=255, clip_flags=255, reasons=(15,) * 8,
        lost_ticks=255, rejected=255, phantom_100ua=(255, 255))
    # No valid unit block (unit ID 0xFFFF_FFFF), no measured tick-to-sample delay (0xFFFF), charge
    # unknown (0xFF), both thresholds at the hub's default 819 with bit 15 set, no command yet.
    # Bay A present and supplying, bay B absent; the other values are arbitrary.
    defaults = slow_state(
        fw=(1, 0, 0), unit_id=0xFFFF_FFFF, tick_to_sample_ns=0xFFFF, bay_mv=(7600, 0), power_bits=0x003,
        charge_pct=(0xFF, 0xFF), temp_decic=231, thresholds=((819, True), (819, True)))
    # PD_THRESH(819, 819) accepted (its check chunk is 0x22, data value 2): the same codes as the
    # default, bit 15 clear. This is why the board's read-back compares bit 15 too (§8.7).
    by_command = slow_state(
        fw=(1, 0, 0), unit_id=0x0000_0001, tick_to_sample_ns=180, bay_mv=(7600, 0), power_bits=0x003,
        charge_pct=(0xFF, 0xFF), temp_decic=231, thresholds=((819, False), (819, False)),
        ack={"opcode": 1, "check": 2, "result": 0, "accepted": 1})
    # Opcode 3 rejected as unknown after five accepted commands; the coldest temperature the field
    # holds; PD1 and PD2 not measured (absent, fault); mic 1 clipped and its phantom saturated.
    rejection = slow_state(
        fw=(1, 2, 3), unit_id=0x0102_0304, tick_to_sample_ns=180, bay_mv=(6900, 7050), power_bits=0x177,
        charge_pct=(12, 40), temp_decic=-32768, thresholds=((0, False), (4095, False)),
        ack={"opcode": 3, "check": 3, "result": 2, "accepted": 5}, amb_exponent=3, amb_mantissa=0x0_1234,
        amb_conv=11, nm_flags=0x60, clip_flags=0x01, reasons=(0, 0, 0, 0, 0, 1, 2, 0), lost_ticks=255,
        rejected=1, phantom_100ua=(255, 0))
    cases = [
        slow_case("slow_distinct_fields", distinct),
        slow_case("slow_all_zero", slow_state()),
        slow_case("slow_every_field_full", full),
        slow_case("slow_defaults_no_unit_block", defaults),
        slow_case("slow_threshold_819_set_by_command", by_command),
        slow_case("slow_after_a_rejection", rejection),
    ]
    # Call 6's words for the distinct state, worked out by hand (as in firmware/link/tests/slow.rs).
    want = [0x0102, 0x0304, 0xCDEF, 0x89AB, 0x0123, 0x0045, 0x1CE8, 0x1C2A, 0x01A5, 0xFF51, 0xFF83, 0x8333,
            0x0800, 0x0E09, 0xD0E1, 0x00BC, 0x0007, 0, 0, 0x8021, 0x2601, 0x5430, 0xC811, 0xC930] + [0] * 40
    assert bytes.fromhex(cases[0]["hex"]) == b"".join(w.to_bytes(2, "little") for w in want)
    return cases


def all_cases_v1_1() -> list[dict]:
    return (crc_cases() + tick_cases() + frame_cases() + stream_cases() + command_cases() + command_stream_cases()
            + slow_cases())


# ==================================================================================================
# Format v1.2 (§8.3-§8.5, §8.7, §8.8): every v1.1 kind remade, so the folder stands alone, plus
# channel 8, the layout flag, the digital word, LEVER_THRESH, sub-slots 17 and 24-28, and the
# `debounce` kind.
# ==================================================================================================
NINE = TASK_1_CHANNELS + [16384]  # Task 1's channels and the lever at mid-span, the default threshold


def frame12(counter: int, frame_lo: int, channels: list[int], slow: int, digital: int = 0,
            layout: str = "full") -> bytes:
    return ref.encode_frame(counter, frame_lo, channels, slow, version=V12, digital=digital, layout=layout)


def frame12_case(name: str, data: bytes) -> dict:
    return case(name, "frame", data, ref.decode_frame(data, version=V12))


def stream12_case(name: str, data: bytes) -> dict:
    return case(name, "stream", data, ref.receive(data, version=V12))


def with_byte_2(frame: bytes, byte2: int) -> bytes:
    """`frame` with byte 2 replaced and its CRC made correct again: a frame only byte 2 condemns."""
    body = bytes([frame[1], byte2]) + frame[3:-2]
    return bytes([ref.SYNC]) + body + ref.crc16(body).to_bytes(2, "little")


def frame_holding_a5_v1_2() -> bytes:
    """A good frame whose channel bytes, seq and slow word hold 0xA5 (seq 0xA5 is counter 41,
    frame_lo 1); byte 2 cannot be 0xA5 in a good frame (bit 5 set), nor can the digital word hold
    it without a reserved bit."""
    return frame12(41, 1, [-23131, 165, -23296, 0, 1, 2, 3, 4, -23131], 0xA5A5)


def crc_cases_v1_2() -> list[dict]:
    cases = crc_cases()
    nine = frame12(5, 3, NINE, 0x0100)
    data = nine[1:25]  # bytes 1-24 of a 9-channel frame: the CRC's whole span in v1.2
    return cases + [case("crc_9_channel_frame_span", "crc", data, {"crc": ref.crc16(data)})]


def frame_cases_v1_2() -> list[dict]:
    nine = frame12(5, 3, NINE, 0x1201)
    task1 = frame12(5, 3, TASK_1_CHANNELS, 0x0100)
    n16 = [-31129, 32767, 0, 1, -1, 1000, -1000, 12345, 8, 9, -10, 11, -12, 13, NM, 32767]
    assert (len(nine), len(task1), len(frame12(0, 0, n16, 0x1234))) == (27, 25, 41)

    crc_flipped = bytearray(nine)
    crc_flipped[26] ^= 0x01  # bit 0 of the CRC's high byte
    data_flipped = bytearray(nine)
    data_flipped[9] ^= 0x10  # one bit of channel 3

    def lever(code: int, digital: int = 0) -> bytes:
        return frame12(9, 0, TASK_1_CHANNELS + [code], 0x0000, digital)

    # Channel 8 as each input state would have it: pressed at 20000, released at 0, not measured
    # with the sentinel (bit 8 mirrors it, §8.8).
    def inputs(digital: int) -> bytes:
        code = NM if digital & 0x0100 else 20000 if digital & 0x0001 else 0
        return frame12(12, 1, TASK_1_CHANNELS + [code], 0x0000, digital)

    cases = [
        frame12_case("frame_9_channels", nine),
        frame12_case("frame_task_1_channels_n_ch_8", task1),
        frame12_case("frame_channel_8_at_0", lever(0)),
        frame12_case("frame_channel_8_at_16384", lever(16384)),
        frame12_case("frame_channel_8_at_32767", lever(32767)),
        frame12_case("frame_channel_8_at_minus_31129", lever(-31129)),
        frame12_case("frame_channel_8_not_measured", lever(NM, 0x0100)),
        frame12_case("frame_all_not_measured", frame12(63, 2, [NM] * 9, 0x00FF, 0x0300)),
        frame12_case("frame_n_ch_16", frame12(0, 0, n16, 0x1234)),
        frame12_case("frame_payload_holds_a5", frame_holding_a5_v1_2()),
        frame12_case("frame_n_ch_0", frame12(2, 1, [], 0x0000)),
        frame12_case("frame_n_ch_7", frame12(1, 1, TASK_1_CHANNELS[:7], 0x0100)),
        frame12_case("frame_n_ch_17", frame12(1, 1, TASK_1_CHANNELS * 2 + [7], 0x0100)),
        # Byte 2 is judged before the length: three bytes are enough to refuse it.
        frame12_case("frame_n_ch_31_judged_before_length", bytes([ref.SYNC, 0x00, 0x1F])),
        frame12_case("frame_byte_2_255_judged_before_length", bytes([ref.SYNC, 0x00, 0xFF])),
        frame12_case("frame_crc_bit_flipped", bytes(crc_flipped)),
        frame12_case("frame_data_bit_flipped", bytes(data_flipped)),
        frame12_case("frame_short", nine[:26]),
        frame12_case("frame_no_sync", bytes([ref.IDLE]) + nine[1:]),
        # The 12.5 MBd fallback's layouts: one word each, 25 bytes with 9 channels.
        frame12_case("frame_layout_10_slow_word_only", frame12(6, 2, NINE, 0x1234, layout="slow_only")),
        frame12_case("frame_layout_11_digital_word_only",
                     frame12(6, 3, TASK_1_CHANNELS + [20000], 0x0000, 0x0001, layout="digital_only")),
        frame12_case("frame_layout_10_n_ch_16", frame12(7, 0, n16, 0x00FF, layout="slow_only")),
        # No layout: `01`, and bit 5 set. Only byte 2 condemns them; their CRC is correct.
        frame12_case("frame_layout_01_bad", with_byte_2(nine, 0b01 << 6 | 9)),
        frame12_case("frame_byte_2_bit_5_set", with_byte_2(nine, 0x20 | 9)),
        frame12_case("frame_layout_11_bit_5_set", with_byte_2(nine, 0xE0 | 9)),
        # Each defined bit alone, both, and a state bit under its not-measured bit.
        frame12_case("frame_lever_pressed", inputs(0x0001)),
        frame12_case("frame_button_pressed", inputs(0x0002)),
        frame12_case("frame_lever_not_measured", inputs(0x0100)),
        frame12_case("frame_button_not_measured", inputs(0x0200)),
        frame12_case("frame_both_pressed", inputs(0x0003)),
        frame12_case("frame_both_not_measured", inputs(0x0300)),
        frame12_case("frame_lever_state_bit_under_not_measured", inputs(0x0101)),
        frame12_case("frame_button_state_bit_under_not_measured", inputs(0x0202)),
    ]
    # Each of the 12 reserved bits alone, and all of them with the lever pressed: good frames.
    reserved = [b for b in range(16) if not ref.DEFINED_BITS >> b & 1]
    assert reserved == [2, 3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 15]
    cases += [frame12_case(f"frame_reserved_bit_{b}", inputs(1 << b)) for b in reserved]
    cases.append(frame12_case("frame_all_reserved_bits_lever_pressed", inputs(0xFCFC | 0x0001)))

    e = {c["name"]: c["expect"] for c in cases}
    assert e["frame_9_channels"]["ok"] and e["frame_9_channels"]["inputs"] == ["released", "released"]
    assert e["frame_layout_10_slow_word_only"]["digital"] == 0 and e["frame_layout_10_slow_word_only"]["inputs"] is None
    assert e["frame_layout_11_digital_word_only"]["slow"] == 0
    assert e["frame_layout_11_digital_word_only"]["inputs"] == ["pressed", "released"]
    for name in ("frame_layout_01_bad", "frame_byte_2_bit_5_set", "frame_layout_11_bit_5_set",
                 "frame_byte_2_255_judged_before_length"):
        assert e[name]["error"] == "bad_layout", name
    assert e["frame_n_ch_31_judged_before_length"] == {"ok": False, "error": "bad_nch", "n_ch": 31}
    assert e["frame_lever_state_bit_under_not_measured"]["inputs"] == ["not_measured", "released"]
    assert e["frame_button_state_bit_under_not_measured"]["inputs"] == ["released", "not_measured"]
    for b in reserved:
        r = e[f"frame_reserved_bit_{b}"]
        assert r["ok"] and r["unknown"] and r["inputs"] == ["released", "released"], b
    assert e["frame_all_reserved_bits_lever_pressed"]["inputs"] == ["pressed", "released"]
    assert not any(c["expect"].get("unknown") for c in cases if not c["name"].startswith("frame_reserved")
                   and c["name"] != "frame_all_reserved_bits_lever_pressed")
    return cases


def stream_cases_v1_2() -> list[dict]:
    idle = bytes([ref.IDLE])

    def frame(counter: int, n_ch: int = 9, digital: int = 0, layout: str = "full") -> bytes:
        # Values free of 0xA5 bytes, distinct per frame, so each frame is plainly itself.
        channels = [(counter * 0x0101 + 0x1111 * k) % 0x8000 - 0x4000 for k in range(n_ch)]
        slow = 0x0100 + counter if layout != "digital_only" else 0
        data = frame12(counter % 64, counter % 4, channels, slow, digital, layout)
        assert ref.SYNC not in data[1:], counter
        return data

    a, b, c, d = frame(6), frame(7), frame(8), frame(9)
    main = idle * 8 + a + b + c[:12] + d  # no idle after the cut frame

    # A cut frame whose channel 0 is 0x00A5: scanning its bytes again meets a false sync, whose
    # byte 2 (channel 1's low byte, 2) is refused at once; the good frame behind is still found.
    cut = frame12(10, 2, [0x00A5, 0x0302, 0, 0, 0, 0, 0, 0, 0], 0x0000)[:9]
    bad17 = frame12(11, 3, [0x0102 * (k + 1) for k in range(17)], 0x0000)
    assert ref.SYNC not in bad17[1:]

    reserved_crc = bytearray(frame(27, digital=0x0400))
    reserved_crc[-1] ^= 0x01
    alternating = b"".join(frame(30 + k, digital=int(k in (1, 5)), layout=("slow_only", "digital_only")[k % 2])
                           for k in range(6))

    cases = [
        stream12_case("stream_idle_two_frames_cut_frame_good", main),
        stream12_case("stream_payload_holds_a5", idle * 4 + frame_holding_a5_v1_2() + idle * 4),
        stream12_case("stream_cut_frame_holding_a5_then_good", idle * 4 + cut + frame(12)),
        stream12_case("stream_n_ch_17_then_good", idle * 4 + bad17 + frame(13)),
        # A stray 0xA5 right before a frame: the frame's seq (0x4f) is the stray's byte 2, whose
        # layout flag is `01`, so the stray is refused at once and the frame found after it.
        stream12_case("stream_stray_sync_before_frame", idle * 4 + bytes([ref.SYNC]) + frame(19) + idle * 4),
        stream12_case("stream_n_ch_8_16_9", frame(14, 8) + frame(15, 16) + frame(16)),
        stream12_case("stream_ends_mid_frame", idle * 4 + frame(17) + frame(18)[:10]),
        # Reserved bits from a later hub: good frames, each counted once in unknown_inputs.
        stream12_case("stream_reserved_bits_interleaved",
                      frame(20) + frame(21, digital=0x0004) + frame(22) + frame(23, digital=0x8001)
                      + frame(24, digital=0xFCFC) + frame(25, digital=0x0003)),
        # A frame with a reserved bit and a bad CRC: an error, not counted as an unknown input.
        stream12_case("stream_reserved_bit_with_bad_crc", frame(26) + bytes(reserved_crc) + frame(28)),
        # The plan's Task 1 frame (v1.1, 23 bytes) to a v1.2 receiver: no good frame.
        stream12_case("stream_v1_1_frame_to_v1_2_receiver", idle * 4 + bytes.fromhex(TASK_1_HEX) + idle * 4),
        # The 12.5 MBd fallback: `10` and `11` frames alternating, every one good.
        stream12_case("stream_alternating_10_11", alternating),
        # A false 0xA5 whose byte 2 has layout `01`: refused at once; the frame behind is found.
        stream12_case("stream_false_sync_layout_01_then_good", idle * 4 + bytes([ref.SYNC, 0x10, 0x49]) + frame(34)),
    ]
    oks = {c["name"]: [r["ok"] for r in c["expect"]["results"]] for c in cases}
    for c in cases:  # every failed candidate is counted, and nothing else
        assert c["expect"]["resync_candidates"] == oks[c["name"]].count(False), c["name"]
    unknown = {c["name"]: c["expect"]["unknown_inputs"] for c in cases}
    assert oks["stream_idle_two_frames_cut_frame_good"] == [True, True, False, True]
    assert oks["stream_payload_holds_a5"] == [True]
    assert oks["stream_cut_frame_holding_a5_then_good"] == [False, False, True]
    assert oks["stream_n_ch_17_then_good"] == [False, True]
    assert oks["stream_stray_sync_before_frame"] == [False, True]
    assert oks["stream_n_ch_8_16_9"] == [True, True, True]
    assert oks["stream_ends_mid_frame"] == [True]
    assert oks["stream_reserved_bits_interleaved"] == [True] * 6
    assert unknown["stream_reserved_bits_interleaved"] == 3
    assert oks["stream_reserved_bit_with_bad_crc"] == [True, False, True]
    assert unknown["stream_reserved_bit_with_bad_crc"] == 0
    assert True not in oks["stream_v1_1_frame_to_v1_2_receiver"]
    assert oks["stream_alternating_10_11"] == [True] * 6
    assert oks["stream_false_sync_layout_01_then_good"] == [False, True]
    stray = cases[4]["expect"]["results"][0]
    assert stray["error"] == "bad_layout", stray
    assert sum(unknown.values()) == 3
    return cases


def command12_case(name: str, run: bytes) -> dict:
    return case(name, "command", run, ref.judge_command(run, version=V12))


def command_cases_v1_2() -> list[dict]:
    """v1.1's runs remade for v1.2 (opcode 3 is LEVER_THRESH now), and LEVER_THRESH's own."""
    pd = lambda pd1, pd2: ref.encode_command({"op": "PD_THRESH", "pd1": pd1, "pd2": pd2}, version=V12)  # noqa: E731
    lever = lambda t, h: ref.encode_command({"op": "LEVER_THRESH", "threshold": t, "hysteresis": h},  # noqa: E731
                                            version=V12)
    ping = ref.encode_command({"op": "PING"}, version=V12)

    two_bits = bytearray(pd(819, 2048))
    two_bits[1] ^= 0x01
    two_bits[4] ^= 0x01
    # The same kind of error in LEVER_THRESH: bit 0 of its second and fifth chunks flipped keeps
    # the sum, so the check passes and another pair is set. The board's read-back of sub-slots
    # 24-25 is what catches it (§8.7).
    lever_two_bits = bytearray(lever(16384, 1638))
    lever_two_bits[1] ^= 0x01
    lever_two_bits[4] ^= 0x01

    pd_819 = pd(819, 819)
    wrong_check = pd_819[:-1] + bytes([pd_819[-1] ^ 0x01])
    pad_values = [pd_819[0] & 0x1F, (pd_819[1] & 0x1F) | 0x10, *(c & 0x1F for c in pd_819[2:-1])]
    pad_set = flagged(*pad_values, sum(pad_values) % 32)
    defaults = lever(16384, 1638)
    lever_wrong_check = defaults[:-1] + bytes([defaults[-1] ^ 0x01])
    six = [16, 0, 0, 1, 19, 6]  # the defaults' payload

    cases = [
        command12_case("command_pd_thresh_4095_4095", pd(4095, 4095)),
        command12_case("command_pd_thresh_819_819", pd_819),
        command12_case("command_pd_thresh_64_0", pd(64, 0)),
        command12_case("command_ping", ping),
        command12_case("command_pd_thresh_819_2048", pd(819, 2048)),
        command12_case("command_pd_thresh_0_0", pd(0, 0)),
        command12_case("command_pd_thresh_4095_0", pd(4095, 0)),
        command12_case("command_pd_thresh_819_2048_two_bits_flipped_passes", bytes(two_bits)),
        # LEVER_THRESH, the design's pinned encodings (§8.5), and the ends of its range.
        command12_case("command_lever_thresh_16384_1638", defaults),
        command12_case("command_lever_thresh_32767_32767", lever(32767, 32767)),
        command12_case("command_lever_thresh_0_0", lever(0, 0)),
        command12_case("command_lever_thresh_32767_0", lever(32767, 0)),
        command12_case("command_lever_thresh_0_32767", lever(0, 32767)),
        command12_case("command_lever_thresh_16384_1638_two_bits_flipped_passes", bytes(lever_two_bits)),
        # Unknown opcodes, whatever the run's length or check.
        command12_case("command_opcode_0", flagged(0, 0)),
        command12_case("command_opcode_0_pd_thresh_length", flagged(0, 1, 2, 3, 4, 5, 15)),
        command12_case("command_opcode_4", flagged(4, 4)),
        command12_case("command_opcode_4_lever_thresh_length", flagged(4, *six, (4 + sum(six)) % 32)),
        command12_case("command_opcode_31", flagged(31, 31)),
        command12_case("command_opcode_5_run_of_40", flagged(5, *(k % 32 for k in range(38)), 9)),
        # Wrong lengths of known opcodes.
        command12_case("command_ping_alone", flagged(2)),
        command12_case("command_ping_with_a_payload_chunk", flagged(2, 0, 2)),
        command12_case("command_pd_thresh_alone", flagged(1)),
        command12_case("command_pd_thresh_4_payload_chunks", flagged(1, 3, 6, 12, 25, 15)),
        command12_case("command_pd_thresh_6_payload_chunks", flagged(1, 3, 6, 12, 25, 19, 0, 2)),
        command12_case("command_pd_thresh_run_of_263", pd_819[:1] + flagged(*([0] * 261)) + pd_819[-1:]),
        command12_case("command_lever_thresh_alone", flagged(3)),
        command12_case("command_opcode_3_ping_length", flagged(3, 3)),
        command12_case("command_lever_thresh_5_payload_chunks", flagged(3, *six[:5], (3 + sum(six[:5])) % 32)),
        command12_case("command_lever_thresh_7_payload_chunks", flagged(3, *six, 0, (3 + sum(six)) % 32)),
        # Wrong checks.
        command12_case("command_ping_wrong_check", flagged(2, 3)),
        command12_case("command_pd_thresh_wrong_check", wrong_check),
        command12_case("command_pd_thresh_pad_bit_set", pad_set),
        command12_case("command_lever_thresh_wrong_check", lever_wrong_check),
    ]
    e = {c["name"]: c["expect"] for c in cases}
    whys = {n: x.get("why", x["verdict"]) for n, x in e.items()}
    # The design's pinned encodings (§8.5, ARITH), written out there by hand.
    assert defaults.hex() == "233020202133262d"
    assert lever(32767, 32767).hex() == "233f3f3f3f3f3f3d"
    assert lever(0, 0).hex() == "23202020202020" + "23"
    assert e["command_lever_thresh_16384_1638"] == {"verdict": "accepted", "op": "LEVER_THRESH", "threshold": 16384,
                                                    "hysteresis": 1638, "opcode": 3, "check": 13, "result": 0}
    assert e["command_lever_thresh_16384_1638_two_bits_flipped_passes"]["verdict"] == "accepted"
    assert (e["command_lever_thresh_16384_1638_two_bits_flipped_passes"]["threshold"],
            e["command_lever_thresh_16384_1638_two_bits_flipped_passes"]["hysteresis"]) == (17408, 614)
    assert e["command_pd_thresh_819_2048_two_bits_flipped_passes"]["pd1"] == 563
    assert [whys[c["name"]] for c in cases[:14]] == ["accepted"] * 14
    assert [whys[c["name"]] for c in cases[14:20]] == ["unknown_opcode"] * 6
    assert [whys[c["name"]] for c in cases[20:30]] == ["bad_length"] * 10
    assert [whys[c["name"]] for c in cases[30:]] == ["bad_check"] * 4
    return cases


def command_stream12_case(name: str, chunks: bytes) -> dict:
    return case(name, "command_stream", chunks, {"verdicts": ref.read_commands(chunks, version=V12)})


def command_stream_cases_v1_2() -> list[dict]:
    pd_819 = ref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 819}, version=V12)
    ping = ref.encode_command({"op": "PING"}, version=V12)
    pd_64 = ref.encode_command({"op": "PD_THRESH", "pd1": 64, "pd2": 0}, version=V12)
    lever = ref.encode_command({"op": "LEVER_THRESH", "threshold": 16384, "hysteresis": 1638}, version=V12)
    cases = [
        command_stream12_case("command_stream_starts_mid_command", pd_819[2:] + b"\x00" + ping + b"\x00"),
        command_stream12_case("command_stream_starts_at_a_command", pd_819 + b"\x00\x00" + ping + b"\x00"),
        command_stream12_case("command_stream_idle_data_bits_ignored",
                              b"\x1f" + pd_819 + b"\x15" + ping + b"\x0a" + pd_64 + b"\x1f"),
        command_stream12_case("command_stream_rejection_then_command",
                              b"\x00" + flagged(4, 4) + b"\x00" + ping + b"\x00"),
        command_stream12_case("command_stream_ends_inside_a_run", b"\x00" + ping + b"\x00" + pd_819),
        command_stream12_case("command_stream_all_idle", bytes(range(0x20)) * 2),
        # LEVER_THRESH among the others, one idle chunk apart; and started inside one.
        command_stream12_case("command_stream_lever_thresh_among_others",
                              b"\x00" + lever + b"\x00" + ping + b"\x00" + pd_819 + b"\x00"),
        command_stream12_case("command_stream_starts_mid_lever_thresh", lever[3:] + b"\x00" + lever + b"\x00"),
    ]
    counts = [len(c["expect"]["verdicts"]) for c in cases]
    assert counts == [1, 1, 3, 2, 1, 0, 3, 1], counts
    assert cases[6]["expect"]["verdicts"][0]["op"] == "LEVER_THRESH"
    return cases


def slow12_case(name: str, s: ref.SlowState) -> dict:
    words = [ref.slow_word(s, sub, version=V12) for sub in range(64)]
    assert ref.read_slow(words, version=V12) == s, f"{name}: a field does not fit its sub-slot"
    data = b"".join(w.to_bytes(2, "little") for w in words)
    return case(name, "slow", data, ref.slow_state_expect(s, version=V12))


def slow_state_v1_2(**fields) -> ref.SlowState:
    """A v1.2 slow-word state: every field zero, but for those given."""
    return slow_state(**{"reasons": (0,) * 16, **fields})


def slow_cases_v1_2() -> list[dict]:
    distinct = slow_state_v1_2(
        fw=(2, 3, 4), unit_id=0x89AB_CDEF, tick_to_sample_ns=0x0123, fir_delay_100ns=0x0045, bay_mv=(7400, 7210),
        power_bits=0x1A5, charge_pct=(81, 0xFF), temp_decic=-125, thresholds=((819, True), (2048, False)),
        ack={"opcode": 3, "check": 13, "result": 0, "accepted": 9}, amb_exponent=0xB, amb_mantissa=0xC_D0E1,
        amb_conv=0x7, booth_lockout_100us=37, nm_flags=0x0121, clip_flags=0x8280,
        reasons=(1, 0, 6, 2, 0, 3, 4, 5, 4, 0, 1, 2, 0, 6, 0, 3), lost_ticks=17, rejected=200,
        phantom_100ua=(48, 201), lever=(12345, 999, True))
    full = slow_state_v1_2(
        fw=(255, 255, 255), unit_id=0xFFFF_FFFF, tick_to_sample_ns=0xFFFF, fir_delay_100ns=0xFFFF,
        bay_mv=(0xFFFF, 0xFFFF), power_bits=0x1FF, charge_pct=(255, 255), temp_decic=-1,
        thresholds=((4095, True), (4095, True)), ack={"opcode": 31, "check": 31, "result": 3, "accepted": 15},
        amb_exponent=15, amb_mantissa=0xF_FFFF, amb_conv=15, booth_lockout_100us=0xFFFF, nm_flags=0xFFFF,
        clip_flags=0xFFFF, reasons=(15,) * 16, lost_ticks=255, rejected=255, phantom_100ua=(255, 255),
        lever=(32767, 32767, True))
    # Before any unit block or command: unit ID 0xFFFF_FFFF, no measured delay, charge unknown, the
    # hub's default PD thresholds (819) and the default lever pair (16384, 1638), each flagged as
    # the hub's default, and the default lockout, 50 (5.0 ms).
    defaults = slow_state_v1_2(
        fw=(1, 0, 0), unit_id=0xFFFF_FFFF, tick_to_sample_ns=0xFFFF, bay_mv=(7600, 0), power_bits=0x003,
        charge_pct=(0xFF, 0xFF), temp_decic=231, thresholds=((819, True), (819, True)), booth_lockout_100us=50,
        lever=(16384, 1638, True))
    by_command = slow_state_v1_2(
        fw=(1, 0, 0), unit_id=0x0000_0001, tick_to_sample_ns=180, bay_mv=(7600, 0), power_bits=0x003,
        charge_pct=(0xFF, 0xFF), temp_decic=231, thresholds=((819, False), (819, False)),
        ack={"opcode": 1, "check": 2, "result": 0, "accepted": 1}, booth_lockout_100us=50,
        lever=(16384, 1638, True))
    # Opcode 4 rejected as unknown (in v1.2, 3 is LEVER_THRESH) after five accepted commands.
    rejection = slow_state_v1_2(
        fw=(1, 2, 3), unit_id=0x0102_0304, tick_to_sample_ns=180, bay_mv=(6900, 7050), power_bits=0x177,
        charge_pct=(12, 40), temp_decic=-32768, thresholds=((0, False), (4095, False)),
        ack={"opcode": 4, "check": 4, "result": 2, "accepted": 5}, amb_exponent=3, amb_mantissa=0x0_1234,
        amb_conv=11, booth_lockout_100us=50, nm_flags=0x60, clip_flags=0x01,
        reasons=(0, 0, 0, 0, 0, 1, 2, 0) + (0,) * 8, lost_ticks=255, rejected=1, phantom_100ua=(255, 0),
        lever=(16384, 1638, True))
    lever_by_command = slow_state_v1_2(
        fw=(1, 0, 0), unit_id=0x0000_0001, booth_lockout_100us=50, lever=(16384, 1638, False),
        ack={"opcode": 3, "check": 13, "result": 0, "accepted": 1})
    cases = [
        slow12_case("slow_distinct_fields", distinct),
        slow12_case("slow_all_zero", slow_state_v1_2()),
        slow12_case("slow_every_field_full", full),
        slow12_case("slow_defaults_no_unit_block", defaults),
        slow12_case("slow_threshold_819_set_by_command", by_command),
        slow12_case("slow_after_a_rejection", rejection),
        slow12_case("slow_lockout_50_the_default", slow_state_v1_2(booth_lockout_100us=50)),
        slow12_case("slow_lockout_1", slow_state_v1_2(booth_lockout_100us=1)),
        slow12_case("slow_lockout_1000", slow_state_v1_2(booth_lockout_100us=1000)),
        slow12_case("slow_lever_defaults", slow_state_v1_2(booth_lockout_100us=50, lever=(16384, 1638, True))),
        slow12_case("slow_lever_16384_1638_set_by_command", lever_by_command),
        slow12_case("slow_channel_8_not_measured_absent",
                    slow_state_v1_2(nm_flags=0x0100, reasons=(0,) * 8 + (1,) + (0,) * 7)),
        slow12_case("slow_channel_8_not_measured_supply_fault",
                    slow_state_v1_2(nm_flags=0x0100, reasons=(0,) * 8 + (2,) + (0,) * 7)),
        slow12_case("slow_channel_8_not_measured_adc_fault",
                    slow_state_v1_2(nm_flags=0x0100, reasons=(0,) * 8 + (4,) + (0,) * 7)),
        slow12_case("slow_channel_8_clipped", slow_state_v1_2(clip_flags=0x0100)),
    ]
    w = {c["name"]: [int.from_bytes(bytes.fromhex(c["hex"])[2 * k : 2 * k + 2], "little") for k in range(64)]
         for c in cases}
    # §8.7's words for the distinct state, worked out by hand (as in firmware/link/tests/slow.rs).
    want = [0x1202, 0x0304, 0xCDEF, 0x89AB, 0x0123, 0x0045, 0x1CE8, 0x1C2A, 0x01A5, 0xFF51, 0xFF83, 0x8333,
            0x0800, 0x1B49, 0xD0E1, 0x00BC, 0x0007, 0x0025, 0, 0x8021, 0x2601, 0x5430, 0xC811, 0xC930,
            0xB039, 0x03E7, 0x8201, 0x2104, 0x3060] + [0] * 35
    assert w["slow_distinct_fields"] == want
    assert w["slow_all_zero"] == [0x1200] + [0] * 63
    assert [w[f"slow_lockout_{n}"][17] for n in ("50_the_default", "1", "1000")] == [50, 1, 1000]
    assert w["slow_lever_defaults"][24:26] == [0xC000, 0x0666]
    assert w["slow_lever_16384_1638_set_by_command"][24:26] == [0x4000, 0x0666]
    assert w["slow_channel_8_not_measured_absent"][26:28] == [0x0001, 0x0001]
    assert w["slow_channel_8_not_measured_supply_fault"][27] == 0x0002
    assert w["slow_channel_8_not_measured_adc_fault"][27] == 0x0004
    assert w["slow_channel_8_clipped"][26] == 0x0100
    for name, words in w.items():
        assert words[0] >> 8 == 0x12, name
        assert words[18] == 0 and words[29:] == [0] * 35, name
    return cases


def debounce_case(name: str, lockout: int, raws: list, threshold: int = 16384, hysteresis: int = 1638,
                  lever_thresh_at: list = ()) -> dict:
    """Booth readings frame by frame from a hub just started, and the hub's word and channel 8's
    not-measured cause in each."""
    data = b"".join(ref.encode_booth_raw(*r) for r in raws)
    assert ref.decode_booth_raws(data) == [tuple(r) for r in raws]
    words, lever_nm = ref.debounce(lockout, threshold, hysteresis, raws, lever_thresh_at)
    return case(name, "debounce", data, {
        "lockout_100us": lockout,
        "threshold": threshold,
        "hysteresis": hysteresis,
        "lever_thresh_at": [{"frame": f, "threshold": t, "hysteresis": h} for f, t, h in lever_thresh_at],
        "words": words,
        "lever_nm": lever_nm,
    })


def booth(code: int | None = 0, button: bool = False, lever_present: bool = True, button_present: bool = True,
          supply_ok: bool = True) -> tuple:
    """One frame's booth readings: a resting lever and an open button, both plugged in, by default."""
    return (code, button, lever_present, button_present, supply_ok)


def debounce_cases() -> list[dict]:
    """At lockout 1 (0.1 ms, N = 5 frames) but for one case at the default (0: 5.0 ms, 250 frames).
    A hub just started holds both inputs not measured until they have read good for a lockout
    (frames 0-3 here); they clear at frame 4, and clearing starts a lockout of its own (§8.8), so
    the first reading after it is at frame 9. Each case lets the hub settle for frames 0-9 and
    begins at frame 10."""
    rest = [booth()] * 10
    up = lambda **kw: booth(**kw)  # noqa: E731
    pressed_btn = up(button=True)

    def frames(*runs: tuple[int, tuple]) -> list:
        return [r for count, r in runs for _ in range(count)]

    lever_ramp = [0, 14000, 15000, 16000, 16383, 16384, 17000, 18000, 17000, 16000, 15000, 14747, 14746, 14000, 0, 0]
    cases = [
        debounce_case("debounce_button_press_and_release", 1, rest + frames((10, pressed_btn), (10, booth()))),
        # Closed at 10, open at 11, closed at 12, open at 13, closed from 14: one press, held.
        debounce_case("debounce_button_bounce_within_the_lockout", 1,
                      rest + [pressed_btn, booth(), pressed_btn, booth()] + frames((10, pressed_btn), (10, booth()))),
        # Closed for two frames: pressed at 10, released at 10 + N = 15.
        debounce_case("debounce_button_press_shorter_than_the_lockout", 1,
                      rest + frames((2, pressed_btn), (10, booth()))),
        # Closed at 10, open from exactly 10 + N = 15: released at 15; open from 16: released at 16.
        debounce_case("debounce_button_release_at_exactly_k_plus_n", 1,
                      rest + frames((5, pressed_btn), (10, booth()))),
        debounce_case("debounce_button_release_just_after_the_lockout", 1,
                      rest + frames((6, pressed_btn), (10, booth()))),
        # The position ramped up through the threshold and back: pressed at the first code at or
        # above 16384 (frame 15), released at the first at or below 16384 - 1638 = 14746 (frame 22).
        debounce_case("debounce_lever_ramp_through_the_threshold_and_back", 1,
                      rest + [up(code=c) for c in lever_ramp]),
        # Pressed at 17000, then every code strictly inside the band (14747-16383) for 20 frames.
        debounce_case("debounce_lever_wobbling_inside_the_band", 1,
                      rest + [up(code=17000)] + [up(code=(14747, 16383, 15500, 16000)[k % 4]) for k in range(20)]),
        # Pressed at 10; below the clearing level at 11, above the threshold again from 12, all
        # within the lockout: one press, held.
        debounce_case("debounce_lever_recrossing_within_the_lockout", 1,
                      rest + [up(code=17000), up(code=10000)] + frames((15, up(code=17000)))),
        # 12000 is released under the defaults; LEVER_THRESH(10000, 500) from frame 20 presses it;
        # the defaults again from frame 30 release it (12000 <= 16384 - 1638).
        debounce_case("debounce_lever_thresh_taking_effect_mid_stream", 1, rest + frames((25, up(code=12000))),
                      lever_thresh_at=[(20, 10000, 500), (30, 16384, 1638)]),
        # Pressed at 10, then the plug pulled at 15: not measured at once, state 0, cause absent.
        debounce_case("debounce_lever_plug_pulled_while_pressed", 1,
                      rest + frames((5, up(code=20000)), (8, up(code=20000, lever_present=False)))),
        # Absent until 8; the presence pin bounces (present 8, open 9, present 10, open 11), then
        # holds from 12: not measured through 11 + N - 1 = 15, measured (released) at 16.
        debounce_case("debounce_lever_plug_pushed_home_bouncing", 1,
                      frames((8, up(lever_present=False))) + [up(), up(lever_present=False), up(),
                                                              up(lever_present=False)] + frames((10, up()))),
        # Both pressed at 10; the supply faults at 15-17: both not measured from 15, cleared at
        # 17 + N = 22, both pressed again then.
        debounce_case("debounce_supply_fault_sets_both", 1,
                      rest + frames((5, up(code=20000, button=True)), (3, up(code=20000, button=True, supply_ok=False)),
                                    (10, up(code=20000, button=True)))),
        # No reading on channel 8 at 15, 17 and 18: not measured in those frames alone.
        debounce_case("debounce_lever_no_reading", 1,
                      rest + frames((5, up(code=20000)), (1, up(code=None)), (1, up(code=20000)), (2, up(code=None)),
                                    (8, up(code=20000)))),
        # Absent at 10-12 with the position above the threshold throughout: pressed at 12 + N = 17,
        # the frame it clears.
        debounce_case("debounce_lever_remeasured_above_the_threshold", 1,
                      rest + frames((3, up(code=20000, lever_present=False)), (10, up(code=20000)))),
        # The lever pressed at 10 and let go at 13 (released at 15, its lockout's end); the button
        # pressed at 12, then unplugged at 17 while pressed, back at 23 open (measured at 27).
        debounce_case("debounce_inputs_debounce_independently", 1,
                      rest + [up(code=20000), up(code=20000), up(code=20000, button=True)]
                      + frames((4, up(code=0, button=True)), (6, up(code=0, button=True, button_present=False)),
                               (8, up(code=0)))),
        # The button unplugged while closed at 10, back from 11: measured (pressed) at 15, which
        # starts a lockout; opened from 16, it is released at 15 + N = 20, not at 16.
        debounce_case("debounce_button_measured_again_starts_a_lockout", 1,
                      rest + [up(button=True, button_present=False)] + frames((5, pressed_btn), (10, booth()))),
        # The default lockout, 250 frames: not measured through 248, measured at 249, read again
        # from 499; pressed at 500 for 10 frames: released at 500 + 250 = 750.
        debounce_case("debounce_default_lockout_250_frames", 0,
                      frames((500, booth()), (10, pressed_btn), (260, booth()))),
    ]
    e = {c["name"]: c["expect"] for c in cases}

    def changes(name: str) -> list[tuple[int, int]]:
        """The frames where the word changes, and the word from each, after frame 0's."""
        words = e[name]["words"]
        return [(f, w) for f, w in enumerate(words) if f == 0 or words[f - 1] != w]

    start = [(0, 0x0300), (4, 0)]
    # Worked out by hand from §5.6 and §8.8, frame by frame.
    assert changes("debounce_button_press_and_release") == start + [(10, 2), (20, 0)]
    assert changes("debounce_button_bounce_within_the_lockout") == start + [(10, 2), (24, 0)]
    assert changes("debounce_button_press_shorter_than_the_lockout") == start + [(10, 2), (15, 0)]
    assert changes("debounce_button_measured_again_starts_a_lockout") == start + [(10, 0x0200), (15, 2), (20, 0)]
    assert changes("debounce_button_release_at_exactly_k_plus_n") == start + [(10, 2), (15, 0)]
    assert changes("debounce_button_release_just_after_the_lockout") == start + [(10, 2), (16, 0)]
    assert changes("debounce_lever_ramp_through_the_threshold_and_back") == start + [(15, 1), (22, 0)]
    assert changes("debounce_lever_wobbling_inside_the_band") == start + [(10, 1)]
    assert changes("debounce_lever_recrossing_within_the_lockout") == start + [(10, 1)]
    assert changes("debounce_lever_thresh_taking_effect_mid_stream") == start + [(20, 1), (30, 0)]
    assert changes("debounce_lever_plug_pulled_while_pressed") == start + [(10, 1), (15, 0x0100)]
    assert changes("debounce_lever_plug_pushed_home_bouncing") == [(0, 0x0300), (4, 0x0100), (16, 0)]
    assert changes("debounce_supply_fault_sets_both") == start + [(10, 3), (15, 0x0300), (22, 3)]
    assert changes("debounce_lever_no_reading") == start + [(10, 1), (15, 0x0100), (16, 1), (17, 0x0100), (19, 1)]
    assert changes("debounce_lever_remeasured_above_the_threshold") == start + [(10, 0x0100), (17, 1)]
    assert changes("debounce_inputs_debounce_independently") == start + [(10, 1), (12, 3), (15, 2), (17, 0x0200),
                                                                         (27, 0)]
    assert changes("debounce_default_lockout_250_frames") == [(0, 0x0300), (249, 0), (500, 2), (750, 0)]
    nm = {name: x["lever_nm"] for name, x in e.items()}
    assert nm["debounce_lever_plug_pulled_while_pressed"][15:] == ["absent"] * 8
    assert nm["debounce_supply_fault_sets_both"][14:23] == [None] + ["supply_fault"] * 7 + [None]
    assert nm["debounce_lever_no_reading"][15:20] == ["no_reading", None, "no_reading", "no_reading", None]
    assert nm["debounce_lever_plug_pushed_home_bouncing"] == ["absent"] * 16 + [None] * 6
    assert nm["debounce_default_lockout_250_frames"][:250] == ["absent"] * 249 + [None]
    for x in e.values():  # bit 8 is set in exactly the frames channel 8 is not measured, bit 0 then 0
        assert [w >> 8 & 1 == 1 for w in x["words"]] == [c is not None for c in x["lever_nm"]]
        assert all(w & 0x0101 != 0x0101 and w & 0x0202 != 0x0202 and not w & ~ref.DEFINED_BITS for w in x["words"])
    return cases


def all_cases_v1_2() -> list[dict]:
    return (crc_cases_v1_2() + tick_cases() + frame_cases_v1_2() + stream_cases_v1_2() + command_cases_v1_2()
            + command_stream_cases_v1_2() + slow_cases_v1_2() + debounce_cases())


# ==================================================================================================
# Format v1.3: v1.2 with new slow words, SLOW_BUS and the rule for versions (§8.8).
# ==================================================================================================
def unchanged_cases_v1_3() -> list[dict]:
    """v1.2's cases of the kinds v1.3 does not touch: the same bytes, judged as v1.3, mean the same."""
    cases = crc_cases_v1_2() + tick_cases() + frame_cases_v1_2() + stream_cases_v1_2() + debounce_cases()
    for c in cases:
        data = bytes.fromhex(c["hex"])
        if c["kind"] == "frame":
            assert ref.decode_frame(data, version=V13) == c["expect"], c["name"]
        elif c["kind"] == "stream":
            assert ref.receive(data, version=V13) == c["expect"], c["name"]
    return cases


def version_case(name: str, byte: int) -> dict:
    """A frame of counter 0, so its slow word is sub-slot 0: the version, and firmware major 1."""
    frame = frame12(0, 0, TASK_1_CHANNELS + [0], byte << 8 | 1)
    assert ref.decode_frame(frame, version=V13)["ok"], name  # a good frame, whatever version it states
    return case(name, "version", frame, ref.version_accepted(byte))


def version_cases() -> list[dict]:
    cases = [
        version_case("version_1_2_accepted", 0x12), version_case("version_1_3_accepted", 0x13),
        version_case("version_1_4_a_later_minor_accepted", 0x14), version_case("version_1_15_accepted", 0x1F),
        version_case("version_0x01_the_old_form_refused", 0x01), version_case("version_0x00_refused", 0x00),
        version_case("version_0x03_major_0_refused", 0x03), version_case("version_1_0_refused", 0x10),
        version_case("version_1_1_refused", 0x11), version_case("version_2_0_refused", 0x20),
        version_case("version_2_2_refused", 0x22), version_case("version_2_3_refused", 0x23),
        version_case("version_15_15_refused", 0xFF),
    ]
    assert [c["expect"]["accepted"] for c in cases] == [True] * 4 + [False] * 9
    return cases


def slow_bus(mode: int, seconds: int) -> bytes:
    return ref.encode_command({"op": "SLOW_BUS", "mode": mode, "seconds": seconds}, version=V13)


def command_cases_v1_3() -> list[dict]:
    cases = []
    for c in command_cases_v1_2():
        data = bytes.fromhex(c["hex"])
        if data[0] & 0x1F != 4:  # opcode 4 has a meaning now: its own cases follow
            assert ref.judge_command(data, version=V13) == c["expect"], c["name"]
            cases.append(c)
    new = [
        ("command_slow_bus_light_only_90_s", slow_bus(2, 90)),
        ("command_slow_bus_stopped_90_s", slow_bus(3, 90)),
        ("command_slow_bus_stopped_255_s", slow_bus(3, 255)),
        ("command_slow_bus_stopped_0_s", slow_bus(3, 0)),
        ("command_slow_bus_normal", slow_bus(1, 0)),
        ("command_slow_bus_normal_its_seconds_ignored", slow_bus(1, 200)),
        ("command_slow_bus_mode_0", flagged(4, 0, 5, 9)),
        ("command_slow_bus_wrong_check", slow_bus(3, 90)[:-1] + flagged(0)),
        ("command_slow_bus_1_payload_chunk", flagged(4, 24, 28)),
        ("command_slow_bus_3_payload_chunks", flagged(4, 0, 26, 26, 24)),
        ("command_slow_bus_alone", flagged(4)),
        ("command_opcode_5", flagged(5, 5)),
        ("command_opcode_5_slow_bus_length", flagged(5, 26, 26, 25)),
    ]
    cases += [case(n, "command", run, ref.judge_command(run, version=V13)) for n, run in new]
    e = {c["name"]: c for c in cases}
    # Worked out by hand: 3 << 8 | 90 = 858 = 26 * 32 + 26; the check (4 + 26 + 26) mod 32 = 24.
    assert e["command_slow_bus_stopped_90_s"]["hex"] == "243a3a38"
    assert e["command_slow_bus_normal_its_seconds_ignored"]["hex"] == "242e283a"  # 456 = 14 * 32 + 8; 26
    assert e["command_slow_bus_light_only_90_s"]["hex"] == "24323a30"  # 602 = 18 * 32 + 26; 48 mod 32 = 16
    assert [e[n]["expect"].get("why") for n, _ in new] == [None] * 6 + ["bad_check"] * 2 + ["bad_length"] * 3 + [
        "unknown_opcode"] * 2
    return cases


def command_stream_cases_v1_3() -> list[dict]:
    cases = []
    for c in command_stream_cases_v1_2():
        if c["name"] == "command_stream_rejection_then_command":  # its rejected opcode was 4
            c = {**c, "hex": (b"\x00" + flagged(5, 5) + b"\x00\x22\x22\x00").hex()}
        chunks = bytes.fromhex(c["hex"])
        cases.append(case(c["name"], "command_stream", chunks, {"verdicts": ref.read_commands(chunks, version=V13)}))
    ping = ref.encode_command({"op": "PING"}, version=V13)
    chunks = b"\x00" + slow_bus(3, 90) + b"\x00" + ping + b"\x00" + slow_bus(1, 0) + b"\x00"
    cases.append(case("command_stream_slow_bus_among_others", "command_stream", chunks,
                      {"verdicts": ref.read_commands(chunks, version=V13)}))
    assert [len(c["expect"]["verdicts"]) for c in cases] == [1, 1, 3, 2, 1, 0, 3, 1, 3]
    return cases


def slow13_case(name: str, s: ref.SlowState) -> dict:
    words = [ref.slow_word(s, sub, version=V13) for sub in range(64)]
    assert ref.read_slow(words, version=V13) == s, f"{name}: a field does not fit its sub-slot"
    return case(name, "slow", b"".join(w.to_bytes(2, "little") for w in words), ref.slow_state_expect(s, version=V13))


def climate(**fields) -> ref.Climate:
    """A running hub's climate words, everything measured, but for the fields given."""
    return ref.Climate(**{**dict(
        bus_mode=1, bus_seconds=0, temp_centic=2215, rh_centipct=4480, air_count=17, air_age_s=0, air_reasons=(0, 0),
        switches=(ref.Switch(1, 0, 3, 200), ref.Switch(2, 0, 0, 100))), **fields})


def slow_cases_v1_3() -> list[dict]:
    """v1.2's states with no climate, then each new word measured and not measured."""
    cases = []
    for c in slow_cases_v1_2():
        s = ref.slow_state_from_expect(c["expect"], version=V12)
        cases.append(slow13_case(c["name"], s))
    s = lambda **f: slow_state_v1_2(fw=(1, 0, 0), climate=climate(**f))  # noqa: E731
    air_nm = lambda reason, **f: s(temp_centic=NM, rh_centipct=NM, air_reasons=(reason, reason), **f)  # noqa: E731
    door = lambda state, reason=0, openings=3, count=200: s(  # noqa: E731
        switches=(ref.Switch(state, reason, openings, count), ref.Switch(2, 0, 0, 100)))
    spare = lambda state, reason=0, openings=9, count=254: s(  # noqa: E731
        switches=(ref.Switch(1, 0, 3, 200), ref.Switch(state, reason, openings, count)))
    never = ref.Switch(15, 1, 0, 0xFF)
    reasons = {1: "absent", 2: "fault", 3: "stale", 7: "bus_stopped"}
    states = {1: "closed", 2: "open", 3: "cut", 4: "shorted", 5: "not_known"}
    new = [
        ("slow_climate_measured", s()),
        ("slow_climate_every_field_full", s(
            bus_mode=3, bus_seconds=255, temp_centic=-1, rh_centipct=-1, air_count=255, air_age_s=255,
            air_reasons=(15, 15), switches=(ref.Switch(15, 15, 255, 255),) * 2)),
        ("slow_climate_none_since_start", s(
            temp_centic=NM, rh_centipct=NM, air_count=0xFF, air_age_s=0xFF, air_reasons=(1, 1),
            switches=(never, never))),
        ("slow_temperature_0", s(temp_centic=0)),
        ("slow_temperature_50", s(temp_centic=5000)),
        ("slow_humidity_below_0", s(rh_centipct=-120)),
        ("slow_humidity_above_100", s(rh_centipct=10110)),
        ("slow_air_age_254", air_nm(3, air_age_s=254)),
        *((f"slow_air_not_measured_{why}", air_nm(k, air_age_s=5)) for k, why in {**reasons, 8: "implausible"}.items()),
        *((f"slow_door_{name}", door(k)) for k, name in states.items()),
        *((f"slow_door_not_measured_{why}", door(15, k)) for k, why in reasons.items()),
        *((f"slow_spare_{name}", spare(k)) for k, name in states.items()),
        *((f"slow_spare_not_measured_{why}", spare(15, k)) for k, why in reasons.items()),
        ("slow_bus_light_only_90_s", s(bus_mode=2, bus_seconds=90)),
        ("slow_bus_stopped_90_s", s(bus_mode=3, bus_seconds=90)),
        ("slow_bus_not_known", s(bus_mode=0)),
    ]
    cases += [slow13_case(n, x) for n, x in new]
    w = {c["name"]: [int.from_bytes(bytes.fromhex(c["hex"])[2 * k : 2 * k + 2], "little") for k in range(64)]
         for c in cases}
    words = lambda name: [w[name][k] for k in ref.CLIMATE_SUBS]  # noqa: E731
    # Worked out by hand from §8.7's table.
    assert words("slow_climate_measured") == [0x0100, 2215, 4480, 0x0011, 0x0000, 0x0301, 0x0002, 0x64C8]
    assert words("slow_climate_none_since_start") == [0x0100, 0x8000, 0x8000, 0xFFFF, 0x0011, 0x001F, 0x001F, 0xFFFF]
    assert words("slow_climate_every_field_full") == [0x03FF, 0xFFFF, 0xFFFF, 0xFFFF, 0x00FF, 0xFFFF, 0xFFFF, 0xFFFF]
    assert words("slow_bus_stopped_90_s")[0] == 0x035A and words("slow_bus_not_known")[0] == 0x8000
    assert w["slow_air_not_measured_implausible"][32] == 0x0088
    for name, x in w.items():
        assert x[0] >> 8 == 0x13 and x[36:] == [0] * 28, name
    return cases


def all_cases_v1_3() -> list[dict]:
    return (unchanged_cases_v1_3() + version_cases() + command_cases_v1_3() + command_stream_cases_v1_3()
            + slow_cases_v1_3())


ALL_CASES = {"1.1": all_cases_v1_1, "1.2": all_cases_v1_2, "1.3": all_cases_v1_3}


def all_cases(version: str) -> list[dict]:
    return ALL_CASES[version]()


def render(version: str) -> str:
    """cases.json's text: a JSON list, one case a line, keys in a fixed order."""
    lines = [json.dumps(c, separators=(", ", ": ")) for c in all_cases(version)]
    return "[\n" + ",\n".join(lines) + "\n]\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="change nothing; exit 1 if not current")
    args = parser.parse_args()
    status = 0
    for version, out in OUTS.items():
        text = render(version)
        current = out.read_text(encoding="utf-8") if out.exists() else None
        name = out.relative_to(ROOT)
        if args.check:
            if text != current:
                print(f"{name} is not current: run tools/make_golden.py")
                status = 1
            else:
                print(f"{name} is current")
        elif text == current:
            print(f"{name} unchanged")
        else:
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            print(f"wrote {name}: {len(all_cases(version))} cases")
    return status


if __name__ == "__main__":
    sys.exit(main())
