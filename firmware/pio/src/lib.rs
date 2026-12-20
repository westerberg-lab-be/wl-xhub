//! `xhub-pio`: the hub's PIO programs (design §6, §7, §8.1).
//!
//! Three programs, each in a `.pio` file beside this crate's manifest and assembled at compile
//! time by `pio`'s `pio_file!`, so the firmware loads exactly the words the host tests run:
//!
//! - [`tick_rx`] receives the board's tick byte and raises CONVST a fixed delay after its start
//!   edge, the sample instant (§6, §8.1);
//! - [`sample_timer`] raises CONVST R − 1 more times a frame, 3000 / R system cycles apart (§6);
//! - [`link_tx`] sends the hub's bytes, 8N1, LSB first, light = 1 (§8).
//!
//! The bench stand-in's programs (Task 10) are assembled here too, in [`standin`], from the
//! `.pio` files in `firmware/standin/`.
//!
//! The host tests (`tests/test_pio.py`) run the words this crate's `pio_words` binary prints on
//! the interpreter in `tests/pio_block.py`, cycle by cycle. Every timing here is in state-machine
//! or system clock cycles of that interpreter: a statement about the programs, never a time
//! measured on silicon (the tick-to-sample delay is measured per unit in L2, design §13).

#![no_std]

pub mod standin;

use xhub_link::consts::{FRAME_RATE_HZ, LINK_BAUD};

/// The hub's system clock, 150 MHz (design §6: the instant is quantized to 6.7 ns), from the
/// RP2350's crystal (design §7). Every PIO cycle count here assumes it.
pub const SYS_CLK_HZ: u32 = 150_000_000;

/// System clock cycles in one frame period: 150 MHz / 50 kHz.
pub const SYS_CYCLES_PER_FRAME: u32 = SYS_CLK_HZ / FRAME_RATE_HZ;

/// State-machine cycles per bit on the link, at either rate (plan Call 11): the clock divider
/// changes, the programs do not.
pub const CYCLES_PER_BIT: u32 = 6;

/// State-machine cycles from the cycle in which `tick_rx` first sees the start bit (its input
/// already behind the pin's two-cycle synchronizer) to the cycle in which it drives CONVST high
/// (plan Call 13: at least 3, after the start bit is confirmed at its middle, so a glitch shorter
/// than half a bit samples nothing). The delay from the light's edge at the pin adds the
/// synchronizer's two system cycles, under one system cycle of quantization, and the pads'
/// delays, which the interpreter does not model; L2 measures the whole per unit.
pub const CONVST_DELAY_CYCLES: u32 = 4;

/// State-machine cycles CONVST stays high, in both programs (`tick_rx` at its divider,
/// `sample_timer` at divider 1).
pub const CONVST_HIGH_CYCLES: u32 = 4;

/// The PIO flag `tick_rx` raises with its CONVST and `sample_timer` waits on. It must never be
/// enabled to a system interrupt (RP2350 data sheet §11.4.3, p. 805: a WAIT 1 IRQ on such a flag
/// races the handler).
pub const CONVST_IRQ: u8 = 0;

/// Bit 8 of a `tick_rx` FIFO word: the stop bit was dark (a framing error). Bits 7..0 hold the
/// byte either way.
pub const FRAMING_ERROR: u32 = 1 << 8;

/// The clock divider for `tick_rx` and `link_tx` at a link rate: 150 MHz / (6 × baud), so each
/// runs 6 state-machine cycles a bit. 25 MBd is divider 1; the 12.5 MBd fallback is divider 2
/// (plan Call 11; `sample_timer` stays at 1, preflight F6c). A rate that does not divide exactly
/// is refused: in a constant, at compile time.
pub const fn pio_divider(baud: u32) -> u16 {
    assert!(baud > 0 && baud <= SYS_CLK_HZ / CYCLES_PER_BIT, "the rate is 1 to 25 MBd");
    let per_bit = CYCLES_PER_BIT * baud;
    assert!(SYS_CLK_HZ % per_bit == 0, "the rate must divide 150 MHz / 6 exactly");
    let divider = SYS_CLK_HZ / per_bit;
    assert!(divider <= u16::MAX as u32, "the divider's integer part is 16 bits");
    divider as u16
}

/// The divider at the link's rate, `LINK_BAUD`.
pub const LINK_DIVIDER: u16 = pio_divider(LINK_BAUD);

/// The two words the firmware writes once to `sample_timer`'s TX FIFO, in order, for R
/// conversions a frame: R − 2 (its count of later gaps), then the gap's loop count, 3000 / R − 6
/// (`sample_timer.pio` counts the cycles). R is 2, 3 or 4 (design §6); anything else is refused.
pub const fn sample_timer_config(r: u32) -> [u32; 2] {
    assert!(r >= 2 && r <= 4, "R is 2, 3 or 4 (design §6)");
    assert!(SYS_CYCLES_PER_FRAME % r == 0, "the frame must divide into R equal gaps");
    [r - 2, SYS_CYCLES_PER_FRAME / r - 6]
}

/// The tick receiver, `tick_rx.pio`.
pub fn tick_rx() -> pio::Program<32> {
    pio::pio_file!("tick_rx.pio", select_program("tick_rx")).program
}

/// The sample timer, `sample_timer.pio`.
pub fn sample_timer() -> pio::Program<32> {
    pio::pio_file!("sample_timer.pio", select_program("sample_timer")).program
}

/// The link transmitter, `link_tx.pio`.
pub fn link_tx() -> pio::Program<32> {
    pio::pio_file!("link_tx.pio", select_program("link_tx")).program
}

/// Every program, by the name `pio_words` prints it under.
pub fn programs() -> [(&'static str, pio::Program<32>); 3] {
    [("tick_rx", tick_rx()), ("sample_timer", sample_timer()), ("link_tx", link_tx())]
}
