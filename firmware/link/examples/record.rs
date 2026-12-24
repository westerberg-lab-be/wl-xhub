//! Reads each line of hex on stdin as one record (`xmultitap_link::record`) and prints one line of JSON
//! for it: the record's fields as `tools/standin.py` writes them, with the bytes the Rust encodes
//! for it, or the reason it was refused. For `tests/test_record.py`, which checks random records
//! the Python wrote against what the Rust reads and writes.

use std::io::{BufRead, Write};

use serde_json::{Value, json};
use xmultitap_link::frame::FrameError;
use xmultitap_link::record::{BadFrame, RECORD_MAX, Record, RecordError, decode_record, encode_record};

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn fields(r: &Record) -> Value {
    match *r {
        Record::Frame { tick_cycle, .. } => json!({"kind": "frame", "tick_cycle": tick_cycle, "bytes": hex(r.data())}),
        Record::BadFrame { tick_cycle, why } => {
            let mut v = json!({"kind": "bad_frame", "tick_cycle": tick_cycle});
            let extra = match why {
                BadFrame::Frame(FrameError::NoSync) => json!({"why": "no_sync"}),
                BadFrame::Frame(FrameError::Short) => json!({"why": "short"}),
                BadFrame::Frame(FrameError::BadLayout(b)) => json!({"why": "bad_layout", "byte_2": b}),
                BadFrame::Frame(FrameError::BadNch(n)) => json!({"why": "bad_nch", "n_ch": n}),
                BadFrame::Frame(FrameError::BadCrc { got, want }) => json!({"why": "bad_crc", "got": got, "want": want}),
                BadFrame::DarkStopBit(b) => json!({"why": "dark_stop_bit", "byte": b}),
            };
            v.as_object_mut().unwrap().extend(extra.as_object().unwrap().clone());
            v
        }
        Record::Edge { line, lit, cycle } => json!({"kind": "edge", "line": line, "lit": lit, "cycle": cycle}),
        Record::Command { tick_cycle, .. } => json!({"kind": "command", "tick_cycle": tick_cycle, "chunks": hex(r.data())}),
        Record::Lost { records, underruns, overflows } => {
            json!({"kind": "lost", "records": records, "underruns": underruns, "overflows": overflows})
        }
        Record::Samples { tick_cycle, seq, subset, count, .. } => json!({
            "kind": "samples", "tick_cycle": tick_cycle, "seq": seq, "channels": subset.channels,
            "words": subset.words, "count": count, "data": hex(r.data())
        }),
        Record::Send { .. } => json!({"kind": "send", "chunks": hex(r.data())}),
        Record::Capture(c) => json!({"kind": "capture", "channels": c.channels, "words": c.words}),
    }
}

fn reason(e: RecordError) -> &'static str {
    match e {
        RecordError::Short => "short",
        RecordError::NoSync => "no_sync",
        RecordError::UnknownKind(_) => "unknown_kind",
        RecordError::BadLength { .. } => "bad_length",
        RecordError::BadCrc { .. } => "bad_crc",
        RecordError::BadValue => "bad_value",
    }
}

fn main() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line.expect("stdin");
        let text = line.trim();
        let bytes: Vec<u8> =
            (0..text.len()).step_by(2).map(|i| u8::from_str_radix(&text[i..i + 2], 16).expect("hex")).collect();
        let v = match decode_record(&bytes) {
            Ok((r, n)) => {
                let mut buf = [0u8; RECORD_MAX];
                let len = encode_record(&r, &mut buf);
                json!({"record": fields(&r), "used": n, "hex": hex(&buf[..len])})
            }
            Err(e) => json!({"error": reason(e)}),
        };
        writeln!(out, "{v}").expect("stdout");
    }
}
