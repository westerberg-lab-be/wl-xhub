//! The digital word (§8.8), the lever's comparator (§5.6) and the hub's debounce of the booth
//! inputs (§8.8). The golden `debounce` cases, made by the independent Python reference, are
//! checked in `tests/frame.rs` with every other kind.

use xmultitap_link::digital::{
    BUTTON, BUTTON_NM, BoothRaw, Comparator, DEFINED, Debounce, Input, LEVER, LEVER_NM, LeverNm, LeverThresh,
    read_inputs, unknown_bits,
};

/// A small deterministic generator (SplitMix64), as in `tests/crc.rs`.
struct SplitMix(u64);

impl SplitMix {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// True with probability `p` (0-1).
    fn chance(&mut self, p: f64) -> bool {
        (self.next() >> 11) as f64 / (1u64 << 53) as f64 <= p
    }
}

const DEFAULTS: LeverThresh = LeverThresh::DEFAULT;

/// One frame's readings: the lever at `code`, the button open, both plugged in, the supply good.
fn raw(code: i16) -> BoothRaw {
    BoothRaw { lever_code: Some(code), button_pressed: false, present: [true, true], lever_ok: true, button_ok: true }
}

fn button(closed: bool) -> BoothRaw {
    BoothRaw { button_pressed: closed, ..raw(0) }
}

/// The words for these readings from a hub just started.
fn words(d: &mut Debounce, raws: &[BoothRaw]) -> Vec<u16> {
    raws.iter().map(|r| d.step(r)).collect()
}

/// A debounce at lockout 1 (N = 5 frames), settled: both inputs measured and out of the lockout
/// their clearing started (frames 0-9 at rest), so the next step is frame 10.
fn settled() -> Debounce {
    let mut d = Debounce::new(1, DEFAULTS);
    let w = words(&mut d, &[raw(0); 10]);
    assert_eq!(w, [LEVER_NM | BUTTON_NM, LEVER_NM | BUTTON_NM, LEVER_NM | BUTTON_NM, LEVER_NM | BUTTON_NM, 0, 0, 0, 0, 0, 0]);
    d
}

/// The frames (counted from the first given) where the word changes, with the new word.
fn changes(w: &[u16]) -> Vec<(usize, u16)> {
    (0..w.len()).filter(|&f| f > 0 && w[f] != w[f - 1]).map(|f| (f, w[f])).collect()
}

#[test]
fn test_bits_are_section_8_8s() {
    assert_eq!((LEVER, BUTTON, LEVER_NM, BUTTON_NM), (0x0001, 0x0002, 0x0100, 0x0200));
    assert_eq!(DEFINED, 0x0303);
    assert_eq!(DEFINED, LEVER | BUTTON | LEVER_NM | BUTTON_NM);
    assert_eq!((DEFAULTS.threshold, DEFAULTS.hysteresis), (16384, 1638));
}

#[test]
fn test_not_measured_wins_over_the_state_bit() {
    use Input::*;
    assert_eq!(read_inputs(0x0101), [NotMeasured, Released]);
    assert_eq!(read_inputs(0x0202), [Released, NotMeasured]);
    assert_eq!(read_inputs(0x0303), [NotMeasured, NotMeasured]);
    assert_eq!(read_inputs(0x0000), [Released, Released]);
    assert_eq!(read_inputs(0x0001), [Pressed, Released]);
    assert_eq!(read_inputs(0x0002), [Released, Pressed]);
    assert_eq!(read_inputs(0x0003), [Pressed, Pressed]);
    assert_eq!(read_inputs(0x0100), [NotMeasured, Released]);
    assert_eq!(read_inputs(0x0200), [Released, NotMeasured]);
}

#[test]
fn test_reserved_bits_are_not_read() {
    for word in 0..=u16::MAX {
        assert_eq!(read_inputs(word), read_inputs(word & DEFINED), "{word:#06x}");
        assert_eq!(unknown_bits(word), word & !DEFINED, "{word:#06x}");
    }
    assert_eq!(unknown_bits(0xFFFF), 0xFCFC);
}

