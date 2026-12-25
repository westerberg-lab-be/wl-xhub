//! `SimBoard`: wl-sync's board as the design's §8 says it behaves, for host tests. It is a model
//! of the rules, not of wl-sync's firmware, which is wl-sync's to write.
//!
//! - **Ticks** (§8.1, §8.2): board tick k at [`SimBoard::tick_ns`]`(k)`, carrying `frame_lo` =
//!   k mod 4 and one command chunk. [`Faults`] act on the way to the hub: a tick dropped, doubled
//!   (a second copy 0.4 µs later, one byte time), one bit flipped, or lost in a gap (the clock
//!   fiber dark). The board's own clock never stops.
//! - **Frames** (§8.3, §8.7): bytes go through the link crate's `FrameReceiver`, the host decoder
//!   the golden files pin. A frame answers tick k when it is valid, its `seq` carries k's
//!   `frame_lo`, and it arrives before tick k + 1. **`bad_frames` is per tick:** one count for each
//!   tick whose answering frame did not arrive valid, with the reason of the period's last failure
//!   (§8.7).
//! - **Outputs** (§8.3): the DACs are written once per tick period, at the next tick, from the
//!   frame answering it. A period without one holds the last good frame for at most one frame,
//!   then every channel is the −5.0 V sentinel until a good frame. `0x8000` is −5.0 V; every other
//!   code is clamped at −4.75 V; a frame with `n_ch` = 8 leaves channel 8, the lever's analog line,
//!   at −5.0 V. No byte for 0.5 ms puts every channel at −5.0 V (the board's hardware, "within
//!   5 ms"; here at once).
//! - **The booth inputs** (§8.8): `read_inputs` on the digital word of the frame shown, under the
//!   same hold-one-frame rule; `NotMeasured` past it, with no byte for 0.5 ms, and before the first
//!   frame. Reserved bits are ignored and counted per tick in `unknown_inputs`, never in
//!   `bad_frames`.
//! - **Layouts** (§8.3): byte 2's flag is parsed; a `10` frame carries the slow word only, an `11`
//!   frame the digital word only. The inputs come from the last frame that carried them, read as
//!   current for one period after it (the fallback's 40 µs).
//! - **The read-back** (§8.7, preflight F3): after sending PD_THRESH or LEVER_THRESH, the board
//!   waits for sub-slot 13 and the setting's sub-slots (11-12, or 24-25) from frames answering
//!   ticks after the command could take effect, then compares them, bit 15 included, with what it
//!   sent, and checks the accepted count advanced by one; otherwise it resends. While nothing is in
//!   flight it compares every fresh 11-12 and 24-25 with the last pair it sent and resends on a
//!   mismatch (a hub restarted shows its default flag). One command is in flight at a time.
//!   A SLOW_BUS (v1.3) is resent until its acknowledgment shows it, and never kept in force: it ends by
//!   itself.
//! - **The version** (§8.8): a hub is read whose sub-slot 0 states major 1 and a minor of 2 or more. Before
//!   sub-slot 0 has come, and while the hub states another version, every output is the sentinel and the
//!   inputs are not measured, as wl-sync's board will do; such a frame is still a good frame.
//!
//! Host-only: it allocates, and its clock is the simulation's.

use std::collections::VecDeque;

use xmultitap_link::command::{Command, encode_command};
use xmultitap_link::consts::{CHUNK_FLAG, N_CH, NOT_MEASURED, version_accepted};
use xmultitap_link::digital::{Input, read_inputs, unknown_bits};
use xmultitap_link::frame::{DataFrame, FrameError, FrameReceiver};

use crate::SplitMix;

