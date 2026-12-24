//! The bench stand-in (design §13 stage 2; plan Task 10): a Pico 2 that plays wl-sync's board on
//! the bench. It sends the hub ticks at 50 kHz from its own crystal, with commands the PC queues;
//! receives the hub's frames at 25 MBd; stamps the photodiode edge lines; and streams a record of
//! each over USB (`xmultitap_link::record`; `tools/standin.py` reads them).
//!
//! This library is everything between the PIO FIFOs and the USB, and runs on the host in
//! `tests/standin.rs`; `src/main.rs` is the Pico 2's glue around it. The PIO programs are in
//! `xmultitap_pio::standin`, proved on the interpreter (`tests/test_standin_pio.py`). Nothing here has
//! run on a Pico 2.
//!
//! What the stand-in can send: a FRAME record of a 27-byte frame is 40 bytes, so a record for
//! every frame at 50,000 a second is 2.0 MB/s, more than the Pico 2's Full Speed USB carries
//! (12 Mb/s, RP2350 data sheet §12.7.1) (ARITH). So a bench test names the part of each frame it
//! reads with a CAPTURE record (`xmultitap_link::record::Capture`; `tools/standin.py`'s `SUBSETS`), and
//! the stand-in sends SAMPLES records of consecutive frames with only that part: the two mics'
//! samples and the slow word take 323 kB/s (ARITH, `tools/standin.py`'s `subset_rate`). Records that still do not
//! fit the ring are not sent, and a LOST record counts them before the next record that is.

#![no_std]

pub mod edges;
pub mod ring;
pub mod ticks;

use xmultitap_link::consts::{FRAME_MAX, N_CH_MAX, SYNC};
use xmultitap_link::crc::crc16;
use xmultitap_link::frame::{DataFrame, FrameReceiver};
use xmultitap_link::record::{
    BadFrame, Capture, EDGE_LINES, RECORD_MAX, Record, RecordReceiver, SAMPLES_DATA_MAX, WORD_DIGITAL, WORD_SLOW,
    encode_record, next_seq,
};
use xmultitap_pio::standin::TICK_PERIOD_CYCLES;

use edges::{EdgeMerge, Machine};
use ring::Ring;
use ticks::Ticks;

/// A good frame's bytes, as they came: rebuilt from its fields, which a good frame's CRC proves
/// are the bytes sent. Unlike `encode_frame`, nothing is refused: a frame with a reserved digital
/// bit set is a good frame (§8.8) and comes back as it was.
pub fn raw_frame_bytes(f: &DataFrame, out: &mut [u8; FRAME_MAX]) -> usize {
    out[0] = SYNC;
    out[1] = f.counter << 2 | f.frame_lo;
    out[2] = f.layout.bits() << 6 | f.n_ch;
    let mut at = 3;
    for v in &f.channels[..f.n_ch as usize] {
        out[at..at + 2].copy_from_slice(&v.to_le_bytes());
        at += 2;
    }
    for (carried, word) in [(f.layout.has_slow(), f.slow), (f.layout.has_digital(), f.digital)] {
        if carried {
            out[at..at + 2].copy_from_slice(&word.to_le_bytes());
            at += 2;
        }
    }
    let crc = crc16(&out[1..at]);
    out[at..at + 2].copy_from_slice(&crc.to_le_bytes());
    at + 2
}

/// Counts a LOST record carries, since the last one sent.
#[derive(Clone, Copy, Default)]
struct Lost {
    records: u32,
    underruns: u32,
    overflows: u32,
}

impl Lost {
    fn any(&self) -> bool {
        self.records != 0 || self.underruns != 0 || self.overflows != 0
    }
}

/// Whether a good frame carries everything a subset names: each channel within its `n_ch`, and
/// each word its layout carries.
pub fn carries(f: &DataFrame, c: Capture) -> bool {
    let channels_ok = (c.channels as u32) >> f.n_ch == 0;
    let slow_ok = c.words & WORD_SLOW == 0 || f.layout.has_slow();
    let digital_ok = c.words & WORD_DIGITAL == 0 || f.layout.has_digital();
    channels_ok && slow_ok && digital_ok
}

