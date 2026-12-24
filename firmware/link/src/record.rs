//! The bench stand-in's records (design §13 stage 2; plan Task 10): what the stand-in streams to
//! the PC over USB, and what the PC sends it. Not part of the link's format (§8): the link's
//! bytes ride inside these records, unchanged.
//!
//! Each record, either way, every field little-endian:
//!
//! | Bytes | Content |
//! |---|---|
//! | 0 | `0x5A`, the record sync ([`RECORD_SYNC`]) |
//! | 1 | the kind |
//! | 2 | n, the payload's length in bytes |
//! | 3 … 2 + n | the payload |
//! | last 2 | CRC-16/IBM-3740 (the link's CRC, §8.7) over bytes 1 to 2 + n |
//!
//! Kinds, stand-in to PC (a cycle is a system cycle of the stand-in's 150 MHz clock, counted from
//! the cycle its PIO state machines were enabled together; a statement of the stand-in's own
//! clock, never a measured time):
//!
//! | Kind | Name | Payload |
//! |---|---|---|
//! | `0x01` | FRAME | the tick's cycle (u64), then the frame's bytes, `0xA5` to CRC (1 to 41) |
//! | `0x02` | BAD_FRAME | the tick's cycle (u64), why (u8), a (u16), b (u16): 13 bytes |
//! | `0x03` | EDGE | the line (u8: 0 PD1, 1 PD2), the level (u8: 1 lit), the cycle (u64): 10 bytes |
//! | `0x04` | COMMAND | the cycle of the tick that carried its first chunk (u64), the chunks (1 to 16) |
//! | `0x05` | LOST | records not sent, ticks sent from an empty FIFO, PIO words lost (u32 each): 12 bytes |
//! | `0x06` | SAMPLES | the first frame's tick cycle (u64), its byte 1 (u8), the channels (u16), the words (u8), the count of frames (u8), then per frame the named channels (i16 each, channel order), the slow word and the digital word if named (u16 each): 13 to 255 bytes |
//!
//! and PC to stand-in:
//!
//! | Kind | Name | Payload |
//! |---|---|---|
//! | `0x81` | SEND | a command's flagged chunks (1 to 16), sent on consecutive ticks |
//! | `0x82` | CAPTURE | the channels (u16, bit k channel k), the words (u8: bit 0 the slow word, bit 1 the digital word, bit 2 whole frames): 3 bytes |
//!
//! **The capture subset (backlog XH-014's ruling).** Full Speed USB cannot carry a FRAME record of
//! every frame, so a bench test names what it reads with CAPTURE and the stand-in sends only that:
//! SAMPLES records, each of up to 255 consecutive good frames (`frame_lo` and the counter each
//! stepping by one, each tick one period after the last), with the named channels and words of each. A
//! CAPTURE of whole frames (bit 2 alone, channels 0) goes back to FRAME records, as at power-up. A
//! good frame that lacks something the subset names (a channel past its `n_ch`, a word its layout
//! does not carry) goes as a whole FRAME record. BAD_FRAME, EDGE, COMMAND and LOST are sent in
//! either mode.
//!
//! A FRAME's or BAD_FRAME's tick is the latest tick the stand-in sent, before the frame's last
//! byte arrived, whose `frame_lo` is the frame's (a BAD_FRAME's: the latest tick). BAD_FRAME's
//! why, with a and b (0 where unused): 1 no sync, 2 short, 3 bad layout (a = byte 2), 4 bad n_ch
//! (a = n_ch), 5 bad CRC (a = got, b = want), each as `FrameError`; 6 a byte whose stop bit was dark
//! (a = the byte), which the receiver drops. An EDGE's cycle is the cycle the transition arrived at
//! the pin (`xmultitap_pio::standin`). A SAMPLES record's frame `i` (from 0) is the `i`-th after its
//! first: byte 1 stepped `i` times by [`next_seq`] (the counter and `frame_lo` each one on, §8.3),
//! its tick `i` periods after the record's. A chunk in COMMAND or SEND has its command flag (bit 5) set and
//! bits 7..6 clear (§8.2, §8.5). LOST counts since the last LOST record; the stand-in sends one
//! whenever any count is not zero, so a recording is never silently short.
//!
//! `tools/standin.py` reads and writes the same records, written from this table independently;
//! `tests/fixtures/standin-records.json` holds cases it wrote, which `tests/record.rs` reproduces.

