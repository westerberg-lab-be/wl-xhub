"""The hub's PIO programs (design §6, §7, §8.1), run cycle by cycle on tests/pio_block.py.

The words are the ones the firmware loads: `firmware/pio`'s `pio_words` binary prints what
`pio`'s assembler made of the `.pio` files, and `pio_words --config` the constants the firmware
configures the state machines with. Every time here is in system clock cycles of the
interpreter (150 MHz, design §6): a statement about the programs, never a measurement of silicon.

The board's clock and the hub's differ (design §7: the hub's crystal is within ±100 ppm all-in,
wl-sync's board within ±65 ppm), so every received waveform is drawn on the board's clock at
each relative offset in OFFSETS_PPM, up to the sum, ±165 ppm.
"""

import hashlib
import json
import os
import random
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

import ads8588s as adc_model
from pio_block import Block, Config, Program, Waveform, level_at, rises
from piosim import Unmodelled

ROOT = Path(__file__).resolve().parents[1]

RX, CONVST, TX = 0, 1, 2  # the interpreter's GPIO numbers for the link's receiver, CONVST, transmitter
OFFSETS_PPM = (-165, -100, 0, 100, 165)
PHASES = range(6)  # start edges at k/6 of a state-machine cycle
SYNC = 2  # the input synchronizer's cycles (RP2350 data sheet §11.5.6.3, p. 824)
FRAME = 3000  # system cycles a frame: 150 MHz / 50 kHz
SPACING = {2: 1500, 3: 1000, 4: 750}  # the brief's sample spacing, by R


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
def programs():
    return {name: Program.from_json(d) for name, d in _pio_words().items()}


@pytest.fixture(scope="module")
def config():
    return _pio_words("--config")


def uart(starts, bit, *, stop=1):
    """A lit line carrying one 8N1 byte, LSB first, from each (start time, value); light = 1."""
    changes, level = [], 1
    for t0, value in starts:
        bits = [0] + [(value >> i) & 1 for i in range(8)] + [stop, 1]
        for k, b in enumerate(bits):
            if b != level:
                changes.append((t0 + k * bit, b))
                level = b
    return Waveform(1, changes)


def tick_block(programs, line, *, divider=1, phase=0, timer_words=None):
    block = Block({RX: line})
    rx = block.add(
        programs["tick_rx"],
        Config(divider=divider, phase=phase, in_base=RX, jmp_pin=RX, sideset_base=CONVST),
    )
    if timer_words is not None:
        timer = block.add(programs["sample_timer"], Config(sideset_base=CONVST))
        timer.queue_tx(timer_words)
    return block, rx


def convst_rises(block):
    return rises(block.trace.get(CONVST, []))


def bytes_received(rx):
    return [word for _, word in rx.pushes]


def decode_run(programs, values, *, ppm, phase_frac, divider=1, spacing=80, stop=1):
    """Each value as its own byte, a start edge every `spacing` state-machine cycles of the board's
    clock, each `phase_frac` of a state-machine cycle into the hub's clock."""
    scale = 1 + ppm * 1e-6
    bit = 6 * divider * scale
    starts = [(20 + i * spacing * divider * scale + phase_frac * divider, v) for i, v in enumerate(values)]
    block, rx = tick_block(programs, uart(starts, bit, stop=stop), divider=divider)
    block.run(int(starts[-1][0] + 12 * bit) + 20)
    return block, rx, starts


# --- the words are the listing ------------------------------------------------------------------


def test_words_are_the_listing(programs):
    """The assembler's words, against hand encodings from the data sheet's Table 1014 (pp. 802-803):
    the interpreter and the firmware read the same words, so both must mean the listing."""
    expect = {
        "tick_rx": ([0x20A0, 0x2220, 0x00C1, 0xDB00, 0xF027, 0x4001, 0x0445, 0x00CC,
                     0x4021, 0x4077, 0x8000, 0x0000, 0x4078, 0x8000], 1, 13),
        "sample_timer": ([0x80A0, 0xA0C7, 0x80A0, 0x20C0, 0xA027, 0xA146, 0x0046, 0xBB27, 0x1086], 3, 8),
        "link_tx": ([0x9DA0, 0xF527, 0x6001, 0x0442], 0, 3),
        # Two side-set bits, not optional: bits 12..11 side-set (CS, SCLK), 10..8 delay.
        "adc": ([0x38A2, 0x580F, 0x5871, 0x9000, 0xF043, 0xF02F, 0xA342, 0x5002,
                 0x1246, 0x8000, 0xE02F, 0x0187, 0xA942, 0x3822], 0, 13),
    }
    assert set(programs) == set(expect)
    for name, (words, target, wrap) in expect.items():
        p = programs[name]
        assert [hex(w) for w in p.words] == [hex(w) for w in words], name
        assert (p.wrap_target, p.wrap) == (target, wrap), name
        side = (2, False, False) if name == "adc" else (2, True, False)
        assert (p.sideset_count, p.sideset_optional, p.sideset_pindirs) == side, name


