//! Both cores' loops (`core0`, `core1`) against a simulated chip: the DMA's rings filled in time from a
//! board's ticks and the ADC's conversions, the frame channel, the watchdog, and the I²C bus wire by wire
//! with an MCP4728 and an OPT4001 on it. Each core has its own clock; the one that is behind runs next.
//! Times are the simulation's: it proves logic, not speed.

mod sim;

use sim::{FRAME_NS, Sim, World, gpio};
use xmultitap_core::hub::Hub;
use xmultitap_core::unit::UnitBlock;
use xmultitap_fw::bus::Lines;
use xmultitap_fw::busy::Busy;
use xmultitap_fw::core0::Core0;
use xmultitap_fw::core1::Core1;
use xmultitap_fw::mailbox::Cross;
use xmultitap_fw::{FW, bus, dac, pins};
use xmultitap_link::command::Command;
use xmultitap_link::consts::{IDLE, NOT_MEASURED};
use xmultitap_link::digital::{BUTTON, BUTTON_NM, LEVER_NM};
use xmultitap_pio::FRAMING_ERROR;

const MS: u64 = 1_000_000;

/// The channels that are not the ambient sensor's.
const OTHERS: [usize; 8] = [0, 1, 2, 3, 4, 5, 6, 8];

// --- core 0 -----------------------------------------------------------------------------------------

#[test]
fn each_tick_gets_its_own_frame_from_the_buffer_just_built() {
    let mut s = Sim::new(World::new(2_000));
    s.run(40 * MS);
    let frames = s.frames();
    assert!(frames.len() >= 1_990, "{}", frames.len());
    for w in frames.windows(2) {
        assert_eq!(w[1].tick, w[0].tick + 1);
        assert_eq!(w[1].data.counter, (w[0].data.counter + 1) & 63);
        assert_ne!(w[1].at, w[0].at, "a frame is built in the buffer that is not going out");
    }
    for f in &frames {
        assert_eq!(f.data.frame_lo, (f.tick & 3) as u8);
        assert_eq!(f.data.channels[3], s.world.joystick(f.tick), "tick {}: its own conversion", f.tick);
    }
}

#[test]
fn the_busy_pin_is_high_twice_a_tick_the_wait_left_out() {
    let mut w = World::new(200);
    w.bad_stop = 100..103;
    let mut s = Sim::new(w);
    s.run(3 * MS);
    let edges = s.busy.borrow().clone();
    assert!(!edges[0].1, "low from the start");
    let highs: Vec<_> = edges[1..].chunks(2).filter(|e| e.len() == 2).collect();
    for e in &highs {
        assert!(e[0].1 && !e[1].1);
    }
    // Ticks 0 to 148 have been taken, and each gives two, a refused one and a dark stop bit included.
    let of = |k: usize| highs.iter().filter(|e| (e[0].0 / FRAME_NS) as usize == k + 1).count();
    assert!((0..140).all(|k| of(k) == 2), "{:?}", (0..140).map(of).collect::<Vec<_>>());
    // The gap between the two is the wait for the record, near 10 µs.
    let gap = highs[121][0].0 - highs[120][1].0;
    assert!((5_000..12_500).contains(&gap), "{gap} ns");
}

#[test]
fn a_dark_stop_bit_gets_no_frame_and_never_a_restart() {
    // Fifty ticks in a row with the link up: more than `Watch` allows a core 0 that has stopped, and
    // two in every three after that.
    let mut w = World::new(6_000);
    w.bad_stop = 2_000..2_050;
    w.bad_stop_every = Some((3_000..5_000, 3));
    w.send(500, Command::PdThresh { pd1: 1000, pd2: 2000 });
    let mut s = Sim::new(w);
    s.run(120 * MS);
    let bad: Vec<u64> = (0..6_000).filter(|&k| s.world.word(k) & FRAMING_ERROR != 0).collect();
    assert!(bad.len() > 1_300);
    assert!(s.frames().iter().all(|f| !bad.contains(&f.tick)), "a byte that is not trusted is not answered");
    assert!(s.frames().iter().any(|f| f.tick > 5_900));
    s.never_near_a_restart();
    assert_eq!(s.last_slow(11, 118 * MS), 1000, "the threshold is kept");
}

