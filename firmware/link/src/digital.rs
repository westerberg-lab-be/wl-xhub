//! The digital word (§8.8): the lever's and the button's state in every data frame, the lever's
//! comparator with hysteresis on channel 8's code (§5.6), and the hub's leading-edge debounce of
//! both inputs with their not-measured hold (§8.8).
//!
//! The word: bit 0 the lever pressed, bit 1 the button pressed, bit 8 the lever not measured,
//! bit 9 the button not measured; input k's state is bit k and its not-measured bit k + 8. Every
//! other bit is reserved: the hub sends it as 0, and a board that receives it set ignores it and
//! counts it (`FrameReceiver::unknown_inputs`), never treating the frame as bad. While an input's
//! not-measured bit is set its state bit is sent as 0, and a board reads the state as not
//! measured whatever the state bit says.
//!
//! The golden `debounce` cases (`golden/link-v1.3/cases.json`, made by the independent Python
//! reference `tools/linkref.py`) pin [`Debounce`] frame by frame; `tests/frame.rs` reproduces
//! each, and `tests/digital.rs` tests the rest.
//!
//! Hot path: nothing here allocates, logs or loops; each call does a fixed amount of work, and
//! the lockout is a counter, not a buffer, whatever its length.

use crate::consts::{LEVER_HYST_DEFAULT, LEVER_THRESH_DEFAULT, LOCKOUT_DEFAULT_100US, LOCKOUT_MAX_100US};

/// Bit 0: the lever is pressed (from channel 8's position, §5.6).
pub const LEVER: u16 = 1 << 0;
/// Bit 1: the button is pressed.
pub const BUTTON: u16 = 1 << 1;
/// Bit 8: the lever is not measured. It mirrors channel 8's not-measured state, frame by frame.
pub const LEVER_NM: u16 = 1 << 8;
/// Bit 9: the button is not measured.
pub const BUTTON_NM: u16 = 1 << 9;
/// The bits defined since v1.2; every other bit is reserved.
pub const DEFINED: u16 = LEVER | BUTTON | LEVER_NM | BUTTON_NM;

/// Frames per 0.1 ms of lockout: 100 µs / 20 µs (§8.1, §8.8).
const FRAMES_PER_100US: u16 = 5;

/// One input's state as a board reads it from the word.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Input {
    Released,
    Pressed,
    NotMeasured,
}

/// The lever's and the button's state (index 0 and 1) as a board reads them: a state bit under a
/// set not-measured bit reads `NotMeasured`, whatever its value. Reserved bits are not read.
pub const fn read_inputs(word: u16) -> [Input; 2] {
    const fn one(word: u16, k: u32) -> Input {
        if word >> (k + 8) & 1 != 0 {
            Input::NotMeasured
        } else if word >> k & 1 != 0 {
            Input::Pressed
        } else {
            Input::Released
        }
    }
    [one(word, 0), one(word, 1)]
}

/// The word's reserved bits that are set: what a later hub may send and a v1.2 board ignores.
pub const fn unknown_bits(word: u16) -> u16 {
    word & !DEFINED
}

/// Whether the hub may send `word`: no reserved bit, and no state bit under its not-measured bit.
pub const fn is_sendable(word: u16) -> bool {
    unknown_bits(word) == 0 && word & (word >> 8) & (LEVER | BUTTON) == 0
}

/// The lever's threshold and hysteresis, in channel 8's codes (§5.6), as LEVER_THRESH carries
/// them (§8.5). Every pair is accepted.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LeverThresh {
    pub threshold: u16,
    pub hysteresis: u16,
}

impl LeverThresh {
    /// The hub's default until a LEVER_THRESH arrives (or the unit block's, Task 8): 16384 and
    /// 1638 (§5.6, [call], unmeasured).
    pub const DEFAULT: LeverThresh = LeverThresh { threshold: LEVER_THRESH_DEFAULT, hysteresis: LEVER_HYST_DEFAULT };
}

/// The lever's comparator with hysteresis on channel 8's code (§5.6): it sets when the code is at
/// or above the threshold, clears when it is at or below the threshold minus the hysteresis
/// (worked in `i32`, so that level may be below 0, which only a negative code reaches), and keeps
/// its state between the two. Where both hold (a hysteresis of 0, the code at the threshold), the
/// code is at or above the threshold, so it is pressed.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Comparator {
    pressed: bool,
}