def test_tick_rx_and_sample_timer_share_one_block(programs):
    """They share IRQ 0 and the CONVST pin, so they must fit one PIO block's 32 words together."""
    assert len(programs["tick_rx"].words) + len(programs["sample_timer"].words) <= 32


# --- tick_rx ------------------------------------------------------------------------------------


@pytest.mark.parametrize("ppm", OFFSETS_PPM)
def test_every_byte_decodes(programs, ppm):
    for k in PHASES:
        block, rx, starts = decode_run(programs, range(256), ppm=ppm, phase_frac=k / 6)
        assert bytes_received(rx) == list(range(256)), f"phase {k}/6"
        assert len(convst_rises(block)) == 256, f"phase {k}/6"


@pytest.mark.parametrize("ppm", OFFSETS_PPM)
def test_convst_a_constant_delay_after_the_start_edge(programs, config, ppm):
    delay = config["CONVST_DELAY_CYCLES"]
    assert delay >= 3  # plan Call 13
    rng = random.Random(0x7C1C + ppm)
    values = [rng.randrange(256) for _ in range(1000)]
    scale = 1 + ppm * 1e-6
    starts, t = [], 20.0
    for v in values:
        t += rng.uniform(70, 90) * scale
        starts.append((t, v))
    block, rx = tick_block(programs, uart(starts, 6 * scale))
    block.run(int(t) + 100)
    assert bytes_received(rx) == values
    got = convst_rises(block)
    assert len(got) == len(starts)
    delays = [c - t0 for c, (t0, _) in zip(got, starts)]
    # The synchronizer's two cycles, the program's CONVST_DELAY_CYCLES, and under one cycle of
    # quantization of an edge that falls anywhere in a cycle.
    assert min(delays) >= SYNC + delay
    assert max(delays) < SYNC + delay + 1
    assert max(delays) - min(delays) <= 1


def test_convst_is_high_for_four_cycles(programs, config):
    block, rx, starts = decode_run(programs, [0x00, 0xFF, 0x5A], ppm=0, phase_frac=0.5)
    trace = block.trace[CONVST]
    assert [lv for _, lv in trace] == [1, 0] * 3
    assert all(fall - rise == config["CONVST_HIGH_CYCLES"] == 4
               for (rise, _), (fall, _) in zip(trace[::2], trace[1::2]))


@pytest.mark.parametrize("ppm", (-165, 0, 165))
def test_a_glitch_shorter_than_half_a_bit_raises_no_convst_and_no_byte(programs, ppm):
    scale = 1 + ppm * 1e-6
    for width in (0.5, 1.0, 1.5, 2.0, 2.5, 2.99):
        for k in PHASES:
            t0 = 20 + k / 6
            after = 200.0
            block, rx = tick_block(programs, then_a_byte([(t0, 0), (t0 + width, 1)], after, 0xA5, 6 * scale))
            block.run(int(after + 80))
            got = convst_rises(block)
            assert len(got) == 1 and got[0] > after, f"width {width}, phase {k}/6: {got}"
            assert bytes_received(rx) == [0xA5], f"width {width}, phase {k}/6"


@pytest.mark.parametrize("ppm", OFFSETS_PPM)
def test_a_low_stop_bit_is_a_framing_error(programs, config, ppm):
    err = config["FRAMING_ERROR"]
    assert err == 0x100
    for k in (0, 3):
        block, rx, _ = decode_run(programs, range(256), ppm=ppm, phase_frac=k / 6, stop=0)
        assert bytes_received(rx) == [v | err for v in range(256)]
        assert len(convst_rises(block)) == 256


