//! One channel's sample and what it is sent as (§8.3, §11; the plan's Call 7).
//!
//! A channel either has a value this frame or is "not measured" for a reason. Only "not
//! measured" is sent as `0x8000`, the code the board turns into the −5.0 V sentinel; a real sample
//! is never sent as it. The ADC's own −32768 is `0x8000` too, so a real sample below −31129
//! (`0x8667`, −4.7499 V) is sent as −31129 with its clip flag: a mic driven past full scale reads
//! as a loud sound, never as a missing one. A code at either ADC rail sets the clip flag.
//!
//! What the board recreates for a real sample is therefore this clamped value, not the voltage
//! past it: a session's "true input", for a check end to end, is `to_wire` of the true sample
//! (preflight F4e).
//!
//! Hot path: `to_wire` is a compare or two per channel per frame; nothing allocates.

use xmultitap_link::consts::{CLAMP_MIN, NOT_MEASURED};

/// Why a channel is not measured, §11's codes; sent 4 bits each in the slow word's sub-slots 20
/// and 21, where 0 means no reason. 7 and 8 are format v1.3's, sent in sub-slots 32-34 alone, never for a
/// channel. 9-15 are reserved.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Reason {
    /// The sensor is not there: the ambient sensor does not answer, a mic draws no phantom current.
    Absent = 1,
    /// The sensor answers wrongly: an ambient reading that fails (a bus error, a bad result).
    Fault = 2,
    /// The last reading is too old to stand for now (ambient: three conversion periods, §5.5).
    Stale = 3,
    /// The ADC failed (Task 16: its busy line does not behave).
    AdcFault = 4,
    /// A self-check failed.
    SelfCheck = 5,
    /// A mic's phantom current is outside what a working mic draws (Call 14).
    Phantom = 6,
    /// The slow bus was quieted by SLOW_BUS, and the value not read since (§5.5, §8.5).
    BusStopped = 7,
    /// Read, and no booth's air: the sensor's lead is broken (§5.5).
    Implausible = 8,
}

impl Reason {
    /// The 4-bit code that goes in the slow word.
    pub const fn code(self) -> u8 {
        self as u8
    }
}

/// One channel's reading for one frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sample {
    /// A code measured this frame: c × 5.000 V / 32768 at the channel's input (§8.3). The ADC's
    /// full range, rails included.
    Value(i16),
    /// No value this frame, and why.
    NotMeasured(Reason),
}

/// What one channel sends in one frame: the 16-bit code, and what the slow word flags for it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct WireValue {
    /// The channel's word in the data frame. `0x8000` exactly when `nm` is set.
    pub code: i16,
    /// The sample was at an ADC rail, or below the clamp and sent as −31129 (sub-slot 19's high
    /// byte).
    pub clip: bool,
    /// Not measured, and why (sub-slot 19's low byte; sub-slots 20 and 21).
    pub nm: Option<Reason>,
}

/// The wire value of one sample (Call 7).
pub fn to_wire(s: Sample) -> WireValue {
    match s {
        Sample::NotMeasured(r) => WireValue { code: NOT_MEASURED, clip: false, nm: Some(r) },
        Sample::Value(v) if v < CLAMP_MIN => WireValue { code: CLAMP_MIN, clip: true, nm: None },
        Sample::Value(v) => WireValue { code: v, clip: v == i16::MAX, nm: None },
    }
}
