//! The hub: one data frame answering each tick (design §7, §8; the plan's Calls 12 and 19).
//!
//! [`Hub`] is core 0's frame builder. Per tick it tracks the link ([`Link`], §8.6), parses the
//! tick's command chunk (Call 19: commands take effect at a frame boundary, which core 0 owns),
//! steps the booth inputs' debounce (§8.8), turns each channel's sample into its wire value
//! (§8.3, Call 7), latches the flags and reasons the slow word reports (§8.4, §8.7) and writes the
//! frame. Core 1 gives it a [`Housekeeping`] snapshot; `Watch` (in `link_state`) is core 1's guard
//! on it.
//!
//! - **Frames:** format v1.3, layout `00` (the slow word, then the digital word), nine channels,
//!   27 bytes. The 12.5 MBd fallback's alternating layouts are not built (XH-008 decides first).
//! - **`seq`:** its 6-bit counter advances by 1 per frame sent, never per tick, so 64 frames carry
//!   sub-slots 0-63 once each; its `frame_lo` is the tick's.
//! - **Commands** (§8.5, §8.7): judged when the idle chunk closing a run arrives, in effect from
//!   the next tick's frame, acknowledged in sub-slot 13 from that frame on; a PD_THRESH reaches
//!   sub-slots 11 and 12 once core 1 has read it back from the DAC. A break while `Up`, or
//!   `Down`, discards a command in progress, and the parser then waits for an idle chunk; chunks
//!   are read only from ticks the hub frames. PD_THRESH starts at 819, flagged as the hub's
//!   default; LEVER_THRESH starts at the unit block's lever values (16384 and 1638 where it holds
//!   0), flagged the same way (sub-slot 24's bit 15). Both are kept across `Down` and lost with a
//!   new `Hub`. A SLOW_BUS is core 1's to carry out ([`Hub::slow_bus`]).
//! - **The booth's climate** (sub-slots 18 and 29-35): one snapshot of core 1's, taken when sub-slot 18
//!   goes out, so a value, its reason and its count never come from two.
//! - **After a link drop** the climate's snapshot and the light's pair (14, 15) are taken anew in the first
//!   frame: `seq` runs on, and what was read before the drop is not sent as if it were now.
//! - **Channels 0-7** come from the caller's samples; channel 2, Tilt, goes through the unit
//!   block's calibration first, so its clip flag is judged after it (Call 7, Task 5). **Channel 8**
//!   is the lever's code from the booth readings, or `0x8000` with reason 1, 2 or 4 in exactly the
//!   frames the debounce says the lever is not measured, so channel 8 and bit 8 agree frame by
//!   frame (§5.6, §8.8). Once the firmware's start-up check of the ADC has failed
//!   ([`Hub::adc_failed_self_check`], Task 16) a missing lever reading is reason 5, not 4.
//! - **Latches** (§8.7): a channel's not-measured and clip flags stay set until the sub-slot that
//!   carries them (19 for channels 0-7, 26 for 8-15) has gone out; its reason is the latest since
//!   its sub-slot (20, 21, 27 or 28) went out, 0 if none. `clip_in` (preflight F5a) adds clip
//!   flags the wire values cannot show, such as a mic decimator whose input hit a rail.
//! - **Counters:** lost or doubled ticks and rejected commands, each a wrapping byte (sub-slot 22).
//!
//! Hot path: nothing here allocates, logs or loops past a frame's 64 sub-slots or 16 channels;
//! each tick does a fixed amount of work.

use crate::battery::BatteryReport;
use crate::fir;
use crate::link_state::{Link, LinkState, TickEvent};
use crate::sample::{Reason, Sample, to_wire};
use crate::unit::UnitBlock;
use xmultitap_link::command::{Command, CommandParser, Verdict};
use xmultitap_link::consts::{FRAME_MAX, N_CH, N_CH_MAX};
use xmultitap_link::digital::{BoothRaw, Debounce, LeverNm, LeverThresh};
use xmultitap_link::frame::{DataFrame, Layout, Tick, encode_frame};
use xmultitap_link::slow::{Ack, Climate, LeverThreshold, SlowState, Threshold, bus, slow_word};

/// The photodiodes' edge threshold until a PD_THRESH arrives: 819, 1.00 V at the TIA output, half
/// the nominal 2.0 V peak white (§8.5, [call]).
pub const PD_THRESH_DEFAULT: u16 = 819;

/// What sub-slots 11 and 12 say while the threshold DAC has not confirmed a value: code 0 as the
/// hub's default, `0x8000`. The hub's own default is 819 and every commanded value has bit 15 clear,
/// so the hub sends this word for nothing else (§8.5, the hub's [call]).
pub const PD_NOT_IN_FORCE: Threshold = Threshold { code: 0, default: true };

