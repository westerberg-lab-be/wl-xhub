//! The ambient channel (§5.5): the OPT4001's lux, the scale on the link, and when the channel is
//! not measured.

use xmultitap_core::ambient::{
    Ambient, CONVERSION_TIME_NS, DEFAULT_CONVERSION_FIELD, LUX_PER_COUNT, SensorError, ambient_code,
    conversion_time_ns, lux,
};
use xmultitap_core::{Reason, Sample};

const MS: u64 = 1_000_000;

#[test]
fn test_ambient_scale() {
    // V = 0.5 V × (log10(lux) + 4), clamped to 0-5 V; code = round(V × 32768 / 5), at most 32767.
    assert_eq!(ambient_code(1e-4), 0);
    assert_eq!(ambient_code(0.0), 0);
    assert_eq!(ambient_code(1.0), 13107); // 2 V: 13107.2
    // 4.534 V: 29714.6 rounds to 29715 (preflight F4a; the plan's 29714 was a floor).
    assert_eq!(ambient_code(117_000.0), 29715);
    assert_eq!(ambient_code(1e7), 32767); // 5.5 V, clamped to 5 V: 32768 is not a code
    // Below the floor, and what no reading gives, stay at 0 V.
    assert_eq!(ambient_code(1e-9), 0);
    assert_eq!(ambient_code(-1.0), 0);
    assert_eq!(ambient_code(f32::NAN), 0);
    assert_eq!(ambient_code(f32::INFINITY), 32767);
    // One decade is 0.5 V, 3276.8 codes.
    assert_eq!(ambient_code(10.0), 16384); // 2.5 V
    assert_eq!(ambient_code(1e-3), 3277); // 0.5 V: 3276.8
    // Monotonic from below the floor to above the top.
    let mut prev = ambient_code(1e-5);
    let mut x = 1e-5f64;
    while x <= 2e5 {
        let c = ambient_code(x as f32);
        assert!(c >= prev, "ambient_code({x}) = {c} < {prev}");
        assert!((0..=32767).contains(&c));
        prev = c;
        x *= 1.0001;
    }
    assert!(prev <= ambient_code(2e5) && ambient_code(2e5) - prev <= 1);
}

#[test]
fn test_lux_is_the_sot_5x3s_counts() {
    // SBOS993A §8.4.5, p. 19: ADC_CODES = MANTISSA << E; lux = ADC_CODES × 437.5E-6 (SOT-5X3).
    assert_eq!(LUX_PER_COUNT, 437.5e-6);
    assert_eq!(lux(0, 0), 0.0);
    assert_eq!(lux(0, 1), 437.5e-6);
    assert!((lux(4, 1) - 16.0 * 437.5e-6).abs() < 1e-9);
    assert!((lux(3, 1000) - 8000.0 * 437.5e-6).abs() < 1e-6);
    // The top of exponent 8's range, 117441 lux in SBOS993A's Table 8-3 (p. 18).
    let top = lux(8, 0xF_FFFF);
    assert!((top - 117_441.0).abs() < 1.0, "{top}");
    // The same light read in two ranges is the same lux.
    assert_eq!(lux(2, 4000), lux(0, 16000));
}

#[test]
fn test_conversion_times_are_table_8_4s() {
    // SBOS993A Table 8-4 (p. 18), typical conversion times by the CONVERSION_TIME field.
    let ms_tenths = [6, 10, 18, 34, 65, 127, 250, 500, 1000, 2000, 4000, 8000];
    for (field, t) in ms_tenths.iter().enumerate() {
        assert_eq!(CONVERSION_TIME_NS[field], t * MS / 10);
        assert_eq!(conversion_time_ns(field as u8), Some(t * MS / 10));
    }
    assert_eq!(conversion_time_ns(12), None);
    assert_eq!(conversion_time_ns(15), None);
    // §5.5's [call]: 6.5 ms by default, for 100 readings a second.
    assert_eq!(DEFAULT_CONVERSION_FIELD, 4);
    assert_eq!(conversion_time_ns(DEFAULT_CONVERSION_FIELD), Some(6_500_000));
}

#[test]
fn test_ambient_goes_stale() {
    let mut a = Ambient::new(6_500_000);
    // Never read: the sensor is absent.
    assert_eq!(a.sample(0), Sample::NotMeasured(Reason::Absent));
    assert_eq!(a.sample(1_000 * MS), Sample::NotMeasured(Reason::Absent));
    assert_eq!(a.raw(), None);

    // A reading at t = 100 ms is held for three conversion periods (19.5 ms), no longer.
    let t0 = 100 * MS;
    a.on_reading(t0, Ok((0, 2286))); // 2286 counts × 437.5 µlux = 1.000 lux
    let held = Sample::Value(ambient_code(lux(0, 2286)));
    assert_eq!(held, Sample::Value(13107));
    assert_eq!(a.raw(), Some((0, 2286)));
    assert_eq!(a.sample(t0), held);
    assert_eq!(a.sample(t0 + 19_400_000), held);
    assert_eq!(a.sample(t0 + 19_500_000), held); // exactly three periods: not yet older
    assert_eq!(a.sample(t0 + 19_500_001), Sample::NotMeasured(Reason::Stale));
    assert_eq!(a.sample(t0 + 19_600_000), Sample::NotMeasured(Reason::Stale));
    // A time before the reading (a clock read on the other core) is not old.
    assert_eq!(a.sample(t0 - 1), held);

    // A new reading is a value again, and is held from its own time.
    let t1 = t0 + 30 * MS;
    a.on_reading(t1, Ok((8, 0xF_FFFF)));
    assert_eq!(a.sample(t1 + 19_400_000), Sample::Value(ambient_code(lux(8, 0xF_FFFF))));
    assert_eq!(a.sample(t1 + 19_600_000), Sample::NotMeasured(Reason::Stale));

    // A sensor error is a fault, at once, though the last value is still young; the raw result
    // the slow word carries stays the last good one.
    a.on_reading(t1 + MS, Err(SensorError::Fault));
    assert_eq!(a.sample(t1 + MS), Sample::NotMeasured(Reason::Fault));
    assert_eq!(a.sample(t1 + 100 * MS), Sample::NotMeasured(Reason::Fault));
    assert_eq!(a.raw(), Some((8, 0xF_FFFF)));

    // No answer at its address (the cable out): absent.
    a.on_reading(t1 + 2 * MS, Err(SensorError::NoAck));
    assert_eq!(a.sample(t1 + 2 * MS), Sample::NotMeasured(Reason::Absent));

    // A good reading clears it.
    a.on_reading(t1 + 3 * MS, Ok((1, 500)));
    assert_eq!(a.sample(t1 + 3 * MS), Sample::Value(ambient_code(lux(1, 500))));
}

#[test]
fn test_staleness_follows_the_conversion_time() {
    // 800 ms conversions: stale after 2.4 s, not after 19.6 ms.
    let mut a = Ambient::new(800 * MS);
    a.on_reading(0, Ok((0, 1)));
    assert_eq!(a.sample(19_600_000), Sample::Value(ambient_code(lux(0, 1))));
    assert_eq!(a.sample(2_400 * MS), Sample::Value(ambient_code(lux(0, 1))));
    assert_eq!(a.sample(2_400 * MS + 1), Sample::NotMeasured(Reason::Stale));
    // A dark reading is a value (0 V), not "not measured".
    let mut d = Ambient::new(6_500_000);
    d.on_reading(0, Ok((0, 0)));
    assert_eq!(d.sample(0), Sample::Value(0));
}
