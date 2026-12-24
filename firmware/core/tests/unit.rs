//! The unit block (the plan's Call 9): 32 bytes in flash holding what was measured on one unit
//! (its ID, its Tilt calibration, its tick-to-sample delay), guarded by the link's CRC-16. A block
//! that is absent, erased or corrupt is no block: unit ID `0xFFFF_FFFF`, Tilt uncorrected, delay
//! `0xFFFF`. Task 8 adds the booth inputs' lockout and the lever's default threshold and hysteresis
//! (bytes 16-21), each 0 for "the default", so Task 5's blocks still read.

use serde_json::Value;
use xmultitap_core::tilt::TiltCal;
use xmultitap_core::unit::{LAYOUT_VERSION, MAGIC, NO_UNIT_ID, UnitBlock};
use xmultitap_link::crc::crc16;
use xmultitap_link::digital::LeverThresh;

fn block(unit_id: u32, tilt: (i16, i16), tick_to_sample_ns: u16) -> UnitBlock {
    UnitBlock { unit_id, tilt: TiltCal::from_points(tilt.0, tilt.1), tick_to_sample_ns, ..UnitBlock::DEFAULT }
}

/// A block with the booth inputs' fields set as given (raw, 0 meaning the default).
fn booth(lockout: u16, threshold: u16, hysteresis: u16) -> UnitBlock {
    UnitBlock { booth_lockout_100us: lockout, lever: LeverThresh { threshold, hysteresis }, ..block(7, (830, 26180), 240) }
}

/// The bytes with the CRC recomputed over 0..30, so a test can reach the checks behind it.
fn resealed(mut b: [u8; 32]) -> [u8; 32] {
    let crc = crc16(&b[..30]);
    b[30..].copy_from_slice(&crc.to_le_bytes());
    b
}

fn examples() -> [UnitBlock; 7] {
    [
        block(1, (819, 26214), 0xFFFF),
        block(7, (830, 26180), 240),
        block(0x1234_5678, (-819, 27852), 0),
        block(0, (2457, 24576), 0xFFFE),
        booth(10, 20000, 1000),
        booth(1, 1, 1),
        booth(1000, 32767, 32767),
    ]
}

#[test]
fn test_unit_block() {
    for u in examples() {
        let b = u.to_bytes();
        assert_eq!(UnitBlock::from_bytes(&b), Some(u), "{u:?}");
        // Any one byte changed, in any bit or all of them, is caught by the CRC.
        for i in 0..32 {
            for flip in [0x01u8, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0xFF] {
                let mut bad = b;
                bad[i] ^= flip;
                assert_eq!(UnitBlock::from_bytes(&bad), None, "{u:?}: byte {i} ^ {flip:#04x}");
            }
        }
    }
    // Erased flash reads all 0xFF; never-written zeros are no block either.
    assert_eq!(UnitBlock::from_bytes(&[0xFF; 32]), None);
    assert_eq!(UnitBlock::from_bytes(&[0x00; 32]), None);
}

#[test]
fn test_the_layout() {
    // Bytes 0-3 the magic "XMTP"; 4 the layout version; 5 zero; 6-9 the unit ID; 10-11 and 12-13
    // the Tilt raw codes at 0.125 V and 4.000 V (two's complement); 14-15 the delay, ns; 16-29
    // the booth inputs' lockout (Task 8); 18-19 and 20-21 the lever's threshold and hysteresis
    // (Task 8); 22-29 zero; 30-31 the CRC-16/IBM-3740 of bytes 0-29. Everything little-endian.
    assert_eq!(&MAGIC, b"XMTP");
    assert_eq!(LAYOUT_VERSION, 1);
    let b = UnitBlock { unit_id: 0x1234_5678, ..booth(0x0123, 0x4567, 0x0809) }.to_bytes();
    assert_eq!(b[16..22], [0x23, 0x01, 0x67, 0x45, 0x09, 0x08]);
    assert_eq!(b[22..30], [0u8; 8]);
    let b = block(0x1234_5678, (-819, 27852), 0xABCD).to_bytes();
    assert_eq!(&b[0..4], b"XMTP");
    assert_eq!(b[4], 1);
    assert_eq!(b[5], 0);
    assert_eq!(b[6..10], [0x78, 0x56, 0x34, 0x12]);
    assert_eq!(b[10..12], (-819i16).to_le_bytes());
    assert_eq!(b[12..14], 27852i16.to_le_bytes());
    assert_eq!(b[14..16], [0xCD, 0xAB]);
    assert_eq!(b[16..30], [0u8; 14]);
    assert_eq!(b[30..32], crc16(&b[..30]).to_le_bytes());
}

