//! The battery logic (design §9; the plan's Calls 6 and 10): each bay's voltage, its charge from a
//! measured table or `0xFF` before one exists, "low" near 15 % and "critical" near 5 % per bay,
//! cleared only 2 points (50 mV on the provisional table) past where they set, and absent below
//! 2.0 V. The report fills slow-word sub-slots 6-9.

use xmultitap_core::battery::{
    Battery, BatteryReport, ChargeTable, CRITICAL, LOW, PRESENT, PROVISIONAL, SUPPLYING, UNKNOWN,
    USB, bay_bit,
};

/// A measured table for the tests: 6.0 V empty, 7.0 V half, 8.0 V full.
static FIXTURE: ChargeTable = ChargeTable {
    points: &[(6000, 0), (7000, 50), (8000, 100)],
    provisional: false,
};

/// The voltage at which the fixture reads `pct_x10` tenths of a percent (6000 mV + 2 mV per 0.1 %).
fn fixture_mv(pct_x10: u16) -> u16 {
    6000 + 2 * pct_x10
}

fn one_bay(b: &mut Battery, mv: Option<u16>) -> BatteryReport {
    b.update([mv, None], [true, false], false)
}

fn has(r: &BatteryReport, bay: usize, flag: u16) -> bool {
    r.bits & bay_bit(bay, flag) != 0
}

/// A small deterministic generator (xorshift32), so the noise tests replay exactly.
struct Noise(u32);
impl Noise {
    fn next(&mut self) -> u32 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 17;
        x ^= x << 5;
        self.0 = x;
        x
    }
    /// Uniform in `-half..=half`.
    fn pm(&mut self, half: u32) -> i32 {
        (self.next() % (2 * half + 1)) as i32 - half as i32
    }
}

#[test]
fn test_bits_follow_sub_slot_8() {
    // Call 6: bits 0-3 bay A present, supplying, low, critical; 4-7 bay B the same; 8 USB.
    assert_eq!((PRESENT, SUPPLYING, LOW, CRITICAL, USB), (0x1, 0x2, 0x4, 0x8, 0x100));
    assert_eq!(bay_bit(0, CRITICAL), 0x08);
    assert_eq!(bay_bit(1, PRESENT), 0x10);
    assert_eq!(bay_bit(1, CRITICAL), 0x80);
    assert_eq!(UNKNOWN, 0xFF);

    let mut b = Battery::new(&FIXTURE);
    // A at 3 % (low and critical) supplying, B at 75 % idle, USB present.
    let r = b.update([Some(fixture_mv(30)), Some(7500)], [true, false], true);
    assert_eq!(r.bits, 0x1 | 0x2 | 0x4 | 0x8 | 0x10 | 0x100);
    assert_eq!(r.bay_mv, [6060, 7500]);
    assert_eq!(r.charge_pct, [3, 75]);
    // Nothing above bit 8 is ever set.
    let r = b.update([Some(6000), Some(6000)], [true, true], true);
    assert_eq!(r.bits, 0x1FF);
}

#[test]
fn test_absent_below_2v() {
    for t in [&FIXTURE, &PROVISIONAL] {
        let mut b = Battery::new(t);
        let r = b.update([Some(1900), Some(6000)], [true, true], false);
        assert_eq!(r.bay_mv, [0, 6000], "1.9 V reads 0 mV");
        assert_eq!(r.charge_pct[0], 0xFF, "an absent bay's charge is unknown");
        assert!(!has(&r, 0, PRESENT));
        assert!(has(&r, 1, PRESENT), "6.0 V reads present");
        // An absent bay reports nothing else either, whatever its supplying line says.
        assert_eq!(r.bits & 0x0F, 0);

        // The edge: 1999 mV is below 2.0 V, 2000 mV is not; no reading at all is absent.
        let r = b.update([Some(1999), Some(2000)], [false, false], false);
        assert_eq!(r.bay_mv, [0, 2000]);
        assert!(!has(&r, 0, PRESENT) && has(&r, 1, PRESENT));
        let r = b.update([None, Some(0)], [false, false], false);
        assert_eq!((r.bay_mv, r.charge_pct, r.bits), ([0, 0], [0xFF, 0xFF], 0));
    }
}

