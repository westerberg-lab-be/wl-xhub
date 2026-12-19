"""The hub link's independent reference, format v1.1, in plain Python.

Written from the design's §8 (with §8.7, the details agreed with wl-sync on 2026-12-19) and the
build plan's Calls 3-6 alone, never from the Rust in `firmware/link/`, so that the two can check
each other: `tools/make_golden.py` writes `golden/link-v1.1/cases.json` from this file, and the
Rust must reproduce every case byte for byte. It is slow and plain on purpose; it is a reading of
the text, not firmware. Standard library only.

What it covers:
- `crc16`: CRC-16/IBM-3740, bit by bit from its parameters (§8.7).
- `encode_tick`, `decode_tick`: the board's tick byte (§8.2).
- `encode_frame`, `decode_frame`: the hub's data frame (§8.3).
- `receive`: the reference receiver's rule over a byte stream, and its count of failed sync
  candidates, `resync_candidates` (golden/link-v1.1/README.md).
- `encode_command`: the flagged command chunks (§8.5; Calls 4, 5).
- `judge_command`, `read_commands`: the hub's verdict on a run of chunks, and on a sequence of
  tick chunks from power-up (§8.5, §8.7).
- `SlowState`, `slow_word`, `read_slow`: the 64 slow-word sub-slots (§8.4; Call 6), and the board's
  reading of them; `slow_state_expect`, `slow_state_from_expect`: a state in the golden files' form.
"""

from __future__ import annotations

from dataclasses import dataclass

SYNC = 0xA5  # the data frame's first byte (§8.3)
IDLE = 0x55  # the byte the hub sends while starting or down (§8.6)
N_CH_MIN = 8  # the board accepts 8 <= n_ch <= 16 (§8.3)
N_CH_MAX = 16
NOT_MEASURED = -32768  # 0x8000: "not measured" for that channel this frame (§8.3)
FORMAT_VERSION = 1  # slow word, sub-slot 0, high byte (§8.4)
FLAG = 0x20  # a tick chunk's command flag, bit 5 (§8.2, §8.5)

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


# --- The data frame (§8.3) ------------------------------------------------------------------------
def encode_frame(counter: int, frame_lo: int, channels: list[int], slow: int) -> bytes:
    """The data frame for these fields; n_ch is len(channels).

    Any n_ch from 0 to 255 is encoded with a correct CRC, so that the golden files can hold frames
    the board must refuse (n_ch outside 8-16); a hub never sends one.
    Layout: 0xA5; seq = counter (6 bits) << 2 | frame_lo; n_ch; each channel as 16-bit two's
    complement little-endian; the slow word little-endian; the CRC-16 little-endian over every byte
    from 1 to the one before it.
    """
    if not 0 <= counter <= 63:
        raise ValueError(f"counter {counter} is not 6 bits")
    if not 0 <= frame_lo <= 3:
        raise ValueError(f"frame_lo {frame_lo} is not 2 bits")
    if not 0 <= len(channels) <= 255:
        raise ValueError("n_ch must fit a byte")
    if not 0 <= slow <= 0xFFFF:
        raise ValueError(f"slow word {slow} is not 16 bits")
    body = bytearray([counter << 2 | frame_lo, len(channels)])
    for value in channels:
        if not -32768 <= value <= 32767:
            raise ValueError(f"channel value {value} is not 16-bit two's complement")
        body += (value & 0xFFFF).to_bytes(2, "little")
    body += slow.to_bytes(2, "little")
    return bytes([SYNC]) + bytes(body) + crc16(body).to_bytes(2, "little")


def frame_length(n_ch: int) -> int:
    """7 + 2 * n_ch bytes (§8.3): sync, seq, n_ch, the channels, the slow word, the CRC."""
    return 7 + 2 * n_ch


def decode_frame(data: bytes) -> dict:
    """Read one data frame from the start of `data`; bytes after the frame are not read.

    Judged in this order, the first failure wins:
    - no byte at all: short;
    - a first byte other than 0xA5: no_sync;
    - fewer than 3 bytes (no n_ch yet): short;
    - n_ch outside 8-16: bad_nch (§8.3: handled like a CRC failure);
    - fewer than 7 + 2 * n_ch bytes: short;
    - the CRC in the frame (`got`) differs from the CRC recomputed over bytes 1 to the one before
      it (`want`): bad_crc.
    A good frame gives its fields; `not_measured` lists the channels holding 0x8000.
    """
    if not data:
        return {"ok": False, "error": "short"}
    if data[0] != SYNC:
        return {"ok": False, "error": "no_sync"}
    if len(data) < 3:
        return {"ok": False, "error": "short"}
    n_ch = data[2]
    if not N_CH_MIN <= n_ch <= N_CH_MAX:
        return {"ok": False, "error": "bad_nch", "n_ch": n_ch}
    end = frame_length(n_ch)
    if len(data) < end:
        return {"ok": False, "error": "short"}
    got = int.from_bytes(data[end - 2 : end], "little")
    want = crc16(data[1 : end - 2])
    if got != want:
        return {"ok": False, "error": "bad_crc", "got": got, "want": want}
    seq = data[1]
    channels = [int.from_bytes(data[3 + 2 * k : 5 + 2 * k], "little", signed=True) for k in range(n_ch)]
    return {
        "ok": True,
        "counter": seq >> 2,
        "frame_lo": seq & 0b11,
        "n_ch": n_ch,
        "channels": channels,
        "not_measured": [k for k, v in enumerate(channels) if v == NOT_MEASURED],
        "slow": int.from_bytes(data[end - 4 : end - 2], "little"),
    }