#[test]
fn a_stopped_adc_costs_its_channels_and_not_the_button() {
    // The converter stops at tick 1000 with the button down (then up, then down), and at tick 1000 with
    // it up (then down). Each frame's button is the pin's, never the last record's.
    for (first, name) in [(true, "down"), (false, "up")] {
        let mut w = World::new(4_000);
        w.adc_stops_at = Some(1_000);
        w.gpio = Box::new(move |t| gpio((t / FRAME_NS < 2_000) == first, [true; 2], true, true));
        let mut s = Sim::new(w);
        s.run(80 * MS);
        let after: Vec<_> = s.frames().into_iter().filter(|f| f.tick > 1_001).collect();
        assert!(after.len() > 2_900, "{name}");
        for f in &after {
            for ch in OTHERS {
                assert_eq!(f.data.channels[ch], NOT_MEASURED, "stopped with it {name}: tick {}, channel {ch}", f.tick);
            }
            assert_ne!(f.data.channels[7], NOT_MEASURED);
            assert_eq!(f.data.digital & (LEVER_NM | BUTTON_NM), LEVER_NM, "tick {}", f.tick);
            // The last tick's read, once this tick's has found no fault: a change shows two ticks late at most.
            let want = (f.tick < 1_999) == first;
            if !(1_998..=2_000).contains(&f.tick) {
                assert_eq!(f.data.digital & BUTTON != 0, want, "stopped with it {name}: tick {}", f.tick);
            }
        }
        assert_eq!(s.last_slow(20, 79 * MS), 0x4444, "reason 4");
    }
}

#[test]
fn a_failed_start_up_check_costs_the_adc_channels_and_not_the_button() {
    let mut w = World::new(1_500);
    w.adc_stops_at = Some(0);
    w.gpio = Box::new(|t| gpio(t > 20 * MS, [true; 2], true, true));
    let mut s = Sim::with_adc(w, false);
    s.run(29 * MS);
    let f = *s.frames().last().unwrap();
    assert!(OTHERS.iter().all(|&ch| f.data.channels[ch] == NOT_MEASURED));
    assert_eq!(f.data.digital, LEVER_NM | BUTTON);
    assert_eq!((s.last_slow(20, 28 * MS), s.last_slow(27, 28 * MS)), (0x5555, 0x0005), "reason 5");
}

/// The booth's two fault lines and the not-measured bit each may set: the lever's, then the button's.
const LINES: [(usize, u16); 2] = [(0, LEVER_NM), (1, BUTTON_NM)];

/// Both plugs in, the button closed or not, and the fault line of input `line` low while `fault`.
fn booth_with(line: usize, fault: bool, pressed: bool) -> u32 {
    gpio(pressed, [true; 2], !(fault && line == 0), !(fault && line == 1))
}

#[test]
fn a_fault_in_any_one_of_the_three_records_voids_its_own_input_alone() {
    // The line low for 1 µs round one conversion: tick 1000's k - 1, k or k + 1. Each voids tick 1000, not
    // tick 999, for a whole lockout; the other input never notices.
    for (line, own) in LINES {
        for (of, conversion) in [("k - 1", 3 * 1_000 - 1), ("k", 3 * 1_000), ("k + 1", 3 * 1_000 + 1)] {
            let at = World::tick_ns(conversion / 3) + conversion % 3 * FRAME_NS / 3;
            let mut w = World::new(1_400);
            w.gpio = Box::new(move |t| booth_with(line, t.abs_diff(at) <= 500, true));
            let mut s = Sim::new(w);
            s.run(27 * MS);
            let frames: Vec<_> = s.frames().into_iter().filter(|f| f.tick >= 900).collect();
            assert!(frames.len() > 400);
            for f in frames {
                let what = format!("input {line}, record {of}, tick {}", f.tick);
                let bad = (1_000..1_250).contains(&f.tick);
                assert_eq!(f.data.digital & (LEVER_NM | BUTTON_NM), if bad { own } else { 0 }, "{what}");
                assert_eq!(f.data.channels[8] == NOT_MEASURED, bad && line == 0, "{what}");
                assert_eq!(f.data.digital & BUTTON != 0, !(bad && line == 1), "{what}");
            }
        }
    }
}

