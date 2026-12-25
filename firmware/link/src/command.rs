//! The link's commands (§8.5, with §8.7): board → hub, one 6-bit chunk per tick byte.
//!
//! Every chunk of a command has bit 5, the command flag, set and carries 5 data bits; a chunk with
//! the flag clear is idle, whatever its data bits. A command is one unbroken run of flagged
//! chunks with an idle chunk before and after it: the opcode, its payload (a fixed number of
//! chunks per opcode, most significant first, padded with leading zero bits), then the check =
//! (opcode + every payload chunk's data value) mod 32 (the plan's Call 4).
//!
//! The hub judges a command when the idle chunk that closes its run arrives, the first point at
//! which its length is known (Call 5); it takes effect at the next frame boundary, which is the
//! caller's. A break in the ticks discards a command in progress, and after a break or at power-up
//! the parser ignores flagged chunks until it has seen an idle one, so it never starts reading a
//! command partway (§8.5's recovery rule).
//!
//! Format v1.2 adds LEVER_THRESH, opcode 3: the lever's threshold and hysteresis (§5.6), 15 bits
//! each, in 6 payload chunks with no pad. Format v1.3 adds SLOW_BUS, opcode 4: the slow bus's mode and
//! for how many seconds, 10 bits in 2 payload chunks, for the noise test (§8.5).
//!
//! The golden `command` and `command_stream` cases (`golden/link-v1.3/cases.json`, made by the
//! independent Python reference `tools/linkref.py`) pin the encoder and the verdicts;
//! `tests/frame.rs` reproduces each, and `tests/command.rs` tests the rest.
//!
//! Hot path: nothing here allocates or logs, and each call does a fixed amount of work.

use crate::consts::{CHUNK_FLAG, LEVER_CODE_MAX};
use crate::slow::bus;

/// The five data bits of a chunk.
const DATA: u8 = 0x1F;

/// The opcodes of format v1.3 (§8.5): v1.1's two, v1.2's LEVER_THRESH and SLOW_BUS.
const OP_PD_THRESH: u8 = 1;
const OP_PING: u8 = 2;
const OP_LEVER_THRESH: u8 = 3;
const OP_SLOW_BUS: u8 = 4;

/// PD_THRESH's payload chunks: 25 bits, one zero pad bit then PD1 and PD2, 12 bits each.
const PD_THRESH_PAYLOAD: usize = 5;

/// LEVER_THRESH's payload chunks: 30 bits, the threshold then the hysteresis, 15 bits each.
const LEVER_THRESH_PAYLOAD: usize = 6;

/// SLOW_BUS's payload chunks: 10 bits, the mode (2 bits) then the seconds (8 bits), no pad.
const SLOW_BUS_PAYLOAD: usize = 2;

/// The longest payload of any opcode.
const PAYLOAD_MAX: usize = LEVER_THRESH_PAYLOAD;

/// The longest command run in v1.3: LEVER_THRESH's opcode, 6 payload chunks and its check.
const RUN_MAX: usize = 2 + PAYLOAD_MAX;

/// A LEVER_THRESH value's 15 bits.
const LEVER_BITS: u32 = LEVER_CODE_MAX as u32;

/// A threshold code's largest value: 12 bits (§8.5).
const THRESH_MAX: u16 = 0xFFF;

/// A command the hub carries out (§8.5).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Command {
    /// Opcode 1: the photodiodes' edge thresholds, 12-bit codes, t × 5.000 V / 4096 at the TIA
    /// output.
    PdThresh { pd1: u16, pd2: u16 },
    /// Opcode 2: acknowledged, and nothing changes.
    Ping,
    /// Opcode 3 (v1.2): the lever's threshold and hysteresis, in channel 8's codes, 0-32767
    /// (§5.6). Every pair is accepted: the design's warnings are wl-xcon's (§8.5).
    LeverThresh { threshold: u16, hysteresis: u16 },
    /// Opcode 4 (v1.3): what the slow I2C bus carries for the next `seconds`, 0-255, for the noise
    /// test: `mode` 1 everything, 2 the light sensor only, 3 nothing ([`crate::slow::bus`]). It then
    /// runs normally again by itself. Mode 1, or 0 seconds, is "normal now".
    SlowBus { mode: u8, seconds: u8 },
}

impl Command {
    /// The command's opcode (§8.5).
    pub const fn opcode(self) -> u8 {
        match self {
            Command::PdThresh { .. } => OP_PD_THRESH,
            Command::Ping => OP_PING,
            Command::LeverThresh { .. } => OP_LEVER_THRESH,
            Command::SlowBus { .. } => OP_SLOW_BUS,
        }
    }
}

/// Why a command was rejected: the result code sent in the slow word's sub-slot 13 (§8.4).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum Reject {
    /// A wrong check, PD_THRESH's pad bit not zero, or SLOW_BUS's mode 0.
    BadCheck = 1,
    /// An opcode other than 1 to 4 (0 included).
    UnknownOpcode = 2,
    /// A run length other than 2 + the opcode's payload chunks.
    BadLength = 3,
}

/// The hub's verdict on one command run. `opcode` and `check` are the data values of the run's
/// first and last chunks, as acknowledged in sub-slot 13 (for a run of one chunk, both are that
/// chunk's).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    Accepted { cmd: Command, check: u8 },
    Rejected { opcode: u8, check: u8, why: Reject },
}

