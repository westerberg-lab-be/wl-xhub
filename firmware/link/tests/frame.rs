//! The tick byte and the data frame (§8.2, §8.3), held to the golden files that the Python
//! reference (`tools/linkref.py`, written from §8 alone) made: `golden/link-v1.3/cases.json`.
//! The golden test here also holds the command chunks (§8.5), the slow word (§8.4) and the booth
//! inputs' debounce (§8.8) to their cases; their other tests are in `tests/command.rs`,
//! `tests/slow.rs` and `tests/digital.rs`. The hub speaks v1.3 only; v1.1's golden set,
//! `golden/link-v1.1/`, is frozen and held by the Python tests.

use serde_json::{Value, json};
use xmultitap_link::command::{Command, CommandParser, Reject, Verdict, encode_command};
use xmultitap_link::consts::{FRAME_MAX, N_CH, N_CH_MAX, NOT_MEASURED, SYNC, version_accepted};
use xmultitap_link::crc::crc16;
use xmultitap_link::digital::{BoothRaw, DEFINED, Debounce, Input, LeverNm, LeverThresh, read_inputs, unknown_bits};
use xmultitap_link::frame::{DataFrame, FrameError, FrameReceiver, Layout, Tick, decode_frame, encode_frame};
use xmultitap_link::slow::{Ack, Climate, LeverThreshold, SlowState, Switch, Threshold, read_slow, slow_word};

/// A small deterministic generator (SplitMix64), as in `tests/crc.rs`.
struct SplitMix(u64);

impl SplitMix {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn bytes(&mut self, len: usize) -> Vec<u8> {
        (0..len).map(|_| self.next() as u8).collect()
    }
}

fn golden() -> Vec<Value> {
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../golden/link-v1.3/cases.json");
    let text = std::fs::read_to_string(path).expect("golden/link-v1.3/cases.json");
    serde_json::from_str::<Value>(&text).expect("cases.json is JSON").as_array().expect("a list").clone()
}

fn golden_case(name: &str) -> Value {
    golden().into_iter().find(|c| c["name"] == name).unwrap_or_else(|| panic!("no golden case {name}"))
}

fn unhex(s: &str) -> Vec<u8> {
    assert!(s.len() % 2 == 0, "odd-length hex");
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i + 2], 16).expect("hex")).collect()
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn layout_name(l: Layout) -> &'static str {
    match l {
        Layout::Full => "full",
        Layout::SlowOnly => "slow_only",
        Layout::DigitalOnly => "digital_only",
    }
}

fn input_name(i: Input) -> &'static str {
    match i {
        Input::Released => "released",
        Input::Pressed => "pressed",
        Input::NotMeasured => "not_measured",
    }
}

/// A decode result in the golden files' shape (golden/link-v1.3/README.md).
fn as_expect(r: &Result<DataFrame, FrameError>) -> Value {
    match r {
        Ok(f) => {
            let channels: Vec<i16> = f.channels[..f.n_ch as usize].to_vec();
            let nm: Vec<usize> = (0..channels.len()).filter(|&k| channels[k] == NOT_MEASURED).collect();
            let inputs = match f.layout {
                Layout::SlowOnly => Value::Null,
                _ => json!(read_inputs(f.digital).map(input_name)),
            };
            json!({"ok": true, "counter": f.counter, "frame_lo": f.frame_lo, "layout": layout_name(f.layout),
                   "n_ch": f.n_ch, "channels": channels, "not_measured": nm, "slow": f.slow,
                   "digital": f.digital, "inputs": inputs, "unknown": unknown_bits(f.digital) != 0})
        }
        Err(FrameError::NoSync) => json!({"ok": false, "error": "no_sync"}),
        Err(FrameError::Short) => json!({"ok": false, "error": "short"}),
        Err(FrameError::BadLayout(b)) => json!({"ok": false, "error": "bad_layout", "byte_2": b}),
        Err(FrameError::BadNch(n)) => json!({"ok": false, "error": "bad_nch", "n_ch": n}),
        Err(FrameError::BadCrc { got, want }) => json!({"ok": false, "error": "bad_crc", "got": got, "want": want}),
    }
}

/// Every result a byte stream gives a receiver, in order: `push` each byte, then `poll` until
/// nothing more is ready.
fn receive(rx: &mut FrameReceiver, bytes: &[u8]) -> Vec<Result<DataFrame, FrameError>> {
    let mut out = Vec::new();
    for &b in bytes {
        if let Some(r) = rx.push(b) {
            out.push(r);
        }
        while let Some(r) = rx.poll() {
            out.push(r);
        }
    }
    out
}

