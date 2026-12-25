//! The real hub code against a simulated board: [`Rig`], one tick period at a time, and
//! [`run_session`], a whole session checked frame by frame.
//!
//! **The rig** holds the `xmultitap-core` [`Hub`] (core 0's frame builder) and [`Watch`] (core 1's
//! guard), and a [`SimBoard`], joined by a simulated line: the hub's bytes go out back to back at
//! 25 MBd (0.4 µs a byte, ARITH) from 1 µs after the tick that caused them, and reach the board
//! when their last bit does. Each tick period it delivers the ticks that reach the hub, calls the
//! hub's and `Watch`'s timers 2 µs and 12 µs into the period, and closes the board's period at the
//! next tick. These times are the simulation's choice, not the RP2350's: the sim proves logic, not
//! speed.
//!
//! **The session's truth** (preflight F4e): each channel's true input is the wire value of the
//! sample the simulated front end gave the hub (`to_wire`, after Call 7's clamp; Tilt after
//! the unit's calibration; the mics after decimation), and channel 8's is the lever's code, or the
//! sentinel where an independent model of §8.8's debounce (written here from the text, as
//! `tools/linkref.py` is, not from `xmultitap-link`) says the lever is not measured. The booth inputs'
//! truth is that model's word. The board shows, one frame period after the tick (the hub's fixed
//! frame latency), either the truth of the tick just closed, the previous tick's truth for at most
//! one period (the hold), or the sentinel on every channel with both inputs not measured. Anything
//! else is a plausible wrong value: the thing this repository exists to prevent.

use std::collections::{HashSet, VecDeque};

use xmultitap_core::battery::{Battery, BatteryReport, PROVISIONAL};
use xmultitap_core::fir::{Decimator, R};
use xmultitap_core::hub::{Housekeeping, Hub, PD_NOT_IN_FORCE, PD_THRESH_DEFAULT, SlowBus};
use xmultitap_core::link_state::{LinkState, Watch, WatchAction};
use xmultitap_core::sample::{Reason, Sample, to_wire};
use xmultitap_core::unit::UnitBlock;
use xmultitap_link::command::Command;
use xmultitap_link::consts::{FRAME_MAX, IDLE, N_CH, NOT_MEASURED};
use xmultitap_link::digital::{BoothRaw, Input, LeverThresh, read_inputs};
use xmultitap_link::frame::{DataFrame, FrameError, Layout, decode_frame};
use xmultitap_link::slow::{self, Ack, Climate, LeverThreshold, Switch, Threshold};

use crate::SplitMix;
use crate::board::{BYTE_NS, FRAME_NS, Faults, SimBoard};

/// The firmware version the simulated hub reports.
pub const SIM_FW: [u8; 3] = [0, 8, 0];
/// From a tick to its frame's first byte on the line (the simulation's choice).
pub const BUILD_NS: u64 = 1_000;
/// The timer calls in each period, ns after its tick.
pub const TIMER_AT_NS: [u64; 2] = [2_000, 12_000];
/// The sentinel band: an output at or below this is "not measured" at the NI (§11).
pub const SENTINEL_BAND_V: f64 = -4.90;
/// One code at the board's DAC, volts (§8.3).
pub const CODE_V: f64 = 5.0 / 32768.0;
/// A setting that differs from every one sent must be put right within this many frames: one
/// slow-word cycle for the read-back, then a resend (two ticks before it starts, 8 chunks at most,
/// one to take effect); preflight F3b's "64 + 7 frames plus the ack", with LEVER_THRESH's eighth
/// chunk and the rig's look-ahead of one tick.
pub const READBACK_BOUND_FRAMES: u64 = 64 + 2 + 8 + 1;

/// One tick's readings, as the hub's front end takes them at the sample instant.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct TickInput {
    pub samples: [Sample; 8],
    pub clip_in: u8,
    pub booth: BoothRaw,
    pub hk: Housekeeping,
}

impl TickInput {
    /// Every channel at 0 V, the lever at rest and the button open, both plugged in, a pack in bay
    /// A, the ambient sensor reading.
    pub fn quiet() -> Self {
        TickInput {
            samples: [
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(0),
                Sample::Value(100),
            ],
            clip_in: 0,
            booth: BoothRaw { lever_code: Some(0), button_pressed: false, present: [true, true], lever_ok: true, button_ok: true },
            hk: Housekeeping {
                battery: BatteryReport { bay_mv: [7400, 0], charge_pct: [0xFF, 0xFF], bits: 0b0011 },
                temp_decic: 250,
                ambient: (3, 0x1_2345, 4),
                // The rig's DAC writes over this (`SimDac`); a `Hub` fed directly reports it.
                pd_in_force: [PD_NOT_IN_FORCE; 2],
                phantom_100ua: [48, 48],
                usb: false,
                climate: CLIMATE,
            },
        }
    }
}

