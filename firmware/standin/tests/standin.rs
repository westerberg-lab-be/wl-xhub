//! The stand-in's logic on the host (sim first): everything its firmware does between the PIO
//! FIFOs and the USB, fed the words the PIO programs give (`xmultitap_pio::standin`, proved on the
//! interpreter in `tests/test_standin_pio.py`), with the records it streams read back by
//! `xmultitap_link::record`. Nothing here has run on a Pico 2.

use std::sync::Arc;

use xmultitap_link::command::{Command, CommandParser, Verdict, encode_command};
use xmultitap_link::consts::{FRAME_MAX, NOT_MEASURED};
use xmultitap_link::frame::{DataFrame, FrameError, Layout, decode_frame, encode_frame};
use xmultitap_link::record::{
    BadFrame, Capture, RECORD_MAX, Record, WHOLE_FRAMES, WORD_DIGITAL, WORD_SLOW, decode_record, encode_record,
    next_seq,
};
use xmultitap_pio::standin::{
    EDGE_FIRST_LOOK_A, EDGE_FIRST_LOOK_B, EDGE_LEVEL, INPUT_SYNC_CYCLES, TICK_FED, TICK_PERIOD_CYCLES,
    tick_start_cycle,
};
use xmultitap_standin::edges::{EdgeMerge, Machine, unwrap};
use xmultitap_standin::ring::Ring;
use xmultitap_standin::ticks::{FIRST_CHUNK, Ticks};
use xmultitap_standin::{Standin, raw_frame_bytes};

// --- the ring ------------------------------------------------------------------------------------

#[test]
fn test_the_ring_takes_a_record_whole_or_not_at_all() {
    let ring: Ring<16> = Ring::new();
    assert!(ring.push(&[1; 10]));
    assert!(!ring.push(&[2; 7]), "7 bytes do not fit in the 6 left");
    assert_eq!(ring.len(), 10);
    assert!(ring.push(&[3; 6]));
    let mut out = [0u8; 16];
    assert_eq!(ring.peek(&mut out[..4]), 4);
    ring.consume(4);
    assert_eq!(ring.peek(&mut out), 12);
    assert_eq!(&out[..12], &[1, 1, 1, 1, 1, 1, 3, 3, 3, 3, 3, 3]);
    ring.consume(12);
    // Across the end of its array, many times.
    for k in 0..100u8 {
        assert!(ring.push(&[k, k.wrapping_add(1), k.wrapping_add(2)]));
        assert_eq!(ring.peek(&mut out), 3);
        assert_eq!(&out[..3], &[k, k.wrapping_add(1), k.wrapping_add(2)]);
        ring.consume(3);
    }
    assert_eq!(ring.len(), 0);
}

#[test]
fn test_the_ring_between_two_threads_loses_and_reorders_nothing() {
    let ring: Arc<Ring<64>> = Arc::new(Ring::new());
    let producer = {
        let ring = ring.clone();
        std::thread::spawn(move || {
            let mut refused = 0u64;
            for k in 0..20_000u32 {
                let rec = [(k >> 8) as u8, k as u8, (k >> 8) as u8 ^ 0xFF];
                while !ring.push(&rec) {
                    refused += 1;
                    std::thread::yield_now();
                }
            }
            refused
        })
    };
    let mut got = Vec::new();
    let mut out = [0u8; 64];
    while got.len() < 60_000 {
        let n = ring.peek(&mut out);
        got.extend_from_slice(&out[..n]);
        ring.consume(n);
    }
    producer.join().unwrap();
    for (k, rec) in got.chunks(3).enumerate() {
        assert_eq!(rec, &[(k >> 8) as u8, k as u8, (k >> 8) as u8 ^ 0xFF], "record {k}");
    }
}

// --- the ticks -----------------------------------------------------------------------------------

/// The tick bytes of `n` ticks, each word fed straight back as tick_tx pushes it.
fn run_ticks(t: &mut Ticks, n: usize, records: &mut Vec<Record>) -> Vec<u8> {
    let mut bytes = Vec::new();
    for _ in 0..n {
        let w = t.next_word();
        assert_eq!(w & TICK_FED, TICK_FED);
        bytes.push(w as u8);
        if let Some(r) = t.on_pushed(w) {
            records.push(r);
        }
    }
    bytes
}