fn frame_from_expect(e: &Value) -> DataFrame {
    let list = e["channels"].as_array().unwrap();
    let mut channels = [0i16; N_CH_MAX];
    for (k, v) in list.iter().enumerate() {
        channels[k] = v.as_i64().unwrap() as i16;
    }
    let layout = match e["layout"].as_str().unwrap() {
        "full" => Layout::Full,
        "slow_only" => Layout::SlowOnly,
        "digital_only" => Layout::DigitalOnly,
        other => panic!("no layout {other:?}"),
    };
    DataFrame {
        counter: e["counter"].as_u64().unwrap() as u8,
        frame_lo: e["frame_lo"].as_u64().unwrap() as u8,
        layout,
        n_ch: e["n_ch"].as_u64().unwrap() as u8,
        channels,
        slow: e["slow"].as_u64().unwrap() as u16,
        digital: e["digital"].as_u64().unwrap() as u16,
    }
}

/// A verdict in the golden files' shape (golden/link-v1.3/README.md).
fn verdict_as_expect(v: &Verdict) -> Value {
    match *v {
        Verdict::Accepted { cmd: Command::PdThresh { pd1, pd2 }, check } => json!({"verdict": "accepted",
            "op": "PD_THRESH", "pd1": pd1, "pd2": pd2, "opcode": 1, "check": check, "result": 0}),
        Verdict::Accepted { cmd: Command::Ping, check } => {
            json!({"verdict": "accepted", "op": "PING", "opcode": 2, "check": check, "result": 0})
        }
        Verdict::Accepted { cmd: Command::LeverThresh { threshold, hysteresis }, check } => json!({"verdict":
            "accepted", "op": "LEVER_THRESH", "threshold": threshold, "hysteresis": hysteresis, "opcode": 3,
            "check": check, "result": 0}),
        Verdict::Accepted { cmd: Command::SlowBus { mode, seconds }, check } => json!({"verdict": "accepted",
            "op": "SLOW_BUS", "mode": mode, "seconds": seconds, "opcode": 4, "check": check, "result": 0}),
        Verdict::Rejected { opcode, check, why } => {
            let name = match why {
                Reject::BadCheck => "bad_check",
                Reject::UnknownOpcode => "unknown_opcode",
                Reject::BadLength => "bad_length",
            };
            json!({"verdict": "rejected", "why": name, "opcode": opcode, "check": check, "result": why as u8})
        }
    }
}

/// Every verdict a parser from power-up gives for these chunks, in the golden files' shape.
fn read_commands(chunks: &[u8]) -> Vec<Value> {
    let mut p = CommandParser::new();
    chunks.iter().filter_map(|&c| p.on_chunk(c)).map(|v| verdict_as_expect(&v)).collect()
}

fn command_from_expect(e: &Value) -> Command {
    match e["op"].as_str().unwrap() {
        "PD_THRESH" => Command::PdThresh {
            pd1: e["pd1"].as_u64().unwrap() as u16,
            pd2: e["pd2"].as_u64().unwrap() as u16,
        },
        "PING" => Command::Ping,
        "LEVER_THRESH" => Command::LeverThresh {
            threshold: e["threshold"].as_u64().unwrap() as u16,
            hysteresis: e["hysteresis"].as_u64().unwrap() as u16,
        },
        "SLOW_BUS" => Command::SlowBus {
            mode: e["mode"].as_u64().unwrap() as u8,
            seconds: e["seconds"].as_u64().unwrap() as u8,
        },
        op => panic!("no command {op:?}"),
    }
}

fn climate_as_expect(c: &Climate) -> Value {
    let w = |s: &Switch| json!({"state": s.state, "reason": s.reason, "openings": s.openings, "count": s.count});
    json!({"bus_mode": c.bus_mode, "bus_seconds": c.bus_seconds, "temp_centic": c.temp_centic,
        "rh_centipct": c.rh_centipct, "air_count": c.air_count, "air_age_s": c.air_age_s,
        "air_reasons": c.air_reasons, "switches": [w(&c.switches[0]), w(&c.switches[1])]})
}

fn climate_from_expect(e: &Value) -> Climate {
    let w = |s: &Value| Switch { state: int(&s["state"]), reason: int(&s["reason"]), openings: int(&s["openings"]),
        count: int(&s["count"]) };
    Climate {
        bus_mode: int(&e["bus_mode"]),
        bus_seconds: int(&e["bus_seconds"]),
        temp_centic: int(&e["temp_centic"]),
        rh_centipct: int(&e["rh_centipct"]),
        air_count: int(&e["air_count"]),
        air_age_s: int(&e["air_age_s"]),
        air_reasons: ints(&e["air_reasons"]),
        switches: [w(&e["switches"][0]), w(&e["switches"][1])],
    }
}