#[test]
fn both_inputs_start_not_measured_and_the_lever_absent() {
    // Everything good and the button held from the start: a whole lockout, reason 1 (§8.8), whatever the first
    // tick's missing records.
    let mut w = World::new(500);
    w.gpio = Box::new(|_| booth_with(0, false, true));
    let mut s = Sim::new(w);
    s.run(9 * MS);
    let measured = s.frames().iter().position(|f| f.data.digital & BUTTON_NM == 0).unwrap();
    assert!((245..=252).contains(&measured), "{measured}");
    assert!(s.frames()[..measured].iter().all(|f| f.data.digital & BUTTON == 0));
    assert_eq!(s.last_slow(27, 4 * MS) & 0xF, 1, "the lever's reason, absent");
}

#[test]
fn an_unplugged_lever_is_absent_and_a_faulty_cable_a_fault() {
    // With no lever plugged in the board holds the lever's fault line low as well (U901's fourth comparator sees
    // the open presence pin), so both pins say so at once. The reason is 1; with the plug in and the line low, 2.
    for (present, reason) in [(false, 1), (true, 2)] {
        let mut w = World::new(1_400);
        w.gpio = Box::new(move |t| {
            if t < World::tick_ns(700) { booth_with(0, false, true) } else { gpio(true, [present, true], false, true) }
        });
        let mut s = Sim::new(w);
        s.run(27 * MS);
        let frames = s.frames();
        for f in frames.iter().filter(|f| f.tick >= 700) {
            assert_eq!(f.data.digital, LEVER_NM | BUTTON, "tick {}: never measured, and the button stays", f.tick);
            assert_eq!(f.data.channels[8], NOT_MEASURED);
        }
        assert!(frames.iter().any(|f| f.tick == 698 && f.data.digital & LEVER_NM == 0));
        assert_eq!(s.last_slow(27, 26 * MS) & 0xF, reason, "plug in: {present}");
    }
}

#[test]
fn a_broken_button_wire_is_never_a_press_whenever_it_comes() {
    // The level wrong first and the fault line low 6 µs later, at every half microsecond of a frame, with the
    // converter running; and 9.9 µs later with it stopped, when the booth is read from the live pins.
    for (stops, lag) in [(None, 6_000), (Some(500), 9_900)] {
        for phase in (0..FRAME_NS).step_by(500) {
            let at = World::tick_ns(1_000) + phase;
            let mut w = World::new(1_100);
            w.adc_stops_at = stops;
            w.gpio = Box::new(move |t| booth_with(1, t >= at + lag, t >= at));
            let mut s = Sim::new(w);
            s.run(21 * MS);
            let what = format!("converter stops {stops:?}, {phase} ns into the frame");
            assert!(s.frames().iter().all(|f| f.data.digital & BUTTON == 0), "{what}: a press");
            let last = *s.frames().last().unwrap();
            assert_eq!(last.data.digital & BUTTON_NM, BUTTON_NM, "{what}");
            assert!(s.frames().iter().any(|f| f.tick == 999 && f.data.digital & BUTTON_NM == 0), "{what}");
        }
    }
}

#[test]
fn a_button_plug_pulled_and_a_record_that_never_comes_are_never_a_press() {
    // The plug out: its wire goes high at once, its presence pin and fault line up to 6 µs later. With the converter
    // running, and stopped 500 ticks before, so that its records are missing and the pins are read live.
    for (stops, lag) in [(None, 6_000), (Some(500), 9_900)] {
        for phase in (0..FRAME_NS).step_by(500) {
            let at = World::tick_ns(1_000) + phase;
            let mut w = World::new(1_100);
            w.adc_stops_at = stops;
            w.gpio = Box::new(move |t| gpio(t >= at, [true, t < at + lag], true, t < at + lag));
            let mut s = Sim::new(w);
            s.run(21 * MS);
            let what = format!("converter stops {stops:?}, {phase} ns into the frame");
            assert!(s.frames().iter().all(|f| f.data.digital & BUTTON == 0), "{what}: a press");
            assert_eq!(s.frames().last().unwrap().data.digital & BUTTON_NM, BUTTON_NM, "{what}");
            assert!(s.frames().iter().any(|f| f.tick == 999 && f.data.digital & BUTTON_NM == 0), "{what}");
        }
    }
}

