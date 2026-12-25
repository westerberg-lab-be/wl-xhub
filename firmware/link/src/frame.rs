//! The board's tick byte (§8.2) and the hub's data frame (§8.3), as they are since format v1.2: byte 2 carries the
//! layout flag with n_ch, and the digital word (§8.8) follows the slow word.
//!
//! The golden files `golden/link-v1.3/cases.json`, made by the independent Python reference
//! `tools/linkref.py`, pin every byte here; `tests/frame.rs` reproduces each case.
//!
//! Hot path: nothing here allocates, logs, or loops past a frame's length.

use crate::consts::{CHUNK_FLAG as FLAG, FRAME_MAX, N_CH_MAX, N_CH_MIN, SYNC};
use crate::crc::crc16;
use crate::digital::{is_sendable, unknown_bits};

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

/// Which words follow the channels: byte 2's bits 7..6, the layout flag (§8.3). `01` is no
/// layout: a bad frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Layout {
    /// `00`: the slow word, then the digital word. The only layout at 25 MBd.
    Full,
    /// `10`: the slow word only (the 12.5 MBd fallback).
    SlowOnly,
    /// `11`: the digital word only (the 12.5 MBd fallback).
    DigitalOnly,
}

impl Layout {
    /// The flag's two bits.
    pub const fn bits(self) -> u8 {
        match self {
            Layout::Full => 0b00,
            Layout::SlowOnly => 0b10,
            Layout::DigitalOnly => 0b11,
        }
    }

    /// Whether the frame carries the slow word.
    pub const fn has_slow(self) -> bool {
        !matches!(self, Layout::DigitalOnly)
    }

    /// Whether the frame carries the digital word.
    pub const fn has_digital(self) -> bool {
        !matches!(self, Layout::SlowOnly)
    }

    /// The words after the channels: 2 or 1.
    const fn words(self) -> usize {
        self.has_slow() as usize + self.has_digital() as usize
    }
}

/// One hub → board data frame's fields (§8.3).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DataFrame {
    /// The hub's 6-bit frame counter, 0-63 (`seq` bits 7..2); it selects the slow word's sub-slot.
    pub counter: u8,
    /// `frame_lo` of the tick this frame answers, 0-3 (`seq` bits 1..0).
    pub frame_lo: u8,
    /// Which words follow the channels (byte 2's bits 7..6).
    pub layout: Layout,
    /// Channel words in the frame, 8-16 (9 since v1.2; byte 2's bits 4..0).
    pub n_ch: u8,
    /// Channel values, 16-bit two's complement, `NOT_MEASURED` (`0x8000`) for "not measured".
    /// Only the first `n_ch` are sent; a decoded frame has zeros after them.
    pub channels: [i16; N_CH_MAX],
    /// This frame's slow word (§8.4); 0 when the layout does not carry it.
    pub slow: u16,
    /// This frame's digital word (§8.8), as received, reserved bits included; 0 when the layout
    /// does not carry it.
    pub digital: u16,
}

/// Why bytes are not a good data frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FrameError {
    /// The first byte is not `0xA5`.
    NoSync,
    /// Too few bytes for the frame (or for its `n_ch`).
    Short,
    /// Byte 2 (carried whole) has the layout flag `01`, or its bit 5 set: a bad frame, handled
    /// like a CRC failure (§8.3).
    BadLayout(u8),
    /// `n_ch` outside 8-16: a bad frame, handled like a CRC failure (§8.3).
    BadNch(u8),
    /// The CRC in the frame (`got`) differs from the one recomputed over its bytes (`want`).
    BadCrc { got: u16, want: u16 },
}

/// The length of a frame carrying `n_ch` channels: 9 + 2 · `n_ch` bytes with both words, 7 + 2 ·
/// `n_ch` with one (§8.3).
const fn frame_len(n_ch: u8, layout: Layout) -> usize {
    5 + 2 * n_ch as usize + 2 * layout.words()
}

