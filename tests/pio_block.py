"""A PIO block of several state machines on one system clock, for the hub's tests only.

`piosim` (copied unchanged from wl-sync) runs one state machine on six instruction forms. The
hub's programs need more: two state machines sharing a pin and an IRQ flag, delays, optional
side-set, WAIT, PULL, SET, OUT, clock dividers and the pins' input synchronizers. This module
models exactly those, each from the RP2350 data sheet's PIO chapter (build f6dffdf503a8 of
2026-11-19, read 2026-12-19; pages as printed on the sheet), and raises `piosim.Unmodelled` for
every other instruction form or configuration. Whether silicon agrees is the bench's (L1, L2),
not this module's.

The model, cycle by cycle of the system clock (cycle n):

- A pin's pad level at time t (in system cycles, a float) is its waveform's last level at or
  before t. Every GPIO input passes a two-flop synchronizer: a state machine reading a pin in
  cycle n sees the pad as sampled at cycle n - 2 (§11.5.6.3, p. 824).
- A state machine runs only on its clock divider's enabled cycles, one in every `divider` for an
  integer divider (§11.5.5, pp. 821-822); fractional dividers are unmodelled. `phase` picks which.
- Each enabled cycle runs one instruction, or one of its delay cycles. A stalled instruction
  (WAIT unmet, PULL from an empty FIFO) runs again next enabled cycle; its delay begins once it
  completes (§11.2.5, pp. 797-798; §11.4.3, p. 804). Side-set takes effect on every cycle the
  instruction is issued, stalled or not (§11.5.1, p. 814; §11.2.5, p. 798).
- Every state machine reads the IRQ flags and pins as they stood at the end of cycle n - 1 (pins
  through the synchronizer, as above); flag and pin writes take effect at the end of cycle n. So
  a flag raised in cycle T is first seen by another machine's WAIT in cycle T + 1. The data sheet
  promises "cycle-accurate synchronisation" between machines (§11.2.8, p. 798) but does not
  state this latency: it is this model's assumption, UNVERIFIED (backlog XH-012). When a flag is
  set and cleared in one cycle the set wins (p. 798).
- A pin written by several machines in one cycle takes the highest-numbered machine's write; a
  side-set wins over an OUT or SET of the same machine (§11.2.6, p. 798). A pin no machine writes
  keeps its level. An output trace records the level each pin holds from the end of each cycle.
- After an instruction: a JMP whose condition holds sets the PC to its address; otherwise the PC
  wraps from `wrap` to `wrap_target`, else increments (§11.5.2, p. 815). Each machine holds its
  own program at address 0 (relocation is the loader's job, not modelled).

Instruction forms modelled (encoding Table 1014, pp. 802-803; delay/side-set field p. 803):

- JMP always, X-- and Y-- (always decrement, branch on the value before it), PIN (the JMP pin)
  (§11.4.2, p. 803).
- WAIT on a PIN (IN mapping) of either polarity, and WAIT 1 on a flag of this block (the flag is
  cleared when the wait is met) (§11.4.3, p. 804).
- IN from PINS, X, Y, NULL, with the ISR shifting right; the shift count saturates at 32
  (§11.4.4, p. 805). Autopush is unmodelled. (Y added for the stand-in's edge_stamp, Task 10.)
- OUT to PINS, with the OSR shifting right (§11.4.5, p. 806). Autopull is unmodelled.
- PUSH noblock, not iffull: a full RX FIFO drops the word, which is counted; the ISR is cleared
  either way (§11.4.6, p. 807).
- PULL block, not ifempty: stalls while the TX FIFO is empty (§11.4.7, p. 808).
- PULL noblock, not ifempty: from an empty TX FIFO it copies X to the OSR, "the same effect as
  MOV OSR, X" (§11.4.7.2, p. 808), and never stalls. (Added for the stand-in's tick_tx, Task 10.)
- MOV between X, Y, ISR and OSR with no operation; to ISR clears its count, to OSR its shift
  count (§11.4.10, pp. 810-811).
- IRQ set (no wait, no clear) on a flag of this block (§11.4.11, p. 812).
- SET X and SET Y, 5 bits, the rest cleared (§11.4.12, p. 813).

Side-set on pin levels only (SIDE_PINDIR is unmodelled), with or without the enable bit
(§11.5.1, p. 814). FIFOs are 4 words deep (§11.2.4.4, p. 797; joining is unmodelled). A TX FIFO is fed like a
DMA channel: words queued with the cycle they become available enter as space allows.
"""

