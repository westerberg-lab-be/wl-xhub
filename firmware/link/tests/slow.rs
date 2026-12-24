//! The slow word (§8.4, bit by bit in §8.7's table, the plan's Call 6), format v1.2. The golden
//! `slow` cases, made by the independent Python reference, are checked in `tests/frame.rs` with
//! every other kind.

use xmultitap_link::command::{Command, Reject, Verdict};
use xmultitap_link::slow::{Ack, LeverThreshold, SlowState, Threshold, read_slow, slow_word};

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

    fn u8(&mut self) -> u8 {
        self.next() as u8
    }

    fn u16(&mut self) -> u16 {
        self.next() as u16
    }
}

const ZERO: SlowState = SlowState {
    fw: [0; 3],
    unit_id: 0,
    tick_to_sample_ns: 0,
    fir_delay_100ns: 0,
    bay_mv: [0; 2],
    power_bits: 0,
    charge_pct: [0; 2],
    temp_decic: 0,
    thresholds: [Threshold { code: 0, default: false }; 2],
    ack: Ack { opcode: 0, check: 0, result: 0, accepted: 0 },
    amb_exponent: 0,
    amb_mantissa: 0,
    amb_conv: 0,
    booth_lockout_100us: 0,
    nm_flags: 0,
    clip_flags: 0,
    reasons: [0; 16],
    lost_ticks: 0,
    rejected: 0,
    phantom_100ua: [0; 2],
    lever: LeverThreshold { threshold: 0, hysteresis: 0, default: false },
};

fn words(s: &SlowState) -> [u16; 64] {
    let mut w = [0u16; 64];
    for (sub, word) in w.iter_mut().enumerate() {
        *word = slow_word(s, sub as u8);
    }
    w
}

/// A state whose every field fits its sub-slot's width (preflight F4d): exponent 4 bits,
/// mantissa 20, reasons 4, thresholds 12, the ack 5/5/2/4, the conversion field 4, power bits 9,
/// the lever's threshold and hysteresis 15.
fn random_state(r: &mut SplitMix) -> SlowState {
    let mut s = random_wide_state(r);
    s.power_bits &= 0x1FF;
    for t in &mut s.thresholds {
        t.code &= 0xFFF;
    }
    s.ack = Ack { opcode: s.ack.opcode & 0x1F, check: s.ack.check & 0x1F, result: s.ack.result & 0x3,
        accepted: s.ack.accepted & 0xF };
    s.amb_exponent &= 0xF;
    s.amb_mantissa &= 0xF_FFFF;
    s.amb_conv &= 0xF;
    for reason in &mut s.reasons {
        *reason &= 0xF;
    }
    s.lever.threshold &= 0x7FFF;
    s.lever.hysteresis &= 0x7FFF;
    s
}

/// A state with any value of each field's type, wider than its sub-slot or not.
fn random_wide_state(r: &mut SplitMix) -> SlowState {
    SlowState {
        fw: [r.u8(), r.u8(), r.u8()],
        unit_id: r.next() as u32,
        tick_to_sample_ns: r.u16(),
        fir_delay_100ns: r.u16(),
        bay_mv: [r.u16(), r.u16()],
        power_bits: r.u16(),
        charge_pct: [r.u8(), r.u8()],
        temp_decic: r.u16() as i16,
        thresholds: [Threshold { code: r.u16(), default: r.u8() & 1 == 1 },
            Threshold { code: r.u16(), default: r.u8() & 1 == 1 }],
        ack: Ack { opcode: r.u8(), check: r.u8(), result: r.u8(), accepted: r.u8() },
        amb_exponent: r.u8(),
        amb_mantissa: r.next() as u32,
        amb_conv: r.u8(),
        booth_lockout_100us: r.u16(),
        nm_flags: r.u16(),
        clip_flags: r.u16(),
        reasons: core::array::from_fn(|_| r.u8()),
        lost_ticks: r.u8(),
        rejected: r.u8(),
        phantom_100ua: [r.u8(), r.u8()],
        lever: LeverThreshold { threshold: r.u16(), hysteresis: r.u16(), default: r.u8() & 1 == 1 },
    }
}