#[test]
fn a_fault_that_ends_is_never_a_press_either() {
    // The other way round: the fault line lets go while the level is still wrong for 6 µs.
    for phase in (0..FRAME_NS).step_by(500) {
        let at = World::tick_ns(1_000) + phase;
        let mut w = World::new(1_400);
        w.gpio = Box::new(move |t| booth_with(1, (at - 200_000..at).contains(&t), (at - 200_000..at + 6_000).contains(&t)));
        let mut s = Sim::new(w);
        s.run(27 * MS);
        // The start of the fault has no lag here, so only its end could be read as a press.
        assert!(s.frames().iter().all(|f| f.data.digital & BUTTON == 0), "{phase} ns into the frame");
    }
}

#[test]
fn ticks_out_of_step_are_no_reason_to_restart() {
    // 1,000 in a row, each refused by the link's rules and none framed.
    let mut w = World::new(4_000);
    w.out_of_step = 2_000..3_000;
    w.send(500, Command::PdThresh { pd1: 1000, pd2: 2000 });
    let mut s = Sim::new(w);
    s.run(80 * MS);
    assert!(!s.frames().iter().any(|f| (2_000..3_000).contains(&f.tick)));
    assert!(s.frames().iter().filter(|f| f.tick >= 3_001).count() > 990);
    s.never_near_a_restart();
    assert_eq!(s.last_slow(12, 79 * MS), 2000, "the threshold is kept");
}

// --- core 1's guard ---------------------------------------------------------------------------------

#[test]
fn ticks_from_before_the_watch_began_never_stall_it() {
    // The tick clock already running, and core 1 (and core 0) late by anything up to three rings.
    for late in [0, 1, 7, 8, 9, 40, 63, 64, 65, 100, 192] {
        let mut s = Sim::new(World::new(1_000));
        s.start_both_at(World::tick_ns(late) + 5_000);
        s.run(18 * MS);
        s.never_near_a_restart();
        assert!(s.frames().len() > 600, "late by {late} ticks");
    }
}

#[test]
fn a_core_0_that_stops_is_still_caught() {
    let mut s = Sim::new(World::new(3_000));
    s.run(20 * MS);
    s.never_near_a_restart();
    s.core0_runs = false;
    s.run(25 * MS);
    let last_fed = *s.fed.borrow().last().unwrap();
    assert!(last_fed < 20 * MS + 10 * FRAME_NS, "fed until {last_fed}");
    assert!(s.chip1.idles.len() >= 45, "idle bytes in its place: {}", s.chip1.idles.len());
}

#[test]
fn a_frame_channel_that_never_comes_free_is_caught() {
    let mut s = Sim::new(World::new(3_000));
    s.chip0.channel_jams_at = 20 * MS;
    s.run(30 * MS);
    assert!(*s.fed.borrow().last().unwrap() < 21 * MS, "a frame built and not sent is no answer");
}

// --- the thresholds ---------------------------------------------------------------------------------

#[test]
fn each_threshold_reaches_its_own_comparator_and_is_reported_after() {
    let mut w = World::new(4_000);
    w.send(1_000, Command::PdThresh { pd1: 1000, pd2: 2000 });
    let mut s = Sim::new(w);
    // The defaults first: at the DAC, and reported as the hub's.
    s.run(18 * MS);
    assert_eq!(s.dac_codes(), [819, 819]);
    assert_eq!((s.last_slow(11, 15 * MS), s.last_slow(12, 15 * MS)), (0x8333, 0x8333));
    s.run(60 * MS);
    assert_eq!(s.dac_codes(), [1000, 2000]);
    assert_eq!((s.last_slow(11, 50 * MS), s.last_slow(12, 50 * MS)), (1000, 2000));
    // No frame ever says a value the DAC did not hold by then.
    let set = |ch: usize, code: u16| s.chip1.parts.dac.set_at.iter().find(|x| x.1 == ch && x.2 == code).unwrap().0;
    for f in s.frames() {
        if let ch @ (11 | 12) = f.data.counter as usize {
            let (code, default) = (f.data.slow & 0xFFF, f.data.slow & 0x8000 != 0);
            assert!([(0, true), (819, true), ([1000, 2000][ch - 11], false)].contains(&(code, default)));
            if code != 0 {
                assert!(set(ch - 11, code) < f.t, "sub-slot {ch} says {code} before the DAC has it");
            }
        }
    }
}

