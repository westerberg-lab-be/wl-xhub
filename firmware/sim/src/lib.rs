//! `xmultitap-sim`: the hub's link simulated on the host (design §7's "sim first", §13 stage 1).
//!
//! - [`board`]: [`SimBoard`], wl-sync's board as the design's §8 says it behaves: its ticks and
//!   command chunks, its receiver, its per-tick bad-frame count, its DAC outputs with the
//!   hold-one-frame and sentinel rules, the booth inputs it drives, and its threshold read-back.
//! - [`session`]: [`Rig`], the real `xmultitap-core` `Hub` and `Watch` wired to a `SimBoard` through a
//!   simulated 25 MBd line, and [`run_session`], whole sessions with simulated sensors, faults
//!   and commands, checked frame by frame against the true inputs.
//!
//! Host-only: it allocates and uses `std`. It proves the logic, never a time on the RP2350.

pub mod board;
pub mod session;

pub use board::{BadReason, BoardCounters, Faults, SimBoard, Transmission};
pub use session::{Delivered, Period, Rig, SessionCfg, SessionReport, TickInput, run_session};

/// A small deterministic generator (SplitMix64), as the link crate's tests use.
#[derive(Clone, Debug)]
pub struct SplitMix(pub u64);

impl SplitMix {
    /// The next 64 random bits.
    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// True with probability `p` (0-1); never for `p` = 0.
    pub fn chance(&mut self, p: f64) -> bool {
        p > 0.0 && ((self.next_u64() >> 11) as f64 / (1u64 << 53) as f64) < p
    }

    /// A value in 0..n (n > 0).
    pub fn below(&mut self, n: u64) -> u64 {
        self.next_u64() % n
    }
}