#[test]
fn test_pressed_sets_at_the_threshold_and_clears_at_threshold_minus_hysteresis() {
    for threshold in [1u16, 1638, 16384, 32767] {
        for hysteresis in [0u16, 1, 1638, 32767] {
            let t = LeverThresh { threshold, hysteresis };
            let at = threshold as i32;
            let low = at - hysteresis as i32;
            let code = |c: i32| c as i16;
            // The setting edge, from released.
            let mut c = Comparator::new();
            assert!(!c.step(code(at - 1), t), "{t:?}: below the threshold");
            assert!(c.step(code(at), t), "{t:?}: at the threshold");
            // The clearing edge, from pressed, where the level is a code an i16 can hold.
            if low >= i16::MIN as i32 {
                let mut c = Comparator::new();
                assert!(c.step(code(at), t));
                if low < i16::MAX as i32 {
                    assert!(c.step(code(low + 1), t), "{t:?}: one above the clearing level");
                }
                // At the clearing level: released, unless it is the threshold itself (hysteresis
                // 0), where the code is also at the threshold and so pressed.
                assert_eq!(c.step(code(low), t), hysteresis == 0, "{t:?}: at the clearing level");
            }
        }
    }
}

#[test]
fn test_the_band_holds_the_state() {
    let mut r = SplitMix(0xBA4D);
    for (threshold, hysteresis) in [(16384u16, 1638u16), (1638, 1638), (32767, 1), (100, 32767), (20000, 2)] {
        let t = LeverThresh { threshold, hysteresis };
        let low = (threshold as i32 - hysteresis as i32).max(i16::MIN as i32 - 1);
        let band: Vec<i16> = if threshold as i32 - low <= 5000 {
            ((low + 1)..threshold as i32).map(|c| c as i16).collect()
        } else {
            (0..5000).map(|_| (low + 1 + (r.next() % (threshold as i32 - low - 1) as u64) as i32) as i16).collect()
        };
        for &code in &band {
            let mut c = Comparator::new();
            assert!(!c.step(code, t), "{t:?} {code}: from released");
            let mut c = Comparator::new();
            c.step(threshold as i16, t);
            assert!(c.step(code, t), "{t:?} {code}: from pressed");
        }
    }
}

#[test]
fn test_the_comparator_rests_released_while_not_measured() {
    let t = DEFAULTS;
    let mut c = Comparator::new();
    assert!(c.step(15000, t) == false, "new is released");
    assert!(c.step(20000, t));
    c.reset();
    assert!(!c.step(15000, t), "reset is released: 15000 is inside the band");

    // In the debounce: pressed, then not measured; the comparator rests released, so a position
    // inside the band reads released when measured again, and one at the threshold pressed.
    let mut d = settled();
    assert_eq!(d.step(&raw(20000)), LEVER);
    for _ in 0..5 {
        assert_eq!(d.step(&BoothRaw { lever_code: None, ..raw(20000) }), LEVER_NM);
    }
    assert_eq!(d.step(&raw(15000)), 0, "re-measured inside the band: released");
    let mut d = settled();
    assert_eq!(d.step(&raw(20000)), LEVER);
    assert_eq!(d.step(&BoothRaw { present: [false, true], ..raw(20000) }), LEVER_NM);
    for _ in 0..4 {
        assert_eq!(d.step(&raw(20000)), LEVER_NM, "held for the lockout");
    }
    assert_eq!(d.step(&raw(20000)), LEVER, "pressed in the frame it clears");
}

#[test]
fn test_bit_8_mirrors_channel_8() {
    let mut r = SplitMix(0xB178);
    for _ in 0..300 {
        let lockout = [0u16, 1, 2, 7][(r.next() % 4) as usize];
        let t = LeverThresh { threshold: (r.next() % 32768) as u16, hysteresis: (r.next() % 32768) as u16 };
        let mut d = Debounce::new(lockout, t);
        for _ in 0..400 {
            let raw = BoothRaw {
                lever_code: if r.chance(0.03) { None } else { Some(((r.next() % 63897) as i32 - 31129) as i16) },
                button_pressed: r.chance(0.5),
                present: [!r.chance(0.05), !r.chance(0.05)],
                lever_ok: !r.chance(0.02),
                button_ok: !r.chance(0.02),
            };
            let word = d.step(&raw);
            let nm = d.lever_not_measured();
            assert_eq!(nm.is_some(), word & LEVER_NM != 0, "{raw:?} {word:#06x} {nm:?}");
            if nm.is_some() {
                assert_eq!(word & LEVER, 0);
            }
            if word & BUTTON_NM != 0 {
                assert_eq!(word & BUTTON, 0);
            }
            assert_eq!(unknown_bits(word), 0);
            // The causes, as channel 8's reasons will be (Task 8): an open presence pin, a fault
            // on its line, or no reading, each seen in this frame when it is the only one.
            if !raw.button_ok || !raw.present[1] {
                assert_eq!(word & BUTTON_NM, BUTTON_NM);
            }
            if !raw.present[0] {
                assert_eq!(nm, Some(LeverNm::Absent));
            } else if !raw.lever_ok {
                assert_eq!(nm, Some(LeverNm::SupplyFault));
            }
        }
    }
}

