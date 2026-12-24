//! The link's states on the hub's side (design §8.6, with §8.5's recovery rule and §8.7's hub-side
//! pin), and `Watch`, core 1's guard on core 0's frame builder (the plan's Call 12, preflight F5b).
//!
//! **States.** After power-up the hub is `Starting`: it sends the idle byte `0x55` every 100 µs and
//! frames nothing. Three consecutive ticks with consistent `frame_lo` (each advancing it by exactly
//! 1, each within 1.5 frame periods of the one before) bring it `Up`; it samples and frames from the
//! fourth. When no tick has come for 5.5 frame periods (110 µs: five expected ticks missed, with the
//! same half-frame tolerance as the break timer, preflight F4c) it is `Down`: it stops sampling and
//! sends `0x55` every 100 µs again. When ticks return it comes `Up` as at start. Nothing here is a
//! threshold: what was set by command is kept across `Down` (no power was lost), which is `Hub`'s.
//!
//! **Breaks** (§8.5), while `Up`: a tick that does not advance `frame_lo` by exactly the number of
//! frame periods since the last, or one that comes more than 1.5 frame periods (30 µs) after it. The
//! hub tells the two apart by the time between ticks, counted in frame periods with half a period's
//! tolerance either way:
//!
//! | Time since the last tick | Periods | What it is |
//! |---|---|---|
//! | ≤ 10 µs | 0 | a doubled tick: a break, counted once; no frame |
//! | 10-30 µs | 1 | on time |
//! | 30-50, 50-70, 70-90, 90-110 µs | 2-5 | 1-4 ticks lost: a break, each lost tick counted |
//! | > 110 µs | | `Down` (§8.7's pin); the tick is the first of a restart |
//!
//! A tick on time or after lost ticks is framed when its `frame_lo` is the one the periods predict
//! (four lost ticks wrap `frame_lo` back to the expected value, so only the timer sees them). A tick
//! whose `frame_lo` is not the predicted one is a break, counted once, and is not framed: its sample
//! instant cannot be trusted to be the board's tick. The reference then moves on as predicted, so
//! a tick with a bit flipped costs that one frame; and the next tick is also taken as in step when
//! it follows the `frame_lo` received, so a board that restarted its counter costs one frame too,
//! not every frame after.
//!
//! **Times are the hub's own clock**, in ns from power-up. Nothing here claims a time on the
//! RP2350; the simulated session (the `xmultitap-sim` crate) proves the logic, not the speed.
//!
//! Hot path: no allocation, no loop; each call does a fixed amount of work.

use xmultitap_link::consts::IDLE;

/// One frame period at 50,000 frames/s (§8.1).
pub const FRAME_NS: u64 = 20_000;
/// Half a period: the tolerance either side of each expected tick.
pub const HALF_FRAME_NS: u64 = FRAME_NS / 2;
/// No tick for this long while `Up` is a break (§8.5): 1.5 frame periods.
pub const BREAK_NS: u64 = FRAME_NS + HALF_FRAME_NS;
/// No tick for this long is `Down` (§8.7's hub-side pin, preflight F4c): 5.5 frame periods.
pub const DOWN_NS: u64 = 5 * FRAME_NS + HALF_FRAME_NS;
/// The idle byte's period while `Starting` or `Down` (§8.6, the plan's Call 12).
pub const IDLE_PERIOD_NS: u64 = 100_000;
/// Consecutive consistent ticks that bring the link `Up` (§8.6).
pub const START_TICKS: u8 = 3;
/// Ticks in a row that core 0 should have framed and did not, after which `Watch` acts (Call 12:
/// "no frame queued for 5 frame periods").
pub const STALL_TICKS: u8 = 5;

/// The link as the hub sees it (§8.6).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LinkState {
    /// After power-up, until three consistent ticks: idle bytes, no frames.
    Starting,
    /// Ticks arriving: one frame answers each tick from the fourth.
    Up,
    /// No tick for 5.5 frame periods: idle bytes, no frames, until ticks return as at start.
    Down,
}