/// One frame period, ns (§8.1).
pub const FRAME_NS: u64 = 20_000;
/// One byte on the wire at 25 MBd, 8N1: 10 bits of 40 ns (§8, ARITH).
pub const BYTE_NS: u64 = 400;
/// The sentinel, volts (§8.3).
pub const SENTINEL_V: f64 = -5.0;
/// The board's clamp for a real sample, volts (§8.3).
pub const CLAMP_V: f64 = -4.75;
/// No byte (no rising edge) for this long and every output is the sentinel (§8.3).
pub const NO_EDGE_NS: u64 = 500_000;
/// Periods without a good frame after which the board calls the link down.
pub const DOWN_PERIODS: u64 = 5;
/// The bytes of a frame of nine channels, over which `flip_frame_bit` is spread.
const FRAME_BYTES: f64 = 27.0;

/// What goes wrong on the fibers. Probabilities are per tick for the tick faults and per frame
/// for `flip_frame_bit` (applied per byte received, as that chance over a frame's 27 bytes).
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Faults {
    pub drop_tick: f64,
    pub double_tick: f64,
    pub flip_tick_bit: f64,
    pub flip_frame_bit: f64,
    /// Board time ranges `[start, end)` in ns in which no tick reaches the hub.
    pub gaps: Vec<(u64, u64)>,
}

impl Faults {
    /// A clean link.
    pub fn none() -> Self {
        Faults::default()
    }
}

/// Why a tick's answering frame did not arrive valid (§8.7's reason codes, those the simulation
/// can make: it has no bit-level line, so no framing or stop-bit errors).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BadReason {
    Crc,
    /// `n_ch` outside 8-16, or a bad layout flag, handled like a CRC failure (§8.3).
    Nch,
    FrameLo,
    NoFrame,
}

/// The board's counts.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct BoardCounters {
    /// Tick periods closed.
    pub periods: u64,
    /// Periods whose answering frame arrived valid.
    pub good_frames: u64,
    /// Periods whose answering frame did not (§8.7: at most one a tick).
    pub bad_frames: u64,
    /// `bad_frames` by reason: CRC, n_ch or layout, frame_lo, no frame.
    pub bad_crc: u64,
    pub bad_nch: u64,
    pub bad_frame_lo: u64,
    pub no_frame: u64,
    /// Good frames not used: the hub's version is not one this board reads, or not yet stated (§8.8).
    pub not_read: u64,
    /// Periods that showed the last good frame again (the hold).
    pub held: u64,
    /// Periods whose answering frame had a reserved digital bit set (§8.8).
    pub unknown_inputs: u64,
    /// The receiver's failed sync candidates (a diagnostic, never a bad-frame count).
    pub resync_candidates: u64,
    /// Command transmissions, first sends and resends.
    pub transmissions: u64,
    /// Resends made by the read-back.
    pub resends: u64,
    /// Ticks the faults kept from the hub (dropped, or in a gap).
    pub ticks_lost: u64,
}

/// One transmission of a command: its chunks went out on ticks `first_tick` to `closing_tick` − 1,
/// and the idle chunk closing it on `closing_tick`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Transmission {
    pub cmd: Command,
    pub first_tick: u64,
    pub closing_tick: u64,
    pub resend: bool,
}

/// What the DACs show.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Shown {
    /// Nothing yet, or the sentinel.
    Sentinel,
    /// The frame answering the period just closed.
    Fresh(DataFrame),
    /// The last good frame again, for one period.
    Held(DataFrame),
}

/// The board's state as of a moment (see `SimBoard::view`).
#[derive(Clone, Copy, Debug)]
struct View {
    shown: Shown,
    digital: Option<(u16, u64)>,
    last_good: Option<u64>,
    /// The last tick period closed.
    closed: Option<u64>,
}

/// The command in flight, awaiting its read-back.
#[derive(Clone, Copy, Debug)]
struct InFlight {
    cmd: Command,
    closing_tick: u64,
    /// Sub-slot 13's accepted count before it was sent, if known.
    count_before: Option<u8>,
}

/// The read-back compares the setting's sub-slots with this and sub-slot 13.
const ACK_SUB: usize = 13;
const PD_SUBS: [usize; 2] = [11, 12];
const LEVER_SUBS: [usize; 2] = [24, 25];
const DEFAULT_BIT: u16 = 0x8000;