#[test]
fn test_a_sealed_block_must_still_make_sense() {
    let good = block(7, (830, 26180), 240).to_bytes();
    assert!(UnitBlock::from_bytes(&good).is_some());
    let cases: [(&str, fn(&mut [u8; 32])); 8] = [
        ("another magic", |b| b[0] = b'Y'),
        ("the old name's magic", |b| b[0..4].copy_from_slice(b"XHUB")),
        ("layout version 2", |b| b[4] = 2),
        ("layout version 0", |b| b[4] = 0),
        ("byte 5 not zero", |b| b[5] = 1),
        ("a reserved byte not zero", |b| b[29] = 0x80),
        // 0xFFFF_FFFF is what the slow word sends for "no valid unit block": never a unit's ID.
        ("unit ID 0xFFFF_FFFF", |b| b[6..10].copy_from_slice(&[0xFF; 4])),
        // Points swapped: a calibration gone wrong is no calibration.
        ("Tilt points swapped", |b| {
            let (lo, hi) = ([b[10], b[11]], [b[12], b[13]]);
            b[10..12].copy_from_slice(&hi);
            b[12..14].copy_from_slice(&lo);
        }),
    ];
    for (what, change) in cases {
        let mut b = good;
        change(&mut b);
        assert_eq!(UnitBlock::from_bytes(&resealed(b)), None, "{what}");
    }
    // A Tilt point just outside its ±0.25 V window.
    let mut b = good;
    b[10..12].copy_from_slice(&(819i16 + 1639).to_le_bytes());
    assert_eq!(UnitBlock::from_bytes(&resealed(b)), None);
    b[10..12].copy_from_slice(&(819i16 + 1638).to_le_bytes());
    assert!(UnitBlock::from_bytes(&resealed(b)).is_some());
}

#[test]
fn test_the_default_is_call_9s() {
    // Absent or corrupt: unit ID 0xFFFF_FFFF, Tilt uncorrected, delay 0xFFFF (not yet measured).
    assert_eq!(NO_UNIT_ID, 0xFFFF_FFFF);
    assert_eq!(
        UnitBlock::DEFAULT,
        UnitBlock {
            unit_id: 0xFFFF_FFFF,
            tilt: TiltCal::IDENTITY,
            tick_to_sample_ns: 0xFFFF,
            booth_lockout_100us: 0,
            lever: LeverThresh { threshold: 0, hysteresis: 0 },
        }
    );
    assert_eq!(UnitBlock::from_flash(&[0xFF; 32]), UnitBlock::DEFAULT);
    let u = block(7, (830, 26180), 240);
    assert_eq!(UnitBlock::from_flash(&u.to_bytes()), u);
    // The default itself, written, is not a block: its ID says "none".
    assert_eq!(UnitBlock::from_bytes(&UnitBlock::DEFAULT.to_bytes()), None);
    // Its booth fields are 0, "the default": the lockout 5.0 ms, the lever's 16384 and 1638.
    assert_eq!(UnitBlock::DEFAULT.booth_lockout_100us, 0);
    assert_eq!(UnitBlock::DEFAULT.lever, LeverThresh { threshold: 0, hysteresis: 0 });
    assert_eq!(UnitBlock::DEFAULT.lockout_in_force(), 50);
    assert_eq!(UnitBlock::DEFAULT.lever_in_force(), LeverThresh { threshold: 16384, hysteresis: 1638 });
}

