//! A photodiode edge line's stamps (design §5.4): two `edge_stamp` machines watch it, A looking
//! on odd system cycles and B on even ones (`firmware/standin/edge_stamp.pio`), so each change is
//! seen by the first look after it, to the cycle. Each machine sends a word per change it saw;
//! this pairs the two machines' words for the same change and keeps the earlier look. A change
//! shorter than two cycles may be seen by one machine only: that look goes out alone.
//!
//! Every cycle here is a system cycle since the machines were enabled, unwrapped from the
//! stamp's 32 bits to the value nearest `now`, the latest tick's cycle.

use xmultitap_pio::standin::{EDGE_FIRST_LOOK_A, EDGE_FIRST_LOOK_B, EDGE_LEVEL, INPUT_SYNC_CYCLES, edge_look_cycle};

/// Which of a line's two machines sent a word.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Machine {
    A,
    B,
}

/// Cycles past a look by which the other machine's word for the same change has surely been read
/// (it looks one cycle later and pushes a few after that), when the firmware reads the edge FIFOs
/// after the tick FIFO that gave `now`.
pub const PAIR_WAIT_CYCLES: u64 = 16;

/// Looks each machine holds before they are paired.
const DEPTH: usize = 32;

/// The value congruent to `stamp` modulo 2³² nearest `now` (never below 0).
pub fn unwrap(stamp: u32, now: u64) -> u64 {
    const SPAN: u64 = 1 << 32;
    let c = (now & !(SPAN - 1)) | stamp as u64;
    let mut best = c;
    for cand in [c.checked_sub(SPAN), c.checked_add(SPAN)].into_iter().flatten() {
        if cand.abs_diff(now) < best.abs_diff(now) {
            best = cand;
        }
    }
    best
}

/// One machine's looks, oldest first.
#[derive(Clone, Copy)]
struct Looks {
    level: [bool; DEPTH],
    cycle: [u64; DEPTH],
    head: usize,
    len: usize,
}

impl Looks {
    const fn new() -> Self {
        Looks { level: [false; DEPTH], cycle: [0; DEPTH], head: 0, len: 0 }
    }

    fn push(&mut self, lit: bool, cycle: u64) -> bool {
        if self.len == DEPTH {
            return false;
        }
        let at = (self.head + self.len) % DEPTH;
        self.level[at] = lit;
        self.cycle[at] = cycle;
        self.len += 1;
        true
    }

    fn front(&self) -> Option<(bool, u64)> {
        (self.len > 0).then(|| (self.level[self.head], self.cycle[self.head]))
    }

    fn drop_front(&mut self) {
        self.head = (self.head + 1) % DEPTH;
        self.len -= 1;
    }
}

/// One line's two machines, merged.
pub struct EdgeMerge {
    a: Looks,
    b: Looks,
    dropped: u32,
}

impl EdgeMerge {
    pub const fn new() -> Self {
        EdgeMerge { a: Looks::new(), b: Looks::new(), dropped: 0 }
    }

    /// Take one word a machine pushed.
    pub fn push(&mut self, m: Machine, word: u32, now: u64) {
        let lit = word & EDGE_LEVEL != 0;
        let (looks, first) = match m {
            Machine::A => (&mut self.a, EDGE_FIRST_LOOK_A),
            Machine::B => (&mut self.b, EDGE_FIRST_LOOK_B),
        };
        if !looks.push(lit, unwrap(edge_look_cycle(word, first), now)) {
            self.dropped = self.dropped.wrapping_add(1);
        }
    }

    /// Words not kept because a machine's looks were full, since the last call.
    pub fn take_dropped(&mut self) -> u32 {
        core::mem::take(&mut self.dropped)
    }

    /// The next change, as (lit, the cycle it reached the pin), if it is known by `now`.
    pub fn pop(&mut self, now: u64) -> Option<(bool, u64)> {
        let sync = INPUT_SYNC_CYCLES as u64;
        match (self.a.front(), self.b.front()) {
            (Some((la, ca)), Some((lb, cb))) => {
                if la == lb && ca.abs_diff(cb) <= 1 {
                    self.a.drop_front();
                    self.b.drop_front();
                    Some((la, ca.min(cb).saturating_sub(sync)))
                } else if ca < cb {
                    self.a.drop_front();
                    Some((la, ca.saturating_sub(sync)))
                } else {
                    self.b.drop_front();
                    Some((lb, cb.saturating_sub(sync)))
                }
            }
            (Some((l, c)), None) if now >= c + PAIR_WAIT_CYCLES => {
                self.a.drop_front();
                Some((l, c.saturating_sub(sync)))
            }
            (None, Some((l, c))) if now >= c + PAIR_WAIT_CYCLES => {
                self.b.drop_front();
                Some((l, c.saturating_sub(sync)))
            }
            _ => None,
        }
    }
}

impl Default for EdgeMerge {
    fn default() -> Self {
        Self::new()
    }
}
