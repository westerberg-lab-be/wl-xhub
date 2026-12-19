//! `xhub-core`: what the hub sends for each channel, before it goes into a frame.
//!
//! - [`sample`]: a channel's sample and its wire value: the clamp, the clip flag, and "not
//!   measured" with its reason, the only way `0x8000` is sent (§8.3, §11; the plan's Call 7);
//! - [`ambient`]: the OPT4001's lux, its scale on the link, and when it goes stale (§5.5);
//! - [`shook`]: the Shook channel's two-point calibration (§5.2);
//! - [`phantom`]: a mic's phantom current, judged (§5.1, Call 14);
//! - [`unit`]: the unit block in flash (Call 9).
//!
//! It is `no_std` and allocates nothing, so the same code runs in the firmware and in the host
//! tests.

#![no_std]

pub mod ambient;
pub mod phantom;
pub mod sample;
pub mod shook;
pub mod unit;

pub use sample::{Reason, Sample, WireValue, to_wire};