/// wl-sync's board, as §8 describes it (see the module's description).
pub struct SimBoard {
    rng: SplitMix,
    /// The faults in force; a test may change them between calls.
    pub faults: Faults,
    /// The next tick to emit.
    next_k: u64,
    /// A doubled tick still to deliver.
    pending_dup: Option<(u64, u8)>,
    chunks: VecDeque<u8>,
    requests: VecDeque<(Command, bool)>,
    in_flight: Option<InFlight>,
    corrupt_next: Option<[u8; 8]>,
    transmissions: Vec<Transmission>,
    pd_want: Option<(u16, u16)>,
    lever_want: Option<(u16, u16)>,
    receiver: FrameReceiver,
    /// The tick period now open (tick k's, until tick k + 1), once the first tick has come.
    open: Option<u64>,
    period_frame: Option<DataFrame>,
    period_fail: Option<BadReason>,
    shown: Shown,
    /// The last digital word received, and the period of the frame that carried it.
    digital: Option<(u16, u64)>,
    last_byte_ns: Option<u64>,
    /// The last good frame's period.
    /// The last version stated is one this board reads (§8.8); false until one is.
    version_ok: bool,
    last_good: Option<u64>,
    words: [u16; 64],
    word_period: [Option<u64>; 64],
    counters: BoardCounters,
}

impl SimBoard {
    /// A board powered up at time 0, its first tick at `tick_ns(0)`.
    pub fn new(seed: u64, faults: Faults) -> Self {
        SimBoard {
            rng: SplitMix(seed),
            faults,
            next_k: 0,
            pending_dup: None,
            chunks: VecDeque::new(),
            requests: VecDeque::new(),
            in_flight: None,
            corrupt_next: None,
            transmissions: Vec::new(),
            pd_want: None,
            lever_want: None,
            receiver: FrameReceiver::new(),
            open: None,
            period_frame: None,
            period_fail: None,
            shown: Shown::Sentinel,
            digital: None,
            last_byte_ns: None,
            version_ok: false,
            last_good: None,
            words: [0; 64],
            word_period: [None; 64],
            counters: BoardCounters::default(),
        }
    }

    /// Board tick `k`'s time, ns: one frame period after power-up, then every frame period.
    pub const fn tick_ns(k: u64) -> u64 {
        (k + 1) * FRAME_NS
    }

    /// The next tick that reaches the hub: its time and its byte as received. Ticks the faults
    /// keep from the hub are emitted (their chunks are spent) and skipped. Choosing a tick's chunk
    /// does not close any tick period: that is `advance`'s, by time, so a caller may ask for the
    /// next tick before delivering the bytes that arrive ahead of it.
    pub fn next_tick(&mut self) -> (u64, u8) {
        if let Some(dup) = self.pending_dup.take() {
            return dup;
        }
        loop {
            let k = self.next_k;
            self.next_k += 1;
            let t = Self::tick_ns(k);
            let byte = ((k & 3) as u8) << 6 | self.next_chunk(k);
            let in_gap = self.faults.gaps.iter().any(|&(a, b)| a <= t && t < b);
            if in_gap || self.rng.chance(self.faults.drop_tick) {
                self.counters.ticks_lost += 1;
                continue;
            }
            let byte = if self.rng.chance(self.faults.flip_tick_bit) { byte ^ 1 << self.rng.below(8) } else { byte };
            if self.rng.chance(self.faults.double_tick) {
                self.pending_dup = Some((t + BYTE_NS, byte));
            }
            return (t, byte);
        }
    }

    /// Ask the board to send `c` (as wl-xcon does through the CM5): queued, sent when nothing is
    /// in flight, then read back.
    pub fn send(&mut self, c: Command) {
        match c {
            Command::PdThresh { pd1, pd2 } => self.pd_want = Some((pd1, pd2)),
            Command::LeverThresh { threshold, hysteresis } => self.lever_want = Some((threshold, hysteresis)),
            Command::SlowBus { .. } | Command::Ping => {}
        }
        self.requests.push_back((c, false));
    }

