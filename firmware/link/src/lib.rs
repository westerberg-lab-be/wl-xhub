//! `xhub-link`: the link between the hub and wl-sync's board, format v1.1.
//!
//! The design's §8 is the one source of this format; this crate implements it and is tested on
//! the host. It is `no_std` and allocates nothing, so the same code runs in the firmware.

#![no_std]

pub mod command;
pub mod consts;
pub mod crc;
pub mod frame;
pub mod slow;