fn chunks(c: Command) -> Vec<u8> {
    let mut out = [0u8; 8];
    let n = encode_command(c, &mut out);
    out[..n].to_vec()
}

#[test]
fn test_ticks_count_frame_lo_and_frame_each_command_with_idle_chunks() {
    let mut t = Ticks::new(1);
    let pd = Command::PdThresh { pd1: 819, pd2: 2048 };
    let lever = Command::LeverThresh { threshold: 16384, hysteresis: 1638 };
    assert!(t.queue(&chunks(pd)));
    assert!(t.queue(&chunks(Command::Ping)));
    assert!(t.queue(&chunks(lever)));
    let quiet = Command::SlowBus { mode: 3, seconds: 90 };
    assert!(t.queue(&chunks(quiet)));
    let mut records = Vec::new();
    let bytes = run_ticks(&mut t, 40, &mut records);
    // frame_lo counts 0, 1, 2, 3, 0, ...
    assert!(bytes.iter().enumerate().all(|(k, b)| b >> 6 == (k % 4) as u8));
    // The hub's own parser reads the four commands, in order, from the chunks.
    let mut parser = CommandParser::new();
    let verdicts: Vec<Verdict> = bytes.iter().filter_map(|b| parser.on_chunk(b & 0x3F)).collect();
    let accepted: Vec<Command> = verdicts
        .iter()
        .map(|v| match v {
            Verdict::Accepted { cmd, .. } => *cmd,
            other => panic!("{other:?}"),
        })
        .collect();
    assert_eq!(accepted, [pd, Command::Ping, lever, quiet]);
    // Each command is announced once, at the tick that carried its first chunk.
    let first: Vec<usize> = bytes
        .iter()
        .enumerate()
        .filter(|(k, b)| *b & 0x20 != 0 && (*k == 0 || bytes[k - 1] & 0x20 == 0))
        .map(|(k, _)| k)
        .collect();
    assert_eq!(first.len(), 4);
    assert_eq!(bytes[0] & 0x20, 0, "a command is never the first tick: an idle chunk comes first");
    let want: Vec<Record> = first
        .iter()
        .zip([pd, Command::Ping, lever, quiet])
        .map(|(&k, c)| Record::command(tick_start_cycle(1, k as u64), &chunks(c)).unwrap())
        .collect();
    assert_eq!(records, want);
}

#[test]
fn test_ticks_mark_only_a_command_s_first_chunk() {
    let mut t = Ticks::new(1);
    t.queue(&chunks(Command::Ping));
    let words: Vec<u32> = (0..6).map(|_| t.next_word()).collect();
    let marked: Vec<usize> = (0..6).filter(|&k| words[k] & FIRST_CHUNK != 0).collect();
    assert_eq!(marked, [1]);
}

#[test]
fn test_ticks_refuse_what_is_not_a_command_or_does_not_fit() {
    let mut t = Ticks::new(1);
    assert!(!t.queue(&[]));
    assert!(!t.queue(&[0x01]), "a chunk without its flag");
    assert!(!t.queue(&[0x21; 17]));
    let mut queued = 0;
    while t.queue(&[0x22, 0x22]) {
        queued += 1;
    }
    assert!(queued >= 4, "{queued}");
}