/// The booth: 22.1 degC, 44.8 %RH, the door closed, the spare switch open.
const CLIMATE: Climate = Climate {
    bus_mode: slow::bus::NORMAL,
    bus_seconds: 0,
    temp_centic: 2211,
    rh_centipct: 4483,
    air_count: 12,
    air_age_s: 0,
    air_reasons: [0; 2],
    switches: [
        Switch { state: slow::switch::CLOSED, reason: 0, openings: 3, count: 240 },
        Switch { state: slow::switch::OPEN, reason: 0, openings: 1, count: 120 },
    ],
};

/// One tick that reached the hub.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Delivered {
    /// The board tick it is (its time, a doubled copy included, rounded to its period).
    pub tick: u64,
    pub t: u64,
    pub byte: u8,
    /// The readings it was given, when core 0 ran.
    pub input: Option<TickInput>,
    /// The frame the hub wrote for it, read back by the host decoder; `None` when it framed none.
    pub frame: Option<Result<DataFrame, FrameError>>,
    /// The hub after the tick.
    pub ack: Ack,
    pub thresholds: [Threshold; 2],
    pub lever: LeverThreshold,
    pub slow_bus: SlowBus,
    pub state: LinkState,
    /// The board tick whose chunk closed the command that took effect at this tick, if one did
    /// (the ack's accepted count moved).
    pub accepted_from: Option<u64>,
}

/// One closed tick period.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Period {
    /// The board tick whose period this was.
    pub tick: u64,
    /// Ticks that reached the hub in it (a doubled tick gives two).
    pub delivered: [Option<Delivered>; 2],
    /// Frames and idle bytes put on the line in it.
    pub frames_sent: u32,
    pub idle_sent: u32,
    /// The most pressing thing `Watch` said in it.
    pub watch: WatchAction,
    /// The board at the period's end: its DACs (the frame answering this tick, a hold, or the
    /// sentinel) and the booth inputs it drives.
    pub out: [f64; 9],
    pub booth: [Input; 2],
}

impl Period {
    /// The frame the hub wrote for this tick, if it wrote one.
    pub fn frame(&self) -> Option<DataFrame> {
        self.delivered.iter().flatten().find_map(|d| d.frame.and_then(|r| r.ok()))
    }
}

/// The threshold DAC and core 1's part of it, as the hub sees them: what is set comes into force
/// `delay` ticks after it is set, if the DAC answers.
#[derive(Clone, Copy, Debug)]
pub struct SimDac {
    pub answers: bool,
    pub delay: u64,
    in_force: [Threshold; 2],
    /// The setting on its way, and the ticks left.
    coming: Option<([Threshold; 2], u64)>,
}

impl SimDac {
    fn new() -> Self {
        SimDac { answers: true, delay: 0, in_force: [PD_NOT_IN_FORCE; 2], coming: None }
    }

    /// Core 0's setting after a tick.
    fn set(&mut self, wanted: [Threshold; 2]) {
        if wanted == self.in_force {
            return;
        }
        let left = match self.coming {
            Some((w, left)) if w == wanted => left,
            _ => self.delay,
        };
        if left > 0 {
            self.coming = Some((wanted, left - 1));
            return;
        }
        self.coming = None;
        self.in_force = if self.answers { wanted } else { [PD_NOT_IN_FORCE; 2] };
    }
}

/// The hub, its guard and a board, joined by a line (see the module's description).
pub struct Rig {
    pub hub: Hub,
    pub board: SimBoard,
    pub watch: Watch,
    pub dac: SimDac,
    /// Core 0 has stopped: the hub's `on_tick` and `on_timer` are no longer called. Ticks still
    /// reach `Watch`.
    pub core0_stalled: bool,
    line: VecDeque<(u64, u8)>,
    line_free: u64,
    next: (u64, u8),
    /// The next board period to run.
    k: u64,
    /// The last tick whose chunk the hub read (the last one it framed).
    last_framed: Option<u64>,
}

impl Rig {
    /// A hub just powered up with `unit`, and a board with these faults; the hub's first idle byte
    /// goes out at time 0.
    pub fn new(unit: UnitBlock, seed: u64, faults: Faults) -> Self {
        let mut board = SimBoard::new(seed, faults);
        let next = board.next_tick();
        let mut rig = Rig {
            hub: Hub::new(unit, SIM_FW),
            board,
            watch: Watch::new(),
            dac: SimDac::new(),
            core0_stalled: false,
            line: VecDeque::new(),
            line_free: 0,
            next,
            k: 0,
            last_framed: None,
        };
        for t in [0, TIMER_AT_NS[0], TIMER_AT_NS[1]] {
            if let Some(b) = rig.hub.on_timer(t) {
                rig.put(t, &[b]);
            }
        }
        rig
    }

    /// The next board period to run.
    pub fn tick(&self) -> u64 {
        self.k
    }

    /// Restart the hub (power lost and back): a new `Hub` and `Watch`, the line idle.
    pub fn restart_hub(&mut self, unit: UnitBlock) {
        self.hub = Hub::new(unit, SIM_FW);
        self.watch = Watch::new();
        self.dac = SimDac { answers: self.dac.answers, delay: self.dac.delay, ..SimDac::new() };
        self.core0_stalled = false;
        self.last_framed = None;
    }

