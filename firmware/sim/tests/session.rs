//! The hub's link states, `Hub` and `Watch` (xmultitap-core), against the simulated board and in
//! whole simulated sessions (design §7, §8.6, §11, §13 stage 1; the plan's Task 8).
//!
//! Two ways in: `Feed` drives a `Hub` directly, tick by tick, as a board would, and reads its
//! frames back with the host decoder; `Rig` (xmultitap-sim) joins a `Hub` and `Watch` to a `SimBoard`
//! over a simulated line, so a test sees what the board's DACs and booth lines show.

use xmultitap_core::hub::{Hub, PD_NOT_IN_FORCE, PD_THRESH_DEFAULT};
use xmultitap_core::link_state::{FRAME_NS, LinkState, WatchAction};
use xmultitap_core::sample::{Reason, Sample};
use xmultitap_core::unit::UnitBlock;
use xmultitap_link::command::{Command, encode_command};
use xmultitap_link::consts::{FRAME_MAX, IDLE, NOT_MEASURED};
use xmultitap_link::crc::crc16;
use xmultitap_link::digital::{BUTTON, Input, LEVER_NM, LeverThresh};
use xmultitap_link::frame::{DataFrame, Layout, decode_frame, encode_frame};
use xmultitap_link::slow::{self, Climate, LeverThreshold, Threshold, read_slow};
use xmultitap_sim::board::{SENTINEL_V, SimBoard};
use xmultitap_sim::session::{DebounceModel, READBACK_BOUND_FRAMES, SIM_FW};
use xmultitap_sim::{Faults, Period, Rig, SessionCfg, SplitMix, TickInput, run_session};

const IDLE_CHUNK: u8 = 0;

/// A `Hub` fed ticks directly, one frame period apart unless told otherwise.
struct Feed {
    hub: Hub,
    t: u64,
    lo: u8,
    input: TickInput,
    /// The next time `timers` will call `on_timer` at.
    timer_t: u64,
}

impl Feed {
    fn new(unit: UnitBlock) -> Self {
        Feed { hub: Hub::new(unit, SIM_FW), t: 0, lo: 3, input: TickInput::quiet(), timer_t: 0 }
    }

    /// The tick one frame period after the last, carrying `chunk`; its frame, if the hub wrote one.
    fn tick(&mut self, chunk: u8) -> Option<DataFrame> {
        self.t += FRAME_NS;
        self.lo = (self.lo + 1) & 3;
        self.tick_at(self.t, self.lo, chunk)
    }

    fn tick_at(&mut self, t: u64, lo: u8, chunk: u8) -> Option<DataFrame> {
        let mut out = [0u8; FRAME_MAX];
        let i = &self.input;
        let n = self.hub.on_tick(t, lo << 6 | chunk, &i.samples, i.clip_in, &i.booth, &i.hk, &mut out);
        (n > 0).then(|| decode_frame(&out[..n]).expect("the host decoder reads every frame the hub writes"))
    }

    /// `n` ticks that never reach the hub: the board's clock and counter run on.
    fn lose(&mut self, n: u64) {
        self.t += n * FRAME_NS;
        self.lo = ((self.lo as u64 + n) & 3) as u8;
    }

    /// Call the timer every 1 µs up to `until`; the times it gave an idle byte (always `0x55`).
    fn timers(&mut self, until: u64) -> Vec<u64> {
        let mut idles = vec![];
        while self.timer_t <= until {
            if let Some(b) = self.hub.on_timer(self.timer_t) {
                assert_eq!(b, IDLE);
                idles.push(self.timer_t);
            }
            self.timer_t += 1_000;
        }
        idles
    }

    /// Three ticks, then the fourth's frame.
    fn up(&mut self) -> DataFrame {
        for _ in 0..3 {
            assert!(self.tick(IDLE_CHUNK).is_none());
        }
        assert_eq!(self.hub.state(), LinkState::Up);
        self.tick(IDLE_CHUNK).expect("frames from the fourth tick")
    }

    /// A command's chunks, then the idle chunk that closes it, then one more tick (the boundary
    /// at which it takes effect). The frames written meanwhile.
    fn send(&mut self, c: Command) -> Vec<DataFrame> {
        let mut buf = [0u8; 8];
        let n = encode_command(c, &mut buf);
        let mut frames = vec![];
        for &chunk in buf[..n].iter().chain([IDLE_CHUNK, IDLE_CHUNK].iter()) {
            frames.extend(self.tick(chunk));
        }
        frames
    }

    /// Idle ticks until a frame carrying sub-slot `sub` goes out; its slow word.
    fn slow(&mut self, sub: u8) -> u16 {
        for _ in 0..64 {
            if let Some(f) = self.tick(IDLE_CHUNK) {
                if f.counter == sub {
                    return f.slow;
                }
            }
        }
        panic!("sub-slot {sub} did not go out in 64 ticks");
    }
}

fn pd(pd1: u16, pd2: u16) -> [Threshold; 2] {
    [Threshold { code: pd1, default: false }, Threshold { code: pd2, default: false }]
}

const PD_DEFAULT: [Threshold; 2] = [Threshold { code: PD_THRESH_DEFAULT, default: true }; 2];

/// A unit block whose booth fields are these raw values, read back from its bytes.
fn unit_with(lockout: u16, threshold: u16, hysteresis: u16) -> Option<UnitBlock> {
    let u = UnitBlock {
        unit_id: 7,
        booth_lockout_100us: lockout,
        lever: LeverThresh { threshold, hysteresis },
        ..UnitBlock::DEFAULT
    };
    UnitBlock::from_bytes(&u.to_bytes())
}

// ---------------------------------------------------------------------------------------------
// Link states (§8.6)

#[test]
fn test_up_after_three_consistent_ticks() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    // No ticks: idle bytes every 100 µs from power-up.
    assert_eq!(f.timers(350_000), [0, 100_000, 200_000, 300_000]);
    assert_eq!(f.hub.state(), LinkState::Starting);
    // Three ticks: no frame for any; Up after the third. The idle bytes go on until then.
    f.t = 340_000;
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert_eq!(f.hub.state(), LinkState::Starting);
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert_eq!(f.timers(399_000), [] as [u64; 0], "the 400 µs idle byte is not yet due");
    assert_eq!(f.hub.state(), LinkState::Starting);
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert_eq!(f.hub.state(), LinkState::Up);
    // Up: no idle byte at 400 µs or after; a frame from the fourth tick, answering it.
    assert_eq!(f.timers(f.t + 19_000), [] as [u64; 0]);
    let fr = f.tick(IDLE_CHUNK).expect("the fourth tick's frame");
    assert_eq!((fr.frame_lo, fr.layout, fr.n_ch), (f.lo, Layout::Full, 9));

    // A tick whose frame_lo does not follow restarts the count: Up only after three that do.
    let mut f = Feed::new(UnitBlock::DEFAULT);
    let mut frames = vec![];
    for (n, lo) in [0u8, 1, 3, 0, 1, 2, 3].into_iter().enumerate() {
        frames.push(f.tick_at(20_000 * (n as u64 + 1), lo, IDLE_CHUNK).is_some());
    }
    assert_eq!(frames, [false, false, false, false, false, true, true]);
    // So does a late tick (more than 1.5 frame periods).
    let mut f = Feed::new(UnitBlock::DEFAULT);
    let times = [20_000u64, 40_000, 70_001, 90_001, 110_001, 130_001];
    let frames: Vec<bool> = times.iter().enumerate().map(|(n, &t)| f.tick_at(t, n as u8 & 3, 0).is_some()).collect();
    assert_eq!(frames, [false, false, false, false, false, true]);
}

