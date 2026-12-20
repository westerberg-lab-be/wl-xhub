//! What core 1 hands core 0, and back, without a lock either core can hold (Call 12: no lock the
//! other core can hold on the hot path).
//!
//! [`Mailbox`] is a sequence lock over atomic words: one writer bumps the sequence to odd, writes
//! the words, bumps it to even; a reader takes the words only when the sequence was even and the
//! same before and after. The reader tries a bounded number of times and otherwise keeps what it
//! had, so core 0 never waits on core 1. Every access is atomic, so a torn read is seen and
//! dropped, never undefined.
//!
//! [`Shared`] is what crosses: core 1's housekeeping and its latest ambient reading, packed into
//! words by [`Shared::to_words`].

use core::sync::atomic::{AtomicU32, Ordering, fence};

use xhub_core::ambient::SensorError;
use xhub_core::battery::BatteryReport;

/// `W` words, one writer, any readers.
pub struct Mailbox<const W: usize> {
    seq: AtomicU32,
    words: [AtomicU32; W],
}

/// Reads a reader tries before keeping what it had.
pub const READ_TRIES: usize = 4;

impl<const W: usize> Mailbox<W> {
    /// Never written: reads give `None`.
    pub const fn new() -> Self {
        Mailbox { seq: AtomicU32::new(0), words: [const { AtomicU32::new(0) }; W] }
    }

    /// Publish `v` (one core only).
    pub fn write(&self, v: [u32; W]) {
        let s = self.seq.load(Ordering::Relaxed);
        self.seq.store(s.wrapping_add(1), Ordering::Relaxed);
        fence(Ordering::Release);
        for (w, x) in self.words.iter().zip(v) {
            w.store(x, Ordering::Relaxed);
        }
        self.seq.store(s.wrapping_add(2), Ordering::Release);
    }

    /// The last value published and its sequence number (even, never 0), or `None` when nothing
    /// was, or every try met a write in progress.
    pub fn read(&self) -> Option<(u32, [u32; W])> {
        for _ in 0..READ_TRIES {
            let s0 = self.seq.load(Ordering::Acquire);
            if s0 == 0 {
                return None;
            }
            if s0 & 1 == 1 {
                continue;
            }
            let v = core::array::from_fn(|i| self.words[i].load(Ordering::Relaxed));
            fence(Ordering::Acquire);
            if self.seq.load(Ordering::Relaxed) == s0 {
                return Some((s0, v));
            }
        }
        None
    }

    /// A write half done, for the tests: the sequence left odd, as when core 1 is part way
    /// through.
    pub fn begin_write_for_test(&self) {
        self.seq.fetch_add(1, Ordering::Relaxed);
    }
}

impl<const W: usize> Default for Mailbox<W> {
    fn default() -> Self {
        Self::new()
    }
}

/// Words in [`Shared`].
pub const SHARED_WORDS: usize = 5;

/// Core 1's side of the slow word, and its latest ambient reading.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Shared {
    pub battery: BatteryReport,
    pub temp_decic: i16,
    pub phantom_100ua: [u8; 2],
    pub usb: bool,
    /// The ambient sensor's latest reading, and a count that moves with each one (wrapping), so
    /// core 0 hands each to `Ambient::on_reading` once.
    pub ambient: Result<(u8, u32), SensorError>,
    pub ambient_count: u8,
}

impl Shared {
    pub fn to_words(&self) -> [u32; SHARED_WORDS] {
        let b = &self.battery;
        let (status, e, m) = match self.ambient {
            Ok((e, m)) => (0u32, e, m),
            Err(SensorError::NoAck) => (1, 0, 0),
            Err(SensorError::Fault) => (2, 0, 0),
        };
        [
            b.bay_mv[0] as u32 | (b.bay_mv[1] as u32) << 16,
            b.charge_pct[0] as u32 | (b.charge_pct[1] as u32) << 8 | (b.bits as u32) << 16,
            self.temp_decic as u16 as u32 | (self.phantom_100ua[0] as u32) << 16 | (self.phantom_100ua[1] as u32) << 24,
            e as u32 | status << 8 | (self.usb as u32) << 16 | (self.ambient_count as u32) << 24,
            m,
        ]
    }

    pub fn from_words(w: &[u32; SHARED_WORDS]) -> Self {
        let ambient = match (w[3] >> 8) & 0xFF {
            0 => Ok(((w[3] & 0xFF) as u8, w[4])),
            1 => Err(SensorError::NoAck),
            _ => Err(SensorError::Fault),
        };
        Shared {
            battery: BatteryReport {
                bay_mv: [w[0] as u16, (w[0] >> 16) as u16],
                charge_pct: [w[1] as u8, (w[1] >> 8) as u8],
                bits: (w[1] >> 16) as u16,
            },
            temp_decic: w[2] as u16 as i16,
            phantom_100ua: [(w[2] >> 16) as u8, (w[2] >> 24) as u8],
            usb: (w[3] >> 16) & 1 == 1,
            ambient,
            ambient_count: (w[3] >> 24) as u8,
        }
    }
}