/// The SAMPLES record being filled: consecutive frames of one subset.
struct Batch {
    count: usize,
    len: usize,
    first_cycle: u64,
    first_seq: u8,
    last_cycle: u64,
    last_seq: u8,
    data: [u8; SAMPLES_DATA_MAX],
}

impl Batch {
    const fn new() -> Self {
        Batch { count: 0, len: 0, first_cycle: 0, first_seq: 0, last_cycle: 0, last_seq: 0, data: [0; SAMPLES_DATA_MAX] }
    }

    /// Whether a frame with this byte 1 and tick follows the last one held.
    fn follows(&self, seq: u8, cycle: u64) -> bool {
        seq == next_seq(self.last_seq) && cycle == self.last_cycle + TICK_PERIOD_CYCLES as u64
    }

    fn put(&mut self, word: u16) {
        self.data[self.len..self.len + 2].copy_from_slice(&word.to_le_bytes());
        self.len += 2;
    }
}

/// The stand-in's state, on the core that serves the PIO. Records go into `out`, whole or not at
/// all; a record that does not fit is counted, and a LOST record with the counts goes before the
/// next one that does, so a recording is never short without saying so.
pub struct Standin<'r, const N: usize> {
    out: &'r Ring<N>,
    ticks: Ticks,
    frames: FrameReceiver,
    host: RecordReceiver,
    lines: [EdgeMerge; EDGE_LINES as usize],
    lost: Lost,
    capture: Capture,
    batch: Batch,
}

impl<'r, const N: usize> Standin<'r, N> {
    /// A stand-in whose `tick_tx` runs at clock divider `divider`, writing records to `out`.
    pub fn new(divider: u16, out: &'r Ring<N>) -> Self {
        Standin {
            out,
            ticks: Ticks::new(divider),
            frames: FrameReceiver::new(),
            host: RecordReceiver::new(),
            lines: [EdgeMerge::new(), EdgeMerge::new()],
            lost: Lost::default(),
            capture: Capture::WHOLE,
            batch: Batch::new(),
        }
    }

    /// What the stand-in sends of each good frame now: whole frames at power-up, then what the
    /// PC's last CAPTURE named.
    pub fn capture(&self) -> Capture {
        self.capture
    }

    /// Send the SAMPLES record being filled, if it holds a frame.
    pub fn flush_samples(&mut self) {
        let b = &self.batch;
        if b.count == 0 {
            return;
        }
        let r = Record::samples(b.first_cycle, b.first_seq, self.capture, b.count, &b.data[..b.len]);
        self.batch.count = 0;
        self.batch.len = 0;
        if let Some(r) = r {
            self.emit(&r);
        }
    }

    /// One good frame, ticked at `cycle`: whole, or its subset into the batch.
    fn on_good_frame(&mut self, f: &DataFrame, cycle: u64) {
        let c = self.capture;
        if c.is_whole() || !carries(f, c) {
            self.flush_samples();
            let mut bytes = [0u8; FRAME_MAX];
            let n = raw_frame_bytes(f, &mut bytes);
            if let Some(r) = Record::frame(cycle, &bytes[..n]) {
                self.emit(&r);
            }
            return;
        }
        let seq = f.counter << 2 | f.frame_lo;
        if self.batch.count > 0 && !self.batch.follows(seq, cycle) {
            self.flush_samples();
        }
        let b = &mut self.batch;
        if b.count == 0 {
            b.first_cycle = cycle;
            b.first_seq = seq;
        }
        for k in 0..N_CH_MAX {
            if c.channels >> k & 1 != 0 {
                b.put(f.channels[k] as u16);
            }
        }
        if c.words & WORD_SLOW != 0 {
            b.put(f.slow);
        }
        if c.words & WORD_DIGITAL != 0 {
            b.put(f.digital);
        }
        b.count += 1;
        b.last_cycle = cycle;
        b.last_seq = seq;
        if b.count == c.frames_per_record() {
            self.flush_samples();
        }
    }

    fn now(&self) -> u64 {
        self.ticks.latest().unwrap_or(0)
    }

    fn emit(&mut self, r: &Record) {
        if self.lost.any() && !self.try_lost() {
            self.lost.records = self.lost.records.wrapping_add(1);
            return;
        }
        let mut buf = [0u8; RECORD_MAX];
        let n = encode_record(r, &mut buf);
        if !self.out.push(&buf[..n]) {
            self.lost.records = self.lost.records.wrapping_add(1);
        }
    }