#[test]
fn test_debounce_reports_the_first_transition_in_its_frame() {
    // The button closes at frame 10: pressed in frame 10, not a frame later.
    let mut d = settled();
    assert_eq!(d.step(&button(true)), BUTTON);
    // The lever's position reaches the threshold at frame 10: pressed in frame 10.
    let mut d = settled();
    assert_eq!(d.step(&raw(16383)), 0);
    for _ in 0..5 {
        assert_eq!(d.step(&raw(16383)), 0);
    }
    assert_eq!(d.step(&raw(16384)), LEVER);
    // Released in the frame the position first reaches the clearing level, after the lockout.
    for code in [17000, 16000, 15000, 14747] {
        assert_eq!(d.step(&raw(code)), LEVER);
    }
    assert_eq!(d.step(&raw(14746)), 0);
}

#[test]
fn test_bounce_within_the_lockout_is_one_transition() {
    let mut d = settled();
    let seq = [true, false, true, false, true, true, true, true, true, true];
    let w = words(&mut d, &seq.map(button));
    assert_eq!(w, vec![BUTTON; 10], "pressed at 0 and held; the bounces at 1-3 are not read");
    // The lever's position crossing back and forth within the lockout: the same.
    let mut d = settled();
    let w = words(&mut d, &[raw(17000), raw(10000), raw(17000), raw(10000), raw(17000), raw(17000), raw(17000)]);
    assert_eq!(w, vec![LEVER; 7]);
}

#[test]
fn test_a_short_press_ends_at_the_lockout() {
    for n in 1..=5 {
        // Closed for n frames: pressed at 0, released at N = 5, whatever n up to N.
        let mut d = settled();
        let raws: Vec<BoothRaw> = (0..12).map(|f| button(f < n)).collect();
        let w = words(&mut d, &raws);
        assert_eq!(changes(&w), vec![(5, 0)], "closed for {n} frames");
        assert_eq!(w[0], BUTTON);
    }
    // Closed for 6 frames: released at 6, the first open frame after the lockout.
    let mut d = settled();
    let w = words(&mut d, &(0..12).map(|f| button(f < 6)).collect::<Vec<_>>());
    assert_eq!(changes(&w), vec![(6, 0)]);
}

#[test]
fn test_not_measured_sets_at_once_and_clears_after_a_lockout() {
    // The lever's plug pulled while pressed: not measured in that very frame, state bit 0.
    let mut d = settled();
    assert_eq!(d.step(&raw(20000)), LEVER);
    assert_eq!(d.lever_not_measured(), None);
    let pulled = BoothRaw { present: [false, true], ..raw(20000) };
    assert_eq!(d.step(&pulled), LEVER_NM);
    assert_eq!(d.lever_not_measured(), Some(LeverNm::Absent));
    // Pushed home with its presence pin bouncing: not measured until present for a whole lockout
    // (5 frames after the last open reading), then measured in that frame.
    let seq = [true, false, true, true, false, true, true, true, true, true, true];
    let w: Vec<u16> = seq.iter().map(|&p| d.step(&BoothRaw { present: [p, true], ..raw(0) })).collect();
    assert_eq!(w, vec![LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, LEVER_NM, 0, 0]);
    assert_eq!(d.lever_not_measured(), None);
    // The button the same, on its own bit.
    let mut d = settled();
    assert_eq!(d.step(&button(true)), BUTTON);
    let gone = BoothRaw { present: [true, false], ..button(true) };
    assert_eq!(d.step(&gone), BUTTON_NM);
    assert_eq!(d.lever_not_measured(), None, "the lever is not touched");
    let w = words(&mut d, &[button(true); 6]);
    assert_eq!(w, vec![BUTTON_NM, BUTTON_NM, BUTTON_NM, BUTTON_NM, BUTTON, BUTTON]);
    // No reading on channel 8: not measured in that frame alone.
    let mut d = settled();
    let none = BoothRaw { lever_code: None, ..raw(20000) };
    let w = words(&mut d, &[raw(20000), none, raw(20000), none, none, raw(20000)]);
    assert_eq!(w, vec![LEVER, LEVER_NM, LEVER, LEVER_NM, LEVER_NM, LEVER]);
    d.step(&none);
    assert_eq!(d.lever_not_measured(), Some(LeverNm::NoReading));
}

