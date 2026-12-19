"""Write the link's golden files, golden/link-v1.1/cases.json, from the Python reference.

    python3 tools/make_golden.py           # write cases.json (says whether a byte changed)
    python3 tools/make_golden.py --check   # change nothing; exit 1 if cases.json is not current

Every case is computed by `tools/linkref.py` (written from the design's §8 alone) from the fixed
inputs below: no randomness, no clock, no file but this one and the reference, so a rerun writes
the same bytes. Each case is `{"name", "kind", "hex", "expect"}`; golden/link-v1.1/README.md says
what each kind means and how a decoder is held to it. The file changes only with a new format
version (a new folder) or a case added to this one before wl-sync copies it.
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
    return case(name, "stream", data, {"results": ref.receive(data)})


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
    assert oks["stream_idle_two_frames_cut_frame_good"] == [True, True, False, True]
    assert oks["stream_payload_holds_a5"] == [True]
    assert oks["stream_cut_frame_holding_a5_then_good"] == [False, False, True]
    assert oks["stream_n_ch_17_then_good"] == [False, True]
    assert oks["stream_stray_sync_before_frame"] == [False, True]
    assert oks["stream_n_ch_8_16_8"] == [True, True, True]
    assert oks["stream_ends_mid_frame"] == [True]
    return cases


def all_cases() -> list[dict]:
    return crc_cases() + tick_cases() + frame_cases() + stream_cases()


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