    /// XOR these masks into the chunks of the next command transmitted (a test's way to make an
    /// error the check cannot see, §8.7).
    pub fn corrupt_next(&mut self, xor: [u8; 8]) {
        self.corrupt_next = Some(xor);
    }

    /// Bytes from the hub, all arriving at `now_ns`.
    pub fn receive(&mut self, now_ns: u64, bytes: &[u8]) {
        self.advance(now_ns);
        for &b in bytes {
            let b = if self.rng.chance(self.faults.flip_frame_bit / FRAME_BYTES) { b ^ 1 << self.rng.below(8) } else { b };
            self.last_byte_ns = Some(now_ns);
            if let Some(r) = self.receiver.push(b) {
                self.take(r);
                while let Some(r) = self.receiver.poll() {
                    self.take(r);
                }
            }
        }
        self.counters.resync_candidates = self.receiver.resync_candidates() as u64;
    }

    /// Close every tick period that has ended by `now_ns`.
    pub fn advance(&mut self, now_ns: u64) {
        loop {
            let next = match self.open {
                None => 0,
                Some(k) => k + 1,
            };
            if Self::tick_ns(next) > now_ns {
                return;
            }
            if let Some(k) = self.open {
                self.close(k);
            }
            self.open = Some(next);
        }
    }

    /// The DAC outputs, volts, at `now_ns`: channels 0-8, 8 being the lever's analog line.
    /// Periods that have ended by `now_ns` but that `advance` has not yet closed are judged as
    /// `advance` would judge them.
    pub fn outputs(&self, now_ns: u64) -> [f64; 9] {
        let mut v = [SENTINEL_V; 9];
        let view = self.view(now_ns);
        if self.no_edge(now_ns) {
            return v;
        }
        if let Shown::Fresh(f) | Shown::Held(f) = view.shown {
            for (k, out) in v.iter_mut().enumerate() {
                if k < f.n_ch as usize {
                    *out = volts(f.channels[k]);
                }
            }
        }
        v
    }

    /// The lever and the button as the board drives them at `now_ns` (§8.8).
    pub fn booth(&self, now_ns: u64) -> [Input; 2] {
        let view = self.view(now_ns);
        if self.no_edge(now_ns) || view.shown == Shown::Sentinel {
            return [Input::NotMeasured; 2];
        }
        match (view.digital, view.closed) {
            (Some((word, at)), Some(p)) if p - at <= 1 => read_inputs(word),
            _ => [Input::NotMeasured; 2],
        }
    }

    /// Whether the board sees the link up at `now_ns`: a byte within 0.5 ms and a good frame in
    /// the last five tick periods ("idle and no frames" is down).
    pub fn link_up(&self, now_ns: u64) -> bool {
        let view = self.view(now_ns);
        match (view.last_good, view.closed) {
            (Some(g), Some(p)) => !self.no_edge(now_ns) && p - g < DOWN_PERIODS,
            _ => false,
        }
    }

    /// The board's counts (as of the last call that advanced it).
    pub fn counters(&self) -> BoardCounters {
        self.counters
    }

    /// Every command transmission so far.
    pub fn transmissions(&self) -> &[Transmission] {
        &self.transmissions
    }

    /// The board's latest reading of each slow-word sub-slot (0 where none has come yet).
    pub fn slow_words(&self) -> [u16; 64] {
        self.words
    }

    /// Whether a command is queued, being sent or awaiting its read-back.
    pub fn busy(&self) -> bool {
        self.in_flight.is_some() || !self.requests.is_empty() || !self.chunks.is_empty()
    }

    // ---- internals ----

    fn no_edge(&self, now_ns: u64) -> bool {
        self.last_byte_ns.is_none_or(|t| now_ns.saturating_sub(t) > NO_EDGE_NS)
    }

