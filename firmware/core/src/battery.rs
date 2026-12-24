//! The two NP-F bays: each pack's voltage, its charge, and the "low" and "critical" warnings
//! (design §9; the plan's Calls 6 and 10). The report fills slow-word sub-slots 6-9.
//!
//! - **Absent:** a bay with no reading, or one below 2.0 V, is absent: 0 mV, charge `0xFF`, and none
//!   of its bits set, whatever its supplying line says (§9: "a pack the hub cannot read is reported
//!   absent").
//! - **Charge:** interpolated in a [`ChargeTable`] measured by bench discharge at the hub's load
//!   (test P2, the plan's Task 21). Until that table is committed the hub runs on [`PROVISIONAL`],
//!   and every charge reads `0xFF`, unknown (Call 10).
//! - **Warnings, per bay:** "low" sets at 15 % and "critical" at 5 % (§9's "near 15 %" and "near
//!   5 %"); each clears only 2 percentage points past where it set, at 17 % and 7 %, so a pack whose
//!   reading wanders across a threshold does not flap. On the provisional table they set at its two
//!   voltages and clear 50 mV above them (Call 10).
//! - **A pulled pack forgets its flags:** the pack seated next is judged on its own voltage alone.
//!
//! No allocation and bounded work: one pass over the table per bay per update. Core 1 calls
//! [`Battery::update`] with its housekeeping readings (Task 8's `Housekeeping`).

/// Below this a bay reads absent (Call 10: "absent below 2.0 V").
pub const ABSENT_BELOW_MV: u16 = 2000;
/// A charge that is not known: the bay is absent, or no measured table is committed yet.
pub const UNKNOWN: u8 = 0xFF;

/// Sub-slot 8, per bay (Call 6): bay A in bits 0-3, bay B the same in bits 4-7; see [`bay_bit`].
pub const PRESENT: u16 = 1 << 0;
/// The ideal-diode OR is taking the load from this bay.
pub const SUPPLYING: u16 = 1 << 1;
/// The pack is at or below 15 % (or the provisional "low" voltage), until it clears.
pub const LOW: u16 = 1 << 2;
/// The pack is at or below 5 % (or the provisional "critical" voltage), until it clears.
pub const CRITICAL: u16 = 1 << 3;
/// Sub-slot 8, bit 8: USB power is present (Call 6).
pub const USB: u16 = 1 << 8;

/// `flag` ([`PRESENT`], [`SUPPLYING`], [`LOW`] or [`CRITICAL`]) for bay `bay` (0 = A, 1 = B).
pub const fn bay_bit(bay: usize, flag: u16) -> u16 {
    flag << (4 * bay)
}

/// "Low" sets at this charge, % (§9).
pub const LOW_PCT: u8 = 15;
/// "Critical" sets at this charge, % (§9).
pub const CRITICAL_PCT: u8 = 5;
/// A flag clears this far past where it set: 2 percentage points, in 0.1 % (Call 10).
const CLEAR_PAST_X10: u16 = 20;
/// The same on the provisional table, which has no charge: 50 mV (Call 10).
const CLEAR_PAST_MV: u16 = 50;

/// A voltage-to-charge table for one pack type.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ChargeTable {
    /// `(mV, %)`: measured, at least two points, voltages strictly rising, charge never falling
    /// and at most 100; between points the charge is interpolated, outside them it is the end
    /// point's. Provisional: exactly `[(critical mV, 5), (low mV, 15)]`, critical below low.
    pub points: &'static [(u16, u8)],
    /// The table holds only the two warning voltages, not a measured discharge: charge reads
    /// [`UNKNOWN`].
    pub provisional: bool,
}

impl ChargeTable {
    /// Whether the table has the shape its kind requires (see [`ChargeTable::points`]).
    pub const fn is_valid(&self) -> bool {
        let p = self.points;
        if self.provisional {
            return p.len() == 2
                && p[0].1 == CRITICAL_PCT
                && p[1].1 == LOW_PCT
                && p[0].0 >= ABSENT_BELOW_MV
                && p[0].0 < p[1].0;
        }
        if p.len() < 2 {
            return false;
        }
        let mut i = 0;
        while i < p.len() {
            if p[i].1 > 100 {
                return false;
            }
            if i > 0 && (p[i].0 <= p[i - 1].0 || p[i].1 < p[i - 1].1) {
                return false;
            }
            i += 1;
        }
        true
    }
}

