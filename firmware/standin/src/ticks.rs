//! The ticks the stand-in sends (design §8.2): the word for each, the commands the PC queued,
//! and the system cycle each tick went out at.
//!
//! `tick_tx` (`firmware/standin/tick_tx.pio`) sends one tick every 3000 system cycles from its
//! crystal and pushes back each word it sent, one cycle before the start bit; a tick sent from an
//! empty FIFO goes out as `0x00` and comes back as 0 (no `TICK_FED`). So the pushes count the
//! ticks exactly, and tick k's start bit begins at `tick_start_cycle(divider, k)`.

use xmultitap_link::consts::CHUNK_FLAG;
use xmultitap_link::record::{CHUNKS_MAX, Record};
use xmultitap_pio::standin::{TICK_FED, tick_start_cycle, tick_word};

/// Bit 9 of a word written to `tick_tx`: this tick carries a command's first chunk. `tick_tx`
/// sends bits 7..0 and pushes the whole word back, so the mark returns with it.
pub const FIRST_CHUNK: u32 = 1 << 9;

/// Chunks the queue holds, all commands together.
const QUEUE: usize = 64;
/// Commands sent and not yet pushed back: `tick_tx`'s FIFO and OSR hold fewer words than this.
const IN_FLIGHT: usize = 8;

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    /// No tick yet: the hub's parser waits for an idle chunk first (§8.5).
    Start,
    /// The last tick's chunk was idle.
    Idle,
    /// The last tick carried a command chunk.
    InCommand,
}

/// The ticks: what to send next, and what went.
pub struct Ticks {
    divider: u16,
    state: State,
    /// Queued chunks, oldest at `q_head`; `first` marks each command's first.
    chunks: [u8; QUEUE],
    first: [bool; QUEUE],
    q_head: usize,
    q_len: usize,
    /// Words written so far: frame_lo is this count's low 2 bits.
    fed: u64,
    /// Commands whose first chunk was written and not yet pushed back.
    flight: [(u8, [u8; CHUNKS_MAX]); IN_FLIGHT],
    f_head: usize,
    f_len: usize,
    /// Ticks pushed back so far, underruns included.
    pushed: u64,
    latest: Option<u64>,
    by_frame_lo: [Option<u64>; 4],
    underruns: u32,
}

impl Ticks {
    /// Ticks at `tick_tx`'s clock divider (1 at 25 MBd, 2 at the 12.5 MBd fallback).
    pub fn new(divider: u16) -> Self {
        Ticks {
            divider,
            state: State::Start,
            chunks: [0; QUEUE],
            first: [false; QUEUE],
            q_head: 0,
            q_len: 0,
            fed: 0,
            flight: [(0, [0; CHUNKS_MAX]); IN_FLIGHT],
            f_head: 0,
            f_len: 0,
            pushed: 0,
            latest: None,
            by_frame_lo: [None; 4],
            underruns: 0,
        }
    }

    /// Queue one command's chunks (each flag set, bits 7..6 clear; 1 to 16); whether it was
    /// taken. It goes out on consecutive ticks, with an idle chunk before and after.
    pub fn queue(&mut self, chunks: &[u8]) -> bool {
        let ok = (1..=CHUNKS_MAX).contains(&chunks.len()) && chunks.iter().all(|&b| b & 0xE0 == CHUNK_FLAG);
        if !ok || QUEUE - self.q_len < chunks.len() {
            return false;
        }
        for (k, &c) in chunks.iter().enumerate() {
            let at = (self.q_head + self.q_len) % QUEUE;
            self.chunks[at] = c;
            self.first[at] = k == 0;
            self.q_len += 1;
        }
        true
    }

    /// The next word to write to `tick_tx`.
    pub fn next_word(&mut self) -> u32 {
        let take = match self.state {
            State::Start => false,
            State::Idle => self.q_len > 0,
            State::InCommand => self.q_len > 0 && !self.first[self.q_head],
        };
        let frame_lo = (self.fed % 4) as u8;
        self.fed += 1;
        if !take || (self.first[self.q_head] && self.f_len == IN_FLIGHT) {
            self.state = State::Idle;
            return tick_word(frame_lo << 6);
        }
        let chunk = self.chunks[self.q_head];
        let first = self.first[self.q_head];
        if first {
            // The whole command, from the queue: it may be longer than tick_tx's FIFO, so its
            // first chunk can come back before its last is written.
            let mut cmd = (0u8, [0u8; CHUNKS_MAX]);
            for k in 0..self.q_len {
                let at = (self.q_head + k) % QUEUE;
                if k > 0 && self.first[at] {
                    break;
                }
                cmd.1[k] = self.chunks[at];
                cmd.0 += 1;
            }
            self.flight[(self.f_head + self.f_len) % IN_FLIGHT] = cmd;
            self.f_len += 1;
        }
        self.q_head = (self.q_head + 1) % QUEUE;
        self.q_len -= 1;
        self.state = State::InCommand;
        tick_word(frame_lo << 6 | chunk) | if first { FIRST_CHUNK } else { 0 }
    }

    /// Take a word `tick_tx` pushed back: one tick went out. A COMMAND record when the tick
    /// carried a command's first chunk, with all of the command's chunks as queued.
    pub fn on_pushed(&mut self, word: u32) -> Option<Record> {
        let cycle = tick_start_cycle(self.divider, self.pushed);
        self.pushed += 1;
        if word & TICK_FED == 0 {
            self.underruns = self.underruns.wrapping_add(1);
        }
        self.latest = Some(cycle);
        self.by_frame_lo[(word as u8 >> 6) as usize] = Some(cycle);
        if word & FIRST_CHUNK == 0 || self.f_len == 0 {
            return None;
        }
        let (n, chunks) = self.flight[self.f_head];
        self.f_head = (self.f_head + 1) % IN_FLIGHT;
        self.f_len -= 1;
        Record::command(cycle, &chunks[..n as usize])
    }

    /// The cycle of the latest tick that went out.
    pub fn latest(&self) -> Option<u64> {
        self.latest
    }

    /// The cycle of the latest tick that went out with this `frame_lo`.
    pub fn tick_cycle_for(&self, frame_lo: u8) -> Option<u64> {
        self.by_frame_lo[(frame_lo & 3) as usize]
    }

    /// Ticks sent from an empty FIFO since `new`.
    pub fn underruns(&self) -> u32 {
        self.underruns
    }

    /// Ticks sent from an empty FIFO since the last call.
    pub fn take_underruns(&mut self) -> u32 {
        core::mem::take(&mut self.underruns)
    }
}