#[test]
fn test_provisional_table_reports_unknown_charge() {
    assert!(PROVISIONAL.provisional);
    assert!(PROVISIONAL.is_valid());
    let mut b = Battery::new(&PROVISIONAL);
    for mv in 0..=u16::MAX {
        let r = b.update([Some(mv), Some(u16::MAX - mv)], [true, false], false);
        assert_eq!(r.charge_pct, [0xFF, 0xFF], "{mv} mV");
    }
}

#[test]
fn test_measured_table_interpolates() {
    let mut b = Battery::new(&FIXTURE);
    let pct = |b: &mut Battery, mv: u16| one_bay(b, Some(mv)).charge_pct[0];
    assert_eq!(pct(&mut b, 6500), 25);
    assert_eq!(pct(&mut b, 7500), 75, "the second segment");
    assert_eq!(pct(&mut b, 7000), 50, "on a point");
    assert_eq!(pct(&mut b, 6000), 0);
    assert_eq!(pct(&mut b, 8000), 100);
    assert_eq!(pct(&mut b, 5000), 0, "below the table: its first point");
    assert_eq!(pct(&mut b, 2000), 0);
    assert_eq!(pct(&mut b, 9000), 100, "above the table: its last point");
    assert_eq!(pct(&mut b, 6009), 0, "0.45 % rounds down");
    assert_eq!(pct(&mut b, 6010), 1, "0.5 % rounds up");
    assert_eq!(pct(&mut b, 7989), 99);
    assert_eq!(pct(&mut b, 7990), 100);

    // Outside a table whose ends are not 0 and 100: the end points' charges.
    static ENDS: ChargeTable = ChargeTable { points: &[(6500, 10), (8000, 90)], provisional: false };
    let mut b = Battery::new(&ENDS);
    assert_eq!(pct(&mut b, 6000), 10);
    assert_eq!(pct(&mut b, 9000), 90);
    assert_eq!(pct(&mut b, 7250), 50);
}

#[test]
fn test_low_and_critical_per_bay() {
    let mut b = Battery::new(&FIXTURE);
    // Bay A at 15 %: low, not critical; bay B full: nothing.
    let r = b.update([Some(fixture_mv(150)), Some(8000)], [true, false], false);
    assert!(has(&r, 0, LOW) && !has(&r, 0, CRITICAL));
    assert!(!has(&r, 1, LOW) && !has(&r, 1, CRITICAL));
    // Just above 15 % on a fresh hub: not low.
    let mut b = Battery::new(&FIXTURE);
    let r = b.update([Some(fixture_mv(151)), Some(8000)], [true, false], false);
    assert!(!has(&r, 0, LOW));

    // Bay B at 5 %: low and critical; bay A full: nothing.
    let mut b = Battery::new(&FIXTURE);
    let r = b.update([Some(8000), Some(fixture_mv(50))], [false, true], false);
    assert!(has(&r, 1, LOW) && has(&r, 1, CRITICAL));
    assert!(!has(&r, 0, LOW) && !has(&r, 0, CRITICAL));
    let mut b = Battery::new(&FIXTURE);
    let r = b.update([Some(8000), Some(fixture_mv(51))], [false, true], false);
    assert!(has(&r, 1, LOW) && !has(&r, 1, CRITICAL));

    // The provisional table sets the same flags at its two voltages.
    let (crit, low) = (PROVISIONAL.points[0].0, PROVISIONAL.points[1].0);
    for (mv, want_low, want_crit) in
        [(low + 1, false, false), (low, true, false), (crit + 1, true, false), (crit, true, true)]
    {
        let mut b = Battery::new(&PROVISIONAL);
        let r = b.update([Some(8000), Some(mv)], [true, false], false);
        assert_eq!((has(&r, 1, LOW), has(&r, 1, CRITICAL)), (want_low, want_crit), "{mv} mV");
        assert!(!has(&r, 0, LOW) && !has(&r, 0, CRITICAL));
    }
}