const fn n_ch_ok(n_ch: u8) -> bool {
    n_ch as usize >= N_CH_MIN && n_ch as usize <= N_CH_MAX
}

/// Byte 2's bit 5, which every version sends as zero.
const BYTE_2_BIT_5: u8 = 0x20;
/// Byte 2's n_ch, bits 4..0.
const BYTE_2_N_CH: u8 = 0x1F;

/// Byte 2 judged as soon as it arrives: the layout flag first (`01`, or bit 5 set: `BadLayout`),
/// then n_ch (outside 8-16: `BadNch`). Gives the layout and n_ch.
const fn judge_byte_2(b: u8) -> Result<(Layout, u8), FrameError> {
    let layout = match b >> 6 {
        0b00 => Layout::Full,
        0b10 => Layout::SlowOnly,
        0b11 => Layout::DigitalOnly,
        _ => return Err(FrameError::BadLayout(b)),
    };
    if b & BYTE_2_BIT_5 != 0 {
        return Err(FrameError::BadLayout(b));
    }
    let n_ch = b & BYTE_2_N_CH;
    if !n_ch_ok(n_ch) {
        return Err(FrameError::BadNch(n_ch));
    }
    Ok((layout, n_ch))
}

/// Write `f` as a data frame into `out` and return its length: 9 + 2 · `n_ch` for
/// `Layout::Full`, 7 + 2 · `n_ch` for the others.
///
/// Layout: `0xA5`; `seq` = counter << 2 | frame_lo; byte 2 = the layout flag << 6 | `n_ch`; the
/// first `n_ch` channels, each little-endian; the slow word, then the digital word, each
/// little-endian and each only if the layout carries it; the CRC-16/IBM-3740 over bytes 1 to the
/// one before it, little-endian. A frame that must never be sent is not written: the return is 0
/// and `out` is unchanged. That is `n_ch` outside 8-16, a counter above 63, `frame_lo` above 3, a
/// digital word with a reserved bit set or a state bit set under its not-measured bit (§8.8), or
/// a word the layout does not carry that is not 0 (the board would read it as 0).
pub fn encode_frame(f: &DataFrame, out: &mut [u8; FRAME_MAX]) -> usize {
    if !n_ch_ok(f.n_ch) || f.counter > 63 || f.frame_lo > 3 || !is_sendable(f.digital) {
        return 0;
    }
    if (!f.layout.has_slow() && f.slow != 0) || (!f.layout.has_digital() && f.digital != 0) {
        return 0;
    }
    let len = frame_len(f.n_ch, f.layout);
    out[0] = SYNC;
    out[1] = f.counter << 2 | f.frame_lo;
    out[2] = f.layout.bits() << 6 | f.n_ch;
    let mut at = 3;
    for value in &f.channels[..f.n_ch as usize] {
        out[at..at + 2].copy_from_slice(&value.to_le_bytes());
        at += 2;
    }
    if f.layout.has_slow() {
        out[at..at + 2].copy_from_slice(&f.slow.to_le_bytes());
        at += 2;
    }
    if f.layout.has_digital() {
        out[at..at + 2].copy_from_slice(&f.digital.to_le_bytes());
    }
    let crc = crc16(&out[1..len - 2]);
    out[len - 2..len].copy_from_slice(&crc.to_le_bytes());
    len
}