#[test]
fn test_measured_again_starts_a_lockout() {
    // The button unplugged while closed at frame 10, back from 11: held through 14, measured
    // (pressed) at 15, which starts a lockout: opened from 16, it is released at 15 + N = 20.
    let mut d = settled();
    let mut seq = vec![BoothRaw { present: [true, false], ..button(true) }];
    seq.extend([button(true); 5]);
    seq.extend([button(false); 6]);
    let w = words(&mut d, &seq);
    assert_eq!(changes(&w), vec![(5, BUTTON), (10, 0)], "{w:?}");
    assert_eq!(w[..5], [BUTTON_NM; 5]);
    // The lever after a frame with no reading: measured again at 12 (pressed), let go from 13,
    // released at 12 + N = 17.
    let mut d = settled();
    let mut seq = vec![raw(0), BoothRaw { lever_code: None, ..raw(0) }, raw(20000)];
    seq.extend([raw(0); 6]);
    let w = words(&mut d, &seq);
    assert_eq!(w, vec![0, LEVER_NM, LEVER, LEVER, LEVER, LEVER, LEVER, 0, 0]);
}

#[test]
fn test_the_hold_keeps_its_cause() {
    // While held after the plug comes back, channel 8's reason stays the one that was seen.
    let mut d = settled();
    d.step(&BoothRaw { lever_ok: false, ..raw(0) });
    assert_eq!(d.lever_not_measured(), Some(LeverNm::SupplyFault));
    for _ in 0..4 {
        d.step(&BoothRaw { lever_code: None, ..raw(0) });
        assert_eq!(d.lever_not_measured(), Some(LeverNm::SupplyFault));
    }
    d.step(&raw(0));
    assert_eq!(d.lever_not_measured(), None);
    // An open presence pin outranks the fault line in the same frame: with no lever plugged in the board holds
    // that line low as well. A plug pushed home shows its presence first, then the line lets go.
    let unplugged = BoothRaw { lever_ok: false, present: [false, true], ..raw(0) };
    d.step(&unplugged);
    assert_eq!(d.lever_not_measured(), Some(LeverNm::Absent));
    d.step(&BoothRaw { lever_ok: false, ..raw(0) });
    assert_eq!(d.lever_not_measured(), Some(LeverNm::SupplyFault));
    d.step(&raw(0));
    assert_eq!(d.lever_not_measured(), Some(LeverNm::SupplyFault), "the hold keeps the last cause seen");
    d.step(&unplugged);
    assert_eq!(d.lever_not_measured(), Some(LeverNm::Absent));
    // A hub just started has seen no plug yet: absent until its first lockout has passed.
    let mut d = Debounce::new(1, DEFAULTS);
    d.step(&raw(0));
    assert_eq!(d.lever_not_measured(), Some(LeverNm::Absent));
}

#[test]
fn test_a_fault_of_both_lines_sets_both() {
    let mut d = settled();
    let both = BoothRaw { button_pressed: true, ..raw(20000) };
    assert_eq!(d.step(&both), LEVER | BUTTON);
    let fault = BoothRaw { lever_ok: false, button_ok: false, ..both };
    let w = words(&mut d, &[fault, fault, fault, both, both, both, both, both, both]);
    let nm = LEVER_NM | BUTTON_NM;
    assert_eq!(w, vec![nm, nm, nm, nm, nm, nm, nm, LEVER | BUTTON, LEVER | BUTTON]);
}

#[test]
fn test_a_fault_line_voids_its_own_input_and_never_the_other() {
    // Both pressed; three frames of one input's fault, then its hold of a whole lockout. The other goes on.
    let both = BoothRaw { button_pressed: true, ..raw(20000) };
    for (fault, nm, other) in [
        (BoothRaw { button_ok: false, ..both }, BUTTON_NM, LEVER),
        (BoothRaw { lever_ok: false, ..both }, LEVER_NM, BUTTON),
    ] {
        let mut d = settled();
        assert_eq!(d.step(&both), LEVER | BUTTON);
        let w = words(&mut d, &[fault, fault, fault, both, both, both, both, both, both]);
        let held = nm | other;
        assert_eq!(w, vec![held, held, held, held, held, held, held, LEVER | BUTTON, LEVER | BUTTON]);
    }
    // And the other still moves: the lever let go while the button is faulted.
    let mut d = settled();
    let w = words(&mut d, &[BoothRaw { button_ok: false, ..raw(20000) }; 6]);
    assert_eq!(w, vec![LEVER | BUTTON_NM; 6]);
    assert_eq!(d.step(&BoothRaw { button_ok: false, ..raw(0) }), BUTTON_NM);
}