use crate::consts::{CHUNK_FLAG, FRAME_MAX};
use crate::crc::crc16;
use crate::frame::FrameError;

/// A record's first byte.
pub const RECORD_SYNC: u8 = 0x5A;

/// The most chunks a COMMAND or SEND carries: twice v1.2's longest command, so that a bench test
/// can send a run too long on purpose (a bad length, §8.5).
pub const CHUNKS_MAX: usize = 16;

/// The longest payload any kind takes: a SAMPLES record's, the most one length byte can say.
pub const PAYLOAD_MAX: usize = 255;

/// The longest record: sync, kind, length, the longest payload and the CRC, 3 + 255 + 2 bytes.
pub const RECORD_MAX: usize = 3 + PAYLOAD_MAX + 2;

/// The bytes before a SAMPLES record's frames: cycle 8, byte 1, channels 2, words, count.
pub const SAMPLES_HEADER: usize = 13;

/// The most bytes of frames a SAMPLES record carries.
pub const SAMPLES_DATA_MAX: usize = PAYLOAD_MAX - SAMPLES_HEADER;

/// The most frames a SAMPLES record carries (its count is one byte).
pub const SAMPLES_FRAMES_MAX: usize = 255;

/// The edge lines a record may name: PD1 and PD2 (design §5.4).
pub const EDGE_LINES: u8 = 2;

const KIND_FRAME: u8 = 0x01;
const KIND_BAD_FRAME: u8 = 0x02;
const KIND_EDGE: u8 = 0x03;
const KIND_COMMAND: u8 = 0x04;
const KIND_LOST: u8 = 0x05;
const KIND_SAMPLES: u8 = 0x06;
const KIND_SEND: u8 = 0x81;
const KIND_CAPTURE: u8 = 0x82;

/// A CAPTURE's or SAMPLES record's words: the slow word.
pub const WORD_SLOW: u8 = 1 << 0;
/// The digital word.
pub const WORD_DIGITAL: u8 = 1 << 1;
/// CAPTURE only: whole frames, as FRAME records (channels 0, no other bit).
pub const WHOLE_FRAMES: u8 = 1 << 2;

/// Byte 1 (`seq`) of the frame after one with this byte 1: the 6-bit counter one on (it advances
/// once per frame sent, §8.3) and `frame_lo` one on (the next tick's).
pub const fn next_seq(seq: u8) -> u8 {
    ((seq >> 2).wrapping_add(1) & 63) << 2 | (seq.wrapping_add(1) & 3)
}

/// What the stand-in sends of each good frame (see the module's description).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Capture {
    /// Bit k: channel k.
    pub channels: u16,
    /// [`WORD_SLOW`], [`WORD_DIGITAL`], or [`WHOLE_FRAMES`] alone.
    pub words: u8,
}

impl Capture {
    /// Whole frames, as FRAME records: the stand-in's state at power-up.
    pub const WHOLE: Capture = Capture { channels: 0, words: WHOLE_FRAMES };

    /// Whether a CAPTURE may carry it: no word bit past 2, and whole frames alone.
    pub const fn is_valid(&self) -> bool {
        if self.words & WHOLE_FRAMES != 0 {
            return self.words == WHOLE_FRAMES && self.channels == 0;
        }
        self.words & !(WORD_SLOW | WORD_DIGITAL) == 0
    }

    /// Whole frames.
    pub const fn is_whole(&self) -> bool {
        self.words & WHOLE_FRAMES != 0
    }

    /// The bytes one frame takes in a SAMPLES record of this subset.
    pub const fn bytes_per_frame(&self) -> usize {
        2 * (self.channels.count_ones() as usize
            + (self.words & WORD_SLOW != 0) as usize
            + (self.words & WORD_DIGITAL != 0) as usize)
    }

