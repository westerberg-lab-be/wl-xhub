//! `xmultitap-link`: the link between the hub and wl-sync's board, format v1.3.
//!
//! The design's §8 is the one source of this format; this crate implements it and is tested on
//! the host. It is `no_std` and allocates nothing, so the same code runs in the firmware. The hub
//! speaks v1.3 only; the golden sets of v1.1 and v1.2 are frozen and held by the Python reference
//! alone.

#![no_std]

pub mod command;
pub mod consts;
pub mod crc;
pub mod digital;
pub mod frame;
pub mod record;
pub mod slow;