/// A slow-word state in the golden files' shape (golden/link-v1.3/README.md).
fn slow_as_expect(s: &SlowState) -> Value {
    let t = |t: &Threshold| json!({"code": t.code, "default": t.default});
    json!({
        "fw": s.fw, "unit_id": s.unit_id, "tick_to_sample_ns": s.tick_to_sample_ns,
        "fir_delay_100ns": s.fir_delay_100ns, "bay_mv": s.bay_mv, "power_bits": s.power_bits,
        "charge_pct": s.charge_pct, "temp_decic": s.temp_decic,
        "thresholds": [t(&s.thresholds[0]), t(&s.thresholds[1])],
        "ack": {"opcode": s.ack.opcode, "check": s.ack.check, "result": s.ack.result, "accepted": s.ack.accepted},
        "amb_exponent": s.amb_exponent, "amb_mantissa": s.amb_mantissa, "amb_conv": s.amb_conv,
        "booth_lockout_100us": s.booth_lockout_100us,
        "nm_flags": s.nm_flags, "clip_flags": s.clip_flags, "reasons": s.reasons,
        "lost_ticks": s.lost_ticks, "rejected": s.rejected, "phantom_100ua": s.phantom_100ua,
        "lever": {"threshold": s.lever.threshold, "hysteresis": s.lever.hysteresis, "default": s.lever.default},
        "climate": climate_as_expect(&s.climate),
    })
}

/// A JSON integer that must fit `T`: a golden value too wide for its field fails, never truncates.
fn int<T: TryFrom<i64>>(v: &Value) -> T {
    T::try_from(v.as_i64().expect("an integer")).unwrap_or_else(|_| panic!("{v} does not fit its field"))
}

fn ints<T: TryFrom<i64>, const N: usize>(v: &Value) -> [T; N] {
    let list = v.as_array().expect("a list");
    assert_eq!(list.len(), N);
    core::array::from_fn(|k| int(&list[k]))
}

fn slow_from_expect(e: &Value) -> SlowState {
    let t = |v: &Value| Threshold { code: int(&v["code"]), default: v["default"].as_bool().unwrap() };
    let a = &e["ack"];
    let l = &e["lever"];
    SlowState {
        fw: ints(&e["fw"]),
        unit_id: int(&e["unit_id"]),
        tick_to_sample_ns: int(&e["tick_to_sample_ns"]),
        fir_delay_100ns: int(&e["fir_delay_100ns"]),
        bay_mv: ints(&e["bay_mv"]),
        power_bits: int(&e["power_bits"]),
        charge_pct: ints(&e["charge_pct"]),
        temp_decic: int(&e["temp_decic"]),
        thresholds: [t(&e["thresholds"][0]), t(&e["thresholds"][1])],
        ack: Ack { opcode: int(&a["opcode"]), check: int(&a["check"]), result: int(&a["result"]),
            accepted: int(&a["accepted"]) },
        amb_exponent: int(&e["amb_exponent"]),
        amb_mantissa: int(&e["amb_mantissa"]),
        amb_conv: int(&e["amb_conv"]),
        booth_lockout_100us: int(&e["booth_lockout_100us"]),
        nm_flags: int(&e["nm_flags"]),
        clip_flags: int(&e["clip_flags"]),
        reasons: ints(&e["reasons"]),
        lost_ticks: int(&e["lost_ticks"]),
        rejected: int(&e["rejected"]),
        phantom_100ua: ints(&e["phantom_100ua"]),
        lever: LeverThreshold { threshold: int(&l["threshold"]), hysteresis: int(&l["hysteresis"]),
            default: l["default"].as_bool().unwrap() },
        climate: climate_from_expect(&e["climate"]),
    }
}

/// One frame's booth readings from a golden `debounce` case: channel 8's code little-endian
/// (`0x8000` = no reading), then bit 0 button closed, 1 lever present, 2 button present, 3 supply good: a
/// supply fault is a fault of both inputs, as on a board where both hung on one supply.
fn booth_raw(b: &[u8]) -> BoothRaw {
    let code = i16::from_le_bytes([b[0], b[1]]);
    assert_eq!(b[2] & 0xF0, 0, "unused flag bits");
    BoothRaw {
        lever_code: if code == NOT_MEASURED { None } else { Some(code) },
        button_pressed: b[2] & 1 != 0,
        present: [b[2] & 2 != 0, b[2] & 4 != 0],
        lever_ok: b[2] & 8 != 0,
        button_ok: b[2] & 8 != 0,
    }
}

