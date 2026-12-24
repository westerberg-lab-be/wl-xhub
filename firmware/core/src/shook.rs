//! The Shook channel's calibration (§5.2 [call]): the hub corrects its own offset and gain per
//! unit, from two points measured on that unit, so the sent code matches the voltage at the BNC.
//!
//! A calibrated source at the BNC gives a raw ADC code at 0.125 V and at 4.000 V. Those raw codes
//! map to the codes the two voltages are sent as, round(V × 32768 / 5) = 819 and 26214, and every
//! other raw code follows the straight line through the two points, rounded to the nearest code
//! and held to the i16 range. The raw points are what the unit block stores (`unit`); the line is
//! worked out from them once, so [`ShookCal::apply`], which runs every frame, is one multiply, one
//! shift and two compares, with no division and no float.
//!
//! A raw code at either ADC rail stays at that rail: it means "at or past full scale" (Call 7
//! flags it as a clip), which no calibration can correct, and moved inward it would leave as an
//! ordinary value with no flag.

/// The code 0.125 V is sent as: round(0.125 × 32768 / 5) = round(819.2).
pub const CODE_0V125: i16 = 819;
/// The code 4.000 V is sent as: round(4.000 × 32768 / 5) = round(26214.4).
pub const CODE_4V000: i16 = 26214;

/// How far each raw point may be from its code, ±0.25 V (round(0.25 × 32768 / 5)), before the
/// calibration counts as gone wrong (points swapped, the wrong source or level). The builder's
/// call: far wider than any offset or gain error of the buffer and the ADC, far narrower than a
/// mistake.
pub const POINT_TOLERANCE: i16 = 1638;

/// Fraction bits of the fixed-point gain.
const SHIFT: u32 = 32;

/// One unit's Shook calibration: the line through (raw at 0.125 V, 819) and (raw at 4.000 V,
/// 26214).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ShookCal {
    raw_0v125: i16,
    raw_4v000: i16,
    /// (26214 − 819) / (raw_4v000 − raw_0v125), times 2^SHIFT.
    gain: i64,
}

impl ShookCal {
    /// No correction: the raw points equal the codes, so every raw code passes as it is. The
    /// calibration of a unit not yet calibrated, or of one whose unit block is absent or corrupt
    /// (Call 9).
    pub const IDENTITY: ShookCal = ShookCal { raw_0v125: CODE_0V125, raw_4v000: CODE_4V000, gain: 1 << SHIFT };

    /// The calibration from the raw codes read at 0.125 V and at 4.000 V. Points that are not
    /// [`plausible`](Self::plausible) give [`IDENTITY`](Self::IDENTITY): the channel is sent
    /// uncorrected rather than scaled by a mistake. (`unit` refuses such a block outright, so a
    /// unit in the field never gets this far with them.)
    pub const fn from_points(raw_at_0v125: i16, raw_at_4v000: i16) -> ShookCal {
        if !Self::plausible(raw_at_0v125, raw_at_4v000) {
            return Self::IDENTITY;
        }
        let span = (CODE_4V000 - CODE_0V125) as i64;
        let raw_span = raw_at_4v000 as i64 - raw_at_0v125 as i64; // > 0, as plausible
        // Rounded to the nearest: off by at most 2^-33 a code per raw code, 2^-17 over the range.
        let gain = ((span << SHIFT) + raw_span / 2) / raw_span;
        ShookCal { raw_0v125: raw_at_0v125, raw_4v000: raw_at_4v000, gain }
    }

    /// Whether two raw points make a calibration: each within ±[`POINT_TOLERANCE`] of its code
    /// (which also puts the 4.000 V point well above the 0.125 V one).
    pub const fn plausible(raw_at_0v125: i16, raw_at_4v000: i16) -> bool {
        let tol = POINT_TOLERANCE as i32;
        (raw_at_0v125 as i32 - CODE_0V125 as i32).abs() <= tol
            && (raw_at_4v000 as i32 - CODE_4V000 as i32).abs() <= tol
    }

    /// The raw codes at 0.125 V and 4.000 V this calibration was made from.
    pub const fn points(&self) -> (i16, i16) {
        (self.raw_0v125, self.raw_4v000)
    }

    /// The code a raw Shook code is sent as. Hot path: fixed work, no division.
    pub fn apply(&self, raw: i16) -> i16 {
        if raw == i16::MAX || raw == i16::MIN {
            return raw;
        }
        // 819 + (raw − r0) × gain, rounded half up. |raw − r0| < 2^17 and, for plausible points,
        // gain < 1.15 × 2^32, so the product stays below 2^50, far inside an i64.
        let d = (raw as i64 - self.raw_0v125 as i64) * self.gain;
        let code = CODE_0V125 as i64 + ((d + (1 << (SHIFT - 1))) >> SHIFT);
        code.clamp(i16::MIN as i64, i16::MAX as i64) as i16
    }
}