/// The warnings until test P2's measured table replaces this one (Call 10; the plan's Task 21):
/// "critical" at 6.60 V and "low" at 7.00 V per pack.
///
/// **UNVERIFIED.** These two voltages are the builder's placeholders, not read from any data
/// sheet. They assume an NP-F pack is two lithium-ion cells in series (7.2 V nominal, as sellers
/// list it) and put "low" at 3.50 V a cell and "critical" at 3.30 V a cell, the builder's guess at
/// where such cells sit late in a light-load discharge. Sony's own NP-F pages could not be read
/// (HTTP 403, 2026-12-19), so no maker's figure stands behind either voltage: the bench discharge at
/// the hub's own load (P2) is what replaces them.
pub const PROVISIONAL: ChargeTable = ChargeTable {
    points: &[(6600, CRITICAL_PCT), (7000, LOW_PCT)],
    provisional: true,
};
const _: () = assert!(PROVISIONAL.is_valid());

/// Sub-slots 6-9 (Call 6).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BatteryReport {
    /// Bay A, bay B voltage, mV; 0 = absent (sub-slots 6, 7).
    pub bay_mv: [u16; 2],
    /// Bay A, bay B charge, %; [`UNKNOWN`] when absent or before a measured table (sub-slot 9).
    pub charge_pct: [u8; 2],
    /// Sub-slot 8: [`PRESENT`], [`SUPPLYING`], [`LOW`], [`CRITICAL`] per bay via [`bay_bit`], and
    /// [`USB`].
    pub bits: u16,
}

/// The two bays' state between updates: which flags are set, for the hysteresis.
#[derive(Clone, Copy, Debug)]
pub struct Battery {
    table: &'static ChargeTable,
    low: [bool; 2],
    critical: [bool; 2],
}

impl Battery {
    /// A hub with both bays' flags clear, judging packs by `table`.
    ///
    /// # Panics
    /// If `table` is not valid ([`ChargeTable::is_valid`]): the hub refuses to start on a table
    /// it would misread, rather than report charges from it.
    pub const fn new(table: &'static ChargeTable) -> Self {
        assert!(table.is_valid(), "the charge table is not valid");
        Self {
            table,
            low: [false; 2],
            critical: [false; 2],
        }
    }

    /// One housekeeping reading: each bay's voltage (`None` when it could not be read), whether
    /// the ideal-diode OR takes the load from it, and whether USB power is present.
    pub fn update(&mut self, bay_mv: [Option<u16>; 2], supplying: [bool; 2], usb: bool) -> BatteryReport {
        let mut r = BatteryReport {
            bay_mv: [0; 2],
            charge_pct: [UNKNOWN; 2],
            bits: if usb { USB } else { 0 },
        };
        for bay in 0..2 {
            let mv = match bay_mv[bay] {
                Some(mv) if mv >= ABSENT_BELOW_MV => mv,
                _ => {
                    self.low[bay] = false;
                    self.critical[bay] = false;
                    continue;
                }
            };
            let t = self.table;
            // The level each flag is judged on, where it sets, and how far past it clears.
            let (level, low_at, critical_at, past) = if t.provisional {
                (mv, t.points[1].0, t.points[0].0, CLEAR_PAST_MV)
            } else {
                r.charge_pct[bay] = charge(t.points, mv, 1) as u8;
                let x10 = charge(t.points, mv, 10) as u16;
                (x10, LOW_PCT as u16 * 10, CRITICAL_PCT as u16 * 10, CLEAR_PAST_X10)
            };
            self.low[bay] = judge(self.low[bay], level, low_at, past);
            self.critical[bay] = judge(self.critical[bay], level, critical_at, past);

            r.bay_mv[bay] = mv;
            let mut bits = PRESENT;
            if supplying[bay] {
                bits |= SUPPLYING;
            }
            if self.low[bay] {
                bits |= LOW;
            }
            if self.critical[bay] {
                bits |= CRITICAL;
            }
            r.bits |= bay_bit(bay, bits);
        }
        r
    }
}

/// A flag that was `was`: it sets at `level <= at` and, once set, holds until `level >= at + past`.
fn judge(was: bool, level: u16, at: u16, past: u16) -> bool {
    if was { level < at.saturating_add(past) } else { level <= at }
}

/// The charge at `mv` in units of `1 / scale` %, rounded half up, from a measured table's points.
fn charge(points: &[(u16, u8)], mv: u16, scale: u32) -> u32 {
    let (v_first, p_first) = points[0];
    if mv <= v_first {
        return p_first as u32 * scale;
    }
    for w in points.windows(2) {
        let ((v0, p0), (v1, p1)) = (w[0], w[1]);
        if mv <= v1 {
            let num = (mv - v0) as u32 * (p1 - p0) as u32 * scale;
            let den = (v1 - v0) as u32;
            return p0 as u32 * scale + (num + den / 2) / den;
        }
    }
    points[points.len() - 1].1 as u32 * scale
}
