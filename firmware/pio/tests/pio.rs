//! The PIO crate's constants and programs, on the host. What the programs do, cycle by cycle, is
//! `tests/test_pio.py`'s, on the interpreter.

use xmultitap_link::consts::LINK_BAUD;
use xmultitap_pio::{
    ADC_BUSY_INDEX, ADC_LEVELS_COUNT, CONVST_DELAY_CYCLES, CYCLES_PER_BIT, LINK_DIVIDER,
    SYS_CYCLES_PER_FRAME, adc, adc_split, link_tx, pio_divider, programs, sample_timer,
    sample_timer_config, tick_rx,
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
        if name == "adc" {
            continue; // its own test below
        }
        assert!(p.side_set.optional(), "{name}: only CONVST or the line's own instructions drive it");
        assert_eq!(p.side_set.bits(), 2, "{name}: one pin and its enable");
        assert!(!p.side_set.pindirs(), "{name}");
    }
    // tick_rx and sample_timer share a PIO block (IRQ 0, the CONVST pin).
    assert!(tick_rx().code.len() + sample_timer().code.len() <= 32);
    assert_eq!(link_tx().code.len(), 4);
}

#[test]
fn the_adc_readout_drives_cs_and_sclk_in_every_instruction() {
    let p = adc();
    assert!(!p.side_set.optional(), "CS and SCLK are this machine's alone");
    assert_eq!(p.side_set.bits(), 2, "CS and SCLK");
    assert!(!p.side_set.pindirs());
    // With link_tx in the other PIO block (tick_rx and sample_timer fill 23 of the first's 32).
    assert!(adc().code.len() + link_tx().code.len() <= 32);
}

#[test]
fn the_adc_readout_waits_on_busy_and_reads_the_levels_span() {
    // WAIT 1 PIN 2 and WAIT 0 PIN 2 (RP2350 data sheet Table 1014, p. 802: opcode 001, polarity
    // bit 7, source 01, index), with the side-set/delay field masked off.
    let words: Vec<u16> = adc().code.iter().map(|w| w & 0xE0FF).collect();
    let pin = |pol: u16| 0x2000 | (pol << 7) | (0b01 << 5) | ADC_BUSY_INDEX as u16;
    assert!(words.contains(&pin(1)), "waits for BUSY high on index {ADC_BUSY_INDEX}");
    assert!(words.contains(&pin(0)), "waits for BUSY low on index {ADC_BUSY_INDEX}");
    // IN PINS, ADC_LEVELS_COUNT, then IN NULL, 32 - ADC_LEVELS_COUNT (opcode 010, source 000 / 011).
    let levels = 0x4000 | ADC_LEVELS_COUNT as u16;
    let null = 0x4000 | (0b011 << 5) | (32 - ADC_LEVELS_COUNT as u16);
    let at = words.iter().position(|&w| w == levels).expect("in pins, ADC_LEVELS_COUNT");
    assert_eq!(words[at + 1], null, "the levels go to bits 0..ADC_LEVELS_COUNT - 1");
}

#[test]
fn adc_split_takes_the_two_lines_apart_msb_first() {
    // DOUTA sends 0x8001 and DOUTB 0x4002: SCLK 0 carries A's bit 15 (1) and B's (0), and so on.
    let (a, b) = (0x8001u16, 0x4002u16);
    let mut word = 0u32;
    for i in 0..16 {
        word |= (((a >> (15 - i)) & 1) as u32) << (2 * i);
        word |= (((b >> (15 - i)) & 1) as u32) << (2 * i + 1);
    }
    assert_eq!(adc_split(word), (a as i16, b as i16));
    assert_eq!(adc_split(0x5555_5555), (-1, 0));
    assert_eq!(adc_split(0xAAAA_AAAA), (0, -1));
    assert_eq!(adc_split(0b01), (i16::MIN, 0), "the first SCLK's DOUTA bit is the MSB");
    assert_eq!(adc_split(0b10), (0, i16::MIN), "the first SCLK's DOUTB bit is the MSB");
}
