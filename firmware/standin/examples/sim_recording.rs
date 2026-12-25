//! A stand-in recording made by the simulator, for the bench tools' tests (plan Task 11): the real
//! `Hub` (`xmultitap-core`) and wl-sync's board as `xmultitap-sim` models it run a scripted session, and the
//! hub's frames go through the real stand-in library (`xmultitap_standin::Standin`), its capture subset
//! included, into a ring drained as a USB port would; the bytes that come out are the recording,
//! as `tools/standin.py record` would write them. Nothing here runs on a Pico 2.
//!
//! Usage: `sim_recording <scenario.json> <out.rec>`. The scenario, every key optional but `frames`:
//!
//! - `frames`: tick periods to run;
//! - `seed`: the board's generator;
//! - `capture`: `{"channels": mask, "words": bits}` sent as a CAPTURE before the first tick;
//!   absent or null, whole frames;
//! - `inputs`: a file of 34 bytes per tick, little-endian: channels 0-7 (i16 each); a mask of
//!   channels not measured (u8) and their reason (u8, §11's code); `clip_in` (u8); the lever's
//!   code (i16, −32768 for no reading); the booth's bits (u8: 0 button closed, 1 lever present,
//!   2 button present, 3 the lever's fault line good, 4 the button's); bay A and bay B mV and the battery bits (u16 each); the
//!   ambient sensor's raw result, exponent (u8) and mantissa (u32), and its conversion-time field
//!   (u8). Tick k takes record k (the last record after the end); absent, every tick is quiet;
//! - `commands`: `[frame, "PD_THRESH", pd1, pd2]`, `[frame, "LEVER_THRESH", threshold,
//!   hysteresis]` or `[frame, "PING"]`: the board sends it (and resends it until read back) from
//!   that period, and the PC sends the stand-in a SEND for it then, so a COMMAND record says so;
//! - `corrupt_frames`: periods whose frame reaches the stand-in with one bit of its byte 5 flipped
//!   (a channel's byte, so the CRC fails);
//! - `gaps`: `[from, to]` periods whose ticks do not reach the hub;
//! - `restarts`: periods at whose start the hub restarts (power lost and back);
//! - `stop`: `{"at": period, "sent": bytes, "again": period or null}`: the hub loses its power in that
//!   period, `sent` bytes into its frame; its transmitter goes dark, which reaches the stand-in as a byte with
//!   a dark stop bit, and then nothing comes until it starts again;
//! - `phantom_100ua`: `[mic 1, mic 2]`, what each input's phantom supply delivers, 0.1 mA (absent, 48 each). A
//!   current the hub's own rule refuses (`phantom_reason`) makes that mic not measured, as in the firmware;
//! - `opens_at`: the period in which the PC opens the port: until then the port takes nothing and the
//!   stand-in sends whole frames into its ring, and only then the CAPTURE is sent;
//! - `edges`: `[frame, line, lit, cycles]`: an EDGE record at that period's tick plus `cycles`;
//! - `drain_bytes_per_frame`: what the port takes from the ring each period; absent or null, all;
//! - `outputs`: a CSV path for the board's nine outputs, volts, at each period's end.

use std::io::Write;

use serde_json::Value;
use xmultitap_core::battery::BatteryReport;
use xmultitap_core::phantom::phantom_reason;
use xmultitap_core::sample::{Reason, Sample};
use xmultitap_core::unit::UnitBlock;
use xmultitap_link::command::Command;
use xmultitap_link::consts::FRAME_MAX;
use xmultitap_link::digital::BoothRaw;
use xmultitap_link::record::{Capture, RECORD_MAX, Record, encode_record};
use xmultitap_pio::standin::tick_start_cycle;
use xmultitap_sim::board::Faults;
use xmultitap_sim::session::{Rig, TickInput};
use xmultitap_standin::ring::Ring;
use xmultitap_standin::{Standin, raw_frame_bytes};

const INPUT_BYTES: usize = 34;
const RING: usize = 65536;
const FRAME_NS: u64 = 20_000;

fn reason(code: u8) -> Reason {
    match code {
        1 => Reason::Absent,
        2 => Reason::Fault,
        3 => Reason::Stale,
        4 => Reason::AdcFault,
        5 => Reason::SelfCheck,
        6 => Reason::Phantom,
        other => panic!("reason {other} is not one of §11's"),
    }
}