/// Tilt's channel (§8.3).
const TILT: usize = 2;

/// The channels whose samples the caller gives: 0-7 (channel 8 is the lever's, from `BoothRaw`).
const N_SAMPLED: usize = 8;

/// The last SLOW_BUS, for core 1 to carry out: the count moves with each one, so the same command
/// sent twice starts its time again.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SlowBus {
    /// SLOW_BUS commands since the hub started, wrapping.
    pub count: u8,
    /// One of [`bus`]'s modes, 1 to 3.
    pub mode: u8,
    pub seconds: u8,
}

/// Core 1's housekeeping snapshot, read by core 0 once per frame for the slow word.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Housekeeping {
    /// The two bays (sub-slots 6-9), from `Battery::update`. Its `bits` bit 8 is the USB bit sent.
    pub battery: BatteryReport,
    /// Hub temperature, 0.1 °C (sub-slot 10).
    pub temp_decic: i16,
    /// The ambient sensor's raw result: exponent, mantissa (from `Ambient::raw`, zeros before the
    /// first), and the conversion-time field as written to it (sub-slots 14-16).
    pub ambient: (u8, u32, u8),
    /// PD1's and PD2's thresholds as the DAC last read them back (sub-slots 11, 12), or
    /// [`PD_NOT_IN_FORCE`]: never merely what a command asked for.
    pub pd_in_force: [Threshold; 2],
    /// Mic 1, mic 2 phantom current, 0.1 mA, already saturated at 255 (sub-slot 23).
    pub phantom_100ua: [u8; 2],
    /// USB power present, as core 1 gave it to `Battery::update`. The hub sends the battery
    /// report's bit 8 and never reads this (preflight F8: one source for one bit).
    pub usb: bool,
    /// The slow bus, and the booth's air, door and spare switch (sub-slots 18, 29-35).
    pub climate: Climate,
}

/// The hub's frame builder (see the module's description).
#[derive(Clone, Debug)]
pub struct Hub {
    unit: UnitBlock,
    fw: [u8; 3],
    link: Link,
    parser: CommandParser,
    /// A verdict judged at the last tick, taking effect at this tick's frame boundary.
    pending: Option<Verdict>,
    ack: Ack,
    rejected: u8,
    lost_ticks: u8,
    thresholds: [Threshold; 2],
    lever_default: bool,
    debounce: Debounce,
    /// The 6-bit frame counter of the next frame.
    seq: u8,
    nm_latch: u16,
    clip_latch: u16,
    reasons: [u8; N_CH_MAX],
    /// The ADC failed the firmware's start-up check: a missing lever reading is reason 5.
    adc_failed: bool,
    /// The last tick was one the link's rules refuse a frame.
    refused: bool,
    /// The ambient reading sub-slot 14 last carried half of, for sub-slot 15 to carry the rest of.
    amb_pair: (u8, u32),
    /// The climate as it was when sub-slot 18 last went out, for 29-35 to carry the rest of.
    climate: Climate,
    /// No frame since the link was last not `Up`: the next takes both of the above anew.
    rejoined: bool,
    slow_bus: SlowBus,
}

impl Hub {
    /// A hub just powered up, running as `unit` says, with firmware version `fw` (major, minor,
    /// patch): `Starting`, thresholds at their defaults.
    pub fn new(unit: UnitBlock, fw: [u8; 3]) -> Self {
        let default = Threshold { code: PD_THRESH_DEFAULT, default: true };
        Hub {
            unit,
            fw,
            link: Link::new(),
            parser: CommandParser::new(),
            pending: None,
            ack: Ack::default(),
            rejected: 0,
            lost_ticks: 0,
            thresholds: [default; 2],
            lever_default: true,
            debounce: Debounce::new(unit.lockout_in_force(), unit.lever_in_force()),
            seq: 0,
            nm_latch: 0,
            clip_latch: 0,
            reasons: [0; N_CH_MAX],
            adc_failed: false,
            refused: false,
            amb_pair: (0, 0),
            climate: Climate::NONE,
            rejoined: true,
            slow_bus: SlowBus { count: 0, mode: bus::NORMAL, seconds: 0 },
        }
    }

    /// The link's state.
    pub const fn state(&self) -> LinkState {
        self.link.state()
    }

    /// PD1's and PD2's thresholds as last set, for the DAC. In force, and so in sub-slots 11 and 12,
    /// only once the DAC has taken them ([`Housekeeping::pd_in_force`]).
    pub const fn thresholds(&self) -> [Threshold; 2] {
        self.thresholds
    }

