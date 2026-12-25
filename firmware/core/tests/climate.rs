//! The booth's air, door and spare switch (§5.5): the codes of the ambient board's two converters turned
//! into what sub-slots 29-35 say, and when a value is not measured.

use xmultitap_core::Reason;
use xmultitap_core::climate::{Air, SUPPLY, SwitchInput, air, switch_state};
use xmultitap_link::slow::{AIR_NOT_MEASURED, NEVER, switch::*};

const MS: u64 = 1_000_000;
const S: u64 = 1_000 * MS;

/// A supply of 3.24 V: 1620 codes of 2 mV.
const V: i16 = 1620;

#[test]
fn test_both_formulas_round_to_the_nearest_over_the_whole_range() {
    // SNAS758A §7: %RH = -12.5 + 125 h/v, degC = -66.875 + 218.75 t/v. In hundredths, times 2v:
    // the integer sent is never more than half a unit from the exact fraction.
    let mut tried = 0u32;
    for v in SUPPLY[0]..=SUPPLY[1] {
        for a in 0..=2047i64 {
            let v64 = v as i64;
            if a * 100 < 5 * v64 || a * 100 > 95 * v64 {
                continue;
            }
            // Humidity at every share, the temperature held at 25 degC or so.
            let (_, rh) = air([(v64 * 42 / 100) as i16, a as i16, v]).expect("in band");
            assert!((2 * (rh as i64 * v64 - (12_500 * a - 1_250 * v64))).abs() <= v64, "h {a} of {v}: {rh}");
            // The temperature, where the booth can be so.
            let twice = 43_750 * a - 13_375 * v64;
            match air([a as i16, (v64 / 2) as i16, v]) {
                Ok((t, _)) => {
                    assert!((2 * (t as i64 * 2 * v64 - twice)).abs() <= 2 * v64, "t {a} of {v}: {t}");
                    assert!((0..=5_000).contains(&t));
                    tried += 1;
                }
                Err(why) => {
                    assert_eq!(why, Reason::Implausible);
                    let exact = twice as f64 / (2 * v64) as f64;
                    assert!(!(0.0..=5_000.0).contains(&exact), "t {a} of {v}, {exact} refused");
                }
            }
        }
    }
    assert!(tried > 60_000, "{tried}");
}

#[test]
fn test_air_by_hand() {
    // 22.15 degC is a share of 0.40697, 44.8 %RH one of 0.4584.
    let (t, rh) = air([659, 743, V]).unwrap();
    assert_eq!((t, rh), (2211, 4483)); // -66.875 + 218.75 * 659/1620 = 22.1103; -12.5 + 125 * 743/1620 = 44.830
    // Not clamped: a dry sensor's error below 0, a wet one's above 100.
    assert_eq!(air([659, 160, V]).unwrap().1, -15);
    assert_eq!(air([659, 1470, V]).unwrap().1, 10_093);
}

#[test]
fn test_the_temperatures_range_is_0_to_50_and_its_ends_are_measured() {
    // At v = 1600 a share of 489.14 codes is 0 degC and 854.86 is 50 degC.
    assert_eq!(air([489, 800, 1600]), Err(Reason::Implausible)); // -0.02
    assert_eq!(air([490, 800, 1600]).unwrap().0, 12);
    assert_eq!(air([854, 800, 1600]).unwrap().0, 4_988);
    assert_eq!(air([855, 800, 1600]), Err(Reason::Implausible)); // 50.02
    // The ends themselves: some supply in the band gives a share that rounds to each.
    let all = || (SUPPLY[0]..=SUPPLY[1]).flat_map(|v| (400..=1000).filter_map(move |a| air([a, v / 2, v]).ok()));
    assert!(all().any(|(t, _)| t == 0) && all().any(|(t, _)| t == 5_000));
}

#[test]
fn test_a_cut_ground_wire_is_not_air() {
    // The lead's ground alone cut: both outputs float to about 0.6 to 0.8 of the supply (the hardware
    // review, calculated), inside both bands: 64 to 108 degC, 62 to 87 %RH.
    for t in (60..=80).map(|p| (V as i32 * p / 100) as i16) {
        for h in (60..=80).map(|p| (V as i32 * p / 100) as i16) {
            assert_eq!(air([t, h, V]), Err(Reason::Implausible), "{t} {h}");
        }
    }
    // Shares of 0.6, 0.8 and 0.95 are no booth's; past 0.95 it is a fault.
    let v = 1_600;
    for t in [960, 1_280, 1_520] {
        assert_eq!(air([t, t, v]), Err(Reason::Implausible), "{t}");
    }
    assert_eq!(air([1_521, 800, v]), Err(Reason::Fault));
    // THE LIMIT: a wire floating at 0.45 reads as air, 31.56 degC and 43.75 %RH.
    assert_eq!(air([720, 720, v]), Ok((3_156, 4_375)));
}