fn input(rec: &[u8]) -> TickInput {
    let i16_at = |i: usize| i16::from_le_bytes([rec[i], rec[i + 1]]);
    let u16_at = |i: usize| u16::from_le_bytes([rec[i], rec[i + 1]]);
    let mut t = TickInput::quiet();
    let (nm, why) = (rec[16], rec[17]);
    for k in 0..8 {
        t.samples[k] = if nm >> k & 1 != 0 { Sample::NotMeasured(reason(why)) } else { Sample::Value(i16_at(2 * k)) };
    }
    t.clip_in = rec[18];
    let lever = i16_at(19);
    let bits = rec[21];
    t.booth = BoothRaw {
        lever_code: (lever != i16::MIN).then_some(lever),
        button_pressed: bits & 1 != 0,
        present: [bits & 2 != 0, bits & 4 != 0],
        lever_ok: bits & 8 != 0,
        button_ok: bits & 16 != 0,
    };
    t.hk.battery = BatteryReport { bay_mv: [u16_at(22), u16_at(24)], charge_pct: [0xFF; 2], bits: u16_at(26) };
    t.hk.ambient = (rec[28], u32::from_le_bytes([rec[29], rec[30], rec[31], rec[32]]), rec[33]);
    t
}

fn command(v: &Value) -> Command {
    let a = v.as_array().expect("a command is a list");
    let n = |i: usize| a[i].as_u64().expect("a number") as u16;
    match a[1].as_str().expect("an opcode name") {
        "PD_THRESH" => Command::PdThresh { pd1: n(2), pd2: n(3) },
        "LEVER_THRESH" => Command::LeverThresh { threshold: n(2), hysteresis: n(3) },
        "SLOW_BUS" => Command::SlowBus { mode: n(2) as u8, seconds: n(3) as u8 },
        "PING" => Command::Ping,
        other => panic!("opcode {other}"),
    }
}