/// Read one data frame from the start of `bytes`; bytes after the frame are not read.
///
/// Judged in this order, the first failure wins: no byte at all → `Short`; a first byte other
/// than `0xA5` → `NoSync`; fewer than 3 bytes → `Short`; byte 2's layout flag `01` or its bit 5
/// set → `BadLayout`; `n_ch` outside 8-16 → `BadNch` (both judged before the length, so three
/// bytes are enough to refuse them); fewer bytes than the frame's length → `Short`; a CRC that
/// differs from the recomputed one → `BadCrc`.
///
/// The digital word is returned as received: a reserved bit set is never a failure (§8.8). A word
/// the layout does not carry is 0.
pub fn decode_frame(bytes: &[u8]) -> Result<DataFrame, FrameError> {
    match bytes.first() {
        None => return Err(FrameError::Short),
        Some(&b) if b != SYNC => return Err(FrameError::NoSync),
        Some(_) => {}
    }
    if bytes.len() < 3 {
        return Err(FrameError::Short);
    }
    let (layout, n_ch) = judge_byte_2(bytes[2])?;
    let len = frame_len(n_ch, layout);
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
    let word = |at: usize| u16::from_le_bytes([bytes[at], bytes[at + 1]]);
    let words_at = 3 + 2 * n_ch as usize;
    Ok(DataFrame {
        counter: bytes[1] >> 2,
        frame_lo: bytes[1] & 0b11,
        layout,
        n_ch,
        channels,
        slow: if layout.has_slow() { word(words_at) } else { 0 },
        digital: if layout.has_digital() { word(len - 4) } else { 0 },
    })
}

/// The bytes a receiver holds at most: one frame's worth (see `push`).
const WINDOW: usize = FRAME_MAX;

/// The board side's byte-stream parser, used by the simulated board and the stand-in. Its rule
/// is the reference receiver's, written out in `golden/link-v1.3/README.md`:
///
/// - Hunting, it skips every byte other than `0xA5` (the hub's idle `0x55` among them).
/// - A `0xA5` begins a candidate frame. Its third byte is judged at once: a layout flag `01` or
///   bit 5 set fails the candidate (`BadLayout`), then an `n_ch` outside 8-16 (`BadNch`).
///   Otherwise it ends at the frame's length after its `0xA5` and is judged by its CRC.
/// - After a good frame, hunting resumes after its last byte. After a failed candidate, it
///   resumes at the byte after the candidate's `0xA5`: the candidate's other bytes are scanned
///   again, so a frame cut short never swallows the good frame behind it.
/// - [`FrameReceiver::resync_candidates`] counts every candidate that fails, those found while
///   scanning again included: a diagnostic of its hunting (agreed with wl-sync, 2026-12-19). It
///   is not the board's bad-frame count, which is per tick (§8.7) and needs the tick clock this
///   parser does not see; the simulated board (the plan's Task 8) keeps that one.
/// - [`FrameReceiver::unknown_inputs`] counts good frames whose digital word has a reserved bit
///   set, one each (§8.8). Such a frame is yielded as `Ok` like any other: forward compatibility,
///   never a bad frame. One frame answers one tick, so it is at most one count a tick.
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
    /// Good frames with a reserved digital bit set, wrapping.
    unknown_inputs: u32,
}

impl FrameReceiver {
    /// A receiver hunting for a frame's `0xA5`.
    pub const fn new() -> Self {
        FrameReceiver { win: [0; WINDOW], len: 0, resync_candidates: 0, unknown_inputs: 0 }
    }

    /// Every sync candidate that has failed (`BadNch` or `BadCrc`) since `new`, wrapping at 2³².
    /// A diagnostic only; see the type's description.
    pub const fn resync_candidates(&self) -> u32 {
        self.resync_candidates
    }

    /// Good frames whose digital word had a reserved bit set (§8.8) since `new`, wrapping at 2³².
    pub const fn unknown_inputs(&self) -> u32 {
        self.unknown_inputs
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
        let (layout, n_ch) = match judge_byte_2(self.win[2]) {
            Ok(fields) => fields,
            Err(e) => {
                self.consume(1); // scan again from the byte after this 0xA5
                self.resync_candidates = self.resync_candidates.wrapping_add(1);
                return Some(Err(e));
            }
        };
        let len = frame_len(n_ch, layout);
        if self.len < len {
            return None;
        }
        let result = decode_frame(&self.win[..len]);
        if let Ok(f) = &result {
            if unknown_bits(f.digital) != 0 {
                self.unknown_inputs = self.unknown_inputs.wrapping_add(1);
            }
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
