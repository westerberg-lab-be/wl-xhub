"""Write and read the hub's unit block: 32 bytes in its flash holding what was measured on that
one unit (the plan's Call 9). The firmware reads it at start (`firmware/core/src/unit.rs`,
`UnitBlock::from_bytes`); this is the writer the bring-up tasks use: Task 18 gives the unit its
ID, Task 20 its Shook calibration, Task 22 its tick-to-sample delay (L2).

The layout, written from Call 9 and mirroring `UnitBlock::to_bytes`; every value little-endian:

    bytes  0-3   b"XHUB", the magic
    byte   4     the layout version, 1
    byte   5     0
    bytes  6-9   the unit ID, u32; never 0xFFFFFFFF ("no valid unit block" in the slow word)
    bytes 10-11  the Shook's raw ADC code at 0.125 V, i16
    bytes 12-13  the Shook's raw ADC code at 4.000 V, i16 (819 and 26214 until calibrated)
    bytes 14-15  the tick-to-sample delay, ns, u16; 0xFFFF = not yet measured
    bytes 16-29  0, reserved
    bytes 30-31  CRC-16/IBM-3740 of bytes 0-29 (binascii.crc_hqx from 0xFFFF; the link's CRC)

The firmware refuses a block whose CRC, magic, version or reserved bytes are wrong, whose unit ID
is 0xFFFFFFFF, or whose Shook points are not each within 1638 codes (0.25 V) of 819 and 26214;
this writer refuses to make one. `tests/fixtures/unit-block.json` holds blocks it wrote, which the
Rust must read and write byte for byte (`firmware/core/tests/unit.rs`).

Usage:
    python3 tools/unit_block.py write --unit-id 1 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --shook 830 26180 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --delay-ns 240 --out unit-1.bin
    python3 tools/unit_block.py read unit-1.bin

Where the 32 bytes go in flash, and how they get there, is the hub firmware's (Task 16).
"""

import argparse
import binascii
import struct
import sys
from pathlib import Path

SIZE = 32
MAGIC = b"XHUB"
LAYOUT_VERSION = 1
NO_UNIT_ID = 0xFFFF_FFFF
DELAY_NOT_MEASURED = 0xFFFF
# The codes 0.125 V and 4.000 V are sent as, round(V × 32768 / 5), and how far a raw point may be
# from each (0.25 V): firmware/core/src/shook.rs.
CODE_0V125 = 819
CODE_4V000 = 26214
POINT_TOLERANCE = 1638
IDENTITY = (CODE_0V125, CODE_4V000)

# magic, version, zero, unit ID, raw at 0.125 V, raw at 4.000 V, delay, 14 reserved bytes
_FIELDS = struct.Struct("<4sBBIhhH14x")
assert _FIELDS.size == SIZE - 2


def crc16(data):
    """CRC-16/IBM-3740: polynomial 0x1021, init 0xFFFF, not reflected, no final XOR."""
    return binascii.crc_hqx(data, 0xFFFF)


def plausible(raw_0v125, raw_4v000):
    """Whether two raw Shook points make a calibration (each within 0.25 V of its code)."""
    return abs(raw_0v125 - CODE_0V125) <= POINT_TOLERANCE and abs(raw_4v000 - CODE_4V000) <= POINT_TOLERANCE


def to_bytes(unit_id, shook=IDENTITY, tick_to_sample_ns=DELAY_NOT_MEASURED):
    """The 32 bytes of a unit block. Raises ValueError for a block the firmware would refuse."""
    if not 0 <= unit_id < NO_UNIT_ID:
        raise ValueError(f"unit ID {unit_id}: must be 0 to 0xFFFFFFFE (0xFFFFFFFF means no block)")
    r0, r1 = shook
    if not plausible(r0, r1):
        raise ValueError(
            f"Shook points ({r0}, {r1}): each must be within {POINT_TOLERANCE} codes (0.25 V) of "
            f"({CODE_0V125}, {CODE_4V000}), the codes of 0.125 V and 4.000 V"
        )
    if not 0 <= tick_to_sample_ns <= 0xFFFF:
        raise ValueError(f"delay {tick_to_sample_ns} ns: must be 0 to 65535 (65535 = not measured)")
    body = _FIELDS.pack(MAGIC, LAYOUT_VERSION, 0, unit_id, r0, r1, tick_to_sample_ns)
    return body + struct.pack("<H", crc16(body))


def from_bytes(data):
    """The fields of a unit block as a dict, or None where the firmware would find no block."""
    data = bytes(data)
    if len(data) != SIZE:
        return None
    body, (crc,) = data[:-2], struct.unpack("<H", data[-2:])
    if crc != crc16(body) or any(body[16:]):
        return None
    magic, version, zero, unit_id, r0, r1, delay = _FIELDS.unpack(body)
    if magic != MAGIC or version != LAYOUT_VERSION or zero != 0:
        return None
    if unit_id == NO_UNIT_ID or not plausible(r0, r1):
        return None
    return {"unit_id": unit_id, "shook": [r0, r1], "tick_to_sample_ns": delay}


def describe(fields):
    r0, r1 = fields["shook"]
    delay = fields["tick_to_sample_ns"]
    shook = "uncalibrated" if (r0, r1) == IDENTITY else f"raw {r0} at 0.125 V, {r1} at 4.000 V"
    delay = "not yet measured" if delay == DELAY_NOT_MEASURED else f"{delay} ns"
    return f"unit ID {fields['unit_id']} (0x{fields['unit_id']:08X}); Shook {shook}; tick-to-sample delay {delay}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write", help="write a unit block")
    w.add_argument("--base", type=Path, help="start from this block's fields")
    w.add_argument("--unit-id", type=lambda s: int(s, 0))
    w.add_argument("--shook", type=int, nargs=2, metavar=("RAW_0V125", "RAW_4V000"))
    w.add_argument("--delay-ns", type=lambda s: int(s, 0))
    w.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("read", help="read a unit block")
    r.add_argument("file", type=Path)
    args = parser.parse_args(argv)

    if args.command == "read":
        fields = from_bytes(args.file.read_bytes())
        if fields is None:
            print(f"{args.file}: no valid unit block (the hub runs as unit 0xFFFFFFFF, Shook uncorrected)")
            return 1
        print(describe(fields))
        return 0

    fields = {"unit_id": None, "shook": list(IDENTITY), "tick_to_sample_ns": DELAY_NOT_MEASURED}
    if args.base is not None:
        base = from_bytes(args.base.read_bytes())
        if base is None:
            parser.error(f"{args.base}: no valid unit block to start from")
        fields = base
    if args.unit_id is not None:
        fields["unit_id"] = args.unit_id
    if args.shook is not None:
        fields["shook"] = args.shook
    if args.delay_ns is not None:
        fields["tick_to_sample_ns"] = args.delay_ns
    if fields["unit_id"] is None:
        parser.error("--unit-id is needed (or --base)")
    try:
        data = to_bytes(fields["unit_id"], tuple(fields["shook"]), fields["tick_to_sample_ns"])
    except ValueError as e:
        parser.error(str(e))
    args.out.write_bytes(data)
    print(data.hex())
    print(describe(from_bytes(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