fn frames_of(v: &Value, key: &str) -> Vec<u64> {
    v[key].as_array().map(|a| a.iter().map(|x| x.as_u64().unwrap()).collect()).unwrap_or_default()
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    assert_eq!(args.len(), 3, "usage: sim_recording <scenario.json> <out.rec>");
    let sc: Value = serde_json::from_str(&std::fs::read_to_string(&args[1]).expect("the scenario")).expect("JSON");
    let n = sc["frames"].as_u64().expect("frames");
    let inputs = sc["inputs"].as_str().map(|p| std::fs::read(p).expect("the inputs"));
    if let Some(b) = &inputs {
        assert!(!b.is_empty() && b.len() % INPUT_BYTES == 0, "{} bytes of inputs", b.len());
    }
    let mut faults = Faults::none();
    for g in sc["gaps"].as_array().into_iter().flatten() {
        let (a, b) = (g[0].as_u64().unwrap(), g[1].as_u64().unwrap());
        // Board tick k goes out at (k + 1) frame periods (SimBoard::tick_ns).
        faults.gaps.push(((a + 1) * FRAME_NS, (b + 1) * FRAME_NS));
    }
    let mut rig = Rig::new(UnitBlock::DEFAULT, sc["seed"].as_u64().unwrap_or(1), faults);
    let ring: Box<Ring<RING>> = Box::new(Ring::new());
    let mut standin = Standin::new(1, &ring);
    let mut msg = [0u8; RECORD_MAX];
    let opens_at = sc["opens_at"].as_u64().unwrap_or(0);
    let mut capture = Vec::new();
    if let Some(c) = sc["capture"].as_object() {
        let c = Capture { channels: c["channels"].as_u64().unwrap() as u16, words: c["words"].as_u64().unwrap() as u8 };
        let len = encode_record(&Record::Capture(c), &mut msg);
        assert!(len > 0, "{c:?} is no CAPTURE");
        capture.extend_from_slice(&msg[..len]);
    }
    let stop = sc["stop"].as_object().map(|s| {
        let n = |key: &str| s.get(key).and_then(Value::as_u64);
        (n("at").unwrap(), n("sent").unwrap() as usize, n("again").unwrap_or(u64::MAX))
    });
    let phantom: [u8; 2] = match sc["phantom_100ua"].as_array() {
        Some(a) => [a[0].as_u64().unwrap() as u8, a[1].as_u64().unwrap() as u8],
        None => TickInput::quiet().hk.phantom_100ua,
    };
    let commands: Vec<(u64, Command)> = sc["commands"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|c| (c[0].as_u64().unwrap(), command(c)))
        .collect();
    let corrupt = frames_of(&sc, "corrupt_frames");
    let restarts = frames_of(&sc, "restarts");
    let edges: Vec<(u64, u8, bool, u64)> = sc["edges"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|e| (e[0].as_u64().unwrap(), e[1].as_u64().unwrap() as u8, e[2].as_bool().unwrap(), e[3].as_u64().unwrap()))
        .collect();
    let drain = sc["drain_bytes_per_frame"].as_f64();
    let mut outputs = sc["outputs"].as_str().map(|p| std::io::BufWriter::new(std::fs::File::create(p).unwrap()));
    if let Some(o) = outputs.as_mut() {
        writeln!(o, "t_s,out0,out1,out2,out3,out4,out5,out6,out7,out8").unwrap();
    }
    let mut out = Vec::new();
    let mut buf = vec![0u8; RING];
    let mut credit = 0.0f64;
    let quiet = TickInput::quiet();
    for k in 0..n {
        if k == opens_at {
            standin.on_host_bytes(&capture);
        }
        if restarts.contains(&k) || stop.is_some_and(|(_, _, again)| k == again) {
            rig.restart_hub(UnitBlock::DEFAULT);
        }
        for (_, c) in commands.iter().filter(|(at, _)| *at == k) {
            rig.board.send(*c);
            let mut chunks = [0u8; 8];
            let len = xmultitap_link::command::encode_command(*c, &mut chunks);
            let m = encode_record(&Record::send(&chunks[..len]).unwrap(), &mut msg);
            standin.on_host_bytes(&msg[..m]);
        }
        let period = rig.run_period(|tick, _| {
            let mut t = match &inputs {
                Some(b) => {
                    let at = (tick as usize).min(b.len() / INPUT_BYTES - 1) * INPUT_BYTES;
                    input(&b[at..at + INPUT_BYTES])
                }
                None => quiet,
            };
            t.hk.phantom_100ua = phantom;
            for (m, &i) in phantom.iter().enumerate() {
                if let Some(r) = phantom_reason(i as u16) {
                    t.samples[m] = Sample::NotMeasured(r);
                }
            }
            t
        });
        let dark = stop.is_some_and(|(at, _, again)| (at..again).contains(&k));
        let w = standin.next_tick_word();
        standin.on_tick_pushed(w);
        for d in period.delivered.iter().flatten() {
            if let Some(Ok(f)) = d.frame {
                let mut bytes = [0u8; FRAME_MAX];
                let len = raw_frame_bytes(&f, &mut bytes);
                if corrupt.contains(&k) {
                    bytes[5] ^= 0x01;
                }
                match stop {
                    Some((at, sent, _)) if k == at => {
                        for &b in &bytes[..sent.min(len)] {
                            standin.on_frame_word(b as u32);
                        }
                        standin.on_frame_word(0x100);
                    }
                    _ if dark => {}
                    _ => {
                        for &b in &bytes[..len] {
                            standin.on_frame_word(b as u32);
                        }
                    }
                }
            }
        }
        for &(_, line, lit, dc) in edges.iter().filter(|e| e.0 == k) {
            let r = Record::Edge { line, lit, cycle: tick_start_cycle(1, k) + dc };
            let m = encode_record(&r, &mut msg);
            assert!(ring.push(&msg[..m]), "an edge record did not fit");
        }
        standin.flush_lost();
        if let Some(o) = outputs.as_mut() {
            let v: Vec<String> = period.out.iter().map(|x| format!("{x:.6}")).collect();
            writeln!(o, "{:.6},{}", ((k + 2) * FRAME_NS) as f64 * 1e-9, v.join(",")).unwrap();
        }
        if k < opens_at {
            continue;
        }
        let take = match drain {
            Some(d) => {
                credit += d;
                credit as usize
            }
            None => RING,
        };
        let got = ring.peek(&mut buf[..take.min(RING)]);
        ring.consume(got);
        credit = if ring.is_empty() { 0.0 } else { credit - got as f64 };
        out.extend_from_slice(&buf[..got]);
    }
    standin.flush_samples();
    standin.flush_lost();
    let got = ring.peek(&mut buf);
    ring.consume(got);
    out.extend_from_slice(&buf[..got]);
    std::fs::write(&args[2], &out).expect("the recording");
}