#[test]
fn test_shares_and_supply_out_of_band_are_a_fault_and_an_unplugged_sensor_absent() {
    assert_eq!(SUPPLY, [1_500, 1_700], "3.00 to 3.40 V");
    let ok = |v: i16| air([(v as i32 * 41 / 100) as i16, v / 2, v]);
    for v in [1_500, 1_700] {
        assert!(ok(v).is_ok(), "{v}");
    }
    for v in [i16::MIN, -1, 0, 1, 1_499, 1_701, 2_047] {
        assert_eq!(ok(v), Err(Reason::Fault), "supply {v}");
    }
    // 5 and 95 %, the ends in the band: 80 and 1520 of 1600.
    assert!(air([650, 80, 1600]).is_ok() && air([650, 1520, 1600]).is_ok());
    for (t, h) in [(650, 79), (650, 1521), (79, 800), (1521, 800), (1600, 1600), (0, 1600), (-1, 800)] {
        assert_eq!(air([t, h, 1600]), Err(Reason::Fault), "{t}, {h}");
    }
    // The plug out: both wires pulled to ground, the supply there.
    for x in [-1, 0, 10, 79] {
        assert_eq!(air([x, x, 1600]), Err(Reason::Absent), "{x}");
    }
    // The sensor's own 10 % before its first measurement is no booth's temperature.
    assert_eq!(air([160, 160, 1600]), Err(Reason::Implausible));
}

#[test]
fn test_switch_bands_and_their_ends() {
    // In codes of 2 mV of a 3.3 V supply, 1650: 0-16 %, 26-38, 67-79, 88-110, the ends in.
    let mut want = [NOT_KNOWN; 4096];
    let at = |code: i16| (code + 2048) as usize;
    for (state, from, to) in [(SHORTED, -16, 264), (CLOSED, 429, 627), (OPEN, 1106, 1303), (CUT, 1452, 1815)] {
        want[at(from)..=at(to)].fill(state);
    }
    for code in -2048..=2047 {
        assert_eq!(switch_state(code), want[at(code)], "{code}");
    }
    // The four readings the parts give (docs/hardware/parts.md).
    assert_eq!([0, 528, 1200, 1650].map(switch_state), [SHORTED, CLOSED, OPEN, CUT]);
}

const PERIOD: u64 = 50 * MS;

/// Feeds codes a period apart from `t`; the time of the last.
fn feed(s: &mut SwitchInput, t: u64, codes: &[i16]) -> u64 {
    let mut now = t;
    for (k, &c) in codes.iter().enumerate() {
        now = t + k as u64 * PERIOD;
        s.on_code(now, c);
    }
    now
}

#[test]
fn test_a_switch_is_absent_until_two_readings_agree() {
    let mut s = SwitchInput::new(PERIOD);
    let w = s.read(0);
    assert_eq!((w.state, w.reason, w.openings, w.count), (NOT_MEASURED, 1, 0, NEVER));
    s.on_code(0, 528);
    assert_eq!((s.read(0).state, s.read(0).reason, s.read(0).count), (NOT_MEASURED, 1, 1));
    s.on_code(PERIOD, 530);
    assert_eq!((s.read(PERIOD).state, s.read(PERIOD).reason, s.read(PERIOD).count), (CLOSED, 0, 2));
}

#[test]
fn test_one_odd_reading_changes_nothing_and_none_agreeing_is_not_known() {
    let mut s = SwitchInput::new(PERIOD);
    let t = feed(&mut s, 0, &[528, 528, 900, 528, 1200, 528]);
    assert_eq!((s.read(t).state, s.read(t).openings), (NOT_KNOWN, 0), "four without two that agree");
    let t = feed(&mut s, t + PERIOD, &[528]);
    assert_eq!(s.read(t).state, CLOSED);
    let t = feed(&mut s, t + PERIOD, &[900, 528, 528]);
    assert_eq!(s.read(t).state, CLOSED);
    let t = feed(&mut s, t + PERIOD, &[900, 528, 900]);
    assert_eq!(s.read(t).state, CLOSED, "three: not yet");
    let t = feed(&mut s, t + PERIOD, &[900]);
    assert_eq!(s.read(t).state, NOT_KNOWN, "two outside every band agree");
}