#[test]
fn test_layout_pinned() {
    // A distinct value in every field; the words are §8.7's table, worked out by hand.
    let s = SlowState {
        fw: [2, 3, 4],
        unit_id: 0x89AB_CDEF,
        tick_to_sample_ns: 0x0123,
        fir_delay_100ns: 0x0045,
        bay_mv: [7400, 7210],
        power_bits: 0x1A5,
        charge_pct: [81, 0xFF],
        temp_decic: -125,
        thresholds: [Threshold { code: 819, default: true }, Threshold { code: 2048, default: false }],
        ack: Ack { opcode: 3, check: 13, result: 0, accepted: 9 },
        amb_exponent: 0xB,
        amb_mantissa: 0xC_D0E1,
        amb_conv: 0x7,
        booth_lockout_100us: 37,
        nm_flags: 0x0121,
        clip_flags: 0x8280,
        reasons: [1, 0, 6, 2, 0, 3, 4, 5, 4, 0, 1, 2, 0, 6, 0, 3],
        lost_ticks: 17,
        rejected: 200,
        phantom_100ua: [48, 201],
        lever: LeverThreshold { threshold: 12345, hysteresis: 999, default: true },
    };
    let mut want = [0u16; 64];
    want[..29].copy_from_slice(&[
        0x1202, // 0: format version 0x12 (1.2); firmware major 2
        0x0304, // 1: minor 3; patch 4
        0xCDEF, // 2: unit ID bits 15..0
        0x89AB, // 3: unit ID bits 31..16
        0x0123, // 4: tick-to-sample delay, ns
        0x0045, // 5: mic FIR group delay, 0.1 us
        0x1CE8, // 6: bay A, 7400 mV
        0x1C2A, // 7: bay B, 7210 mV
        0x01A5, // 8: power bits
        0xFF51, // 9: bay A 81 %, bay B unknown
        0xFF83, // 10: -12.5 degC, two's complement
        0x8333, // 11: PD1 819, hub default
        0x0800, // 12: PD2 2048, set by command
        0x1B49, // 13: opcode 3 (LEVER_THRESH), check 13, accepted, 9 accepted mod 16
        0xD0E1, // 14: ambient mantissa bits 15..0
        0x00BC, // 15: mantissa bits 19..16 (0xC), exponent 0xB
        0x0007, // 16: conversion-time field
        0x0025, // 17: booth-input lockout, 3.7 ms
        0x0000, // 18: reserved
        0x8021, // 19: channels 0-7: not-measured flags 0x21, clip flags 0x80
        0x2601, // 20: reasons of channels 0-3
        0x5430, // 21: reasons of channels 4-7
        0xC811, // 22: 17 lost ticks, 200 rejected commands
        0xC930, // 23: mic 1 4.8 mA, mic 2 20.1 mA
        0xB039, // 24: the lever's threshold 12345, hub default
        0x03E7, // 25: the lever's hysteresis 999
        0x8201, // 26: channels 8-15: not-measured flags 0x01, clip flags 0x82
        0x2104, // 27: reasons of channels 8-11
        0x3060, // 28: reasons of channels 12-15
    ]);
    assert_eq!(words(&s), want);
    assert_eq!(read_slow(&want), s);
}

#[test]
fn test_read_slow_inverts_slow_word() {
    let mut r = SplitMix(0x510_3D);
    for _ in 0..1000 {
        let s = random_state(&mut r);
        assert_eq!(read_slow(&words(&s)), s);
    }
}

#[test]
fn test_reserved_slots_are_zero() {
    let mut r = SplitMix(0x2E5E_2BED);
    for k in 0..1000 {
        let s = if k % 2 == 0 { random_state(&mut r) } else { random_wide_state(&mut r) };
        let w = words(&s);
        for sub in [18].into_iter().chain(29..64) {
            assert_eq!(w[sub], 0x0000, "sub-slot {sub}");
        }
        assert_eq!(w[0] >> 8, 0x12, "the format version");
        assert_eq!(w[25] & 0x8000, 0, "sub-slot 25's bit 15");
    }
}

