//! The hub firmware's logic on the host: records, the tick's conversion, the channels, the
//! start-up check, the mailbox and the housekeeping numbers (Task 16).

use std::sync::atomic::AtomicU32;

use xmultitap_core::ambient::SensorError;
use xmultitap_core::battery::BatteryReport;
use xmultitap_core::fir::{Decimator, R};
use xmultitap_core::link_state::FRAME_NS;
use xmultitap_core::sample::{Reason, Sample};
use xmultitap_fw::busy::Busy;
use xmultitap_fw::front::{Assoc, Front, LIVE_GAP_NS, MICS, RECORD_WAIT_NS, Records, SPAN, Sync, records_needed};
use xmultitap_fw::house::{self, mcp4728, opt4001};
use xmultitap_fw::mailbox::{Mailbox, Shared};
use xmultitap_fw::pins;
use xmultitap_fw::record::{self, MISSING, Record};
use xmultitap_fw::ring::{self, Count};
use xmultitap_fw::selfcheck::{self, Fail, Seen};
use xmultitap_link::digital::{BUTTON, BUTTON_NM, Debounce, LeverThresh};
use xmultitap_link::slow::{Climate, Switch, Threshold};
use xmultitap_pio::{ADC_BUSY_INDEX, ADC_READ_CYCLES, ADC_RECORD_WORDS, SYS_CLK_HZ};

/// A data word as `adc.pio` shifts it in: DOUTA's code on the even bits, DOUTB's on the odd, MSB
/// first (written from adc.pio's comment, not from `adc_split`).
fn data_word(a: i16, b: i16) -> u32 {
    let (a, b) = (a as u16 as u32, b as u16 as u32);
    (0..16).fold(0, |w, i| w | ((a >> (15 - i)) & 1) << (2 * i) | ((b >> (15 - i)) & 1) << (2 * i + 1))
}

/// Levels with the button up or held down (up: its contact closed, BUTTON_N low), each other booth pin at the given
/// level (true = high) and every other pin high.
fn levels(up: bool, lever_present_n: bool, button_present_n: bool, lever_fault_n: bool, button_fault_n: bool) -> u32 {
    let mut l = u32::MAX >> (32 - 15);
    for (pin, high) in [
        (pins::BUTTON_N, !up),
        (pins::LEVER_PRESENT_N, lever_present_n),
        (pins::BUTTON_PRESENT_N, button_present_n),
        (pins::BOOTH_FAULT_N, lever_fault_n),
        (pins::BUTTON_FAULT_N, button_fault_n),
    ] {
        if !high {
            l &= !(1 << (pin - pins::ADC_DOUTA));
        }
    }
    l
}

/// The record pushed during conversion k: `lv` as its levels, `prev` (conversion k − 1's eight
/// inputs, input 1 first) as its data.
fn rec(lv: u32, prev: &[i16; 8]) -> Record {
    [lv, data_word(prev[0], prev[4]), data_word(prev[1], prev[5]), data_word(prev[2], prev[6]), data_word(prev[3], prev[7])]
}

/// Conversion c's eight inputs: distinct per conversion and per input.
fn conv(c: u64) -> [i16; 8] {
    core::array::from_fn(|i| (c.wrapping_mul(8).wrapping_add(i as u64) as i16).wrapping_mul(97))
}

/// Records k − 1, k, k + 1 for a run where conversion c's inputs are `conv(c)` and its levels
/// `lv(c)`.
fn recs_at(k: u64, lv: impl Fn(u64) -> u32) -> Records {
    let mut out = [0u32; 3 * ADC_RECORD_WORDS];
    for (i, c) in (k - 1..=k + 1).enumerate() {
        out[i * ADC_RECORD_WORDS..][..ADC_RECORD_WORDS].copy_from_slice(&rec(lv(c), &conv(c - 1)));
    }
    out
}

const PH_OK: [u8; 2] = [48, 48];
/// Every GPIO high: no button, no plug, no fault.
const GPIO_OK: u32 = !(1 << pins::BUTTON_N); // no fault, no plug, the button up: its contact closed, the pin low
const AMB: Sample = Sample::Value(100);

#[test]
fn a_record_gives_the_eight_inputs_in_order() {
    let inputs = [1, -2, 300, -32768, 32767, 6, -7, 8];
    assert_eq!(record::inputs(&rec(0, &inputs)), inputs);
}

#[test]
fn channels_take_their_inputs_from_the_pin_map() {
    // [adc.input]: channel k is input k + 1 for 0-6, and channel 8 is input 8.
    let inputs = [10, 11, 12, 13, 14, 15, 16, 18];
    for ch in [0, 1, 2, 3, 4, 5, 6, 8] {
        assert_eq!(record::channel(&inputs, ch), inputs[pins::ADC_INPUT[ch].unwrap() as usize - 1]);
    }
    assert_eq!(record::channel(&inputs, 8), 18);
}