#[test]
fn test_down_after_five_frames_without_ticks() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.t = 1_000_000;
    f.timer_t = 1_000_000;
    f.up();
    f.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    assert_eq!(f.hub.thresholds(), pd(1000, 2000));
    f.timers(f.t);
    // The ticks stop. Up through 5.5 frame periods (110 µs), Down after.
    let last = f.t;
    assert_eq!(f.timers(last + 110_000), [] as [u64; 0]);
    assert_eq!(f.hub.state(), LinkState::Up);
    // Then only 0x55, every 100 µs (`timers` asserts each is 0x55; no tick, so no frame).
    let idles = f.timers(last + 500_000);
    assert_eq!(f.hub.state(), LinkState::Down);
    assert_eq!(idles, [last + 111_000, last + 211_000, last + 311_000, last + 411_000]);
    // Ticks return: up as at start, three ticks without a frame, the thresholds kept.
    f.t = last + 600_000;
    f.lo = 2;
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert!(f.tick(IDLE_CHUNK).is_none());
    assert_eq!(f.hub.state(), LinkState::Up);
    assert!(f.tick(IDLE_CHUNK).is_some());
    assert_eq!(f.hub.thresholds(), pd(1000, 2000));
    // A Down discards a command in progress: half a command, then Down, then the rest.
    let mut buf = [0u8; 8];
    encode_command(Command::PdThresh { pd1: 5, pd2: 6 }, &mut buf);
    for &c in &buf[..3] {
        f.tick(c);
    }
    f.timers(f.t);
    f.timers(f.t + 300_000);
    assert_eq!(f.hub.state(), LinkState::Down);
    f.t += 400_000;
    f.up();
    for &c in &buf[3..7] {
        f.tick(c);
    }
    for _ in 0..3 {
        f.tick(IDLE_CHUNK);
    }
    assert_eq!(f.hub.thresholds(), pd(1000, 2000));
    assert_eq!(f.hub.ack().accepted, 1);
    // Only the tail, read as a run of its own after the idle chunk that came up with the link, was
    // rejected: the half before Down was discarded, not closed and judged.
    assert_eq!(f.slow(22) >> 8, 1);
}

#[test]
fn test_four_lost_ticks_are_a_break_though_frame_lo_matches() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.up();
    let mut buf = [0u8; 8];
    let n = encode_command(Command::PdThresh { pd1: 1000, pd2: 2000 }, &mut buf);
    for &c in &buf[..4] {
        f.tick(c);
    }
    // Four ticks lost: the next comes 100 µs after the last, short of Down (110 µs), and its
    // frame_lo is the last one's + 5, the expected one mod 4.
    let lo_before = f.lo;
    f.lose(4);
    let fr = f.tick(buf[4]).expect("the tick after the gap is answered");
    assert_eq!(f.lo, (lo_before + 1) & 3);
    assert_eq!(fr.frame_lo, f.lo);
    assert_eq!(f.hub.state(), LinkState::Up);
    for &c in &buf[5..n] {
        f.tick(c);
    }
    for _ in 0..3 {
        f.tick(IDLE_CHUNK);
    }
    // The command was discarded: no ack (sub-slot 13 all zero), nothing changed; four ticks counted.
    assert_eq!(f.hub.thresholds(), PD_DEFAULT);
    assert_eq!(f.hub.ack(), Default::default());
    assert_eq!(f.slow(13), 0);
    assert_eq!(f.hub.lost_ticks(), 4);
    assert_eq!(f.slow(22) & 0xFF, 4);
    // A tick whose frame_lo is not the expected one is a break too: a command it cuts is
    // discarded, with no ack and no rejection.
    for &c in &buf[..3] {
        f.tick(c);
    }
    f.t += FRAME_NS;
    f.lo = (f.lo + 1) & 3;
    assert!(f.tick_at(f.t, (f.lo + 2) & 3, buf[3]).is_none(), "out of step: not framed");
    for &c in &buf[4..n] {
        f.tick(c);
    }
    for _ in 0..3 {
        f.tick(IDLE_CHUNK);
    }
    assert_eq!((f.hub.ack(), f.hub.thresholds()), (Default::default(), PD_DEFAULT));
    assert_eq!(f.hub.lost_ticks(), 5, "counted once");
    // A command with a wrong check is rejected, acknowledged with its reason and counted.
    let mut bad = buf;
    bad[n - 1] ^= 1;
    for &c in bad[..n].iter().chain(&[IDLE_CHUNK, IDLE_CHUNK]) {
        f.tick(c);
    }
    assert_eq!((f.hub.ack().result, f.hub.ack().accepted), (1, 0));
    assert_eq!(f.slow(22) >> 8, 1, "one rejected command");
    // The same command whole is applied.
    f.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    assert_eq!(f.hub.thresholds(), pd(1000, 2000));
    // One lost tick is a break by the timer too (40 µs), counted once; and five are Down.
    f.lose(1);
    assert!(f.tick(IDLE_CHUNK).is_some());
    assert_eq!(f.hub.lost_ticks(), 6);
    f.lose(5);
    assert!(f.tick(IDLE_CHUNK).is_none(), "120 µs without a tick is Down: the tick starts again");
    assert_ne!(f.hub.state(), LinkState::Up);
    assert_eq!(f.hub.lost_ticks(), 6, "Down is not counted as lost ticks");
}

#[test]
fn test_a_command_cut_by_a_tick_gap_is_discarded_and_the_resend_applies() {
    let mut rig = Rig::new(UnitBlock::DEFAULT, 11, Faults::none());
    rig.run_quiet(300);
    rig.board.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    let mut periods = rig.run_quiet(1);
    let first = rig.board.transmissions()[0];
    assert!(first.first_tick + 3 > rig.tick(), "the gap must still be ahead");
    // The clock fiber dark over the command's fourth and fifth chunks: 60 µs, a break.
    rig.board.faults.gaps.push((SimBoard::tick_ns(first.first_tick + 3), SimBoard::tick_ns(first.first_tick + 5)));
    periods.extend(rig.run_quiet(400));
    let tx = rig.board.transmissions();
    assert_eq!(tx.len(), 2, "{tx:?}");
    assert!(tx[1].resend);
    assert_eq!(rig.hub.thresholds(), pd(1000, 2000));
    assert_eq!(rig.hub.ack().accepted, 1, "applied once");
    assert_eq!(rig.hub.lost_ticks(), 2);
    let accepted: Vec<u64> =
        periods.iter().flat_map(|p| p.delivered.iter().flatten()).filter_map(|d| d.accepted_from).collect();
    assert_eq!(accepted, [tx[1].closing_tick], "the resend, not the cut command, took effect");
    // Before the resend took effect, nothing had changed.
    let before: Vec<_> = periods
        .iter()
        .flat_map(|p| p.delivered.iter().flatten())
        .filter(|d| d.tick <= tx[1].closing_tick)
        .map(|d| d.thresholds)
        .collect();
    assert!(before.iter().all(|&t| t == PD_DEFAULT));
    // The same setting sent again and cut the same way: the codes already match, so only the
    // accepted count, which did not advance, makes the board resend (§8.7).
    rig.board.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    rig.run_quiet(1);
    let again = rig.board.transmissions()[2];
    rig.board.faults.gaps.push((SimBoard::tick_ns(again.first_tick + 3), SimBoard::tick_ns(again.first_tick + 5)));
    rig.run_quiet(400);
    assert_eq!(rig.board.transmissions().len(), 4);
    assert_eq!(rig.hub.ack().accepted, 2);
}

#[test]
fn test_a_command_takes_effect_at_the_next_frame_boundary() {
    // Judged on the idle chunk closing its run; in force, and acknowledged, from the next frame.
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.up();
    let mut buf = [0u8; 8];
    let n = encode_command(Command::LeverThresh { threshold: 20_000, hysteresis: 1_000 }, &mut buf);
    for &c in &buf[..n] {
        f.tick(c);
    }
    f.tick(IDLE_CHUNK); // judged now
    assert_eq!(f.hub.ack(), Default::default());
    assert!(f.hub.lever().default);
    let fr = f.tick(IDLE_CHUNK).unwrap(); // the next boundary
    assert_eq!((f.hub.ack().accepted, f.hub.ack().opcode), (1, 3));
    assert_eq!(f.hub.lever(), LeverThreshold { threshold: 20_000, hysteresis: 1_000, default: false });
    if fr.counter == 24 {
        assert_eq!(fr.slow, 20_000);
    }
    assert_eq!((f.slow(24), f.slow(25)), (20_000, 1_000));
}

