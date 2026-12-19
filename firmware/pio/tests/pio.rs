//! The PIO crate's constants and programs, on the host. What the programs do, cycle by cycle, is
//! `tests/test_pio.py`'s, on the interpreter.

use xhub_link::consts::LINK_BAUD;
use xhub_pio::{
    CONVST_DELAY_CYCLES, CYCLES_PER_BIT, LINK_DIVIDER, SYS_CYCLES_PER_FRAME, link_tx, pio_divider,
    programs, sample_timer, sample_timer_config, tick_rx,
};

#[test]
fn the_fallback_is_the_divider() {
    assert_eq!(pio_divider(25_000_000), 1);
    assert_eq!(pio_divider(12_500_000), 2);
    assert_eq!(LINK_DIVIDER, pio_divider(LINK_BAUD));
    assert_eq!(LINK_DIVIDER, 1);
    assert_eq!(CYCLES_PER_BIT, 6);
}

#[test]
#[should_panic]
fn a_rate_that_does_not_divide_is_refused() {
    let _ = pio_divider(std::hint::black_box(24_000_000));
}

#[test]
fn convst_comes_after_the_start_bit_is_confirmed() {
    // Plan Call 13: at least 3 cycles, the start bit's middle at 6 cycles a bit.
    assert!(CONVST_DELAY_CYCLES >= 3);
    assert!(CONVST_DELAY_CYCLES > CYCLES_PER_BIT / 2);
}

#[test]
fn the_sample_timer_words_give_3000_over_r() {
    assert_eq!(SYS_CYCLES_PER_FRAME, 3000);
    assert_eq!(sample_timer_config(2), [0, 1494]);
    assert_eq!(sample_timer_config(3), [1, 994]);
    assert_eq!(sample_timer_config(4), [2, 744]);
}

#[test]
#[should_panic]
fn r_of_five_is_refused() {
    let _ = sample_timer_config(std::hint::black_box(5));
}

#[test]
fn the_programs_fit_and_set_optional_side_set() {
    for (name, p) in programs() {
        assert!(p.code.len() <= 32, "{name}");
        assert!(p.origin.is_none(), "{name}: relocatable");
        assert!(p.side_set.optional(), "{name}: only CONVST or the line's own instructions drive it");
        assert_eq!(p.side_set.bits(), 2, "{name}: one pin and its enable");
        assert!(!p.side_set.pindirs(), "{name}");
    }
    // tick_rx and sample_timer share a PIO block (IRQ 0, the CONVST pin).
    assert!(tick_rx().code.len() + sample_timer().code.len() <= 32);
    assert_eq!(link_tx().code.len(), 4);
}