#[test]
fn test_each_tick_s_cycle_and_the_latest_for_each_frame_lo() {
    let mut t = Ticks::new(1);
    let mut records = Vec::new();
    assert_eq!(t.latest(), None);
    run_ticks(&mut t, 6, &mut records);
    let at = |k: u64| tick_start_cycle(1, k);
    assert_eq!(t.latest(), Some(at(5)));
    assert_eq!(t.tick_cycle_for(1), Some(at(5)));
    assert_eq!(t.tick_cycle_for(0), Some(at(4)));
    assert_eq!(t.tick_cycle_for(3), Some(at(3)));
    assert_eq!(t.tick_cycle_for(2), Some(at(2)));
    assert_eq!(at(1) - at(0), TICK_PERIOD_CYCLES as u64);
    // An underrun: tick_tx sent 0x00 from an empty FIFO and pushed 0. It is a tick all the same
    // (frame_lo 0), and counted.
    assert_eq!(t.on_pushed(0), None);
    assert_eq!(t.underruns(), 1);
    assert_eq!(t.latest(), Some(at(6)));
    assert_eq!(t.tick_cycle_for(0), Some(at(6)));
    assert_eq!(t.take_underruns(), 1);
    assert_eq!(t.take_underruns(), 0);
    // At the fallback's divider the ticks are 3000 system cycles apart too.
    let mut slow = Ticks::new(2);
    run_ticks(&mut slow, 2, &mut records);
    assert_eq!(slow.latest(), Some(tick_start_cycle(2, 1)));
}

// --- the edges -----------------------------------------------------------------------------------

fn word(lit: bool, look: u64, first: u32) -> u32 {
    let looks = ((look - first as u64) / 2) as u32;
    (if lit { EDGE_LEVEL } else { 0 }) | (looks.wrapping_neg() & !EDGE_LEVEL)
}

fn word_a(lit: bool, look: u64) -> u32 {
    assert_eq!(look % 2, 1);
    word(lit, look, EDGE_FIRST_LOOK_A)
}

fn word_b(lit: bool, look: u64) -> u32 {
    assert_eq!(look % 2, 0);
    word(lit, look, EDGE_FIRST_LOOK_B)
}

fn drain(m: &mut EdgeMerge, now: u64) -> Vec<(bool, u64)> {
    std::iter::from_fn(|| m.pop(now)).collect()
}

#[test]
fn test_the_merge_keeps_the_earlier_of_each_pair() {
    let sync = INPUT_SYNC_CYCLES as u64;
    let mut m = EdgeMerge::new();
    // A rise seen by A at 101 and B at 102; a fall seen by B at 150 and A at 151.
    m.push(Machine::B, word_b(true, 102), 0);
    assert_eq!(m.pop(0), None, "B's look alone waits for A's");
    m.push(Machine::A, word_a(true, 101), 0);
    m.push(Machine::A, word_a(false, 151), 0);
    m.push(Machine::B, word_b(false, 150), 0);
    assert_eq!(drain(&mut m, 0), [(true, 101 - sync), (false, 150 - sync)]);
}

#[test]
fn test_a_look_only_one_machine_made_goes_out_alone_and_in_order() {
    let sync = INPUT_SYNC_CYCLES as u64;
    let mut m = EdgeMerge::new();
    // A glitch only A saw (rise 201, fall late at 209), then a real rise both saw.
    m.push(Machine::A, word_a(true, 201), 0);
    m.push(Machine::A, word_a(false, 209), 0);
    m.push(Machine::A, word_a(true, 501), 0);
    m.push(Machine::B, word_b(true, 502), 0);
    assert_eq!(drain(&mut m, 0), [(true, 201 - sync), (false, 209 - sync), (true, 501 - sync)]);
    // A look with no partner yet waits until the partner's time has passed by the margin.
    m.push(Machine::A, word_a(false, 901), 0);
    assert_eq!(m.pop(901), None);
    assert_eq!(m.pop(3000), Some((false, 901 - sync)));
}

#[test]
fn test_stamps_unwrap_to_the_cycle_nearest_now() {
    let big = 5u64 << 32;
    assert_eq!(unwrap(7, big + 3), big + 7);
    assert_eq!(unwrap(u32::MAX - 2, big + 4), big - 3);
    assert_eq!(unwrap(5, big - 1), big + 5);
    assert_eq!(unwrap(100, 0), 100);
    // An edge two ticks before `now`, a few frames past a wrap of the 32-bit count.
    let sync = INPUT_SYNC_CYCLES as u64;
    let look = (1u64 << 33) + 1001; // odd: A's
    let now = look + 2 * TICK_PERIOD_CYCLES as u64;
    let mut m = EdgeMerge::new();
    m.push(Machine::A, word_a(true, look), now);
    m.push(Machine::B, word_b(true, look + 1), now);
    assert_eq!(m.pop(now), Some((true, look - sync)));
}