fn lever_nm_name(nm: Option<LeverNm>) -> Value {
    match nm {
        None => Value::Null,
        Some(LeverNm::Absent) => json!("absent"),
        Some(LeverNm::SupplyFault) => json!("supply_fault"),
        Some(LeverNm::NoReading) => json!("no_reading"),
    }
}

fn check_case(case: &Value) {
    let data = unhex(case["hex"].as_str().unwrap());
    let e = &case["expect"];
    match case["kind"].as_str().unwrap() {
        "crc" => assert_eq!(crc16(&data) as u64, e["crc"].as_u64().unwrap()),
        "tick" => {
            assert_eq!(data.len(), 1);
            let t = Tick::from_byte(data[0]);
            assert_eq!(t.frame_lo as u64, e["frame_lo"].as_u64().unwrap());
            assert_eq!(t.chunk as u64, e["chunk"].as_u64().unwrap());
            assert_eq!(t.is_idle(), e["idle"].as_bool().unwrap());
            assert_eq!(t.to_byte(), data[0]);
        }
        "frame" => {
            assert_eq!(as_expect(&decode_frame(&data)), *e);
            if e["ok"].as_bool().unwrap() {
                // The hub encodes the same bytes, unless the digital word is one it must never
                // send (a reserved bit, or a state bit under its not-measured bit): then nothing.
                let f = frame_from_expect(e);
                let mut out = [0u8; FRAME_MAX];
                let n = encode_frame(&f, &mut out);
                let word = f.digital;
                if word & !DEFINED == 0 && word & (word >> 8) == 0 {
                    assert_eq!(hex(&out[..n]), hex(&data));
                } else {
                    assert_eq!(n, 0, "the hub sent {word:#06x}");
                }
            }
        }
        "stream" => {
            let mut rx = FrameReceiver::new();
            let got: Vec<Value> = receive(&mut rx, &data).iter().map(as_expect).collect();
            assert_eq!(Value::Array(got), e["results"]);
            assert_eq!(rx.resync_candidates() as u64, e["resync_candidates"].as_u64().unwrap());
            assert_eq!(rx.unknown_inputs() as u64, e["unknown_inputs"].as_u64().unwrap());
        }
        "command" => {
            // The hub's verdict on the run with idle chunks around it, from power-up.
            let mut seq = vec![0x00];
            seq.extend_from_slice(&data);
            seq.push(0x00);
            assert_eq!(Value::Array(read_commands(&seq)), json!([e]));
            if e["verdict"] == "accepted" {
                let mut out = [0u8; 8];
                let n = encode_command(command_from_expect(e), &mut out);
                assert_eq!(hex(&out[..n]), hex(&data));
            }
        }
        "command_stream" => assert_eq!(Value::Array(read_commands(&data)), e["verdicts"]),
        "slow" => {
            // The 64 sub-slots in order, each little-endian: the state gives them, and the board's
            // reading of them gives the state back, every field of it.
            assert_eq!(data.len(), 128);
            let words: [u16; 64] = core::array::from_fn(|k| u16::from_le_bytes([data[2 * k], data[2 * k + 1]]));
            let s = slow_from_expect(e);
            for (sub, &word) in words.iter().enumerate() {
                assert_eq!(slow_word(&s, sub as u8), word, "sub-slot {sub}");
            }
            assert_eq!(slow_as_expect(&read_slow(&words)), *e);
        }
        "version" => {
            // A good frame carrying sub-slot 0: the version alone decides.
            let f = as_expect(&decode_frame(&data));
            assert_eq!((&f["ok"], &f["counter"]), (&json!(true), &json!(0)));
            let v = (f["slow"].as_u64().unwrap() >> 8) as u8;
            assert_eq!(json!({"major": v >> 4, "minor": v & 0xF, "accepted": version_accepted(v)}), *e);
        }
        "debounce" => {
            // Frame by frame from a hub just started: the word and channel 8's cause in each,
            // with each LEVER_THRESH taking effect at the boundary before its frame.
            assert_eq!(data.len() % 3, 0);
            let lever = LeverThresh { threshold: int(&e["threshold"]), hysteresis: int(&e["hysteresis"]) };
            let mut d = Debounce::new(int(&e["lockout_100us"]), lever);
            let changes = e["lever_thresh_at"].as_array().unwrap();
            let (mut words, mut nms) = (vec![], vec![]);
            for (f, b) in data.chunks(3).enumerate() {
                for c in changes.iter().filter(|c| c["frame"].as_u64().unwrap() as usize == f) {
                    d.set_lever(LeverThresh { threshold: int(&c["threshold"]), hysteresis: int(&c["hysteresis"]) });
                }
                words.push(json!(d.step(&booth_raw(b))));
                nms.push(lever_nm_name(d.lever_not_measured()));
            }
            assert_eq!(Value::Array(words), e["words"]);
            assert_eq!(Value::Array(nms), e["lever_nm"]);
            let lockout: u16 = int(&e["lockout_100us"]);
            assert_eq!(d.lockout_100us(), if lockout == 0 { 50 } else { lockout });
        }
        // A case of a kind with no check here fails rather than passing unread.
        other => panic!("no Rust check for golden kind {other:?}"),
    }
}

