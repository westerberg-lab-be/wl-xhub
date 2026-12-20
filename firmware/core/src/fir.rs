//! The mic decimator (design §6): each mic arrives at R × 50 kS/s, the ADC converting R times per
//! frame, and leaves at 50 kS/s, one sample a frame, through a linear-phase FIR.
//!
//! The taps are `fir_coeffs.rs`, written by `tools/design_fir.py` and never edited by hand: §6's
//! limits are a passband 0-20 kHz within ±0.1 dB and a stopband from 30 kHz to R × 25 kHz at least
//! 60 dB down (the band that would fold into 0-20 kHz). The figures each table reaches are in that
//! file's header, computed by the tool and recomputed by `tests/test_fir_design.py`; the
//! fixed-point filter here is held to the same limits with tones (`tests/fir.rs`).
//!
//! **The delay** is (N − 1) / 2 input samples, N the table's odd length: output j is computed when
//! input (j + 1) × R − 1 arrives and stands for the input (N − 1) / 2 samples before it.
//! [`group_delay_100ns`] gives it in the slow word's unit (sub-slot 5, 0.1 µs).
//!
//! **Clipping** (Call 7, preflight F5a): the output saturates at the i16 rails, so a sound past
//! full scale leaves through `to_wire` as a loud sound with its clip flag, never wrapped to the
//! other sign and never `0x8000`. [`Decimator::input_clipped`] says whether any input still inside
//! the filter's span was at an ADC rail; Task 8's `Hub::on_tick` ORs it into the latched clip flags
//! (its `clip_in` argument), so a clip the filter smooths below full scale is still flagged.
//!
//! **Hot path:** one [`Decimator::push`] per mic per frame. It writes R samples into a fixed
//! history and takes one dot product of N taps, in 64-bit sums that cannot overflow
//! (at most N_MAX × 2^30, far below 2^63). Nothing allocates; the work is the same every frame. How long it
//! takes on the RP2350 is not measured here.

use crate::fir_coeffs;
use crate::sample::Sample;

pub use crate::fir_coeffs::{N_MAX, taps};

/// The ADC's conversions per frame for the mics (design §6: 2, 3 or 4). Chosen in Task 12 from the
/// ADS8588S's timing (`docs/hardware/parts.md`, "Timing, R and the readout"): at 3 the conversions
/// are 6.667 µs apart, room for tCYC (5 µs), acquisition (2.77 µs against 1 µs) and the serial
/// read of all eight channels during the next conversion; 4 meets tCYC exactly. Task 14 may change
/// it, with a reason; this line is the one place it is set (preflight F2d).
pub const R: usize = 3;

/// The decimator's output rate, one sample a frame.
pub const FS_OUT_HZ: u32 = 50_000;

/// One mic channel's decimator, `RATIO` inputs to one output (the firmware uses
/// `Decimator<R>`; the generic is named apart from [`R`] so that the two are never confused,
/// preflight F8).
pub struct Decimator<const RATIO: usize> {
    /// The last N inputs, written twice (at `pos` and `pos + N`) so that they always lie in one
    /// contiguous run, oldest first: `history[pos + 1 ..= pos + N]`.
    history: [i16; 2 * N_MAX],
    /// Where the newest input was written, in `0..N`.
    pos: usize,
    /// Inputs left before the last one at an ADC rail leaves the filter's span; 0 when none is in it.
    rail_left: usize,
}

impl<const RATIO: usize> Decimator<RATIO> {
    const TAPS: &'static [i16] = fir_coeffs::taps(RATIO);
    const N: usize = Self::TAPS.len();
    /// Refuses, when the firmware is built, a ratio with no table or a table it cannot use.
    const CHECKED: () = assert!(
        RATIO >= 2 && RATIO <= 4 && Self::N % 2 == 1 && Self::N <= N_MAX,
        "no usable FIR table for this ratio: design §6 allows R = 2, 3 or 4, and tools/design_fir.py writes them"
    );

    /// A decimator whose history is silence.
    pub const fn new() -> Self {
        let () = Self::CHECKED;
        Self { history: [0; 2 * N_MAX], pos: Self::N - 1, rail_left: 0 }
    }

    /// Take one frame's R conversions, oldest first, and return the frame's sample.
    pub fn push(&mut self, x: [i16; RATIO]) -> Sample {
        let n = Self::N;
        for s in x {
            self.pos += 1;
            if self.pos == n {
                self.pos = 0;
            }
            self.history[self.pos] = s;
            self.history[self.pos + n] = s;
            self.rail_left = if s == i16::MIN || s == i16::MAX { n } else { self.rail_left.saturating_sub(1) };
        }
        // The taps are symmetric (tested), so the oldest-first history needs no reversal.
        let window = &self.history[self.pos + 1..self.pos + 1 + n];
        let mut acc: i64 = 0;
        for (&h, &v) in Self::TAPS.iter().zip(window) {
            acc += h as i64 * v as i64;
        }
        let y = (acc + (1 << 14)) >> 15; // Q15 to a code, rounded half up
        Sample::Value(y.clamp(i16::MIN as i64, i16::MAX as i64) as i16)
    }

    /// Whether an input at an ADC rail (−32768 or 32767) is still within the filter's span, the
    /// last N inputs: the mic clipped, whatever the filtered output reads.
    pub fn input_clipped(&self) -> bool {
        self.rail_left > 0
    }
}

impl<const RATIO: usize> Default for Decimator<RATIO> {
    fn default() -> Self {
        Self::new()
    }
}

/// The decimator's delay at ratio `r`, (N − 1) / 2 input samples at r × 50 kS/s, in 0.1 µs
/// rounded: the slow word's sub-slot 5. `u16::MAX` for a ratio with no table.
pub const fn group_delay_100ns(r: usize) -> u16 {
    let n = fir_coeffs::taps(r).len();
    if r < 2 || r > 4 || n == 0 {
        return u16::MAX;
    }
    delay_100ns(n, r)
}

/// (n − 1) / 2 input samples at r × 50 kS/s, in 0.1 µs, rounded half up: (n − 1) / 2 samples ×
/// (10^7 / (r × 50,000)) units a sample = (n − 1) × 100 / r units. For n odd, 1 ≤ n ≤ 255 and
/// r in 2..=4 (what [`group_delay_100ns`] passes it).
pub const fn delay_100ns(n: usize, r: usize) -> u16 {
    (((n - 1) * 100 + r / 2) / r) as u16
}