#[test]
fn a_dac_that_does_not_answer_is_never_reported_in_force() {
    let mut w = World::new(10_000);
    w.send(500, Command::PdThresh { pd1: 1000, pd2: 2000 });
    let mut s = Sim::new(w);
    s.chip1.parts.dac.absent = true;
    s.run(100 * MS);
    let words: Vec<u16> = s.frames().iter().filter(|f| matches!(f.data.counter, 11 | 12)).map(|f| f.data.slow).collect();
    assert!(words.len() > 100 && words.iter().all(|&w| w == 0x8000), "{words:x?}");
    // Tried again, at its pace; nothing else is touched.
    let tries = s.chip1.parts.dac.addressed as u64;
    assert!((5..=100 * MS / dac::RETRY_NS + 1).contains(&tries), "{tries} tries");
    s.never_near_a_restart();
    assert!(s.frames().iter().filter(|f| f.tick > 1_500).all(|f| !f.data.channels[..9].contains(&NOT_MEASURED)));
    // It answers at last.
    s.chip1.parts.dac.absent = false;
    s.run(150 * MS);
    assert_eq!(s.dac_codes(), [1000, 2000]);
    assert_eq!((s.last_slow(11, 140 * MS), s.last_slow(12, 140 * MS)), (1000, 2000));
}

#[test]
fn a_dac_that_acknowledges_and_holds_something_else_is_not_in_force() {
    // Channel B's register has a bit that does not take: every write is acknowledged.
    let mut w = World::new(3_000);
    w.send(500, Command::PdThresh { pd1: 1000, pd2: 2001 });
    let mut s = Sim::new(w);
    s.chip1.parts.dac.dead_bits = [0, 1];
    s.run(50 * MS);
    assert_eq!(s.dac_codes(), [1000, 2000]);
    assert_eq!((s.last_slow(11, 40 * MS), s.last_slow(12, 40 * MS)), (1000, 0x8000));
    // One that takes the write and cannot be read back: neither is known.
    let mut s = Sim::new(World::new(3_000));
    s.chip1.parts.dac.unreadable = true;
    s.run(50 * MS);
    assert_eq!(s.dac_codes(), [819, 819]);
    assert_eq!((s.last_slow(11, 40 * MS), s.last_slow(12, 40 * MS)), (0x8000, 0x8000));
}

#[test]
fn a_dac_that_loses_a_confirmed_setting_is_found_out_and_set_again() {
    let mut s = Sim::new(World::new(30_000));
    s.run(50 * MS);
    let writes = s.chip1.parts.dac.addressed;
    s.run(290 * MS);
    assert_eq!(s.chip1.parts.dac.addressed, writes, "checked, and not written again");
    s.chip1.parts.dac.power_cycle();
    s.run(450 * MS);
    assert_eq!((s.dac_codes(), s.last_slow(11, 450 * MS)), ([819, 819], 0x8333));
    let lost = s.frames().iter().filter(|f| f.t > 290 * MS && f.data.counter == 11 && f.data.slow == 0x8000).count();
    assert!(lost >= 1, "said so meanwhile");
}

// --- the bus ----------------------------------------------------------------------------------------

/// While the bus is held: every channel but 7 measured in every frame, 7 not, and the watchdog fed.
fn only_channel_7_is_lost(s: &Sim, from: u64, to: u64, what: &str) {
    let held: Vec<_> = s.frames().into_iter().filter(|f| (from..to).contains(&f.t)).collect();
    assert!(held.len() as u64 > (to - from) / FRAME_NS - 5, "{what}: frames lost");
    for f in &held {
        assert_eq!(f.data.channels[7], NOT_MEASURED, "{what}: tick {}", f.tick);
        assert!(OTHERS.iter().all(|&ch| f.data.channels[ch] != NOT_MEASURED), "{what}: tick {}", f.tick);
        assert_eq!(f.data.digital & (LEVER_NM | BUTTON_NM), 0, "{what}");
    }
    assert_eq!(s.last_slow(21, to) >> 12, 2, "{what}: channel 7's reason, a fault");
    s.never_near_a_restart();
}

