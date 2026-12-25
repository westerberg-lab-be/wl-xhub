//! The command chunks (§8.5, §8.7): the encoder, and the hub's parser that judges a command on
//! the idle chunk closing it and discards any that are broken; format v1.3, with LEVER_THRESH
//! (opcode 3). The golden `command` and `command_stream` cases are checked in `tests/frame.rs`
//! with the rest of the golden file.

use xmultitap_link::command::{Command, CommandParser, Reject, Verdict, encode_command};

const IDLE: u8 = 0x00;

fn chunks(c: Command) -> Vec<u8> {
    let mut out = [0u8; 8];
    let n = encode_command(c, &mut out);
    out[..n].to_vec()
}

fn unhex(s: &str) -> Vec<u8> {
    s.split_whitespace().map(|b| u8::from_str_radix(b, 16).unwrap()).collect()
}

/// Every verdict a parser gives for these chunks, in order.
fn feed(p: &mut CommandParser, seq: &[u8]) -> Vec<Verdict> {
    seq.iter().filter_map(|&c| p.on_chunk(c)).collect()
}

/// A run of flagged chunks with these 5-bit data values.
fn flagged(values: &[u8]) -> Vec<u8> {
    values.iter().map(|v| 0x20 | v).collect()
}

/// The one verdict a fresh parser gives for this run with idle chunks around it.
fn judge(run: &[u8]) -> Verdict {
    let mut seq = vec![IDLE];
    seq.extend_from_slice(run);
    seq.push(IDLE);
    let got = feed(&mut CommandParser::new(), &seq);
    assert_eq!(got.len(), 1, "one verdict for {run:02x?}");
    got[0]
}

fn rejected(run: &[u8]) -> Reject {
    match judge(run) {
        Verdict::Rejected { why, .. } => why,
        v => panic!("{run:02x?} accepted: {v:?}"),
    }
}

#[test]
fn test_pinned_encodings() {
    let pinned = [
        (Command::PdThresh { pd1: 4095, pd2: 4095 }, "21 2f 3f 3f 3f 3f 2c"),
        (Command::PdThresh { pd1: 819, pd2: 819 }, "21 23 26 2c 39 33 22"),
        (Command::PdThresh { pd1: 64, pd2: 0 }, "21 20 28 20 20 20 29"),
        (Command::Ping, "22 22"),
        // §8.7's example.
        (Command::PdThresh { pd1: 819, pd2: 2048 }, "21 23 26 2e 20 20 38"),
    ];
    for (c, want) in pinned {
        assert_eq!(chunks(c), unhex(want), "{c:?}");
        let check = unhex(want).last().unwrap() & 0x1F;
        assert_eq!(judge(&chunks(c)), Verdict::Accepted { cmd: c, check }, "{c:?}");
    }
}

#[test]
fn test_every_pd_thresh_round_trips() {
    for pd1 in 0..4096u16 {
        let c = Command::PdThresh { pd1, pd2: 4095 - pd1 };
        let run = chunks(c);
        assert_eq!(run.len(), 7);
        assert_eq!(judge(&run), Verdict::Accepted { cmd: c, check: run[6] & 0x1F }, "{c:?}");
    }
}

#[test]
fn test_encode_refuses_a_threshold_wider_than_12_bits() {
    let mut out = [0xEEu8; 8];
    for c in [Command::PdThresh { pd1: 4096, pd2: 0 }, Command::PdThresh { pd1: 0, pd2: 0xFFFF }] {
        assert_eq!(encode_command(c, &mut out), 0, "{c:?}");
        assert_eq!(out, [0xEE; 8], "nothing written for {c:?}");
    }
}

#[test]
fn test_flagged_chunks_never_look_idle() {
    let mut all = vec![chunks(Command::Ping)];
    for pd1 in 0..4096u16 {
        for pd2 in [0, 1, 2048, 4095, pd1, 4095 - pd1] {
            all.push(chunks(Command::PdThresh { pd1, pd2 }));
        }
    }
    for threshold in 0..32768u16 {
        for hysteresis in [0, 1, 1638, 32767, threshold, 32767 - threshold] {
            all.push(chunks(Command::LeverThresh { threshold, hysteresis }));
        }
    }
    for run in all {
        assert!(run.len() == 2 || run.len() == 7 || run.len() == 8, "{run:02x?}");
        assert!(run.iter().all(|c| c & 0x20 != 0 && c & 0xC0 == 0), "{run:02x?}");
    }
}