#[test]
fn test_wider_values_are_masked() {
    // Each field alone at its type's largest value: only its own bits are sent, so a value too
    // wide for its sub-slot never spills into a neighbour's bits (preflight F4d).
    type Set = fn(&mut SlowState);
    let cases: [(&str, Set, &[(usize, u16)]); 18] = [
        ("power bits", |s| s.power_bits = 0xFFFF, &[(8, 0x01FF)]),
        ("PD1 code", |s| s.thresholds[0].code = 0xFFFF, &[(11, 0x0FFF)]),
        ("PD2 code, default", |s| s.thresholds[1] = Threshold { code: 0xFFFF, default: true }, &[(12, 0x8FFF)]),
        ("ack opcode", |s| s.ack.opcode = 0xFF, &[(13, 0xF800)]),
        ("ack check", |s| s.ack.check = 0xFF, &[(13, 0x07C0)]),
        ("ack result", |s| s.ack.result = 0xFF, &[(13, 0x0030)]),
        ("ack accepted", |s| s.ack.accepted = 0xFF, &[(13, 0x000F)]),
        ("ambient exponent", |s| s.amb_exponent = 0xFF, &[(15, 0x00F0)]),
        ("ambient mantissa", |s| s.amb_mantissa = u32::MAX, &[(14, 0xFFFF), (15, 0x000F)]),
        ("conversion field", |s| s.amb_conv = 0xFF, &[(16, 0x000F)]),
        ("reason 0", |s| s.reasons[0] = 0xFF, &[(20, 0x000F)]),
        ("reason 3", |s| s.reasons[3] = 0xFF, &[(20, 0xF000)]),
        ("reason 6", |s| s.reasons[6] = 0xFF, &[(21, 0x0F00)]),
        ("reason 8", |s| s.reasons[8] = 0xFF, &[(27, 0x000F)]),
        ("reason 15", |s| s.reasons[15] = 0xFF, &[(28, 0xF000)]),
        ("lever threshold", |s| s.lever.threshold = 0xFFFF, &[(24, 0x7FFF)]),
        ("lever hysteresis", |s| s.lever.hysteresis = 0xFFFF, &[(25, 0x7FFF)]),
        ("lever default", |s| s.lever.default = true, &[(24, 0x8000)]),
    ];
    for (what, set, changed) in cases {
        let mut s = ZERO;
        set(&mut s);
        let mut want = words(&ZERO);
        for &(sub, word) in changed {
            want[sub] = word;
        }
        assert_eq!(words(&s), want, "{what}");
        // What the board reads back is the masked value.
        let back = read_slow(&want);
        assert_eq!(words(&back), want, "{what}");
    }
    let mut s = ZERO;
    s.amb_mantissa = u32::MAX;
    s.amb_exponent = 0xFF;
    assert_eq!((read_slow(&words(&s)).amb_mantissa, read_slow(&words(&s)).amb_exponent), (0xF_FFFF, 0xF));
}

#[test]
fn test_the_zero_state_sends_only_the_format_version() {
    let w = words(&ZERO);
    assert_eq!(w[0], 0x1200);
    assert!(w[1..].iter().all(|&x| x == 0));
    assert_eq!(read_slow(&w), ZERO);
}

#[test]
fn test_sub_slot_is_the_counters_6_bits() {
    // The hub's frame counter is 6 bits (seq bits 7..2); the board reads the sub-slot from them.
    let s = random_state(&mut SplitMix(7));
    for sub in 0..64u8 {
        for high in [64u8, 128, 192] {
            assert_eq!(slow_word(&s, sub | high), slow_word(&s, sub), "sub-slot {sub} + {high}");
        }
    }
}

#[test]
fn test_slow_sub0_is_0x12_and_sub17_the_lockout() {
    for major in [0u8, 1, 0xFF] {
        let s = SlowState { fw: [major, 0, 0], ..ZERO };
        assert_eq!(slow_word(&s, 0), 0x1200 | major as u16);
    }
    for lockout in [50u16, 1, 1000, 0xFFFF] {
        let s = SlowState { booth_lockout_100us: lockout, ..ZERO };
        assert_eq!(slow_word(&s, 17), lockout, "the lockout in force, in 0.1 ms");
        assert_eq!(read_slow(&words(&s)).booth_lockout_100us, lockout);
        assert_eq!(slow_word(&s, 18), 0);
    }
}