#[test]
fn test_rust_reproduces_every_golden_case() {
    let cases = golden();
    assert!(cases.len() > 256, "the golden file holds every tick byte and more");
    let kinds: std::collections::BTreeSet<&str> = cases.iter().map(|c| c["kind"].as_str().unwrap()).collect();
    assert!(kinds.contains("version") && kinds.contains("debounce") && kinds.contains("slow") && kinds.contains("stream"), "{kinds:?}");
    for case in &cases {
        let name = case["name"].as_str().unwrap().to_string();
        if let Err(e) = std::panic::catch_unwind(|| check_case(case)) {
            let msg = e.downcast_ref::<String>().cloned().unwrap_or_default();
            panic!("golden case {name}: {msg}");
        }
    }
}

fn frame_with(n_ch: u8, layout: Layout) -> DataFrame {
    let mut channels = [0i16; N_CH_MAX];
    for (k, c) in channels.iter_mut().enumerate().take(n_ch as usize) {
        *c = (k as i16 + 1) * -1111;
    }
    let slow = if layout == Layout::DigitalOnly { 0 } else { 0xBEEF };
    let digital = if layout == Layout::SlowOnly { 0 } else { 0x0201 };
    DataFrame { counter: 42, frame_lo: 2, layout, n_ch, channels, slow, digital }
}

const LAYOUTS: [Layout; 3] = [Layout::Full, Layout::SlowOnly, Layout::DigitalOnly];

#[test]
fn test_frame_is_9_plus_2_n_ch_bytes() {
    let mut out = [0u8; FRAME_MAX];
    assert_eq!(encode_frame(&frame_with(N_CH as u8, Layout::Full), &mut out), 27);
    assert_eq!(encode_frame(&frame_with(8, Layout::Full), &mut out), 25);
    assert_eq!(encode_frame(&frame_with(N_CH_MAX as u8, Layout::Full), &mut out), 41);
    assert_eq!(encode_frame(&frame_with(9, Layout::SlowOnly), &mut out), 25);
    assert_eq!(encode_frame(&frame_with(9, Layout::DigitalOnly), &mut out), 25);
    for layout in LAYOUTS {
        let (flag, words) = match layout {
            Layout::Full => (0b00, 2),
            Layout::SlowOnly => (0b10, 1),
            Layout::DigitalOnly => (0b11, 1),
        };
        for n in 8..=16u8 {
            let f = frame_with(n, layout);
            let len = encode_frame(&f, &mut out);
            assert_eq!(len, 5 + 2 * words + 2 * n as usize, "{layout:?} {n}");
            assert_eq!(out[0], SYNC);
            assert_eq!(out[1], 42 << 2 | 2);
            assert_eq!(out[2], flag << 6 | n, "byte 2: the layout flag and n_ch");
            let tail = &out[3 + 2 * n as usize..len - 2];
            match layout {
                Layout::Full => assert_eq!(tail, [0xEF, 0xBE, 0x01, 0x02], "the slow word, then the digital word"),
                Layout::SlowOnly => assert_eq!(tail, [0xEF, 0xBE]),
                Layout::DigitalOnly => assert_eq!(tail, [0x01, 0x02]),
            }
            assert_eq!(decode_frame(&out[..len]), Ok(f));
            // One byte fewer is short; bytes after the frame are not read.
            assert_eq!(decode_frame(&out[..len - 1]), Err(FrameError::Short));
            assert_eq!(decode_frame(&[&out[..len], &[0x55, 0xA5][..]].concat()), Ok(f));
        }
    }
}