def receive(stream: bytes) -> dict:
    """The reference receiver's rule: every result a byte stream gives, in order, and how many
    sync candidates failed.

    Hunting, every byte other than 0xA5 is skipped (the hub's idle 0x55 among them). A 0xA5 begins
    a candidate frame. Its third byte, n_ch, is judged at once: outside 8-16 the candidate fails
    (bad_nch). Otherwise the candidate ends 7 + 2 * n_ch bytes after its 0xA5 and is judged by its
    CRC: a good frame, or a failed candidate (bad_crc). After a good frame, hunting resumes after
    its last byte. After a failed candidate, hunting resumes at the byte after its 0xA5: its other
    bytes are scanned again, so a frame cut short never swallows a good frame behind it. A
    candidate still incomplete when the stream ends gives nothing.

    `resync_candidates` counts every candidate that failed, those found while scanning again
    included: a diagnostic of the receiver's hunting, agreed with wl-sync on 2026-12-19. It is not
    the board's bad-frame count, which is per tick (§8.7) and is not the receiver's to give.
    Returns {"results": [...], "resync_candidates": n}.
    """
    results = []
    failed = 0
    i = 0
    while i < len(stream):
        if stream[i] != SYNC:
            i += 1
            continue
        if i + 3 > len(stream):
            break
        n_ch = stream[i + 2]
        if not N_CH_MIN <= n_ch <= N_CH_MAX:
            results.append({"ok": False, "error": "bad_nch", "n_ch": n_ch})
            failed += 1
            i += 1
            continue
        end = i + frame_length(n_ch)
        if end > len(stream):
            break
        result = decode_frame(stream[i:end])
        results.append(result)
        if result["ok"]:
            i = end
        else:
            failed += 1
            i += 1
    return {"results": results, "resync_candidates": failed}


# --- Commands (§8.5; Calls 4 and 5) ---------------------------------------------------------------
OPCODES = {"PD_THRESH": 1, "PING": 2}


def encode_command(command: dict) -> bytes:
    """The flagged chunks of one command, without the idle chunks around it.

    Every chunk has bit 5 set and carries 5 data bits. Opcode, then the payload (most significant
    first, padded with leading zero bits), then the check = (opcode + every payload chunk's data
    value) mod 32 (Call 4). PD_THRESH: payload 5 chunks = 25 bits, one zero pad bit, then PD1 and
    PD2, 12 bits each. PING: no payload.
    """
    op = command["op"]
    if op == "PD_THRESH":
        pd1, pd2 = command["pd1"], command["pd2"]
        for v in (pd1, pd2):
            if not 0 <= v <= 0xFFF:
                raise ValueError(f"threshold {v} is not 12 bits")
        bits = pd1 << 12 | pd2  # bit 24, the pad, is zero
        payload = [(bits >> shift) & 0x1F for shift in (20, 15, 10, 5, 0)]
    elif op == "PING":
        payload = []
    else:
        raise ValueError(f"no opcode {op!r} in format v1.1")
    opcode = OPCODES[op]
    check = (opcode + sum(payload)) % 32
    return bytes(FLAG | value for value in [opcode, *payload, check])


PAYLOAD_CHUNKS = {1: 5, 2: 0}  # opcode -> payload chunks (§8.5): PD_THRESH 5, PING none
RESULTS = {"accepted": 0, "bad_check": 1, "unknown_opcode": 2, "bad_length": 3}  # sub-slot 13's codes