#[test]
fn test_the_tilt_is_calibrated_before_its_clip_flag() {
    // A unit calibrated at raw 830 (0.125 V) and 26180 (4.000 V): raw 830 is sent as 819, and a
    // raw code at the rail stays at the rail, clipped (Call 7, Task 5).
    let unit = UnitBlock { unit_id: 7, tilt: xmultitap_core::tilt::TiltCal::from_points(830, 26_180), ..UnitBlock::DEFAULT };
    let mut f = Feed::new(unit);
    f.up();
    f.input.samples[2] = Sample::Value(830);
    assert_eq!(f.tick(IDLE_CHUNK).unwrap().channels[2], 819);
    f.input.samples[2] = Sample::Value(26_180);
    assert_eq!(f.tick(IDLE_CHUNK).unwrap().channels[2], 26_214);
    while f.tick(IDLE_CHUNK).unwrap().counter != 19 {}
    f.input.samples[2] = Sample::Value(i16::MAX);
    assert_eq!(f.tick(IDLE_CHUNK).unwrap().channels[2], i16::MAX);
    f.input = TickInput::quiet();
    assert_eq!(f.slow(19) >> 8, 1 << 2);
}

#[test]
fn test_the_lever_without_a_reading_is_reason_5_after_a_failed_adc_self_check() {
    // Channel 8 with no conversion is reason 4, ADC fault; once the firmware's start-up check of
    // the ADS8588S has failed (Task 16), the same missing reading is reason 5, self-check failed,
    // and an absent lever is still reason 1 (§11).
    for (failed, want) in [(false, Reason::AdcFault), (true, Reason::SelfCheck)] {
        let mut f = Feed::new(UnitBlock::DEFAULT);
        if failed {
            f.hub.adc_failed_self_check();
        }
        f.up();
        // Past the default 5.0 ms lockout, so the lever has been measured before it loses its
        // reading (until then the debounce holds its cause, absent).
        for _ in 0..300 {
            f.tick(IDLE_CHUNK);
        }
        f.input.booth.lever_code = None;
        while f.tick(IDLE_CHUNK).unwrap().counter != 27 {}
        let frame = f.tick(IDLE_CHUNK).unwrap();
        assert_eq!(frame.channels[8], NOT_MEASURED);
        assert_eq!(f.slow(27) & 0xF, want.code() as u16, "self-check failed: {failed}");
        f.input.booth.present[0] = false;
        while f.tick(IDLE_CHUNK).unwrap().counter != 27 {}
        f.tick(IDLE_CHUNK);
        assert_eq!(f.slow(27) & 0xF, Reason::Absent.code() as u16, "self-check failed: {failed}");
    }
}

#[test]
fn test_thresholds_survive_a_tick_gap_but_not_a_restart() {
    let mut rig = Rig::new(UnitBlock::DEFAULT, 12, Faults::none());
    rig.run_quiet(300);
    rig.board.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    rig.run_quiet(200);
    assert_eq!(rig.hub.thresholds(), pd(1000, 2000));
    // A 2 ms gap: the hub goes Down and comes up again; what was set is kept, so nothing is resent.
    let k = rig.tick();
    rig.board.faults.gaps.push((SimBoard::tick_ns(k + 5), SimBoard::tick_ns(k + 105)));
    let periods = rig.run_quiet(400);
    assert!(periods.iter().any(|p| p.delivered.iter().flatten().any(|d| d.state == LinkState::Down)));
    assert_eq!(rig.hub.state(), LinkState::Up);
    assert_eq!(rig.hub.thresholds(), pd(1000, 2000));
    assert_eq!(rig.board.transmissions().len(), 1);
    // A restart: a new Hub reads 819 with the default flag, and the board sees it.
    rig.restart_hub(UnitBlock::DEFAULT);
    assert_eq!(rig.hub.thresholds(), PD_DEFAULT);
    let mut saw_default = false;
    for _ in 0..400 {
        rig.run_quiet(1);
        saw_default |= rig.board.slow_words()[11] == 0x8000 | 819;
    }
    assert!(saw_default, "the board read sub-slot 11 as 819, hub default");
    // Its read-back resent the setting, which is in force again. (Sub-slot 13's count it compares
    // against was the old hub's, so the agreed count rule may resend once more: harmless.)
    assert!((2..=3).contains(&rig.board.transmissions().len()), "{:?}", rig.board.transmissions());
    assert_eq!(rig.hub.thresholds(), pd(1000, 2000));
    // A setting of exactly 819, the default's code: after a restart only bit 15 tells them apart
    // (§8.7), and the board's compare includes it.
    rig.board.send(Command::PdThresh { pd1: 819, pd2: 819 });
    rig.run_quiet(200);
    assert_eq!(rig.hub.thresholds(), pd(819, 819));
    rig.restart_hub(UnitBlock::DEFAULT);
    rig.run_quiet(400);
    assert_eq!(rig.hub.thresholds(), pd(819, 819), "resent though the codes matched");
}

#[test]
fn test_each_frame_answers_its_tick() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    let mut last = f.up().counter;
    let mut seen = 0;
    for n in 0..400u64 {
        if n % 7 == 3 {
            f.lose(1 + n % 3); // 1-3 ticks lost: a break, still answered
        }
        let fr = f.tick(IDLE_CHUNK).expect("every tick is framed");
        assert_eq!(fr.frame_lo, f.lo, "seq's frame_lo is the tick's");
        assert_eq!(fr.counter, (last + 1) & 63, "the counter advances by 1 per frame sent");
        last = fr.counter;
        seen += 1;
    }
    assert_eq!(seen, 400);
    // A tick whose frame_lo is not the one the time predicts is not framed, and the counter
    // does not move for it; nor for a doubled tick.
    let t = f.t;
    let lost = f.hub.lost_ticks();
    assert!(f.tick_at(t + FRAME_NS, (f.lo + 2) & 3, IDLE_CHUNK).is_none());
    f.lo = (f.lo + 1) & 3;
    f.t += FRAME_NS;
    assert!(f.tick_at(f.t + 400, f.lo, IDLE_CHUNK).is_none(), "a doubled tick");
    assert_eq!(f.hub.lost_ticks(), lost + 2, "each counted once");
    let fr = f.tick(IDLE_CHUNK).expect("the next tick in step: one bit flipped costs one frame");
    assert_eq!(fr.counter, (last + 1) & 63);
    last = fr.counter;
    // A board that restarted its counter: one tick refused, then the new count followed.
    f.lo = (f.lo + 2) & 3;
    assert!(f.tick(IDLE_CHUNK).is_none());
    let fr = f.tick(IDLE_CHUNK).expect("the board's new count is followed");
    assert_eq!((fr.frame_lo, fr.counter), (f.lo, (last + 1) & 63));
    assert_eq!(f.hub.lost_ticks(), lost + 3);
    // Through the board: every frame answers its own tick.
    let mut rig = Rig::new(UnitBlock::DEFAULT, 3, Faults::none());
    for p in rig.run_quiet(300) {
        if let Some(fr) = p.frame() {
            assert_eq!(fr.frame_lo, (p.tick & 3) as u8);
        }
    }
}

#[test]
fn test_watch_counts_only_ticks_core_0_should_frame() {
    use xmultitap_core::link_state::Watch;
    // The hub frames from the fourth tick of a run (§8.6), so the first three are never a stall;
    // five more without a frame are.
    let mut w = Watch::new();
    let mut t = 1_000_000;
    let mut actions = vec![];
    for _ in 0..8 {
        t += FRAME_NS;
        w.on_tick_seen(t);
        actions.push(w.poll(t + 2_000));
    }
    let none = WatchAction::None;
    assert_eq!(actions[..7], [none; 7]);
    assert_eq!(actions[7], WatchAction::SendIdle);
    // A frame each tick keeps it quiet; a run that starts after 5.5 frame periods without ticks
    // has its first three left out again.
    let mut w = Watch::new();
    for n in 0..20 {
        t += FRAME_NS;
        w.on_tick_seen(t);
        if n >= 3 {
            w.on_tick_answered(t);
        }
        assert_eq!(w.poll(t + 2_000), none);
    }
    t += 200_000;
    for _ in 0..7 {
        t += FRAME_NS;
        w.on_tick_seen(t);
        assert_eq!(w.poll(t + 2_000), none);
    }
    t += FRAME_NS;
    w.on_tick_seen(t);
    assert_eq!(w.poll(t + 2_000), WatchAction::SendIdle);
    assert_eq!(w.poll(t + 3_000), WatchAction::StopFeedingWatchdog);
    assert_eq!(w.poll(t + 102_000), WatchAction::SendIdle);
}