impl Comparator {
    /// Released.
    pub const fn new() -> Self {
        Comparator { pressed: false }
    }

    /// Take one code; return whether the lever is pressed.
    pub fn step(&mut self, code: i16, t: LeverThresh) -> bool {
        let code = code as i32;
        if code >= t.threshold as i32 {
            self.pressed = true;
        } else if code <= t.threshold as i32 - t.hysteresis as i32 {
            self.pressed = false;
        }
        self.pressed
    }

    /// Back to released: where it rests while the lever is not measured.
    pub fn reset(&mut self) {
        self.pressed = false;
    }
}

/// The booth inputs as read at one tick's sample instant (§5.6).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct BoothRaw {
    /// Channel 8's conversion at this tick, `None` when the ADC gave none.
    pub lever_code: Option<i16>,
    /// The button is held down. Which way its contact moves is the caller's (`xmultitap_fw::record::booth`).
    pub button_pressed: bool,
    /// Each plug's presence pin reads its short (index 0 the lever, 1 the button).
    pub present: [bool; 2],
    /// The lever's fault line is good over the whole tick's records: its supply, ground and position wire.
    pub lever_ok: bool,
    /// The button's fault line is good over the same records: its wire neither shorted nor open.
    pub button_ok: bool,
}

/// Why the lever, and so channel 8, is not measured in a frame. Task 8's `Hub` sends them as
/// channel 8's reasons 1 (sensor absent), 2 (sensor fault) and 4 (ADC fault), so channel 8 and
/// bit 8 are not measured in exactly the same frames.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum LeverNm {
    /// No lever seen: its presence pin reads open, or last did within the lockout. The plug is out, or the
    /// presence wire or the return is broken: the three look the same to the hub.
    Absent,
    /// The plug is in and the lever's fault line reports a fault (its supply, sense or position wire, its sensor),
    /// or last did within the lockout. A plug just pushed home passes through this for one lockout.
    SupplyFault,
    /// No conversion on channel 8 at this tick.
    NoReading,
}

/// One input's debounce state.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Track {
    /// Frames in a row whose presence pin and fault line read good, saturating at the lockout.
    good: u16,
    /// Frames since the last transition, saturating at the lockout.
    since: u16,
    /// Measured in the last frame.
    measured: bool,
    /// The state reported while measured.
    pressed: bool,
}

impl Track {
    const NEW: Track = Track { good: 0, since: 0, measured: false, pressed: false };

    /// One frame: `cause` is whether the input's presence pin or fault line reads bad now, `extra_nm`
    /// whether the input is not measured for another reason (the lever's missing reading), and
    /// `reading` its level, asked for only when it is measured. Returns `None` while not measured,
    /// else the state to report.
    fn step(&mut self, n: u16, cause: bool, extra_nm: bool, reading: impl FnOnce() -> bool) -> Option<bool> {
        self.good = if cause { 0 } else { (self.good + 1).min(n) };
        if self.good < n || extra_nm {
            self.measured = false;
            return None;
        }
        let level = reading();
        if !self.measured {
            // Measured again: the state takes this frame's level, and a lockout starts (§8.8).
            self.measured = true;
            self.pressed = level;
            self.since = 0;
        } else {
            self.since = (self.since + 1).min(n);
            if self.since >= n && level != self.pressed {
                self.pressed = level;
                self.since = 0;
            }
        }
        Some(self.pressed)
    }
}