def then_a_byte(changes, t0, value, bit=6):
    """The pad changes given, then one 8N1 byte at t0 on a lit line."""
    byte = uart([(t0, value)], bit)
    return Waveform(changes[0][1] ^ 1 if changes else 1, changes + list(zip(byte.times, byte.levels)))


def test_a_dark_line_is_one_framing_error_then_waits_for_light(programs):
    """Dark for 2000 cycles reads as one byte of zeros with a dark stop bit, then nothing."""
    block, rx = tick_block(programs, then_a_byte([(20.0, 0), (2000.0, 1)], 3000.0, 0x3C))
    block.run(3100)
    assert bytes_received(rx) == [0x100, 0x3C]
    assert len(convst_rises(block)) == 2


def test_a_line_dark_from_start_up_samples_nothing(programs):
    """Until the line is first lit there is no start bit to see (the hub powers up before light)."""
    block, rx = tick_block(programs, then_a_byte([(1500.0, 1)], 2000.0, 0x81))
    block.run(2100)
    assert bytes_received(rx) == [0x81]
    assert len(convst_rises(block)) == 1


def test_a_full_fifo_loses_bytes_never_a_convst(programs):
    """Nobody reads the RX FIFO: tick_rx's push never blocks, so every tick still samples."""
    block, rx, _ = decode_run(programs, range(10), ppm=0, phase_frac=0)
    assert len(convst_rises(block)) == 10
    assert list(rx.rx_fifo) == [0, 1, 2, 3]
    assert rx.dropped == 6


# --- sample_timer -------------------------------------------------------------------------------


def timer_run(programs, config, r, *, ppm, divider=1, ticks=4):
    scale = 1 + ppm * 1e-6
    starts = [(100 + i * FRAME * scale + i / 7, 0x40 | i) for i in range(ticks)]
    block, rx = tick_block(programs, uart(starts, 6 * divider * scale), divider=divider,
                           timer_words=config["sample_timer_config"][str(r)])
    block.run(int(starts[-1][0]) + FRAME)
    return block, rx, starts


@pytest.mark.parametrize("ppm", (-165, 0, 165))
@pytest.mark.parametrize("r", (2, 3, 4))
def test_sample_timer_spacing(programs, config, r, ppm):
    block, rx, starts = timer_run(programs, config, r, ppm=ppm)
    got = convst_rises(block)
    assert len(got) == r * len(starts)
    for i, (t0, _) in enumerate(starts):
        frame = got[i * r:(i + 1) * r]
        assert SYNC + config["CONVST_DELAY_CYCLES"] <= frame[0] - t0 < SYNC + config["CONVST_DELAY_CYCLES"] + 1
        assert [b - a for a, b in zip(frame, frame[1:])] == [SPACING[r]] * (r - 1)
    trace = block.trace[CONVST]
    assert all(fall - rise == 4 for (rise, _), (fall, _) in zip(trace[::2], trace[1::2]))
    assert bytes_received(rx) == [v for _, v in starts]


# --- link_tx ------------------------------------------------------------------------------------


def tx_block(programs, *, divider=1):
    block = Block()
    sm = block.add(programs["link_tx"], Config(divider=divider, out_base=TX, sideset_base=TX))
    return block, sm


def levels(trace, start, stop):
    out, level, i = [], None, 0
    for c in range(start, stop):
        while i < len(trace) and trace[i][0] < c:
            level = trace[i][1]
            i += 1
        out.append(level)
    return out


def expected_8n1(values, cycles_per_bit):
    out = []
    for v in values:
        for b in [0] + [(v >> i) & 1 for i in range(8)] + [1]:
            out += [b] * cycles_per_bit
    return out


def test_tx_waveform_is_8n1_lsb_first(programs):
    values = list(range(256))
    block, sm = tx_block(programs)
    sm.queue_tx(values)
    block.run(256 * 60 + 200)
    trace = block.trace[TX]
    first_fall = next(c for c, lv in trace if lv == 0)
    got = levels(trace, first_fall + 1, first_fall + 1 + 256 * 60 + 100)
    assert got == expected_8n1(values, 6) + [1] * 100


def test_line_stays_lit_when_empty(programs):
    block, sm = tx_block(programs)
    block.run(5000)
    assert block.trace[TX] == [(0, 1)]  # lit from the first cycle, while the pull stalls
    sm.queue_tx([0x00], at=5000)
    block.run(5000)
    trace = block.trace[TX]
    assert trace[-1][1] == 1 and trace[-1][0] < 5100
    assert level_at(trace, 9999) == 1