    /// The last SLOW_BUS, for core 1.
    pub const fn slow_bus(&self) -> SlowBus {
        self.slow_bus
    }

    /// The lever's threshold and hysteresis in force (sub-slots 24, 25).
    pub const fn lever(&self) -> LeverThreshold {
        let t = self.debounce.lever();
        LeverThreshold { threshold: t.threshold, hysteresis: t.hysteresis, default: self.lever_default }
    }

    /// The last command's acknowledgement as sub-slot 13 sends it.
    pub const fn ack(&self) -> Ack {
        self.ack
    }

    /// The ADC failed the firmware's start-up check (Task 16): from now on channel 8 without a
    /// reading is "not measured", reason 5 (self-check failed), as the firmware sends channels
    /// 0-6 then. It lasts until the hub restarts, when the check runs again.
    pub fn adc_failed_self_check(&mut self) {
        self.adc_failed = true;
    }

    /// Whether the last [`Hub::on_tick`] refused its tick a frame by the link's rules: the link not
    /// `Up`, a doubled tick, or one out of step (§8.6, §8.7). `Watch` counts such a tick as answered.
    pub const fn refused(&self) -> bool {
        self.refused
    }

    /// Lost or doubled ticks counted, wrapping (sub-slot 22's low byte).
    pub const fn lost_ticks(&self) -> u8 {
        self.lost_ticks
    }

    /// One tick at `now_ns` (the byte as received): write the frame answering it into `out` and
    /// return its length, or return 0 when this tick is not framed (the link is not `Up`, or the
    /// tick is a break the hub does not frame). `samples` are channels 0-7 at this tick's sample
    /// instant; `clip_in` bit k sets channel k's clip flag (preflight F5a); `booth` is the lever's
    /// conversion, the button, the presence pins at the same instant and the two fault lines round it; `hk` is core
    /// 1's latest snapshot.
    pub fn on_tick(
        &mut self,
        now_ns: u64,
        tick: u8,
        samples: &[Sample; 8],
        clip_in: u8,
        booth: &BoothRaw,
        hk: &Housekeeping,
        out: &mut [u8; FRAME_MAX],
    ) -> usize {
        // The frame boundary: a command judged at the last tick takes effect now.
        if let Some(v) = self.pending.take() {
            self.apply(v);
        }
        let tick = Tick::from_byte(tick);
        self.refused = true;
        match self.link.on_tick(now_ns, tick.frame_lo) {
            TickEvent::NotUp { restart } => {
                self.rejoined = true;
                if restart {
                    self.parser.on_break();
                }
                return 0;
            }
            TickEvent::Break { lost } => {
                self.lost_ticks = self.lost_ticks.wrapping_add(lost);
                self.parser.on_break();
                return 0;
            }
            TickEvent::Frame { lost } => {
                if lost > 0 {
                    self.lost_ticks = self.lost_ticks.wrapping_add(lost);
                    self.parser.on_break();
                }
            }
        }
        self.refused = false;
        let len = self.build(tick.frame_lo, samples, clip_in, booth, hk, out);
        self.pending = self.parser.on_chunk(tick.chunk);
        len
    }

    /// The timer at `now_ns`: the idle byte due now, if any (only while not `Up`). Going `Down`
    /// discards a command in progress.
    pub fn on_timer(&mut self, now_ns: u64) -> Option<u8> {
        let was = self.link.state();
        let idle = self.link.on_timer(now_ns);
        if was == LinkState::Up && self.link.state() == LinkState::Down {
            self.parser.on_break();
        }
        idle
    }

    /// Carry out a verdict at a frame boundary, and acknowledge it.
    fn apply(&mut self, v: Verdict) {
        self.ack.record(&v);
        match v {
            Verdict::Accepted { cmd: Command::PdThresh { pd1, pd2 }, .. } => {
                self.thresholds = [Threshold { code: pd1, default: false }, Threshold { code: pd2, default: false }];
            }
            Verdict::Accepted { cmd: Command::LeverThresh { threshold, hysteresis }, .. } => {
                self.debounce.set_lever(LeverThresh { threshold, hysteresis });
                self.lever_default = false;
            }
            Verdict::Accepted { cmd: Command::SlowBus { mode, seconds }, .. } => {
                self.slow_bus = SlowBus { count: self.slow_bus.count.wrapping_add(1), mode, seconds };
            }
            Verdict::Accepted { cmd: Command::Ping, .. } => {}
            Verdict::Rejected { .. } => self.rejected = self.rejected.wrapping_add(1),
        }
    }