#[test]
fn test_ticks_the_hub_refuses_never_stall_the_watch() {
    // The link up, then a clock line gone bad: ticks doubled, and ticks out of step, far more than
    // `STALL_TICKS` of each in a row. Each is refused a frame, none is a stall, and what was set is kept.
    let mut f = Feed::new(UnitBlock::DEFAULT);
    let mut w = xmultitap_core::link_state::Watch::new();
    f.up();
    f.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    let watched = |f: &mut Feed, w: &mut xmultitap_core::link_state::Watch, t: u64, lo: u8| {
        w.on_tick_seen(t);
        let framed = f.tick_at(t, lo, IDLE_CHUNK).is_some();
        assert_eq!(f.hub.refused(), !framed);
        if framed || f.hub.refused() {
            w.on_tick_answered(t);
        }
        assert_eq!(w.poll(t), WatchAction::None);
        framed
    };
    let (t, lo) = (f.t, f.lo);
    for n in 1..=20 {
        assert!(!watched(&mut f, &mut w, t + n * 400, lo), "a doubled tick is not framed");
    }
    // Out of step: neither the count predicted nor the one that follows the last received.
    let mut wrong = 0;
    for n in 1..=20u64 {
        let lo = (lo as u64 + n + if n % 2 == 1 { 2 } else { 1 }) as u8 & 3;
        wrong += !watched(&mut f, &mut w, t + n * FRAME_NS, lo) as u32;
    }
    assert!(wrong >= 10, "{wrong} refused");
    assert_eq!(f.hub.state(), LinkState::Up);
    assert_eq!(f.hub.thresholds(), pd(1000, 2000));
}

#[test]
fn test_the_ambient_pair_is_one_reading() {
    // A new reading between sub-slots 14 and 15, its exponent and its mantissa's high bits different.
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.up();
    f.input.hk.ambient = (2, 0x3_1111, 4);
    assert_eq!(f.slow(14), 0x1111);
    f.input.hk.ambient = (7, 0x9_2222, 4);
    assert_eq!(f.slow(15), 0x0023, "the reading sub-slot 14 began");
    assert_eq!(f.slow(14), 0x2222);
    assert_eq!(f.slow(15), 0x0079);
}

#[test]
fn test_a_threshold_is_in_force_only_once_the_dac_has_it() {
    let words = |rig: &Rig| (rig.board.slow_words()[11], rig.board.slow_words()[12]);
    // A DAC that needs 30 ticks: until then the old values are reported; the board's read-back may resend
    // the same setting, and settles.
    let mut rig = Rig::new(UnitBlock::DEFAULT, 21, Faults::none());
    rig.dac.delay = 30;
    rig.run_quiet(300);
    assert_eq!(words(&rig), (0x8333, 0x8333));
    rig.board.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    rig.run_quiet(400);
    assert_eq!(words(&rig), (1000, 2000));
    let sent = rig.board.transmissions().len();
    assert!(sent <= 3, "{sent} transmissions");
    rig.run_quiet(1000);
    assert_eq!(rig.board.transmissions().len(), sent, "settled: no more resends");
    // A DAC that never answers: the command is acknowledged, and never reported in force. The board
    // sees the mismatch and goes on resending.
    let mut rig = Rig::new(UnitBlock::DEFAULT, 22, Faults::none());
    rig.dac.answers = false;
    rig.run_quiet(300);
    assert_eq!(words(&rig), (0x8000, 0x8000));
    rig.board.send(Command::PdThresh { pd1: 1000, pd2: 2000 });
    for _ in 0..1000 {
        rig.run_quiet(1);
        assert_eq!(words(&rig), (0x8000, 0x8000));
    }
    assert_eq!(rig.hub.thresholds(), pd(1000, 2000));
    assert!(rig.board.transmissions().len() > 3);
    assert_eq!(PD_NOT_IN_FORCE, Threshold { code: 0, default: true });
}

#[test]
fn test_a_stalled_frame_builder_sends_nothing_stale() {
    let mut rig = Rig::new(UnitBlock::DEFAULT, 4, Faults::none());
    let warm = rig.run_quiet(300);
    assert!(warm.iter().all(|p| p.watch == WatchAction::None));
    let before = warm.last().unwrap();
    assert!(before.out.iter().all(|&v| v.abs() < 0.02), "{:?}", before.out);
    // Core 0 stops; ticks still reach Watch.
    rig.core0_stalled = true;
    let after = rig.run_quiet(60);
    assert!(after.iter().all(|p| p.frames_sent == 0), "no frame is sent again");
    let first_idle = after.iter().position(|p| p.idle_sent > 0).expect("Watch has the line idle");
    assert!(first_idle <= 4, "idle bytes within 5 frame periods: period {first_idle}");
    assert!(after[first_idle..].iter().all(|p| p.watch != WatchAction::None), "it stops feeding the watchdog");
    assert!(rig.watch.stalled());
    let idles: u32 = after[first_idle..first_idle + 50].iter().map(|p| p.idle_sent).sum();
    assert_eq!(idles, 10, "one idle byte every 100 µs");
    // The board holds the last frame once, then writes the sentinel everywhere.
    assert_eq!(after[0].out, before.out, "held for one frame");
    for p in &after[1..] {
        assert_eq!(p.out, [SENTINEL_V; 9]);
        assert_eq!(p.booth, [Input::NotMeasured; 2]);
    }
}

// ---------------------------------------------------------------------------------------------
// The slow word and the digital word through the hub

#[test]
fn test_slow_word_cycles_all_64() {
    let mut f = Feed::new(UnitBlock { unit_id: 0x1234_5678, tick_to_sample_ns: 240, ..UnitBlock::DEFAULT });
    f.input.hk.pd_in_force = PD_DEFAULT; // as the DAC read them back
    f.up();
    let mut words = [None; 64];
    for _ in 0..64 {
        let fr = f.tick(IDLE_CHUNK).unwrap();
        assert!(words[fr.counter as usize].is_none(), "sub-slot {} twice in 64 frames", fr.counter);
        words[fr.counter as usize] = Some(fr.slow);
    }
    let words: [u16; 64] = words.map(|w| w.expect("every sub-slot once"));
    assert_eq!(words[0] >> 8, 0x13, "format 1.3");
    assert_eq!(words[17], 50, "the lockout in force, never 0");
    assert_eq!((words[11], words[12]), (0x8000 | 819, 0x8000 | 819));
    assert_eq!((words[24], words[25]), (0x8000 | 16384, 1638));
    assert_eq!(words[18], 0x0100, "the slow bus runs");
    assert_eq!(words[29..36], [2211, 4483, 0x000C, 0, 0x0301, 0x0102, 0x78F0]);
    assert!(words[36..].iter().all(|&w| w == 0));
    let s = read_slow(&words);
    let hk = TickInput::quiet().hk;
    assert_eq!((s.fw, s.unit_id, s.tick_to_sample_ns), (SIM_FW, 0x1234_5678, 240));
    assert_eq!(s.fir_delay_100ns, xmultitap_core::fir::group_delay_100ns(xmultitap_core::fir::R));
    assert_eq!((s.bay_mv, s.power_bits, s.charge_pct), (hk.battery.bay_mv, hk.battery.bits, hk.battery.charge_pct));
    assert_eq!((s.temp_decic, s.phantom_100ua), (hk.temp_decic, hk.phantom_100ua));
    assert_eq!((s.amb_exponent, s.amb_mantissa, s.amb_conv), hk.ambient);
    assert_eq!(s.climate, hk.climate);
    // USB is the battery report's bit 8 only (preflight F8): the snapshot's own `usb` is not read.
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.input.hk.usb = true;
    f.up();
    assert_eq!(f.slow(8) & 0x100, 0);
    f.input.hk.battery.bits |= 0x100;
    f.input.hk.usb = false;
    assert_eq!(f.slow(8) & 0x100, 0x100);
}

