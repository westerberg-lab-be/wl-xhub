"""Write the link's golden files, golden/link-v1.1/cases.json, from the Python reference.

    python3 tools/make_golden.py           # write cases.json (says whether a byte changed)
    python3 tools/make_golden.py --check   # change nothing; exit 1 if cases.json is not current

Every case is computed by `tools/linkref.py` (written from the design's §8 alone) from the fixed
inputs below: no randomness, no clock, no file but this one and the reference, so a rerun writes
the same bytes. Each case is `{"name", "kind", "hex", "expect"}`; golden/link-v1.1/README.md says
what each kind means and how a decoder is held to it. The set is complete for format v1.1; it
changes only with a new format version, in a new folder.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import linkref as ref

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "golden" / "link-v1.1" / "cases.json"

# The plan's Task 1 frame, written out there by hand; the reference must give the same bytes.
TASK_1_HEX = "a5170800000100ffffff7f6786008064009cff0001a99f"
TASK_1_CHANNELS = [0, 1, -1, 32767, -31129, -32768, 100, -100]
NM = ref.NOT_MEASURED


def frame_holding_a5() -> bytes:
    """A good frame whose channel bytes, seq and slow word hold 0xA5 (seq 0xA5 is counter 41,
    frame_lo 1); n_ch cannot be 0xA5 in a good frame."""
    return ref.encode_frame(41, 1, [-23131, 165, -23296, 0, 1, 2, 3, 4], 0xA5A5)


def case(name: str, kind: str, data: bytes, expect: dict) -> dict:
    return {"name": name, "kind": kind, "hex": data.hex(), "expect": expect}


def frame_case(name: str, data: bytes) -> dict:
    return case(name, "frame", data, ref.decode_frame(data))


def stream_case(name: str, data: bytes) -> dict:
    return case(name, "stream", data, ref.receive(data))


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
    task1 = ref.encode_frame(5, 3, TASK_1_CHANNELS, 0x0100)
    assert task1.hex() == TASK_1_HEX, "the reference does not give the plan's Task 1 frame"

    n16 = [-31129, 32767, 0, 1, -1, 1000, -1000, 12345, 8, 9, -10, 11, -12, 13, NM, 32767]

    crc_flipped = bytearray(task1)
    crc_flipped[22] ^= 0x01  # bit 0 of the CRC's high byte
    data_flipped = bytearray(task1)
    data_flipped[9] ^= 0x10  # one bit of channel 3

    return [
        frame_case("frame_task_1", task1),
        frame_case("frame_all_not_measured", ref.encode_frame(63, 2, [NM] * 8, 0x00FF)),
        frame_case("frame_n_ch_16", ref.encode_frame(0, 0, n16, 0x1234)),
        frame_case("frame_payload_holds_a5", frame_holding_a5()),
        frame_case("frame_n_ch_0", ref.encode_frame(2, 1, [], 0x0000)),
        frame_case("frame_n_ch_7", ref.encode_frame(1, 1, TASK_1_CHANNELS[:7], 0x0100)),
        frame_case("frame_n_ch_17", ref.encode_frame(1, 1, TASK_1_CHANNELS * 2 + [7], 0x0100)),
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
        data = ref.encode_frame(counter % 64, counter % 4, channels, 0x0100 + counter)
        assert ref.SYNC not in data[1:], counter
        return data

    a, b, c, d = frame(6), frame(7), frame(8), frame(9)
    main = idle * 8 + a + b + c[:12] + d  # no idle after the cut frame (preflight F5c)

    # A cut frame whose channel 0 is 0x00A5: scanning its bytes again meets a false sync, whose
    # "n_ch" (channel 1's low byte, 2) is refused at once; the good frame behind is still found.
    cut = ref.encode_frame(10, 2, [0x00A5, 0x0302, 0, 0, 0, 0, 0, 0], 0x0000)[:9]
    bad17 = ref.encode_frame(11, 3, [0x0102 * (k + 1) for k in range(17)], 0x0000)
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
    return case(name, "command", run, ref.judge_command(run))


def flagged(*values: int) -> bytes:
    """A run of flagged chunks with these 5-bit data values."""
    return bytes(ref.FLAG | v for v in values)


def command_cases() -> list[dict]:
    """One run of flagged chunks each, with the hub's verdict when idle chunks surround it."""
    pd = lambda pd1, pd2: ref.encode_command({"op": "PD_THRESH", "pd1": pd1, "pd2": pd2})  # noqa: E731
    ping = ref.encode_command({"op": "PING"})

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
    return case(name, "command_stream", chunks, {"verdicts": ref.read_commands(chunks)})


def command_stream_cases() -> list[dict]:
    """Tick chunks from power-up (a fresh parser), with every verdict the hub gives."""
    pd_819 = ref.encode_command({"op": "PD_THRESH", "pd1": 819, "pd2": 819})
    ping = ref.encode_command({"op": "PING"})
    pd_64 = ref.encode_command({"op": "PD_THRESH", "pd1": 64, "pd2": 0})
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
    words = [ref.slow_word(s, sub) for sub in range(64)]
    assert ref.read_slow(words) == s, f"{name}: a field does not fit its sub-slot"
    data = b"".join(w.to_bytes(2, "little") for w in words)
    return case(name, "slow", data, ref.slow_state_expect(s))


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


def all_cases() -> list[dict]:
    return (crc_cases() + tick_cases() + frame_cases() + stream_cases() + command_cases() + command_stream_cases()
            + slow_cases())


def render() -> str:
    """cases.json's text: a JSON list, one case a line, keys in a fixed order."""
    lines = [json.dumps(c, separators=(", ", ": ")) for c in all_cases()]
    return "[\n" + ",\n".join(lines) + "\n]\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="change nothing; exit 1 if not current")
    args = parser.parse_args()
    text = render()
    current = OUT.read_text(encoding="utf-8") if OUT.exists() else None
    if args.check:
        if text != current:
            print(f"{OUT.relative_to(ROOT)} is not current: run tools/make_golden.py")
            return 1
        print(f"{OUT.relative_to(ROOT)} is current")
        return 0
    if text == current:
        print(f"{OUT.relative_to(ROOT)} unchanged")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}: {len(all_cases())} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
