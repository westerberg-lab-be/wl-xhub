"""The hub link's independent reference, formats v1.1, v1.2 and v1.3, in plain Python.

Written from the design's §8 (with §8.7, the details agreed with wl-sync on 2026-12-19, and §8.8,
the digital word of v1.2) and §5.6 (the lever and button), and the build plan's Calls 3-6 alone,
never from the Rust in `firmware/link/`, so that the two can check each other:
`tools/make_golden.py` writes `golden/link-v1.1/`, `link-v1.2/` and `link-v1.3/cases.json` from
this file, and the Rust must reproduce every v1.3 case byte for byte (the hub speaks v1.3 only;
v1.1's and v1.2's sets are frozen). v1.3 is v1.2 with new slow words and SLOW_BUS, nothing else. It is slow and plain on purpose; it is a reading of the text, not firmware.
Standard library only.

Every function whose answer depends on the format takes `version`, `"1.1"`, `"1.2"` or `"1.3"`, as a
keyword with no default, so no case is ever made in a version nobody chose.

What it covers:
- `crc16`: CRC-16/IBM-3740, bit by bit from its parameters (§8.7).
- `encode_tick`, `decode_tick`: the board's tick byte (§8.2).
- `encode_frame`, `decode_frame`: the hub's data frame (§8.3), with v1.2's layout flag in byte 2
  and its digital word (§8.8).
- `receive`: the reference receiver's rule over a byte stream, its count of failed sync
  candidates, `resync_candidates`, and in v1.2 its count of good frames carrying a reserved
  digital bit, `unknown_inputs` (golden/link-v1.2/README.md).
- `encode_command`: the flagged command chunks (§8.5; Calls 4, 5), LEVER_THRESH from v1.2, SLOW_BUS from v1.3.
- `judge_command`, `read_commands`: the hub's verdict on a run of chunks, and on a sequence of
  tick chunks from power-up (§8.5, §8.7).
- `SlowState`, `slow_word`, `read_slow`: the 64 slow-word sub-slots (§8.4; Call 6), and the board's
  reading of them; `slow_state_expect`, `slow_state_from_expect`: a state in the golden files' form.
- `version_accepted`: whether a receiver of major 1 takes a frame of that version (§8.8).
- `read_inputs`: the digital word as the board reads it (§8.8).
- `comparator`, `debounce`: the lever's comparator with hysteresis (§5.6) and the hub's
  leading-edge debounce with its not-measured hold (§8.8); `encode_booth_raw`,
  `decode_booth_raws`: the golden `debounce` cases' input bytes.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

VERSIONS = ("1.1", "1.2", "1.3")

SYNC = 0xA5  # the data frame's first byte (§8.3)
IDLE = 0x55  # the byte the hub sends while starting or down (§8.6)
N_CH_MIN = 8  # the board accepts 8 <= n_ch <= 16 (§8.3)
N_CH_MAX = 16
NOT_MEASURED = -32768  # 0x8000: "not measured" for that channel this frame (§8.3)
FORMAT_VERSIONS = {"1.1": 1, "1.2": 0x12, "1.3": 0x13}  # slow word, sub-slot 0, high byte (§8.4, §8.8)
FLAG = 0x20  # a tick chunk's command flag, bit 5 (§8.2, §8.5)

# v1.2's layout flag, byte 2 bits 7..6 (§8.3): which words follow the channels. `01` is no layout.
LAYOUTS = {"full": 0b00, "slow_only": 0b10, "digital_only": 0b11}
LAYOUT_NAMES = {bits: name for name, bits in LAYOUTS.items()}

# The digital word (§8.8): input k's state is bit k, its not-measured bit is bit k + 8.
INPUTS = ("lever", "button")
DEFINED_BITS = 0x0303  # bits 0, 1, 8, 9; every other bit is reserved

# The booth inputs' lockout (§8.8): units of 0.1 ms, 0 in the unit block = 5.0 ms; 5 frames a unit.
LOCKOUT_DEFAULT_100US = 50
LOCKOUT_MAX_100US = 1000
FRAMES_PER_100US = 5  # 0.1 ms / 20 us
LEVER_CODE_MAX = 32767  # LEVER_THRESH's values are 15 bits (§8.5)


def version_accepted(byte: int) -> dict:
    """Sub-slot 0's high byte as a receiver of major 1 judges it (§8.8): the high nibble is the major
    version, the low nibble the minor; accepted if the major is 1 and the minor 2 or more. (v1.1
    sent `0x01`, which reads as major 0 and is refused.)"""
    if not 0 <= byte <= 0xFF:
        raise ValueError(f"{byte} is not a byte")
    major, minor = byte >> 4, byte & 0xF
    return {"major": major, "minor": minor, "accepted": major == 1 and minor >= 2}


def _check_version(version: str) -> None:
    if version not in VERSIONS:
        raise ValueError(f"format version {version!r} is not one of {VERSIONS}")


# --- CRC-16/IBM-3740 (§8.7) -----------------------------------------------------------------------
CRC_POLY = 0x1021
CRC_INIT = 0xFFFF


def crc16(data: bytes) -> int:
    """CRC-16/IBM-3740: polynomial 0x1021, init 0xFFFF, not reflected in or out, xorout 0.

    Each byte enters the register's top, most significant bit first (no reflection).
    """
    crc = CRC_INIT
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ CRC_POLY) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc  # no final XOR


# --- The tick byte (§8.2) -------------------------------------------------------------------------
def encode_tick(frame_lo: int, chunk: int) -> int:
    """Bits 7..6 frame_lo (the board's frame counter, low 2 bits); bits 5..0 one command chunk."""
    if not 0 <= frame_lo <= 3:
        raise ValueError(f"frame_lo {frame_lo} is not 2 bits")
    if not 0 <= chunk <= 0x3F:
        raise ValueError(f"chunk {chunk:#x} is not 6 bits")
    return frame_lo << 6 | chunk


def decode_tick(byte: int) -> dict:
    """Split a tick byte. A chunk with bit 5 clear is idle, whatever its data bits (§8.7)."""
    if not 0 <= byte <= 0xFF:
        raise ValueError(f"{byte} is not a byte")
    chunk = byte & 0x3F
    return {"frame_lo": byte >> 6, "chunk": chunk, "idle": not chunk & FLAG}


# --- The digital word (§8.8) ----------------------------------------------------------------------
def read_inputs(word: int) -> list[str]:
    """The lever's and the button's state as a board reads them from the digital word: a state bit
    is "not_measured" whenever its not-measured bit is set, whatever its own value; reserved bits
    are not read."""
    if not 0 <= word <= 0xFFFF:
        raise ValueError(f"digital word {word} is not 16 bits")
    states = []
    for k in range(len(INPUTS)):
        if word >> (k + 8) & 1:
            states.append("not_measured")
        else:
            states.append("pressed" if word >> k & 1 else "released")
    return states


# --- The data frame (§8.3) ------------------------------------------------------------------------
def _carries(layout: str) -> tuple[bool, bool]:
    """(slow word, digital word) for a v1.2 layout."""
    return {"full": (True, True), "slow_only": (True, False), "digital_only": (False, True)}[layout]


def frame_length(n_ch: int, *, version: str, layout: str = "full") -> int:
    """v1.1: 7 + 2 * n_ch bytes. v1.2: 9 + 2 * n_ch with both words (layout `00`), 7 + 2 * n_ch with
    one (`10`, `11`): sync, seq, byte 2, the channels, the words, the CRC (§8.3)."""
    _check_version(version)
    if version == "1.1":
        return 7 + 2 * n_ch
    slow, digital = _carries(layout)
    return 5 + 2 * n_ch + 2 * slow + 2 * digital


def encode_frame(counter: int, frame_lo: int, channels: list[int], slow: int, *, version: str,
                 digital: int = 0, layout: str = "full") -> bytes:
    """The data frame for these fields; n_ch is len(channels).

    Any n_ch the byte allows (0-255 in v1.1, 0-31 in v1.2, whose byte 2 holds it in bits 4..0) is
    encoded with a correct CRC, and in v1.2 any digital word (reserved bits included), so that the
    golden files can hold frames the board must refuse or count; a hub never sends one.
    Layout: 0xA5; seq = counter (6 bits) << 2 | frame_lo; byte 2 (v1.1: n_ch; v1.2: the layout flag
    in bits 7..6, bit 5 zero, n_ch in bits 4..0); each channel as 16-bit two's complement
    little-endian; the slow word, then (v1.2) the digital word, each little-endian and each only
    if the layout carries it; the CRC-16 little-endian over every byte from 1 to the one before it.
    A word the layout does not carry must be 0 here.
    """
    _check_version(version)
    if not 0 <= counter <= 63:
        raise ValueError(f"counter {counter} is not 6 bits")
    if not 0 <= frame_lo <= 3:
        raise ValueError(f"frame_lo {frame_lo} is not 2 bits")
    if not 0 <= slow <= 0xFFFF:
        raise ValueError(f"slow word {slow} is not 16 bits")
    if not 0 <= digital <= 0xFFFF:
        raise ValueError(f"digital word {digital} is not 16 bits")
    n_ch = len(channels)
    if version == "1.1":
        if digital or layout != "full":
            raise ValueError("format v1.1 has no digital word and no layout flag")
        if n_ch > 255:
            raise ValueError("n_ch must fit a byte")
        byte2, words = n_ch, [slow]
    else:
        if n_ch > 0x1F:
            raise ValueError("n_ch must fit byte 2's five bits")
        carry_slow, carry_digital = _carries(layout)
        if (not carry_slow and slow) or (not carry_digital and digital):
            raise ValueError(f"layout {layout} does not carry a word that is not 0")
        byte2 = LAYOUTS[layout] << 6 | n_ch
        words = [w for w, carried in ((slow, carry_slow), (digital, carry_digital)) if carried]
    body = bytearray([counter << 2 | frame_lo, byte2])
    for value in channels:
        if not -32768 <= value <= 32767:
            raise ValueError(f"channel value {value} is not 16-bit two's complement")
        body += (value & 0xFFFF).to_bytes(2, "little")
    for word in words:
        body += word.to_bytes(2, "little")
    return bytes([SYNC]) + bytes(body) + crc16(body).to_bytes(2, "little")


def _judge_byte_2(byte2: int, version: str) -> tuple[dict | None, str, int]:
    """Byte 2's verdict, judged as soon as it arrives: (a failure or None, the layout, n_ch).

    v1.2: the layout flag first (bits 7..6 = `01`, or bit 5 set: bad_layout, carrying the whole
    byte), then n_ch from bits 4..0 (outside 8-16: bad_nch). v1.1: the byte is n_ch."""
    if version == "1.1":
        n_ch, layout = byte2, "full"
    else:
        if byte2 >> 6 == 0b01 or byte2 & 0x20:
            return {"ok": False, "error": "bad_layout", "byte_2": byte2}, "", 0
        n_ch, layout = byte2 & 0x1F, LAYOUT_NAMES[byte2 >> 6]
    if not N_CH_MIN <= n_ch <= N_CH_MAX:
        return {"ok": False, "error": "bad_nch", "n_ch": n_ch}, layout, n_ch
    return None, layout, n_ch


def decode_frame(data: bytes, *, version: str) -> dict:
    """Read one data frame from the start of `data`; bytes after the frame are not read.

    Judged in this order, the first failure wins:
    - no byte at all: short;
    - a first byte other than 0xA5: no_sync;
    - fewer than 3 bytes (no byte 2 yet): short;
    - v1.2: byte 2's layout flag `01`, or its bit 5 set: bad_layout;
    - n_ch outside 8-16: bad_nch (§8.3: handled like a CRC failure);
    - fewer bytes than the frame's length: short;
    - the CRC in the frame (`got`) differs from the CRC recomputed over bytes 1 to the one before
      it (`want`): bad_crc.
    A good frame gives its fields; `not_measured` lists the channels holding 0x8000. In v1.2 it
    also gives the layout, the digital word as received (reserved bits included: never a failure),
    the inputs it reports and whether any reserved bit is set (`unknown`); a word the layout does
    not carry reads 0, and a frame without the digital word reports no inputs (None).
    """
    _check_version(version)
    if not data:
        return {"ok": False, "error": "short"}
    if data[0] != SYNC:
        return {"ok": False, "error": "no_sync"}
    if len(data) < 3:
        return {"ok": False, "error": "short"}
    failure, layout, n_ch = _judge_byte_2(data[2], version)
    if failure:
        return failure
    end = frame_length(n_ch, version=version, layout=layout)
    if len(data) < end:
        return {"ok": False, "error": "short"}
    got = int.from_bytes(data[end - 2 : end], "little")
    want = crc16(data[1 : end - 2])
    if got != want:
        return {"ok": False, "error": "bad_crc", "got": got, "want": want}
    seq = data[1]
    channels = [int.from_bytes(data[3 + 2 * k : 5 + 2 * k], "little", signed=True) for k in range(n_ch)]
    frame = {"ok": True, "counter": seq >> 2, "frame_lo": seq & 0b11}
    words = data[3 + 2 * n_ch : end - 2]
    if version == "1.1":
        return {**frame, "n_ch": n_ch, "channels": channels,
                "not_measured": [k for k, v in enumerate(channels) if v == NOT_MEASURED],
                "slow": int.from_bytes(words, "little")}
    carry_slow, carry_digital = _carries(layout)
    slow = int.from_bytes(words[:2], "little") if carry_slow else 0
    digital = int.from_bytes(words[-2:], "little") if carry_digital else 0
    return {
        **frame,
        "layout": layout,
        "n_ch": n_ch,
        "channels": channels,
        "not_measured": [k for k, v in enumerate(channels) if v == NOT_MEASURED],
        "slow": slow,
        "digital": digital,
        "inputs": read_inputs(digital) if carry_digital else None,
        "unknown": bool(digital & ~DEFINED_BITS & 0xFFFF),
    }


def receive(stream: bytes, *, version: str) -> dict:
    """The reference receiver's rule: every result a byte stream gives, in order, and its counts.

    Hunting, every byte other than 0xA5 is skipped (the hub's idle 0x55 among them). A 0xA5 begins
    a candidate frame. Its third byte is judged at once: in v1.2 a layout flag `01` or bit 5 set
    fails the candidate (bad_layout); then n_ch outside 8-16 fails it (bad_nch). Otherwise the
    candidate ends at the frame's length after its 0xA5 and is judged by its CRC: a good frame, or
    a failed candidate (bad_crc). After a good frame, hunting resumes after its last byte. After a
    failed candidate, hunting resumes at the byte after its 0xA5: its other bytes are scanned
    again, so a frame cut short never swallows a good frame behind it. A candidate still
    incomplete when the stream ends gives nothing.

    `resync_candidates` counts every candidate that failed, those found while scanning again
    included: a diagnostic of the receiver's hunting, agreed with wl-sync on 2026-12-19. It is not
    the board's bad-frame count, which is per tick (§8.7) and is not the receiver's to give.
    v1.2 adds `unknown_inputs`: good frames whose digital word has a reserved bit set, one count
    each (§8.8). Such a frame is a good frame like any other.
    Returns {"results": [...], "resync_candidates": n} (and "unknown_inputs" in v1.2).
    """
    _check_version(version)
    results = []
    failed = 0
    unknown = 0
    i = 0
    while i < len(stream):
        if stream[i] != SYNC:
            i += 1
            continue
        if i + 3 > len(stream):
            break
        failure, layout, n_ch = _judge_byte_2(stream[i + 2], version)
        if failure:
            results.append(failure)
            failed += 1
            i += 1
            continue
        end = i + frame_length(n_ch, version=version, layout=layout)
        if end > len(stream):
            break
        result = decode_frame(stream[i:end], version=version)
        results.append(result)
        if result["ok"]:
            if version != "1.1" and result["unknown"]:
                unknown += 1
            i = end
        else:
            failed += 1
            i += 1
    out = {"results": results, "resync_candidates": failed}
    if version != "1.1":
        out["unknown_inputs"] = unknown
    return out


# --- Commands (§8.5; Calls 4 and 5) ---------------------------------------------------------------
OPCODES = {"PD_THRESH": 1, "PING": 2, "LEVER_THRESH": 3, "SLOW_BUS": 4}

# opcode -> payload chunks (§8.5): PD_THRESH 5, PING none; v1.2 adds LEVER_THRESH, 6;
# v1.3 adds SLOW_BUS, 2.
PAYLOAD_CHUNKS = {"1.1": {1: 5, 2: 0}, "1.2": {1: 5, 2: 0, 3: 6}, "1.3": {1: 5, 2: 0, 3: 6, 4: 2}}
RESULTS = {"accepted": 0, "bad_check": 1, "unknown_opcode": 2, "bad_length": 3}  # sub-slot 13's codes


def encode_command(command: dict, *, version: str) -> bytes:
    """The flagged chunks of one command, without the idle chunks around it.

    Every chunk has bit 5 set and carries 5 data bits. Opcode, then the payload (most significant
    first, padded with leading zero bits), then the check = (opcode + every payload chunk's data
    value) mod 32 (Call 4). PD_THRESH: payload 5 chunks = 25 bits, one zero pad bit, then PD1 and
    PD2, 12 bits each. PING: no payload. LEVER_THRESH (v1.2 only): payload 6 chunks = 30 bits, no
    pad, the threshold then the hysteresis, 15 bits each. SLOW_BUS (v1.3): payload 2 chunks = 10 bits,
    no pad, the mode (1, 2 or 3; 2 bits) then the seconds (8 bits).
    """
    _check_version(version)
    op = command["op"]
    if op not in OPCODES or OPCODES[op] not in PAYLOAD_CHUNKS[version]:
        raise ValueError(f"no opcode {op!r} in format v{version}")
    if op == "PD_THRESH":
        pd1, pd2 = command["pd1"], command["pd2"]
        for v in (pd1, pd2):
            if not 0 <= v <= 0xFFF:
                raise ValueError(f"threshold {v} is not 12 bits")
        bits = pd1 << 12 | pd2  # bit 24, the pad, is zero
    elif op == "LEVER_THRESH":
        t, h = command["threshold"], command["hysteresis"]
        for v in (t, h):
            if not 0 <= v <= LEVER_CODE_MAX:
                raise ValueError(f"lever value {v} is not 15 bits")
        bits = t << 15 | h
    elif op == "SLOW_BUS":
        mode, seconds = command["mode"], command["seconds"]
        if mode not in (1, 2, 3) or not 0 <= seconds <= 255:
            raise ValueError(f"no slow-bus mode {mode} for {seconds} s")
        bits = mode << 8 | seconds
    else:
        bits = 0
    opcode = OPCODES[op]
    n = PAYLOAD_CHUNKS[version][opcode]
    payload = [(bits >> 5 * (n - 1 - k)) & 0x1F for k in range(n)]
    check = (opcode + sum(payload)) % 32
    return bytes(FLAG | value for value in [opcode, *payload, check])


def judge_command(run: bytes, *, version: str) -> dict:
    """The hub's verdict on one run of flagged chunks, judged when the idle chunk closing it
    arrives (§8.7). `run` holds the chunks as sent (bit 5 set; bits 7..6, a tick's frame_lo, are
    not part of a chunk and must be zero here).

    The first chunk's data bits are the opcode; the last chunk's are the check reported in the ack
    (for a run of one chunk, the opcode chunk is also its last). Rejections, first match wins
    (§8.7): an opcode other than 1 or 2 (v1.1), 1 to 3 (v1.2) or 1 to 4 (v1.3) -> unknown_opcode; a run length
    other than 2 + the opcode's payload chunks -> bad_length; a check other than (opcode + every
    payload chunk's data value) mod 32, a PD_THRESH pad bit not zero, or a SLOW_BUS mode of 0 -> bad_check. Otherwise the
    command is accepted. LEVER_THRESH has no pad bit, and every pair it carries is accepted.
    """
    _check_version(version)
    if not run:
        raise ValueError("a run holds at least one flagged chunk")
    for chunk in run:
        if not FLAG <= chunk <= 0x3F:
            raise ValueError(f"chunk {chunk:#x} is not a flagged 6-bit chunk")
    values = [chunk & 0x1F for chunk in run]
    opcode, check = values[0], values[-1]
    payload_chunks = PAYLOAD_CHUNKS[version]

    def rejected(why: str) -> dict:
        return {"verdict": "rejected", "why": why, "opcode": opcode, "check": check, "result": RESULTS[why]}

    if opcode not in payload_chunks:
        return rejected("unknown_opcode")
    if len(values) != 2 + payload_chunks[opcode]:
        return rejected("bad_length")
    payload = values[1:-1]
    if (opcode + sum(payload)) % 32 != check:
        return rejected("bad_check")
    ack = {"opcode": opcode, "check": check, "result": RESULTS["accepted"]}
    if opcode == 2:
        return {"verdict": "accepted", "op": "PING", **ack}
    bits = 0
    for value in payload:  # most significant first
        bits = bits << 5 | value
    if opcode == 3:
        return {"verdict": "accepted", "op": "LEVER_THRESH", "threshold": bits >> 15, "hysteresis": bits & 0x7FFF,
                **ack}
    if opcode == 4:
        if bits >> 8 == 0:  # mode 0 is no mode
            return rejected("bad_check")
        return {"verdict": "accepted", "op": "SLOW_BUS", "mode": bits >> 8, "seconds": bits & 0xFF, **ack}
    if bits >> 24:  # the one pad bit ahead of PD1 and PD2
        return rejected("bad_check")
    return {"verdict": "accepted", "op": "PD_THRESH", "pd1": bits >> 12, "pd2": bits & 0xFFF, **ack}


def read_commands(chunks: bytes, *, version: str) -> list[dict]:
    """Every verdict a hub gives for a sequence of tick chunks, from power-up (§8.5, §8.7).

    A chunk with bit 5 clear is idle, whatever its data bits. Until it has seen an idle chunk the
    hub ignores flagged chunks, so it never starts reading a command partway. After that, a run of
    flagged chunks is a command, judged (`judge_command`) when the idle chunk that closes it
    arrives; a run the sequence ends inside gives nothing. (A break in the ticks, which also
    discards and waits for idle, is not a chunk and has no place in this sequence.)
    """
    _check_version(version)
    verdicts = []
    seen_idle = False
    run = bytearray()
    for chunk in chunks:
        if not 0 <= chunk <= 0x3F:
            raise ValueError(f"chunk {chunk:#x} is not 6 bits")
        if not chunk & FLAG:
            if run:
                verdicts.append(judge_command(bytes(run), version=version))
                run.clear()
            seen_idle = True
        elif seen_idle:
            run.append(chunk)
    return verdicts


# --- The booth's climate, door and slow bus (v1.3; §8.4, §8.7) -------------------------------------
@dataclass(frozen=True)
class Switch:
    """The door, or the spare switch: words 33 or 34, and its half of 35."""

    state: int  # 4 bits: 1 closed, 2 open, 3 cut, 4 shorted, 5 not known, 15 not measured
    reason: int  # 4 bits, §11's codes; 0 when measured
    openings: int  # times it was seen to open since the hub started, a wrapping byte
    count: int  # good readings mod 255; 0xFF = none since the hub started


@dataclass(frozen=True)
class Climate:
    """The words v1.3 adds, sub-slots 18 and 29-35."""

    bus_mode: int  # 1 normal, 2 light sensor only, 3 stopped; 0 = not known (bit 15 of 18 set)
    bus_seconds: int  # seconds until the bus runs normally again
    temp_centic: int  # 0.01 degC, signed; -32768 = not measured
    rh_centipct: int  # 0.01 %RH, signed; -32768 = not measured
    air_count: int  # good air readings mod 255; 0xFF = none since the hub started
    air_age_s: int  # seconds since the last good one, stopping at 254; 0xFF = none yet
    air_reasons: tuple[int, int]  # temperature's, humidity's, 4 bits each; 0 = measured
    switches: tuple[Switch, Switch]  # the door, the spare switch


CLIMATE_ZERO = Climate(0, 0, 0, 0, 0, 0, (0, 0), (Switch(0, 0, 0, 0),) * 2)
CLIMATE_SUBS = (18, *range(29, 36))


def climate_word(c: Climate, sub: int) -> int:
    if sub == 18:
        return (c.bus_mode & 3) << 8 | c.bus_seconds & 0xFF | (0 if c.bus_mode & 3 else 0x8000)
    if sub == 29:
        return c.temp_centic & 0xFFFF
    if sub == 30:
        return c.rh_centipct & 0xFFFF
    if sub == 31:
        return (c.air_age_s & 0xFF) << 8 | c.air_count & 0xFF
    if sub == 32:
        return (c.air_reasons[1] & 0xF) << 4 | c.air_reasons[0] & 0xF
    if sub in (33, 34):
        w = c.switches[sub - 33]
        return (w.openings & 0xFF) << 8 | (w.reason & 0xF) << 4 | w.state & 0xF
    if sub == 35:
        return (c.switches[1].count & 0xFF) << 8 | c.switches[0].count & 0xFF
    raise ValueError(f"sub-slot {sub} holds no climate word")


def read_climate(words: list[int]) -> Climate:
    signed = lambda w: (w & 0xFFFF) - (0x10000 if w & 0x8000 else 0)  # noqa: E731
    return Climate(
        bus_mode=words[18] >> 8 & 3, bus_seconds=words[18] & 0xFF, temp_centic=signed(words[29]),
        rh_centipct=signed(words[30]), air_count=words[31] & 0xFF, air_age_s=words[31] >> 8 & 0xFF,
        air_reasons=(words[32] & 0xF, words[32] >> 4 & 0xF),
        switches=tuple(Switch(state=words[33 + k] & 0xF, reason=words[33 + k] >> 4 & 0xF,
                              openings=words[33 + k] >> 8 & 0xFF, count=words[35] >> 8 * k & 0xFF) for k in range(2)))


def climate_from_expect(e: dict) -> Climate:
    return Climate(**{**e, "air_reasons": tuple(e["air_reasons"]),
                      "switches": tuple(Switch(**w) for w in e["switches"])})


def climate_expect(c: Climate) -> dict:
    return {**asdict(c), "air_reasons": list(c.air_reasons), "switches": [asdict(w) for w in c.switches]}


# --- The slow word (§8.4; Call 6) -----------------------------------------------------------------
@dataclass(frozen=True)
class SlowState:
    """What the slow word reports, one field per item of §8.4. Values wider than their sub-slot's
    field are masked to it (phantom currents saturate at 255, as Call 6 says).

    v1.1 has eight channels' flags and reasons; v1.2 has sixteen (`reasons` holds 8 or 16 values,
    and the flags 8 or 16 bits), and adds the booth inputs' lockout and the lever's threshold."""

    fw: tuple[int, int, int]  # firmware major, minor, patch
    unit_id: int  # 32 bits; 0xFFFF_FFFF = no valid unit block
    tick_to_sample_ns: int  # 0xFFFF = not yet measured
    fir_delay_100ns: int  # mic FIR group delay, 0.1 us
    bay_mv: tuple[int, int]  # bay A, bay B voltage, mV; 0 = absent
    power_bits: int  # bits 0-3 bay A present/supplying/low/critical, 4-7 bay B, 8 USB
    charge_pct: tuple[int, int]  # 0xFF = unknown
    temp_decic: int  # hub temperature, 0.1 degC, signed
    thresholds: tuple[tuple[int, bool], tuple[int, bool]]  # (code, hub default) for PD1, PD2
    ack: dict  # {"opcode", "check", "result", "accepted"}: the last command (sub-slot 13)
    amb_exponent: int  # 4 bits
    amb_mantissa: int  # 20 bits
    amb_conv: int  # the OPT4001's conversion-time field, 4 bits
    nm_flags: int  # bit k = channel k not measured
    clip_flags: int  # bit k = channel k clipped
    reasons: tuple[int, ...]  # one reason per channel, 4 bits each (§11): 8 in v1.1, 16 in v1.2
    lost_ticks: int  # wrapping byte
    rejected: int  # rejected commands of any reason, wrapping byte
    phantom_100ua: tuple[int, int]  # mic 1, mic 2 phantom current, 0.1 mA
    booth_lockout_100us: int = 0  # v1.2: the booth inputs' lockout in force, 0.1 ms (sub-slot 17)
    lever: tuple[int, int, bool] = (0, 0, False)  # v1.2: (threshold, hysteresis, hub default) (24, 25)
    climate: Climate = CLIMATE_ZERO  # v1.3: the slow bus, the booth's air and switches (18, 29-35)


def _n_reasons(version: str) -> int:
    return 8 if version == "1.1" else 16


def slow_word(s: SlowState, sub: int, *, version: str) -> int:
    """The 16-bit slow word for sub-slot `sub` (0-63), bit by bit as Call 6 (§8.7) lists it."""
    _check_version(version)
    if not 0 <= sub <= 63:
        raise ValueError(f"sub-slot {sub} is not 0-63")
    if len(s.reasons) != _n_reasons(version):
        raise ValueError(f"format v{version} has {_n_reasons(version)} reasons, not {len(s.reasons)}")
    lo_hi = lambda lo, hi: (lo & 0xFF) | (hi & 0xFF) << 8  # noqa: E731

    def nibbles(first: int) -> int:
        word = 0
        for k in range(4):
            word |= (s.reasons[first + k] & 0xF) << 4 * k
        return word

    if sub == 0:
        return lo_hi(s.fw[0], FORMAT_VERSIONS[version])
    if sub == 1:
        return lo_hi(s.fw[2], s.fw[1])
    if sub == 2:
        return s.unit_id & 0xFFFF
    if sub == 3:
        return s.unit_id >> 16 & 0xFFFF
    if sub == 4:
        return s.tick_to_sample_ns & 0xFFFF
    if sub == 5:
        return s.fir_delay_100ns & 0xFFFF
    if sub in (6, 7):
        return s.bay_mv[sub - 6] & 0xFFFF
    if sub == 8:
        return s.power_bits & 0x1FF
    if sub == 9:
        return lo_hi(s.charge_pct[0], s.charge_pct[1])
    if sub == 10:
        return s.temp_decic & 0xFFFF
    if sub in (11, 12):
        code, default = s.thresholds[sub - 11]
        return (code & 0xFFF) | (0x8000 if default else 0)
    if sub == 13:
        a = s.ack
        return (a["opcode"] & 0x1F) << 11 | (a["check"] & 0x1F) << 6 | (a["result"] & 0x3) << 4 | a["accepted"] & 0xF
    if sub == 14:
        return s.amb_mantissa & 0xFFFF
    if sub == 15:
        return (s.amb_mantissa >> 16 & 0xF) | (s.amb_exponent & 0xF) << 4
    if sub == 16:
        return s.amb_conv & 0xF
    if sub == 19:
        return lo_hi(s.nm_flags, s.clip_flags)
    if sub in (20, 21):
        return nibbles(4 * (sub - 20))
    if sub == 22:
        return lo_hi(s.lost_ticks, s.rejected)
    if sub == 23:
        return lo_hi(min(s.phantom_100ua[0], 255), min(s.phantom_100ua[1], 255))
    if version != "1.1":
        if sub == 17:
            return s.booth_lockout_100us & 0xFFFF
        if sub == 24:
            threshold, _, default = s.lever
            return (threshold & 0x7FFF) | (0x8000 if default else 0)
        if sub == 25:
            return s.lever[1] & 0x7FFF
        if sub == 26:
            return lo_hi(s.nm_flags >> 8, s.clip_flags >> 8)
        if sub in (27, 28):
            return nibbles(8 + 4 * (sub - 27))
    if version == "1.3" and sub in CLIMATE_SUBS:
        return climate_word(s.climate, sub)
    return 0x0000  # v1.1: 17, 18, 24-63 reserved; v1.2: 18, 29-63; v1.3: 36-63


def read_slow(words: list[int], *, version: str) -> SlowState:
    """The board's reading of the 64 sub-slots, `words[k]` being sub-slot k, by Call 6 (§8.7): each
    field from its own bits. The format version (sub-slot 0's high byte) and the bits Call 6 sends
    as zero are not part of the state."""
    _check_version(version)
    if len(words) != 64:
        raise ValueError(f"{len(words)} words, not 64")
    lo = lambda w: w & 0xFF  # noqa: E731
    hi = lambda w: w >> 8 & 0xFF  # noqa: E731
    temp = words[10] & 0xFFFF
    w13 = words[13]
    reasons = [words[20 + k // 4] >> 4 * (k % 4) & 0xF for k in range(8)]
    nm, clip = lo(words[19]), hi(words[19])
    extra = {}
    if version != "1.1":
        reasons += [words[27 + k // 4] >> 4 * (k % 4) & 0xF for k in range(8)]
        nm |= lo(words[26]) << 8
        clip |= hi(words[26]) << 8
        extra = {"booth_lockout_100us": words[17] & 0xFFFF,
                 "lever": (words[24] & 0x7FFF, words[25] & 0x7FFF, bool(words[24] & 0x8000))}
    if version == "1.3":
        extra["climate"] = read_climate(words)
    return SlowState(
        fw=(lo(words[0]), hi(words[1]), lo(words[1])),
        unit_id=(words[3] & 0xFFFF) << 16 | words[2] & 0xFFFF,
        tick_to_sample_ns=words[4] & 0xFFFF,
        fir_delay_100ns=words[5] & 0xFFFF,
        bay_mv=(words[6] & 0xFFFF, words[7] & 0xFFFF),
        power_bits=words[8] & 0x1FF,
        charge_pct=(lo(words[9]), hi(words[9])),
        temp_decic=temp - 0x10000 if temp & 0x8000 else temp,
        thresholds=tuple((w & 0xFFF, bool(w & 0x8000)) for w in words[11:13]),
        ack={"opcode": w13 >> 11 & 0x1F, "check": w13 >> 6 & 0x1F, "result": w13 >> 4 & 0x3, "accepted": w13 & 0xF},
        amb_exponent=words[15] >> 4 & 0xF,
        amb_mantissa=(words[15] & 0xF) << 16 | words[14] & 0xFFFF,
        amb_conv=words[16] & 0xF,
        nm_flags=nm,
        clip_flags=clip,
        reasons=tuple(reasons),
        lost_ticks=lo(words[22]),
        rejected=hi(words[22]),
        phantom_100ua=(lo(words[23]), hi(words[23])),
        **extra,
    )


def slow_state_expect(s: SlowState, *, version: str) -> dict:
    """A state in the golden `slow` cases' form (the version's golden README), keys in a fixed order."""
    _check_version(version)
    e = {
        "fw": list(s.fw),
        "unit_id": s.unit_id,
        "tick_to_sample_ns": s.tick_to_sample_ns,
        "fir_delay_100ns": s.fir_delay_100ns,
        "bay_mv": list(s.bay_mv),
        "power_bits": s.power_bits,
        "charge_pct": list(s.charge_pct),
        "temp_decic": s.temp_decic,
        "thresholds": [{"code": code, "default": default} for code, default in s.thresholds],
        "ack": {k: s.ack[k] for k in ("opcode", "check", "result", "accepted")},
        "amb_exponent": s.amb_exponent,
        "amb_mantissa": s.amb_mantissa,
        "amb_conv": s.amb_conv,
    }
    if version != "1.1":
        e["booth_lockout_100us"] = s.booth_lockout_100us
    e.update({
        "nm_flags": s.nm_flags,
        "clip_flags": s.clip_flags,
        "reasons": list(s.reasons),
        "lost_ticks": s.lost_ticks,
        "rejected": s.rejected,
        "phantom_100ua": list(s.phantom_100ua),
    })
    if version != "1.1":
        threshold, hysteresis, default = s.lever
        e["lever"] = {"threshold": threshold, "hysteresis": hysteresis, "default": default}
    if version == "1.3":
        e["climate"] = climate_expect(s.climate)
    return e


def slow_state_from_expect(e: dict, *, version: str) -> SlowState:
    """The state a golden `slow` case's `expect` holds."""
    _check_version(version)
    extra = {}
    if version != "1.1":
        lever = e["lever"]
        extra = {"booth_lockout_100us": e["booth_lockout_100us"],
                 "lever": (lever["threshold"], lever["hysteresis"], lever["default"])}
    if version == "1.3":
        extra["climate"] = climate_from_expect(e["climate"])
    return SlowState(
        fw=tuple(e["fw"]),
        unit_id=e["unit_id"],
        tick_to_sample_ns=e["tick_to_sample_ns"],
        fir_delay_100ns=e["fir_delay_100ns"],
        bay_mv=tuple(e["bay_mv"]),
        power_bits=e["power_bits"],
        charge_pct=tuple(e["charge_pct"]),
        temp_decic=e["temp_decic"],
        thresholds=tuple((t["code"], t["default"]) for t in e["thresholds"]),
        ack=dict(e["ack"]),
        amb_exponent=e["amb_exponent"],
        amb_mantissa=e["amb_mantissa"],
        amb_conv=e["amb_conv"],
        nm_flags=e["nm_flags"],
        clip_flags=e["clip_flags"],
        reasons=tuple(e["reasons"]),
        lost_ticks=e["lost_ticks"],
        rejected=e["rejected"],
        phantom_100ua=tuple(e["phantom_100ua"]),
        **extra,
    )


# --- The lever's comparator (§5.6) and the booth inputs' debounce (§8.8) ---------------------------
def comparator(threshold: int, hysteresis: int, codes: list[int]) -> list[bool]:
    """The lever's pressed state after each of channel 8's codes, from released (§5.6): it sets when
    the code is at or above the threshold and clears when it is at or below threshold - hysteresis
    (which may be below 0); between the two it keeps its state. Where both hold (a hysteresis of 0,
    the code at the threshold), the code is at or above the threshold, so it is pressed."""
    pressed = False
    out = []
    for code in codes:
        if code >= threshold:
            pressed = True
        elif code <= threshold - hysteresis:
            pressed = False
        out.append(pressed)
    return out


def encode_booth_raw(lever_code: int | None, button_pressed: bool, lever_present: bool, button_present: bool,
                     supply_ok: bool) -> bytes:
    """One frame's booth readings in the golden `debounce` cases' form: channel 8's code,
    little-endian (0x8000 = no reading), then bit 0 button pressed, 1 lever present, 2 button
    present, 3 supply good."""
    if lever_code is not None and not -32767 <= lever_code <= 32767:
        raise ValueError(f"lever code {lever_code} is not a reading")
    code = 0x8000 if lever_code is None else lever_code & 0xFFFF
    flags = button_pressed | lever_present << 1 | button_present << 2 | supply_ok << 3
    return code.to_bytes(2, "little") + bytes([flags])


def decode_booth_raws(data: bytes) -> list[tuple]:
    """The frames of a golden `debounce` case's hex: (lever code or None, button pressed, lever
    present, button present, supply good) each."""
    if len(data) % 3:
        raise ValueError("three bytes a frame")
    raws = []
    for k in range(0, len(data), 3):
        code = int.from_bytes(data[k : k + 2], "little", signed=True)
        flags = data[k + 2]
        if flags & 0xF0:
            raise ValueError(f"flags {flags:#x}: bits 7..4 are not used")
        raws.append((None if code == NOT_MEASURED else code, bool(flags & 1), bool(flags & 2), bool(flags & 4),
                     bool(flags & 8)))
    return raws


def debounce(lockout_100us: int, threshold: int, hysteresis: int, raws: list, lever_thresh_at=()) -> tuple:
    """The hub's digital word for each frame of booth readings, and channel 8's not-measured cause
    in each (§5.6, §8.8). Returns (words, lever_nm), lever_nm being None (measured), "absent",
    "supply_fault" or "no_reading" per frame.

    `raws` holds one (lever code or None, button pressed, lever present, button present, supply
    good) per frame, frame 0 first, from a hub just started. Supply good is one flag, a fault of both
    inputs, as the golden cases have it, or a pair (the lever's, the button's): each input's own fault line
    (§5.6), which voids that input alone; "the supply" below is then the input's own. `lever_thresh_at` holds (frame,
    threshold, hysteresis): a LEVER_THRESH in force from that frame on.

    The rules, from the text:
    - The lockout is `lockout_100us` x 0.1 ms, 0 meaning 5.0 ms; N = 5 frames per 0.1 ms.
    - Not measured: an input whose presence pin reads open, or any input while the supply reports
      a fault, is not measured in that frame, and stays not measured until its presence pin and
      the supply have read good for one whole lockout: a cause seen in frame k holds it through
      frame k + N - 1, and frame k + N is measured if k + 1 to k + N were all good. A hub just
      started has seen neither yet, as if a cause had been seen in frame -1. The lever is also not
      measured in any frame with no reading on channel 8 (an ADC fault), for that frame alone.
    - The lever's cause, for channel 8's reason: an open presence pin in this frame first (the board
      holds the fault line low too while no lever is plugged in), then a supply fault in this frame; in
      the hold after them, the last such cause (absent, at start); otherwise no reading.
    - While not measured, the state bit is 0 and the not-measured bit (k + 8) is 1, and the lever's
      comparator rests at released.
    - The lever's reading is its comparator's output, stepped with every measured code; the
      button's is whether it is held down.
    - In the frame an input becomes measured again, its state is its reading in that frame, and a
      lockout starts. Otherwise, a reading that differs from the reported state, in a frame at
      least N frames after the last transition, is a transition, reported in that frame, and
      starts a lockout; frames inside a lockout are not read.
    """
    if not 0 <= lockout_100us <= LOCKOUT_MAX_100US:
        raise ValueError(f"lockout {lockout_100us} is outside 0-{LOCKOUT_MAX_100US}")
    n = FRAMES_PER_100US * (lockout_100us or LOCKOUT_DEFAULT_100US)
    changes = {frame: (t, h) for frame, t, h in lever_thresh_at}
    last_cause = [-1, -1]  # the last frame each input's presence pin or the supply read bad
    lever_cause = "absent"
    state = [None, None]  # None while not measured; else pressed (bool)
    last_transition = [0, 0]
    pressed = False  # the lever's comparator
    words, lever_nm = [], []
    for f, (code, button_pressed, lever_present, button_present, supply_ok) in enumerate(raws):
        threshold, hysteresis = changes.get(f, (threshold, hysteresis))
        present = (lever_present, button_present)
        good = supply_ok if isinstance(supply_ok, tuple) else (supply_ok, supply_ok)
        nm_cause = [None, None]
        for k in range(2):
            if not present[k]:
                cause = "absent"
            elif not good[k]:
                cause = "supply_fault"
            else:
                cause = None
            if cause:
                last_cause[k] = f
                if k == 0:
                    lever_cause = cause
            if f - last_cause[k] < n:
                nm_cause[k] = cause or (lever_cause if k == 0 else "held")
        if nm_cause[0] is None and code is None:
            nm_cause[0] = "no_reading"
        word = 0
        for k in range(2):
            if nm_cause[k]:
                state[k] = None
                if k == 0:
                    pressed = False
                word |= 1 << (k + 8)
                continue
            if k == 0:
                if code >= threshold:
                    pressed = True
                elif code <= threshold - hysteresis:
                    pressed = False
                reading = pressed
            else:
                reading = button_pressed
            if state[k] is None:
                state[k], last_transition[k] = reading, f
            elif f - last_transition[k] >= n and reading != state[k]:
                state[k], last_transition[k] = reading, f
            word |= state[k] << k
        words.append(word)
        lever_nm.append(nm_cause[0])
    return words, lever_nm