// --- frames --------------------------------------------------------------------------------------

#[test]
fn test_a_good_frame_s_bytes_come_back_exactly() {
    let mut seed = 0x5EED_u64;
    let mut next = || {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        seed
    };
    for i in 0..2000 {
        let layout = [Layout::Full, Layout::SlowOnly, Layout::DigitalOnly][i % 3];
        let n_ch = 8 + (next() % 9) as u8;
        let mut channels = [0i16; 16];
        for c in channels.iter_mut().take(n_ch as usize) {
            *c = next() as i16;
        }
        let slow = if layout.has_slow() { next() as u16 } else { 0 };
        let digital = if layout.has_digital() { next() as u16 } else { 0 };
        let f = DataFrame { counter: (next() % 64) as u8, frame_lo: (i % 4) as u8, layout, n_ch, channels, slow, digital };
        // Built by hand where the encoder refuses (a reserved digital bit): the receiver still
        // takes such a frame as good (§8.8), and its bytes must come back as they came.
        let mut bytes = [0u8; FRAME_MAX];
        let mut len = encode_frame(&f, &mut bytes);
        if len == 0 {
            let clean = DataFrame { digital: 0, ..f };
            len = encode_frame(&clean, &mut bytes);
            let at = len - 4;
            bytes[at..at + 2].copy_from_slice(&digital.to_le_bytes());
            let crc = xmultitap_link::crc::crc16(&bytes[1..len - 2]);
            bytes[len - 2..len].copy_from_slice(&crc.to_le_bytes());
        }
        let decoded = decode_frame(&bytes[..len]).unwrap();
        let mut out = [0u8; FRAME_MAX];
        let n = raw_frame_bytes(&decoded, &mut out);
        assert_eq!(&out[..n], &bytes[..len], "{f:?}");
    }
}

// --- the whole stand-in --------------------------------------------------------------------------

fn records_in(ring: &Ring<8192>) -> Vec<Record> {
    let mut buf = vec![0u8; ring.len()];
    let n = ring.peek(&mut buf);
    ring.consume(n);
    let mut out = Vec::new();
    let mut at = 0;
    while at < n {
        let (r, used) = decode_record(&buf[at..n]).expect("a whole record");
        out.push(r);
        at += used;
    }
    out
}

fn frame(counter: u8, frame_lo: u8) -> Vec<u8> {
    let mut channels = [0i16; 16];
    channels[0] = counter as i16 * 100;
    channels[5] = NOT_MEASURED;
    let f = DataFrame { counter, frame_lo, layout: Layout::Full, n_ch: 9, channels, slow: 0x1300, digital: 0x0001 };
    let mut out = [0u8; FRAME_MAX];
    let n = encode_frame(&f, &mut out);
    out[..n].to_vec()
}

#[test]
fn test_the_stand_in_records_frames_against_their_ticks() {
    let ring: Ring<8192> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let at = |k: u64| tick_start_cycle(1, k);
    // Ticks 0..3 go out; the hub answers tick 2 late, after tick 3 went (frame_lo 2 still names
    // tick 2), with an idle byte between frames.
    for _ in 0..4 {
        let w = s.next_tick_word();
        s.on_tick_pushed(w);
    }
    for b in [0x55u8].iter().chain(frame(7, 2).iter()) {
        s.on_frame_word(*b as u32);
    }
    // A byte with a dark stop bit, then a frame with a corrupted CRC, then a good one for tick 3.
    s.on_frame_word(0x100 | 0xA5);
    let mut bad = frame(8, 3);
    let last = bad.len() - 1;
    bad[last] ^= 0x01;
    for b in &bad {
        s.on_frame_word(*b as u32);
    }
    for b in &frame(9, 3) {
        s.on_frame_word(*b as u32);
    }
    let got = records_in(&ring);
    let good_crc = u16::from_le_bytes([frame(8, 3)[last - 1], frame(8, 3)[last]]);
    assert_eq!(
        got,
        [
            Record::frame(at(2), &frame(7, 2)).unwrap(),
            Record::BadFrame { tick_cycle: at(3), why: BadFrame::DarkStopBit(0xA5) },
            Record::BadFrame {
                tick_cycle: at(3),
                why: BadFrame::Frame(FrameError::BadCrc { got: good_crc ^ 0x0100, want: good_crc }),
            },
            Record::frame(at(3), &frame(9, 3)).unwrap(),
        ]
    );
}