    /// The most frames one SAMPLES record of this subset carries.
    pub const fn frames_per_record(&self) -> usize {
        let per = self.bytes_per_frame();
        if per == 0 || SAMPLES_DATA_MAX / per > SAMPLES_FRAMES_MAX {
            SAMPLES_FRAMES_MAX
        } else {
            SAMPLES_DATA_MAX / per
        }
    }
}

/// Why the stand-in's receiver gave no good frame.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BadFrame {
    /// The link's frame receiver refused a candidate (`FrameReceiver`).
    Frame(FrameError),
    /// `frame_rx` read a byte whose stop bit was dark; the byte was not passed to the receiver.
    DarkStopBit(u8),
}

/// One record. Arrays hold zeros past their length, so equal records compare equal.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Record {
    Frame { tick_cycle: u64, len: u8, bytes: [u8; FRAME_MAX] },
    BadFrame { tick_cycle: u64, why: BadFrame },
    Edge { line: u8, lit: bool, cycle: u64 },
    Command { tick_cycle: u64, len: u8, chunks: [u8; CHUNKS_MAX] },
    Lost { records: u32, underruns: u32, overflows: u32 },
    /// Consecutive good frames' named parts: `count` frames of `subset.bytes_per_frame()` bytes,
    /// `data` holding them, little-endian, in its first `count × bytes_per_frame` bytes.
    Samples { tick_cycle: u64, seq: u8, subset: Capture, count: u8, data: [u8; SAMPLES_DATA_MAX] },
    Send { len: u8, chunks: [u8; CHUNKS_MAX] },
    Capture(Capture),
}

/// Why bytes are not a record.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RecordError {
    /// Too few bytes yet (or none).
    Short,
    /// The first byte is not `0x5A`.
    NoSync,
    /// A kind this table does not have.
    UnknownKind(u8),
    /// A payload length the kind does not take.
    BadLength { kind: u8, n: u8 },
    /// The CRC in the record (`got`) differs from the one recomputed (`want`).
    BadCrc { got: u16, want: u16 },
    /// A field outside its range (a line or level above 1, a chunk without its flag, a BAD_FRAME
    /// field that should be 0, an unknown reason, a CAPTURE's words not as `Capture::is_valid`
    /// says, a SAMPLES record whose count and length disagree).
    BadValue,
}

/// Whether a byte is a command chunk as a record carries it: flag set, bits 7..6 clear.
const fn is_chunk(b: u8) -> bool {
    b & 0xE0 == CHUNK_FLAG
}

fn chunks_ok(chunks: &[u8]) -> bool {
    (1..=CHUNKS_MAX).contains(&chunks.len()) && chunks.iter().all(|&b| is_chunk(b))
}

impl Record {
    /// A FRAME record of 1 to 41 bytes; none for any other length.
    pub fn frame(tick_cycle: u64, frame: &[u8]) -> Option<Record> {
        if !(1..=FRAME_MAX).contains(&frame.len()) {
            return None;
        }
        let mut bytes = [0u8; FRAME_MAX];
        bytes[..frame.len()].copy_from_slice(frame);
        Some(Record::Frame { tick_cycle, len: frame.len() as u8, bytes })
    }

    /// A COMMAND record of 1 to 16 command chunks; none otherwise.
    pub fn command(tick_cycle: u64, chunks: &[u8]) -> Option<Record> {
        let (len, chunks) = chunk_array(chunks)?;
        Some(Record::Command { tick_cycle, len, chunks })
    }

    /// A SEND record of 1 to 16 command chunks; none otherwise.
    pub fn send(chunks: &[u8]) -> Option<Record> {
        let (len, chunks) = chunk_array(chunks)?;
        Some(Record::Send { len, chunks })
    }

    /// A SAMPLES record of `count` frames whose bytes are `data`; none for a subset of whole
    /// frames or a CAPTURE could not carry, no frames, more than 255, or data of another length.
    pub fn samples(tick_cycle: u64, seq: u8, subset: Capture, count: usize, data: &[u8]) -> Option<Record> {
        if !subset.is_valid() || subset.is_whole() || !(1..=subset.frames_per_record()).contains(&count) {
            return None;
        }
        if data.len() != count * subset.bytes_per_frame() {
            return None;
        }
        let mut out = [0u8; SAMPLES_DATA_MAX];
        out[..data.len()].copy_from_slice(data);
        Some(Record::Samples { tick_cycle, seq, subset, count: count as u8, data: out })
    }