#[test]
fn test_a_command_needs_idle_before_it() {
    let pd = chunks(Command::PdThresh { pd1: 819, pd2: 819 });
    let ping = chunks(Command::Ping);
    let next = |p: &mut CommandParser| {
        let mut seq = ping.clone();
        seq.push(IDLE);
        assert_eq!(feed(p, &seq), vec![Verdict::Accepted { cmd: Command::Ping, check: 2 }]);
    };

    // Started at each point of a command, its first chunk included: nothing for it, and the
    // next command (after the closing idle) is accepted.
    for start in 0..pd.len() {
        let mut p = CommandParser::new();
        assert_eq!(feed(&mut p, &pd[start..]), vec![], "started at chunk {start}");
        assert_eq!(p.on_chunk(IDLE), None, "started at chunk {start}");
        next(&mut p);
    }

    // Broken partway through a command, or just before it: the same.
    for at in 0..=pd.len() {
        let mut p = CommandParser::new();
        assert_eq!(p.on_chunk(IDLE), None);
        assert_eq!(feed(&mut p, &pd[..at]), vec![]);
        p.on_break();
        assert_eq!(feed(&mut p, &pd), vec![], "the rest after a break at chunk {at}");
        assert_eq!(p.on_chunk(IDLE), None, "a break at chunk {at}");
        next(&mut p);
    }

    // One idle chunk with any data bits is enough, before and after.
    for idle in 0x00..0x20u8 {
        let mut p = CommandParser::new();
        let mut seq = vec![idle];
        seq.extend_from_slice(&pd);
        seq.push(idle);
        assert_eq!(feed(&mut p, &seq), vec![Verdict::Accepted { cmd: Command::PdThresh { pd1: 819, pd2: 819 }, check: 2 }]);
    }

    // Bits 7..6 (a tick's frame_lo) are not part of a chunk: a caller passing the whole tick byte
    // still has bit 5 read as the flag.
    let mut p = CommandParser::new();
    let seq: Vec<u8> = [&[0xC0][..], &ping, &[0x40]].concat().iter().enumerate().map(|(k, c)| c | ((k as u8 % 4) << 6)).collect();
    assert_eq!(feed(&mut p, &seq), vec![Verdict::Accepted { cmd: Command::Ping, check: 2 }]);
}

#[test]
fn test_slow_bus_every_mode_and_time_round_trips_and_mode_0_is_refused() {
    for mode in 0..=255u8 {
        for seconds in 0..=255u8 {
            let c = Command::SlowBus { mode, seconds };
            let mut out = [0u8; 8];
            let n = encode_command(c, &mut out);
            if !(1..=3).contains(&mode) {
                assert_eq!((n, out), (0, [0; 8]), "mode {mode}");
                continue;
            }
            assert_eq!(n, 4);
            let mut p = CommandParser::new();
            let run = [&[0][..], &out[..n], &[0]].concat();
            assert_eq!(feed(&mut p, &run), vec![Verdict::Accepted { cmd: c, check: out[3] & 0x1F }]);
        }
    }
    // §8.5, by hand: stopped for 90 s.
    let mut out = [0u8; 8];
    assert_eq!(encode_command(Command::SlowBus { mode: 3, seconds: 90 }, &mut out), 4);
    assert_eq!(out[..4], [0x24, 0x3A, 0x3A, 0x38]);
    assert_eq!(rejected(&flagged(&[4, 0, 5, 9])), Reject::BadCheck, "mode 0, its check right");
    assert_eq!(rejected(&flagged(&[4, 26, 26, 25])), Reject::BadCheck);
    assert_eq!(rejected(&flagged(&[4, 26, 30])), Reject::BadLength);
    assert_eq!(rejected(&flagged(&[4, 0, 26, 26, 24])), Reject::BadLength);
}