    /// Run one tick period: `input` gives the readings for each tick that reaches the hub (called
    /// with the tick's index and time).
    pub fn run_period(&mut self, mut input: impl FnMut(u64, u64) -> TickInput) -> Period {
        let k = self.k;
        let start = SimBoard::tick_ns(k);
        let end = SimBoard::tick_ns(k + 1);
        let mut period = Period {
            tick: k,
            delivered: [None; 2],
            frames_sent: 0,
            idle_sent: 0,
            watch: WatchAction::None,
            out: [0.0; 9],
            booth: [Input::NotMeasured; 2],
        };
        let mut timers = TIMER_AT_NS.map(|d| start + d).into_iter().peekable();
        let mut n_delivered = 0;
        loop {
            let tick_t = self.next.0;
            let timer_t = timers.peek().copied().unwrap_or(u64::MAX);
            let t = tick_t.min(timer_t);
            if t >= end {
                break;
            }
            self.deliver_through(t);
            if tick_t <= timer_t {
                let (t, byte) = self.next;
                self.next = self.board.next_tick();
                let d = self.on_tick(t, byte, &mut input, &mut period);
                if n_delivered < 2 {
                    period.delivered[n_delivered] = Some(d);
                }
                n_delivered += 1;
            } else {
                timers.next();
                self.on_timer(t, &mut period);
            }
        }
        self.deliver_through(end - 1);
        self.board.advance(end);
        period.out = self.board.outputs(end);
        period.booth = self.board.booth(end);
        self.k += 1;
        period
    }

    /// Run `n` periods with the same readings throughout.
    pub fn run_quiet(&mut self, n: u64) -> Vec<Period> {
        (0..n).map(|_| self.run_period(|_, _| TickInput::quiet())).collect()
    }

    fn on_tick(&mut self, t: u64, byte: u8, input: &mut impl FnMut(u64, u64) -> TickInput, period: &mut Period) -> Delivered {
        let tick = t / FRAME_NS - 1;
        self.watch.on_tick_seen(t);
        let mut d = Delivered {
            tick,
            t,
            byte,
            input: None,
            frame: None,
            ack: self.hub.ack(),
            thresholds: self.hub.thresholds(),
            lever: self.hub.lever(),
            slow_bus: self.hub.slow_bus(),
            state: self.hub.state(),
            accepted_from: None,
        };
        if self.core0_stalled {
            return d;
        }
        let mut i = input(tick, t);
        i.hk.pd_in_force = self.dac.in_force;
        let before = self.hub.ack().accepted;
        let mut out = [0u8; FRAME_MAX];
        let len = self.hub.on_tick(t, byte, &i.samples, i.clip_in, &i.booth, &i.hk, &mut out);
        self.dac.set(self.hub.thresholds());
        d.input = Some(i);
        d.ack = self.hub.ack();
        d.thresholds = self.hub.thresholds();
        d.lever = self.hub.lever();
        d.state = self.hub.state();
        if d.ack.accepted != before {
            d.accepted_from = self.last_framed;
        }
        if len > 0 || self.hub.refused() {
            self.watch.on_tick_answered(t);
        }
        if len > 0 {
            d.frame = Some(decode_frame(&out[..len]));
            self.put(t + BUILD_NS, &out[..len]);
            period.frames_sent += 1;
            self.last_framed = Some(tick);
        }
        d
    }

    fn on_timer(&mut self, t: u64, period: &mut Period) {
        if !self.core0_stalled {
            if let Some(b) = self.hub.on_timer(t) {
                self.put(t, &[b]);
                period.idle_sent += 1;
            }
        }
        let action = self.watch.poll(t);
        if action == WatchAction::SendIdle {
            self.put(t, &[IDLE]);
            period.idle_sent += 1;
        }
        period.watch = match (period.watch, action) {
            (WatchAction::SendIdle, _) | (_, WatchAction::SendIdle) => WatchAction::SendIdle,
            (WatchAction::StopFeedingWatchdog, _) | (_, WatchAction::StopFeedingWatchdog) => {
                WatchAction::StopFeedingWatchdog
            }
            _ => WatchAction::None,
        };
    }

    /// Put bytes on the line at `t`: back to back after whatever is still going out.
    fn put(&mut self, t: u64, bytes: &[u8]) {
        let mut at = t.max(self.line_free);
        for &b in bytes {
            at += BYTE_NS;
            self.line.push_back((at, b));
        }
        self.line_free = at;
    }

    /// Hand the board every byte whose last bit has arrived by `t`.
    fn deliver_through(&mut self, t: u64) {
        while let Some(&(at, b)) = self.line.front() {
            if at > t {
                break;
            }
            self.line.pop_front();
            self.board.receive(at, &[b]);
        }
    }
}

