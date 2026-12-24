//! The photodiodes' thresholds, from core 0's setting to the MCP4728 and back: a threshold is in force
//! only when the DAC has read it back (design §8.5).
//!
//! Each new setting is written, then read back in the next turn: channels A and B as the DAC's input
//! registers hold them, reference, power and gain bits included (LDAC is held low, so the outputs follow the
//! registers). What matches is reported in sub-slots 11 and 12. A write or a read that fails, or a register that
//! holds anything else, is reported as `PD_NOT_IN_FORCE`, since what the comparator then uses is not
//! known, and the write is tried again every [`RETRY_NS`], each try within the bus's time limit. While the
//! first try at a new setting is under way the old one, still confirmed, is what is reported.
//!
//! A confirmed setting is read again every [`CHECK_NS`], and written again if the DAC has lost it. A check
//! that gets no answer says nothing of the registers, so it changes nothing: a stuck bus costs channel 7,
//! not the thresholds (design §11).

use crate::bus::{Bus, Lines};
use crate::house::mcp4728;
use xmultitap_core::hub::PD_NOT_IN_FORCE;
use xmultitap_link::slow::Threshold;

/// Between a failed try and the next [call]: at most 100 tries a second, for as long as it fails.
pub const RETRY_NS: u64 = 10_000_000;

/// Between two checks of a confirmed setting [call].
pub const CHECK_NS: u64 = 100_000_000;

/// PD1's and PD2's thresholds.
type Pair = [Threshold; 2];

/// The DAC as core 1 knows it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ThresholdDac {
    /// Written, and to be read back next.
    written: Option<Pair>,
    /// The last setting read back whole.
    confirmed: Option<Pair>,
    in_force: Pair,
    /// No try, and no check, before this time.
    not_before: u64,
}

impl ThresholdDac {
    pub const fn new() -> Self {
        ThresholdDac { written: None, confirmed: None, in_force: [PD_NOT_IN_FORCE; 2], not_before: 0 }
    }

    /// What sub-slots 11 and 12 may say.
    pub const fn in_force(&self) -> Pair {
        self.in_force
    }

    /// One turn at the bus at `now_ns`, `wanted` being core 0's setting: at most one transfer. False, and the
    /// bus untouched, when there is nothing to do.
    pub fn turn(&mut self, now_ns: u64, wanted: Pair, bus: &mut Bus, l: &mut impl Lines) -> bool {
        let settled = self.written.is_none() && self.confirmed == Some(wanted);
        if now_ns < self.not_before && (settled || self.confirmed.is_none()) {
            return false;
        }
        let checked = if settled { self.confirmed } else { self.written.take() };
        let Some(written) = checked else {
            // A new setting waits for no check of the old one, nor does its reading back.
            self.confirmed = None;
            self.not_before = now_ns;
            match bus.write(l, mcp4728::ADDR, &mcp4728::multi_write(wanted[0].code, wanted[1].code)) {
                Ok(()) => self.written = Some(wanted),
                Err(_) => self.failed(now_ns, [false; 2], wanted),
            }
            return true;
        };
        let mut b = [0u8; mcp4728::READ_LEN];
        let holds = match bus.read(l, mcp4728::ADDR, &mut b) {
            Ok(()) => mcp4728::holds(&b, written[0].code, written[1].code),
            Err(_) if settled => {
                self.not_before = now_ns + CHECK_NS;
                return true;
            }
            Err(_) => [false; 2],
        };
        if holds == [true; 2] {
            self.confirmed = Some(written);
            self.in_force = written;
            self.not_before = now_ns + CHECK_NS;
        } else {
            self.failed(now_ns, holds, written);
        }
        true
    }

    fn failed(&mut self, now_ns: u64, holds: [bool; 2], tried: Pair) {
        self.in_force = core::array::from_fn(|k| if holds[k] { tried[k] } else { PD_NOT_IN_FORCE });
        self.confirmed = None;
        self.not_before = now_ns + RETRY_NS;
    }
}

impl Default for ThresholdDac {
    fn default() -> Self {
        Self::new()
    }
}
