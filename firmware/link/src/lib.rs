//! `xmultitap-link`: the link between the hub and wl-sync's board, format v1.2.
//!
//! The design's §8 is the one source of this format; this crate implements it and is tested on
//! the host. It is `no_std` and allocates nothing, so the same code runs in the firmware. The hub
//! speaks v1.2 only; v1.1's golden set (`golden/link-v1.1/`) is frozen and held by the Python
//! reference alone.

#![no_std]

pub mod command;
pub mod consts;
pub mod crc;
pub mod digital;
pub mod frame;
pub mod record;
pub mod slow;