/// Write a command's flagged chunks to `out`, without the idle chunks around them; return how
/// many (7 for PD_THRESH, 2 for PING, 8 for LEVER_THRESH, 4 for SLOW_BUS). A PD threshold wider than 12 bits, or
/// a lever value above 32767, or a slow-bus mode other than 1 to 3, cannot be sent: it gives 0 and writes nothing.
pub fn encode_command(c: Command, out: &mut [u8; 8]) -> usize {
    let (bits, n) = match c {
        Command::PdThresh { pd1, pd2 } => {
            if pd1 > THRESH_MAX || pd2 > THRESH_MAX {
                return 0;
            }
            ((pd1 as u32) << 12 | pd2 as u32, PD_THRESH_PAYLOAD) // bit 24, the pad, is zero
        }
        Command::Ping => (0, 0),
        Command::LeverThresh { threshold, hysteresis } => {
            if threshold > LEVER_CODE_MAX || hysteresis > LEVER_CODE_MAX {
                return 0;
            }
            ((threshold as u32) << 15 | hysteresis as u32, LEVER_THRESH_PAYLOAD)
        }
        Command::SlowBus { mode, seconds } => {
            if mode == 0 || mode > bus::STOPPED {
                return 0;
            }
            ((mode as u32) << 8 | seconds as u32, SLOW_BUS_PAYLOAD)
        }
    };
    let opcode = c.opcode();
    let mut payload = [0u8; PAYLOAD_MAX];
    for (k, v) in payload[..n].iter_mut().enumerate() {
        *v = (bits >> (5 * (n - 1 - k))) as u8 & DATA;
    }
    let mut sum = opcode;
    out[0] = CHUNK_FLAG | opcode;
    for k in 0..n {
        out[1 + k] = CHUNK_FLAG | payload[k];
        sum += payload[k];
    }
    out[1 + n] = CHUNK_FLAG | (sum & DATA);
    2 + n
}

/// Where the parser is.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum State {
    /// At power-up and after a break: flagged chunks are ignored until an idle one.
    WaitIdle,
    /// After an idle chunk, with no run begun.
    Ready,
    /// Inside a run of flagged chunks.
    InRun,
}

/// The hub's command parser: fed one chunk per tick, it gives a verdict on the idle chunk that
/// closes a run (Call 5). It holds a fixed few bytes, whatever a run's length.
#[derive(Clone, Debug)]
pub struct CommandParser {
    state: State,
    /// Chunks in the run so far, saturating: a run too long for any opcode stays too long.
    len: u8,
    /// The data values of the run's first `RUN_MAX` chunks.
    values: [u8; RUN_MAX],
    /// The data value of the run's latest chunk: its check, once the run is closed.
    last: u8,
}

impl CommandParser {
    /// A parser at power-up: waiting for an idle chunk.
    pub const fn new() -> Self {
        CommandParser { state: State::WaitIdle, len: 0, values: [0; RUN_MAX], last: 0 }
    }

    /// Take one tick's chunk (bits 5..0; bits 7..6, a tick's `frame_lo`, are ignored). A verdict
    /// comes only on an idle chunk that closes a run.
    pub fn on_chunk(&mut self, chunk: u8) -> Option<Verdict> {
        let value = chunk & DATA;
        if chunk & CHUNK_FLAG == 0 {
            let verdict = if self.state == State::InRun { Some(self.judge()) } else { None };
            self.state = State::Ready;
            return verdict;
        }
        match self.state {
            State::WaitIdle => {}
            State::Ready => {
                self.state = State::InRun;
                self.len = 1;
                self.values[0] = value;
                self.last = value;
            }
            State::InRun => {
                if (self.len as usize) < RUN_MAX {
                    self.values[self.len as usize] = value;
                }
                self.len = self.len.saturating_add(1);
                self.last = value;
            }
        }
        None
    }

    /// A break in the ticks (a lost, doubled or late tick, §8.5): discard any command in
    /// progress and wait for an idle chunk.
    pub fn on_break(&mut self) {
        self.state = State::WaitIdle;
        self.len = 0;
    }

    /// The verdict on the run just closed; rejections in §8.7's order, first match wins.
    fn judge(&self) -> Verdict {
        let opcode = self.values[0];
        let check = self.last;
        let reject = |why| Verdict::Rejected { opcode, check, why };
        let payload = match opcode {
            OP_PD_THRESH => PD_THRESH_PAYLOAD,
            OP_PING => 0,
            OP_LEVER_THRESH => LEVER_THRESH_PAYLOAD,
            OP_SLOW_BUS => SLOW_BUS_PAYLOAD,
            _ => return reject(Reject::UnknownOpcode),
        };
        if self.len as usize != 2 + payload {
            return reject(Reject::BadLength);
        }
        let values = &self.values[1..1 + payload];
        let sum = values.iter().fold(opcode, |s, &v| s + v);
        if sum & DATA != check {
            return reject(Reject::BadCheck);
        }
        if opcode == OP_PING {
            return Verdict::Accepted { cmd: Command::Ping, check };
        }
        let bits = values.iter().fold(0u32, |b, &v| b << 5 | v as u32);
        if opcode == OP_LEVER_THRESH {
            // No pad bit: every one of the 30 bits is a value's (§8.7).
            let cmd = Command::LeverThresh { threshold: (bits >> 15) as u16, hysteresis: (bits & LEVER_BITS) as u16 };
            return Verdict::Accepted { cmd, check };
        }
        if opcode == OP_SLOW_BUS {
            let (mode, seconds) = ((bits >> 8) as u8, bits as u8); // ten bits: mode 0-3
            if mode == 0 {
                return reject(Reject::BadCheck);
            }
            return Verdict::Accepted { cmd: Command::SlowBus { mode, seconds }, check };
        }
        if bits >> 24 != 0 {
            return reject(Reject::BadCheck); // the pad bit
        }
        let cmd = Command::PdThresh { pd1: (bits >> 12) as u16 & THRESH_MAX, pd2: bits as u16 & THRESH_MAX };
        Verdict::Accepted { cmd, check }
    }
}

impl Default for CommandParser {
    fn default() -> Self {
        Self::new()
    }
}