#[test]
fn booth_pins_are_active_low_but_the_buttons() {
    // The button up, no plugs, no fault.
    let b = record::booth([levels(true, true, true, true, true); 3], Some(5));
    assert!(!b.button_pressed && b.present == [false, false] && b.lever_ok && b.button_ok && b.lever_code == Some(5));
    // The button held down and both plugs in, no fault.
    let b = record::booth([levels(false, false, false, true, true); 3], None);
    assert!(b.button_pressed && b.present == [true, true] && b.lever_ok && b.button_ok && b.lever_code.is_none());
    let b = record::booth([levels(true, false, true, true, true); 3], None);
    assert!(!b.button_pressed && b.present == [true, false]);
    // The state and the plugs are the middle word's alone.
    let (quiet, busy) = (levels(true, true, true, true, true), levels(false, false, false, true, true));
    let b = record::booth([busy, quiet, busy], None);
    assert!(!b.button_pressed && b.present == [false, false]);
    let b = record::booth([quiet, busy, quiet], None);
    assert!(b.button_pressed && b.present == [true, true]);
}

/// Whether this firmware takes BUTTON_N high for a press, every other pin good.
fn high_is_a_press() -> bool {
    let word = |button: u32| (1 << (pins::BUTTON_FAULT_N - pins::ADC_DOUTA)) | button << (pins::BUTTON_N - pins::ADC_DOUTA);
    let [low, high] = [0, 1].map(|b| record::booth([word(b); 3], None));
    assert!(low.button_ok && high.button_ok && low.button_pressed != high.button_pressed);
    high.button_pressed
}

#[test]
fn the_firmware_and_the_documents_agree_on_which_level_is_a_press() {
    // Each says it in these words: "BUTTON_N high = pressed" (or low). `tests/test_schematic.py` holds the drawn
    // circuit and the normally closed contact to the same.
    for (name, text) in [
        ("parts.md", include_str!("../../../docs/hardware/parts.md")),
        ("the design", include_str!("../../../docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md")),
        ("the runbook", include_str!("../../../docs/bring-up.md")),
        ("button-contact.md", include_str!("../../../docs/asks/button-contact.md")),
        ("pinmap.toml", include_str!("../../../hardware/hub/pinmap.toml")),
        ("sheet_booth.py", include_str!("../../../hardware/gen/sheet_booth.py")),
    ] {
        let text = text.replace('`', "");
        let count = |level: &str| text.matches(&format!("BUTTON_N {level} = pressed")).count();
        let (right, wrong) = if high_is_a_press() { ("high", "low") } else { ("low", "high") };
        assert!(count(right) > 0, "{name} does not say that BUTTON_N {right} = pressed");
        assert_eq!(count(wrong), 0, "{name} says that BUTTON_N {wrong} = pressed");
    }
}

#[test]
fn a_lost_button_signal_is_not_measured_and_never_a_press() {
    // The pins as the board gives them: (BUTTON_N, BUTTON_PRESENT_N, BUTTON_FAULT_N), true = high.
    let word = |(b, p, f): (bool, bool, bool)| {
        (b as u32) << (pins::BUTTON_N - pins::ADC_DOUTA)
            | (p as u32) << (pins::BUTTON_PRESENT_N - pins::ADC_DOUTA)
            | (f as u32) << (pins::BUTTON_FAULT_N - pins::ADC_DOUTA)
            | 1 << (pins::BOOTH_FAULT_N - pins::ADC_DOUTA)
            | 1 << ADC_BUSY_INDEX
    };
    let (rest, press) = (word((false, false, true)), word((true, false, true)));
    let sent = |words: [u32; 3]| {
        // Long at rest and measured, then this for a whole lockout and more.
        let mut d = Debounce::new(0, LeverThresh::DEFAULT);
        for _ in 0..600 {
            d.step(&record::booth([rest; 3], Some(0)));
        }
        let raw = record::booth(words, Some(0));
        let all = [(); 300].map(|_| d.step(&raw) & (BUTTON | BUTTON_NM));
        assert!(all.iter().all(|&w| w == all[0]), "{all:?}");
        all[0]
    };
    assert_eq!(sent([rest; 3]), 0, "at rest: released");
    assert_eq!(sent([press; 3]), BUTTON, "held down: pressed");
    for (what, lost) in [
        ("a broken wire", word((true, false, false))),
        ("a wire shorted to ground", word((false, false, false))),
        ("no plug", word((true, true, false))),
        ("no plug, by its presence pin alone", word((true, true, true))),
        ("a missing record", MISSING),
        ("an idle ring", record::sampled(0)),
        ("a line stuck high", record::sampled(u32::MAX)),
    ] {
        assert_eq!(sent([lost; 3]), BUTTON_NM, "{what}");
        // In the first record alone it is the rule's to catch by the fault line; the pin is the sample's own.
        for at in 0..3 {
            let mut words = [press; 3];
            words[at] = lost;
            let by_presence_alone = lost == word((true, true, true)) && at != 1;
            assert_eq!(sent(words), if by_presence_alone { BUTTON } else { BUTTON_NM }, "{what}, record {at}");
        }
    }
}