#[test]
fn test_lockout_zero_is_the_default_250_frames() {
    let mut d = Debounce::new(0, DEFAULTS);
    assert_eq!(d.lockout_100us(), 50);
    let w = words(&mut d, &[button(false); 500]);
    assert_eq!(changes(&w), vec![(249, 0)], "not measured for frames 0-248, measured at 249");
    // Read again from 249 + 250 = 499: pressed at 500, released at 750.
    let mut raws = vec![button(true); 10];
    raws.extend(vec![button(false); 300]);
    let w = words(&mut d, &raws);
    assert_eq!(w[0], BUTTON);
    assert_eq!(changes(&w), vec![(250, 0)]);
    // The values the hub accepts are used as given; anything else is the default (the unit
    // block refuses it, Task 8), and the lockout in force is never 0.
    for (given, in_force) in [(1u16, 1u16), (7, 7), (1000, 1000), (1001, 50), (u16::MAX, 50), (0, 50)] {
        assert_eq!(Debounce::new(given, DEFAULTS).lockout_100us(), in_force, "{given}");
    }
    let mut d = Debounce::new(1000, DEFAULTS);
    let w = words(&mut d, &[button(false); 5000]);
    assert_eq!(changes(&w), vec![(4999, 0)], "1000 units: 5000 frames");
}

#[test]
fn test_inputs_debounce_independently() {
    let mut d = settled();
    // The lever pressed at 0, the button at 2, the lever let go at 3 (released at 5, its
    // lockout's end), the button released at 4 (its lockout ends at 7).
    let raws = [
        raw(20000),
        raw(20000),
        BoothRaw { button_pressed: true, ..raw(20000) },
        button(true),
        button(false),
        button(false),
        button(false),
        button(false),
    ];
    let w = words(&mut d, &raws);
    assert_eq!(w, vec![LEVER, LEVER, LEVER | BUTTON, LEVER | BUTTON, LEVER | BUTTON, BUTTON, BUTTON, 0]);
    // One input not measured leaves the other's state and lockout alone.
    let mut d = settled();
    assert_eq!(d.step(&button(true)), BUTTON);
    let w = words(&mut d, &[BoothRaw { present: [false, true], ..button(false) }; 6]);
    assert_eq!(w, vec![LEVER_NM | BUTTON, LEVER_NM | BUTTON, LEVER_NM | BUTTON, LEVER_NM | BUTTON, LEVER_NM, LEVER_NM]);
}

#[test]
fn test_a_new_debounce_starts_not_measured() {
    let mut d = Debounce::new(1, DEFAULTS);
    let both = BoothRaw { button_pressed: true, ..raw(20000) };
    let w = words(&mut d, &[both; 12]);
    let nm = LEVER_NM | BUTTON_NM;
    assert_eq!(w, vec![nm, nm, nm, nm, LEVER | BUTTON, LEVER | BUTTON, LEVER | BUTTON, LEVER | BUTTON, LEVER | BUTTON,
        LEVER | BUTTON, LEVER | BUTTON, LEVER | BUTTON]);
}

#[test]
fn test_set_lever_takes_effect_at_the_next_step() {
    let mut d = settled();
    assert_eq!(d.step(&raw(12000)), 0);
    d.set_lever(LeverThresh { threshold: 10000, hysteresis: 500 });
    assert_eq!(d.step(&raw(12000)), LEVER);
    for _ in 0..4 {
        assert_eq!(d.step(&raw(12000)), LEVER);
    }
    d.set_lever(DEFAULTS);
    assert_eq!(d.step(&raw(12000)), 0, "12000 is at or below 16384 - 1638");
    assert_eq!(words(&mut d, &[raw(0); 5]), vec![0; 5]);
    // A hysteresis larger than the threshold puts the clearing level below 0: only a negative
    // reading releases (§8.5: every pair is accepted).
    d.set_lever(LeverThresh { threshold: 1000, hysteresis: 3000 });
    let w = words(&mut d, &[raw(1000), raw(0), raw(0), raw(0), raw(0), raw(0), raw(-1999), raw(-2000)]);
    assert_eq!(w, vec![LEVER, LEVER, LEVER, LEVER, LEVER, LEVER, LEVER, 0]);
}

#[test]
fn test_the_debounce_is_small_and_fixed() {
    // No buffer that grows with the lockout: a few words of state, whatever N is.
    assert!(core::mem::size_of::<Debounce>() <= 32, "{}", core::mem::size_of::<Debounce>());
    assert!(core::mem::size_of::<Comparator>() <= 2);
}
