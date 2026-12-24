//! The ambient light channel (§5.5): the OPT4001's reading in lux, its scale on the link, and
//! when the channel is not measured.
//!
//! The sensor is TI's OPT4001 in its SOT-5X3 package. From its data sheet, SBOS993A (December 2021,
//! revised December 2022), read 2026-12-19, §8.4.5 "Light Measurement in Lux", p. 19:
//!
//! > ADC_CODES = (MANTISSA<<E) (3)
//! > ...
//! > lux = ADC_CODES x 312.5E-6 for the PicoStar™ variant (5)
//! > lux = ADC_CODES x 437.5E-6 for the SOT-5X3 variant (6)
//!
//! where the MANTISSA is 20 bits and the EXPONENT 4 bits, "directly read from the register"
//! (same page). The conversion times are its Table 8-4, "Conversion Time Selection" (§8.4.4, p. 18),
//! typical values.
//!
//! On the link (§5.5 [call]): V = 0.5 V × (log10(lux) + 4), clamped to 0-5 V, so 0 V at 10⁻⁴ lux
//! or below, 0.5 V a decade; the code is round(V × 32768 / 5), at most 32767. Between readings the
//! hub holds the last value; a reading older than three conversion periods makes the channel "not
//! measured", stale.
//!
//! The float work is done once per reading ([`Ambient::on_reading`], on core 1, at most 1667
//! times a second); [`Ambient::sample`], which the frame path calls, is an integer compare.

use crate::sample::{Reason, Sample};

/// Lux per ADC count of the SOT-5X3 package (SBOS993A, equation 6, p. 19).
pub const LUX_PER_COUNT: f32 = 437.5e-6;

/// The OPT4001's typical conversion time for each value of its CONVERSION_TIME field, 0-11, in
/// ns (SBOS993A Table 8-4, p. 18).
pub const CONVERSION_TIME_NS: [u64; 12] = [
    600_000,
    1_000_000,
    1_800_000,
    3_400_000,
    6_500_000,
    12_700_000,
    25_000_000,
    50_000_000,
    100_000_000,
    200_000_000,
    400_000_000,
    800_000_000,
];

/// The conversion-time field the hub writes by default: 6.5 ms, for 100 readings a second (§5.5
/// [call]); its finest step is then 0.056 lux (SBOS993A Table 8-6, p. 20). Sent in sub-slot 16.
pub const DEFAULT_CONVERSION_FIELD: u8 = 4;

/// The conversion time a CONVERSION_TIME field gives, or `None` for a field the sensor does not
/// define (12-15).
pub fn conversion_time_ns(field: u8) -> Option<u64> {
    CONVERSION_TIME_NS.get(field as usize).copied()
}

/// Why a reading did not come.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SensorError {
    /// No acknowledge at the sensor's address: it is not there (unplugged, its cable cut). The
    /// channel is "not measured", absent.
    NoAck,
    /// It answered, but the reading is not one to trust: a bus error, a result whose CRC fails,
    /// a counter that has not moved. The channel is "not measured", fault.
    Fault,
}

/// The light, in lux, of a result's exponent and 20-bit mantissa (SBOS993A equations 3 and 6).
pub fn lux(exponent: u8, mantissa: u32) -> f32 {
    // MANTISSA << E is exact in an f32 for a 20-bit mantissa: ldexp only moves the exponent.
    libm::ldexpf(mantissa as f32, exponent as i32) * LUX_PER_COUNT
}

/// The code ambient light of `lux` is sent as (§5.5).
pub fn ambient_code(lux: f32) -> i16 {
    let volts = 0.5 * (libm::log10f(lux) + 4.0);
    // Below 0 V (under 10⁻⁴ lux, no light, a negative or NaN input) is 0 V; above 5 V is 5 V.
    let volts = if volts > 0.0 { volts.min(5.0) } else { 0.0 };
    let code = libm::roundf(volts * (32768.0 / 5.0)) as i32;
    code.min(i16::MAX as i32) as i16 // 5 V would be 32768, which is not a code
}

/// What the channel last heard from the sensor.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Last {
    /// Nothing yet, since power-up.
    Never,
    /// A good reading at `at_ns`, sent as `code`.
    Reading { at_ns: u64, code: i16 },
    /// The last attempt failed.
    Failed(Reason),
}

/// The ambient channel: the last reading, held for three conversion periods.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ambient {
    /// How long a reading stands for now: three conversion periods.
    hold_ns: u64,
    last: Last,
    /// The last good reading's exponent and mantissa, for the slow word's sub-slots 14-15.
    raw: Option<(u8, u32)>,
}

impl Ambient {
    /// A channel whose sensor converts every `conversion_ns` (see [`conversion_time_ns`]), not yet
    /// read.
    pub const fn new(conversion_ns: u64) -> Self {
        Ambient { hold_ns: conversion_ns.saturating_mul(3), last: Last::Never, raw: None }
    }

    /// A reading, or its failure, at `now_ns`.
    pub fn on_reading(&mut self, now_ns: u64, r: Result<(u8, u32), SensorError>) {
        self.last = match r {
            Ok((exponent, mantissa)) => {
                self.raw = Some((exponent, mantissa));
                Last::Reading { at_ns: now_ns, code: ambient_code(lux(exponent, mantissa)) }
            }
            Err(SensorError::NoAck) => Last::Failed(Reason::Absent),
            Err(SensorError::Fault) => Last::Failed(Reason::Fault),
        };
    }

    /// The channel's sample at `now_ns`: the last reading's code while it is at most three
    /// conversion periods old, else "not measured" with the reason.
    pub fn sample(&self, now_ns: u64) -> Sample {
        match self.last {
            Last::Never => Sample::NotMeasured(Reason::Absent),
            Last::Failed(r) => Sample::NotMeasured(r),
            Last::Reading { at_ns, code } => {
                if now_ns.saturating_sub(at_ns) > self.hold_ns {
                    Sample::NotMeasured(Reason::Stale)
                } else {
                    Sample::Value(code)
                }
            }
        }
    }

    /// The last good reading's exponent and mantissa, as the slow word sends them (sub-slots
    /// 14-15), or `None` before the first.
    pub fn raw(&self) -> Option<(u8, u32)> {
        self.raw
    }
}
