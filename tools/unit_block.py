"""Write and read the hub's unit block: 32 bytes in its flash holding what was measured on that
one unit (the plan's Call 9). The firmware reads it at start (`firmware/core/src/unit.rs`,
`UnitBlock::from_bytes`); this is the writer the bring-up tasks use: Task 18 gives the unit its
ID, Task 20 its Tilt calibration, Task 22 its tick-to-sample delay (L2), and the booth inputs'
lockout and the lever's defaults when a unit needs other than the design's (plan Task 8).

The layout, written from Call 9 and mirroring `UnitBlock::to_bytes`; every value little-endian:

    bytes  0-3   b"XMTP", the magic
    byte   4     the layout version, 1
    byte   5     0
    bytes  6-9   the unit ID, u32; never 0xFFFFFFFF ("no valid unit block" in the slow word)
    bytes 10-11  Tilt's raw ADC code at 0.125 V, i16
    bytes 12-13  Tilt's raw ADC code at 4.000 V, i16 (819 and 26214 until calibrated)
    bytes 14-15  the tick-to-sample delay, ns, u16; 0xFFFF = not yet measured
    bytes 16-17  the booth inputs' lockout, 0.1 ms, u16; 0 = the default 5.0 ms, else 1-1000 (§8.8)
    bytes 18-19  the lever's default threshold, channel 8's code, u16; 0 = 16384, else 1-32767 (§5.6)
    bytes 20-21  the lever's default hysteresis, the same; 0 = 1638, else 1-32767 (§5.6)
    bytes 22-29  0, reserved
    bytes 30-31  CRC-16/IBM-3740 of bytes 0-29 (binascii.crc_hqx from 0xFFFF; the link's CRC)

The firmware refuses a block whose CRC, magic, version or reserved bytes are wrong, whose unit ID
is 0xFFFFFFFF, whose Tilt points are not each within 1638 codes (0.25 V) of 819 and 26214, whose
lockout is above 1000 or whose lever values are above 32767; this writer refuses to make one.
Bytes 16-21 were reserved and zero before Task 8, so 0 in each means its default. The magic was
b"XHUB", the project's old name, until 2026-12-23, before any unit was made; it is refused. `tests/fixtures/unit-block.json` holds blocks it wrote, which the
Rust must read and write byte for byte (`firmware/core/tests/unit.rs`).

Usage:
    python3 tools/unit_block.py write --unit-id 1 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --tilt 830 26180 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --delay-ns 240 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --lockout 10 --out unit-1.bin
    python3 tools/unit_block.py write --base unit-1.bin --lever-threshold 20000 --lever-hysteresis 1000 --out unit-1.bin
    python3 tools/unit_block.py read unit-1.bin

Where the 32 bytes go in flash, and how they get there, is the hub firmware's (Task 16).
"""

import argparse
import binascii
import struct
import sys
from pathlib import Path

SIZE = 32
MAGIC = b"XMTP"
LAYOUT_VERSION = 1
NO_UNIT_ID = 0xFFFF_FFFF
DELAY_NOT_MEASURED = 0xFFFF
# The codes 0.125 V and 4.000 V are sent as, round(V × 32768 / 5), and how far a raw point may be
# from each (0.25 V): firmware/core/src/tilt.rs.
CODE_0V125 = 819
CODE_4V000 = 26214
POINT_TOLERANCE = 1638
IDENTITY = (CODE_0V125, CODE_4V000)
# The booth fields (firmware/link/src/consts.rs): 0 in each means its default.
LOCKOUT_MAX_100US = 1000
LOCKOUT_DEFAULT_100US = 50
LEVER_CODE_MAX = 32767
LEVER_THRESH_DEFAULT = 16384
LEVER_HYST_DEFAULT = 1638

# magic, version, zero, unit ID, raw at 0.125 V, raw at 4.000 V, delay, lockout, lever threshold,
# lever hysteresis, 8 reserved bytes
_FIELDS = struct.Struct("<4sBBIhhHHHH8x")
assert _FIELDS.size == SIZE - 2


def crc16(data):
    """CRC-16/IBM-3740: polynomial 0x1021, init 0xFFFF, not reflected, no final XOR."""
    return binascii.crc_hqx(data, 0xFFFF)


def plausible(raw_0v125, raw_4v000):
    """Whether two raw Tilt points make a calibration (each within 0.25 V of its code)."""
    return abs(raw_0v125 - CODE_0V125) <= POINT_TOLERANCE and abs(raw_4v000 - CODE_4V000) <= POINT_TOLERANCE


def booth_problem(lockout, threshold, hysteresis):
    """Why the firmware would refuse these booth fields, or None."""
    if not 0 <= lockout <= LOCKOUT_MAX_100US:
        return f"lockout {lockout} (0.1 ms): must be 0 (the default, 5.0 ms) or 1 to {LOCKOUT_MAX_100US}"
    for what, v in (("threshold", threshold), ("hysteresis", hysteresis)):
        if not 0 <= v <= LEVER_CODE_MAX:
            return f"lever {what} {v}: must be 0 (the default) or 1 to {LEVER_CODE_MAX}, channel 8's codes"
    return None