#[test]
fn test_the_stand_in_sends_what_the_pc_asks_and_says_when() {
    let ring: Ring<8192> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let pd = chunks(Command::PdThresh { pd1: 100, pd2: 200 });
    let mut msg = [0u8; RECORD_MAX];
    let n = encode_record(&Record::send(&pd).unwrap(), &mut msg);
    // The PC's bytes may come in any pieces, with noise before them.
    s.on_host_bytes(&[0x00, 0x13]);
    s.on_host_bytes(&msg[..5]);
    s.on_host_bytes(&msg[5..n]);
    let mut parser = CommandParser::new();
    let mut verdict = None;
    for k in 0..12u64 {
        let w = s.next_tick_word();
        s.on_tick_pushed(w);
        if let Some(v) = parser.on_chunk(w as u8 & 0x3F) {
            verdict = Some((k, v));
        }
    }
    assert!(matches!(verdict, Some((_, Verdict::Accepted { cmd: Command::PdThresh { pd1: 100, pd2: 200 }, .. }))));
    assert_eq!(records_in(&ring), [Record::command(tick_start_cycle(1, 1), &pd).unwrap()]);
}

#[test]
fn test_the_stand_in_records_each_edge_once_per_line() {
    let ring: Ring<8192> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let sync = INPUT_SYNC_CYCLES as u64;
    s.on_edge_word(0, Machine::A, word_a(true, 1001));
    s.on_edge_word(1, Machine::B, word_b(false, 2002));
    s.on_edge_word(0, Machine::B, word_b(true, 1002));
    s.on_edge_word(1, Machine::A, word_a(false, 2003));
    for _ in 0..2 {
        let w = s.next_tick_word();
        s.on_tick_pushed(w);
    }
    s.poll_edges();
    let got = records_in(&ring);
    assert_eq!(
        got,
        [
            Record::Edge { line: 0, lit: true, cycle: 1001 - sync },
            Record::Edge { line: 1, lit: false, cycle: 2002 - sync },
        ]
    );
}

#[test]
fn test_a_full_ring_is_counted_and_said_never_silent() {
    let ring: Ring<128> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let w = s.next_tick_word();
    s.on_tick_pushed(w);
    let f = frame(1, 0);
    for _ in 0..5 {
        for b in &f {
            s.on_frame_word(*b as u32);
        }
    }
    // Three 40-byte records fit in 128 bytes; two did not.
    assert_eq!(ring.len(), 120);
    s.on_overflows(3);
    s.flush_lost();
    assert_eq!(ring.len(), 120, "no room yet: the counts wait, still kept");
    let mut sink = [0u8; 128];
    let n = ring.peek(&mut sink);
    ring.consume(n);
    s.flush_lost();
    let mut buf = [0u8; 128];
    let n = ring.peek(&mut buf);
    assert_eq!(decode_record(&buf[..n]).unwrap().0, Record::Lost { records: 2, underruns: 0, overflows: 3 });
    ring.consume(n);
    s.flush_lost();
    assert_eq!(ring.len(), 0, "nothing more to say");
}

// --- the capture subset (the ruling on backlog XH-014) --------------------------------------------

fn records_of<const N: usize>(ring: &Ring<N>) -> Vec<Record> {
    let mut buf = vec![0u8; ring.len()];
    let n = ring.peek(&mut buf);
    ring.consume(n);
    let mut out = Vec::new();
    let mut at = 0;
    while at < n {
        let (r, used) = decode_record(&buf[at..n]).expect("a whole record");
        out.push(r);
        at += used;
    }
    out
}