#[test]
fn a_fault_line_low_in_any_of_the_three_words_voids_its_own_input_alone() {
    let good = levels(false, false, false, true, true);
    for at in 0..3 {
        let mut w = [good; 3];
        w[at] = levels(false, false, false, false, true); // the lever's line
        let b = record::booth(w, Some(5));
        assert!(!b.lever_ok && b.button_ok && b.button_pressed && b.present == [true, true], "word {at}");
        w[at] = levels(false, false, false, true, false); // the button's
        let b = record::booth(w, Some(5));
        assert!(b.lever_ok && !b.button_ok && b.lever_code == Some(5) && b.present == [true, true], "word {at}");
        assert!(!b.button_pressed, "word {at}: a button that is not measured is never given as pressed");
        // A word that is not in hand is both.
        w[at] = MISSING;
        let b = record::booth(w, Some(5));
        assert!(!b.lever_ok && !b.button_ok && !b.button_pressed, "word {at}");
    }
}

#[test]
fn a_word_that_is_no_levels_word_is_missing() {
    let good = levels(false, false, false, true, true);
    assert_eq!(record::sampled(good), good);
    // An idle ring, a line stuck high throughout, one bit above the 15, and BUSY low.
    for w in [0, u32::MAX, good | 1 << 15, good & !(1 << ADC_BUSY_INDEX)] {
        assert_eq!(record::sampled(w), MISSING, "{w:#010x}");
    }
    // The path: such a word in any of the three records voids both inputs.
    let k = 30;
    for bad in [0, u32::MAX] {
        for at in k - 1..=k + 1 {
            let s = Front::new(true).on_tick(0, Some(&recs_at(k, |c| if c == at { bad } else { good })), GPIO_OK, PH_OK, AMB);
            assert!(!s.booth.lever_ok && !s.booth.button_ok && !s.booth.button_pressed, "{bad:#x} in record {at}");
        }
    }
    let s = Front::new(true).on_tick(0, Some(&recs_at(k, |_| good)), GPIO_OK, PH_OK, AMB);
    assert!(s.booth.lever_ok && s.booth.button_ok && s.booth.button_pressed);
}

#[test]
fn the_booth_and_the_lever_are_the_ticks_own_conversion_never_a_later_one() {
    // The button is closed only at conversion k: record k's levels. Records k − 1 and k + 1 say
    // open; a front reading a later (or earlier) record's levels sees it open.
    let k = 30;
    let lv = |c: u64| levels(c != k, false, false, true, true);
    let mut f = Front::new(true);
    let s = f.on_tick(0, Some(&recs_at(k, lv)), GPIO_OK, PH_OK, AMB);
    assert!(s.booth.button_pressed);
    // Channels 2-6 and the lever's code are conversion k's own inputs, from record k + 1.
    for ch in 2..7 {
        assert_eq!(s.samples[ch], Sample::Value(conv(k)[ch]));
    }
    assert_eq!(s.booth.lever_code, Some(conv(k)[7]));
    assert_eq!(s.samples[7], AMB);
}

#[test]
fn the_mics_decimate_conversions_k_minus_2_to_k() {
    let mut f = Front::new(true);
    let mut reference = [Decimator::<R>::new(), Decimator::<R>::new()];
    let k0 = 10u64;
    for n in 0..(SPAN as u64 / R as u64 + 3) {
        let k = k0 + n * R as u64;
        let s = f.on_tick(n * FRAME_NS, Some(&recs_at(k, |_| 0)), GPIO_OK, PH_OK, AMB);
        for (m, &ch) in MICS.iter().enumerate() {
            let want = reference[m].push([conv(k - 2)[ch], conv(k - 1)[ch], conv(k)[ch]]);
            // The run after tick n: its first conversion, then R a tick.
            if 1 + n as usize * R >= SPAN {
                assert_eq!(s.samples[ch], want, "tick {n}");
            } else {
                assert_eq!(s.samples[ch], Sample::NotMeasured(Reason::Stale), "tick {n}");
            }
        }
    }
}

