//! The board's tick byte (§8.2) and the hub's data frame (§8.3), format v1.1.
//!
//! The golden files `golden/link-v1.1/cases.json`, made by the independent Python reference
//! `tools/linkref.py`, pin every byte here; `tests/frame.rs` reproduces each case.
//!
//! Hot path: nothing here allocates, logs, or loops past a frame's length.

use crate::consts::{CHUNK_FLAG as FLAG, FRAME_MAX, N_CH_MAX, N_CH_MIN, SYNC};
use crate::crc::crc16;

/// One board → hub tick byte (§8.2): bits 7..6 `frame_lo`, the low 2 bits of the board's frame
/// counter; bits 5..0 one command chunk (bit 5 the command flag, bits 4..0 five data bits).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Tick {
    pub frame_lo: u8,
    pub chunk: u8,
}

impl Tick {
    /// Split a tick byte.
    pub const fn from_byte(b: u8) -> Tick {
        Tick { frame_lo: b >> 6, chunk: b & 0x3F }
    }

    /// Join a tick byte. Bits beyond `frame_lo`'s 2 and `chunk`'s 6 are dropped.
    pub const fn to_byte(self) -> u8 {
        (self.frame_lo & 0b11) << 6 | (self.chunk & 0x3F)
    }

    /// Whether the chunk is idle: its command flag (bit 5) is clear, whatever its data bits.
    pub const fn is_idle(self) -> bool {
        self.chunk & FLAG == 0
    }
}

/// One hub → board data frame's fields (§8.3).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DataFrame {
    /// The hub's 6-bit frame counter, 0-63 (`seq` bits 7..2); it selects the slow word's sub-slot.
    pub counter: u8,
    /// `frame_lo` of the tick this frame answers, 0-3 (`seq` bits 1..0).
    pub frame_lo: u8,
    /// Channel words in the frame, 8-16 (8 in v1.1).
    pub n_ch: u8,
    /// Channel values, 16-bit two's complement, `NOT_MEASURED` (`0x8000`) for "not measured".
    /// Only the first `n_ch` are sent; a decoded frame has zeros after them.
    pub channels: [i16; N_CH_MAX],
    /// This frame's slow word (§8.4).
    pub slow: u16,
}

/// Why bytes are not a good data frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FrameError {
    /// The first byte is not `0xA5`.
    NoSync,
    /// Too few bytes for the frame (or for its `n_ch`).
    Short,
    /// `n_ch` outside 8-16: a bad frame, handled like a CRC failure (§8.3).
    BadNch(u8),
    /// The CRC in the frame (`got`) differs from the one recomputed over its bytes (`want`).
    BadCrc { got: u16, want: u16 },
}

/// The length of a frame carrying `n_ch` channels: 7 + 2 · `n_ch` bytes (§8.3).
const fn frame_len(n_ch: u8) -> usize {
    7 + 2 * n_ch as usize
}

const fn n_ch_ok(n_ch: u8) -> bool {
    n_ch as usize >= N_CH_MIN && n_ch as usize <= N_CH_MAX
}

/// Write `f` as a data frame into `out` and return its length, 7 + 2 · `n_ch`.
///
/// Layout: `0xA5`; `seq` = counter << 2 | frame_lo; `n_ch`; the first `n_ch` channels, each
/// little-endian; the slow word, little-endian; the CRC-16/IBM-3740 over bytes 1 to the one
/// before it, little-endian. A frame that must never be sent (`n_ch` outside 8-16, a counter
/// above 63, `frame_lo` above 3) is not written: the return is 0 and `out` is unchanged.
pub fn encode_frame(f: &DataFrame, out: &mut [u8; FRAME_MAX]) -> usize {
    if !n_ch_ok(f.n_ch) || f.counter > 63 || f.frame_lo > 3 {
        return 0;
    }
    let len = frame_len(f.n_ch);
    out[0] = SYNC;
    out[1] = f.counter << 2 | f.frame_lo;
    out[2] = f.n_ch;
    for (k, value) in f.channels[..f.n_ch as usize].iter().enumerate() {
        out[3 + 2 * k..5 + 2 * k].copy_from_slice(&value.to_le_bytes());
    }
    out[len - 4..len - 2].copy_from_slice(&f.slow.to_le_bytes());
    let crc = crc16(&out[1..len - 2]);
    out[len - 2..len].copy_from_slice(&crc.to_le_bytes());
    len
}

/// Read one data frame from the start of `bytes`; bytes after the frame are not read.
///
/// Judged in this order, the first failure wins: no byte at all → `Short`; a first byte other
/// than `0xA5` → `NoSync`; fewer than 3 bytes → `Short`; `n_ch` outside 8-16 → `BadNch` (judged
/// before the length, so three bytes are enough to refuse it); fewer than 7 + 2 · `n_ch` bytes →
/// `Short`; a CRC that differs from the recomputed one → `BadCrc`.
pub fn decode_frame(bytes: &[u8]) -> Result<DataFrame, FrameError> {
    match bytes.first() {
        None => return Err(FrameError::Short),
        Some(&b) if b != SYNC => return Err(FrameError::NoSync),
        Some(_) => {}
    }
    if bytes.len() < 3 {
        return Err(FrameError::Short);
    }
    let n_ch = bytes[2];
    if !n_ch_ok(n_ch) {
        return Err(FrameError::BadNch(n_ch));
    }
    let len = frame_len(n_ch);
    if bytes.len() < len {
        return Err(FrameError::Short);
    }
    let got = u16::from_le_bytes([bytes[len - 2], bytes[len - 1]]);
    let want = crc16(&bytes[1..len - 2]);
    if got != want {
        return Err(FrameError::BadCrc { got, want });
    }
    let mut channels = [0i16; N_CH_MAX];
    for (k, c) in channels[..n_ch as usize].iter_mut().enumerate() {
        *c = i16::from_le_bytes([bytes[3 + 2 * k], bytes[4 + 2 * k]]);
    }
    Ok(DataFrame {
        counter: bytes[1] >> 2,
        frame_lo: bytes[1] & 0b11,
        n_ch,
        channels,
        slow: u16::from_le_bytes([bytes[len - 4], bytes[len - 3]]),
    })
}