#[test]
fn test_the_booth_s_words_are_of_one_moment() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.up();
    while f.tick(IDLE_CHUNK).unwrap().counter != 17 {}
    let first = f.input.hk.climate;
    let mut words = [0u16; 64];
    for k in 0..128u8 {
        let fr = f.tick(IDLE_CHUNK).unwrap();
        words[fr.counter as usize] = fr.slow;
        if fr.counter == 18 {
            // The board is unplugged between sub-slots 18 and 29.
            f.input.hk.climate = Climate::NONE;
        }
        if fr.counter == 40 {
            assert_eq!(read_slow(&words).climate, if k < 64 { first } else { Climate::NONE });
        }
    }
}

#[test]
fn test_a_link_that_comes_back_carries_nothing_read_before_it_went() {
    // Dropped after sub-slot 18 of the climate's group, and after 14 of the light's pair.
    for after in [14u8, 18] {
        let mut f = Feed::new(UnitBlock::DEFAULT);
        f.up();
        while f.tick(IDLE_CHUNK).unwrap().counter != after {}
        // An hour without the board, while the booth changed.
        f.lose(3_600 * 50_000);
        f.hub.on_timer(f.t);
        assert_eq!(f.hub.state(), LinkState::Down);
        f.input.hk.climate = Climate::NONE;
        f.input.hk.ambient = (9, 0x9_8765, 4);
        let first = (0..100).find_map(|_| f.tick(IDLE_CHUNK)).expect("up again");
        assert_eq!(first.counter, after + 1, "the counter runs on");
        let mut words = [0u16; 64];
        words[first.counter as usize] = first.slow;
        while let Some(fr) = f.tick(IDLE_CHUNK).filter(|fr| fr.counter < 36) {
            words[fr.counter as usize] = fr.slow;
        }
        if after == 14 {
            assert_eq!(words[15], 9 << 4 | 9, "the new reading's half");
        }
        assert_eq!(read_slow(&words).climate.switches, Climate::NONE.switches);
        assert_eq!(words[29..33], [0x8000, 0x8000, 0xFFFF, 0x0011], "dropped after {after}");
    }
}

#[test]
fn test_a_reader_can_tell_a_link_drop_by_five_unanswered_ticks() {
    // §8.7: four ticks lost or fewer and the round is still of one moment; five and it is taken anew,
    // after at least as many ticks with no frame.
    for lost in 1..=8u64 {
        let mut f = Feed::new(UnitBlock::DEFAULT);
        f.up();
        while f.tick(IDLE_CHUNK).unwrap().counter != 18 {}
        let mut now = f.input.hk.climate;
        now.temp_centic = 2_345;
        assert_ne!(now, f.input.hk.climate);
        f.input.hk.climate = now;
        f.lose(lost);
        let refused = (0..100).position(|_| {
            let Some(fr) = f.tick(IDLE_CHUNK) else { return false };
            assert!(fr.counter < 29);
            true
        });
        let unanswered = lost + refused.expect("up again") as u64;
        let slow = loop {
            let fr = f.tick(IDLE_CHUNK).unwrap();
            if fr.counter == 29 {
                break fr.slow;
            }
        };
        assert_eq!(slow == 2_345, lost >= 5, "{lost} lost");
        assert_eq!(unanswered >= 5, lost >= 5, "{lost} lost, {unanswered} unanswered");
    }
}

#[test]
fn test_slow_bus_is_taken_from_the_link_and_not_kept_in_force() {
    let mut rig = Rig::new(UnitBlock::DEFAULT, 5, Faults::none());
    for _ in 0..200 {
        rig.run_period(|_, _| TickInput::quiet());
    }
    let before = rig.hub.slow_bus();
    assert_eq!((before.mode, before.seconds), (slow::bus::NORMAL, 0));
    rig.board.send(Command::SlowBus { mode: slow::bus::STOPPED, seconds: 90 });
    for _ in 0..1_000 {
        rig.run_period(|_, _| TickInput::quiet());
    }
    let b = rig.hub.slow_bus();
    assert_eq!((b.mode, b.seconds, b.count), (slow::bus::STOPPED, 90, before.count.wrapping_add(1)));
    // The sub-slot here says the bus runs, as it does once the time is over: nothing is resent.
    assert_eq!((rig.board.counters().transmissions, rig.board.counters().resends, rig.board.busy()), (1, 0, false));
}

#[test]
fn test_the_board_reads_major_1_from_minor_2_on() {
    for (version, read) in [(0x12u8, true), (0x13, true), (0x1F, true), (0x01, false), (0x10, false), (0x11, false), (0x23, false)] {
        let mut b = SimBoard::new(1, Faults::none());
        let mut buf = [0u8; FRAME_MAX];
        // Sub-slot 0 comes at tick 10: until then the board has no version, and shows nothing.
        for k in 0..70u64 {
            let t = SimBoard::tick_ns(k);
            b.advance(t);
            let counter = ((k + 54) % 64) as u8;
            let slow = if counter == 0 { u16::from(version) << 8 } else { 0 };
            assert!(k > 10 || b.outputs(t + 100) == [SENTINEL_V; 9], "no version yet, tick {k}");
            let f = DataFrame { counter, frame_lo: (k & 3) as u8, layout: Layout::Full, n_ch: 9, channels: [100; 16], slow, digital: 0 };
            let n = encode_frame(&f, &mut buf);
            b.receive(t + 15_000, &buf[..n]);
        }
        let c = b.counters();
        assert_eq!((c.good_frames, c.bad_frames, c.not_read), (69, 0, if read { 10 } else { 69 }), "{version:#04x}");
        assert_eq!(b.outputs(SimBoard::tick_ns(69) + 100)[0] == SENTINEL_V, !read, "{version:#04x}");
    }
}

#[test]
fn test_the_latches_hold_until_their_sub_slot_goes_out() {
    let mut f = Feed::new(UnitBlock::DEFAULT);
    f.up();
    // Run to just after sub-slot 21, then one frame with mic 1 absent, Tilt clipped and the
    // ambient stale; the rest clean.
    while f.tick(IDLE_CHUNK).unwrap().counter != 21 {}
    f.input.samples[0] = Sample::NotMeasured(Reason::Absent);
    f.input.samples[2] = Sample::Value(i16::MAX);
    f.input.samples[7] = Sample::NotMeasured(Reason::Stale);
    f.input.clip_in = 0b10; // mic 2's decimator input hit a rail
    f.tick(IDLE_CHUNK);
    f.input = TickInput::quiet();
    let w19 = f.slow(19);
    assert_eq!(w19 & 0xFF, 0b1000_0001, "not measured: mic 1 and ambient, latched");
    assert_eq!(w19 >> 8, 0b0000_0110, "clipped: mic 2 (clip_in) and Tilt");
    assert_eq!(f.slow(20) & 0xF, 1);
    assert_eq!(f.slow(21) >> 12, 3);
    // Sent once, they start again.
    assert_eq!((f.slow(19), f.slow(20), f.slow(21)), (0, 0, 0));
}

#[test]
fn test_the_lockout_comes_from_the_unit_block() {
    // Frames from a press to the release being reported, and sub-slot 17.
    fn lockout(unit: UnitBlock) -> (u64, u16) {
        let mut f = Feed::new(unit);
        f.up();
        for _ in 0..unit.lockout_in_force() as u64 * 5 * 2 {
            f.tick(IDLE_CHUNK); // measured, and out of the lockout that starts then
        }
        f.input.booth.button_pressed = true;
        assert_eq!(f.tick(IDLE_CHUNK).unwrap().digital, BUTTON, "the press in its frame");
        f.input.booth.button_pressed = false;
        let mut n = 1;
        while f.tick(IDLE_CHUNK).unwrap().digital & BUTTON != 0 {
            n += 1;
        }
        (n, f.slow(17))
    }
    assert_eq!(lockout(unit_with(0, 0, 0).unwrap()), (250, 50));
    assert_eq!(lockout(unit_with(10, 0, 0).unwrap()), (50, 10));
    assert_eq!(lockout(unit_with(1000, 0, 0).unwrap()).1, 1000);
    assert_eq!(lockout(UnitBlock::DEFAULT), (250, 50));
    assert_eq!(unit_with(1001, 0, 0), None, "a block holding 1001 is not valid");
    let bad = UnitBlock { unit_id: 7, booth_lockout_100us: 1001, ..UnitBlock::DEFAULT };
    assert_eq!(UnitBlock::from_flash(&bad.to_bytes()), UnitBlock::DEFAULT);
}