/// Tick `k`'s frame, the hub's `k`-th (its counter `k` mod 64, as the hub's counter advances once
/// per frame): mic 1 `3k`, mic 2 `-k`, the lever `k`, the slow word `0x1000 + k`, the digital word
/// bit 0 on odd ticks.
fn tick_frame(k: u64, layout: Layout) -> Vec<u8> {
    let mut channels = [0i16; 16];
    channels[0] = (3 * k) as i16;
    channels[1] = (k as i16).wrapping_neg();
    channels[8] = k as i16 & 0x7FFF;
    let f = DataFrame {
        counter: k as u8 & 63,
        frame_lo: k as u8 & 3,
        layout,
        n_ch: 9,
        channels,
        slow: 0x1000u16.wrapping_add(k as u16),
        digital: if layout.has_digital() { (k & 1) as u16 } else { 0 },
    };
    let mut out = [0u8; FRAME_MAX];
    let n = encode_frame(&f, &mut out);
    assert!(n > 0, "{f:?}");
    out[..n].to_vec()
}

fn send_capture<const N: usize>(s: &mut Standin<'_, N>, c: Capture) {
    let mut msg = [0u8; RECORD_MAX];
    let n = encode_record(&Record::Capture(c), &mut msg);
    assert!(n > 0, "{c:?} is a CAPTURE");
    s.on_host_bytes(&msg[..n]);
}

/// One tick out, then its frame back (when `answer`).
fn tick_and_frame<const N: usize>(s: &mut Standin<'_, N>, k: u64, answer: bool) {
    let w = s.next_tick_word();
    s.on_tick_pushed(w);
    if answer {
        for b in tick_frame(k, Layout::Full) {
            s.on_frame_word(b as u32);
        }
    }
}

/// A SAMPLES record's frames, as (byte 1, the words of each frame).
fn frames_of(r: &Record) -> (u64, Vec<(u8, Vec<u16>)>) {
    let Record::Samples { tick_cycle, seq, subset, count, .. } = *r else { panic!("{r:?}") };
    let per = subset.bytes_per_frame();
    let data = r.data();
    let mut s = seq;
    let frames = (0..count as usize)
        .map(|i| {
            let words = data[i * per..(i + 1) * per].chunks(2).map(|w| u16::from_le_bytes([w[0], w[1]])).collect();
            let this = s;
            s = next_seq(s);
            (this, words)
        })
        .collect();
    (tick_cycle, frames)
}

/// Byte 1 of tick `k`'s frame in `tick_frame`.
fn seq_of(k: u64) -> u8 {
    (k as u8 & 63) << 2 | (k as u8 & 3)
}

#[test]
fn test_next_seq_steps_the_counter_and_frame_lo_together() {
    assert_eq!(next_seq(0x00), 0x05);
    assert_eq!(next_seq(seq_of(63)), seq_of(64));
    assert_eq!(next_seq(0xFF), 0x00);
    assert_eq!(next_seq(0b1111_1101), 0b0000_0010, "counter 63 to 0, frame_lo 1 to 2");
    for k in 0..300 {
        assert_eq!(next_seq(seq_of(k)), seq_of(k + 1));
    }
}