#[test]
fn a_mic_is_stale_until_its_span_is_one_unbroken_run() {
    let mut f = Front::new(true);
    let mut t = 0;
    let mut k = 5;
    let mut tick = |f: &mut Front, dt: u64, present: bool| {
        t += dt;
        k += R as u64;
        f.on_tick(t, present.then(|| recs_at(k, |_| 0)).as_ref(), GPIO_OK, PH_OK, AMB).samples[0]
    };
    // The first tick's conversion counts once; each continuous tick adds R.
    let fresh_after = (SPAN - 1).div_ceil(R);
    for i in 0..fresh_after {
        assert_eq!(tick(&mut f, FRAME_NS, true), Sample::NotMeasured(Reason::Stale), "tick {i}");
    }
    assert!(matches!(tick(&mut f, FRAME_NS, true), Sample::Value(_)));
    // A gap longer than a break: stale again.
    assert_eq!(tick(&mut f, 2 * FRAME_NS, true), Sample::NotMeasured(Reason::Stale));
    for _ in 0..fresh_after {
        tick(&mut f, FRAME_NS, true);
    }
    assert!(matches!(tick(&mut f, FRAME_NS, true), Sample::Value(_)));
    // A tick without its records: reason 4 now, stale after.
    assert_eq!(tick(&mut f, FRAME_NS, false), Sample::NotMeasured(Reason::AdcFault));
    assert_eq!(tick(&mut f, FRAME_NS, true), Sample::NotMeasured(Reason::Stale));
}

#[test]
fn a_tick_without_its_records_is_reason_4_on_every_adc_channel() {
    let pressed = levels(false, false, false, true, true) << pins::ADC_DOUTA;
    let mut f = Front::new(true);
    // Two ticks with their records, their live pins quiet and their records' levels pressed.
    for n in 0..2 {
        f.on_tick(n * FRAME_NS, Some(&recs_at(9 + 3 * n, |_| levels(false, false, false, true, true))), GPIO_OK, PH_OK, AMB);
    }
    let s = f.on_tick(2 * FRAME_NS, None, pressed, PH_OK, AMB);
    for ch in 0..7 {
        assert_eq!(s.samples[ch], Sample::NotMeasured(Reason::AdcFault), "channel {ch}");
    }
    assert_eq!(s.samples[7], AMB);
    // The booth is the last tick's live pins, never the last record's levels; the lever has no code.
    assert!(!s.booth.button_pressed && s.booth.present == [false; 2] && s.booth.lever_code.is_none());
    assert!(s.booth.lever_ok && s.booth.button_ok);
    let s = f.on_tick(3 * FRAME_NS, None, GPIO_OK, PH_OK, AMB);
    assert!(s.booth.button_pressed && s.booth.present == [true; 2] && s.booth.button_ok && s.booth.lever_code.is_none());
}

#[test]
fn a_missing_record_never_gives_a_measured_booth_by_default() {
    let pressed = levels(false, false, false, true, true) << pins::ADC_DOUTA;
    let ok = |f: &mut Front, t: u64| {
        let b = f.on_tick(t, None, pressed, PH_OK, AMB).booth;
        assert!(b.lever_code.is_none() && b.lever_ok, "no reading of the lever, and no fault of its cable");
        assert_eq!(b.button_pressed, b.button_ok, "pressed is never said of a button that is not good");
        b.button_ok
    };
    // From the start: three reads of the live pins before either input is good.
    for adc_ok in [true, false] {
        let mut f = Front::new(adc_ok);
        assert_eq!([0, 1, 2, 3].map(|n| ok(&mut f, n * FRAME_NS)), [false, false, true, true]);
        // A gap longer than a break, and a core 0 catching up (reads too close together): three again.
        assert_eq!([5, 6, 7].map(|n| ok(&mut f, n * FRAME_NS)), [false, false, true]);
        let t = 7 * FRAME_NS + LIVE_GAP_NS - 1;
        assert_eq!([0, 1, 2].map(|n| ok(&mut f, t + n * FRAME_NS)), [false, false, true]);
        assert!(ok(&mut f, t + 2 * FRAME_NS + LIVE_GAP_NS), "far enough apart");
    }
}

#[test]
fn a_live_fault_line_low_in_any_of_the_three_ticks_voids_the_button() {
    let good = levels(false, false, false, true, true);
    for at in 0..3 {
        for (lever, button) in [(false, true), (true, false)] {
            let mut f = Front::new(false);
            let mut last = None;
            for n in 0..3 {
                let l = if n == at { levels(false, false, false, lever, button) } else { good };
                last = Some(f.on_tick(n * FRAME_NS, None, l << pins::ADC_DOUTA, PH_OK, AMB).booth);
            }
            let b = last.unwrap();
            // The lever has no reading in any case: its line, as it is now, only gives the reason.
            assert!(b.lever_code.is_none());
            assert_eq!((b.lever_ok, b.button_ok), (lever || at != 2, button), "tick {at}");
        }
    }
}

#[test]
fn a_failed_self_check_is_reason_5_on_every_adc_channel() {
    let mut f = Front::new(false);
    let s = f.on_tick(0, Some(&recs_at(9, |_| 0)), GPIO_OK, PH_OK, AMB);
    for ch in 0..7 {
        assert_eq!(s.samples[ch], Sample::NotMeasured(Reason::SelfCheck), "channel {ch}");
    }
    assert_eq!(s.samples[7], AMB);
    assert!(s.booth.lever_code.is_none());
}

