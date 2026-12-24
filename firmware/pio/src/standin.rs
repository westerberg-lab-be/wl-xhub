//! The bench stand-in's PIO programs (design §13 stage 2; plan Task 10, Call 16): the board's side
//! of the link on a Pico 2, for bench tests of the hub before wl-sync's board exists.
//!
//! The `.pio` files are in `firmware/standin/`, beside the stand-in's firmware; they are assembled
//! here, as the hub's are, so the `pio_words` binary prints them for the interpreter's tests
//! (`tests/test_standin_pio.py`) and the firmware loads the same words:
//!
//! - [`tick_tx`] sends one tick byte every 3000 system cycles, whether or not the firmware has
//!   written one in time, and hands back the word each tick sent;
//! - [`frame_rx`] receives the hub's frame bytes, as `tick_rx` receives ticks, without CONVST;
//! - [`edge_stamp`], run by two machines per photodiode edge line, stamps each transition to the
//!   system cycle in which it arrived.
//!
//! Every cycle here is a cycle of the interpreter's 150 MHz clock: a statement about the
//! programs, never a time measured on silicon (the bench measures, design §13).

use crate::{CYCLES_PER_BIT, SYS_CYCLES_PER_FRAME};

/// System cycles from one tick's start bit to the next: one frame period, 150 MHz / 50 kHz.
pub const TICK_PERIOD_CYCLES: u32 = SYS_CYCLES_PER_FRAME;

/// State-machine cycles of `tick_tx`'s loop besides the gap: the copy to X, four for the word,
/// the start bit's six and the eight data bits' 48 (`tick_tx.pio` counts them).
pub const TICK_LOOP_CYCLES: u32 = 1 + 1 + 4 + 8 * CYCLES_PER_BIT + CYCLES_PER_BIT;

/// State-machine cycles before `tick_tx`'s loop: the pull of the gap's count and its copy to Y.
pub const TICK_PREAMBLE_CYCLES: u32 = 2;

/// Bit 8 of every word the firmware writes to `tick_tx`'s TX FIFO. A word pushed back without it
/// is a tick sent from an empty FIFO (an underrun), as 0x00.
pub const TICK_FED: u32 = 1 << 8;

/// The word the firmware writes for one tick byte.
pub const fn tick_word(byte: u8) -> u32 {
    TICK_FED | byte as u32
}

/// `tick_tx`'s gap loop count at a clock divider, the one word the firmware writes before enable:
/// 3000 / divider − 60, so each tick takes exactly 3000 system cycles. A divider that does not
/// divide the frame exactly is refused.
pub const fn tick_tx_gap(divider: u16) -> u32 {
    let d = divider as u32;
    assert!(d >= 1 && TICK_PERIOD_CYCLES % d == 0, "the divider must divide the frame exactly");
    let per_tick = TICK_PERIOD_CYCLES / d;
    assert!(per_tick > TICK_LOOP_CYCLES, "a tick must fit its frame");
    per_tick - TICK_LOOP_CYCLES
}

/// The system cycle, counted from the cycle in which `tick_tx` is enabled (its clock divider
/// restarted, phase 0), at whose end tick `k`'s start bit begins: the tick instant on the pin.
pub const fn tick_start_cycle(divider: u16, k: u64) -> u64 {
    let gap = tick_tx_gap(divider) as u64;
    // The preamble, the copy to X, the gap's Y + 1 cycles and the word's four.
    (TICK_PREAMBLE_CYCLES as u64 + 1 + gap + 1 + 4) * divider as u64 + TICK_PERIOD_CYCLES as u64 * k
}

/// Bit 31 of an `edge_stamp` word: the level the line went to (1 lit).
pub const EDGE_LEVEL: u32 = 1 << 31;

/// The system cycle of machine A's first look at its line, from the cycle in which it is enabled
/// at `entry_a`: two `set`s and a `jmp` come first.
pub const EDGE_FIRST_LOOK_A: u32 = 3;

/// Machine B's first look, from the same enable at `entry_b`: one cycle after A's.
pub const EDGE_FIRST_LOOK_B: u32 = EDGE_FIRST_LOOK_A + 1;

/// Cycles from a pad's change to the first look that can see it: the input synchronizer's two
/// (RP2350 data sheet §11.5.6.3, p. 824; the interpreter models the same, `tests/pio_block.py`).
pub const INPUT_SYNC_CYCLES: u32 = 2;

/// The system cycle (mod 2³²) of the look that made an `edge_stamp` word, for the machine whose
/// first look is `first_look`: X counts down once every two cycles from 0, and the word holds its
/// low 31 bits.
pub const fn edge_look_cycle(word: u32, first_look: u32) -> u32 {
    let looks = (word & !EDGE_LEVEL).wrapping_neg() & !EDGE_LEVEL;
    first_look.wrapping_add(looks.wrapping_mul(2))
}

/// The tick transmitter, `firmware/standin/tick_tx.pio`.
pub fn tick_tx() -> pio::Program<32> {
    pio::pio_file!("../standin/tick_tx.pio", select_program("tick_tx")).program
}

/// The frame receiver, `firmware/standin/frame_rx.pio`.
pub fn frame_rx() -> pio::Program<32> {
    pio::pio_file!("../standin/frame_rx.pio", select_program("frame_rx")).program
}

/// The edge stamp, `firmware/standin/edge_stamp.pio`.
pub fn edge_stamp() -> pio::Program<32> {
    edge_stamp_with_entries().0
}

/// The edge stamp and its two entry points, relative to the program's start: machine A starts
/// at the first, machine B at the second.
pub fn edge_stamp_with_entries() -> (pio::Program<32>, u8, u8) {
    let p = pio::pio_file!("../standin/edge_stamp.pio", select_program("edge_stamp"));
    (p.program, p.public_defines.entry_a as u8, p.public_defines.entry_b as u8)
}

/// Every stand-in program, by the name `pio_words --standin` prints it under.
pub fn programs() -> [(&'static str, pio::Program<32>); 3] {
    [("tick_tx", tick_tx()), ("frame_rx", frame_rx()), ("edge_stamp", edge_stamp())]
}