#[test]
fn test_rejections_in_order() {
    // Unknown opcodes: 0 and 5-31 (4 is SLOW_BUS in v1.3), with a run of PING's length and of
    // PD_THRESH's, and checks that would be right. The opcode is judged first, so no length or
    // check is reached.
    for op in [0u8].into_iter().chain(5..32) {
        assert_eq!(rejected(&flagged(&[op, op])), Reject::UnknownOpcode, "opcode {op}");
        let payload = [1u8, 2, 3, 4, 5];
        let check = (op + payload.iter().sum::<u8>()) % 32;
        let run = flagged(&[&[op][..], &payload, &[check]].concat());
        assert_eq!(rejected(&run), Reject::UnknownOpcode, "opcode {op}, 7 chunks");
        assert_eq!(rejected(&flagged(&[op])), Reject::UnknownOpcode, "opcode {op} alone");
        let six = [16u8, 0, 0, 1, 19, 6];
        let check = (op + six.iter().sum::<u8>()) % 32;
        let run = flagged(&[&[op][..], &six, &[check]].concat());
        assert_eq!(rejected(&run), Reject::UnknownOpcode, "opcode {op}, LEVER_THRESH's 8 chunks");
    }
    // An opcode-0 run of any wrong length is still unknown.
    for len in 1..12 {
        assert_eq!(rejected(&flagged(&vec![0; len])), Reject::UnknownOpcode, "opcode 0, {len} chunks");
    }

    // Bad lengths, with checks that would be right.
    assert_eq!(rejected(&flagged(&[2])), Reject::BadLength, "PING alone");
    assert_eq!(rejected(&flagged(&[2, 0, 2])), Reject::BadLength, "PING with a payload chunk");
    assert_eq!(rejected(&flagged(&[2, 5, 7])), Reject::BadLength, "PING with a payload chunk");
    assert_eq!(rejected(&flagged(&[1])), Reject::BadLength, "PD_THRESH alone");
    assert_eq!(rejected(&flagged(&[1, 1])), Reject::BadLength, "PD_THRESH with no payload");
    assert_eq!(rejected(&flagged(&[1, 3, 6, 12, 25, 15])), Reject::BadLength, "PD_THRESH, 4 payload chunks");
    assert_eq!(rejected(&flagged(&[1, 3, 6, 12, 25, 19, 0, 2])), Reject::BadLength, "PD_THRESH, 6 payload chunks");
    assert_eq!(rejected(&flagged(&[3])), Reject::BadLength, "LEVER_THRESH alone");
    assert_eq!(rejected(&flagged(&[3, 3])), Reject::BadLength, "LEVER_THRESH with no payload");
    assert_eq!(rejected(&flagged(&[3, 16, 0, 0, 1, 19, 7])), Reject::BadLength, "LEVER_THRESH, 5 payload chunks");
    assert_eq!(rejected(&flagged(&[3, 16, 0, 0, 1, 19, 6, 0, 13])), Reject::BadLength, "LEVER_THRESH, 7 payload chunks");
    // A long run: a length that wrapped at 256 would read 7 here.
    for len in [8, 9, 100, 255, 256, 257, 263, 519, 1000] {
        let mut run = vec![1u8];
        run.resize(len - 1, 0);
        run.push(1);
        assert_eq!(rejected(&flagged(&run)), Reject::BadLength, "PD_THRESH, {len} chunks");
    }

    // Wrong checks: every wrong value, for PING and for PD_THRESH.
    for wrong in 0..32u8 {
        if wrong != 2 {
            assert_eq!(rejected(&flagged(&[2, wrong])), Reject::BadCheck, "PING, check {wrong}");
            assert_eq!(rejected(&flagged(&[1, 3, 6, 12, 25, 19, wrong])), Reject::BadCheck, "PD_THRESH, check {wrong}");
        }
        if wrong != 13 {
            let run = flagged(&[3, 16, 0, 0, 1, 19, 6, wrong]);
            assert_eq!(rejected(&run), Reject::BadCheck, "LEVER_THRESH, check {wrong}");
        }
    }
    // The pad bit set, with the check recomputed to match: still a bad check.
    for pd1 in [0u16, 819, 4095] {
        let mut run = chunks(Command::PdThresh { pd1, pd2: 819 });
        run[1] |= 0x10;
        run[6] = 0x20 | (run[..6].iter().map(|c| c & 0x1F).sum::<u8>() % 32);
        assert_eq!(rejected(&run), Reject::BadCheck, "pad bit, PD1 {pd1}");
    }

    // A rejection carries the run's opcode and its last chunk's value as the check.
    assert_eq!(judge(&flagged(&[7, 1, 2, 30])), Verdict::Rejected { opcode: 7, check: 30, why: Reject::UnknownOpcode });
    assert_eq!(judge(&flagged(&[2, 4, 6])), Verdict::Rejected { opcode: 2, check: 6, why: Reject::BadLength });
    assert_eq!(judge(&flagged(&[2, 9])), Verdict::Rejected { opcode: 2, check: 9, why: Reject::BadCheck });
    assert_eq!(judge(&flagged(&[1])), Verdict::Rejected { opcode: 1, check: 1, why: Reject::BadLength });
    // The result codes are sub-slot 13's (§8.4).
    assert_eq!((Reject::BadCheck as u8, Reject::UnknownOpcode as u8, Reject::BadLength as u8), (1, 2, 3));
}