// ---------------------------------------------------------------------------------------------
// The independent model of the debounce (§8.8, §5.6), for the session's truth.

/// §8.8's debounce, written from the text frame by frame, as `tools/linkref.py`'s `debounce` is:
/// a cause seen in frame k holds an input not measured through frame k + N − 1; in the frame it
/// is measured again its state is its reading and a lockout starts; otherwise a reading that
/// differs from the state, N or more frames after the last transition, is a transition.
#[derive(Clone, Debug)]
pub struct DebounceModel {
    n: i64,
    frame: i64,
    last_cause: [i64; 2],
    lever_cause: Reason,
    state: [Option<bool>; 2],
    last_transition: [i64; 2],
    pressed: bool,
}

impl DebounceModel {
    /// For a lockout of `lockout_100us` (1-1000) × 0.1 ms, from a hub just started.
    pub fn new(lockout_100us: u16) -> Self {
        DebounceModel {
            n: 5 * lockout_100us as i64,
            frame: 0,
            last_cause: [-1, -1],
            lever_cause: Reason::Absent,
            state: [None, None],
            last_transition: [0, 0],
            pressed: false,
        }
    }

    /// One frame: the word, and channel 8's reason when the lever is not measured.
    pub fn step(&mut self, raw: &BoothRaw, lever: LeverThresh) -> (u16, Option<Reason>) {
        let f = self.frame;
        self.frame += 1;
        let mut nm: [Option<Reason>; 2] = [None, None];
        for k in 0..2 {
            let cause = if !raw.present[k] {
                Some(Reason::Absent)
            } else if ![raw.lever_ok, raw.button_ok][k] {
                Some(Reason::Fault)
            } else {
                None
            };
            if let Some(c) = cause {
                self.last_cause[k] = f;
                if k == 0 {
                    self.lever_cause = c;
                }
            }
            if f - self.last_cause[k] < self.n {
                nm[k] = Some(cause.unwrap_or(if k == 0 { self.lever_cause } else { Reason::Absent }));
            }
        }
        if nm[0].is_none() && raw.lever_code.is_none() {
            nm[0] = Some(Reason::AdcFault);
        }
        let mut word = 0u16;
        for k in 0..2 {
            if nm[k].is_some() {
                self.state[k] = None;
                if k == 0 {
                    self.pressed = false;
                }
                word |= 1 << (k + 8);
                continue;
            }
            let reading = if k == 0 {
                let code = raw.lever_code.unwrap_or(0) as i32;
                if code >= lever.threshold as i32 {
                    self.pressed = true;
                } else if code <= lever.threshold as i32 - lever.hysteresis as i32 {
                    self.pressed = false;
                }
                self.pressed
            } else {
                raw.button_pressed
            };
            match self.state[k] {
                None => {
                    self.state[k] = Some(reading);
                    self.last_transition[k] = f;
                }
                Some(s) if s != reading && f - self.last_transition[k] >= self.n => {
                    self.state[k] = Some(reading);
                    self.last_transition[k] = f;
                }
                Some(_) => {}
            }
            word |= (self.state[k] == Some(true)) as u16 * (1 << k);
        }
        (word, nm[0])
    }
}

// ---------------------------------------------------------------------------------------------
// The whole session.

/// What a session runs.
#[derive(Clone, Debug)]
pub struct SessionCfg {
    pub seed: u64,
    /// Tick periods to run.
    pub frames: u64,
    pub faults: Faults,
    pub unit: UnitBlock,
    /// PD_THRESH and LEVER_THRESH commands to send, spread over the session.
    pub pd_commands: u32,
    pub lever_commands: u32,
    /// Mics absent, ADC faults, the ambient sensor stale, the lever's reading missing.
    pub sensor_absences: bool,
    /// Mic bursts past full scale.
    pub mic_bursts: bool,
    /// The lever's position scripted (ramps, holds, wobble), button presses with bounce, short
    /// presses, plug pulls and supply faults.
    pub booth_script: bool,
    /// Keep every period in the report (for short sessions).
    pub keep_frames: bool,
}

impl SessionCfg {
    /// A clean session of `frames` periods: no faults, no commands, nothing scripted.
    pub fn new(seed: u64, frames: u64) -> Self {
        SessionCfg {
            seed,
            frames,
            faults: Faults::none(),
            unit: UnitBlock::DEFAULT,
            pd_commands: 0,
            lever_commands: 0,
            sensor_absences: false,
            mic_bursts: false,
            booth_script: false,
            keep_frames: false,
        }
    }
}

