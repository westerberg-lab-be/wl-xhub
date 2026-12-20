//! The bench stand-in (design §13 stage 2; plan Task 10): a Pico 2 that plays wl-sync's board on
//! the bench. It sends the hub ticks at 50 kHz from its own crystal, with commands the PC queues;
//! receives the hub's frames at 25 MBd; stamps the photodiode edge lines; and streams a record of
//! each over USB (`xhub_link::record`; `tools/standin.py` reads them).
//!
//! This library is everything between the PIO FIFOs and the USB, and runs on the host in
//! `tests/standin.rs`; `src/main.rs` is the Pico 2's glue around it. The PIO programs are in
//! `xhub_pio::standin`, proved on the interpreter (`tests/test_standin_pio.py`). Nothing here has
//! run on a Pico 2.
//!
//! What the stand-in can send: a FRAME record of a 27-byte frame is 40 bytes, so a record for
//! every frame at 50,000 a second is 2.0 MB/s, more than the Pico 2's Full Speed USB carries
//! (12 Mb/s, RP2350 data sheet §12.7.1) (ARITH). Records that do not fit the ring are not sent,
//! and a LOST record counts them before the next record that is (backlog XH-014).

#![no_std]

pub mod edges;
pub mod ring;
pub mod ticks;

use xhub_link::consts::{FRAME_MAX, SYNC};
use xhub_link::crc::crc16;
use xhub_link::frame::{DataFrame, FrameReceiver};
use xhub_link::record::{BadFrame, EDGE_LINES, RECORD_MAX, Record, RecordReceiver, encode_record};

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

    /// A word `tick_tx` pushed back: a tick went out.
    pub fn on_tick_pushed(&mut self, word: u32) {
        if let Some(r) = self.ticks.on_pushed(word) {
            self.emit(&r);
        }
        self.lost.underruns = self.lost.underruns.wrapping_add(self.ticks.take_underruns());
    }

    /// A word `frame_rx` pushed: a byte, or one with a dark stop bit (bit 8), which is reported
    /// and not passed on.
    pub fn on_frame_word(&mut self, word: u32) {
        let byte = word as u8;
        if word & 0x100 != 0 {
            let r = Record::BadFrame { tick_cycle: self.now(), why: BadFrame::DarkStopBit(byte) };
            self.emit(&r);
            return;
        }
        let mut next = self.frames.push(byte);
        while let Some(result) = next {
            let r = match result {
                Ok(f) => {
                    let mut bytes = [0u8; FRAME_MAX];
                    let n = raw_frame_bytes(&f, &mut bytes);
                    let tick = self.ticks.tick_cycle_for(f.frame_lo).unwrap_or(self.now());
                    Record::frame(tick, &bytes[..n])
                }
                Err(e) => Some(Record::BadFrame { tick_cycle: self.now(), why: BadFrame::Frame(e) }),
            };
            if let Some(r) = r {
                self.emit(&r);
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

    /// Bytes from the PC: each whole SEND record queues its command on the ticks. A SEND the
    /// queue cannot take is dropped, and no COMMAND record comes back for it.
    pub fn on_host_bytes(&mut self, bytes: &[u8]) {
        for &b in bytes {
            let mut next = self.host.push(b);
            while let Some(result) = next {
                if let Ok(r @ Record::Send { .. }) = result {
                    self.ticks.queue(r.data());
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