    /// A FRAME's bytes, a COMMAND's or SEND's chunks, a SAMPLES record's frames; empty for the
    /// other kinds.
    pub fn data(&self) -> &[u8] {
        match self {
            Record::Frame { len, bytes, .. } => &bytes[..*len as usize],
            Record::Command { len, chunks, .. } | Record::Send { len, chunks } => &chunks[..*len as usize],
            // Saturated, so a record built by hand with too many frames is refused, not a panic.
            Record::Samples { subset, count, data, .. } => {
                &data[..(*count as usize * subset.bytes_per_frame()).min(SAMPLES_DATA_MAX)]
            }
            _ => &[],
        }
    }
}

fn chunk_array(chunks: &[u8]) -> Option<(u8, [u8; CHUNKS_MAX])> {
    if !chunks_ok(chunks) {
        return None;
    }
    let mut out = [0u8; CHUNKS_MAX];
    out[..chunks.len()].copy_from_slice(chunks);
    Some((chunks.len() as u8, out))
}

/// BAD_FRAME's (why, a, b).
const fn bad_frame_fields(why: BadFrame) -> (u8, u16, u16) {
    match why {
        BadFrame::Frame(FrameError::NoSync) => (1, 0, 0),
        BadFrame::Frame(FrameError::Short) => (2, 0, 0),
        BadFrame::Frame(FrameError::BadLayout(b)) => (3, b as u16, 0),
        BadFrame::Frame(FrameError::BadNch(n)) => (4, n as u16, 0),
        BadFrame::Frame(FrameError::BadCrc { got, want }) => (5, got, want),
        BadFrame::DarkStopBit(b) => (6, b as u16, 0),
    }
}

/// BAD_FRAME's fields read back; `None` for an unknown reason, or a field that is not as
/// `bad_frame_fields` writes it.
fn bad_frame_from(why: u8, a: u16, b: u16) -> Option<BadFrame> {
    let byte = u8::try_from(a).ok();
    let r = match why {
        1 => BadFrame::Frame(FrameError::NoSync),
        2 => BadFrame::Frame(FrameError::Short),
        3 => BadFrame::Frame(FrameError::BadLayout(byte?)),
        4 => BadFrame::Frame(FrameError::BadNch(byte?)),
        5 => BadFrame::Frame(FrameError::BadCrc { got: a, want: b }),
        6 => BadFrame::DarkStopBit(byte?),
        _ => return None,
    };
    (bad_frame_fields(r) == (why, a, b)).then_some(r)
}

/// The payload lengths each kind takes, `None` for no such kind.
const fn lengths(kind: u8) -> Option<(usize, usize)> {
    match kind {
        KIND_FRAME => Some((8 + 1, 8 + FRAME_MAX)),
        KIND_BAD_FRAME => Some((13, 13)),
        KIND_EDGE => Some((10, 10)),
        KIND_COMMAND => Some((8 + 1, 8 + CHUNKS_MAX)),
        KIND_LOST => Some((12, 12)),
        KIND_SAMPLES => Some((SAMPLES_HEADER, PAYLOAD_MAX)),
        KIND_SEND => Some((1, CHUNKS_MAX)),
        KIND_CAPTURE => Some((3, 3)),
        _ => None,
    }
}