/// What a session found. `violations` must be empty; the counts show what was exercised.
#[derive(Clone, Debug, Default)]
pub struct SessionReport {
    /// The first violations found, each described (at most 20 kept), and how many in all.
    pub violations: Vec<String>,
    pub violation_count: u64,
    /// Periods compared, and how the board showed each.
    pub compared: u64,
    pub fresh: u64,
    pub held: u64,
    pub sentinel: u64,
    /// Frames the hub sent, and those carrying a clip flag in sub-slot 19.
    pub hub_frames: u64,
    pub clip_frames: u64,
    /// Frames sent with each channel not measured; with channel 8 not measured by reason 1, 2, 4.
    pub nm_frames: [u64; 9],
    pub lever_nm_by_reason: [u64; 3],
    /// Periods the board showed each input pressed, released or not measured: [lever, button].
    pub booth_pressed: [u64; 2],
    pub booth_released: [u64; 2],
    pub booth_nm: [u64; 2],
    /// Transmissions of each kind, and what became of them.
    pub pd_transmissions: u64,
    pub lever_transmissions: u64,
    pub applied_as_sent: u64,
    pub applied_corrupt: u64,
    pub phantom_acceptances: u64,
    /// The longest a setting differing from every one sent stayed in force, frames.
    pub longest_wrong_setting: u64,
    /// `Watch` asked for something other than `None`.
    pub watch_trips: u64,
    /// Periods the hub was `Down` at the end of.
    pub down_periods: u64,
    pub board: crate::board::BoardCounters,
    /// Every period, when the configuration asks.
    pub frames: Vec<Period>,
}

impl SessionReport {
    fn violation(&mut self, what: String) {
        self.violation_count += 1;
        if self.violations.len() < 20 {
            self.violations.push(what);
        }
    }
}

/// The simulated front end: each channel a known function of time.
struct Sensors {
    cfg: SessionCfg,
    rng: SplitMix,
    mics: [Decimator<R>; 2],
    battery: Battery,
    /// The lever setting last sent, which the lever's script is drawn around.
    lever: LeverThresh,
}

/// Channel 7's code while the ambient sensor reads.
const AMBIENT_CODE: i16 = 12_000;

impl Sensors {
    fn new(cfg: &SessionCfg) -> Self {
        Sensors {
            cfg: cfg.clone(),
            rng: SplitMix(cfg.seed ^ 0x5E45_0125),
            mics: [Decimator::new(), Decimator::new()],
            battery: Battery::new(&PROVISIONAL),
            lever: cfg.unit.lever_in_force(),
        }
    }

    fn input(&mut self, k: u64, t: u64) -> TickInput {
        let cfg = &self.cfg;
        let mut i = TickInput::quiet();
        let secs = t as f64 * 1e-9;
        let phase = |f: f64| (2.0 * std::f64::consts::PI * f * secs).sin();
        // Mics: R raw samples per frame, the last at the tick, through the real decimator.
        let burst = cfg.mic_bursts && k % 50_000 < 200 && k > 1_000;
        let mut clip_in = 0u8;
        for (m, freq) in [(0usize, 1_000.0), (1, 3_100.0)] {
            let amp = if burst { 60_000.0 } else { 8_000.0 };
            let raw: [i16; R] = core::array::from_fn(|j| {
                let tj = secs - (R - 1 - j) as f64 * 20e-6 / R as f64;
                let v = amp * (2.0 * std::f64::consts::PI * freq * tj).sin();
                v.round().clamp(i16::MIN as f64, i16::MAX as f64) as i16
            });
            let s = self.mics[m].push(raw);
            if self.mics[m].input_clipped() {
                clip_in |= 1 << m;
            }
            i.samples[m] = s;
        }
        i.clip_in = clip_in;
        i.samples[2] = Sample::Value((819.0 + 12_000.0 * (1.0 + phase(3.0))) as i16);
        i.samples[3] = Sample::Value((15_000.0 * phase(1.7)) as i16);
        i.samples[4] = Sample::Value((15_000.0 * phase(2.3)) as i16);
        i.samples[5] = Sample::Value(if (k / 3_000) % 2 == 0 { 13_107 } else { 200 });
        i.samples[6] = Sample::Value(if (k / 4_100) % 2 == 0 { 200 } else { 13_107 });
        i.samples[7] = Sample::Value(AMBIENT_CODE);
        let mut phantom = [48u8, 48];
        let mut lever_reading = true;
        if cfg.sensor_absences {
            if k % 200_000 >= 100_000 && k % 200_000 < 101_000 {
                i.samples[0] = Sample::NotMeasured(Reason::Absent);
                phantom[0] = 0;
            }
            if k % 230_000 >= 40_000 && k % 230_000 < 40_500 {
                i.samples[1] = Sample::NotMeasured(Reason::Phantom);
                phantom[1] = 90;
            }
            if k % 150_000 >= 70_000 && k % 150_000 < 72_000 {
                i.samples[7] = Sample::NotMeasured(Reason::Stale);
            }
            if k % 300_000 >= 120_000 && k % 300_000 < 120_050 {
                for s in &mut i.samples[..7] {
                    *s = Sample::NotMeasured(Reason::AdcFault);
                }
                lever_reading = false;
            }
            if self.rng.chance(1e-3) {
                lever_reading = false;
            }
        }
        i.booth = self.booth(k);
        if !lever_reading {
            i.booth.lever_code = None;
        }
        let report = self.battery.update([Some(7_400), Some(7_350)], [true, false], false);
        i.hk = Housekeeping {
            pd_in_force: [PD_NOT_IN_FORCE; 2],
            battery: report,
            temp_decic: 251,
            ambient: (3, 0x1_2345, 4),
            phantom_100ua: phantom,
            usb: false,
            climate: CLIMATE,
        };
        i
    }