#[test]
fn a_mic_without_a_working_phantom_current_is_not_measured() {
    let mut f = Front::new(true);
    let s = f.on_tick(0, Some(&recs_at(9, |_| 0)), GPIO_OK, [0, 90], AMB);
    assert_eq!(s.samples[0], Sample::NotMeasured(Reason::Absent));
    assert_eq!(s.samples[1], Sample::NotMeasured(Reason::Phantom));
}

#[test]
fn a_mic_at_a_rail_sets_its_clip_bit() {
    let mut f = Front::new(true);
    let k = 9;
    let mut recs = recs_at(k, |_| 0);
    // Conversion k's mic 2 (input 2) at the negative rail: record k + 1, data word 1, DOUTA.
    let mut c = conv(k);
    c[1] = i16::MIN;
    recs[2 * ADC_RECORD_WORDS..].copy_from_slice(&rec(0, &c));
    let s = f.on_tick(0, Some(&recs), GPIO_OK, PH_OK, AMB);
    assert_eq!(s.clip_in, 1 << 1);
}

#[test]
fn a_waited_tick_is_located_by_the_adc_words_written() {
    let mut a = Assoc::new();
    let w = ADC_RECORD_WORDS as u64;
    // Record 20's word 0 is in, none of its data: conversion 20.
    assert_eq!(a.locate(Sync::Waited { adc_words: 20 * w + 1 }), Some(20));
    // The next tick, late: chained.
    assert_eq!(a.locate(Sync::Late), Some(20 + R as u64));
    // Waited and agreeing; then waited and not: reason 4, and the chain restarts from it.
    assert_eq!(a.locate(Sync::Waited { adc_words: (20 + 2 * R as u64) * w + 2 }), Some(20 + 2 * R as u64));
    assert_eq!(a.locate(Sync::Waited { adc_words: 100 * w + 1 }), None);
    assert_eq!(a.locate(Sync::Late), Some(100 + R as u64));
    // The tick's conversion made no record (a whole number of records in): reason 4, and no
    // chain until a waited tick.
    assert_eq!(a.locate(Sync::Waited { adc_words: 200 * w }), None);
    assert_eq!(a.locate(Sync::Late), None);
    // Late with nothing to chain from.
    assert_eq!(Assoc::new().locate(Sync::Late), None);
}

#[test]
fn records_needed_are_k_minus_1_to_k_plus_1() {
    let w = ADC_RECORD_WORDS as u64;
    assert_eq!(records_needed(7), Some((6 * w, 9 * w)));
    assert_eq!(records_needed(0), None);
}

#[test]
fn the_record_wait_is_a_conversion_period_the_read_and_2_us() {
    // 3000 / R cycles to conversion k + 1, 3 for BUSY, the read, rounded up to whole ns, and 2 µs
    // for the DMA and the poll (ARITH): 12,174 ns at R = 3, short of the next tick.
    let cycles = 3000 / R as u64 + 3 + ADC_READ_CYCLES as u64;
    let want = (cycles * 1_000_000_000).div_ceil(SYS_CLK_HZ as u64) + 2_000;
    assert_eq!(RECORD_WAIT_NS, want);
    if R == 3 {
        assert_eq!(RECORD_WAIT_NS, 12_174);
    }
    assert!(RECORD_WAIT_NS < FRAME_NS, "{RECORD_WAIT_NS} ns");
}

/// The whole path, tick by tick, as the DMA ring fills: five words per conversion, R conversions
/// per tick. Each tick is located (waited, or late and chained), core 0 waits for record k + 1,
/// copies records k − 1 to k + 1 out of the ring, and builds the channels. Every tick's lever code
/// and booth levels are its own conversion's.
#[test]
fn ticks_through_the_ring_take_their_own_conversions() {
    const N: usize = 256;
    let ring: [AtomicU32; N] = [const { AtomicU32::new(0) }; N];
    let lv = |c: u64| levels(c % 7 != 0, false, false, true, true);
    let stream = |i: u64| rec(lv(i / 5), &conv((i / 5).wrapping_sub(1)))[(i % 5) as usize];
    let mut written = 0u64;
    let mut fill = |upto: u64| {
        while written < upto {
            ring[(written as usize) & (N - 1)].store(stream(written), std::sync::atomic::Ordering::Relaxed);
            written += 1;
        }
        written as usize
    };
    let w = ADC_RECORD_WORDS as u64;
    let (mut count, mut assoc, mut f) = (Count::<N>::new(), Assoc::new(), Front::new(true));
    let mut checked = 0;
    for n in 0..60u64 {
        let k = n * R as u64;
        // The tick word lands when record k's levels are in and none of its data.
        let pos = fill(k * w + 1);
        let sync = if n % 4 == 0 { Sync::Waited { adc_words: count.update(pos) } } else { Sync::Late };
        assert_eq!(assoc.locate(sync), Some(k), "tick {n}");
        let Some((first, need)) = records_needed(k) else { continue };
        let total = count.update(fill(need));
        let mut recs = [0u32; 3 * ADC_RECORD_WORDS];
        assert!(ring::copy(&ring, total, first, 8, &mut recs), "tick {n}");
        let s = f.on_tick(n * FRAME_NS, Some(&recs), GPIO_OK, PH_OK, AMB);
        assert_eq!(s.booth.button_pressed, k % 7 == 0, "tick {n}");
        assert_eq!(s.booth.lever_code, Some(conv(k)[7]), "tick {n}");
        assert_eq!(s.samples[2], Sample::Value(conv(k)[2]), "tick {n}");
        checked += 1;
    }
    assert_eq!(checked, 59);
}