def frame_time(programs, n, *, divider=1):
    """System cycles from a frame's first start edge to the next byte's, n bytes back to back."""
    block, sm = tx_block(programs, divider=divider)
    sm.queue_tx([0x00] + [0xA5] * (n - 1) + [0x00])
    block.run((n + 2) * 60 * divider + 50)
    falls = [c for c, lv in block.trace[TX] if lv == 0]
    first = falls[0]
    following = next(c for c in falls if c >= first + (n - 1) * 60 * divider + 9 * 6 * divider)
    return following - first


def test_a_27_byte_frame_takes_1620_cycles(programs):
    assert frame_time(programs, 27) == 27 * 10 * 6 == 1620


# --- the fallback rate --------------------------------------------------------------------------


def test_fallback_is_the_divider(programs, config):
    assert config["pio_divider"] == {"25000000": 1, "12500000": 2}
    assert config["CYCLES_PER_BIT"] == 6
    # One set of words for both rates: pio_words has no per-rate variant to choose (adc, Task 16,
    # runs at divider 1 whatever the link's rate).
    assert set(programs) == {"tick_rx", "sample_timer", "link_tx", "adc"}
    # A 25-byte frame of v1.2's fallback layout: 1500 PIO cycles at divider 2, 3000 system
    # cycles, the whole 20 µs frame (ARITH, design §8.3).
    assert frame_time(programs, 25, divider=2) == 25 * 60 * 2 == 3000 == FRAME
    # tick_rx at divider 2 still reads every byte, at every phase of its own clock.
    for k in PHASES:
        block, rx, _ = decode_run(programs, range(256), ppm=165, phase_frac=k / 6, divider=2)
        assert bytes_received(rx) == list(range(256)), f"phase {k}/6"
    # CONVST: the synchronizer, then CONVST_DELAY_CYCLES PIO cycles of two system cycles, and up
    # to one PIO cycle of quantization.
    block, rx, starts = decode_run(programs, [7] * 60, ppm=-165, phase_frac=0.37, divider=2, spacing=83)
    delays = [c - t0 for c, (t0, _) in zip(convst_rises(block), starts)]
    assert len(delays) == 60
    assert SYNC + 2 * config["CONVST_DELAY_CYCLES"] <= min(delays)
    assert max(delays) < SYNC + 2 * config["CONVST_DELAY_CYCLES"] + 2
    # sample_timer stays at divider 1 (preflight F6c): its spacing holds at 12.5 MBd.
    for r in (2, 3, 4):
        block, rx, starts = timer_run(programs, config, r, ppm=100, divider=2, ticks=3)
        got = convst_rises(block)
        assert len(got) == 3 * r
        for i in range(3):
            frame = got[i * r:(i + 1) * r]
            assert [b - a for a, b in zip(frame, frame[1:])] == [SPACING[r]] * (r - 1)


# --- the interpreter itself ---------------------------------------------------------------------


def test_piosim_below_its_header_is_wl_sync_s_file():
    """F6a: the copy stays wl-sync's file at 74fe837b, byte for byte below its header."""
    lines = (ROOT / "tests" / "piosim.py").read_bytes().splitlines(keepends=True)
    body = b"".join(lines[next(i for i, ln in enumerate(lines) if not ln.startswith(b"#")):])
    assert hashlib.sha1(body).hexdigest() == "1a74f57411c473fbad3458e2e420a095d885eb58"


def _hand(words, *, wrap_target=0, wrap=None, count=0, optional=False):
    return Program(tuple(words), wrap_target, len(words) - 1 if wrap is None else wrap, count, optional)


def test_interpreter_sees_a_pin_two_cycles_late():
    """`wait 0 pin 0` then `irq set 0`: the flag goes up in the cycle the wait completes + 1."""
    prog = _hand([0x2020, 0xC000, 0x0002], wrap=2)  # wait 0 pin 0; irq set 0; jmp 2
    block = Block({RX: Waveform(1, [(10.0, 0)])})
    block.add(prog, Config(in_base=RX))
    seen = None
    for _ in range(20):
        block.run(1)
        if block.irq[0] and seen is None:
            seen = block.cycle - 1  # the cycle whose end raised it
    assert seen == 10 + SYNC + 1  # the pad at 10, seen at 12, irq executed at 13