/// What one tick means (see the module's table).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TickEvent {
    /// The link is not `Up` (this tick may be what brings it up): no frame. `restart` is true for
    /// the first tick after `Down` was seen here, so the caller can discard a command in progress.
    NotUp { restart: bool },
    /// Frame this tick. `lost` ticks came before it unseen (0 on time; 1-4 a break by the timer).
    Frame { lost: u8 },
    /// A break that is not framed: a doubled tick, or a `frame_lo` other than the predicted one.
    /// `lost` is what it counts: 1, or the ticks lost before it if more.
    Break { lost: u8 },
}

/// The hub's tracking of ticks and its idle bytes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Link {
    state: LinkState,
    /// The last tick taken as the reference: its time and `frame_lo`.
    last: Option<(u64, u8)>,
    /// The `frame_lo` of a tick just refused as out of step, which the next may follow.
    alt: Option<u8>,
    /// Consistent ticks in a row while not `Up`.
    run: u8,
    /// When the next idle byte is due while not `Up`.
    idle_due: u64,
}

impl Link {
    /// At power-up: `Starting`, an idle byte due at once.
    pub const fn new() -> Self {
        Link { state: LinkState::Starting, last: None, alt: None, run: 0, idle_due: 0 }
    }

    /// The state now (as of the last call).
    pub const fn state(&self) -> LinkState {
        self.state
    }

    /// One tick, at `now_ns`, carrying `frame_lo` (0-3).
    pub fn on_tick(&mut self, now_ns: u64, frame_lo: u8) -> TickEvent {
        let frame_lo = frame_lo & 0b11;
        let Some((then, lo)) = self.last else {
            self.last = Some((now_ns, frame_lo));
            self.run = 1;
            return TickEvent::NotUp { restart: false };
        };
        let gap = now_ns.saturating_sub(then);
        if self.state == LinkState::Up && gap > DOWN_NS {
            self.go_down(now_ns);
            self.last = Some((now_ns, frame_lo));
            self.run = 1;
            return TickEvent::NotUp { restart: true };
        }
        if gap <= HALF_FRAME_NS {
            // A doubled tick: not a new period. The reference stays the first copy.
            return if self.state == LinkState::Up { TickEvent::Break { lost: 1 } } else { TickEvent::NotUp { restart: false } };
        }
        // Periods since the last tick, each with half a period's tolerance: (10, 30] µs is 1.
        let periods = (gap - HALF_FRAME_NS - 1) / FRAME_NS + 1;
        let predicted = (lo as u64 + periods) as u8 & 0b11;
        self.last = Some((now_ns, frame_lo));
        if self.state != LinkState::Up {
            self.run = if periods == 1 && frame_lo == predicted { self.run + 1 } else { 1 };
            if self.run >= START_TICKS {
                self.state = LinkState::Up;
                self.run = 0;
            }
            return TickEvent::NotUp { restart: false };
        }
        // Up, and at most 110 µs since the last tick: at most 5 periods, 4 lost.
        let lost = (periods - 1) as u8;
        let follows_alt = self.alt.take().is_some_and(|a| (a as u64 + periods) as u8 & 0b11 == frame_lo);
        if frame_lo != predicted && !follows_alt {
            self.alt = Some(frame_lo);
            self.last = Some((now_ns, predicted));
            return TickEvent::Break { lost: lost.max(1) };
        }
        TickEvent::Frame { lost }
    }

    /// The timer, at `now_ns`: goes `Down` once no tick has come for 5.5 frame periods, and gives
    /// the idle byte when one is due while not `Up`. Call it at least every few µs for the idle
    /// bytes to keep their 100 µs period.
    pub fn on_timer(&mut self, now_ns: u64) -> Option<u8> {
        if self.state == LinkState::Up {
            match self.last {
                Some((then, _)) if now_ns.saturating_sub(then) > DOWN_NS => self.go_down(now_ns),
                _ => return None,
            }
        }
        if now_ns < self.idle_due {
            return None;
        }
        self.idle_due = next_idle(self.idle_due, now_ns);
        Some(IDLE)
    }

