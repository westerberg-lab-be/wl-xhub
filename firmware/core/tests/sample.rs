//! A sample's wire value (§8.3, the plan's Call 7): a real sample is clamped, never sent as the
//! sentinel; only "not measured" is `0x8000`, and always with its reason (§11).

use xmultitap_core::{Reason, Sample, WireValue, to_wire};
use xmultitap_link::consts::{CLAMP_MIN, NOT_MEASURED};

const REASONS: [Reason; 6] =
    [Reason::Absent, Reason::Fault, Reason::Stale, Reason::AdcFault, Reason::SelfCheck, Reason::Phantom];

fn value(code: i16, clip: bool) -> WireValue {
    WireValue { code, clip, nm: None }
}

#[test]
fn test_negative_full_scale_is_clamped_never_the_sentinel() {
    // A mic driven past full scale gives the ADC's −32768, which is 0x8000: it must leave as
    // −31129 (0x8667, −4.7499 V) with its clip flag, a loud sound and not "not measured".
    assert_eq!(to_wire(Sample::Value(-32768)), value(-31129, true));
    assert_eq!(to_wire(Sample::Value(-31130)), value(-31129, true));
    assert_eq!(to_wire(Sample::Value(-31129)), value(-31129, false));
    assert_eq!(to_wire(Sample::Value(32767)), value(32767, true));
    assert_eq!(CLAMP_MIN, -31129);
}

#[test]
fn test_only_not_measured_is_the_sentinel() {
    for r in REASONS {
        let w = to_wire(Sample::NotMeasured(r));
        assert_eq!(w.code as u16, 0x8000, "{r:?}");
        assert_eq!(w.code, NOT_MEASURED);
        assert_eq!(w.nm, Some(r));
        assert!(!w.clip, "{r:?}: a channel not measured has no clip");
    }
    for v in i16::MIN..=i16::MAX {
        let w = to_wire(Sample::Value(v));
        assert_ne!(w.code as u16, 0x8000, "the real sample {v} left as the sentinel");
        assert_eq!(w.nm, None, "the real sample {v} left with a reason");
    }
}

#[test]
fn test_every_other_code_passes_unchanged_and_clips_only_at_a_rail_or_below_the_clamp() {
    for v in i16::MIN..=i16::MAX {
        let w = to_wire(Sample::Value(v));
        if v < CLAMP_MIN {
            assert_eq!(w, value(CLAMP_MIN, true), "{v}");
        } else {
            // −31129 ..= 32766 pass as they are, unflagged; 32767 is the ADC's positive rail.
            assert_eq!(w, value(v, v == i16::MAX), "{v}");
        }
    }
}

#[test]
fn test_reason_codes_are_section_11s() {
    // §11: 1 sensor absent, 2 sensor fault, 3 stale reading, 4 ADC fault, 5 self-check, 6 phantom
    // fault. They go in the slow word's 4-bit fields (sub-slots 20, 21); 0 means none.
    let codes: [u8; 6] = REASONS.map(|r| r as u8);
    assert_eq!(codes, [1, 2, 3, 4, 5, 6]);
    for r in REASONS {
        assert_eq!(r.code(), r as u8);
        assert!(r.code() != 0 && r.code() <= 0xF);
    }
}