    fn try_lost(&mut self) -> bool {
        let l = self.lost;
        let r = Record::Lost { records: l.records, underruns: l.underruns, overflows: l.overflows };
        let mut buf = [0u8; RECORD_MAX];
        let n = encode_record(&r, &mut buf);
        let sent = self.out.push(&buf[..n]);
        if sent {
            self.lost = Lost::default();
        }
        sent
    }

    /// The next word to write to `tick_tx`'s FIFO.
    pub fn next_tick_word(&mut self) -> u32 {
        self.ticks.next_word()
    }

    /// A word `tick_tx` pushed back: a tick went out. A batch whose last frame is two periods old
    /// goes now: the frame after it has not come.
    pub fn on_tick_pushed(&mut self, word: u32) {
        if let Some(r) = self.ticks.on_pushed(word) {
            self.emit(&r);
        }
        self.lost.underruns = self.lost.underruns.wrapping_add(self.ticks.take_underruns());
        if self.batch.count > 0 && self.now() >= self.batch.last_cycle + 2 * TICK_PERIOD_CYCLES as u64 {
            self.flush_samples();
        }
    }

    /// A word `frame_rx` pushed: a byte, or one with a dark stop bit (bit 8), which is reported
    /// and not passed on.
    pub fn on_frame_word(&mut self, word: u32) {
        let byte = word as u8;
        if word & 0x100 != 0 {
            self.flush_samples();
            let r = Record::BadFrame { tick_cycle: self.now(), why: BadFrame::DarkStopBit(byte) };
            self.emit(&r);
            return;
        }
        let mut next = self.frames.push(byte);
        while let Some(result) = next {
            match result {
                Ok(f) => {
                    let tick = self.ticks.tick_cycle_for(f.frame_lo).unwrap_or(self.now());
                    self.on_good_frame(&f, tick);
                }
                Err(e) => {
                    // A batch's frames come before the failure, as they arrived.
                    self.flush_samples();
                    self.emit(&Record::BadFrame { tick_cycle: self.now(), why: BadFrame::Frame(e) });
                }
            }
            next = self.frames.poll();
        }
    }

    /// A word one of a line's `edge_stamp` machines pushed (line 0 PD1, 1 PD2).
    pub fn on_edge_word(&mut self, line: u8, m: Machine, word: u32) {
        let now = self.now();
        if let Some(merge) = self.lines.get_mut(line as usize) {
            merge.push(m, word, now);
        }
    }

    /// Record every edge known by now, line by line. Words a line could not hold count as
    /// overflows.
    pub fn poll_edges(&mut self) {
        let now = self.now();
        for line in 0..EDGE_LINES {
            let dropped = self.lines[line as usize].take_dropped();
            self.lost.overflows = self.lost.overflows.wrapping_add(dropped);
            while let Some((lit, cycle)) = self.lines[line as usize].pop(now) {
                self.emit(&Record::Edge { line, lit, cycle });
            }
        }
    }

    /// Bytes from the PC: each whole SEND record queues its command on the ticks, and each
    /// CAPTURE sets what is sent of each frame from the next frame on (the batch being filled
    /// goes first). A SEND the queue cannot take is dropped, and no COMMAND record comes back for
    /// it.
    pub fn on_host_bytes(&mut self, bytes: &[u8]) {
        for &b in bytes {
            let mut next = self.host.push(b);
            while let Some(result) = next {
                match result {
                    Ok(r @ Record::Send { .. }) => {
                        self.ticks.queue(r.data());
                    }
                    Ok(Record::Capture(c)) => {
                        self.flush_samples();
                        self.capture = c;
                    }
                    _ => {}
                }
                next = self.host.poll();
            }
        }
    }

    /// Words a PIO FIFO lost while full (the firmware reads FDEBUG's RXSTALL).
    pub fn on_overflows(&mut self, n: u32) {
        self.lost.overflows = self.lost.overflows.wrapping_add(n);
    }

    /// Send a LOST record now if anything was lost and it fits.
    pub fn flush_lost(&mut self) {
        if self.lost.any() {
            self.try_lost();
        }
    }
}