    fn go_down(&mut self, now_ns: u64) {
        self.state = LinkState::Down;
        self.alt = None;
        self.run = 0;
        self.idle_due = now_ns;
    }
}

impl Default for Link {
    fn default() -> Self {
        Self::new()
    }
}

/// When the idle byte after one sent at `now_ns` (due at `due` ≤ `now_ns`) is due: 100 µs after
/// `due`, keeping the cadence, unless the timer missed a whole period, when it starts again from now.
const fn next_idle(due: u64, now_ns: u64) -> u64 {
    if now_ns - due >= IDLE_PERIOD_NS { now_ns + IDLE_PERIOD_NS } else { due + IDLE_PERIOD_NS }
}

/// What core 1 does after asking `Watch` (the plan's Call 12).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WatchAction {
    /// Core 0 is answering (or no ticks come, so there is nothing to frame): feed the watchdog.
    None,
    /// Core 0 has stopped framing while ticks come: send one idle byte now, as in `Down`, and do
    /// not feed the watchdog.
    SendIdle,
    /// Core 0 has stopped framing: do not feed the watchdog, so it resets the hub. No idle byte is
    /// due at this moment.
    StopFeedingWatchdog,
}

/// Core 1's guard on core 0's frame builder (Call 12, preflight F5b). Frames are queued by firmware
/// each frame, never by a free-running DMA loop, so a core 0 that stops sends nothing stale; this
/// sees that it has stopped while ticks still come, has the line idle as in `Down` so the board
/// sees "idle and no frames", and stops feeding the watchdog so the hub resets. Once stalled it
/// stays stalled: the cure is the reset.
///
/// It counts ticks seen since the last one core 0 answered, leaving out the first `START_TICKS` of each
/// run of ticks (a run starts after 5.5 frame periods without one), which the hub never frames;
/// `STALL_TICKS` such ticks with no answer is a stall. A tick the hub is right to refuse is an answer,
/// so a bad clock line costs frames and never a restart. The caller shows it no tick from before the
/// watch began.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Watch {
    last_tick: Option<u64>,
    /// Ticks in the present run, saturating.
    run: u8,
    /// Ticks after the run's first `START_TICKS` unanswered since, saturating.
    unanswered: u8,
    stalled: bool,
    idle_due: u64,
}

impl Watch {
    /// Nothing seen yet.
    pub const fn new() -> Self {
        Watch { last_tick: None, run: 0, unanswered: 0, stalled: false, idle_due: 0 }
    }

    /// A tick reached the hub (core 1 sees each one, whether or not core 0 frames it).
    pub fn on_tick_seen(&mut self, now_ns: u64) {
        if self.last_tick.is_none_or(|t| now_ns.saturating_sub(t) > DOWN_NS) {
            self.run = 0;
            self.unanswered = 0;
        }
        self.last_tick = Some(now_ns);
        self.run = self.run.saturating_add(1);
        if self.run > START_TICKS {
            self.unanswered = self.unanswered.saturating_add(1);
        }
    }

    /// Core 0 answered a tick: it queued the tick's frame, or refused it by the link's rules (a
    /// framing error, a doubled or out-of-step tick, a link not `Up`: `Hub::refused`). A tick whose
    /// frame was built and not sent is not answered.
    pub fn on_tick_answered(&mut self, _now_ns: u64) {
        self.unanswered = 0;
    }

    /// What to do at `now_ns`.
    pub fn poll(&mut self, now_ns: u64) -> WatchAction {
        if !self.stalled && self.unanswered >= STALL_TICKS {
            self.stalled = true;
            self.idle_due = now_ns;
        }
        if !self.stalled {
            return WatchAction::None;
        }
        if now_ns >= self.idle_due {
            self.idle_due = next_idle(self.idle_due, now_ns);
            return WatchAction::SendIdle;
        }
        WatchAction::StopFeedingWatchdog
    }

    /// Whether core 0 has been seen to stop.
    pub const fn stalled(&self) -> bool {
        self.stalled
    }
}

impl Default for Watch {
    fn default() -> Self {
        Self::new()
    }
}
