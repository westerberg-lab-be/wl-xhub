//! A tick's samples: which conversion is the tick's, and channels 0-8 from it (design §6, §8.3).
//!
//! **The tick's conversion.** `tick_rx` raises CONVST at each tick and `sample_timer` R − 1 more
//! times, so each tick word in its ring stands for R conversions, the first its own. The `adc`
//! program pushes one record per conversion. [`Assoc`] finds tick n's conversion k two ways:
//!
//! - **waited:** core 0 was polling when the tick word landed, and read the ADC ring's count W at
//!   once. Record k's word 0 lands as BUSY rises, about 30 ns after CONVST, and its first data word
//!   about 130 system cycles later (`adc.pio`'s timeline), while the tick byte lands only after
//!   its stop bit, about 60 cycles after CONVST; so W then holds record k's word 0 and none of its
//!   data: k = (W − 1) / 5, and W mod 5 = 0 means the tick's conversion made no record. That
//!   window is the interpreter's cycle count, ARITH; core 0's poll and the DMA's latency on
//!   silicon are not measured (backlog).
//! - **chained:** otherwise k is the last tick's k + R, whatever the time between them: a tick
//!   that never arrived made no conversions either.
//!
//! When both are known and disagree, or neither is, the tick's ADC channels are "not measured",
//! reason 4 (ADC fault), and a waited k starts the chain again.
//!
//! **The channels.** Conversion k's results come in record k + 1, read during conversion k + 1,
//! so core 0 waits for it, at most [`RECORD_WAIT_NS`] (reason 4 past that: BUSY did not come back
//! in time). Channels 0-6 and the lever (channel 8's code) are conversion k's, never filtered; the
//! button and the plugs are record k's levels, read as BUSY rose for conversion k, the sample instant,
//! never a later record's; and each input's fault line must be high in records k − 1, k and k + 1
//! (`record::booth`, the three-record rule), all in hand by then, so it costs no wait.
//!
//! **A tick with no record** (a stopped ADC, or one that failed its start-up check) takes the booth from the
//! pins as core 0 read them when it took a tick, by the same rule over three ticks: the last tick's
//! levels, with both fault lines high in the read before it and in this tick's. So the button and the plugs
//! stay measured, one to two ticks late, and are never the last record's repeated; the lever has no code, so it
//! is not measured. One read would not do: a fault's flag can come after the level it spoils. Until three such
//! reads are in hand, each at least [`LIVE_GAP_NS`] after the one before and no more than a
//! break, the button is not measured either. Each mic's decimator takes conversions k − 2, k − 1, k, ending with the
//! tick's own, so the slow word's FIR delay (sub-slot 5) counts from the frame's sample instant.
//!
//! **A mic's sample** is "not measured" while its decimator's span holds conversions that are not
//! one unbroken run at R × 50 kS/s (after a start, a tick gap or a missed record): reason 3,
//! stale, until N conversions in a row have gone in. A phantom current outside a working mic's
//! range is reason 1 or 6 (`xmultitap_core::phantom`). A failed start-up check makes every ADC channel
//! reason 5.
//!
//! Hot path: fixed work per tick, nothing allocated.

use xmultitap_core::fir::{self, Decimator, R};
use xmultitap_core::link_state::BREAK_NS;
use xmultitap_core::phantom::phantom_reason;
use xmultitap_core::sample::{Reason, Sample};
use xmultitap_link::digital::BoothRaw;
use xmultitap_pio::{ADC_READ_CYCLES, ADC_RECORD_WORDS, SYS_CLK_HZ, SYS_CYCLES_PER_FRAME};

use crate::pins;
use crate::record::{self, MISSING, Record};

/// Words in one record, as a count of words.
const RW: u64 = ADC_RECORD_WORDS as u64;

/// Mic 1's and mic 2's link channels.
pub const MICS: [usize; 2] = [0, 1];

/// The decimator's span in conversions: N, its table's length.
pub const SPAN: usize = fir::taps(R).len();

/// How long core 0 waits, from reading a tick word, for the record holding the tick's conversion
/// (k + 1): one conversion period (3000 / R cycles) for conversion k + 1 to begin, CONVST to BUSY
/// (15 ns at most, SBAS642A §7.15 p. 13; 3 cycles), the read itself (`ADC_READ_CYCLES`), then
/// 2 µs for the DMA and core 0's poll. ARITH from the interpreter's cycle counts and the data
/// sheet, never measured: 12.174 µs at R = 3.
pub const RECORD_WAIT_NS: u64 = cycles_ns(SYS_CYCLES_PER_FRAME / R as u32 + 3 + ADC_READ_CYCLES) + 2_000;

/// The least time between two reads of the live pins that the three-record rule may use: a cable fault's flag
/// comes at most 9.9 µs after the fault (SIMULATION, `docs/hardware/parts.md`, "The booth's inputs"),
/// then 1 µs for the timer's step, rounded up. Reads a frame apart pass; those of a core 0 catching up do not.
pub const LIVE_GAP_NS: u64 = 11_000;

const fn cycles_ns(c: u32) -> u64 {
    (c as u64 * 1_000_000_000).div_ceil(SYS_CLK_HZ as u64)
}

