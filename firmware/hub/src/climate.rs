//! The booth's air, door and spare switch: the ambient board's two converters' turns at the bus.
//!
//! The door's (0x48) converts continuously and is read 20 times a second. The other (0x49) is asked for one
//! conversion at a time: the spare switch 10 times a second and, once a second, after it, the air sensor's
//! temperature, humidity and supply. What the codes mean is `xmultitap_core::climate`'s.
//!
//! - **One transfer a turn**, each within the bus's limit; `core1` gives a turn only where it must end before
//!   the light sensor's next one is due.
//! - **A result of 0 is a reading only if the converter still holds the setting it was given.** After a loss of
//!   its supply the result register holds 0 until the first conversion ends (SBAS846 §8.6.1), and 0 is a shorted
//!   lead; its configuration is then back at its reset value, so that is read before a 0 is believed.
//! - **A failed transfer** makes that converter's values not measured at once: 1 when nothing answers (no
//!   board, or a revision A), else 2. After one that leaves the bus stuck it is left alone for [`pause_ns`], longer each time
//!   up to a minute: each such try costs the light sensor a turn or more, and light matters more than climate.
//! - **While the bus is stuck** the converters are not tried; their values are not measured, reason 2.

use crate::bus::{Bus, BusError, Lines};
use crate::house::tla2024;
use xmultitap_core::Reason;
use xmultitap_core::climate::{Air, SwitchInput};
use xmultitap_link::slow::Climate;

/// Between two readings of the door [call].
pub const DOOR_PERIOD_NS: u64 = 50_000_000;
/// Between two readings of the spare switch [call].
pub const SPARE_PERIOD_NS: u64 = 100_000_000;
/// The air is read after every tenth reading of the spare switch: once a second [call].
pub const AIR_EVERY: u8 = 10;
/// From asking for a conversion to reading it: one at 128 a second takes 7.8 ms, 8.7 at the 10 % the data sheet
/// allows (SBAS846 p. 5).
pub const CONVERSION_NS: u64 = 10_000_000;
/// How long a converter is left alone after a transfer that left the bus stuck, `before` of which came since
/// its last good reading: 1, 2, 4 ... 32 s, then 60 [call].
pub const fn pause_ns(before: u8) -> u64 {
    (if before < 6 { 1 << before } else { 60 }) * 1_000_000_000
}

/// 0x49's inputs in the order they are read: the spare switch, then the air sensor's temperature, humidity
/// and supply.
const ORDER: [u8; 4] = [3, 0, 1, 2];

/// The transfer a converter's next turn makes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Next {
    /// Write its configuration, which starts a conversion.
    Ask,
    /// Read the result.
    Result,
    /// The result was 0: read the configuration.
    Check,
}

/// What a turn brought.
enum Got {
    /// Nothing to report yet.
    Nothing,
    Code(i16),
    /// It does not hold its setting: it has lost its supply since.
    Reset,
    Failed(BusError),
}

/// One converter's registers, a transfer at a time.
fn step(next: &mut Next, addr: u8, config: u16, bus: &mut Bus, l: &mut impl Lines) -> Got {
    if *next == Next::Ask {
        let [hi, lo] = config.to_be_bytes();
        return match bus.write(l, addr, &[tla2024::CONFIG, hi, lo]) {
            Ok(()) => {
                *next = Next::Result;
                Got::Nothing
            }
            Err(e) => Got::Failed(e),
        };
    }
    let checking = *next == Next::Check;
    let mut b = [0u8; 2];
    if let Err(e) = bus.write_read(l, addr, &[if checking { tla2024::CONFIG } else { tla2024::RESULT }], &mut b) {
        return Got::Failed(e);
    }
    let word = u16::from_be_bytes(b);
    match (checking, word) {
        (true, w) if tla2024::holds(w, config) => Got::Code(0),
        (true, _) => Got::Reset,
        (false, 0) => {
            *next = Next::Check;
            Got::Nothing
        }
        // Its lowest four bits always read 0 (SBAS846 Table 6): a part that let go of the line reads ones.
        (false, w) if w & 0xF != 0 => Got::Failed(BusError::Refused),
        (false, w) => Got::Code(w as i16 >> 4),
    }
}