#[test]
fn test_flags_clear_two_points_past() {
    // Measured: low sets at 15.0 %, clears only at 17.0 %; critical sets at 5.0 %, clears at 7.0 %.
    let mut b = Battery::new(&FIXTURE);
    let step = |b: &mut Battery, x10: u16| {
        let r = one_bay(b, Some(fixture_mv(x10)));
        (has(&r, 0, LOW), has(&r, 0, CRITICAL))
    };
    assert_eq!(step(&mut b, 50), (true, true));
    assert_eq!(step(&mut b, 69), (true, true), "6.9 %: still critical");
    assert_eq!(step(&mut b, 70), (true, false), "7.0 %: critical clears");
    assert_eq!(step(&mut b, 51), (true, false), "5.1 %: not critical again");
    assert_eq!(step(&mut b, 169), (true, false), "16.9 %: still low");
    assert_eq!(step(&mut b, 170), (false, false), "17.0 %: low clears");
    assert_eq!(step(&mut b, 151), (false, false), "15.1 %: not low again");
    assert_eq!(step(&mut b, 150), (true, false));

    // Provisional: each clears only 50 mV above its voltage.
    let (crit, low) = (PROVISIONAL.points[0].0, PROVISIONAL.points[1].0);
    let mut b = Battery::new(&PROVISIONAL);
    let step = |b: &mut Battery, mv: u16| {
        let r = one_bay(b, Some(mv));
        (has(&r, 0, LOW), has(&r, 0, CRITICAL))
    };
    assert_eq!(step(&mut b, crit), (true, true));
    assert_eq!(step(&mut b, crit + 49), (true, true));
    assert_eq!(step(&mut b, crit + 50), (true, false));
    assert_eq!(step(&mut b, crit + 1), (true, false));
    assert_eq!(step(&mut b, low + 49), (true, false));
    assert_eq!(step(&mut b, low + 50), (false, false));
    assert_eq!(step(&mut b, low + 1), (false, false));
    assert_eq!(step(&mut b, low), (true, false));
}

#[test]
fn test_a_pack_at_a_threshold_does_not_flap() {
    // Counts the changes of `flag` over 10,000 updates of a bay at `centre` ± `half` mV.
    fn changes(t: &'static ChargeTable, centre: u16, half: u32, flag: u16, seed: u32) -> u32 {
        let mut b = Battery::new(t);
        let mut noise = Noise(seed);
        let (mut last, mut n) = (None, 0);
        let (mut below, mut above) = (false, false);
        for _ in 0..10_000 {
            let d = noise.pm(half);
            (below, above) = (below || d < 0, above || d > 0);
            let on = has(&one_bay(&mut b, Some((centre as i32 + d) as u16)), 0, flag);
            if last.is_some_and(|l| l != on) {
                n += 1;
            }
            last = Some(on);
        }
        // The noise really straddles the threshold, so a flag without hysteresis would flap.
        assert!(below && above);
        n
    }
    for seed in [1, 0x2545_F491, 0xDEAD_BEEF] {
        // Measured: 15.0 % ± 0.5 % is 6300 ± 10 mV on the fixture; 5.0 % ± 0.5 % is 6100 ± 10 mV.
        assert!(changes(&FIXTURE, fixture_mv(150), 10, LOW, seed) <= 1);
        assert!(changes(&FIXTURE, fixture_mv(50), 10, CRITICAL, seed) <= 1);
        // Provisional: ± 20 mV around each of its voltages.
        let (crit, low) = (PROVISIONAL.points[0].0, PROVISIONAL.points[1].0);
        assert!(changes(&PROVISIONAL, low, 20, LOW, seed) <= 1);
        assert!(changes(&PROVISIONAL, crit, 20, CRITICAL, seed) <= 1);
    }

    // And the flag does change once when the noise is centred inside the band: it sets.
    let mut b = Battery::new(&FIXTURE);
    let mut noise = Noise(7);
    let mut ever = false;
    for _ in 0..10_000 {
        let mv = (fixture_mv(150) as i32 + noise.pm(10)) as u16;
        ever |= has(&one_bay(&mut b, Some(mv)), 0, LOW);
    }
    assert!(ever, "a pack at 15 % does read low");
}

