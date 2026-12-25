//! The booth's air, its door and the spare switch (design §5.5): the ambient board's converter codes
//! turned into what sub-slots 29-35 say, and when a value is not measured.
//!
//! A code is 2 mV (TLA2024 at its ±4.096 V range, SBAS846 Table 7). The parts, their bands and the
//! arithmetic behind them are in `docs/hardware/parts.md`, "The booth's switches and air", and
//! `tools/booth_inputs.py`; `tests/test_climate.py` holds the bands here to that script's.
//!
//! **What this cannot see** (§5.5): a poor contact in the air sensor's supply or ground wire shifts both
//! values without a sign, about 0.7 °C low or 1 °C high for 100 ohm (calculated); that lead's humidity and temperature wires joined read as
//! air; a wet, cut door lead can read as an open door at 2 to 4 kohm and as a closed one at about 350 to 610 ohm.
//!
//! Core 1 calls this, a few times a second; integers only, no loop but the four bands'.

use crate::sample::Reason;
use xmultitap_link::slow::{AIR_NOT_MEASURED, NEVER, Switch, switch};

/// 3.3 V in codes: the switches' pull-up supply, which the converter does not see.
const RAIL: i32 = 1_650;

/// The switches' states and their bands, in % of 3.3 V, the ends in (`tools/booth_inputs.py`).
pub const BANDS: [(u8, i32, i32); 4] =
    [(switch::SHORTED, 0, 16), (switch::CLOSED, 26, 38), (switch::OPEN, 67, 79), (switch::CUT, 88, 110)];

/// How far under 0 V a shorted wire may read, in codes: 1 % of 3.3 V [call], far past the converter's
/// offset of 1 code (SBAS846 p. 5, typical).
const BELOW_ZERO: i32 = 16;

/// Readings in a row with no two alike before a switch is "not known" [call].
pub const UNSETTLED: u8 = 4;

/// The air sensor's supply, in codes, both ends in: 3.00 to 3.40 V [call]. Sound parts give 3.13 to 3.36 V
/// (calculated: a 3.3 V regulator within 1.5 %, less 0.11 V across 220 ohm at the HDC3120's largest average
/// current, 480 µA (SNAS758A p. 7), and the converter's 0.05 % and 1 code).
pub const SUPPLY: [i16; 2] = [1_500, 1_700];

/// The humidity output's valid shares, in % of the supply, both ends in. The sensor puts 0 %RH at 10 % and 100 %RH at
/// 90 % (SNAS758A p. 17), so air never leaves 9 to 91. With the lead's supply wire cut the temperature can look like
/// a booth's; by TI's typical figures the humidity is then about 4.5 % (calculated), but nothing specifies it:
/// bring-up 5.15 cuts that wire.
pub const RH_SHARE: [i32; 2] = [9, 91];

/// With the plug out the humidity is pulled to ground, under the first, and the temperature to the supply, over the
/// second, in % of it [call]: 3 at the most and 94 (calculated, `docs/hardware/parts.md`).
const UNPLUGGED: [i32; 2] = [5, 85];

/// The booth temperatures that are air, 0.01 °C, both ends in: 0 to 50 °C [call]. As shares of the
/// supply, 0.306 to 0.534. With the ground wire of the sensor's lead cut the temperature reads 0.69 of it or more
/// (calculated), and with its own wire cut 0.94.
pub const PLAUSIBLE_CENTIC: [i32; 2] = [0, 5_000];

/// A switch's state for one code: one of [`switch`]'s, never "not measured".
pub fn switch_state(code: i16) -> u8 {
    let c = code as i32;
    let c = if (-BELOW_ZERO..0).contains(&c) { 0 } else { c };
    BANDS.iter().find(|b| c * 100 >= b.1 * RAIL && c * 100 <= b.2 * RAIL).map_or(switch::NOT_KNOWN, |b| b.0)
}

/// `n / d` rounded to the nearest, halves away from 0; `d` is above 0.
const fn nearest(n: i32, d: i32) -> i32 {
    (if n < 0 { n - d / 2 } else { n + d / 2 }) / d
}

/// Temperature (0.01 °C) and humidity (0.01 %RH) from the codes of the sensor's temperature output,
/// humidity output and supply, or why neither is measured:
/// °C = −66.875 + 218.75 t/v and %RH = −12.5 + 125 h/v (SNAS758A pp. 17, 18).
pub fn air([t, h, v]: [i16; 3]) -> Result<(i16, i16), Reason> {
    if !(SUPPLY[0]..=SUPPLY[1]).contains(&v) {
        return Err(Reason::Fault);
    }
    let (t, h, v) = (t as i32, h as i32, v as i32);
    if h * 100 < UNPLUGGED[0] * v && t * 100 > UNPLUGGED[1] * v {
        return Err(Reason::Absent);
    }
    if h * 100 < RH_SHARE[0] * v || h * 100 > RH_SHARE[1] * v {
        return Err(Reason::Fault);
    }
    let centic = nearest(43_750 * t - 13_375 * v, 2 * v);
    if !(PLAUSIBLE_CENTIC[0]..=PLAUSIBLE_CENTIC[1]).contains(&centic) {
        return Err(Reason::Implausible);
    }
    Ok((centic as i16, nearest(12_500 * h - 1_250 * v, v) as i16))
}