def test_interpreter_side_set_holds_through_a_stall_and_delay_follows():
    """`pull block side 1 [2]` stalls lit; once a word arrives, 2 delay cycles, then `side 0`."""
    prog = _hand([0x9AA0, 0xF020, 0x0001], wrap=2, count=2, optional=True)  # pull side1 [2]; set x,0 side0
    block = Block()
    sm = block.add(prog, Config(sideset_base=TX))
    sm.queue_tx([1], at=7)
    block.run(20)
    assert block.trace[TX] == [(0, 1), (10, 0)]  # pull completes at 7, delay 8-9, set at 10


def test_interpreter_irq_is_seen_the_next_cycle_and_cleared_by_the_wait():
    a = _hand([0xC000, 0x0001], wrap=1)  # irq set 0; jmp 1
    b = _hand([0x20C0, 0xE021, 0x0002], wrap=2)  # wait 1 irq 0; set x, 1; jmp 2
    block = Block()
    block.add(a, Config())
    sb = block.add(b, Config())
    block.run(1)
    assert block.irq[0] and sb.pc == 0  # set at the end of cycle 0, not seen in it
    block.run(1)
    assert not block.irq[0] and sb.pc == 1  # seen and cleared in cycle 1
    block.run(1)
    assert sb.x == 1


def test_interpreter_divider_runs_one_cycle_in_n():
    prog = _hand([0xE03F, 0x0041, 0x0001], wrap=2)  # set x, 31; jmp x-- 1; jmp 1
    block = Block()
    sm = block.add(prog, Config(divider=2, phase=1))
    block.run(10)
    assert sm.executed == [1, 3, 5, 7, 9]


@pytest.mark.parametrize("word", [
    0x2040,  # wait 0 irq 0
    0xA001,  # mov pins, x
    0x8020,  # push block
    0x80E0,  # pull ifempty block
    0x0021,  # jmp !x
    0xC010,  # irq rel
    0xE001,  # set pins, 1
    0x40C1,  # in isr, 1
])
def test_interpreter_refuses_what_it_does_not_model(word):
    with pytest.raises(Unmodelled):
        Block().add(_hand([word]), Config())


def test_interpreter_refuses_a_fractional_divider():
    with pytest.raises(Unmodelled):
        Block().add(_hand([0x0000]), Config(divider=1.5))


# --- the ADC readout (Task 16) ------------------------------------------------------------------
#
# tick_rx, sample_timer and adc run on one interpreter block with the hub's own GPIO numbers from
# hardware/hub/pinmap.toml; adc is in the other PIO block on the board, which changes nothing here
# (it uses no IRQ flag). The ADS8588S is tests/ads8588s.py: the data sheet's timing, worst case,
# with every figure quoted from SBAS642A there.

PINMAP = tomllib.loads((ROOT / "hardware" / "hub" / "pinmap.toml").read_text())
GPIO = PINMAP["gpio"]
BOOTH = ("BUTTON_FAULT_N", "BUTTON_N", "LEVER_PRESENT_N", "BUTTON_PRESENT_N", "BOOTH_FAULT_N")
CORNERS = {  # (tCONV, tD_CNBSY) in ns: SBAS642A §7.15, p. 13
    "fast": (adc_model.T_CONV[0], 0.0),
    "slow": (adc_model.T_CONV[1], adc_model.T_D_CNBSY),
}


