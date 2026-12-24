//! A mic's phantom current, judged (§5.1, the plan's Call 14).
//!
//! The Earthworks M23 G2 draws 4.8 mA at P12 (its G2 data sheet, 11/2025, read 2026-12-19). Far
//! below that, nothing is plugged in or the cable is open; well off it either way, the mic or its
//! feed is faulty. Either makes the channel "not measured" (§11).

use crate::sample::Reason;

/// Below this (1.0 mA, in 0.1 mA) the mic is absent.
const ABSENT_BELOW: u16 = 10;
/// Up to this (3.0 mA) a current is too low for a working mic: a phantom fault.
const LOW_UP_TO: u16 = 30;
/// Above this (7.0 mA) a current is too high for one: a phantom fault.
const HIGH_ABOVE: u16 = 70;

/// The reason a mic drawing `current_100ua` (units of 0.1 mA, as sub-slot 23 carries it) is not
/// measured, or `None` for a current a working mic draws (3.1 to 7.0 mA).
pub fn phantom_reason(current_100ua: u16) -> Option<Reason> {
    match current_100ua {
        c if c < ABSENT_BELOW => Some(Reason::Absent),
        c if c <= LOW_UP_TO || c > HIGH_ABOVE => Some(Reason::Phantom),
        _ => None,
    }
}