#[test]
fn test_a_capture_subset_sends_the_named_parts_of_consecutive_frames() {
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    assert_eq!(s.capture(), Capture::WHOLE, "whole frames at power-up");
    send_capture(&mut s, Capture { channels: 0b11, words: 0 });
    for k in 0..130 {
        tick_and_frame(&mut s, k, true);
    }
    // The last 10 wait for a frame that does not come: two ticks on, they go.
    tick_and_frame(&mut s, 130, false);
    assert_eq!(records_of(&ring).len(), 2, "two full records of 60; ten frames still held");
    tick_and_frame(&mut s, 131, false);
    let got = records_of(&ring);
    assert_eq!(got.len(), 1);
    // Again from the start, read back whole: 60, 60 and 10 frames, every one as sent.
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    send_capture(&mut s, Capture { channels: 0b11, words: 0 });
    for k in 0..132 {
        tick_and_frame(&mut s, k, k < 130);
    }
    let got = records_of(&ring);
    let counts: Vec<usize> = got.iter().map(|r| frames_of(r).1.len()).collect();
    assert_eq!(counts, [60, 60, 10]);
    let mut k = 0u64;
    for r in &got {
        let (cycle, frames) = frames_of(r);
        assert_eq!(cycle, tick_start_cycle(1, k), "a record's tick is its first frame's");
        for (seq, words) in frames {
            assert_eq!(seq, seq_of(k), "the counter and frame_lo count on by one");
            assert_eq!(words, [(3 * k) as u16, (k as i16).wrapping_neg() as u16]);
            k += 1;
        }
    }
    assert_eq!(k, 130, "no frame lost, none doubled");
}

#[test]
fn test_the_named_words_come_after_the_channels() {
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    send_capture(&mut s, Capture { channels: 1 << 8, words: WORD_SLOW | WORD_DIGITAL });
    for k in 0..43 {
        tick_and_frame(&mut s, k, k < 41);
    }
    let got = records_of(&ring);
    let all: Vec<(u8, Vec<u16>)> = got.iter().flat_map(|r| frames_of(r).1).collect();
    assert_eq!(got.len(), 2, "40 frames fill one record");
    assert_eq!(all.len(), 41);
    for (k, (_, words)) in all.iter().enumerate() {
        assert_eq!(words, &[k as u16, 0x1000 + k as u16, (k & 1) as u16]);
    }
}

#[test]
fn test_a_gap_a_bad_frame_or_a_new_capture_closes_the_batch() {
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let at = |k: u64| tick_start_cycle(1, k);
    send_capture(&mut s, Capture { channels: 0b1, words: 0 });
    // Frames 0-9, none for tick 10, frames 11-14.
    for k in 0..15 {
        tick_and_frame(&mut s, k, k != 10);
    }
    // Then a frame whose CRC fails, for tick 15, and frame 16.
    let w = s.next_tick_word();
    s.on_tick_pushed(w);
    let mut bad = tick_frame(15, Layout::Full);
    let last = bad.len() - 1;
    bad[last] ^= 1;
    for b in &bad {
        s.on_frame_word(*b as u32);
    }
    tick_and_frame(&mut s, 16, true);
    // Back to whole frames: frame 16 goes first, then frame 17 whole.
    send_capture(&mut s, Capture::WHOLE);
    tick_and_frame(&mut s, 17, true);
    let got = records_of(&ring);
    let starts: Vec<(u64, usize)> = got
        .iter()
        .filter(|r| matches!(r, Record::Samples { .. }))
        .map(|r| {
            let (c, f) = frames_of(r);
            (c, f.len())
        })
        .collect();
    assert_eq!(starts, [(at(0), 10), (at(11), 4), (at(16), 1)]);
    assert!(matches!(got[2], Record::BadFrame { why: BadFrame::Frame(FrameError::BadCrc { .. }), .. }), "{got:?}");
    assert_eq!(got.last(), Some(&Record::frame(at(17), &tick_frame(17, Layout::Full)).unwrap()));
    assert_eq!(got.len(), 5);
}

#[test]
fn test_a_frame_out_of_sequence_closes_the_batch() {
    // Frames on every tick, but from tick 5 byte 1 jumps on by 20 frames (a hub that restarted
    // between two ticks would do this): the time is unbroken, the sequence is not.
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let at = |k: u64| tick_start_cycle(1, k);
    send_capture(&mut s, Capture { channels: 0b1, words: 0 });
    for k in 0..10 {
        let w = s.next_tick_word();
        s.on_tick_pushed(w);
        for b in tick_frame(if k < 5 { k } else { k + 20 }, Layout::Full) {
            s.on_frame_word(b as u32);
        }
    }
    s.flush_samples();
    let got: Vec<(u64, u8, usize)> = records_of(&ring)
        .iter()
        .map(|r| {
            let (c, f) = frames_of(r);
            (c, f[0].0, f.len())
        })
        .collect();
    assert_eq!(got, [(at(0), seq_of(0), 5), (at(5), seq_of(25), 5)]);
}