def hub_run(programs, config, *, ticks, corner, edge_at=1, ppm=0, booth=None, seed=0):
    """`ticks` tick bytes, one a frame on the board's clock, into tick_rx; sample_timer at the
    hub's R; adc reading a modelled ADS8588S whose every conversion has random results. Returns
    the block, the adc machine and the model."""
    t_conv, t_cnbsy = CORNERS[corner]
    rng = random.Random(seed)
    results = [[rng.randrange(-32768, 32768) for _ in range(8)] for _ in range(4 * ticks + 8)]
    model = adc_model.Ads8588s(GPIO["CONVST"], GPIO["ADC_CS"], GPIO["ADC_SCLK"], results,
                               t_conv_ns=t_conv, t_cnbsy_ns=t_cnbsy, edge_at=edge_at)
    scale = 1 + ppm * 1e-6
    starts = [(40 + 0.37 + i * FRAME * scale, rng.randrange(256)) for i in range(ticks)]
    inputs = {GPIO["TICK_RX"]: uart(starts, 6 * scale)}
    base = GPIO["ADC_DOUTA"]
    for gpio in range(base, base + config["adc"]["LEVELS_COUNT"]):
        inputs[gpio] = Waveform(0)
    inputs.update(booth or {})
    inputs[GPIO["ADC_DOUTA"]] = model.dout("A")
    inputs[GPIO["ADC_DOUTB"]] = model.dout("B")
    inputs[GPIO["ADC_BUSY"]] = model.busy()
    block = Block(inputs)
    model.bind(block)
    block.add(programs["tick_rx"], Config(in_base=GPIO["TICK_RX"], jmp_pin=GPIO["TICK_RX"],
                                          sideset_base=GPIO["CONVST"]))
    timer = block.add(programs["sample_timer"], Config(sideset_base=GPIO["CONVST"]))
    timer.queue_tx(config["sample_timer_config"][str(config["adc"]["R"])])
    sm = block.add(programs["adc"], Config(in_base=base, sideset_base=GPIO["ADC_CS"]))
    block.run(int(starts[-1][0] + FRAME * scale) + 200)
    return block, sm, model


def records(sm, config):
    n = config["adc"]["RECORD_WORDS"]
    words = [w for _, w in sm.pushes]
    return [words[i:i + n] for i in range(0, len(words) - n + 1, n)]


def split(word):
    """A data word as (DOUTA's result, DOUTB's result), each a signed 16-bit code; the Rust's
    xmultitap_pio::adc_split, written again from adc.pio's comment."""
    a = b = 0
    for i in range(16):
        a |= ((word >> (2 * i)) & 1) << (15 - i)
        b |= ((word >> (2 * i + 1)) & 1) << (15 - i)
    return tuple(v - 0x10000 if v & 0x8000 else v for v in (a, b))


def reads(model):
    """Each read, as pad times: (CS fall, CS rise, SCLK rises and falls between)."""
    cs = model.pad_edges(GPIO["ADC_CS"])
    sclk = model.pad_edges(GPIO["ADC_SCLK"])
    out = []
    for fall, rise in zip(cs.falls, cs.rises[len(cs.rises) - len(cs.falls):]):
        out.append((fall, rise, [r for r in sclk.rises if fall < r < rise],
                    [f for f in sclk.falls if fall < f < rise]))
    return out


@pytest.mark.parametrize("edge_at", (0, 1))
@pytest.mark.parametrize("corner", sorted(CORNERS))
def test_adc_readout_meets_the_data_sheet(programs, config, corner, edge_at):
    """Every pulse width and set-up time the readout makes, against SBAS642A's minimums (each
    quoted in tests/ads8588s.py with its page), at both ends of the conversion time and under
    either reading of when an output reaches its pad; and every result read is the one converted."""
    ticks = 4
    block, sm, model = hub_run(programs, config, ticks=ticks, corner=corner, edge_at=edge_at)
    m = adc_model
    t_conv, t_cnbsy = CORNERS[corner]
    starts = model.conversions()
    r = config["adc"]["R"]
    assert model.violations == []
    assert len(starts) == ticks * r

    convst = model.pad_edges(GPIO["CONVST"])
    for rise, fall in zip(convst.rises, convst.falls):
        assert adc_model.ns(fall - rise) >= m.T_PH_CN, "tPH_CN: CONVST high 25 ns (p. 11)"
    for fall, rise in zip(convst.falls, convst.rises[1:]):
        assert adc_model.ns(rise - fall) >= m.T_PL_CN, "tPL_CN: CONVST low 25 ns (p. 11)"
    for a, b in zip(starts, starts[1:]):
        assert adc_model.ns(b - a) >= m.T_CYC, "tCYC: 5 us with the read during conversion (p. 13)"
        busy_fall = a + (t_cnbsy + t_conv) / adc_model.NS_PER_CYCLE
        assert adc_model.ns(b - busy_fall) >= m.T_ACQ, "tACQ: 1 us, BUSY falling to CONVST (p. 11)"

    got = reads(model)
    assert len(got) == len(starts), "one read in each conversion"
    for c, (cs_fall, cs_rise, sclk_rises, sclk_falls) in zip(starts, got):
        busy_fall = c + (t_cnbsy + t_conv) / adc_model.NS_PER_CYCLE
        assert adc_model.ns(cs_fall - c) >= m.T_DZ_CNCS, "tDZ_CNCS: CONVST to CS 10 ns (p. 11)"
        assert adc_model.ns(busy_fall - cs_rise) >= m.T_DZ_CSBSY, "tDZ_CSBSY: CS to BUSY 40 ns (p. 11)"
        assert len(sclk_rises) == 64, "16 SCLKs a channel on each line, four channels"
        first = min(sclk_rises[0], sclk_falls[0])
        assert first == sclk_falls[0], "SCLK idles high: its first edge after CS falls is a fall"
        assert adc_model.ns(first - cs_fall) >= m.T_SU_CSCK, "tSU_CSCK: 8 ns (p. 12)"
        assert adc_model.ns(cs_rise - sclk_rises[-1]) >= m.T_HT_CKCS, "tHT_CKCS: 10 ns (p. 12)"
        for f, rr, f2 in zip(sclk_falls, sclk_rises, sclk_falls[1:]):
            period = adc_model.ns(f2 - f)
            assert period >= m.T_SCLK, "tSCLK: 50 ns (p. 12)"
            assert m.T_PL_SCLK[0] <= adc_model.ns(rr - f) / period <= m.T_PL_SCLK[1], "tPL_SCLK (p. 12)"
            assert m.T_PH_SCLK[0] <= adc_model.ns(f2 - rr) / period <= m.T_PH_SCLK[1], "tPH_SCLK (p. 12)"
        for a, b in zip(sclk_rises, sclk_rises[1:]):
            assert adc_model.ns(b - a) >= m.T_SCLK, "tSCLK: 50 ns (p. 12)"

    # Every bit of every read was taken inside its valid window (the model logs a violation
    # otherwise), once on each line, and the results are the conversions'.
    assert len(model.samples) == 2 * 64 * len(starts)
    recs = records(sm, config)
    assert len(recs) == len(starts)
    for k, rec in enumerate(recs[1:], start=1):
        previous = model.results[k - 1]
        assert [split(w) for w in rec[1:]] == [(previous[w], previous[w + 4]) for w in range(4)], k