/// The hub's debounce of the lever and the button (§8.8), called once per tick by Task 8's `Hub`
/// with that tick's readings; it gives the frame's digital word.
///
/// - **Leading edge.** A reading that differs from the reported state is a transition, reported
///   in the frame it was sampled in; the input is then not read for the lockout: after a
///   transition in frame k, frames k + 1 to k + N − 1 are not read and frame k + N is. N is 5
///   frames per 0.1 ms of lockout. The inputs debounce independently.
/// - **Not measured.** An input is not measured in a frame whose presence pin reads open or whose
///   fault line reports a fault, each input by its own pin and line and never by the other's; it stays
///   not measured until both have read good for a whole lockout (a cause seen in frame k holds it through
///   frame k + N − 1). The lever is also not measured, for that frame alone, when channel 8 has no
///   reading. While not measured, the state bit is 0 and the lever's comparator rests released.
///   In the frame an input is measured again its state is its level then, and a lockout starts.
/// - **A new `Debounce`** has both inputs not measured, as if a cause had been seen in the frame
///   before its first: they are measured from frame N − 1 if everything reads good.
/// - **The lever's level** is its [`Comparator`]'s output on channel 8's code, stepped in every
///   frame the lever is measured; the button's is whether it is held down.
/// - **The lever's cause** ([`Debounce::lever_not_measured`]): an open presence pin in this frame first,
///   then a fault on its line seen in this frame; during the hold after them, the last of those
///   seen (`Absent` for a new `Debounce`, which has seen no plug yet); otherwise `NoReading`. The pin comes
///   first because the board holds the fault line low as well while no lever is plugged in.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Debounce {
    /// The lockout in force, 0.1 ms (1-1000).
    lockout_100us: u16,
    /// The lockout in frames, N.
    n: u16,
    lever: LeverThresh,
    comparator: Comparator,
    tracks: [Track; 2],
    /// The cause behind the lever's present hold.
    held_cause: LeverNm,
    /// The lever's cause in the last frame, `None` when it was measured.
    lever_nm: Option<LeverNm>,
}

impl Debounce {
    /// A debounce with this lockout, in 0.1 ms: 1 to 1000 are used as given; 0, the unit block's
    /// "default", and any other value (which the unit block refuses, plan Task 8) give the
    /// default, 50 (5.0 ms, N = 250 frames).
    pub const fn new(lockout_100us: u16, lever: LeverThresh) -> Self {
        let lockout = if lockout_100us >= 1 && lockout_100us <= LOCKOUT_MAX_100US {
            lockout_100us
        } else {
            LOCKOUT_DEFAULT_100US
        };
        Debounce {
            lockout_100us: lockout,
            n: lockout * FRAMES_PER_100US,
            lever,
            comparator: Comparator::new(),
            tracks: [Track::NEW; 2],
            held_cause: LeverNm::Absent,
            lever_nm: Some(LeverNm::Absent),
        }
    }

    /// A LEVER_THRESH taking effect: from the next `step`, which is the next frame boundary.
    pub fn set_lever(&mut self, t: LeverThresh) {
        self.lever = t;
    }

    /// The lever's threshold and hysteresis in force.
    pub const fn lever(&self) -> LeverThresh {
        self.lever
    }

    /// The lockout in force, 0.1 ms: 1 to 1000, never 0 (slow-word sub-slot 17).
    pub const fn lockout_100us(&self) -> u16 {
        self.lockout_100us
    }

    /// Why the lever (channel 8, bit 8) was not measured in the last frame, or `None`.
    pub const fn lever_not_measured(&self) -> Option<LeverNm> {
        self.lever_nm
    }

    /// One frame: the digital word for these readings.
    pub fn step(&mut self, raw: &BoothRaw) -> u16 {
        let n = self.n;
        // The open presence pin first: with no lever plugged in the board holds the fault line low too.
        let lever_cause = if !raw.present[0] {
            Some(LeverNm::Absent)
        } else if !raw.lever_ok {
            Some(LeverNm::SupplyFault)
        } else {
            None
        };
        if let Some(c) = lever_cause {
            self.held_cause = c;
        }
        let (comparator, lever) = (&mut self.comparator, self.lever);
        let lever_state = self.tracks[0].step(n, lever_cause.is_some(), raw.lever_code.is_none(), || {
            comparator.step(raw.lever_code.unwrap_or(0), lever)
        });
        self.lever_nm = match lever_state {
            Some(_) => None,
            None if self.tracks[0].good < n => Some(self.held_cause),
            None => Some(LeverNm::NoReading),
        };
        if lever_state.is_none() {
            self.comparator.reset();
        }
        let button_cause = !raw.button_ok || !raw.present[1];
        let button_state = self.tracks[1].step(n, button_cause, false, || raw.button_pressed);
        let bits = |state: Option<bool>, on: u16, nm: u16| match state {
            None => nm,
            Some(true) => on,
            Some(false) => 0,
        };
        bits(lever_state, LEVER, LEVER_NM) | bits(button_state, BUTTON, BUTTON_NM)
    }
}