#[test]
fn test_the_booth_fields_are_judged() {
    // Design §8.8: the lockout, 0.1 ms units, 0 = the default 5.0 ms, 1-1000 accepted, anything
    // else makes the block invalid. §5.6: the lever's threshold and hysteresis, 0 = the default
    // (16384, 1638), 1-32767 accepted, above that invalid. Each judged on its own.
    for (lockout, in_force) in [(0u16, 50u16), (1, 1), (10, 10), (50, 50), (999, 999), (1000, 1000)] {
        let u = booth(lockout, 0, 0);
        let read = UnitBlock::from_bytes(&u.to_bytes()).expect("a good block");
        assert_eq!(read, u);
        assert_eq!(read.lockout_in_force(), in_force, "lockout {lockout}");
    }
    for lockout in [1001u16, 1002, 0x8000, 0xFFFF] {
        assert_eq!(UnitBlock::from_bytes(&booth(lockout, 0, 0).to_bytes()), None, "lockout {lockout}");
    }
    for (t, h, want) in [
        (0u16, 0u16, (16384u16, 1638u16)),
        (0, 500, (16384, 500)),
        (20000, 0, (20000, 1638)),
        (1, 1, (1, 1)),
        (32767, 32767, (32767, 32767)),
        (20000, 1000, (20000, 1000)),
    ] {
        let read = UnitBlock::from_bytes(&booth(0, t, h).to_bytes()).expect("a good block");
        assert_eq!(read.lever, LeverThresh { threshold: t, hysteresis: h });
        assert_eq!(read.lever_in_force(), LeverThresh { threshold: want.0, hysteresis: want.1 }, "({t}, {h})");
    }
    for (t, h) in [(32768u16, 0u16), (0, 32768), (0xFFFF, 1638), (16384, 0xFFFF)] {
        assert_eq!(UnitBlock::from_bytes(&booth(0, t, h).to_bytes()), None, "({t}, {h})");
    }
    // Task 5's blocks, zero there, still read, with the defaults.
    let old = block(7, (830, 26180), 240).to_bytes();
    assert_eq!(old[16..30], [0u8; 14]);
    let read = UnitBlock::from_bytes(&old).expect("a Task 5 block");
    assert_eq!((read.lockout_in_force(), read.lever_in_force()), (50, LeverThresh::DEFAULT));
}

#[test]
fn test_the_fixture_tools_unit_block_writes() {
    // tests/fixtures/unit-block.json: blocks written by tools/unit_block.py, the writer Tasks 18,
    // 20 and 22 use (preflight F8). The Rust reads each and writes the same 32 bytes.
    let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../tests/fixtures/unit-block.json");
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).expect("fixture")).expect("JSON");
    let cases = doc["cases"].as_array().expect("cases");
    assert!(cases.len() >= 8);
    for c in cases {
        let name = c["name"].as_str().unwrap();
        let hex = c["hex"].as_str().unwrap();
        assert_eq!(hex.len(), 64, "{name}");
        let bytes: [u8; 32] =
            core::array::from_fn(|i| u8::from_str_radix(&hex[2 * i..2 * i + 2], 16).expect("hex"));
        let field = |k: &str| c[k].as_i64().unwrap_or_else(|| panic!("{name}: {k}"));
        let tilt = c["tilt"].as_array().unwrap();
        let want = UnitBlock {
            unit_id: u32::try_from(field("unit_id")).unwrap(),
            tilt: TiltCal::from_points(
                i16::try_from(tilt[0].as_i64().unwrap()).unwrap(),
                i16::try_from(tilt[1].as_i64().unwrap()).unwrap(),
            ),
            tick_to_sample_ns: u16::try_from(field("tick_to_sample_ns")).unwrap(),
            booth_lockout_100us: u16::try_from(field("booth_lockout_100us")).unwrap(),
            lever: LeverThresh {
                threshold: u16::try_from(field("lever_threshold")).unwrap(),
                hysteresis: u16::try_from(field("lever_hysteresis")).unwrap(),
            },
        };
        assert_eq!(want.tilt.points(), (tilt[0].as_i64().unwrap() as i16, tilt[1].as_i64().unwrap() as i16));
        assert_eq!(UnitBlock::from_bytes(&bytes), Some(want), "{name}");
        assert_eq!(want.to_bytes(), bytes, "{name}");
    }
}