#[test]
fn a_ring_count_only_grows() {
    let mut c = Count::<16>::new();
    assert_eq!(c.update(5), 5);
    assert_eq!(c.update(15), 15);
    assert_eq!(c.update(3), 19);
    assert_eq!(c.update(3), 19);
    assert_eq!(c.total(), 19);
}

#[test]
fn a_ring_copy_refuses_words_not_there() {
    const N: usize = 16;
    let ring: [AtomicU32; N] = core::array::from_fn(|i| AtomicU32::new(i as u32 + 100));
    let mut out = [0u32; 4];
    // Words 20-23 of 24 written: there, wrapped.
    assert!(ring::copy(&ring, 24, 20, 2, &mut out));
    assert_eq!(out, [104, 105, 106, 107]);
    // Not yet written.
    assert!(!ring::copy(&ring, 23, 20, 2, &mut out));
    // Written over, or too close to it.
    assert!(!ring::copy(&ring, 40, 20, 2, &mut out));
    assert!(!ring::copy(&ring, 35, 20, 2, &mut out));
    assert!(ring::copy(&ring, 34, 20, 2, &mut out));
}

fn good() -> Seen {
    Seen { busy_rose_ns: Some(20), busy_fell_ns: Some(3_800), frstdata_at_cs: true, frstdata_after_16: false }
}

#[test]
fn the_self_check_passes_a_working_adc() {
    assert_eq!(selfcheck::judge(&good()), Ok(()));
    assert_eq!(selfcheck::judge(&Seen { busy_fell_ns: Some(selfcheck::BUSY_FALL_NS), ..good() }), Ok(()));
}

#[test]
fn the_self_check_fails_each_thing_a_broken_adc_does() {
    for (seen, why) in [
        (Seen { busy_rose_ns: None, busy_fell_ns: None, ..good() }, Fail::BusyNeverRose),
        (Seen { busy_rose_ns: Some(selfcheck::BUSY_RISE_NS + 1), ..good() }, Fail::BusyNeverRose),
        (Seen { busy_fell_ns: None, ..good() }, Fail::BusyNeverFell),
        (Seen { busy_fell_ns: Some(selfcheck::BUSY_FALL_NS + 1), ..good() }, Fail::BusyNeverFell),
        (Seen { busy_fell_ns: Some(10), ..good() }, Fail::BusyNeverFell),
        (Seen { frstdata_at_cs: false, ..good() }, Fail::FrstdataNotHighAtCs),
        (Seen { frstdata_after_16: true, ..good() }, Fail::FrstdataNotLowAfter16),
    ] {
        assert_eq!(selfcheck::judge(&seen), Err(why), "{seen:?}");
    }
}

/// An ADC whose supply starts to rise at `on_ns` (never, if `None`), answers from half the 14 ms ramp
/// and has settled at its end; its clock moves 10 µs a look at it. `resets` holds each try's time.
struct SimAdc {
    t: u64,
    on_ns: Option<u64>,
    ramp_ns: u64,
    resets: Vec<u64>,
}

impl SimAdc {
    fn new(on_ns: Option<u64>) -> Self {
        SimAdc { t: 7_000_000, on_ns, ramp_ns: 14_000_000, resets: Vec::new() }
    }
}

impl selfcheck::Bench for SimAdc {
    fn now_ns(&mut self) -> u64 {
        self.t += 10_000;
        self.t
    }
    fn reset_and_look(&mut self) -> Seen {
        self.resets.push(self.t);
        self.t += 40_000;
        match self.on_ns {
            Some(on) if self.t >= on + self.ramp_ns / 2 => good(),
            _ => Seen::default(),
        }
    }
}

#[test]
fn the_start_up_check_waits_for_the_supply_before_the_first_reset() {
    let mut adc = SimAdc::new(Some(0));
    let t0 = adc.t;
    assert_eq!(selfcheck::start(&mut adc), Ok(2));
    assert!(adc.resets[0] - t0 >= 100_000_000, "{:?}", adc.resets);
}