#[test]
fn test_slow_sub24_25_read_back_the_lever_with_its_default_bit() {
    // The defaults (16384, 1638) flagged as the hub's, and the same pair set by command: only bit
    // 15 tells them apart, as with 819 in sub-slots 11-12 (§8.7).
    let default = SlowState { lever: LeverThreshold { threshold: 16384, hysteresis: 1638, default: true }, ..ZERO };
    let by_command = SlowState { lever: LeverThreshold { default: false, ..default.lever }, ..ZERO };
    assert_eq!((slow_word(&default, 24), slow_word(&default, 25)), (0xC000, 0x0666));
    assert_eq!((slow_word(&by_command, 24), slow_word(&by_command, 25)), (0x4000, 0x0666));
    assert_eq!(read_slow(&words(&default)).lever, default.lever);
    assert_eq!(read_slow(&words(&by_command)).lever, by_command.lever);
    let top = SlowState { lever: LeverThreshold { threshold: 32767, hysteresis: 32767, default: false }, ..ZERO };
    assert_eq!((slow_word(&top, 24), slow_word(&top, 25)), (0x7FFF, 0x7FFF));
}

#[test]
fn test_slow_sub26_to_28_carry_channels_8_to_15_as_19_to_21_carry_0_to_7() {
    let mut r = SplitMix(0x2628);
    for _ in 0..1000 {
        let s = random_state(&mut r);
        // Channels 8-15 laid out as channels 0-7 would be: the same words, one place along.
        let mut low = s;
        low.nm_flags = s.nm_flags >> 8;
        low.clip_flags = s.clip_flags >> 8;
        low.reasons[..8].copy_from_slice(&s.reasons[8..]);
        assert_eq!(slow_word(&s, 26), slow_word(&low, 19));
        assert_eq!(slow_word(&s, 27), slow_word(&low, 20));
        assert_eq!(slow_word(&s, 28), slow_word(&low, 21));
    }
    // Channel 8, the lever's position: not measured with reasons 1, 2 and 4, and clipped.
    for reason in [1u8, 2, 4] {
        let mut s = SlowState { nm_flags: 0x0100, ..ZERO };
        s.reasons[8] = reason;
        assert_eq!((slow_word(&s, 19), slow_word(&s, 26), slow_word(&s, 27)), (0, 0x0001, reason as u16));
    }
    let s = SlowState { clip_flags: 0x0100, ..ZERO };
    assert_eq!((slow_word(&s, 19), slow_word(&s, 26)), (0, 0x0100));
}

#[test]
fn test_ack_counts_accepted_mod_16() {
    let mut a = Ack::default();
    assert_eq!(a, Ack { opcode: 0, check: 0, result: 0, accepted: 0 }, "all zero before the first command");
    let ping = Verdict::Accepted { cmd: Command::Ping, check: 2 };
    for _ in 0..17 {
        a.record(&ping);
    }
    assert_eq!(a, Ack { opcode: 2, check: 2, result: 0, accepted: 1 });

    for (opcode, check, why, result) in
        [(4, 4, Reject::UnknownOpcode, 2), (2, 7, Reject::BadCheck, 1), (1, 9, Reject::BadLength, 3)]
    {
        a.record(&Verdict::Rejected { opcode, check, why });
        assert_eq!(a, Ack { opcode, check, result, accepted: 1 }, "{why:?} leaves the count");
    }

    a.record(&Verdict::Accepted { cmd: Command::PdThresh { pd1: 819, pd2: 2048 }, check: 24 });
    assert_eq!(a, Ack { opcode: 1, check: 24, result: 0, accepted: 2 });
    // LEVER_THRESH shares the one count (§8.5).
    a.record(&Verdict::Accepted { cmd: Command::LeverThresh { threshold: 16384, hysteresis: 1638 }, check: 13 });
    assert_eq!(a, Ack { opcode: 3, check: 13, result: 0, accepted: 3 });
    let mut s = ZERO;
    s.ack = a;
    assert_eq!(slow_word(&s, 13), (3 << 11) | (13 << 6) | 3);

    for _ in 0..13 {
        a.record(&ping);
    }
    assert_eq!(a.accepted, 0, "16 accepts wrap to 0");
}