#[test]
fn test_encode_refuses_what_cannot_be_sent() {
    let mut out = [0u8; FRAME_MAX];
    for n in (0..8u8).chain(17..=255) {
        let mut f = frame_with(9, Layout::Full);
        f.n_ch = n;
        assert_eq!(encode_frame(&f, &mut out), 0, "n_ch {n}");
    }
    let f = frame_with(9, Layout::Full);
    assert_eq!(encode_frame(&DataFrame { counter: 64, ..f }, &mut out), 0);
    assert_eq!(encode_frame(&DataFrame { frame_lo: 4, ..f }, &mut out), 0);
    assert_eq!(encode_frame(&DataFrame { counter: 63, frame_lo: 3, ..f }, &mut out), 27);
    // A word the layout does not carry must be 0: the board would read it as 0.
    assert_eq!(encode_frame(&DataFrame { layout: Layout::SlowOnly, ..f }, &mut out), 0);
    assert_eq!(encode_frame(&DataFrame { layout: Layout::DigitalOnly, ..f }, &mut out), 0);
    assert_eq!(encode_frame(&DataFrame { layout: Layout::SlowOnly, digital: 0, ..f }, &mut out), 25);
    assert_eq!(encode_frame(&DataFrame { layout: Layout::DigitalOnly, slow: 0, ..f }, &mut out), 25);
    // Nothing is written when nothing is sent.
    let mut out = [0xEEu8; FRAME_MAX];
    assert_eq!(encode_frame(&DataFrame { digital: 0x0004, ..f }, &mut out), 0);
    assert_eq!(out, [0xEE; FRAME_MAX]);
}

#[test]
fn test_the_hub_never_encodes_a_reserved_bit_or_a_state_under_not_measured() {
    let mut out = [0u8; FRAME_MAX];
    let mut sendable = 0;
    for word in 0..=u16::MAX {
        let reserved = word & !DEFINED != 0;
        let state_under_nm = word & (word >> 8) & 0x0003 != 0;
        for layout in [Layout::Full, Layout::DigitalOnly] {
            let f = DataFrame { digital: word, ..frame_with(9, layout) };
            let n = encode_frame(&f, &mut out);
            if reserved || state_under_nm {
                assert_eq!(n, 0, "{word:#06x} {layout:?}");
            } else {
                assert_eq!(n, 27 - 2 * (layout == Layout::DigitalOnly) as usize, "{word:#06x} {layout:?}");
                assert_eq!(decode_frame(&out[..n]).map(|g| g.digital), Ok(word));
            }
        }
        sendable += !(reserved || state_under_nm) as u32;
    }
    // Per input: released, pressed, not measured (state 0): 3 × 3.
    assert_eq!(sendable, 9);
}

/// A frame with any byte 2 and a correct CRC, as long as byte 2's n_ch (bits 4..0) and layout
/// say, two words if the layout bits are `00` or `01` and one otherwise: what the hub never sends
/// but the board must refuse.
fn raw_frame(byte2: u8) -> Vec<u8> {
    let n_ch = (byte2 & 0x1F) as usize;
    let words = if byte2 >> 6 >= 0b10 { 1 } else { 2 };
    let mut v = vec![SYNC, 0x17, byte2];
    v.extend((0..2 * n_ch).map(|i| (i * 7) as u8 & 0x7F));
    for _ in 0..words {
        v.extend_from_slice(&0x0100u16.to_le_bytes());
    }
    let crc = crc16(&v[1..]);
    v.extend_from_slice(&crc.to_le_bytes());
    v
}

#[test]
fn test_layout_flag_is_judged_at_byte_2() {
    let mut out = [0u8; FRAME_MAX];
    let good = frame_with(9, Layout::Full);
    let n = encode_frame(&good, &mut out);
    for b in 0..=255u8 {
        let bytes = raw_frame(b);
        let bad_layout = b >> 6 == 0b01 || b & 0x20 != 0;
        let n_ch = b & 0x1F;
        let want = if bad_layout {
            Some(FrameError::BadLayout(b))
        } else if !(8..=16).contains(&n_ch) {
            Some(FrameError::BadNch(n_ch))
        } else {
            None
        };
        match want {
            Some(err) => {
                assert_eq!(decode_frame(&bytes), Err(err), "byte 2 {b:#04x}");
                // Judged before the length: its first three bytes are enough to refuse it.
                assert_eq!(decode_frame(&bytes[..3]), Err(err), "byte 2 {b:#04x}, 3 bytes");
                // The receiver refuses it at its third byte, and finds the frame behind it.
                let mut rx = FrameReceiver::new();
                assert_eq!(rx.push(bytes[0]), None);
                assert_eq!(rx.push(bytes[1]), None);
                assert_eq!(rx.push(bytes[2]), Some(Err(err)), "byte 2 {b:#04x}, receiver");
                let got = receive(&mut rx, &[&bytes[3..], &out[..n]].concat());
                assert_eq!(got.last(), Some(&Ok(good)), "byte 2 {b:#04x}: resynced");
            }
            None => {
                let f = decode_frame(&bytes).unwrap_or_else(|e| panic!("byte 2 {b:#04x}: {e:?}"));
                assert_eq!(f.n_ch, n_ch);
                assert_eq!(decode_frame(&bytes[..3]), Err(FrameError::Short), "byte 2 {b:#04x}");
            }
        }
    }
}

