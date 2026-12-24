"""The bench stand-in's PIO programs (design §13 stage 2; plan Task 10), run cycle by cycle on
tests/pio_block.py, with the words `pio_words --standin` prints from `firmware/standin/*.pio`.

The stand-in plays the board's side of the link: `tick_tx` sends the ticks, `frame_rx` receives
the hub's frames, and `edge_stamp`, run by two machines per line, stamps the photodiode edge
lines. Two clocks meet here, the hub's and the stand-in's, each a crystal; a waveform one side
drives is redrawn on the other side's clock at a relative offset of ±100 ppm (the hub's crystal is
within ±100 ppm all-in, design §7). Every time is in system cycles of the interpreter's 150 MHz
clock: a statement about the programs, never a measurement of silicon (the bench's, §13).
"""

import json
import math
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from pio_block import Block, Config, Program, Waveform

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import linkref  # noqa: E402

TX, RX, EDGE = 0, 1, 2  # the interpreter's GPIO numbers: the stand-in's transmitter, receiver, an edge line
SYNC = 2  # the input synchronizer's cycles (RP2350 data sheet §11.5.6.3, p. 824)
FRAME = 3000  # system cycles a frame: 150 MHz / 50 kHz
FED = 0x100  # bit 8 of every word the firmware writes to tick_tx