#[test]
fn test_an_opening_is_counted_once_however_it_came() {
    let mut s = SwitchInput::new(PERIOD);
    let t = feed(&mut s, 0, &[1200, 1200]);
    assert_eq!((s.read(t).state, s.read(t).openings), (OPEN, 0), "open when the hub started is no opening");
    let t = feed(&mut s, t, &[528, 528, 1200, 1200, 1200]);
    assert_eq!(s.read(t).openings, 1);
    // Closed, then through a contact that reads as nothing known, then open.
    let t = feed(&mut s, t, &[528, 528, 900, 900, 1200, 1200]);
    assert_eq!(s.read(t).openings, 2);
    // Closed, the board away for a while, then open.
    let t = feed(&mut s, t, &[528, 528]);
    s.on_failure(Reason::Absent);
    let t = feed(&mut s, t, &[1200, 1200]);
    assert_eq!(s.read(t).openings, 3);
    // The count wraps.
    let mut now = t;
    for _ in 0..253 {
        now = feed(&mut s, now, &[528, 528, 1200, 1200]);
    }
    assert_eq!(s.read(now).openings, 0);
}

#[test]
fn test_a_failure_is_not_measured_at_once_and_its_state_never_comes_back_by_itself() {
    for why in [Reason::Absent, Reason::Fault, Reason::BusStopped] {
        let mut s = SwitchInput::new(PERIOD);
        let t = feed(&mut s, 0, &[528, 528]);
        s.on_failure(why);
        let w = s.read(t);
        assert_eq!((w.state, w.reason, w.count), (NOT_MEASURED, why.code(), 2));
        s.on_code(t + PERIOD, 528);
        assert_eq!(s.read(t + PERIOD).reason, why.code(), "one good reading is not two");
        s.on_code(t + 2 * PERIOD, 528);
        assert_eq!(s.read(t + 2 * PERIOD).state, CLOSED);
    }
}

#[test]
fn test_a_switch_no_longer_read_goes_stale() {
    let mut s = SwitchInput::new(PERIOD);
    let t = feed(&mut s, 0, &[528, 528]);
    assert_eq!(s.read(t + 3 * PERIOD).state, CLOSED);
    let w = s.read(t + 3 * PERIOD + 1);
    assert_eq!((w.state, w.reason, w.count), (NOT_MEASURED, 3, 2));
}

#[test]
fn test_the_counts_never_say_none_again() {
    let (mut s, mut a) = (SwitchInput::new(PERIOD), Air::new(S));
    for k in 1..=600u64 {
        s.on_code(k, 528);
        a.on_codes(k, [659, 743, V]);
        assert_eq!((s.read(k).count, a.count()), ((k % 255) as u8, (k % 255) as u8));
    }
}

#[test]
fn test_air_holds_goes_stale_and_says_why_and_how_old() {
    let mut a = Air::new(S);
    let nm = AIR_NOT_MEASURED;
    assert_eq!((a.read(0), a.age_s(0), a.count()), ((nm, nm, 1), NEVER, NEVER));
    a.on_codes(10 * S, [659, 743, V]);
    assert_eq!((a.read(10 * S), a.age_s(10 * S), a.count()), ((2211, 4483, 0), 0, 1));
    assert_eq!((a.read(13 * S), a.age_s(13 * S - 1), a.age_s(13 * S)), ((2211, 4483, 0), 2, 3));
    assert_eq!(a.read(13 * S + 1), (nm, nm, 3), "stale");
    assert_eq!((a.age_s(264 * S), a.age_s(265 * S), a.age_s(9_000 * S)), (254, 254, 254));
    // A reading refused says so at once, and is not counted; the age is the good one's.
    a.on_codes(20 * S, [1100, 1100, V]);
    assert_eq!((a.read(20 * S), a.age_s(20 * S), a.count()), ((nm, nm, 8), 10, 1));
    a.on_failure(Reason::Fault);
    assert_eq!(a.read(20 * S), (nm, nm, 2));
    a.on_codes(21 * S, [659, 743, V]);
    assert_eq!((a.read(21 * S), a.age_s(21 * S), a.count()), ((2211, 4483, 0), 0, 2));
}