/// `frame` (a full-layout frame) with its digital word replaced and its CRC made correct again.
fn with_digital(frame: &[u8], word: u16) -> Vec<u8> {
    let mut v = frame.to_vec();
    let len = v.len();
    v[len - 4..len - 2].copy_from_slice(&word.to_le_bytes());
    let crc = crc16(&v[1..len - 2]);
    v[len - 2..].copy_from_slice(&crc.to_le_bytes());
    v
}

#[test]
fn test_reserved_bits_are_ignored_and_counted_never_bad() {
    let mut out = [0u8; FRAME_MAX];
    let mut rx = FrameReceiver::new();
    let reserved: Vec<u16> = (0..16).map(|b| 1u16 << b).filter(|w| w & DEFINED == 0).collect();
    assert_eq!(reserved.len(), 12);
    let words: Vec<u16> = reserved.iter().copied().chain([0xFCFC]).collect();
    for (k, &bits) in words.iter().enumerate() {
        for defined in [0x0000u16, 0x0001, 0x0002, 0x0100, 0x0201, 0x0300] {
            let f = DataFrame { digital: defined, counter: k as u8, ..frame_with(9, Layout::Full) };
            let n = encode_frame(&f, &mut out);
            assert!(n > 0);
            let bytes = with_digital(&out[..n], defined | bits);
            let before = (rx.unknown_inputs(), rx.resync_candidates());
            let got = receive(&mut rx, &bytes);
            assert_eq!(got, vec![Ok(DataFrame { digital: defined | bits, ..f })], "{bits:#06x} {defined:#06x}");
            assert_eq!(read_inputs(defined | bits), read_inputs(defined));
            assert_eq!(rx.unknown_inputs(), before.0 + 1, "one count per frame");
            assert_eq!(rx.resync_candidates(), before.1, "never a failed candidate");
            assert_eq!(unknown_bits(defined | bits), bits);
        }
    }
    // A clean frame, and a frame with no digital word, count nothing.
    let before = rx.unknown_inputs();
    for layout in LAYOUTS {
        let n = encode_frame(&frame_with(9, layout), &mut out);
        assert_eq!(receive(&mut rx, &out[..n]).len(), 1);
    }
    assert_eq!(rx.unknown_inputs(), before);
    // A frame with a reserved bit and a bad CRC is an error, not an unknown input.
    let n = encode_frame(&frame_with(9, Layout::Full), &mut out);
    let mut bad = with_digital(&out[..n], 0x0400);
    bad[n - 1] ^= 1;
    assert!(matches!(receive(&mut rx, &bad)[..], [Err(FrameError::BadCrc { .. })]));
    assert_eq!(rx.unknown_inputs(), before);
}

#[test]
fn test_decode_judges_sync_then_length_then_crc() {
    let good = raw_frame(9);
    assert_eq!(good.len(), 27);
    assert_eq!(decode_frame(&[]), Err(FrameError::Short));
    assert_eq!(decode_frame(&[0x55]), Err(FrameError::NoSync));
    assert_eq!(decode_frame(&[0x55, 0x17, 99]), Err(FrameError::NoSync));
    assert_eq!(decode_frame(&good[..1]), Err(FrameError::Short));
    assert_eq!(decode_frame(&good[..2]), Err(FrameError::Short));
    assert_eq!(decode_frame(&good[..26]), Err(FrameError::Short));
    let mut bad = good.clone();
    bad[26] ^= 0x80;
    let want = crc16(&good[1..25]);
    assert_eq!(decode_frame(&bad), Err(FrameError::BadCrc { got: want ^ 0x8000, want }));
    // The plan's Task 1 frame (v1.1, 23 bytes) read as v1.2 is short of its 25 bytes.
    assert_eq!(decode_frame(&unhex("a5170800000100ffffff7f6786008064009cff0001a99f")), Err(FrameError::Short));
}

#[test]
fn test_tick_splits_and_joins_every_byte() {
    for b in 0..=255u8 {
        let t = Tick::from_byte(b);
        assert_eq!(t.frame_lo, b >> 6);
        assert_eq!(t.chunk, b & 0x3F);
        assert_eq!(t.is_idle(), b & 0x20 == 0);
        assert_eq!(t.to_byte(), b);
        assert_eq!(Tick { frame_lo: t.frame_lo, chunk: t.chunk }, t);
    }
}