#[test]
fn test_the_lever_defaults_come_from_the_unit_block() {
    let mut f = Feed::new(unit_with(0, 0, 0).unwrap());
    f.up();
    assert_eq!((f.slow(24), f.slow(25)), (0x8000 | 16384, 1638));
    let unit = unit_with(0, 20000, 1000).unwrap();
    let mut f = Feed::new(unit);
    f.up();
    assert_eq!((f.slow(24), f.slow(25)), (0x8000 | 20000, 1000), "set values, read back as the default");
    assert_eq!(f.hub.lever(), LeverThreshold { threshold: 20000, hysteresis: 1000, default: true });
    // The comparator uses them.
    for _ in 0..600 {
        f.tick(IDLE_CHUNK);
    }
    f.input.booth.lever_code = Some(19_999);
    assert_eq!(f.tick(IDLE_CHUNK).unwrap().digital & 1, 0);
    f.input.booth.lever_code = Some(20_000);
    assert_eq!(f.tick(IDLE_CHUNK).unwrap().digital & 1, 1);
    // Each 0 alone is its own default.
    assert_eq!(unit_with(0, 0, 700).unwrap().lever_in_force(), LeverThresh { threshold: 16384, hysteresis: 700 });
    assert_eq!(unit_with(0, 32768, 0), None);
    assert_eq!(unit_with(0, 0, 32768), None);
}

#[test]
fn test_channel_8_and_bit_8_are_not_measured_in_the_same_frames() {
    let unit = unit_with(10, 0, 0).unwrap(); // a 1 ms lockout, so causes come and go often
    let mut f = Feed::new(unit);
    let mut model = DebounceModel::new(10);
    let up = f.up();
    assert_eq!(up.digital, model.step(&f.input.booth, LeverThresh::DEFAULT).0, "the model starts with the hub's first frame");
    let mut rng = SplitMix(8);
    let (mut flags26, mut reason27) = (false, 0u8);
    let mut reasons_seen = [false; 16];
    let mut nm_frames = 0;
    let (mut plug_out, mut fault) = (0u32, 0u32);
    for _ in 0..20_000 {
        if plug_out == 0 && rng.chance(0.002) {
            plug_out = 1 + rng.below(200) as u32;
        }
        if fault == 0 && rng.chance(0.001) {
            fault = 1 + rng.below(30) as u32;
        }
        f.input.booth.present[0] = plug_out == 0;
        f.input.booth.lever_ok = fault == 0;
        f.input.booth.lever_code = (!rng.chance(0.01)).then_some(rng.below(32_768) as i16);
        plug_out = plug_out.saturating_sub(1);
        fault = fault.saturating_sub(1);
        let fr = f.tick(IDLE_CHUNK).unwrap();
        let (word, why) = model.step(&f.input.booth, LeverThresh::DEFAULT);
        assert_eq!(fr.digital, word, "the hub's word is the model's");
        let nm = fr.channels[8] == NOT_MEASURED;
        assert_eq!(nm, fr.digital & LEVER_NM != 0, "channel 8 and bit 8 together");
        assert_eq!(nm, why.is_some());
        if let Some(r) = why {
            nm_frames += 1;
            flags26 = true;
            reason27 = r as u8;
            reasons_seen[r as usize] = true;
        } else {
            assert_eq!(Some(fr.channels[8]), f.input.booth.lever_code);
        }
        match fr.counter {
            26 => {
                assert_eq!(fr.slow & 1 != 0, flags26, "sub-slot 26: channel 8 latched");
                flags26 = false;
            }
            27 => {
                assert_eq!(fr.slow & 0xF, reason27 as u16, "sub-slot 27: channel 8's latest reason");
                reason27 = 0;
            }
            _ => {}
        }
    }
    assert!(nm_frames > 1_000);
    assert_eq!(
        [reasons_seen[1], reasons_seen[2], reasons_seen[4]],
        [true; 3],
        "plug pulls (1), supply faults (2) and missing readings (4) all came"
    );
}

// ---------------------------------------------------------------------------------------------
// The booth inputs at the board

/// Settle a rig (link up, both inputs measured and out of their first lockout).
fn settled(seed: u64) -> Rig {
    let mut rig = Rig::new(UnitBlock::DEFAULT, seed, Faults::none());
    rig.run_quiet(800);
    rig
}

#[test]
fn test_a_press_reaches_the_board_in_the_frame_it_was_sampled() {
    let mut rig = settled(5);
    let k = rig.tick() + 10;
    // Closed at tick k; bounces open at k+5 to k+8 and k+20; opened for good at k+100.
    let closed = |tick: u64| tick >= k && !(k + 5..=k + 8).contains(&tick) && tick != k + 20 && tick < k + 100;
    let periods: Vec<Period> = (0..400)
        .map(|_| {
            rig.run_period(|tick, _| {
                let mut i = TickInput::quiet();
                i.booth.button_pressed = closed(tick);
                i
            })
        })
        .collect();
    for p in &periods {
        let want = if p.tick < k || p.tick >= k + 250 { Input::Released } else { Input::Pressed };
        assert_eq!(p.booth[1], want, "tick {} (pressed at {k})", p.tick);
        assert_eq!(p.booth[0], Input::Released);
    }
}

#[test]
fn test_a_lever_crossing_the_threshold_is_pressed_in_the_frame_it_was_sampled() {
    let mut rig = settled(6);
    let (t, h) = (16_384i16, 1_638i16);
    let k1 = rig.tick() + 10;
    let k2 = k1 + 300; // inside the band, after the lockout
    let k3 = k1 + 600; // down to the threshold minus the hysteresis
    let position = |tick: u64| match tick {
        x if x < k1 => 0,
        x if x < k2 => t,
        x if x < k3 => t - h + 1,
        _ => t - h,
    };
    for _ in 0..700 {
        let p = rig.run_period(|tick, _| {
            let mut i = TickInput::quiet();
            i.booth.lever_code = Some(position(tick));
            i
        });
        let want = if p.tick >= k1 && p.tick < k3 { Input::Pressed } else { Input::Released };
        assert_eq!(p.booth[0], want, "tick {}", p.tick);
        assert_eq!(p.out[8], position(p.tick) as f64 * 5.0 / 32768.0, "channel 8 is the position");
    }
}