def _pio_words(*args):
    cargo = shutil.which("cargo")
    assert cargo, "cargo is not on PATH: these tests run the words firmware/pio assembles"
    proc = subprocess.run(
        [cargo, "run", "--quiet", "--locked", "-p", "xmultitap-pio", "--bin", "pio_words", "--", *args],
        capture_output=True, text=True, cwd=ROOT, timeout=900,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def raw():
    return _pio_words("--standin")


@pytest.fixture(scope="module")
def programs(raw):
    return {name: Program.from_json(d) for name, d in raw.items()}


@pytest.fixture(scope="module")
def hub():
    return {name: Program.from_json(d) for name, d in _pio_words().items()}


@pytest.fixture(scope="module")
def config():
    return _pio_words("--config")


def redraw(trace, ppm, offset):
    """A pin's output trace, as the pad changes another clock sees: a level written at the end of
    cycle n holds from time n + 1, and each of these cycles lasts 1 + ppm·10⁻⁶ of the other's."""
    scale = 1 + ppm * 1e-6
    initial = trace[0][1] ^ 1 if trace else 1
    return Waveform(initial, [((n + 1) * scale + offset, level) for n, level in trace])


def levels(trace, start, stop):
    """The level a traced pin holds during each cycle from start to stop."""
    out, level, i = [], None, 0
    for c in range(start, stop):
        while i < len(trace) and trace[i][0] < c:
            level = trace[i][1]
            i += 1
        out.append(level)
    return out


def expected_8n1(value, cycles_per_bit):
    return [b for b in [0] + [(value >> i) & 1 for i in range(8)] + [1] for _ in range(cycles_per_bit)]


# --- the words are the listing ------------------------------------------------------------------


def test_words_are_the_listing(programs, raw):
    """Hand encodings from the data sheet's Table 1014 (pp. 802-803), independent of the assembler."""
    expect = {
        "tick_tx": ([0x80A0, 0xA047, 0xB822, 0x0043, 0xE020, 0x8080, 0xA0C7, 0x8000, 0xF527,
                     0x6001, 0x0449], 2, 10, 2, True),
        "frame_rx": ([0x20A0, 0x2220, 0x00C1, 0xE327, 0x4001, 0x0444, 0x00CB, 0x4021, 0x4077,
                      0x8000, 0x0000, 0x4078, 0x8000], 1, 12, 0, False),
        "edge_stamp": ([0xE041, 0xE041, 0xE020, 0x0013, 0x403F, 0x4041, 0x8000, 0x0048, 0x0049,
                        0x004A, 0x004B, 0x00CA, 0x403F, 0x4061, 0x8000, 0x0050, 0x0051, 0x0052,
                        0x0053, 0x00C4, 0x0053], 19, 20, 0, False),
    }
    assert set(programs) == set(expect)
    for name, (words, target, wrap, count, optional) in expect.items():
        p = programs[name]
        assert [hex(w) for w in p.words] == [hex(w) for w in words], name
        assert (p.wrap_target, p.wrap) == (target, wrap), name
        assert (p.sideset_count, p.sideset_optional, p.sideset_pindirs) == (count, optional, False), name
    assert raw["edge_stamp"]["public"] == {"entry_a": 1, "entry_b": 0}


def test_the_programs_fit_two_blocks(programs):
    """tick_tx and frame_rx share one PIO block, the four edge machines another, one copy of
    edge_stamp: each within a block's 32 words."""
    assert len(programs["tick_tx"].words) + len(programs["frame_rx"].words) <= 32
    assert len(programs["edge_stamp"].words) <= 32


# --- tick_tx ------------------------------------------------------------------------------------


def tick_run(programs, config, *, divider, feeds, cycles):
    """tick_tx with its gap word first, then each (available at cycle, tick byte) fed."""
    block = Block()
    sm = block.add(programs["tick_tx"], Config(divider=divider, out_base=TX, sideset_base=TX))
    sm.queue_tx([config["standin"]["tick_tx_gap"][str(divider)]])
    for at, byte in feeds:
        sm.queue_tx([FED | byte], at=at)
    block.run(cycles)
    return block, sm


@pytest.mark.parametrize("divider", (1, 2))
def test_tick_tx_period(programs, config, divider):
    """Every tick's start bit comes exactly 3000 system cycles after the last, the FIFO fed or not:
    ticks 5 and 6 find it empty and go out as 0x00, and their pushes say so."""
    sent = [0x00, 0x41, 0x82, 0xFF, 0x3F, None, None, 0xA5, 0x5A, 0xC0]
    feeds = [(0, b) for b in sent[:5]] + [(7 * FRAME + 100, b) for b in sent[7:]]
    block, sm = tick_run(programs, config, divider=divider, feeds=feeds, cycles=11 * FRAME)
    trace = block.trace[TX]
    first = config["standin"]["tick_start_cycle_0"][str(divider)]
    assert first == ((2 + 1 + config["standin"]["tick_tx_gap"][str(divider)] + 1 + 4) * divider)
    assert first < FRAME
    starts = [first + k * FRAME for k in range(len(sent))]
    falls = [c for c, lv in trace if lv == 0]
    assert falls[0] == starts[0]
    bit = 6 * divider
    for k, (start, byte) in enumerate(zip(starts, sent)):
        on_line = 0x00 if byte is None else byte
        assert levels(trace, start + 1, start + 1 + 10 * bit) == expected_8n1(on_line, bit), f"tick {k}"
        # Lit from the stop bit until the next tick's start bit (written at the end of its cycle).
        assert set(levels(trace, start + 1 + 10 * bit, start + FRAME + 1)) == {1}, f"after tick {k}"
    # The start edges themselves, read from the line alone (a fall after the line was lit longer
    # than a byte): one every 3000 cycles exactly.
    # (The run's 3000·11 cycles hold an eleventh tick, from the empty FIFO again.)
    starts_seen = [c for (p, _), (c, lv) in zip(trace, trace[1:]) if lv == 0 and c - p > 10 * bit]
    assert starts_seen[:len(sent)] == starts
    assert [b - a for a, b in zip(starts_seen, starts_seen[1:])] == [FRAME] * len(sent)
    # Each tick's word comes back, pushed in the state-machine cycle before its start bit;
    # an empty FIFO's tick comes back as 0, without bit 8.
    pushed = sm.pushes[:len(sent)]
    assert [w for _, w in pushed] == [0 if b is None else FED | b for b in sent]
    assert [c for c, _ in pushed] == [s - divider for s in starts]


def test_tick_tx_gap_makes_one_frame_at_either_divider(config):
    gaps = config["standin"]["tick_tx_gap"]
    assert (gaps["1"] + 60, 2 * (gaps["2"] + 60)) == (FRAME, FRAME)


@pytest.mark.parametrize("ppm", (-100, 100))
def test_the_hub_s_tick_rx_reads_the_stand_in_s_ticks(programs, hub, config, ppm):
    """The stand-in's ticks, redrawn on the hub's clock, decode on the hub's own tick_rx: every
    byte, and every CONVST 3000 stand-in cycles after the last."""
    rng = random.Random(0x7AC5 + ppm)
    sent = [rng.randrange(256) for _ in range(20)]
    block, _ = tick_run(programs, config, divider=1, feeds=[(0, b) for b in sent], cycles=21 * FRAME - 100)
    hub_block = Block({1: redraw(block.trace[TX], ppm, 0.37)})
    rx = hub_block.add(hub["tick_rx"], Config(in_base=1, jmp_pin=1, sideset_base=3))
    hub_block.run(int(22 * FRAME * (1 + ppm * 1e-6)))
    assert [w for _, w in rx.pushes] == sent
    convst = [c for c, lv in hub_block.trace[3] if lv == 1]
    gaps = [b - a for a, b in zip(convst, convst[1:])]
    assert len(convst) == len(sent)
    assert all(abs(g - FRAME * (1 + ppm * 1e-6)) <= 1 for g in gaps)


# --- frame_rx -----------------------------------------------------------------------------------


N_FRAMES = 10_000


@pytest.fixture(scope="module")
def link_stream():
    """10,000 v1.2 frames of random channels, slow and digital words, back to back."""
    rng = random.Random(0xF4A3E)
    out = bytearray()
    for i in range(N_FRAMES):
        channels = [rng.randrange(-31129, 32768) for _ in range(9)]
        digital = rng.choice([0x0000, 0x0001, 0x0002, 0x0003, 0x0100, 0x0200, 0x0300])
        out += linkref.encode_frame(i % 64, i % 4, channels, rng.randrange(65536), version="1.2",
                                    digital=digital)
    assert len(out) == 27 * N_FRAMES
    return bytes(out)


@pytest.fixture(scope="module")
def link_tx_trace(hub, link_stream):
    """The hub's link_tx sending the stream back to back, cycle by cycle on the hub's clock."""
    block = Block()
    sm = block.add(hub["link_tx"], Config(out_base=TX, sideset_base=TX))
    sm.queue_tx(link_stream)
    block.run(len(link_stream) * 60 + 200)
    return block.trace[TX]


@pytest.mark.parametrize("ppm", (-100, 100))
def test_frame_rx_decodes_link_tx(programs, link_stream, link_tx_trace, ppm):
    """Every byte of 10,000 frames the hub's link_tx sends arrives through the stand-in's frame_rx,
    at relative clock offsets of ±100 ppm, and the bytes make 10,000 good frames."""
    line = redraw(link_tx_trace, ppm, 0.41)
    block = Block({RX: line})
    rx = block.add(programs["frame_rx"], Config(in_base=RX, jmp_pin=RX))
    block.run(math.ceil((len(link_stream) * 60 + 200) * (1 + ppm * 1e-6)) + 100)
    assert [w for _, w in rx.pushes if w > 0xFF] == []  # no framing error
    got = bytes(w for _, w in rx.pushes)
    assert got == link_stream
    results = linkref.receive(got, version="1.2")["results"]
    assert len(results) == N_FRAMES and all(r["ok"] for r in results)


def test_frame_rx_reports_a_dark_stop_bit_and_waits_for_light(programs):
    """A byte whose stop bit is dark is pushed with bit 8 set; a dark line gives that one byte,
    then nothing until light (as tick_rx)."""
    bit = 6
    changes = [(20.0, 0), (2000.0, 1)]  # dark from 20 to 2000: a zero byte with a dark stop bit
    byte = [(3000.0 + k * bit, b) for k, b in enumerate([0] + [(0x3C >> i) & 1 for i in range(8)] + [1])]
    level, waveform = 1, []
    for t, b in changes + byte:
        if b != level:
            waveform.append((t, b))
            level = b
    block = Block({RX: Waveform(1, waveform)})
    rx = block.add(programs["frame_rx"], Config(in_base=RX, jmp_pin=RX))
    block.run(3100)
    assert [w for _, w in rx.pushes] == [0x100, 0x3C]


# --- edge_stamp ---------------------------------------------------------------------------------


def edge_block(programs, raw, line):
    """Machines A and B on one edge line, enabled together, A at entry_a and B at entry_b."""
    block = Block({EDGE: line})
    a = block.add(programs["edge_stamp"], Config(jmp_pin=EDGE))
    b = block.add(programs["edge_stamp"], Config(jmp_pin=EDGE))
    a.pc = raw["edge_stamp"]["public"]["entry_a"]
    b.pc = raw["edge_stamp"]["public"]["entry_b"]
    return block, a, b


def look_cycle(word, first):
    """The cycle of the look that made a word: X counts down from 0 once every two cycles."""
    x31 = word & 0x7FFF_FFFF
    return (first + 2 * ((-x31) % 2**31)) % 2**32


def records(sm, first):
    return [(w >> 31, look_cycle(w, first)) for _, w in sm.pushes]


def test_edge_stamp_resolution(programs, raw, config):
    """Each transition, rising or falling, at any point within a cycle, is stamped by one of the
    two machines to the cycle it arrived (the first cycle boundary at or after it), plus the
    synchronizer's two; the other machine stamps it one cycle later."""
    s = config["standin"]
    assert (s["EDGE_FIRST_LOOK_A"], s["EDGE_FIRST_LOOK_B"], s["INPUT_SYNC_CYCLES"]) == (3, 4, SYNC)
    assert s["EDGE_LEVEL"] == 1 << 31
    rng = random.Random(0xED6E)
    times, level, t = [], 0, 30.0
    for k in range(400):
        t = math.floor(t) + 20 + rng.randrange(0, 13) + (k % 7) / 7  # whole and fractional cycles
        times.append(t)
    changes = [(t, (k + 1) % 2) for k, t in enumerate(times)]  # rise, fall, rise, ...
    block, a, b = edge_block(programs, raw, Waveform(0, changes))
    block.run(int(times[-1]) + 40)
    ra, rb = records(a, s["EDGE_FIRST_LOOK_A"]), records(b, s["EDGE_FIRST_LOOK_B"])
    assert len(ra) == len(rb) == len(times)
    for (t, lv), (la, ca), (lb, cb) in zip(changes, ra, rb):
        arrived = math.ceil(t)
        assert la == lb == lv
        assert min(ca, cb) - SYNC == arrived, (t, ca, cb)
        assert abs(ca - cb) == 1
        assert ca % 2 == 1 and cb % 2 == 0  # A looks in the odd cycles, B in the even


def test_a_line_lit_at_start_gives_one_record_of_light(programs, raw, config):
    s = config["standin"]
    block, a, b = edge_block(programs, raw, Waveform(1, []))
    block.run(200)
    assert records(a, s["EDGE_FIRST_LOOK_A"]) == [(1, 3)]
    assert records(b, s["EDGE_FIRST_LOOK_B"]) == [(1, 4)]


def test_a_transition_during_a_record_is_stamped_at_the_next_look(programs, raw, config):
    """A pulse shorter than a record's eight cycles still gives both records, the second late:
    late, never lost."""
    s = config["standin"]
    block, a, b = edge_block(programs, raw, Waveform(0, [(100.5, 1), (103.5, 0), (200.0, 1)]))
    block.run(260)
    ra, rb = records(a, s["EDGE_FIRST_LOOK_A"]), records(b, s["EDGE_FIRST_LOOK_B"])
    merged = [min(x, y) for (_, x), (_, y) in zip(ra, rb)]
    assert [lv for lv, _ in ra] == [lv for lv, _ in rb] == [1, 0, 1]
    assert merged[0] - SYNC == 101  # on time
    assert 104 < merged[1] - SYNC <= 101 + 8  # late, by at most the record's eight cycles
    assert merged[2] - SYNC == 200  # on time again


def test_the_count_runs_through_every_record(programs, raw, config):
    """Between two records the count loses no cycle: 300 pulses, then a transition long after,
    still stamped to the cycle."""
    s = config["standin"]
    changes, t = [], 50.0
    for k in range(300):
        changes += [(t, 1), (t + 12.25, 0)]
        t += 25.5
    changes.append((20_000.75, 1))
    block, a, b = edge_block(programs, raw, Waveform(0, changes))
    block.run(20_100)
    ra, rb = records(a, s["EDGE_FIRST_LOOK_A"]), records(b, s["EDGE_FIRST_LOOK_B"])
    assert len(ra) == len(rb) == 601
    assert min(ra[-1][1], rb[-1][1]) - SYNC == 20_001
