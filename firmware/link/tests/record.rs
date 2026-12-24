//! The stand-in's record format (`xmultitap_link::record`), against the golden cases the Python tool
//! writes (`tests/fixtures/standin-records.json`, by `tools/standin.py fixture`): Rust and Python
//! must agree on every byte, both ways, and refuse the same bad records.

use serde_json::Value;
use xmultitap_link::consts::FRAME_MAX;
use xmultitap_link::frame::FrameError;
use xmultitap_link::record::{
    BadFrame, CHUNKS_MAX, Capture, PAYLOAD_MAX, RECORD_MAX, RECORD_SYNC, Record, RecordError, RecordReceiver,
    SAMPLES_DATA_MAX, SAMPLES_FRAMES_MAX, SAMPLES_HEADER, WHOLE_FRAMES, WORD_DIGITAL, WORD_SLOW, decode_record,
    encode_record,
};

fn fixture() -> Value {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/fixtures/standin-records.json");
    serde_json::from_str(&std::fs::read_to_string(path).expect("the fixture")).expect("JSON")
}

fn hex(s: &str) -> Vec<u8> {
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap()).collect()
}

fn u(v: &Value, key: &str) -> u64 {
    v[key].as_u64().unwrap_or_else(|| panic!("{key} in {v}"))
}

/// The record a fixture case's `record` describes, built through the public constructors.
fn record(v: &Value) -> Record {
    match v["kind"].as_str().unwrap() {
        "frame" => Record::frame(u(v, "tick_cycle"), &hex(v["bytes"].as_str().unwrap())).unwrap(),
        "bad_frame" => {
            let why = match v["why"].as_str().unwrap() {
                "no_sync" => BadFrame::Frame(FrameError::NoSync),
                "short" => BadFrame::Frame(FrameError::Short),
                "bad_layout" => BadFrame::Frame(FrameError::BadLayout(u(v, "byte_2") as u8)),
                "bad_nch" => BadFrame::Frame(FrameError::BadNch(u(v, "n_ch") as u8)),
                "bad_crc" => {
                    BadFrame::Frame(FrameError::BadCrc { got: u(v, "got") as u16, want: u(v, "want") as u16 })
                }
                "dark_stop_bit" => BadFrame::DarkStopBit(u(v, "byte") as u8),
                other => panic!("why {other}"),
            };
            Record::BadFrame { tick_cycle: u(v, "tick_cycle"), why }
        }
        "edge" => Record::Edge { line: u(v, "line") as u8, lit: v["lit"].as_bool().unwrap(), cycle: u(v, "cycle") },
        "command" => Record::command(u(v, "tick_cycle"), &hex(v["chunks"].as_str().unwrap())).unwrap(),
        "lost" => Record::Lost {
            records: u(v, "records") as u32,
            underruns: u(v, "underruns") as u32,
            overflows: u(v, "overflows") as u32,
        },
        "send" => Record::send(&hex(v["chunks"].as_str().unwrap())).unwrap(),
        "samples" => {
            let subset = Capture { channels: u(v, "channels") as u16, words: u(v, "words") as u8 };
            let data = hex(v["data"].as_str().unwrap());
            Record::samples(u(v, "tick_cycle"), u(v, "seq") as u8, subset, u(v, "count") as usize, &data).unwrap()
        }
        "capture" => Record::Capture(Capture { channels: u(v, "channels") as u16, words: u(v, "words") as u8 }),
        other => panic!("kind {other}"),
    }
}

fn error(name: &str) -> fn(&RecordError) -> bool {
    match name {
        "no_sync" => |e| matches!(e, RecordError::NoSync),
        "short" => |e| matches!(e, RecordError::Short),
        "bad_crc" => |e| matches!(e, RecordError::BadCrc { .. }),
        "unknown_kind" => |e| matches!(e, RecordError::UnknownKind(_)),
        "bad_length" => |e| matches!(e, RecordError::BadLength { .. }),
        "bad_value" => |e| matches!(e, RecordError::BadValue),
        other => panic!("error {other}"),
    }
}