#[test]
fn test_receiver_resyncs_after_garbage() {
    let stream = golden_case("stream_idle_two_frames_cut_frame_good");
    let tail = unhex(stream["hex"].as_str().unwrap());
    let want = stream["expect"]["results"].as_array().unwrap().clone();
    let want_frames: Vec<Value> = want.iter().filter(|r| r["ok"] == true).cloned().collect();
    for seed in 0..200 {
        let mut bytes = SplitMix(0xF4A3_0000 + seed).bytes(1000);
        bytes.extend_from_slice(&tail);
        let mut rx = FrameReceiver::new();
        let results = receive(&mut rx, &bytes);
        // resync_candidates counts every failed candidate the receiver gave, and nothing else.
        assert_eq!(rx.resync_candidates() as usize, results.iter().filter(|r| r.is_err()).count(), "seed {seed}");
        let got: Vec<Value> = results.iter().map(as_expect).collect();
        assert!(got.len() >= want.len(), "seed {seed}");
        assert_eq!(got[got.len() - want.len()..], want[..], "seed {seed}");
        let frames: Vec<Value> = got.into_iter().filter(|r| r["ok"] == true).collect();
        assert_eq!(frames, want_frames, "seed {seed}");
    }
}

#[test]
fn test_receiver_yields_a_clean_frame_on_its_last_byte() {
    // Idle bytes, then frames back to back: each frame comes out of `push` on its own last byte,
    // and `poll` never holds anything back.
    let mut rx = FrameReceiver::new();
    let mut out = [0u8; FRAME_MAX];
    for _ in 0..10 {
        assert_eq!(rx.push(0x55), None);
        assert_eq!(rx.poll(), None);
    }
    for i in 0..300u32 {
        let mut f = frame_with(if i % 3 == 0 { 16 } else { 9 }, LAYOUTS[(i % 5 % 3) as usize]);
        f.counter = (i % 64) as u8;
        f.frame_lo = (i % 4) as u8;
        f.channels[0] = SYNC as i16; // a 0xA5 inside the frame changes nothing
        let n = encode_frame(&f, &mut out);
        assert!(n > 0);
        for (k, &b) in out[..n].iter().enumerate() {
            let r = rx.push(b);
            if k + 1 == n {
                assert_eq!(r, Some(Ok(f)), "frame {i}");
            } else {
                assert_eq!(r, None, "frame {i}, byte {k}");
            }
            assert_eq!(rx.poll(), None);
        }
    }
    assert_eq!((rx.resync_candidates(), rx.unknown_inputs()), (0, 0));
}

#[test]
fn test_receiver_stays_bounded_on_any_bytes() {
    // Runs of sync bytes and false frames with large n_ch keep every byte waiting to be scanned
    // again; the receiver must never hold more than it can, and every frame after them is found.
    let mut rx = FrameReceiver::new();
    let mut out = [0u8; FRAME_MAX];
    let good = frame_with(9, Layout::Full);
    let n = encode_frame(&good, &mut out);
    let mut patterns: Vec<Vec<u8>> = vec![vec![SYNC; 500], vec![SYNC, 0x00, 16].repeat(100)];
    let mut rng = SplitMix(7);
    for _ in 0..200 {
        let mut v = rng.bytes(60);
        for b in v.iter_mut() {
            if *b < 0x60 {
                *b = SYNC;
            } else if *b < 0x90 {
                *b = 16;
            }
        }
        patterns.push(v);
    }
    for p in patterns {
        let mut bytes = p.clone();
        bytes.extend_from_slice(&[0x55; 45]);
        bytes.extend_from_slice(&out[..n]);
        let got = receive(&mut rx, &bytes);
        assert_eq!(got.last(), Some(&Ok(good)));
        assert_eq!(got.iter().filter(|r| r.is_ok()).count(), 1);
    }
}

#[test]
fn test_receiver_fed_by_push_alone_loses_nothing() {
    // A caller that never calls `poll` gets every result all the same, in order, only later: each
    // `push` gives the oldest result held. Then `poll` drains what is left.
    let mut streams: Vec<Vec<u8>> = golden()
        .iter()
        .filter(|c| c["kind"] == "stream")
        .map(|c| unhex(c["hex"].as_str().unwrap()))
        .collect();
    let mut rng = SplitMix(0xB0B);
    for _ in 0..200 {
        let mut v = rng.bytes(80);
        for b in v.iter_mut() {
            if *b < 0x60 {
                *b = SYNC;
            } else if *b < 0x90 {
                *b = (8 + *b % 9) | [0x00, 0x80, 0xC0][(*b % 3) as usize];
            }
        }
        v.extend_from_slice(&streams[0]);
        streams.push(v);
    }
    for bytes in streams {
        let want = receive(&mut FrameReceiver::new(), &bytes);
        let mut rx = FrameReceiver::new();
        let mut got: Vec<_> = bytes.iter().filter_map(|&b| rx.push(b)).collect();
        while let Some(r) = rx.poll() {
            got.push(r);
        }
        assert_eq!(got, want);
    }
}