    /// The DACs' state at `now_ns`: the periods `advance` has closed, and those ended by `now_ns`
    /// closed in a copy by the same rules.
    fn view(&self, now_ns: u64) -> View {
        let mut view = View { shown: self.shown, digital: self.digital, last_good: self.last_good, closed: None };
        let Some(open) = self.open else { return view };
        view.closed = open.checked_sub(1);
        if Self::tick_ns(open + 1) <= now_ns {
            // The open period has ended: its frame, if any, then periods with none.
            let frame = self.period_frame;
            if let Some(f) = frame {
                view.last_good = Some(open);
                if f.layout.has_digital() {
                    view.digital = Some((f.digital, open));
                }
            }
            view.shown = if self.version_ok { next_shown(view.shown, frame) } else { Shown::Sentinel };
            // Period k closes at tick_ns(k + 1) = (k + 2) frame periods.
            let last = now_ns / FRAME_NS - 2;
            if last > open {
                view.shown = next_shown(view.shown, None);
                if last > open + 1 {
                    view.shown = Shown::Sentinel;
                }
            }
            view.closed = Some(last);
        }
        view
    }

    /// One result from the receiver.
    fn take(&mut self, r: Result<DataFrame, FrameError>) {
        let Some(k) = self.open else { return };
        match r {
            Ok(f) if f.frame_lo == (k & 3) as u8 => {
                if f.layout.has_slow() && f.counter == 0 {
                    self.version_ok = version_accepted((f.slow >> 8) as u8);
                }
                self.period_frame = Some(f);
            }
            Ok(_) => self.period_fail = Some(BadReason::FrameLo),
            Err(FrameError::BadCrc { .. }) => self.period_fail = Some(BadReason::Crc),
            Err(FrameError::BadNch(_) | FrameError::BadLayout(_)) => self.period_fail = Some(BadReason::Nch),
            Err(FrameError::NoSync | FrameError::Short) => {}
        }
    }

    /// Close tick period `k`: the DACs take the frame answering it, or hold, or the sentinel.
    fn close(&mut self, k: u64) {
        self.counters.periods += 1;
        let frame = self.period_frame.take();
        let fail = self.period_fail.take();
        match frame {
            Some(f) => {
                self.counters.good_frames += 1;
                self.last_good = Some(k);
                if unknown_bits(f.digital) != 0 {
                    self.counters.unknown_inputs += 1;
                }
                self.counters.not_read += !self.version_ok as u64;
                if f.layout.has_digital() {
                    self.digital = Some((f.digital, k));
                }
                if f.layout.has_slow() && self.version_ok {
                    let sub = f.counter as usize & 63;
                    self.words[sub] = f.slow;
                    self.word_period[sub] = Some(k);
                    self.read_back(sub);
                }
            }
            None => {
                self.counters.bad_frames += 1;
                match fail.unwrap_or(BadReason::NoFrame) {
                    BadReason::Crc => self.counters.bad_crc += 1,
                    BadReason::Nch => self.counters.bad_nch += 1,
                    BadReason::FrameLo => self.counters.bad_frame_lo += 1,
                    BadReason::NoFrame => self.counters.no_frame += 1,
                }
            }
        }
        self.shown = if self.version_ok { next_shown(self.shown, frame) } else { Shown::Sentinel };
        if matches!(self.shown, Shown::Held(_)) {
            self.counters.held += 1;
        }
    }

    /// The chunk for tick `k`: the next of a command, or idle. A new command starts only after an
    /// idle chunk and when nothing is in flight.
    fn next_chunk(&mut self, k: u64) -> u8 {
        if self.chunks.is_empty() && self.in_flight.is_none() {
            if let Some((cmd, resend)) = self.requests.pop_front() {
                let mut buf = [0u8; 8];
                let n = encode_command(cmd, &mut buf);
                assert!(n > 0, "the board never sends {cmd:?}: a value too wide for its field");
                if let Some(xor) = self.corrupt_next.take() {
                    for (c, x) in buf[..n].iter_mut().zip(xor) {
                        *c ^= x;
                    }
                }
                self.chunks.extend(&buf[..n]);
                self.chunks.push_back(0); // the idle chunk that closes the run
                let closing_tick = k + n as u64;
                self.transmissions.push(Transmission { cmd, first_tick: k, closing_tick, resend });
                self.counters.transmissions += 1;
                let count_before = self.word_period[ACK_SUB].map(|_| self.words[ACK_SUB] as u8 & 0xF);
                self.in_flight = Some(InFlight { cmd, closing_tick, count_before });
            }
        }
        self.chunks.pop_front().unwrap_or(0) & (CHUNK_FLAG | 0x1F)
    }