#[test]
fn test_no_single_bit_error_in_a_command_applies_a_different_threshold() {
    let mut good = vec![IDLE; 3];
    good.extend(chunks(Command::PdThresh { pd1: 819, pd2: 2048 }));
    good.extend([IDLE; 3]);
    assert_eq!(good.len(), 13);
    let mut accepted_ok = 0;
    for k in 0..13 {
        for bit in 0..6 {
            let mut seq = good.clone();
            seq[k] ^= 1 << bit;
            for v in feed(&mut CommandParser::new(), &seq) {
                match v {
                    Verdict::Accepted { cmd: Command::PdThresh { pd1, pd2 }, .. } => {
                        assert_eq!((pd1, pd2), (819, 2048), "chunk {k}, bit {bit}");
                        accepted_ok += 1;
                    }
                    Verdict::Accepted { cmd: Command::Ping, .. } | Verdict::Rejected { .. } => {}
                    // Opcode 1 flipped to 3 has PD_THRESH's 5 payload chunks, not 6: bad length.
                    Verdict::Accepted { cmd: cmd @ (Command::LeverThresh { .. } | Command::SlowBus { .. }), .. } => {
                        panic!("chunk {k}, bit {bit}: {cmd:?}")
                    }
                }
            }
        }
    }
    // Not vacuous: a flip in an idle chunk's data bits changes nothing (6 chunks × 5 bits), and a
    // flag set in idle chunk 0 (ignored: no idle yet), 1 (a run of its own), 11 or 12 (after the
    // closing idle) leaves the command whole. So 34 flips accept it unchanged.
    assert_eq!(accepted_ok, 34);
}

#[test]
fn test_a_two_bit_error_can_pass_the_check() {
    // §8.7: why the board compares the thresholds in force with what it sent (preflight F3).
    let run = unhex("21 22 26 2e 21 20 38");
    assert_eq!(judge(&run), Verdict::Accepted { cmd: Command::PdThresh { pd1: 563, pd2: 2080 }, check: 24 });
}

#[test]
fn test_a_break_discards() {
    for c in [
        Command::PdThresh { pd1: 819, pd2: 2048 },
        Command::PdThresh { pd1: 4095, pd2: 0 },
        Command::Ping,
        Command::LeverThresh { threshold: 16384, hysteresis: 1638 },
        Command::SlowBus { mode: 3, seconds: 90 },
    ] {
        let run = chunks(c);
        // A break after chunk `at`: before the first, between any two, and after the last
        // (before the closing idle).
        for at in 0..=run.len() {
            let mut p = CommandParser::new();
            assert_eq!(p.on_chunk(IDLE), None);
            let mut got = feed(&mut p, &run[..at]);
            p.on_break();
            let mut rest = run[at..].to_vec();
            rest.extend([IDLE; 3]);
            got.extend(feed(&mut p, &rest));
            // No `Accepted`; and since the rest of the run is ignored until an idle chunk, nothing.
            assert_eq!(got, vec![], "{c:?}, break at {at}");
        }
    }
}

#[test]
fn test_the_parser_is_small_and_never_holds_a_verdict_back() {
    // No verdict is given before the closing idle chunk, and every one is given on it.
    let run = chunks(Command::PdThresh { pd1: 1, pd2: 2 });
    let mut p = CommandParser::new();
    assert_eq!(p.on_chunk(IDLE), None);
    for &c in &run {
        assert_eq!(p.on_chunk(c), None);
    }
    assert!(matches!(p.on_chunk(IDLE), Some(Verdict::Accepted { .. })));
    assert_eq!(p.on_chunk(IDLE), None);
    // It fits in a few bytes: no buffer that grows with a run's length.
    assert!(core::mem::size_of::<CommandParser>() <= 16, "{}", core::mem::size_of::<CommandParser>());
}