#[test]
fn the_start_up_check_passes_an_adc_whose_supply_comes_up_late() {
    // Every start of the ramp from before the first try to 0.4 s: the check passes, and the last
    // reset came after the supply had settled (SBAS642A §8.4.1.6), wherever the ramp fell.
    for on_ms in 0..400 {
        let mut adc = SimAdc::new(Some(on_ms * 1_000_000));
        let got = selfcheck::start(&mut adc);
        assert!(got.is_ok(), "supply at {on_ms} ms: {got:?}");
        let last = *adc.resets.last().unwrap();
        assert!(last >= on_ms * 1_000_000 + adc.ramp_ns, "supply at {on_ms} ms: last reset at {last} ns");
    }
}

#[test]
fn the_start_up_check_gives_up_on_an_adc_that_never_answers() {
    let mut adc = SimAdc::new(None);
    assert_eq!(selfcheck::start(&mut adc), Err(Fail::BusyNeverRose));
    assert_eq!(adc.resets.len(), selfcheck::ATTEMPTS as usize);
    assert!(adc.resets.windows(2).all(|w| w[1] - w[0] >= selfcheck::GAP_NS));
}

fn shared() -> Shared {
    Shared {
        climate: Climate {
            bus_mode: 2,
            bus_seconds: 90,
            temp_centic: 2215,
            rh_centipct: -120,
            air_count: 17,
            air_age_s: 4,
            air_reasons: [3, 8],
            switches: [
                Switch { state: 1, reason: 0, openings: 3, count: 200 },
                Switch { state: 15, reason: 7, openings: 9, count: 100 },
            ],
        },
        battery: BatteryReport { bay_mv: [7400, 8100], charge_pct: [55, 0xFF], bits: 0x0103 },
        temp_decic: -125,
        phantom_100ua: [48, 255],
        usb: true,
        ambient: Ok((7, 0xF_1234)),
        ambient_count: 200,
        pd_in_force: [Threshold { code: 4095, default: false }, Threshold { code: 819, default: true }],
    }
}

#[test]
fn shared_crosses_the_mailbox_whole() {
    for s in [shared(), Shared { ambient: Err(SensorError::NoAck), usb: false, ..shared() }, Shared { ambient: Err(SensorError::Fault), ..shared() }] {
        assert_eq!(Shared::from_words(&s.to_words()), s);
        let m: Mailbox<{ xmultitap_fw::mailbox::SHARED_WORDS }> = Mailbox::new();
        assert_eq!(m.read(), None);
        m.write(s.to_words());
        let (seq, w) = m.read().unwrap();
        assert_eq!((seq, Shared::from_words(&w)), (2, s));
    }
}

#[test]
fn a_reader_never_takes_a_write_in_progress() {
    let m: Mailbox<{ xmultitap_fw::mailbox::SHARED_WORDS }> = Mailbox::new();
    m.write(shared().to_words());
    m.begin_write_for_test();
    assert_eq!(m.read(), None);
}

#[test]
fn housekeeping_numbers() {
    // 7.40 V at a bay is 2.0764 V at its pin, code 2577 (ARITH); back to 7.399 V.
    assert_eq!(house::bay_mv(2577), 7399);
    assert_eq!(house::bay_mv(0), 0);
    // 4.8 mA is 0.48 V at the pin, code 596: 48 in 0.1 mA; saturated at 255.
    assert_eq!(house::phantom_100ua(595), 47);
    assert_eq!(house::phantom_100ua(596), 48);
    assert_eq!(house::phantom_100ua(4095), 255);
    // The data sheet's formula, within 0.1 °C, across the range.
    for code in (500..1100).step_by(7) {
        let v = code as f64 * 3.3 / 4096.0;
        let want = (27.0 - (v - 0.706) / 0.001721) * 10.0;
        assert!((house::temp_decic(code) as f64 - want).abs() <= 1.0, "code {code}");
    }
    // Supplying: the higher present bay, both on a tie, none absent.
    assert_eq!(house::supplying([7400, 8100]), [false, true]);
    assert_eq!(house::supplying([7400, 7400]), [true, true]);
    assert_eq!(house::supplying([7400, 0]), [true, false]);
    assert_eq!(house::supplying([0, 1999]), [false, false]);
}

/// The OPT4001's CRC written again from Figure 8-14's bit lists, one bit at a time.
fn crc_by_list(e: u8, r: u32, c: u8) -> u8 {
    let eb = |i: u32| (e as u32 >> i) & 1;
    let rb = |i: u32| (r >> i) & 1;
    let cb = |i: u32| (c as u32 >> i) & 1;
    let x0 = (0..4).map(eb).chain((0..20).map(rb)).chain((0..4).map(cb)).fold(0, |a, b| a ^ b);
    let x1 = [cb(1), cb(3), eb(1), eb(3)].into_iter().chain((1..20).step_by(2).map(rb)).fold(0, |a, b| a ^ b);
    let x2 = [cb(3), rb(3), rb(7), rb(11), rb(15), rb(19), eb(3)].into_iter().fold(0, |a, b| a ^ b);
    let x3 = rb(3) ^ rb(11) ^ rb(19);
    (x0 | x1 << 1 | x2 << 2 | x3 << 3) as u8
}