    /// The read-back (§8.7), after sub-slot `sub` came fresh in period `k`'s frame.
    fn read_back(&mut self, sub: usize) {
        let fresh_since = |s: usize, since: u64, periods: &[Option<u64>; 64]| periods[s].is_some_and(|p| p > since);
        if let Some(f) = self.in_flight {
            let subs: &[usize] = match f.cmd {
                Command::PdThresh { .. } => &PD_SUBS,
                Command::LeverThresh { .. } => &LEVER_SUBS,
                Command::SlowBus { .. } | Command::Ping => &[],
            };
            // In effect from the frame answering closing_tick + 1.
            let all_fresh = fresh_since(ACK_SUB, f.closing_tick, &self.word_period)
                && subs.iter().all(|&s| fresh_since(s, f.closing_tick, &self.word_period));
            if !all_fresh {
                return;
            }
            let count = self.words[ACK_SUB] as u8 & 0xF;
            let advanced = f.count_before.is_none_or(|c| count == (c + 1) & 0xF);
            self.in_flight = None;
            if !advanced || !self.setting_matches(f.cmd) {
                self.counters.resends += 1;
                self.requests.push_front((f.cmd, true));
            }
            return;
        }
        if !self.requests.is_empty() || !self.chunks.is_empty() {
            return;
        }
        if PD_SUBS.contains(&sub) {
            if let Some((pd1, pd2)) = self.pd_want {
                let c = Command::PdThresh { pd1, pd2 };
                if !self.setting_matches(c) {
                    self.counters.resends += 1;
                    self.requests.push_back((c, true));
                }
            }
        } else if LEVER_SUBS.contains(&sub) {
            if let Some((threshold, hysteresis)) = self.lever_want {
                let c = Command::LeverThresh { threshold, hysteresis };
                if !self.setting_matches(c) {
                    self.counters.resends += 1;
                    self.requests.push_back((c, true));
                }
            }
        }
    }

    /// Whether the read-back sub-slots show `c` in force, set by command (bit 15 clear).
    fn setting_matches(&self, c: Command) -> bool {
        match c {
            Command::PdThresh { pd1, pd2 } => self.words[11] == pd1 && self.words[12] == pd2,
            Command::LeverThresh { threshold, hysteresis } => {
                self.words[24] == threshold && self.words[25] == hysteresis
            }
            Command::SlowBus { .. } | Command::Ping => true,
        }
    }
}

/// The hold rule: a period with its frame shows it; one without shows the last good frame once,
/// then the sentinel.
fn next_shown(shown: Shown, frame: Option<DataFrame>) -> Shown {
    match (frame, shown) {
        (Some(f), _) => Shown::Fresh(f),
        (None, Shown::Fresh(f)) => Shown::Held(f),
        (None, _) => Shown::Sentinel,
    }
}

/// A channel code at the board's DAC, volts: `0x8000` the sentinel, the rest c × 5.000 V / 32768
/// clamped at −4.75 V (§8.3).
pub fn volts(code: i16) -> f64 {
    if code == NOT_MEASURED { SENTINEL_V } else { (code as f64 * 5.0 / 32768.0).max(CLAMP_V) }
}

/// Channels the hub sends (§8.3), for the board's outputs.
pub const OUTPUTS: usize = N_CH;

/// The default bit of sub-slots 11, 12 and 24, for tests reading the board's words.
pub const SLOW_DEFAULT_BIT: u16 = DEFAULT_BIT;