#[test]
fn test_lever_thresh_pinned_encodings() {
    // §8.5's three (ARITH): the defaults, both values at their top, both zero.
    let pinned = [
        (Command::LeverThresh { threshold: 16384, hysteresis: 1638 }, "23 30 20 20 21 33 26 2d"),
        (Command::LeverThresh { threshold: 32767, hysteresis: 32767 }, "23 3f 3f 3f 3f 3f 3f 3d"),
        (Command::LeverThresh { threshold: 0, hysteresis: 0 }, "23 20 20 20 20 20 20 23"),
    ];
    for (c, want) in pinned {
        assert_eq!(chunks(c), unhex(want), "{c:?}");
        let check = unhex(want).last().unwrap() & 0x1F;
        assert_eq!(judge(&chunks(c)), Verdict::Accepted { cmd: c, check }, "{c:?}");
    }
}

#[test]
fn test_every_lever_thresh_round_trips() {
    for threshold in 0..32768u16 {
        let c = Command::LeverThresh { threshold, hysteresis: 32767 - threshold };
        let run = chunks(c);
        assert_eq!(run.len(), 8);
        assert_eq!(judge(&run), Verdict::Accepted { cmd: c, check: run[7] & 0x1F }, "{c:?}");
    }
    // Every pair is accepted: the design's warnings (a hysteresis of 0, or larger than the
    // threshold) are wl-xcon's, not the hub's (§8.5).
    for (threshold, hysteresis) in [(0u16, 32767u16), (100, 5000), (16384, 0), (1, 1)] {
        let c = Command::LeverThresh { threshold, hysteresis };
        assert!(matches!(judge(&chunks(c)), Verdict::Accepted { cmd, .. } if cmd == c), "{c:?}");
    }
}

#[test]
fn test_encode_refuses_a_lever_value_wider_than_15_bits() {
    let mut out = [0xEEu8; 8];
    for c in [
        Command::LeverThresh { threshold: 32768, hysteresis: 0 },
        Command::LeverThresh { threshold: 0, hysteresis: 32768 },
        Command::LeverThresh { threshold: 0xFFFF, hysteresis: 0xFFFF },
    ] {
        assert_eq!(encode_command(c, &mut out), 0, "{c:?}");
        assert_eq!(out, [0xEE; 8], "nothing written for {c:?}");
    }
}

#[test]
fn test_no_single_bit_error_in_a_lever_thresh_applies_a_different_setting() {
    let set = Command::LeverThresh { threshold: 16384, hysteresis: 1638 };
    let mut good = vec![IDLE; 3];
    good.extend(chunks(set));
    good.extend([IDLE; 3]);
    assert_eq!(good.len(), 14);
    let mut accepted_ok = 0;
    for k in 0..14 {
        for bit in 0..6 {
            let mut seq = good.clone();
            seq[k] ^= 1 << bit;
            for v in feed(&mut CommandParser::new(), &seq) {
                if let Verdict::Accepted { cmd: cmd @ Command::LeverThresh { .. }, .. } = v {
                    assert_eq!(cmd, set, "chunk {k}, bit {bit}");
                    accepted_ok += 1;
                }
            }
        }
    }
    // As for PD_THRESH: a flip in an idle chunk's data bits changes nothing (6 chunks x 5 bits),
    // and a flag set in idle chunk 0, 1, 12 or 13 leaves the command whole: 34 flips.
    assert_eq!(accepted_ok, 34);
}

#[test]
fn test_a_two_bit_error_can_pass_a_lever_thresh_check() {
    // As §8.7's PD_THRESH example: bit 0 of the second and fifth chunks flipped keeps the sum.
    // The board's compare of sub-slots 24-25 is what catches it.
    let run = unhex("23 31 20 20 20 33 26 2d");
    assert_eq!(judge(&run), Verdict::Accepted { cmd: Command::LeverThresh { threshold: 17408, hysteresis: 614 }, check: 13 });
}