#[test]
fn test_a_frame_without_the_named_parts_goes_whole() {
    let ring: Ring<65536> = Ring::new();
    let mut s = Standin::new(1, &ring);
    let at = |k: u64| tick_start_cycle(1, k);
    // Channel 9 is past n_ch 9: every frame whole.
    send_capture(&mut s, Capture { channels: 1 << 9, words: 0 });
    tick_and_frame(&mut s, 0, true);
    assert_eq!(records_of(&ring), [Record::frame(at(0), &tick_frame(0, Layout::Full)).unwrap()]);
    // The digital word, from a frame of the fallback's slow-word layout: whole; from a full frame:
    // a sample.
    send_capture(&mut s, Capture { channels: 0, words: WORD_DIGITAL });
    let w = s.next_tick_word();
    s.on_tick_pushed(w);
    let slow_only = tick_frame(1, Layout::SlowOnly);
    for b in &slow_only {
        s.on_frame_word(*b as u32);
    }
    tick_and_frame(&mut s, 2, true);
    for k in 3..5 {
        tick_and_frame(&mut s, k, false);
    }
    let got = records_of(&ring);
    assert_eq!(got[0], Record::frame(at(1), &slow_only).unwrap());
    assert_eq!(frames_of(&got[1]).1, [(seq_of(2), vec![0u16])]);
    // A CAPTURE no stand-in may take is not taken.
    s.on_host_bytes(&[0x5A, 0x82, 0x03, 0x01, 0x00, WHOLE_FRAMES, 0x00, 0x00]);
    assert_eq!(s.capture(), Capture { channels: 0, words: WORD_DIGITAL });
}

/// One second of frames through the stand-in, its ring drained as Full Speed bulk USB carries at
/// most (19 × 64 bytes a millisecond, UNVERIFIED, `tools/standin.py`'s `FS_BULK_BYTES_PER_S`): the
/// LOST counts, and the frames the records hold.
fn one_second(c: Capture) -> (u64, u64) {
    let ring: Box<Ring<65536>> = Box::new(Ring::new());
    let mut s = Standin::new(1, &ring);
    send_capture(&mut s, c);
    let mut credit = 0.0f64;
    let mut buf = vec![0u8; 65536];
    let mut bytes = Vec::new();
    for k in 0..50_002u64 {
        tick_and_frame(&mut s, k, k < 50_000);
        s.flush_lost();
        credit += 19.0 * 64.0 * 1000.0 / 50_000.0;
        let n = ring.peek(&mut buf[..credit as usize]);
        ring.consume(n);
        credit -= n as f64;
        if ring.is_empty() {
            credit = 0.0;
        }
        bytes.extend_from_slice(&buf[..n]);
    }
    let n = ring.peek(&mut buf);
    bytes.extend_from_slice(&buf[..n]);
    let (mut lost, mut frames, mut at) = (0u64, 0u64, 0);
    while at < bytes.len() {
        let (r, used) = decode_record(&bytes[at..]).expect("a whole record");
        at += used;
        match r {
            Record::Lost { records, .. } => lost += records as u64,
            Record::Frame { .. } => frames += 1,
            Record::Samples { count, .. } => frames += count as u64,
            other => panic!("{other:?}"),
        }
    }
    (lost, frames)
}

#[test]
fn test_the_mics_fit_full_speed_usb_and_whole_frames_do_not() {
    let (lost, frames) = one_second(Capture::WHOLE);
    assert!(lost > 10_000, "whole frames: {lost} records lost");
    assert_eq!(frames + lost, 50_000, "every record not sent is counted");
    for c in [
        Capture { channels: 0b11, words: 0 },
        Capture { channels: 0b110_0000, words: WORD_SLOW },
        Capture { channels: 1 << 8, words: WORD_SLOW | WORD_DIGITAL },
    ] {
        assert_eq!(one_second(c), (0, 50_000), "{c:?}: one unbroken second");
    }
}