#[test]
fn the_opt4001_result_is_read_and_its_crc_checked() {
    let mut seed = 0x2545F491u32;
    for _ in 0..2000 {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        let (e, m, c) = ((seed >> 28) as u8, seed & 0xF_FFFF, ((seed >> 20) & 0xF) as u8);
        assert_eq!(opt4001::crc(e, m, c), crc_by_list(e, m, c));
        let r0 = (e as u16) << 12 | (m >> 8) as u16;
        let r1 = ((m & 0xFF) as u16) << 8 | (c as u16) << 4 | crc_by_list(e, m, c) as u16;
        assert_eq!(opt4001::decode(r0, r1), Ok((e, m, c)));
        assert_eq!(opt4001::decode(r0 ^ 1, r1), Err(SensorError::Fault));
    }
    // Register Ah: auto-range, 6.5 ms (field 4), continuous, latched; its reset value is 0x3208.
    assert_eq!(opt4001::config(4), 0b0011_0001_0011_1000);
}

#[test]
fn the_dac_gets_both_thresholds_in_one_multi_write() {
    assert_eq!(mcp4728::multi_write(819, 4095), [0x40, 0x83, 0x33, 0x42, 0x8F, 0xFF]);
    assert_eq!(mcp4728::multi_write(5000, 0), [0x40, 0x8F, 0xFF, 0x42, 0x80, 0x00]);
}

// --- core 0's busy pin (the frame budget) -----------------------------------------------------------

#[test]
fn the_busy_pin_is_high_for_the_work_alone_twice_a_tick() {
    use std::cell::{Cell, RefCell};
    let clock = Cell::new(0u64);
    let edges = RefCell::new(Vec::<(u64, bool)>::new());
    let mut busy = Busy::new(|high| edges.borrow_mut().push((clock.get(), high)));
    let run = |ns: u64| clock.set(clock.get() + ns);
    assert_eq!(*edges.borrow(), [(0, false)], "low before the first tick");
    // Per tick: ns of work before the wait, the wait, the work after it; whether the record came; whether the
    // tick is left early, as a tick with a dark stop bit is.
    let ticks: [(u64, u64, u64, bool, bool); 5] = [
        (300, 11_000, 8_000, true, false),
        (310, 0, 8_100, true, false), // the record was there already
        (320, RECORD_WAIT_NS, 7_000, false, false), // it never came
        (330, 10_000, 900, true, true),
        (340, 11_900, 8_200, true, false),
    ];
    for (k, &(before, wait, after, came, early)) in ticks.iter().enumerate() {
        clock.set((k as u64 + 1) * FRAME_NS);
        edges.borrow_mut().clear();
        let framed = busy.tick(|busy| {
            run(before);
            let rec = busy.wait(|| {
                run(wait);
                came.then_some(k)
            });
            assert_eq!(rec, came.then_some(k));
            run(after);
            if early {
                return false;
            }
            true
        });
        assert_eq!(framed, !early);
        let e = edges.borrow();
        assert_eq!(e.iter().map(|x| x.1).collect::<Vec<_>>(), [true, false, true, false], "tick {k}: two high times");
        assert_eq!((e[1].0 - e[0].0, e[3].0 - e[2].0), (before, after), "tick {k}");
        assert_eq!(e[2].0 - e[1].0, wait, "tick {k}: low while it waits");
    }
}

#[test]
fn the_dac_holds_a_threshold_only_with_its_whole_register() {
    // Channel A's input register, its EEPROM, channel B's: RDY and POR set, the channel, then what was sent.
    let good = [0xC0, 0x83, 0x33, 0xC8, 0x80, 0x00, 0xD0, 0x8F, 0xFF];
    assert_eq!(mcp4728::holds(&good, 819, 4095), [true; 2]);
    assert_eq!(mcp4728::holds(&good, 4095, 819), [false; 2]);
    // Another code; the supply as reference; gain 2; powered down; another channel's register.
    for (at, byte, want) in [
        (2, 0x34, [false, true]),
        (1, 0x03, [false, true]),
        (1, 0x93, [false, true]),
        (7, 0xEF, [true, false]),
        (6, 0xC0, [true, false]),
    ] {
        let mut b = good;
        b[at] = byte;
        assert_eq!(mcp4728::holds(&b, 819, 4095), want, "byte {at}");
    }
}

#[test]
fn the_busy_pin_is_the_one_the_runbook_names() {
    // The host cannot run the image: its source must give the pin to `Busy`.
    let main = include_str!("../src/main.rs");
    assert!(main.contains("hub_gpio!(pins, EXP_SCLK).into_push_pull_output_in_state(PinState::Low)"));
    assert!(main.contains("Core0::new(hub, adc_ok, Busy::new(busy_level))"));
    assert_eq!(pins::EXP_SCLK, 14, "J601 pin 3, as the runbook's step 2.10 says");
}