/// How core 0 met a tick word.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Sync {
    /// It was polling when the word landed; the ADC ring's count read just after.
    Waited { adc_words: u64 },
    /// The word was already there: its arrival time is not known.
    Late,
}

/// Which conversion each tick is (see the module's description).
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Assoc {
    last_k: Option<u64>,
}

impl Assoc {
    /// No tick yet.
    pub const fn new() -> Self {
        Assoc { last_k: None }
    }

    /// The next tick word's conversion k, or `None` (reason 4).
    pub fn locate(&mut self, sync: Sync) -> Option<u64> {
        let chained = self.last_k.map(|k| k + R as u64);
        match sync {
            Sync::Waited { adc_words } if adc_words % RW != 0 => {
                let k = (adc_words - 1) / RW;
                self.last_k = Some(k);
                match chained {
                    Some(c) if c != k => None,
                    _ => Some(k),
                }
            }
            Sync::Waited { .. } => {
                self.last_k = None;
                None
            }
            Sync::Late => {
                self.last_k = chained;
                chained
            }
        }
    }
}

/// The first word of the records a tick at conversion k needs (k − 1, k, k + 1), and the count of
/// words written by which they are all there; `None` for k = 0, which has no record before it.
pub const fn records_needed(k: u64) -> Option<(u64, u64)> {
    if k == 0 {
        return None;
    }
    Some(((k - 1) * RW, (k + 2) * RW))
}

/// The three records a tick needs, k − 1, k, k + 1, in a row.
pub type Records = [u32; 3 * ADC_RECORD_WORDS];

/// A tick's channels, ready for `Hub::on_tick`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct TickSamples {
    pub samples: [Sample; 8],
    pub clip_in: u8,
    pub booth: BoothRaw,
}

/// Core 0's state between ticks: the mics' decimators and how long their run is.
pub struct Front {
    mics: [Decimator<R>; 2],
    /// Conversions in the decimators' history that are one unbroken run, up to [`SPAN`].
    run: usize,
    last_tick_ns: Option<u64>,
    /// The live pins' levels at the last two ticks, the older first.
    live: [u32; 2],
    adc_ok: bool,
}

impl Front {
    /// At start, after the ADC's start-up check (`adc_ok`).
    pub const fn new(adc_ok: bool) -> Self {
        Front {
            mics: [Decimator::new(), Decimator::new()],
            run: 0,
            last_tick_ns: None,
            live: [MISSING; 2],
            adc_ok,
        }
    }

    /// The tick read at `now_ns`: its records (`None`: reason 4), every GPIO's level as core 0 took the
    /// tick, the mics' phantom currents (0.1 mA) and channel 7's sample.
    pub fn on_tick(
        &mut self,
        now_ns: u64,
        recs: Option<&Records>,
        gpio: u32,
        phantom_100ua: [u8; 2],
        ambient: Sample,
    ) -> TickSamples {
        let since = self.last_tick_ns.map(|t| now_ns.saturating_sub(t));
        let continuous = since.is_some_and(|d| d <= BREAK_NS);
        if !since.is_some_and(|d| (LIVE_GAP_NS..=BREAK_NS).contains(&d)) {
            self.live = [MISSING; 2];
        }
        let live = [self.live[0], self.live[1], record::levels(gpio)];
        self.live = [live[1], live[2]];
        self.last_tick_ns = Some(now_ns);
        let nm = |r: Reason| Sample::NotMeasured(r);
        // Without a record the booth is its live pins: the ADC's failure is not the button's.
        let mut out = TickSamples { samples: [nm(Reason::AdcFault); 8], clip_in: 0, booth: record::booth(live, None) };
        // The lever has no reading here, so it is not measured whatever its line says; the line as it is now only
        // gives the reason. A read not in hand is no fault of its cable (§8.8: absent, at start).
        out.booth.lever_ok = record::high(live[2], pins::BOOTH_FAULT_N);
        out.samples[7] = ambient;
        if !self.adc_ok {
            out.samples[..7].fill(nm(Reason::SelfCheck));
            return out;
        }
        let Some(recs) = recs else {
            self.run = 0;
            return out;
        };
        let rec = |i: usize| -> Record { core::array::from_fn(|j| recs[i * ADC_RECORD_WORDS + j]) };
        // Record i + 1 holds conversion k − 2 + i's results.
        let conv = [record::inputs(&rec(0)), record::inputs(&rec(1)), record::inputs(&rec(2))];
        let own = &conv[2];
        for ch in 2..7 {
            out.samples[ch] = Sample::Value(record::channel(own, ch));
        }
        let words = core::array::from_fn(|i| record::sampled(recs[i * ADC_RECORD_WORDS]));
        out.booth = record::booth(words, Some(record::channel(own, 8)));

        self.run = if continuous { (self.run + R).min(SPAN) } else { 1 };
        for (m, &ch) in MICS.iter().enumerate() {
            let x = core::array::from_fn(|i| record::channel(&conv[i], ch));
            let y = self.mics[m].push(x);
            out.clip_in |= (self.mics[m].input_clipped() as u8) << ch;
            out.samples[ch] = match phantom_reason(phantom_100ua[m] as u16) {
                Some(r) => nm(r),
                None if self.run < SPAN => nm(Reason::Stale),
                None => y,
            };
        }
        out
    }
}