#[test]
fn test_record_round_trips() {
    let f = fixture();
    let cases = f["cases"].as_array().unwrap();
    let mut good = 0;
    for c in cases {
        let name = c["name"].as_str().unwrap();
        let bytes = hex(c["hex"].as_str().unwrap());
        if let Some(r) = c.get("record") {
            let want = record(r);
            let mut out = [0u8; RECORD_MAX];
            let n = encode_record(&want, &mut out);
            assert_eq!(&out[..n], &bytes[..], "{name}: encode");
            assert_eq!(decode_record(&bytes), Ok((want, bytes.len())), "{name}: decode");
            // Bytes after the record are not read; every shorter prefix asks for more.
            let mut longer = bytes.clone();
            longer.extend_from_slice(&[0x5A, 0x01]);
            assert_eq!(decode_record(&longer), Ok((want, bytes.len())), "{name}: trailing bytes");
            for k in 0..bytes.len() {
                assert_eq!(decode_record(&bytes[..k]), Err(RecordError::Short), "{name}: {k} bytes");
            }
            good += 1;
        } else {
            let got = decode_record(&bytes);
            let is = error(c["error"].as_str().unwrap());
            assert!(matches!(&got, Err(e) if is(e)), "{name}: {got:?}");
        }
    }
    assert!(good >= 12 && cases.len() > good, "{good} good of {}", cases.len());
}

#[test]
fn test_the_constants_are_the_documents() {
    let f = fixture();
    assert_eq!(f["record_sync"].as_u64(), Some(RECORD_SYNC as u64));
    assert_eq!(f["record_max"].as_u64(), Some(RECORD_MAX as u64));
    assert_eq!(f["chunks_max"].as_u64(), Some(CHUNKS_MAX as u64));
    // The longest record is a SAMPLES record of the longest payload one length byte says; a FRAME
    // record of the longest frame fits in it.
    assert_eq!((PAYLOAD_MAX, RECORD_MAX, SAMPLES_HEADER, SAMPLES_DATA_MAX), (255, 260, 13, 242));
    assert!(3 + 8 + FRAME_MAX + 2 <= RECORD_MAX);
    assert_eq!(SAMPLES_FRAMES_MAX, 255);
}

#[test]
fn test_a_capture_subset_says_what_one_frame_costs() {
    let mics = Capture { channels: 0b11, words: 0 };
    assert_eq!((mics.bytes_per_frame(), mics.frames_per_record()), (4, 60));
    let lever = Capture { channels: 1 << 8, words: WORD_SLOW | WORD_DIGITAL };
    assert_eq!((lever.bytes_per_frame(), lever.frames_per_record()), (6, 40));
    let counter = Capture { channels: 0, words: 0 };
    assert_eq!((counter.bytes_per_frame(), counter.frames_per_record()), (0, 255));
    let all = Capture { channels: 0xFFFF, words: WORD_SLOW | WORD_DIGITAL };
    assert_eq!((all.bytes_per_frame(), all.frames_per_record()), (36, 6));
    // Whole frames alone; no word bit past 2.
    assert!(Capture::WHOLE.is_valid() && Capture::WHOLE.is_whole());
    assert!(!Capture { channels: 1, words: WHOLE_FRAMES }.is_valid());
    assert!(!Capture { channels: 0, words: WHOLE_FRAMES | WORD_SLOW }.is_valid());
    assert!(!Capture { channels: 0, words: 1 << 3 }.is_valid());
    assert!(!Capture { channels: 0, words: 0x80 }.is_valid());
    assert!(Capture { channels: 0xFFFF, words: WORD_SLOW | WORD_DIGITAL }.is_valid());
}