/// Why a value is not measured after a failed transfer.
fn why(e: BusError) -> Reason {
    match e {
        BusError::NoAck => Reason::Absent,
        BusError::Refused | BusError::Stuck => Reason::Fault,
    }
}

/// How long after a failed transfer the next is tried: a period, or the pause if it left the bus stuck.
fn again(e: BusError, jams: &mut u8, period_ns: u64) -> u64 {
    if e != BusError::Stuck {
        return period_ns;
    }
    let pause = pause_ns(*jams);
    *jams = jams.saturating_add(1);
    pause
}

/// The two converters as core 1 knows them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Booth {
    door: SwitchInput,
    spare: SwitchInput,
    air: Air,
    door_next: Next,
    door_at: u64,
    /// Transfers that left the bus stuck since its last good reading.
    door_jams: u8,
    other_next: Next,
    other_at: u64,
    other_jams: u8,
    /// Which of [`ORDER`] is under way.
    place: usize,
    /// When this round of 0x49 began, and rounds since the air was last read.
    round_ns: u64,
    rounds: u8,
    codes: [i16; 3],
}

impl Booth {
    pub const fn new() -> Self {
        Booth {
            door: SwitchInput::new(DOOR_PERIOD_NS),
            spare: SwitchInput::new(SPARE_PERIOD_NS),
            air: Air::new(SPARE_PERIOD_NS * AIR_EVERY as u64),
            door_next: Next::Ask,
            door_at: 0,
            door_jams: 0,
            other_next: Next::Ask,
            other_at: 0,
            other_jams: 0,
            place: 0,
            round_ns: 0,
            rounds: 0,
            codes: [0; 3],
        }
    }

    /// One turn at the bus at `now_ns`: at most one transfer, none when none is due. `supply_fault` is the
    /// ambient cable's switch limiting.
    pub fn turn(&mut self, now_ns: u64, supply_fault: bool, bus: &mut Bus, l: &mut impl Lines) {
        let blocked = supply_fault || bus.stuck();
        if now_ns >= self.door_at {
            if blocked {
                return self.door_failed(now_ns, BusError::Stuck, DOOR_PERIOD_NS);
            }
            let asked = self.door_next == Next::Ask;
            match step(&mut self.door_next, tla2024::DOOR, tla2024::continuous(0), bus, l) {
                Got::Nothing => self.door_at = if asked { now_ns + DOOR_PERIOD_NS } else { now_ns },
                Got::Code(c) => {
                    self.door.on_code(now_ns, c);
                    self.door_jams = 0;
                    self.door_next = Next::Result;
                    self.door_at = now_ns + DOOR_PERIOD_NS;
                }
                Got::Reset => (self.door_next, self.door_at) = (Next::Ask, now_ns),
                Got::Failed(e) => {
                    let wait = again(e, &mut self.door_jams, DOOR_PERIOD_NS);
                    self.door_failed(now_ns, e, wait);
                }
            }
        } else if now_ns >= self.other_at {
            if blocked {
                return self.other_failed(now_ns, BusError::Stuck, SPARE_PERIOD_NS);
            }
            let asked = self.other_next == Next::Ask;
            if asked && self.place == 0 {
                self.round_ns = now_ns;
            }
            match step(&mut self.other_next, tla2024::OTHER, tla2024::single(ORDER[self.place]), bus, l) {
                Got::Nothing => self.other_at = if asked { now_ns + CONVERSION_NS } else { now_ns },
                Got::Code(c) => self.other_code(now_ns, c),
                Got::Reset => self.new_round(now_ns + SPARE_PERIOD_NS, 0),
                Got::Failed(e) => {
                    let wait = again(e, &mut self.other_jams, SPARE_PERIOD_NS);
                    self.other_failed(now_ns, e, wait);
                }
            }
        }
    }