#[test]
fn a_line_held_low_costs_channel_7_alone() {
    for (sda, scl) in [(true, false), (false, true), (true, true)] {
        let what = format!("SDA held {sda}, SCL held {scl}");
        let mut s = Sim::new(World::new(15_000));
        s.run(100 * MS);
        assert_ne!(s.frames().last().unwrap().data.channels[7], NOT_MEASURED);
        s.chip1.held = (sda, scl);
        s.run(200 * MS);
        only_channel_7_is_lost(&s, 110 * MS, 200 * MS, &what);
        assert_eq!(s.last_slow(11, 200 * MS), 0x8333, "{what}: the DAC still holds its threshold");
        s.chip1.held = (false, false);
        s.run(250 * MS);
        assert!(s.frames().iter().filter(|f| f.t > 220 * MS).all(|f| f.data.channels[7] != NOT_MEASURED), "{what}");
        let longest = s.longest_pass;
        assert!(longest <= bus::LIMIT_NS + 20_000, "{what}: a pass of {longest} ns");
    }
}

#[test]
fn a_line_held_low_from_power_up_costs_channel_7_and_the_thresholds() {
    let mut s = Sim::new(World::new(10_000));
    s.chip1.held = (false, true);
    s.run(100 * MS);
    only_channel_7_is_lost(&s, 20 * MS, 100 * MS, "from power-up");
    assert_eq!(s.last_slow(11, 100 * MS), 0x8000, "never set, and never said to be");
    s.chip1.held = (false, false);
    s.run(150 * MS);
    assert_eq!((s.dac_codes(), s.last_slow(11, 150 * MS)), ([819, 819], 0x8333));
}

#[test]
fn a_part_left_in_the_middle_of_a_byte_is_freed() {
    // The hub restarted while the sensor sent a byte of zeros, 1 to 8 bits of it still to go.
    for left in 1..=8 {
        let mut s = Sim::new(World::new(2_500));
        s.chip1.leave_light_sending(left);
        assert!(!s.chip1.sda_high() && s.chip1.scl_high(), "held by the sensor");
        // Freed by the first transfer, not by a retry: the DAC holds its thresholds within 2 ms.
        s.run(2 * MS);
        assert_eq!(s.dac_codes(), [819, 819], "{left} bits left");
        s.run(40 * MS);
        assert_eq!(s.dac_codes(), [819, 819], "{left} bits left");
        assert_ne!(s.frames().last().unwrap().data.channels[7], NOT_MEASURED, "{left} bits left");
    }
}

#[test]
fn a_transfer_cut_short_anywhere_is_put_right_within_two_tries() {
    // SCL held from each microsecond of a read of the sensor, all zeros: the transfer ends as stuck,
    // within its limit. With the line free again the next brings the whole result, or the one after it: cut in
    // its own address's last bit, the sensor takes the freeing clocks for a read and starts to send.
    let chip = || Sim::new(World::new(0)).chip1;
    let (read, dark) = ([0u8], |c: &mut sim::Chip1| c.parts.light.lit = (0, 0));
    let (mut b, mut c) = (bus::Bus::new(), chip());
    b.write_read(&mut c, 0x44, &read, &mut [0; 4]).unwrap();
    let whole = c.now_ns();
    assert!((200_000..bus::LIMIT_NS).contains(&whole), "{whole} ns, simulated");
    let mut twice = 0;
    for from in (0..whole).step_by(1_000) {
        let (mut b, mut c) = (bus::Bus::new(), chip());
        dark(&mut c);
        c.scl_held_from = from;
        let got = b.write_read(&mut c, 0x44, &read, &mut [0; 4]);
        assert!(c.now_ns() <= bus::LIMIT_NS + 5_000, "held from {from} ns");
        if from < whole - 10_000 {
            assert_eq!(got, Err(bus::BusError::Stuck), "held from {from} ns");
        }
        c.scl_held_from = u64::MAX;
        let mut r = [0xFF; 4];
        if b.write_read(&mut c, 0x44, &read, &mut r).is_err() {
            twice += 1;
            b.write_read(&mut c, 0x44, &read, &mut r).expect("the second try");
        }
        assert_eq!(r, [0; 4], "held from {from} ns");
    }
    assert!((1..=8).contains(&twice), "{twice} needed a second try");
}