def judge_command(run: bytes) -> dict:
    """The hub's verdict on one run of flagged chunks, judged when the idle chunk closing it
    arrives (§8.7). `run` holds the chunks as sent (bit 5 set; bits 7..6, a tick's frame_lo, are
    not part of a chunk and must be zero here).

    The first chunk's data bits are the opcode; the last chunk's are the check reported in the ack
    (for a run of one chunk, the opcode chunk is also its last). Rejections, first match wins
    (§8.7): an opcode other than 1 or 2 -> unknown_opcode; a run length other than 2 + the
    opcode's payload chunks -> bad_length; a check other than (opcode + every payload chunk's data
    value) mod 32, or a PD_THRESH pad bit not zero -> bad_check. Otherwise the command is accepted.
    """
    if not run:
        raise ValueError("a run holds at least one flagged chunk")
    for chunk in run:
        if not FLAG <= chunk <= 0x3F:
            raise ValueError(f"chunk {chunk:#x} is not a flagged 6-bit chunk")
    values = [chunk & 0x1F for chunk in run]
    opcode, check = values[0], values[-1]

    def rejected(why: str) -> dict:
        return {"verdict": "rejected", "why": why, "opcode": opcode, "check": check, "result": RESULTS[why]}

    if opcode not in PAYLOAD_CHUNKS:
        return rejected("unknown_opcode")
    if len(values) != 2 + PAYLOAD_CHUNKS[opcode]:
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
    if bits >> 24:  # the one pad bit ahead of PD1 and PD2
        return rejected("bad_check")
    return {"verdict": "accepted", "op": "PD_THRESH", "pd1": bits >> 12, "pd2": bits & 0xFFF, **ack}


def read_commands(chunks: bytes) -> list[dict]:
    """Every verdict a hub gives for a sequence of tick chunks, from power-up (§8.5, §8.7).

    A chunk with bit 5 clear is idle, whatever its data bits. Until it has seen an idle chunk the
    hub ignores flagged chunks, so it never starts reading a command partway. After that, a run of
    flagged chunks is a command, judged (`judge_command`) when the idle chunk that closes it
    arrives; a run the sequence ends inside gives nothing. (A break in the ticks, which also
    discards and waits for idle, is not a chunk and has no place in this sequence.)
    """
    verdicts = []
    seen_idle = False
    run = bytearray()
    for chunk in chunks:
        if not 0 <= chunk <= 0x3F:
            raise ValueError(f"chunk {chunk:#x} is not 6 bits")
        if not chunk & FLAG:
            if run:
                verdicts.append(judge_command(bytes(run)))
                run.clear()
            seen_idle = True
        elif seen_idle:
            run.append(chunk)
    return verdicts


# --- The slow word (§8.4; Call 6) -----------------------------------------------------------------
@dataclass(frozen=True)
class SlowState:
    """What the slow word reports, one field per item of §8.4. Values wider than their sub-slot's
    field are masked to it (phantom currents saturate at 255, as Call 6 says)."""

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
    reasons: tuple[int, ...]  # 8 reasons, 4 bits each (§11)
    lost_ticks: int  # wrapping byte
    rejected: int  # rejected commands of any reason, wrapping byte
    phantom_100ua: tuple[int, int]  # mic 1, mic 2 phantom current, 0.1 mA


def slow_word(s: SlowState, sub: int) -> int:
    """The 16-bit slow word for sub-slot `sub` (0-63), bit by bit as Call 6 (§8.7) lists it."""
    if not 0 <= sub <= 63:
        raise ValueError(f"sub-slot {sub} is not 0-63")
    lo_hi = lambda lo, hi: (lo & 0xFF) | (hi & 0xFF) << 8  # noqa: E731
    if sub == 0:
        return lo_hi(s.fw[0], FORMAT_VERSION)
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
        word = 0
        for k in range(4):
            word |= (s.reasons[4 * (sub - 20) + k] & 0xF) << 4 * k
        return word
    if sub == 22:
        return lo_hi(s.lost_ticks, s.rejected)
    if sub == 23:
        return lo_hi(min(s.phantom_100ua[0], 255), min(s.phantom_100ua[1], 255))
    return 0x0000  # 17, 18, 24-63: reserved


def read_slow(words: list[int]) -> SlowState:
    """The board's reading of the 64 sub-slots, `words[k]` being sub-slot k, by Call 6 (§8.7): each
    field from its own bits. The format version (sub-slot 0's high byte) and the bits Call 6 sends
    as zero are not part of the state."""
    if len(words) != 64:
        raise ValueError(f"{len(words)} words, not 64")
    lo = lambda w: w & 0xFF  # noqa: E731
    hi = lambda w: w >> 8 & 0xFF  # noqa: E731
    temp = words[10] & 0xFFFF
    w13 = words[13]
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
        nm_flags=lo(words[19]),
        clip_flags=hi(words[19]),
        reasons=tuple(words[20 + k // 4] >> 4 * (k % 4) & 0xF for k in range(8)),
        lost_ticks=lo(words[22]),
        rejected=hi(words[22]),
        phantom_100ua=(lo(words[23]), hi(words[23])),
    )


def slow_state_expect(s: SlowState) -> dict:
    """A state in the golden `slow` cases' form (golden/link-v1.1/README.md), keys in a fixed order."""
    return {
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
        "nm_flags": s.nm_flags,
        "clip_flags": s.clip_flags,
        "reasons": list(s.reasons),
        "lost_ticks": s.lost_ticks,
        "rejected": s.rejected,
        "phantom_100ua": list(s.phantom_100ua),
    }


def slow_state_from_expect(e: dict) -> SlowState:
    """The state a golden `slow` case's `expect` holds."""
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
    )