@pytest.mark.parametrize("ppm", (-165, 0, 165))
@pytest.mark.parametrize("corner", sorted(CORNERS))
def test_adc_readout_fits_r_conversions(programs, config, corner, ppm):
    """The hub's R conversions a frame, each read during the next: the R reads begun in a frame
    period all end inside the 3000 cycles from its first CONVST, so the readout never reaches into
    the next tick, at either end of the data sheet's conversion time."""
    r = config["adc"]["R"]
    assert r == 3  # the hub's R (firmware/core/src/fir.rs), as Task 12 chose it
    ticks = 3
    block, sm, model = hub_run(programs, config, ticks=ticks, corner=corner, ppm=ppm, seed=ppm)
    assert model.violations == []
    starts = model.conversions()
    got = reads(model)
    assert len(starts) == len(got) == ticks * r
    for t in range(ticks):
        first = starts[t * r]
        mine = [(fall, rise) for fall, rise, _, _ in got if first <= fall < first + FRAME]
        assert len(mine) == r
        assert all(rise - first < FRAME for _, rise in mine), [rise - first for _, rise in mine]
    # The read's length is the constant the firmware's deadline is built on.
    for c, (fall, rise, _, _) in zip(starts, got):
        assert rise - c <= config["adc"]["READ_CYCLES"] + 6  # BUSY's delay, the synchronizer, a cycle