#[test]
fn a_refused_transfer_ends_with_a_stop() {
    let mut c = Sim::new(World::new(0)).chip1;
    c.parts.dac.absent = true;
    let mut b = bus::Bus::new();
    assert_eq!(b.write(&mut c, 0x60, &[0x40]), Err(bus::BusError::NoAck));
    assert_eq!(c.stops, 2, "one frees the bus, one ends the transfer");
}

// --- the ambient sensor ------------------------------------------------------------------------------

#[test]
fn registers_still_at_zero_are_not_darkness() {
    // The sensor's first conversion takes 40 ms here: until it ends its registers hold their reset value.
    let mut s = Sim::new(World::new(10_000));
    s.chip1.parts.light.first_after = 40 * MS;
    s.run(190 * MS);
    let first = s.frames().iter().position(|f| f.data.channels[7] != NOT_MEASURED).expect("it reads at last");
    assert!(s.frames()[first].t > 40 * MS, "measured at {} ns", s.frames()[first].t);
    assert!(s.frames()[first..].iter().all(|f| f.data.channels[7] > 0), "never 0 lux: the light is on");
}

#[test]
fn real_darkness_is_measured_throughout() {
    let mut s = Sim::new(World::new(20_000));
    s.chip1.parts.light.lit = (0, 0);
    s.run(390 * MS);
    // Three turns of the counter: the result that is all zeros comes round and costs nothing.
    assert!(s.frames().iter().filter(|f| f.t > 40 * MS).all(|f| f.data.channels[7] == 0));
}

#[test]
fn a_sensor_that_lost_its_power_is_woken_and_never_reads_dark() {
    let mut s = Sim::new(World::new(15_000));
    s.run(100 * MS);
    s.chip1.parts.light.power_cycle();
    s.run(290 * MS);
    assert!(s.frames().iter().filter(|f| f.t > 40 * MS).all(|f| f.data.channels[7] != 0), "a false 0 lux");
    assert!(s.frames().iter().any(|f| f.t > 100 * MS && f.data.channels[7] == NOT_MEASURED), "it goes stale");
    assert_ne!(s.frames().last().unwrap().data.channels[7], NOT_MEASURED, "it reads again");
}

#[test]
fn an_unplugged_sensor_is_absent_and_a_tripped_supply_a_fault() {
    let mut s = Sim::new(World::new(12_000));
    s.chip1.parts.light.absent = true;
    s.run(50 * MS);
    only_channel_7_is_not_measured(&s, 1);
    s.chip1.parts.light.absent = false;
    s.run(100 * MS);
    assert_ne!(s.frames().last().unwrap().data.channels[7], NOT_MEASURED);
    s.chip1.ambient_fault = true;
    s.run(150 * MS);
    only_channel_7_is_not_measured(&s, 2);
}

fn only_channel_7_is_not_measured(s: &Sim, reason: u16) {
    assert_eq!(s.frames().last().unwrap().data.channels[7], NOT_MEASURED);
    assert_eq!(s.last_slow(21, u64::MAX) >> 12, reason);
}

#[test]
fn the_link_idles_until_ticks_come() {
    let mut s = Sim::new(World::new(0));
    s.run(5 * MS);
    assert!(s.frames().is_empty());
    // One every 100 µs, the first at once.
    assert!((50..=51).contains(&s.chip0.bytes.len()), "{}", s.chip0.bytes.len());
    assert!(s.chip0.bytes.iter().all(|&b| b == IDLE));
    s.never_near_a_restart();
}

#[test]
fn the_cores_start_agreed() {
    let hub = Hub::new(UnitBlock::DEFAULT, FW);
    assert_eq!(Cross::new().thresholds(), hub.thresholds());
    let _ = (Core0::new(hub, true, Busy::new(|_| ())), Core1::new(&Sim::new(World::new(0)).chip1, &Cross::new()));
    assert_eq!(pins::BUTTON_N, 18);
}