#[test]
fn test_a_pulled_booth_plug_reads_not_measured_never_released() {
    let mut rig = settled(7);
    let k = rig.tick() + 10;
    // Both pressed from k. The button's plug out at k+300 for 100 ticks, the lever's at k+700 for
    // 100, the lever's cable faulty at k+1100 for 50, the button's at k+1150 for 50, and a link gap at k+1500; pressed throughout.
    let booth = |tick: u64| {
        let mut i = TickInput::quiet();
        i.booth.button_pressed = tick >= k;
        i.booth.lever_code = Some(if tick >= k { 30_000 } else { 0 });
        i.booth.present[1] = !(k + 300..k + 400).contains(&tick);
        i.booth.present[0] = !(k + 700..k + 800).contains(&tick);
        i.booth.lever_ok = !(k + 1_100..k + 1_150).contains(&tick);
        i.booth.button_ok = !(k + 1_150..k + 1_200).contains(&tick);
        i
    };
    rig.board.faults.gaps.push((SimBoard::tick_ns(k + 1_500), SimBoard::tick_ns(k + 1_510)));
    let periods: Vec<Period> = (0..1_800).map(|_| rig.run_period(|tick, _| booth(tick))).collect();
    for p in periods.iter().filter(|p| p.tick >= k) {
        assert_ne!(p.booth, [Input::Released; 2]);
        assert!(!p.booth.contains(&Input::Released), "tick {}: {:?}", p.tick, p.booth);
    }
    let at = |tick: u64| periods.iter().find(|p| p.tick == tick).unwrap();
    // Not measured from the frame the plug is pulled in, through the hold of a whole lockout after.
    assert_eq!(at(k + 299).booth[1], Input::Pressed);
    assert_eq!(at(k + 300).booth[1], Input::NotMeasured);
    assert_eq!(at(k + 400 + 248).booth[1], Input::NotMeasured);
    assert_eq!(at(k + 400 + 249).booth[1], Input::Pressed);
    assert_eq!(at(k + 699).out[8], 30_000.0 * 5.0 / 32768.0);
    assert_eq!((at(k + 700).booth[0], at(k + 700).out[8]), (Input::NotMeasured, SENTINEL_V));
    assert_eq!(at(k + 700).booth[1], Input::Pressed, "the other input is unaffected");
    assert_eq!(at(k + 800 + 249).booth[0], Input::Pressed);
    assert_eq!(at(k + 1_100).booth, [Input::NotMeasured, Input::Pressed], "the lever's fault: the lever alone");
    assert_eq!(at(k + 1_100).out[8], SENTINEL_V);
    assert_eq!(at(k + 1_149).booth, [Input::NotMeasured, Input::Pressed]);
    assert_eq!(at(k + 1_150).booth, [Input::NotMeasured; 2], "the button's fault, in the lever's hold");
    assert_eq!(at(k + 1_150 + 249).booth, [Input::Pressed, Input::NotMeasured], "the lever back, the button held");
    assert_ne!(at(k + 1_150 + 249).out[8], SENTINEL_V);
    assert_eq!(at(k + 1_200 + 249).booth, [Input::Pressed; 2]);
    // The gap: the hub's frames stop; the board holds one frame, then not measured.
    assert_eq!(at(k + 1_500).booth, [Input::Pressed; 2], "held once");
    assert_eq!(at(k + 1_501).booth, [Input::NotMeasured; 2]);
}

// ---------------------------------------------------------------------------------------------
// The read-back (§8.7, preflight F3)

/// The periods it takes `rig` to put right a command sent with `xor` flipped into its chunks.
fn corrected(rig: &mut Rig, c: Command, xor: [u8; 8], wrong: impl Fn(&Rig) -> bool, right: impl Fn(&Rig) -> bool) -> u64 {
    rig.board.corrupt_next(xor);
    rig.board.send(c);
    let mut wrong_at = None;
    for n in 0..1_000u64 {
        rig.run_quiet(1);
        if wrong_at.is_none() && wrong(rig) {
            wrong_at = Some(n);
        }
        if wrong_at.is_some() && right(rig) {
            return n - wrong_at.unwrap();
        }
    }
    panic!("never corrected (wrong at {wrong_at:?})");
}

#[test]
fn test_a_check_passing_two_bit_error_is_resent_until_in_force() {
    // PD_THRESH(819, 2048) with bit 0 of its second and fifth chunks flipped passes the check and
    // sets 563 and 2080 (§8.7; the golden `command_pd_thresh_819_2048_two_bits_flipped_passes`).
    let mut rig = settled(9);
    let n = corrected(
        &mut rig,
        Command::PdThresh { pd1: 819, pd2: 2048 },
        [0, 1, 0, 0, 1, 0, 0, 0],
        |r| r.hub.thresholds() == pd(563, 2080),
        |r| r.hub.thresholds() == pd(819, 2048),
    );
    assert!(n <= READBACK_BOUND_FRAMES, "put right in {n} frames");
    assert_eq!(rig.board.transmissions().len(), 2);
    rig.run_quiet(70);
    assert_eq!(rig.board.slow_words()[11..13], [819, 2048], "819 set by command: bit 15 clear");
    assert_eq!(rig.board.transmissions().len(), 2, "and the read-back is content");
}

#[test]
fn test_lever_thresh_survives_a_tick_gap_but_not_a_restart() {
    let mut rig = settled(10);
    rig.board.send(Command::LeverThresh { threshold: 20_000, hysteresis: 1_000 });
    rig.run_quiet(200);
    let set = LeverThreshold { threshold: 20_000, hysteresis: 1_000, default: false };
    assert_eq!(rig.hub.lever(), set);
    assert_eq!(rig.board.slow_words()[24..26], [20_000, 1_000]);
    let k = rig.tick();
    rig.board.faults.gaps.push((SimBoard::tick_ns(k + 5), SimBoard::tick_ns(k + 105)));
    rig.run_quiet(400);
    assert_eq!(rig.hub.lever(), set, "kept across a gap");
    assert_eq!(rig.board.transmissions().len(), 1);
    // A new hub is back at the unit block's defaults, flagged; the board reads them and resends.
    rig.restart_hub(UnitBlock::DEFAULT);
    assert_eq!(rig.hub.lever(), LeverThreshold { threshold: 16_384, hysteresis: 1_638, default: true });
    let mut saw = false;
    for _ in 0..400 {
        rig.run_quiet(1);
        saw |= rig.board.slow_words()[24..26] == [0x8000 | 16_384, 1_638];
    }
    assert!(saw, "the board read the defaults with bit 15 set");
    assert_eq!(rig.hub.lever(), set);
    assert!((2..=3).contains(&rig.board.transmissions().len()));
    // A two-bit error that passes the check (the golden
    // `command_lever_thresh_16384_1638_two_bits_flipped_passes`: 17408 and 614) is resent until the
    // pair sent is in force. 16384 and 1638 equal the defaults' codes: bit 15 tells them apart.
    let mut rig = settled(13);
    let n = corrected(
        &mut rig,
        Command::LeverThresh { threshold: 16_384, hysteresis: 1_638 },
        [0, 1, 0, 0, 1, 0, 0, 0],
        |r| (r.hub.lever().threshold, r.hub.lever().hysteresis) == (17_408, 614),
        |r| r.hub.lever() == LeverThreshold { threshold: 16_384, hysteresis: 1_638, default: false },
    );
    assert!(n <= READBACK_BOUND_FRAMES, "put right in {n} frames");
    rig.run_quiet(70);
    assert_eq!(rig.board.slow_words()[24..26], [16_384, 1_638]);
    assert_eq!(rig.board.transmissions().len(), 2);
}

// ---------------------------------------------------------------------------------------------
// The board's own rules (§8.3, §8.8), which the session relies on

/// A frame answering tick `k` with these channel codes and this digital word.
fn frame(k: u64, counter: u8, layout: Layout, n_ch: u8, ch: i16, slow: u16, digital: u16) -> Vec<u8> {
    let mut channels = [0i16; 16];
    channels[..n_ch as usize].fill(ch);
    // Sub-slot 0 states the version, or the board reads nothing.
    let slow = if layout.has_slow() && counter == 0 && slow == 0 { 0x1300 } else { slow };
    let f = DataFrame { counter, frame_lo: (k & 3) as u8, layout, n_ch, channels, slow, digital };
    let mut out = [0u8; FRAME_MAX];
    let n = encode_frame(&f, &mut out);
    assert!(n > 0);
    out[..n].to_vec()
}

/// Hand `bytes` to the board inside tick `k`'s period, then close the period.
fn deliver(board: &mut SimBoard, k: u64, bytes: &[u8]) -> ([f64; 9], [Input; 2]) {
    board.receive(SimBoard::tick_ns(k) + 2_000, bytes);
    let end = SimBoard::tick_ns(k + 1);
    board.advance(end);
    (board.outputs(end), board.booth(end))
}

