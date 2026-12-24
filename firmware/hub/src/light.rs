//! The ambient sensor's turns at the bus: configure it, then read it once a conversion period.
//!
//! **A result of all zeros is not a reading.** Registers 0h and 1h are zero after a reset and hold zero
//! until the first conversion ends (SBOS993A §8.6.1.1, §8.6.1.2: "reset = 0h"; the counter "starts at 0 on
//! power-up", §8.3.3.1), and zero's CRC is zero, so it reads as a good 0 lux. In real darkness the counter
//! moves with each conversion, so only one result in 16 is all zeros; that one is passed over and the one before
//! it, 0 lux as well, stands (`Ambient` holds a reading for three periods). A sensor that has lost its
//! power and come back, asleep and zeroed, therefore goes stale instead of dark.
//!
//! After [`QUIET_TURNS`] turns with no new conversion the sensor is configured again, which wakes such a one.

use crate::bus::{Bus, BusError, Lines};
use crate::house::opt4001;
use xmultitap_core::ambient::{DEFAULT_CONVERSION_FIELD, SensorError};

/// Turns with no new conversion before the sensor is configured again [call].
pub const QUIET_TURNS: u8 = 4;

/// A reading (exponent, mantissa), or why there is none.
pub type Reading = Result<(u8, u32), SensorError>;

/// The sensor as core 1 knows it.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Light {
    configured: bool,
    /// The last result's conversion counter.
    counter: Option<u8>,
    quiet: u8,
}

impl Light {
    pub const fn new() -> Self {
        Light { configured: false, counter: None, quiet: 0 }
    }

    /// One turn, once a conversion period: at most one transfer. `supply_fault` is the ambient cable's
    /// switch limiting. `None` when there is nothing new.
    pub fn turn(&mut self, supply_fault: bool, bus: &mut Bus, l: &mut impl Lines) -> Option<Reading> {
        if supply_fault {
            self.configured = false;
            return Some(Err(SensorError::Fault));
        }
        if !self.configured {
            let [hi, lo] = opt4001::config(DEFAULT_CONVERSION_FIELD).to_be_bytes();
            return match bus.write(l, opt4001::ADDR, &[opt4001::CONFIG, hi, lo]) {
                Ok(()) => {
                    self.configured = true;
                    self.quiet = 0;
                    None
                }
                Err(e) => Some(Err(sensor_error(e))),
            };
        }
        let mut b = [0u8; 4];
        if let Err(e) = bus.write_read(l, opt4001::ADDR, &[opt4001::RESULT], &mut b) {
            self.configured = false;
            return Some(Err(sensor_error(e)));
        }
        match opt4001::decode(u16::from_be_bytes([b[0], b[1]]), u16::from_be_bytes([b[2], b[3]])) {
            Err(e) => Some(Err(e)),
            // All zeros, or the counter where it was: no new conversion. A sensor stuck so goes stale
            // on its own (`xmultitap_core::ambient`).
            Ok((_, _, c)) if b == [0; 4] || self.counter == Some(c) => {
                self.quiet += 1;
                self.configured = self.quiet < QUIET_TURNS;
                None
            }
            Ok((e, m, c)) => {
                self.counter = Some(c);
                self.quiet = 0;
                Some(Ok((e, m)))
            }
        }
    }
}

/// Channel 7's reason for a failed transfer: 1 when nothing answers, else 2 (§11).
fn sensor_error(e: BusError) -> SensorError {
    match e {
        BusError::NoAck => SensorError::NoAck,
        BusError::Refused | BusError::Stuck => SensorError::Fault,
    }
}