    /// The lever's position and the button, by the frame's place in a 20,000-frame cycle.
    fn booth(&mut self, k: u64) -> BoothRaw {
        let mut b = BoothRaw { lever_code: Some(0), button_pressed: false, present: [true, true], lever_ok: true, button_ok: true };
        if !self.cfg.booth_script {
            return b;
        }
        let (t, h) = (self.lever.threshold as i32, self.lever.hysteresis as i32);
        let c = (k % 20_000) as i32;
        let pos: i32 = match c {
            0..2_000 => c * 32_767 / 2_000,
            2_000..4_000 => (4_000 - c) * 32_767 / 2_000,
            4_000..5_000 => t + 200,
            5_000..6_000 => t - h + 1, // inside the band: stays pressed
            6_000..7_000 => {
                if c % 2 == 0 {
                    t
                } else {
                    t - h
                }
            }
            7_000..8_000 => t - 1 + c % 2, // wobble across the threshold by one code
            8_000..9_000 => 0,
            15_500..17_500 => 32_000,
            _ => t + ((2 * h) as f64 * ((c as f64) * 0.003).sin()) as i32,
        };
        b.lever_code = Some(pos.clamp(-32_768, 32_767) as i16);
        // The button: a press with bounce at both ends, a short press, a press with the plug pulled.
        let bounce = |from: i32, at: i32| at >= from && at < from + 30 && (at - from) / 3 % 2 == 1;
        b.button_pressed = match c {
            10_000..12_000 => !bounce(10_000, c),
            12_000..12_030 => bounce(12_000, c),
            13_000..13_020 => true,
            14_000..14_100 => !bounce(14_000, c),
            14_900..15_800 => true,
            _ => false,
        };
        b.present[1] = !(15_000..15_500).contains(&c);
        b.present[0] = !(16_000..17_000).contains(&c);
        // Each input's own cable fault, apart and then together.
        b.lever_ok = !(18_000..18_300).contains(&c);
        b.button_ok = !(18_200..18_500).contains(&c);
        b
    }
}

/// A board output that is the sentinel band.
fn is_sentinel(v: f64) -> bool {
    v <= SENTINEL_BAND_V
}

/// One tick's truth: the codes the board should show and the inputs it should drive.
#[derive(Clone, Copy, Debug, PartialEq)]
struct Truth {
    codes: [i16; 9],
    inputs: [Input; 2],
}

impl Truth {
    /// Whether the board's outputs and inputs show this truth: each channel within one code of
    /// it (the true sentinel at or below −4.90 V), the inputs equal.
    fn shown(&self, out: &[f64; 9], booth: &[Input; 2]) -> bool {
        let channels = self.codes.iter().zip(out).all(|(&c, &v)| {
            if c == NOT_MEASURED { is_sentinel(v) } else { (v - c as f64 * CODE_V).abs() <= CODE_V * 1.000_001 }
        });
        channels && *booth == self.inputs
    }
}

/// How the board showed one period.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Shown {
    Fresh,
    Held,
    Sentinel,
}

/// The command bookkeeping of a session.
#[derive(Default)]
struct Commands {
    /// Transmissions already noted.
    seen: usize,
    matched: HashSet<usize>,
    pd_sent: HashSet<(u16, u16)>,
    lever_sent: HashSet<(u16, u16)>,
    pd_wrong_since: Option<u64>,
    lever_wrong_since: Option<u64>,
}