/// Write `r` into `out` and return its length. A record that could not be read back is not
/// written: an EDGE on a line above 1, a CAPTURE a CAPTURE may not carry, or a SAMPLES record
/// `Record::samples` would refuse gives 0 and `out` is unchanged (the constructors refuse the
/// other kinds' bad values).
pub fn encode_record(r: &Record, out: &mut [u8; RECORD_MAX]) -> usize {
    let mut p = [0u8; PAYLOAD_MAX];
    let (kind, n) = match *r {
        Record::Frame { tick_cycle, len, bytes } => {
            p[..8].copy_from_slice(&tick_cycle.to_le_bytes());
            p[8..8 + len as usize].copy_from_slice(&bytes[..len as usize]);
            (KIND_FRAME, 8 + len as usize)
        }
        Record::BadFrame { tick_cycle, why } => {
            let (code, a, b) = bad_frame_fields(why);
            p[..8].copy_from_slice(&tick_cycle.to_le_bytes());
            p[8] = code;
            p[9..11].copy_from_slice(&a.to_le_bytes());
            p[11..13].copy_from_slice(&b.to_le_bytes());
            (KIND_BAD_FRAME, 13)
        }
        Record::Edge { line, lit, cycle } => {
            if line >= EDGE_LINES {
                return 0;
            }
            p[0] = line;
            p[1] = lit as u8;
            p[2..10].copy_from_slice(&cycle.to_le_bytes());
            (KIND_EDGE, 10)
        }
        Record::Command { tick_cycle, len, chunks } => {
            p[..8].copy_from_slice(&tick_cycle.to_le_bytes());
            p[8..8 + len as usize].copy_from_slice(&chunks[..len as usize]);
            (KIND_COMMAND, 8 + len as usize)
        }
        Record::Lost { records, underruns, overflows } => {
            p[..4].copy_from_slice(&records.to_le_bytes());
            p[4..8].copy_from_slice(&underruns.to_le_bytes());
            p[8..12].copy_from_slice(&overflows.to_le_bytes());
            (KIND_LOST, 12)
        }
        Record::Samples { tick_cycle, seq, subset, count, .. } => {
            if Record::samples(tick_cycle, seq, subset, count as usize, r.data()).is_none() {
                return 0;
            }
            let data = r.data();
            p[..8].copy_from_slice(&tick_cycle.to_le_bytes());
            p[8] = seq;
            p[9..11].copy_from_slice(&subset.channels.to_le_bytes());
            p[11] = subset.words;
            p[12] = count;
            p[SAMPLES_HEADER..SAMPLES_HEADER + data.len()].copy_from_slice(data);
            (KIND_SAMPLES, SAMPLES_HEADER + data.len())
        }
        Record::Send { len, chunks } => {
            p[..len as usize].copy_from_slice(&chunks[..len as usize]);
            (KIND_SEND, len as usize)
        }
        Record::Capture(c) => {
            if !c.is_valid() {
                return 0;
            }
            p[..2].copy_from_slice(&c.channels.to_le_bytes());
            p[2] = c.words;
            (KIND_CAPTURE, 3)
        }
    };
    match lengths(kind) {
        Some((lo, hi)) if (lo..=hi).contains(&n) => {}
        _ => return 0,
    }
    out[0] = RECORD_SYNC;
    out[1] = kind;
    out[2] = n as u8;
    out[3..3 + n].copy_from_slice(&p[..n]);
    let crc = crc16(&out[1..3 + n]);
    out[3 + n..5 + n].copy_from_slice(&crc.to_le_bytes());
    5 + n
}