    fn other_code(&mut self, now_ns: u64, code: i16) {
        self.other_jams = 0;
        if self.place == 0 {
            self.spare.on_code(now_ns, code);
        } else {
            self.codes[self.place - 1] = code;
        }
        let air_due = self.rounds == 0;
        if self.place == ORDER.len() - 1 {
            self.air.on_codes(now_ns, self.codes);
        } else if air_due {
            self.place += 1;
            (self.other_next, self.other_at) = (Next::Ask, now_ns);
            return;
        }
        self.new_round(self.round_ns + SPARE_PERIOD_NS, (self.rounds + 1) % AIR_EVERY);
    }

    fn new_round(&mut self, at_ns: u64, rounds: u8) {
        (self.other_next, self.other_at, self.place, self.rounds) = (Next::Ask, at_ns, 0, rounds);
    }

    fn door_failed(&mut self, now_ns: u64, e: BusError, again_ns: u64) {
        self.door.on_failure(why(e));
        (self.door_next, self.door_at) = (Next::Ask, now_ns + again_ns);
    }

    fn other_failed(&mut self, now_ns: u64, e: BusError, again_ns: u64) {
        self.spare.on_failure(why(e));
        self.air.on_failure(why(e));
        self.new_round(now_ns + again_ns, 0);
    }

    /// The bus is quieted by SLOW_BUS: nothing is measured until it has been read again after.
    pub fn quieted(&mut self) {
        self.door.on_failure(Reason::BusStopped);
        self.spare.on_failure(Reason::BusStopped);
        self.air.on_failure(Reason::BusStopped);
        (self.door_next, self.door_at) = (Next::Ask, 0);
        self.new_round(0, 0);
    }

    /// Sub-slots 29-35 at `now_ns`, and 18 as `bus` has it: its mode and the seconds left of it.
    pub fn read(&self, now_ns: u64, (bus_mode, bus_seconds): (u8, u8)) -> Climate {
        let (temp_centic, rh_centipct, reason) = self.air.read(now_ns);
        Climate {
            bus_mode,
            bus_seconds,
            temp_centic,
            rh_centipct,
            air_count: self.air.count(),
            air_age_s: self.air.age_s(now_ns),
            air_reasons: [reason; 2],
            switches: [self.door.read(now_ns), self.spare.read(now_ns)],
        }
    }
}

impl Default for Booth {
    fn default() -> Self {
        Self::new()
    }
}

/// What SLOW_BUS last asked for, for as long as it lasts.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Quiet {
    count: u8,
    mode: u8,
    until_ns: u64,
}

impl Quiet {
    pub const fn new() -> Self {
        Quiet { count: 0, mode: xmultitap_link::slow::bus::NORMAL, until_ns: 0 }
    }

    /// The bus's mode at `now_ns` and the seconds left of it, rounded up, given core 0's last SLOW_BUS. A
    /// new one starts at once and its time then; when that is over the mode is normal.
    pub fn at(&mut self, now_ns: u64, asked: xmultitap_core::hub::SlowBus) -> (u8, u8) {
        use xmultitap_link::slow::bus::NORMAL;
        if asked.count != self.count {
            *self = Quiet { count: asked.count, mode: asked.mode, until_ns: now_ns + asked.seconds as u64 * 1_000_000_000 };
        }
        if self.mode == NORMAL || now_ns >= self.until_ns {
            self.mode = NORMAL;
            return (NORMAL, 0);
        }
        (self.mode, (self.until_ns - now_ns).div_ceil(1_000_000_000) as u8)
    }
}

impl Default for Quiet {
    fn default() -> Self {
        Self::new()
    }
}