@pytest.mark.parametrize("corner", sorted(CORNERS))
def test_booth_pins_read_at_the_sample_instant(programs, config, corner):
    """Each record's first word holds the booth's pins as they stood at that conversion's sample
    instant, CONVST's rising edge: a pin that changes 15 ns before it reads the new level, one that
    changes 60 ns after it the old, whatever the pins do while the ADC is read."""
    ticks = 4
    # First, where the conversions fall (the booth's pins change nothing in the timing).
    _, _, model = hub_run(programs, config, ticks=ticks, corner=corner)
    convst = [c for c in model.conversions()]
    rng = random.Random(0xB007)
    pins = [GPIO[name] for name in BOOTH]
    level = {p: rng.randrange(2) for p in pins}
    initial = dict(level)
    changes = {p: [] for p in pins}
    expect = []
    for c in convst:
        for p in pins:  # some change just before the instant, the others never at it
            if rng.random() < 0.5:
                level[p] ^= 1
                changes[p].append((c - 15 / adc_model.NS_PER_CYCLE, level[p]))
        expect.append(dict(level))
        for p in pins:  # and some just after it, then often while the ADC is read
            if rng.random() < 0.5:
                level[p] ^= 1
                changes[p].append((c + 60 / adc_model.NS_PER_CYCLE, level[p]))
            for t in (c + 150, c + 400, c + 700):
                if rng.random() < 0.5:
                    level[p] ^= 1
                    changes[p].append((t, level[p]))
    booth = {p: Waveform(initial[p], changes[p]) for p in pins}
    block, sm, model = hub_run(programs, config, ticks=ticks, corner=corner, booth=booth)
    assert model.conversions() == convst
    recs = records(sm, config)
    assert len(recs) == len(convst)
    base = GPIO["ADC_DOUTA"]
    for k, (rec, want) in enumerate(zip(recs, expect)):
        assert {p: (rec[0] >> (p - base)) & 1 for p in pins} == want, f"conversion {k}"
        # What the firmware takes for a levels word (record::sampled): BUSY high in it, nothing above its bits.
        assert rec[0] >> (GPIO["ADC_BUSY"] - base) & 1 == 1 and rec[0] >> config["adc"]["LEVELS_COUNT"] == 0


# --- The hub firmware's pins (Task 16) ------------------------------------------------------------

def _check_hub_fw(pinmap, tmp_path):
    """`cargo check -p xmultitap-fw` with `pinmap` (text) as the pin map; its result."""
    cargo = shutil.which("cargo")
    assert cargo, "cargo is not on PATH: this test builds the hub firmware against altered pin maps"
    path = tmp_path / "pinmap.toml"
    path.write_text(pinmap)
    env = dict(os.environ, XMULTITAP_PINMAP=str(path))
    return subprocess.run([cargo, "check", "--quiet", "--locked", "-p", "xmultitap-fw"],
                          capture_output=True, text=True, cwd=ROOT, env=env, timeout=900)


def _without(text, net):
    """The pin map with `net`'s line in [gpio] gone."""
    lines = text.splitlines(keepends=True)
    out = [l for l in lines if not l.startswith(f"{net} =") and not l.startswith(f"{net}=")]
    assert len(out) == len(lines) - 1, net
    return "".join(out)


def _moved(text, net, gpio):
    lines = [f"{net} = {gpio}\n" if l.startswith(f"{net} =") else l for l in text.splitlines(keepends=True)]
    return "".join(lines)


PINMAP_TEXT = (ROOT / "hardware" / "hub" / "pinmap.toml").read_text()


def test_pins_from_the_pinmap_build(tmp_path):
    """The real pin map builds the hub firmware."""
    proc = _check_hub_fw(PINMAP_TEXT, tmp_path)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.parametrize("net", [*BOOTH, "EXP_CONVST", "TICK_RX", "CONVST", "LINK_TX", "ADC_BUSY", "ADC_DOUTA", "ADC_CS"])
def test_pins_from_the_pinmap(tmp_path, net):
    """A net the firmware uses, gone from pinmap.toml, fails the build and the failure names it:
    the booth's five included (brief, Task 16)."""
    proc = _check_hub_fw(_without(PINMAP_TEXT, net), tmp_path)
    assert proc.returncode != 0
    assert f"{net} is not in [gpio]" in proc.stderr, proc.stderr[-2000:]


@pytest.mark.parametrize("net, gpio, says", [
    ("ADC_BUSY", 16, "ADC_BUSY must be ADC_DOUTA + ADC_BUSY_INDEX"),
    ("ADC_DOUTB", 16, "ADC_DOUTB must be the GPIO after ADC_DOUTA"),
    *((net, 25, f"{net} must lie within ADC_DOUTA") for net in BOOTH),
    ("BOOTH_FAULT_N", 3, "CONVST and BOOTH_FAULT_N are both GPIO3"),
])
def test_pins_the_programs_cannot_run_on_fail_the_build(tmp_path, net, gpio, says):
    """A map that names every net but puts one where a PIO program cannot read it fails too."""
    text = _moved(PINMAP_TEXT, "EXP_CONVST", 16) if gpio == 25 else PINMAP_TEXT  # GPIO25 made free
    proc = _check_hub_fw(_moved(text, net, gpio), tmp_path)
    assert proc.returncode != 0
    assert says in proc.stderr, proc.stderr[-2000:]