/// Read one record from the start of `bytes`; give it and its length. Bytes after it are not
/// read.
///
/// Judged in this order, the first failure wins: no byte → `Short`; a first byte other than
/// `0x5A` → `NoSync`; fewer than 3 bytes → `Short`; an unknown kind → `UnknownKind`; a length
/// the kind does not take → `BadLength`; fewer bytes than the record → `Short`; the CRC →
/// `BadCrc`; a field out of range → `BadValue`.
pub fn decode_record(bytes: &[u8]) -> Result<(Record, usize), RecordError> {
    match bytes.first() {
        None => return Err(RecordError::Short),
        Some(&b) if b != RECORD_SYNC => return Err(RecordError::NoSync),
        Some(_) => {}
    }
    if bytes.len() < 3 {
        return Err(RecordError::Short);
    }
    let (kind, n) = (bytes[1], bytes[2]);
    let (lo, hi) = lengths(kind).ok_or(RecordError::UnknownKind(kind))?;
    if !(lo..=hi).contains(&(n as usize)) {
        return Err(RecordError::BadLength { kind, n });
    }
    let n = n as usize;
    let total = 5 + n;
    if bytes.len() < total {
        return Err(RecordError::Short);
    }
    let got = u16::from_le_bytes([bytes[3 + n], bytes[4 + n]]);
    let want = crc16(&bytes[1..3 + n]);
    if got != want {
        return Err(RecordError::BadCrc { got, want });
    }
    let p = &bytes[3..3 + n];
    let u64_at = |i: usize| u64::from_le_bytes(p[i..i + 8].try_into().unwrap());
    let u32_at = |i: usize| u32::from_le_bytes(p[i..i + 4].try_into().unwrap());
    let u16_at = |i: usize| u16::from_le_bytes([p[i], p[i + 1]]);
    let r = match kind {
        KIND_FRAME => Record::frame(u64_at(0), &p[8..]),
        KIND_BAD_FRAME => {
            bad_frame_from(p[8], u16_at(9), u16_at(11)).map(|why| Record::BadFrame { tick_cycle: u64_at(0), why })
        }
        KIND_EDGE => (p[0] < EDGE_LINES && p[1] <= 1).then(|| Record::Edge { line: p[0], lit: p[1] == 1, cycle: u64_at(2) }),
        KIND_COMMAND => Record::command(u64_at(0), &p[8..]),
        KIND_LOST => Some(Record::Lost { records: u32_at(0), underruns: u32_at(4), overflows: u32_at(8) }),
        KIND_SAMPLES => {
            let subset = Capture { channels: u16_at(9), words: p[11] };
            Record::samples(u64_at(0), p[8], subset, p[12] as usize, &p[SAMPLES_HEADER..])
        }
        KIND_CAPTURE => {
            let c = Capture { channels: u16_at(0), words: p[2] };
            c.is_valid().then_some(Record::Capture(c))
        }
        _ => Record::send(p),
    };
    r.map(|r| (r, total)).ok_or(RecordError::BadValue)
}

/// A byte-stream parser for records, as `FrameReceiver` is for frames: it skips bytes until a
/// `0x5A`, reads the record it begins, and after a failed one resumes at the byte after that
/// `0x5A`, so a corrupted record never swallows the good one behind it. It holds at most one
/// record's bytes and never allocates. Call [`RecordReceiver::poll`] until it gives `None`
/// after each `push`.
#[derive(Clone, Debug)]
pub struct RecordReceiver {
    win: [u8; RECORD_MAX],
    len: usize,
    failed: u32,
}

impl RecordReceiver {
    /// A receiver hunting for a record's `0x5A`.
    pub const fn new() -> Self {
        RecordReceiver { win: [0; RECORD_MAX], len: 0, failed: 0 }
    }

    /// Candidates that failed since `new`, wrapping.
    pub const fn failed(&self) -> u32 {
        self.failed
    }

    /// Take one byte; give the next result, if one is ready.
    pub fn push(&mut self, byte: u8) -> Option<Result<Record, RecordError>> {
        if self.len == 0 && byte != RECORD_SYNC {
            return None;
        }
        // As in FrameReceiver::push: a poll that gives nothing leaves at most RECORD_MAX - 1 bytes.
        self.win[self.len] = byte;
        self.len += 1;
        self.poll()
    }

    /// The next result the bytes already pushed complete, if any.
    pub fn poll(&mut self) -> Option<Result<Record, RecordError>> {
        match self.win[..self.len].iter().position(|&b| b == RECORD_SYNC) {
            None => {
                self.len = 0;
                return None;
            }
            Some(k) => self.consume(k),
        }
        match decode_record(&self.win[..self.len]) {
            Err(RecordError::Short) => None,
            Ok((r, n)) => {
                self.consume(n);
                Some(Ok(r))
            }
            Err(e) => {
                self.consume(1);
                self.failed = self.failed.wrapping_add(1);
                Some(Err(e))
            }
        }
    }

    fn consume(&mut self, k: usize) {
        self.win.copy_within(k..self.len, 0);
        self.len -= k;
    }
}

impl Default for RecordReceiver {
    fn default() -> Self {
        Self::new()
    }
}