/// The next of a count of readings, mod 255: [`NEVER`] is only ever "none".
const fn count_on(count: u8) -> u8 {
    if count == NEVER { 1 } else { ((count as u16 + 1) % 255) as u8 }
}

/// Three periods, as the light sensor's reading (§5.5).
const HOLD: u64 = 3;

/// The door, or the spare switch.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SwitchInput {
    hold_ns: u64,
    /// The state two readings in a row agreed on, or why there is none.
    seen: Result<u8, Reason>,
    /// The last reading's state, 0 when the next must stand alone.
    last: u8,
    /// Readings since two last agreed.
    unsettled: u8,
    last_ns: u64,
    count: u8,
    openings: u8,
    /// Closed, and not yet seen open since.
    was_closed: bool,
}

impl SwitchInput {
    /// Read every `period_ns`, not yet read.
    pub const fn new(period_ns: u64) -> Self {
        SwitchInput {
            hold_ns: HOLD * period_ns,
            seen: Err(Reason::Absent),
            last: 0,
            unsettled: 0,
            last_ns: 0,
            count: NEVER,
            openings: 0,
            was_closed: false,
        }
    }

    /// A reading. A state stands once two readings in a row give it.
    pub fn on_code(&mut self, now_ns: u64, code: i16) {
        self.last_ns = now_ns;
        self.count = count_on(self.count);
        let state = switch_state(code);
        if state != self.last {
            self.last = state;
            self.unsettled += 1;
            if self.unsettled >= UNSETTLED {
                self.unsettled = UNSETTLED - 1;
                self.seen = Ok(switch::NOT_KNOWN);
            }
            return;
        }
        self.unsettled = 0;
        self.seen = Ok(state);
        if state == switch::CLOSED {
            self.was_closed = true;
        } else if state == switch::OPEN && self.was_closed {
            self.was_closed = false;
            self.openings = self.openings.wrapping_add(1);
        }
    }

    /// No reading, and why: not measured until two new ones agree.
    pub fn on_failure(&mut self, why: Reason) {
        self.seen = Err(why);
        self.last = 0;
        self.unsettled = 0;
    }

    /// What its sub-slots say at `now_ns`.
    pub fn read(&self, now_ns: u64) -> Switch {
        let stale = now_ns.saturating_sub(self.last_ns) > self.hold_ns;
        let (state, reason) = match self.seen {
            Err(why) => (switch::NOT_MEASURED, why.code()),
            Ok(_) if stale => (switch::NOT_MEASURED, Reason::Stale.code()),
            Ok(state) => (state, 0),
        };
        Switch { state, reason, openings: self.openings, count: self.count }
    }
}

/// The booth's temperature and humidity.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Air {
    hold_ns: u64,
    seen: Result<(i16, i16), Reason>,
    /// The last good reading's time; none while `count` is [`NEVER`].
    last_ns: u64,
    count: u8,
}

impl Air {
    /// Read every `period_ns`, not yet read.
    pub const fn new(period_ns: u64) -> Self {
        Air { hold_ns: HOLD * period_ns, seen: Err(Reason::Absent), last_ns: 0, count: NEVER }
    }

    /// A reading of the three codes [`air`] takes.
    pub fn on_codes(&mut self, now_ns: u64, codes: [i16; 3]) {
        self.seen = air(codes);
        if self.seen.is_ok() {
            self.last_ns = now_ns;
            self.count = count_on(self.count);
        }
    }

    /// No reading, and why.
    pub fn on_failure(&mut self, why: Reason) {
        self.seen = Err(why);
    }

    /// Temperature, humidity and the reason both share (0 when measured), at `now_ns`.
    pub fn read(&self, now_ns: u64) -> (i16, i16, u8) {
        let why = match self.seen {
            Ok((t, rh)) if now_ns.saturating_sub(self.last_ns) <= self.hold_ns => return (t, rh, 0),
            Ok(_) => Reason::Stale,
            Err(why) => why,
        };
        (AIR_NOT_MEASURED, AIR_NOT_MEASURED, why.code())
    }

    /// Good readings, mod 255; [`NEVER`] before the first.
    pub const fn count(&self) -> u8 {
        self.count
    }

    /// Whole seconds since the last good reading, stopping at 254; [`NEVER`] before the first.
    pub fn age_s(&self, now_ns: u64) -> u8 {
        if self.count == NEVER {
            return NEVER;
        }
        (now_ns.saturating_sub(self.last_ns) / 1_000_000_000).min(254) as u8
    }
}