def to_bytes(
    unit_id,
    tilt=IDENTITY,
    tick_to_sample_ns=DELAY_NOT_MEASURED,
    booth_lockout_100us=0,
    lever_threshold=0,
    lever_hysteresis=0,
):
    """The 32 bytes of a unit block. Raises ValueError for a block the firmware would refuse."""
    if not 0 <= unit_id < NO_UNIT_ID:
        raise ValueError(f"unit ID {unit_id}: must be 0 to 0xFFFFFFFE (0xFFFFFFFF means no block)")
    r0, r1 = tilt
    if not plausible(r0, r1):
        raise ValueError(
            f"Tilt points ({r0}, {r1}): each must be within {POINT_TOLERANCE} codes (0.25 V) of "
            f"({CODE_0V125}, {CODE_4V000}), the codes of 0.125 V and 4.000 V"
        )
    if not 0 <= tick_to_sample_ns <= 0xFFFF:
        raise ValueError(f"delay {tick_to_sample_ns} ns: must be 0 to 65535 (65535 = not measured)")
    problem = booth_problem(booth_lockout_100us, lever_threshold, lever_hysteresis)
    if problem:
        raise ValueError(problem)
    body = _FIELDS.pack(
        MAGIC, LAYOUT_VERSION, 0, unit_id, r0, r1, tick_to_sample_ns, booth_lockout_100us, lever_threshold, lever_hysteresis
    )
    return body + struct.pack("<H", crc16(body))


def from_bytes(data):
    """The fields of a unit block as a dict, or None where the firmware would find no block."""
    data = bytes(data)
    if len(data) != SIZE:
        return None
    body, (crc,) = data[:-2], struct.unpack("<H", data[-2:])
    if crc != crc16(body) or any(body[22:]):
        return None
    magic, version, zero, unit_id, r0, r1, delay, lockout, threshold, hysteresis = _FIELDS.unpack(body)
    if magic != MAGIC or version != LAYOUT_VERSION or zero != 0:
        return None
    if unit_id == NO_UNIT_ID or not plausible(r0, r1) or booth_problem(lockout, threshold, hysteresis):
        return None
    return {
        "unit_id": unit_id,
        "tilt": [r0, r1],
        "tick_to_sample_ns": delay,
        "booth_lockout_100us": lockout,
        "lever_threshold": threshold,
        "lever_hysteresis": hysteresis,
    }


def describe(fields):
    r0, r1 = fields["tilt"]
    delay = fields["tick_to_sample_ns"]
    tilt = "uncalibrated" if (r0, r1) == IDENTITY else f"raw {r0} at 0.125 V, {r1} at 4.000 V"
    delay = "not yet measured" if delay == DELAY_NOT_MEASURED else f"{delay} ns"
    lockout = fields["booth_lockout_100us"] or LOCKOUT_DEFAULT_100US
    threshold = fields["lever_threshold"] or LEVER_THRESH_DEFAULT
    hysteresis = fields["lever_hysteresis"] or LEVER_HYST_DEFAULT
    return (
        f"unit ID {fields['unit_id']} (0x{fields['unit_id']:08X}); Tilt {tilt}; tick-to-sample delay {delay}; "
        f"booth lockout {lockout / 10:.1f} ms; lever threshold {threshold}, hysteresis {hysteresis} (codes)"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write", help="write a unit block")
    w.add_argument("--base", type=Path, help="start from this block's fields")
    w.add_argument("--unit-id", type=lambda s: int(s, 0))
    w.add_argument("--tilt", type=int, nargs=2, metavar=("RAW_0V125", "RAW_4V000"))
    w.add_argument("--delay-ns", type=lambda s: int(s, 0))
    w.add_argument("--lockout", type=int, metavar="TENTHS_OF_MS", help="the booth inputs' lockout; 0 = 5.0 ms")
    w.add_argument("--lever-threshold", type=int, metavar="CODE", help="the lever's default threshold; 0 = 16384")
    w.add_argument("--lever-hysteresis", type=int, metavar="CODE", help="the lever's default hysteresis; 0 = 1638")
    w.add_argument("--out", type=Path, required=True)
    r = sub.add_parser("read", help="read a unit block")
    r.add_argument("file", type=Path)
    args = parser.parse_args(argv)

    if args.command == "read":
        fields = from_bytes(args.file.read_bytes())
        if fields is None:
            print(f"{args.file}: no valid unit block (the hub runs as unit 0xFFFFFFFF, Tilt uncorrected)")
            return 1
        print(describe(fields))
        return 0

    fields = {
        "unit_id": None,
        "tilt": list(IDENTITY),
        "tick_to_sample_ns": DELAY_NOT_MEASURED,
        "booth_lockout_100us": 0,
        "lever_threshold": 0,
        "lever_hysteresis": 0,
    }
    if args.base is not None:
        base = from_bytes(args.base.read_bytes())
        if base is None:
            parser.error(f"{args.base}: no valid unit block to start from")
        fields = base
    if args.unit_id is not None:
        fields["unit_id"] = args.unit_id
    if args.tilt is not None:
        fields["tilt"] = args.tilt
    if args.delay_ns is not None:
        fields["tick_to_sample_ns"] = args.delay_ns
    for arg, key in (
        (args.lockout, "booth_lockout_100us"),
        (args.lever_threshold, "lever_threshold"),
        (args.lever_hysteresis, "lever_hysteresis"),
    ):
        if arg is not None:
            fields[key] = arg
    if fields["unit_id"] is None:
        parser.error("--unit-id is needed (or --base)")
    try:
        data = to_bytes(
            fields["unit_id"],
            tuple(fields["tilt"]),
            fields["tick_to_sample_ns"],
            fields["booth_lockout_100us"],
            fields["lever_threshold"],
            fields["lever_hysteresis"],
        )
    except ValueError as e:
        parser.error(str(e))
    args.out.write_bytes(data)
    print(data.hex())
    print(describe(from_bytes(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