    /// The frame for this tick.
    fn build(
        &mut self,
        frame_lo: u8,
        samples: &[Sample; 8],
        clip_in: u8,
        booth: &BoothRaw,
        hk: &Housekeeping,
        out: &mut [u8; FRAME_MAX],
    ) -> usize {
        let digital = self.debounce.step(booth);
        let mut channels = [0i16; N_CH_MAX];
        let mut nm = 0u16;
        let mut clip = clip_in as u16;
        for k in 0..N_CH {
            let sample = if k < N_SAMPLED {
                match samples[k] {
                    Sample::Value(v) if k == TILT => Sample::Value(self.unit.tilt.apply(v)),
                    s => s,
                }
            } else {
                lever_sample(self.debounce.lever_not_measured(), booth.lever_code, self.adc_failed)
            };
            let w = to_wire(sample);
            channels[k] = w.code;
            clip |= (w.clip as u16) << k;
            if let Some(r) = w.nm {
                nm |= 1 << k;
                self.reasons[k] = r.code();
            }
        }
        self.nm_latch |= nm;
        self.clip_latch |= clip;

        let sub = self.seq;
        let rejoined = core::mem::take(&mut self.rejoined);
        if sub == 14 || rejoined {
            // Sub-slots 14 and 15 are one reading's two parts, whatever arrives between them.
            self.amb_pair = (hk.ambient.0, hk.ambient.1);
        }
        if sub == 18 || rejoined {
            self.climate = hk.climate;
        }
        let slow = slow_word(&self.slow_state(hk), sub);
        self.clear_sent_latches(sub);
        let frame = DataFrame {
            counter: sub,
            frame_lo,
            layout: Layout::Full,
            n_ch: N_CH as u8,
            channels,
            slow,
            digital,
        };
        let len = encode_frame(&frame, out);
        if len > 0 {
            self.seq = (self.seq + 1) & 0x3F;
        }
        len
    }

    /// Everything the slow word reports, as of this frame.
    fn slow_state(&self, hk: &Housekeeping) -> SlowState {
        let (amb_exponent, amb_mantissa) = self.amb_pair;
        SlowState {
            fw: self.fw,
            unit_id: self.unit.unit_id,
            tick_to_sample_ns: self.unit.tick_to_sample_ns,
            fir_delay_100ns: fir::group_delay_100ns(fir::R),
            bay_mv: hk.battery.bay_mv,
            power_bits: hk.battery.bits,
            charge_pct: hk.battery.charge_pct,
            temp_decic: hk.temp_decic,
            thresholds: hk.pd_in_force,
            ack: self.ack,
            amb_exponent,
            amb_mantissa,
            amb_conv: hk.ambient.2,
            booth_lockout_100us: self.debounce.lockout_100us(),
            nm_flags: self.nm_latch,
            clip_flags: self.clip_latch,
            reasons: self.reasons,
            lost_ticks: self.lost_ticks,
            rejected: self.rejected,
            phantom_100ua: hk.phantom_100ua,
            lever: self.lever(),
            climate: self.climate,
        }
    }

    /// Once a latch's sub-slot has gone out, it starts again (§8.7).
    fn clear_sent_latches(&mut self, sub: u8) {
        match sub {
            19 => {
                self.nm_latch &= 0xFF00;
                self.clip_latch &= 0xFF00;
            }
            26 => {
                self.nm_latch &= 0x00FF;
                self.clip_latch &= 0x00FF;
            }
            20 => self.reasons[0..4].fill(0),
            21 => self.reasons[4..8].fill(0),
            27 => self.reasons[8..12].fill(0),
            28 => self.reasons[12..16].fill(0),
            _ => {}
        }
    }
}

/// Channel 8's sample: the lever's code, or not measured with the debounce's cause as its reason:
/// 1 sensor absent (no plug seen), 2 sensor fault (plugged in, its cable or sensor faulty), 4 ADC fault (no conversion), or
/// 5 when there was none because the ADC failed its start-up check (`adc_failed`).
fn lever_sample(nm: Option<LeverNm>, code: Option<i16>, adc_failed: bool) -> Sample {
    let no_reading = if adc_failed { Reason::SelfCheck } else { Reason::AdcFault };
    match (nm, code) {
        (Some(LeverNm::Absent), _) => Sample::NotMeasured(Reason::Absent),
        (Some(LeverNm::SupplyFault), _) => Sample::NotMeasured(Reason::Fault),
        (Some(LeverNm::NoReading), _) | (None, None) => Sample::NotMeasured(no_reading),
        (None, Some(c)) => Sample::Value(c),
    }
}