#[test]
fn test_pull_and_reseat() {
    let mut b = Battery::new(&FIXTURE);
    // A at 12.5 % (low), B at 80 % supplying.
    let r = b.update([Some(fixture_mv(125)), Some(7600)], [false, true], false);
    assert!(has(&r, 0, PRESENT) && has(&r, 0, LOW));
    assert_eq!(r.bits & 0xF0, 0x30, "B present and supplying, no flag");

    // A pulled while B supplies: A absent and reporting nothing, B unflagged.
    for mv in [None, Some(0), Some(1500)] {
        let r = b.update([mv, Some(7600)], [false, true], false);
        assert_eq!(r.bay_mv, [0, 7600]);
        assert_eq!(r.charge_pct, [0xFF, 80]);
        assert_eq!(r.bits, 0x30);
    }

    // Reseated with a pack at 16 %, inside the old flag's clearing band: the new pack's flags
    // come from its own voltage, not from the pack that was pulled.
    let r = b.update([Some(fixture_mv(160)), Some(7600)], [false, true], false);
    assert!(has(&r, 0, PRESENT));
    assert_eq!(r.bay_mv[0], fixture_mv(160));
    assert_eq!(r.charge_pct[0], 16);
    assert!(!has(&r, 0, LOW) && !has(&r, 0, CRITICAL));
    assert_eq!(r.bits & 0xF0, 0x30);

    // Reseated with a pack at 4 %: low and critical at once, still only on A.
    b.update([None, Some(7600)], [false, true], false);
    let r = b.update([Some(fixture_mv(40)), Some(7600)], [false, true], false);
    assert_eq!(r.bits, 0x1 | 0x4 | 0x8 | 0x30);
}

#[test]
fn test_tables_are_judged() {
    assert!(FIXTURE.is_valid());
    let bad: [&ChargeTable; 8] = [
        &ChargeTable { points: &[(6000, 0)], provisional: false },
        &ChargeTable { points: &[(6000, 0), (6000, 50)], provisional: false },
        &ChargeTable { points: &[(7000, 0), (6000, 50)], provisional: false },
        &ChargeTable { points: &[(6000, 50), (7000, 40)], provisional: false },
        &ChargeTable { points: &[(6000, 0), (7000, 101)], provisional: false },
        // A provisional table is the 5 % and the 15 % voltages, in that order, nothing else.
        &ChargeTable { points: &[(6600, 5), (7000, 15), (7400, 50)], provisional: true },
        &ChargeTable { points: &[(7000, 5), (6600, 15)], provisional: true },
        // A warning voltage below 2.0 V could never be reached by a present pack.
        &ChargeTable { points: &[(1999, 5), (7000, 15)], provisional: true },
    ];
    for t in bad {
        assert!(!t.is_valid(), "{:?}", t.points);
    }
    assert!(!ChargeTable { points: &[(6600, 5), (7000, 16)], provisional: true }.is_valid());
    assert!(ChargeTable { points: &[(6000, 0), (7000, 0), (8000, 100)], provisional: false }.is_valid());
}

#[test]
#[should_panic(expected = "charge table")]
fn test_a_bad_table_refuses_to_start() {
    static BAD: ChargeTable = ChargeTable { points: &[(7000, 0), (6000, 50)], provisional: false };
    let _ = Battery::new(&BAD);
}