#[test]
fn test_a_samples_record_holds_whole_frames_only() {
    let mics = Capture { channels: 0b11, words: 0 };
    assert!(Record::samples(0, 0, mics, 1, &[1, 2, 3, 4]).is_some());
    assert!(Record::samples(0, 0, mics, 60, &[0; 240]).is_some());
    assert_eq!(Record::samples(0, 0, mics, 0, &[]), None, "no frames");
    assert_eq!(Record::samples(0, 0, mics, 61, &[0; 244]), None, "past 242 bytes");
    assert_eq!(Record::samples(0, 0, mics, 2, &[0; 6]), None, "a frame and a half");
    assert_eq!(Record::samples(0, 0, mics, 1, &[0; 6]), None, "more bytes than its frames");
    assert_eq!(Record::samples(0, 0, Capture::WHOLE, 1, &[]), None, "whole frames are FRAME records");
    assert_eq!(Record::samples(0, 0, Capture { channels: 0, words: 8 }, 1, &[]), None);
    let counter = Capture { channels: 0, words: 0 };
    assert!(Record::samples(0, 0, counter, 255, &[]).is_some());
    // A record built by hand past what fits is not written, and does not panic.
    let mut out = [0u8; RECORD_MAX];
    let big = Record::Samples { tick_cycle: 0, seq: 0, subset: mics, count: 200, data: [0; SAMPLES_DATA_MAX] };
    assert_eq!(encode_record(&big, &mut out), 0);
    let bad = Record::Capture(Capture { channels: 3, words: WHOLE_FRAMES });
    assert_eq!(encode_record(&bad, &mut out), 0);
    assert_eq!(out, [0u8; RECORD_MAX]);
}

#[test]
fn test_records_that_cannot_be_sent_are_not_built() {
    assert_eq!(Record::frame(0, &[]), None);
    assert_eq!(Record::frame(0, &[0xA5; FRAME_MAX + 1]), None);
    assert_eq!(Record::command(0, &[]), None);
    assert_eq!(Record::command(0, &[0x21; CHUNKS_MAX + 1]), None);
    assert_eq!(Record::send(&[0x21; CHUNKS_MAX + 1]), None);
    // A chunk without its flag, or with bits 7..6 set, is no command chunk (§8.2, §8.5).
    assert_eq!(Record::send(&[0x21, 0x01]), None);
    assert_eq!(Record::send(&[0x61]), None);
    assert_eq!(Record::command(5, &[0xE1]), None);
    let mut out = [0u8; RECORD_MAX];
    assert_eq!(encode_record(&Record::Edge { line: 2, lit: true, cycle: 0 }, &mut out), 0);
    assert_eq!(out, [0u8; RECORD_MAX]);
}

#[test]
fn test_every_one_bit_error_is_caught() {
    let f = fixture();
    for c in f["cases"].as_array().unwrap().iter().filter(|c| c.get("record").is_some()) {
        let bytes = hex(c["hex"].as_str().unwrap());
        for i in 0..bytes.len() {
            for bit in 0..8 {
                let mut bad = bytes.clone();
                bad[i] ^= 1 << bit;
                let got = decode_record(&bad);
                assert!(!matches!(got, Ok((_, n)) if n == bytes.len()), "{}: byte {i} bit {bit}", c["name"]);
            }
        }
    }
}

#[test]
fn test_the_receiver_finds_every_record_in_a_stream() {
    let f = fixture();
    let goods: Vec<(Record, Vec<u8>)> = f["cases"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|c| c.get("record").map(|r| (record(r), hex(c["hex"].as_str().unwrap()))))
        .collect();
    // Noise first (a false sync among it), then every good record, then a corrupted copy of the
    // first and the first again: the receiver yields each good one, in order.
    let mut stream = vec![0x00, 0x5A, 0x07, 0xFF, 0x13];
    for (_, b) in &goods {
        stream.extend_from_slice(b);
    }
    let mut corrupt = goods[0].1.clone();
    let last = corrupt.len() - 1;
    corrupt[last] ^= 0x40;
    stream.extend_from_slice(&corrupt);
    stream.extend_from_slice(&goods[0].1);
    let mut rx = RecordReceiver::new();
    let mut got = Vec::new();
    let mut failed = 0;
    for &b in &stream {
        let mut next = rx.push(b);
        while let Some(r) = next {
            match r {
                Ok(rec) => got.push(rec),
                Err(_) => failed += 1,
            }
            next = rx.poll();
        }
    }
    let mut want: Vec<Record> = goods.iter().map(|(r, _)| *r).collect();
    want.push(goods[0].0);
    assert_eq!(got, want);
    assert!(failed >= 2 && rx.failed() as usize == failed);
}