/// Run a whole session (see the module's description) and check it frame by frame.
pub fn run_session(cfg: &SessionCfg) -> SessionReport {
    let mut report = SessionReport::default();
    let mut rig = Rig::new(cfg.unit, cfg.seed, cfg.faults.clone());
    let mut sensors = Sensors::new(cfg);
    let mut model = DebounceModel::new(cfg.unit.lockout_in_force());
    let mut cmds = Commands::default();
    let mut rng = SplitMix(cfg.seed ^ 0xC0_77A2D5);
    let mut truths: [Option<Truth>; 2] = [None, None];
    let mut last_shown = Shown::Sentinel;
    let mut expect_counter: Option<u8> = None;
    let warmup = 1_000u64;
    let span = cfg.frames.saturating_sub(2 * warmup).max(1);
    let pd_every = (cfg.pd_commands > 0).then(|| span / cfg.pd_commands as u64);
    let lever_every = (cfg.lever_commands > 0).then(|| span / cfg.lever_commands as u64);

    for k in 0..cfg.frames {
        // The board is asked to send its commands (wl-xcon's settings, through the CM5).
        if k >= warmup && k < warmup + span {
            let j = k - warmup;
            if pd_every.is_some_and(|e| j % e == 0 && j / e < cfg.pd_commands as u64) {
                let pd = (rng.below(4096) as u16, rng.below(4096) as u16);
                rig.board.send(Command::PdThresh { pd1: pd.0, pd2: pd.1 });
            }
            if lever_every.is_some_and(|e| (j + e / 2) % e == 0 && (j + e / 2) / e <= cfg.lever_commands as u64) {
                let t = 12_000 + rng.below(8_000) as u16;
                let h = 500 + rng.below(2_500) as u16;
                rig.board.send(Command::LeverThresh { threshold: t, hysteresis: h });
                sensors.lever = LeverThresh { threshold: t, hysteresis: h };
            }
        }
        let period = rig.run_period(|k, t| sensors.input(k, t));
        record_sent(&rig, &mut cmds, &mut report);

        // The hub's own frames, against the inputs it was given.
        let mut truth = None;
        for d in period.delivered.iter().flatten() {
            check_acceptance(d, &rig, &mut cmds, &mut report);
            check_settings(d, &mut cmds, &mut report);
            let (Some(i), Some(frame)) = (d.input, d.frame) else {
                continue;
            };
            let f = match frame {
                Ok(f) => f,
                Err(e) => {
                    report.violation(format!("tick {k}: the hub's frame does not decode: {e:?}"));
                    continue;
                }
            };
            report.hub_frames += 1;
            if f.layout != Layout::Full || f.n_ch as usize != N_CH || f.frame_lo != (d.tick & 3) as u8 {
                report.violation(format!("tick {k}: frame layout {:?}, n_ch {}, frame_lo {}", f.layout, f.n_ch, f.frame_lo));
            }
            if expect_counter.is_some_and(|c| c != f.counter) {
                report.violation(format!("tick {k}: seq counter {} after {:?}", f.counter, expect_counter));
            }
            expect_counter = Some((f.counter + 1) & 63);
            let lever = LeverThresh { threshold: d.lever.threshold, hysteresis: d.lever.hysteresis };
            let (word, lever_nm) = model.step(&i.booth, lever);
            let t = truth_of(&i, cfg, word, lever_nm);
            if f.channels[..N_CH] != t.codes {
                report.violation(format!("tick {k}: channels {:?}, truth {:?}", &f.channels[..N_CH], t.codes));
            }
            if f.digital != word {
                report.violation(format!("tick {k}: digital word {:#06x}, the model's {word:#06x}", f.digital));
            }
            if f.counter == 19 && f.slow >> 8 != 0 {
                report.clip_frames += 1;
            }
            for (c, &code) in f.channels[..N_CH].iter().enumerate() {
                report.nm_frames[c] += (code == NOT_MEASURED) as u64;
            }
            match lever_nm {
                Some(Reason::Absent) => report.lever_nm_by_reason[0] += 1,
                Some(Reason::Fault) => report.lever_nm_by_reason[1] += 1,
                Some(Reason::AdcFault) => report.lever_nm_by_reason[2] += 1,
                _ => {}
            }
            truth = Some(t);
        }
        if rig.watch.stalled() || period.watch != WatchAction::None {
            report.watch_trips += 1;
        }
        if rig.hub.state() == LinkState::Down {
            report.down_periods += 1;
        }

        // The board, one frame period after the tick: fresh, held once, or the sentinel.
        truths = [truths[1], truth];
        let fresh = truths[1].is_some_and(|t| t.shown(&period.out, &period.booth));
        let held = last_shown == Shown::Fresh && truths[0].is_some_and(|t| t.shown(&period.out, &period.booth));
        let sentinel = period.out.iter().all(|&v| is_sentinel(v)) && period.booth == [Input::NotMeasured; 2];
        let shown = if fresh {
            Shown::Fresh
        } else if held {
            Shown::Held
        } else if sentinel {
            Shown::Sentinel
        } else {
            report.violation(format!(
                "tick {k}: the board shows {:?} {:?}; truth {:?}, before it {:?}",
                period.out, period.booth, truths[1], truths[0]
            ));
            Shown::Sentinel
        };
        report.compared += 1;
        match shown {
            Shown::Fresh => report.fresh += 1,
            Shown::Held => report.held += 1,
            Shown::Sentinel => report.sentinel += 1,
        }
        last_shown = shown;
        for (j, b) in period.booth.iter().enumerate() {
            match b {
                Input::Pressed => report.booth_pressed[j] += 1,
                Input::Released => report.booth_released[j] += 1,
                Input::NotMeasured => report.booth_nm[j] += 1,
            }
        }
        if cfg.keep_frames {
            report.frames.push(period);
        }
    }

    // At the end the last setting sent of each kind is in force, set by command.
    let pd_last = rig.board.transmissions().iter().rev().find_map(|t| match t.cmd {
        Command::PdThresh { pd1, pd2 } => Some((pd1, pd2)),
        _ => None,
    });
    if let Some((pd1, pd2)) = pd_last {
        let want = [Threshold { code: pd1, default: false }, Threshold { code: pd2, default: false }];
        if rig.hub.thresholds() != want && !rig.board.busy() {
            report.violation(format!("at the end PD thresholds {:?}, last sent {:?}", rig.hub.thresholds(), want));
        }
    }
    let lever_last = rig.board.transmissions().iter().rev().find_map(|t| match t.cmd {
        Command::LeverThresh { threshold, hysteresis } => Some((threshold, hysteresis)),
        _ => None,
    });
    if let Some((threshold, hysteresis)) = lever_last {
        let l = rig.hub.lever();
        if (l.threshold, l.hysteresis, l.default) != (threshold, hysteresis, false) && !rig.board.busy() {
            report.violation(format!("at the end the lever setting {l:?}, last sent {:?}", (threshold, hysteresis)));
        }
    }
    report.board = rig.board.counters();
    report
}

