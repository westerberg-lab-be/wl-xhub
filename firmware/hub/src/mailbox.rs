//! What core 1 hands core 0, and back, without a lock either core can hold (Call 12: no lock the
//! other core can hold on the hot path).
//!
//! [`Mailbox`] is a sequence lock over atomic words: one writer bumps the sequence to odd, writes
//! the words, bumps it to even; a reader takes the words only when the sequence was even and the
//! same before and after. The reader tries a bounded number of times and otherwise keeps what it
//! had, so core 0 never waits on core 1. Every access is atomic, so a torn read is seen and
//! dropped, never undefined.
//!
//! [`Shared`] is what crosses from core 1: its housekeeping, its latest ambient reading, the
//! thresholds the DAC has confirmed and the booth's climate, packed into words by [`Shared::to_words`]. [`Cross`] is everything
//! between the cores: that mailbox, the thresholds and the slow bus's mode core 0 has set, and its count of ticks answered.

use core::sync::atomic::{AtomicU32, Ordering, fence};

use xmultitap_core::ambient::SensorError;
use xmultitap_core::battery::BatteryReport;
use xmultitap_core::hub::{PD_NOT_IN_FORCE, PD_THRESH_DEFAULT, SlowBus};
use xmultitap_link::slow::{Climate, Threshold, bus, climate_from_words, climate_words};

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
pub const SHARED_WORDS: usize = 10;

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
    /// PD1's and PD2's thresholds as the DAC read them back, or `PD_NOT_IN_FORCE`.
    pub pd_in_force: [Threshold; 2],
    /// The slow bus, and the booth's air, door and spare switch.
    pub climate: Climate,
}

impl Shared {
    /// What core 0 holds until core 1 has published: nothing measured, no threshold in force.
    pub const NOTHING: Shared = Shared {
        battery: BatteryReport { bay_mv: [0; 2], charge_pct: [0; 2], bits: 0 },
        temp_decic: 0,
        phantom_100ua: [0; 2],
        usb: false,
        ambient: Err(SensorError::NoAck),
        ambient_count: 0,
        pd_in_force: [PD_NOT_IN_FORCE; 2],
        climate: Climate::NONE,
    };

    pub fn to_words(&self) -> [u32; SHARED_WORDS] {
        let b = &self.battery;
        let (status, e, m) = match self.ambient {
            Ok((e, m)) => (0u32, e, m),
            Err(SensorError::NoAck) => (1, 0, 0),
            Err(SensorError::Fault) => (2, 0, 0),
        };
        let c = climate_words(&self.climate);
        let pair = |k: usize| c[2 * k] as u32 | (c[2 * k + 1] as u32) << 16;
        [
            b.bay_mv[0] as u32 | (b.bay_mv[1] as u32) << 16,
            b.charge_pct[0] as u32 | (b.charge_pct[1] as u32) << 8 | (b.bits as u32) << 16,
            self.temp_decic as u16 as u32 | (self.phantom_100ua[0] as u32) << 16 | (self.phantom_100ua[1] as u32) << 24,
            e as u32 | status << 8 | (self.usb as u32) << 16 | (self.ambient_count as u32) << 24,
            m,
            pack_thresholds(self.pd_in_force),
            pair(0),
            pair(1),
            pair(2),
            pair(3),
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
            pd_in_force: unpack_thresholds(w[5]),
            climate: climate_from_words(&core::array::from_fn(|k| (w[6 + k / 2] >> (16 * (k % 2))) as u16)),
        }
    }
}

/// PD1's threshold in the low half, PD2's in the high, each as its sub-slot has it: the code, and bit
/// 15 for the hub's default.
const fn pack_thresholds(t: [Threshold; 2]) -> u32 {
    const fn half(t: Threshold) -> u32 {
        t.code as u32 & 0xFFF | (t.default as u32) << 15
    }
    half(t[0]) | half(t[1]) << 16
}

const fn unpack_thresholds(w: u32) -> [Threshold; 2] {
    const fn half(w: u32) -> Threshold {
        Threshold { code: (w & 0xFFF) as u16, default: w >> 15 & 1 == 1 }
    }
    [half(w), half(w >> 16)]
}

/// Everything the two cores share.
pub struct Cross {
    /// Core 1 writes, core 0 reads.
    pub shared: Mailbox<SHARED_WORDS>,
    /// PD1's and PD2's thresholds as core 0's `Hub` has them set, for core 1's DAC.
    thresholds: AtomicU32,
    /// The last SLOW_BUS, for core 1: its seconds, mode and count, a byte each from the low end.
    slow_bus: AtomicU32,
    /// Ticks core 0 has answered, wrapping, for core 1's `Watch`.
    answered: AtomicU32,
}

impl Cross {
    /// At start: nothing published, the thresholds at the hub's defaults, as `Hub::new` has them.
    pub const fn new() -> Self {
        let default = Threshold { code: PD_THRESH_DEFAULT, default: true };
        Cross {
            shared: Mailbox::new(),
            thresholds: AtomicU32::new(pack_thresholds([default; 2])),
            slow_bus: AtomicU32::new((bus::NORMAL as u32) << 8),
            answered: AtomicU32::new(0),
        }
    }

    /// Core 0's: the thresholds the DAC is to take.
    pub fn set_thresholds(&self, t: [Threshold; 2]) {
        self.thresholds.store(pack_thresholds(t), Ordering::Relaxed);
    }

    pub fn thresholds(&self) -> [Threshold; 2] {
        unpack_thresholds(self.thresholds.load(Ordering::Relaxed))
    }

    /// Core 0's: the last SLOW_BUS.
    pub fn set_slow_bus(&self, b: SlowBus) {
        self.slow_bus.store(b.seconds as u32 | (b.mode as u32) << 8 | (b.count as u32) << 16, Ordering::Relaxed);
    }

    pub fn slow_bus(&self) -> SlowBus {
        let w = self.slow_bus.load(Ordering::Relaxed);
        SlowBus { count: (w >> 16) as u8, mode: (w >> 8) as u8, seconds: w as u8 }
    }

    /// Core 0's: a tick's frame was queued, or the tick refused by the link's rules.
    pub fn tick_answered(&self) {
        self.answered.fetch_add(1, Ordering::Release);
    }

    pub fn ticks_answered(&self) -> u32 {
        self.answered.load(Ordering::Acquire)
    }
}

impl Default for Cross {
    fn default() -> Self {
        Self::new()
    }
}