#[test]
fn test_the_board_holds_one_frame_then_writes_the_sentinel() {
    let mut b = SimBoard::new(1, Faults::none());
    let v = |code: i16| code as f64 * 5.0 / 32768.0;
    assert_eq!(deliver(&mut b, 0, &frame(0, 0, Layout::Full, 9, 1000, 0, BUTTON)), ([v(1000); 9], [Input::Released, Input::Pressed]));
    // A CRC failure: the last good frame once, then the sentinel; counted per tick with its reason.
    let mut bad = frame(1, 1, Layout::Full, 9, 2000, 0, 0);
    bad[5] ^= 0x10;
    assert_eq!(deliver(&mut b, 1, &bad), ([v(1000); 9], [Input::Released, Input::Pressed]));
    assert_eq!(deliver(&mut b, 2, &[IDLE]), ([SENTINEL_V; 9], [Input::NotMeasured; 2]));
    let c = b.counters();
    assert_eq!((c.bad_frames, c.bad_crc, c.no_frame, c.held), (2, 1, 1, 1));
    // A good frame restores; a wrong frame_lo is not an answer; n_ch 8 leaves channel 8 at −5 V.
    assert_eq!(deliver(&mut b, 3, &frame(3, 2, Layout::Full, 9, -31129, 0, 0)).0, [v(-31129); 9]);
    deliver(&mut b, 4, &frame(5, 3, Layout::Full, 9, 7, 0, 0));
    assert_eq!(b.counters().bad_frame_lo, 1);
    let (out, _) = deliver(&mut b, 5, &frame(5, 4, Layout::Full, 8, 7, 0, 0));
    assert_eq!(out[..8], [v(7); 8]);
    assert_eq!(out[8], SENTINEL_V);
    // 0x8000 is the sentinel; below −4.75 V the board clamps (the hub never sends such a code).
    assert_eq!(deliver(&mut b, 6, &frame(6, 5, Layout::Full, 9, NOT_MEASURED, 0, 0)).0, [SENTINEL_V; 9]);
    assert_eq!(deliver(&mut b, 7, &frame(7, 6, Layout::Full, 9, -32_000, 0, 0)).0, [-4.75; 9]);
    // A bad n_ch is a bad frame like a CRC failure.
    let mut nch = frame(8, 7, Layout::Full, 9, 1, 0, 0);
    nch[2] = 17;
    deliver(&mut b, 8, &nch);
    assert_eq!(b.counters().bad_nch, 1);
    // No byte for 0.5 ms: every output at the sentinel, whatever was shown.
    deliver(&mut b, 9, &frame(9, 8, Layout::Full, 9, 50, 0, 0));
    assert_eq!(b.outputs(SimBoard::tick_ns(10)), [v(50); 9]);
    b.advance(SimBoard::tick_ns(40));
    assert_eq!(b.outputs(SimBoard::tick_ns(40)), [SENTINEL_V; 9]);
    assert!(!b.link_up(SimBoard::tick_ns(40)));
}

#[test]
fn test_reserved_bits_from_a_later_hub_are_counted_not_bad() {
    let mut b = SimBoard::new(2, Faults::none());
    for k in 0..20u64 {
        // A word the hub refuses to send: reserved bits 2 and 10 set beside the button's bit,
        // written past the encoder's refusal and sealed with a fresh CRC.
        let mut bytes = frame(k, k as u8, Layout::Full, 9, 300, 0, BUTTON);
        if k % 2 == 0 {
            let at = bytes.len() - 4;
            bytes[at..at + 2].copy_from_slice(&(BUTTON | 1 << 2 | 1 << 10).to_le_bytes());
            let n = bytes.len();
            let crc = crc16(&bytes[1..n - 2]);
            bytes[n - 2..].copy_from_slice(&crc.to_le_bytes());
        }
        let (out, booth) = deliver(&mut b, k, &bytes);
        assert_eq!(booth, [Input::Released, Input::Pressed], "the defined bits as they say");
        assert_eq!(out, [300.0 * 5.0 / 32768.0; 9]);
        assert_eq!(b.counters().unknown_inputs, k / 2 + 1, "one per frame with reserved bits");
    }
    assert_eq!(b.counters().bad_frames, 0);
}

#[test]
fn test_the_board_reads_the_fallback_layouts() {
    // The 12.5 MBd fallback (§8.3): `11` frames carry the digital word, `10` frames the slow word,
    // and seq's counter advances only in the latter. Every frame carries every channel.
    let mut b = SimBoard::new(3, Faults::none());
    let mut counter = 0u8;
    for k in 0..40u64 {
        let bytes = if k % 2 == 0 {
            frame(k, counter, Layout::DigitalOnly, 9, k as i16, 0, BUTTON)
        } else {
            counter += 1;
            frame(k, counter - 1, Layout::SlowOnly, 9, k as i16, 0x1300 + counter as u16, 0)
        };
        let (out, booth) = deliver(&mut b, k, &bytes);
        if k == 0 {
            assert_eq!((out, booth), ([SENTINEL_V; 9], [Input::NotMeasured; 2]), "no version until the first `10` frame");
            continue;
        }
        assert_eq!(out, [k as f64 * 5.0 / 32768.0; 9]);
        assert_eq!(booth, [Input::Released, Input::Pressed], "tick {k}: the inputs carried across the `10` frame");
    }
    assert_eq!(b.counters().bad_frames, 0);
    assert_eq!(b.slow_words()[..20].to_vec(), (1..=20).map(|c| 0x1300 + c).collect::<Vec<u16>>());
    // A `11` frame, then only `10` frames: the inputs are read as current for one period after the
    // frame that carried them, then not measured.
    assert_eq!(deliver(&mut b, 40, &frame(40, 20, Layout::DigitalOnly, 9, 1, 0, 0)).1, [Input::Released; 2]);
    assert_eq!(deliver(&mut b, 41, &frame(41, 20, Layout::SlowOnly, 9, 1, 0, 0)).1, [Input::Released; 2]);
    assert_eq!(deliver(&mut b, 42, &frame(42, 21, Layout::SlowOnly, 9, 1, 0, 0)).1, [Input::NotMeasured; 2]);
}

// ---------------------------------------------------------------------------------------------
// The whole session

#[test]
fn test_whole_session_never_a_plausible_wrong_value() {
    let gap = |k: u64, ticks: u64| (SimBoard::tick_ns(k), SimBoard::tick_ns(k + ticks));
    let mut cfg = SessionCfg::new(2026_12_19, 1_000_000);
    cfg.faults = Faults {
        drop_tick: 1e-3,
        double_tick: 1e-3,
        flip_tick_bit: 1e-3,
        flip_frame_bit: 1e-3,
        // Two ticks lost (a break), four lost (a break short of Down), and 2 ms (Down).
        gaps: vec![gap(250_000, 2), gap(500_000, 4), gap(750_000, 100)],
    };
    cfg.pd_commands = 1_000;
    cfg.lever_commands = 100;
    cfg.sensor_absences = true;
    cfg.mic_bursts = true;
    cfg.booth_script = true;
    let r = run_session(&cfg);
    println!("{r:#?}"); // shown when the test fails: what the session exercised
    assert!(r.violations.is_empty(), "{} violations, the first: {:#?}", r.violation_count, r.violations);
    // Every frame compared; the hub framed nearly all; the board held and wrote the sentinel.
    assert_eq!(r.compared, 1_000_000);
    assert!(r.hub_frames > 990_000, "{}", r.hub_frames);
    assert!(r.fresh > 990_000 && r.held > 1_000 && r.sentinel > 100, "{} {} {}", r.fresh, r.held, r.sentinel);
    // The faults came: bad frames by CRC and by no frame; lost ticks; a Down.
    let b = r.board;
    assert!(b.bad_crc > 100 && b.no_frame > 1_000 && b.ticks_lost > 900, "{b:?}");
    assert!(r.down_periods > 50);
    assert_eq!(r.watch_trips, 0, "Watch never acted while core 0 framed");
    // Commands: 1000 PD_THRESH and 100 LEVER_THRESH sent, some resent, each applied once or not.
    assert!(r.pd_transmissions >= 1_000 && r.lever_transmissions >= 100);
    assert!(b.resends > 0);
    assert!(r.applied_as_sent >= 1_100, "{}", r.applied_as_sent);
    // The channels: clipped bursts, every kind of absence.
    assert!(r.clip_frames > 10);
    assert!(r.nm_frames[0] > 5_000 && r.nm_frames[1] > 2_000 && r.nm_frames[7] > 10_000 && r.nm_frames[2] > 100);
    assert!(r.lever_nm_by_reason.iter().all(|&n| n > 100), "{:?}", r.lever_nm_by_reason);
    // The booth inputs reached the board pressed, released and not measured.
    for j in 0..2 {
        assert!(r.booth_pressed[j] > 10_000 && r.booth_released[j] > 10_000 && r.booth_nm[j] > 1_000);
    }
}