/// The bytes a receiver holds at most: one frame's worth (see `push`).
const WINDOW: usize = FRAME_MAX;

/// The board side's byte-stream parser, used by the simulated board and the stand-in. Its rule
/// is the reference receiver's, written out in `golden/link-v1.1/README.md`:
///
/// - Hunting, it skips every byte other than `0xA5` (the hub's idle `0x55` among them).
/// - A `0xA5` begins a candidate frame. Its third byte, `n_ch`, is judged at once: outside 8-16
///   the candidate fails (`BadNch`). Otherwise it ends 7 + 2 · `n_ch` bytes after its `0xA5` and
///   is judged by its CRC.
/// - After a good frame, hunting resumes after its last byte. After a failed candidate, it
///   resumes at the byte after the candidate's `0xA5`: the candidate's other bytes are scanned
///   again, so a frame cut short never swallows the good frame behind it.
/// - [`FrameReceiver::resync_candidates`] counts every candidate that fails, those found while
///   scanning again included: a diagnostic of its hunting (agreed with wl-sync, 2026-12-19). It
///   is not the board's bad-frame count, which is per tick (§8.7) and needs the tick clock this
///   parser does not see; the simulated board (the plan's Task 8) keeps that one.
///
/// `push` gives the first result the new byte completes, on the byte that completes it. A byte
/// that ends a failed candidate can also complete more (a good frame lying wholly within its
/// bytes, or a false sync among them): [`FrameReceiver::poll`] gives those, in order, and the next
/// `push` gives any still held before its own, so none is lost or reordered. Call `poll` until it
/// gives `None` after each `push` to have every result as soon as it is known. In a clean stream
/// `poll` never has anything.
///
/// It holds at most [`FRAME_MAX`] bytes and never allocates.
#[derive(Clone, Debug)]
pub struct FrameReceiver {
    /// Bytes not yet consumed. When `len > 0`, `win[0]` is a candidate's `0xA5` once hunting has
    /// skipped what comes before it.
    win: [u8; WINDOW],
    len: usize,
    /// Failed sync candidates so far, wrapping.
    resync_candidates: u32,
}

impl FrameReceiver {
    /// A receiver hunting for a frame's `0xA5`.
    pub const fn new() -> Self {
        FrameReceiver { win: [0; WINDOW], len: 0, resync_candidates: 0 }
    }

    /// Every sync candidate that has failed (`BadNch` or `BadCrc`) since `new`, wrapping at 2³².
    /// A diagnostic only; see the type's description.
    pub const fn resync_candidates(&self) -> u32 {
        self.resync_candidates
    }

    /// Take one received byte; return the next result, if one is ready.
    pub fn push(&mut self, byte: u8) -> Option<Result<DataFrame, FrameError>> {
        if self.len == 0 && byte != SYNC {
            return None; // hunting, and nothing held: skip it
        }
        // Between calls at most FRAME_MAX - 1 bytes are held: a `poll` that gives nothing leaves
        // only a candidate still short of its last byte (at most FRAME_MAX - 1 long), and one that
        // gives a result consumes at least one byte, the one this call added if no other. So there
        // is room for this one.
        self.win[self.len] = byte;
        self.len += 1;
        self.poll()
    }

    /// The next result the bytes already pushed complete, if any (see the type's description).
    pub fn poll(&mut self) -> Option<Result<DataFrame, FrameError>> {
        // Hunting: skip to the first 0xA5 held.
        match self.win[..self.len].iter().position(|&b| b == SYNC) {
            None => {
                self.len = 0;
                return None;
            }
            Some(k) => self.consume(k),
        }
        if self.len < 3 {
            return None;
        }
        let n_ch = self.win[2];
        if !n_ch_ok(n_ch) {
            self.consume(1); // scan again from the byte after this 0xA5
            self.resync_candidates = self.resync_candidates.wrapping_add(1);
            return Some(Err(FrameError::BadNch(n_ch)));
        }
        let len = frame_len(n_ch);
        if self.len < len {
            return None;
        }
        let result = decode_frame(&self.win[..len]);
        if result.is_ok() {
            self.consume(len);
        } else {
            self.consume(1);
            self.resync_candidates = self.resync_candidates.wrapping_add(1);
        }
        Some(result)
    }

    /// Drop the first `k` bytes held.
    fn consume(&mut self, k: usize) {
        self.win.copy_within(k..self.len, 0);
        self.len -= k;
    }
}

impl Default for FrameReceiver {
    fn default() -> Self {
        Self::new()
    }
}
