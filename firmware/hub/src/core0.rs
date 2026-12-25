//! Core 0's loop, one pass at a time: each tick word to its frame. `main.rs` gives it the chip
//! ([`Chip`]) and calls [`Core0::pass`] for ever; everything that decides something is here, and
//! `tests/cores.rs` runs it against a simulated chip.
//!
//! Hot path: no allocation, no logging, no lock; each wait is bounded (a tick's records by
//! `RECORD_WAIT_NS`, the frame channel by a frame).

use core::sync::atomic::AtomicU32;

use xmultitap_core::ambient::{Ambient, DEFAULT_CONVERSION_FIELD, conversion_time_ns};
use xmultitap_core::hub::{Housekeeping, Hub};
use xmultitap_link::consts::FRAME_MAX;
use xmultitap_pio::FRAMING_ERROR;

use crate::busy::Busy;
use crate::front::{Assoc, Front, RECORD_WAIT_NS, Records, Sync, records_needed};
use crate::mailbox::{Cross, Shared};
use crate::ring::{self, Count};
use crate::{ADC_N, TICK_N};

/// Words that may land in the ADC's ring while core 0 copies a tick's 15 out: far fewer than this.
const COPY_MARGIN: u64 = 32;

/// How long a frame may wait for the one before it to leave the DMA channel: a frame period.
const FRAME_WAIT_NS: u64 = 20_000;

/// The chip as core 0 uses it.
pub trait Chip {
    fn now_ns(&self) -> u64;
    /// Where the tick ring's DMA channel writes next (a word index).
    fn tick_pos(&self) -> usize;
    /// The tick ring's word at `at`.
    fn tick_word(&self, at: usize) -> u32;
    /// Where the ADC ring's DMA channel writes next (a word index).
    fn adc_pos(&self) -> usize;
    fn adc_ring(&self) -> &[AtomicU32; ADC_N];
    /// Every GPIO's level now, GPIO k in bit k.
    fn gpio(&self) -> u32;
    /// One byte to `link_tx`.
    fn send_byte(&mut self, b: u8);
    /// The frame channel is still copying the last frame.
    fn frame_busy(&self) -> bool;
    /// Starts the frame channel on `frame`, which is left unwritten while [`Chip::frame_busy`].
    fn start_frame(&mut self, frame: &[u8]);
}

/// Core 0's state between passes.
pub struct Core0<F: FnMut(bool)> {
    hub: Hub,
    front: Front,
    assoc: Assoc,
    ambient: Ambient,
    shared: Shared,
    last_seq: u32,
    ticks: Count<TICK_N>,
    adc_words: Count<ADC_N>,
    /// Tick words taken.
    consumed: u64,
    /// The last pass found no tick word waiting.
    idle_poll: bool,
    /// The frame being built is `frames[which]`; the other may still be going out.
    frames: [[u8; FRAME_MAX]; 2],
    which: usize,
    busy: Busy<F>,
}

impl<F: FnMut(bool)> Core0<F> {
    /// At start, `adc_ok` being the ADC's start-up check.
    pub fn new(mut hub: Hub, adc_ok: bool, busy: Busy<F>) -> Self {
        if !adc_ok {
            hub.adc_failed_self_check();
        }
        Core0 {
            hub,
            front: Front::new(adc_ok),
            assoc: Assoc::new(),
            ambient: Ambient::new(conversion_time_ns(DEFAULT_CONVERSION_FIELD).unwrap_or(u64::MAX)),
            shared: Shared::NOTHING,
            last_seq: 0,
            ticks: Count::new(),
            adc_words: Count::new(),
            consumed: 0,
            idle_poll: false,
            frames: [[0; FRAME_MAX]; 2],
            which: 0,
            busy,
        }
    }

    /// One pass: the next tick word, if one has landed, else the link's timer.
    #[inline(always)]
    pub fn pass(&mut self, chip: &mut impl Chip, cross: &Cross) {
        let total = self.ticks.update(chip.tick_pos());
        if total == self.consumed {
            self.idle_poll = true;
            if let Some(b) = self.hub.on_timer(chip.now_ns()) {
                chip.send_byte(b);
            }
            return;
        }
        // Waited: polling found the ring empty just before, and one word has landed since.
        let waited = self.idle_poll && total == self.consumed + 1;
        let words = self.adc_words.update(chip.adc_pos());
        let now = chip.now_ns();
        self.idle_poll = false;
        let Core0 { hub, front, assoc, ambient, shared, last_seq, adc_words, consumed, frames, which, busy, .. } = self;
        busy.tick(|busy| {
            // The booth's pins now, for ticks whose records never come.
            let gpio = chip.gpio();
            if total - *consumed > TICK_N as u64 / 2 {
                // Too far behind to trust the ring: take only the newest tick (the skipped ones
                // are lost ticks to the link) and let a waited tick start the chain again.
                *consumed = total - 1;
                *assoc = Assoc::new();
            }
            let word = chip.tick_word((*consumed as usize) & (TICK_N - 1));
            *consumed += 1;
            let k = assoc.locate(if waited { Sync::Waited { adc_words: words } } else { Sync::Late });
            // The records' last word, and their first, once they are all there.
            let ready = busy.wait(|| {
                let (first, need) = k.and_then(records_needed)?;
                let deadline = now + RECORD_WAIT_NS;
                loop {
                    let total = adc_words.update(chip.adc_pos());
                    if total >= need {
                        return Some((total, first));
                    }
                    if chip.now_ns() > deadline {
                        return None; // BUSY did not come back in time: reason 4
                    }
                }
            });
            let recs = ready.and_then(|(total, first)| {
                let mut r: Records = [0; 15];
                ring::copy(chip.adc_ring(), total, first, COPY_MARGIN, &mut r).then_some(r)
            });
            if let Some((seq, w)) = cross.shared.read() {
                if seq != *last_seq {
                    *last_seq = seq;
                    let before = shared.ambient_count;
                    *shared = Shared::from_words(&w);
                    if shared.ambient_count != before {
                        ambient.on_reading(now, shared.ambient);
                    }
                }
            }
            let ts = front.on_tick(now, recs.as_ref(), gpio, shared.phantom_100ua, ambient.sample(now));
            if word & FRAMING_ERROR != 0 {
                // A tick whose stop bit was dark: its byte is not trusted, so it gets no frame and
                // the link counts it lost at the next; its conversions still went to the mics.
                cross.tick_answered();
                return;
            }
            let (e, m) = ambient.raw().unwrap_or((0, 0));
            let hk = Housekeeping {
                battery: shared.battery,
                temp_decic: shared.temp_decic,
                ambient: (e, m, DEFAULT_CONVERSION_FIELD),
                pd_in_force: shared.pd_in_force,
                phantom_100ua: shared.phantom_100ua,
                usb: shared.usb,
                climate: shared.climate,
            };
            let n = hub.on_tick(now, word as u8, &ts.samples, ts.clip_in, &ts.booth, &hk, &mut frames[*which]);
            cross.set_thresholds(hub.thresholds());
            cross.set_slow_bus(hub.slow_bus());
            if hub.refused() {
                cross.tick_answered();
            }
            if n > 0 {
                let deadline = now + FRAME_WAIT_NS;
                while chip.frame_busy() && chip.now_ns() < deadline {}
                // A channel that never comes free: the frame is dropped and the tick unanswered, which
                // core 1's `Watch` sees.
                if !chip.frame_busy() {
                    chip.start_frame(&frames[*which][..n]);
                    cross.tick_answered();
                    *which ^= 1;
                }
            }
        });
    }
}
