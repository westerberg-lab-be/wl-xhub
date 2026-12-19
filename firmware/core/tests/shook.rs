//! The Shook channel's two-point calibration (§5.2): the raw codes the unit reads at 0.125 V and
//! 4.000 V map to the codes those voltages are sent as, 819 and 26214, and every code between and
//! beyond follows the line through them.

use xhub_core::shook::{CODE_0V125, CODE_4V000, POINT_TOLERANCE, ShookCal};

/// The line through (r0, 819) and (r1, 26214) at `raw`, held to the i16 range as `apply` is.
fn line(r0: i16, r1: i16, raw: i16) -> f64 {
    let t = 819.0 + (raw as f64 - r0 as f64) * (26214.0 - 819.0) / (r1 as f64 - r0 as f64);
    t.clamp(i16::MIN as f64, i16::MAX as f64)
}

#[test]
fn test_shook_two_points() {
    // 819 and 26214 are round(V × 32768 / 5) at 0.125 V and 4.000 V.
    assert_eq!((CODE_0V125, CODE_4V000), (819, 26214));
    let cal = ShookCal::from_points(830, 26180);
    assert_eq!(cal.apply(830), 819);
    assert_eq!(cal.apply(26180), 26214);
    assert_eq!(cal.points(), (830, 26180));
    for raw in i16::MIN..=i16::MAX {
        let got = cal.apply(raw) as f64;
        let want = line(830, 26180, raw);
        assert!((got - want).abs() <= 1.0, "apply({raw}) = {got}, the line {want}");
        // Rounded, in fact: never more than half a code off, except where the line leaves the range.
        assert!((got - want).abs() <= 0.5 + 1e-9, "apply({raw}) = {got}, the line {want}");
    }
    // IDENTITY changes nothing.
    for raw in i16::MIN..=i16::MAX {
        assert_eq!(ShookCal::IDENTITY.apply(raw), raw);
    }
    assert_eq!(ShookCal::IDENTITY.points(), (819, 26214));
    assert_eq!(ShookCal::from_points(819, 26214), ShookCal::IDENTITY);
    // An open input (the 1 MΩ pull-down, 0.000 V) reads raw ≈ 12 on this unit's line; it is sent
    // within one code of 0 (preflight F4b). The raw 0 itself is −12, a value like any other,
    // never clamped to or confused with the sentinel.
    let open_raw = (830.0 - 819.0 * (26180.0 - 830.0) / (26214.0 - 819.0)) as i16;
    assert_eq!(open_raw, 12);
    assert!(cal.apply(open_raw).abs() <= 1, "{}", cal.apply(open_raw));
    assert_eq!(cal.apply(0), -12);
}

#[test]
fn test_shook_line_for_a_gain_below_one() {
    // A unit that reads high: 4.000 V at raw 26600 and 0.125 V at raw 800.
    let cal = ShookCal::from_points(800, 26600);
    assert_eq!(cal.apply(800), 819);
    assert_eq!(cal.apply(26600), 26214);
    for raw in (i16::MIN + 1)..i16::MAX {
        let want = line(800, 26600, raw);
        assert!((cal.apply(raw) as f64 - want).abs() <= 0.5 + 1e-9, "{raw}");
    }
}

#[test]
fn test_an_adc_rail_stays_a_rail() {
    // A code at either rail means "at or past full scale" (Call 7 sets its clip flag): no
    // calibration moves it inward, where it would leave as an ordinary, unflagged value.
    for cal in [ShookCal::from_points(800, 26600), ShookCal::from_points(830, 26180), ShookCal::IDENTITY] {
        assert_eq!(cal.apply(i16::MAX), i16::MAX);
        assert_eq!(cal.apply(i16::MIN), i16::MIN);
    }
    // And no code short of a rail is pushed onto one by a gain below one.
    let low = ShookCal::from_points(800, 26600);
    assert!(low.apply(i16::MAX - 1) < i16::MAX);
    assert!(low.apply(i16::MIN + 1) > i16::MIN);
}

#[test]
fn test_implausible_points_are_refused() {
    // Each point within ±0.25 V (1638 codes) of where it belongs; anything else is a calibration
    // gone wrong (points swapped, a wrong source), and the channel is left uncorrected.
    assert_eq!(POINT_TOLERANCE, 1638);
    assert!(ShookCal::plausible(830, 26180));
    assert!(ShookCal::plausible(819 - 1638, 26214 + 1638));
    assert!(ShookCal::plausible(819 + 1638, 26214 - 1638));
    assert!(!ShookCal::plausible(819 - 1639, 26214));
    assert!(!ShookCal::plausible(819 + 1639, 26214));
    assert!(!ShookCal::plausible(819, 26214 - 1639));
    assert!(!ShookCal::plausible(819, 26214 + 1639));
    assert!(!ShookCal::plausible(26180, 830)); // swapped
    assert!(!ShookCal::plausible(830, 830));
    assert!(!ShookCal::plausible(i16::MIN, i16::MAX));
    assert_eq!(ShookCal::from_points(26180, 830), ShookCal::IDENTITY);
    assert_eq!(ShookCal::from_points(830, 830), ShookCal::IDENTITY);
    assert_eq!(ShookCal::from_points(0, 0), ShookCal::IDENTITY);
}