from __future__ import annotations

import bisect
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field

from piosim import M32, LeftProgram, Unmodelled

FIFO_DEPTH = 4
SYNC_CYCLES = 2


@dataclass(frozen=True)
class Program:
    words: tuple[int, ...]
    wrap_target: int
    wrap: int
    sideset_count: int  # SIDESET_COUNT: the field's top bits used for side-set, enable included
    sideset_optional: bool
    sideset_pindirs: bool = False

    @classmethod
    def from_json(cls, d: dict) -> Program:
        side = d["side_set"]
        if d.get("origin") is not None:
            raise Unmodelled("a program with a fixed origin")
        return cls(
            tuple(d["words"]), d["wrap_target"], d["wrap"],
            side["count"], side["optional"], side["pindirs"],
        )


class Waveform:
    """A pad's level over time: `initial` until the first change, then each (time, level)."""

    def __init__(self, initial: int, changes: Sequence[tuple[float, int]] = ()) -> None:
        self.initial = initial
        self.times = [t for t, _ in changes]
        self.levels = [v for _, v in changes]
        if self.times != sorted(self.times):
            raise ValueError("changes must be in time order")

    def at(self, t: float) -> int:
        i = bisect.bisect_right(self.times, t)
        return self.levels[i - 1] if i else self.initial


@dataclass
class Config:
    divider: int = 1
    phase: int = 0
    in_base: int | None = None
    jmp_pin: int | None = None
    out_base: int | None = None
    out_count: int = 1
    sideset_base: int | None = None


@dataclass
class _Decoded:
    kind: str
    a: int = 0
    b: int = 0
    side: int | None = None
    delay: int = 0


def _decode(word: int, program: Program) -> _Decoded:
    """One word, by Table 1014 (pp. 802-803) and the delay/side-set rule (p. 803)."""
    if program.sideset_pindirs:
        raise Unmodelled("side-set on pin directions")
    field_ = (word >> 8) & 0x1F
    count = program.sideset_count
    if count > 5:
        raise Unmodelled(f"SIDESET_COUNT {count}")
    delay_bits = 5 - count
    delay = field_ & ((1 << delay_bits) - 1)
    side_field = field_ >> delay_bits
    side = None
    if count:
        if program.sideset_optional:
            if side_field >> (count - 1):
                side = side_field & ((1 << (count - 1)) - 1)
        else:
            side = side_field
    opcode = word >> 13
    low = word & 0xFF
    d = _Decoded("", side=side, delay=delay)
    if opcode == 0b000:
        cond, addr = (low >> 5) & 0x7, low & 0x1F
        names = {0b000: "jmp", 0b010: "jmp_xdec", 0b100: "jmp_ydec", 0b110: "jmp_pin"}
        if cond not in names:
            raise Unmodelled(f"{word:#06x}: jmp condition {cond:03b}")
        d.kind, d.a = names[cond], addr
    elif opcode == 0b001:
        pol, source, index = (low >> 7) & 1, (low >> 5) & 0x3, low & 0x1F
        if source == 0b01:
            d.kind, d.a, d.b = "wait_pin", pol, index
        elif source == 0b10 and pol == 1 and index < 8:
            d.kind, d.a = "wait_irq", index
        else:
            raise Unmodelled(f"{word:#06x}: wait polarity {pol}, source {source:02b}, index {index}")
    elif opcode == 0b010:
        source, count_ = (low >> 5) & 0x7, (low & 0x1F) or 32
        names = {0b000: "in_pins", 0b001: "in_x", 0b010: "in_y", 0b011: "in_null"}
        if source not in names:
            raise Unmodelled(f"{word:#06x}: in source {source:03b}")
        d.kind, d.a = names[source], count_
    elif opcode == 0b011:
        dest, count_ = (low >> 5) & 0x7, (low & 0x1F) or 32
        if dest != 0b000:
            raise Unmodelled(f"{word:#06x}: out destination {dest:03b}")
        d.kind, d.a = "out_pins", count_
    elif opcode == 0b100:
        if low == 0b0000_0000:
            d.kind = "push_noblock"
        elif low == 0b1010_0000:
            d.kind = "pull_block"
        elif low == 0b1000_0000:
            d.kind = "pull_noblock"
        else:
            raise Unmodelled(f"{word:#06x}: push/pull/mov-rx form {low:08b}")
    elif opcode == 0b101:
        dest, op, source = (low >> 5) & 0x7, (low >> 3) & 0x3, low & 0x7
        regs = {0b001: "x", 0b010: "y", 0b110: "isr", 0b111: "osr"}
        if op != 0 or dest not in regs or source not in regs:
            raise Unmodelled(f"{word:#06x}: mov {dest:03b} {op:02b} {source:03b}")
        d.kind, d.a, d.b = "mov", dest, source
    elif opcode == 0b110:
        if low & 0x80 or low & 0x60 or low & 0x18:  # bit 7 zero; set (no clear, no wait); this block
            raise Unmodelled(f"{word:#06x}: irq form {low:08b}")
        d.kind, d.a = "irq_set", low & 0x7
    else:
        dest, data = (low >> 5) & 0x7, low & 0x1F
        if dest not in (0b001, 0b010):
            raise Unmodelled(f"{word:#06x}: set destination {dest:03b}")
        d.kind, d.a, d.b = "set", dest, data
    return d