/// The truth of one framed tick: the wire values of its readings, channel 8 per the model.
fn truth_of(i: &TickInput, cfg: &SessionCfg, word: u16, lever_nm: Option<Reason>) -> Truth {
    let mut codes = [0i16; 9];
    for (c, code) in codes.iter_mut().enumerate().take(8) {
        let s = match i.samples[c] {
            Sample::Value(v) if c == 2 => Sample::Value(cfg.unit.tilt.apply(v)),
            s => s,
        };
        *code = to_wire(s).code;
    }
    codes[8] = match (lever_nm, i.booth.lever_code) {
        (Some(_), _) | (None, None) => NOT_MEASURED,
        (None, Some(v)) => to_wire(Sample::Value(v)).code,
    };
    Truth { codes, inputs: read_inputs(word) }
}

/// Note each new transmission's values as sent.
fn record_sent(rig: &Rig, cmds: &mut Commands, report: &mut SessionReport) {
    for t in &rig.board.transmissions()[cmds.seen..] {
        match t.cmd {
            Command::PdThresh { pd1, pd2 } => {
                report.pd_transmissions += 1;
                cmds.pd_sent.insert((pd1, pd2));
            }
            Command::LeverThresh { threshold, hysteresis } => {
                report.lever_transmissions += 1;
                cmds.lever_sent.insert((threshold, hysteresis));
            }
            Command::SlowBus { .. } | Command::Ping => {}
        }
    }
    cmds.seen = rig.board.transmissions().len();
}

/// A command took effect at this tick: it came from one transmission, once.
fn check_acceptance(d: &Delivered, rig: &Rig, cmds: &mut Commands, report: &mut SessionReport) {
    let Some(j) = d.accepted_from else { return };
    let found = rig.board.transmissions().iter().enumerate().find(|(_, t)| t.first_tick <= j && j <= t.closing_tick);
    let Some((idx, t)) = found else {
        report.phantom_acceptances += 1;
        return;
    };
    if !cmds.matched.insert(idx) {
        report.violation(format!("tick {}: transmission {idx} ({:?}) applied a second time", d.tick, t.cmd));
        return;
    }
    let as_sent = d.ack.opcode == t.cmd.opcode()
        && match t.cmd {
            Command::PdThresh { pd1, pd2 } => d.thresholds.map(|x| (x.code, x.default)) == [(pd1, false), (pd2, false)],
            Command::LeverThresh { threshold, hysteresis } => {
                (d.lever.threshold, d.lever.hysteresis, d.lever.default) == (threshold, hysteresis, false)
            }
            Command::SlowBus { mode, seconds } => (d.slow_bus.mode, d.slow_bus.seconds) == (mode, seconds),
            Command::Ping => true,
        };
    if as_sent {
        report.applied_as_sent += 1;
    } else {
        report.applied_corrupt += 1;
    }
}

/// The settings in force equal one sent, or are put right within `READBACK_BOUND_FRAMES`.
fn check_settings(d: &Delivered, cmds: &mut Commands, report: &mut SessionReport) {
    let pd = d.thresholds;
    let pd_ok = if pd[0].default || pd[1].default {
        pd == [Threshold { code: PD_THRESH_DEFAULT, default: true }; 2]
    } else {
        cmds.pd_sent.contains(&(pd[0].code, pd[1].code))
    };
    let l = d.lever;
    let lever_ok = l.default || cmds.lever_sent.contains(&(l.threshold, l.hysteresis));
    for (ok, since, what) in [(pd_ok, &mut cmds.pd_wrong_since, "PD"), (lever_ok, &mut cmds.lever_wrong_since, "lever")] {
        if ok {
            if let Some(s) = since.take() {
                report.longest_wrong_setting = report.longest_wrong_setting.max(d.tick - s);
            }
        } else {
            let s = *since.get_or_insert(d.tick);
            if d.tick - s == READBACK_BOUND_FRAMES + 1 {
                report.violation(format!("tick {}: the {what} setting in force was sent by no one for {} frames", d.tick, d.tick - s));
            }
        }
    }
}