@dataclass
class StateMachine:
    program: Program
    config: Config
    pc: int = 0
    x: int = 0
    y: int = 0
    isr: int = 0
    isr_count: int = 0
    osr: int = 0
    osr_count: int = 32
    delay_left: int = 0
    tx_fifo: deque = field(default_factory=deque)
    tx_queue: deque = field(default_factory=deque)  # (cycle available, word), in order
    rx_fifo: deque = field(default_factory=deque)
    pushes: list[tuple[int, int]] = field(default_factory=list)  # (cycle, word) every push
    dropped: int = 0
    executed: list[int] = field(default_factory=list)  # cycles this machine ran (debugging aid)

    def __post_init__(self) -> None:
        if not isinstance(self.config.divider, int) or self.config.divider < 1:
            raise Unmodelled(f"clock divider {self.config.divider!r}: integer dividers only")
        self.code = [_decode(w, self.program) for w in self.program.words]

    def queue_tx(self, words: Sequence[int], at: int = 0) -> None:
        for w in words:
            self.tx_queue.append((at, w & M32))


class Block:
    """Up to four state machines of one PIO block, their eight IRQ flags and their pins."""

    def __init__(self, inputs: dict[int, Waveform] | None = None) -> None:
        self.sms: list[StateMachine] = []
        self.inputs = inputs or {}
        self.irq = [False] * 8
        self.levels: dict[int, int] = {}
        self.trace: dict[int, list[tuple[int, int]]] = {}
        self.cycle = 0

    def add(self, program: Program, config: Config) -> StateMachine:
        if len(self.sms) == 4:
            raise Unmodelled("a fifth state machine")
        sm = StateMachine(program, config)
        self.sms.append(sm)
        return sm

    def _synced(self, gpio: int, n: int) -> int:
        if gpio not in self.inputs:
            raise Unmodelled(f"GPIO {gpio} has no input waveform")
        return self.inputs[gpio].at(n - SYNC_CYCLES)

    def run(self, cycles: int) -> None:
        for _ in range(cycles):
            self._step()

    def _step(self) -> None:
        n = self.cycle
        for sm in self.sms:  # the DMA-like feed: available words enter as space allows
            while sm.tx_queue and sm.tx_queue[0][0] <= n and len(sm.tx_fifo) < FIFO_DEPTH:
                sm.tx_fifo.append(sm.tx_queue.popleft()[1])
        irq_now = list(self.irq)
        sets: set[int] = set()
        clears: set[int] = set()
        writes: dict[int, int] = {}  # pin -> level, later machines overwrite earlier
        for sm in self.sms:
            cfg = sm.config
            if n < cfg.phase or (n - cfg.phase) % cfg.divider:
                continue
            sm.executed.append(n)
            if sm.delay_left:
                sm.delay_left -= 1
                continue
            pc = sm.pc
            if pc not in range(len(sm.code)):
                raise LeftProgram(n, pc)
            ins = sm.code[pc]
            mine: dict[int, int] = {}
            done, target = self._execute(sm, ins, n, irq_now, sets, clears, mine)
            if ins.side is not None:
                if cfg.sideset_base is None:
                    raise Unmodelled("side-set with no side-set base")
                count = sm.program.sideset_count - (1 if sm.program.sideset_optional else 0)
                for i in range(count):
                    mine[cfg.sideset_base + i] = (ins.side >> i) & 1  # side-set wins (p. 823)
            writes.update(mine)
            if not done:
                continue
            sm.delay_left = ins.delay
            if target is not None:
                sm.pc = target
            elif pc == sm.program.wrap:
                sm.pc = sm.program.wrap_target
            else:
                sm.pc = pc + 1
        for i in clears - sets:
            self.irq[i] = False
        for i in sets:
            self.irq[i] = True
        for pin, level in writes.items():
            if self.levels.get(pin) != level:
                self.levels[pin] = level
                self.trace.setdefault(pin, []).append((n, level))
        self.cycle += 1

    def _execute(self, sm, ins, n, irq_now, sets, clears, mine):
        """Returns (completed, jump target or None)."""
        cfg = sm.config
        k = ins.kind
        if k == "jmp":
            return True, ins.a
        if k == "jmp_xdec":
            taken = sm.x != 0
            sm.x = (sm.x - 1) & M32
            return True, ins.a if taken else None
        if k == "jmp_ydec":
            taken = sm.y != 0
            sm.y = (sm.y - 1) & M32
            return True, ins.a if taken else None
        if k == "jmp_pin":
            if cfg.jmp_pin is None:
                raise Unmodelled("jmp pin with no JMP pin")
            return True, ins.a if self._synced(cfg.jmp_pin, n) else None
        if k == "wait_pin":
            if cfg.in_base is None:
                raise Unmodelled("wait pin with no IN base")
            return self._synced((cfg.in_base + ins.b) % 32, n) == ins.a, None
        if k == "wait_irq":
            if irq_now[ins.a]:
                clears.add(ins.a)
                return True, None
            return False, None
        if k in ("in_pins", "in_x", "in_y", "in_null"):
            count = ins.a
            if k == "in_pins":
                if cfg.in_base is None:
                    raise Unmodelled("in pins with no IN base")
                data = sum(self._synced((cfg.in_base + i) % 32, n) << i for i in range(count))
            elif k == "in_x":
                data = sm.x
            elif k == "in_y":
                data = sm.y
            else:
                data = 0
            mask = M32 if count == 32 else (1 << count) - 1
            sm.isr = data & M32 if count == 32 else ((sm.isr >> count) | ((data & mask) << (32 - count))) & M32
            sm.isr_count = min(32, sm.isr_count + count)
            return True, None
        if k == "out_pins":
            if cfg.out_base is None:
                raise Unmodelled("out pins with no OUT base")
            count = ins.a
            mask = M32 if count == 32 else (1 << count) - 1
            data = sm.osr & mask
            sm.osr = 0 if count == 32 else sm.osr >> count
            sm.osr_count = min(32, sm.osr_count + count)
            for i in range(min(count, cfg.out_count)):
                mine[(cfg.out_base + i) % 32] = (data >> i) & 1
            return True, None
        if k == "push_noblock":
            if len(sm.rx_fifo) < FIFO_DEPTH:
                sm.rx_fifo.append(sm.isr)
            else:
                sm.dropped += 1
            sm.pushes.append((n, sm.isr))
            sm.isr, sm.isr_count = 0, 0
            return True, None
        if k == "pull_block":
            if not sm.tx_fifo:
                return False, None
            sm.osr, sm.osr_count = sm.tx_fifo.popleft(), 0
            return True, None
        if k == "pull_noblock":
            sm.osr = sm.tx_fifo.popleft() if sm.tx_fifo else sm.x
            sm.osr_count = 0
            return True, None
        if k == "mov":
            names = {0b001: "x", 0b010: "y", 0b110: "isr", 0b111: "osr"}
            value = getattr(sm, names[ins.b])
            setattr(sm, names[ins.a], value)
            if ins.a == 0b110:
                sm.isr_count = 0
            elif ins.a == 0b111:
                sm.osr_count = 0
            return True, None
        if k == "irq_set":
            sets.add(ins.a)
            return True, None
        if k == "set":
            setattr(sm, "x" if ins.a == 0b001 else "y", ins.b)
            return True, None
        raise Unmodelled(k)  # pragma: no cover - _decode admits only the kinds above


def rises(trace: Sequence[tuple[int, int]]) -> list[int]:
    """The cycles at whose end a traced pin went from 0 to 1."""
    return [c for c, level in trace if level == 1]


def level_at(trace: Sequence[tuple[int, int]], cycle: int, initial: int | None = None) -> int | None:
    """A traced pin's level during `cycle` (written at the end of an earlier cycle)."""
    level = initial
    for c, v in trace:
        if c >= cycle:
            break
        level = v
    return level
