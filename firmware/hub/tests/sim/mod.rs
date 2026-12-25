//! The simulated chip of `cores.rs`, its board and the parts on its I²C bus.

use std::cell::{Cell, RefCell};
use std::ops::Range;
use std::rc::Rc;
use std::sync::atomic::{AtomicU32, Ordering};

use xmultitap_core::hub::Hub;
use xmultitap_core::unit::UnitBlock;
use xmultitap_fw::bus::Lines;
use xmultitap_fw::busy::Busy;
use xmultitap_fw::core0::{self, Core0};
use xmultitap_fw::core1::{self, Core1, HouseCodes};
use xmultitap_fw::house::opt4001;
use xmultitap_fw::mailbox::Cross;
use xmultitap_fw::{ADC_N, FW, TICK_N, pins};
use xmultitap_link::command::{Command, encode_command};
use xmultitap_link::frame::{DataFrame, decode_frame};
use xmultitap_pio::FRAMING_ERROR;

pub const FRAME_NS: u64 = 20_000;
/// From a tick's start edge to its word in the ring.
const TICK_LANDS: u64 = 400;
/// From a conversion's start to each of its record's words in the ring.
const WORD_LANDS: [u64; 5] = [70, 950, 1_800, 2_650, 3_500];

/// Every GPIO's level with the booth so; every other pin high.
pub fn gpio(button: bool, present: [bool; 2], lever_ok: bool, button_ok: bool) -> u32 {
    let mut g = u32::MAX;
    for (pin, low) in [
        (pins::BUTTON_N, !button), // a press opens the contact: high
        (pins::LEVER_PRESENT_N, present[0]),
        (pins::BUTTON_PRESENT_N, present[1]),
        (pins::BOOTH_FAULT_N, !lever_ok),
        (pins::BUTTON_FAULT_N, !button_ok),
    ] {
        g &= !((low as u32) << pin);
    }
    g
}

/// What the board and the booth do: `n` ticks from tick 0 at one frame period.
pub struct World {
    n: u64,
    chunks: Vec<u8>,
    /// Ticks whose stop bit is dark.
    pub bad_stop: Range<u64>,
    /// And in this range all but one in so many.
    pub bad_stop_every: Option<(Range<u64>, u64)>,
    /// Ticks whose count neither is the one predicted nor follows the last received.
    pub out_of_step: Range<u64>,
    pub adc_stops_at: Option<u64>,
    pub gpio: Box<dyn Fn(u64) -> u32>,
}

impl World {
    pub fn new(n: u64) -> Self {
        World {
            n,
            chunks: vec![0; n as usize],
            bad_stop: 0..0,
            bad_stop_every: None,
            out_of_step: 0..0,
            adc_stops_at: None,
            gpio: Box::new(|_| gpio(false, [true; 2], true, true)),
        }
    }

    pub const fn tick_ns(k: u64) -> u64 {
        (k + 1) * FRAME_NS
    }

    pub fn send(&mut self, at: usize, c: Command) {
        let mut b = [0; 8];
        let n = encode_command(c, &mut b);
        self.chunks[at..at + n].copy_from_slice(&b[..n]);
    }

    pub fn word(&self, k: u64) -> u32 {
        let dark = self.bad_stop.contains(&k) || self.bad_stop_every.as_ref().is_some_and(|(r, n)| r.contains(&k) && k % n != 0);
        let off = if self.out_of_step.contains(&k) { 1 + k % 2 } else { 0 };
        ((k + off) as u32 & 3) << 6 | self.chunks[k as usize] as u32 | if dark { FRAMING_ERROR } else { 0 }
    }

    /// Joystick X's code at tick k: another at every tick.
    pub fn joystick(&self, k: u64) -> i16 {
        (k % 30_000) as i16
    }

    fn ticks_landed(&self, t: u64) -> u64 {
        (t.saturating_sub(TICK_LANDS) / FRAME_NS).min(self.n)
    }

    /// The ADC ring's word i: when it lands and what it is; `None` when it never comes.
    fn adc_word(&self, i: u64) -> Option<(u64, u32)> {
        let (c, w) = (i / 5, (i % 5) as usize);
        let k = c / 3;
        if k >= self.adc_stops_at.unwrap_or(u64::MAX).min(self.n) {
            return None;
        }
        let start = Self::tick_ns(k) + c % 3 * FRAME_NS / 3;
        let word = if w == 0 {
            (self.gpio)(start) >> pins::ADC_DOUTA & 0x7FFF
        } else {
            // Conversion c − 1's inputs: 0 V, but joystick X (input 4), 1 past its tick's code for a
            // conversion that is not the tick's own.
            let own = c.wrapping_sub(1);
            let v = |input: usize| if input == 4 && c > 0 { self.joystick(own / 3) + (own % 3 != 0) as i16 } else { 0 };
            let (a, b) = (v(w) as u16 as u32, v(w + 4) as u16 as u32);
            (0..16).fold(0, |x, i| x | (a >> (15 - i) & 1) << (2 * i) | (b >> (15 - i) & 1) << (2 * i + 1))
        };
        Some((start + WORD_LANDS[w], word))
    }
}

/// A frame as it was given to the frame channel.
#[derive(Clone, Copy, Debug)]
pub struct Sent {
    pub t: u64,
    /// The tick before it.
    pub tick: u64,
    /// Its buffer's address.
    pub at: usize,
    pub data: DataFrame,
}

pub struct Chip0 {
    world: Rc<World>,
    t: Cell<u64>,
    adc: Box<[AtomicU32; ADC_N]>,
    adc_written: Cell<u64>,
    sent: Vec<Sent>,
    busy_until: u64,
    pub channel_jams_at: u64,
    pub bytes: Vec<u8>,
    clock: Rc<Cell<u64>>,
}

impl core0::Chip for Chip0 {
    fn now_ns(&self) -> u64 {
        self.t.set(self.t.get() + 100);
        self.clock.set(self.t.get());
        self.t.get()
    }
    fn tick_pos(&self) -> usize {
        self.world.ticks_landed(self.t.get()) as usize % TICK_N
    }
    fn tick_word(&self, at: usize) -> u32 {
        let last = self.world.ticks_landed(self.t.get()) - 1;
        self.world.word(last - (last as usize).wrapping_sub(at) as u64 % TICK_N as u64)
    }
    fn adc_pos(&self) -> usize {
        while let Some((lands, w)) = self.world.adc_word(self.adc_written.get()) {
            if lands > self.t.get() {
                break;
            }
            self.adc[self.adc_written.get() as usize % ADC_N].store(w, Ordering::Relaxed);
            self.adc_written.set(self.adc_written.get() + 1);
        }
        self.adc_written.get() as usize % ADC_N
    }
    fn adc_ring(&self) -> &[AtomicU32; ADC_N] {
        &self.adc
    }
    fn gpio(&self) -> u32 {
        (self.world.gpio)(self.t.get())
    }
    fn send_byte(&mut self, b: u8) {
        self.bytes.push(b);
    }
    fn frame_busy(&self) -> bool {
        self.t.get() < self.busy_until || self.t.get() > self.channel_jams_at
    }
    fn start_frame(&mut self, frame: &[u8]) {
        assert!(!self.frame_busy());
        let t = self.t.get();
        self.busy_until = t + 10_800;
        let data = decode_frame(frame).expect("every frame sent is whole");
        self.sent.push(Sent { t, tick: t / FRAME_NS - 1, at: frame.as_ptr() as usize, data });
    }
}

/// One part's end of the bus, bit by bit.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
struct Port {
    phase: Phase,
    shift: u8,
    bits: u8,
    pulls: bool,
}

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
enum Phase {
    #[default]
    Idle,
    Address,
    Taking,
    Sending,
}

trait Part {
    fn address(&self) -> u8;
    fn addressed(&mut self, _read: bool) -> bool;
    fn take(&mut self, b: u8, t: u64) -> bool;
    fn give(&mut self, t: u64) -> u8;
}

impl Port {
    fn edge(&mut self, was: (bool, bool), is: (bool, bool), t: u64, part: &mut dyn Part) {
        let ((sda0, scl0), (sda, scl)) = (was, is);
        if scl0 && scl && sda0 != sda {
            *self = Port { phase: if sda { Phase::Idle } else { Phase::Address }, ..Port::default() };
            return;
        }
        if self.phase == Phase::Idle || scl0 == scl {
            return;
        }
        if scl {
            if self.phase != Phase::Sending {
                if self.bits < 8 {
                    self.shift = self.shift << 1 | sda as u8;
                }
            } else if self.bits == 8 && sda {
                self.phase = Phase::Idle; // the master's refusal ends it
            }
            self.bits += 1;
            return;
        }
        // SCL fell.
        match self.phase {
            Phase::Sending => {
                if self.bits == 9 {
                    self.bits = 0;
                    self.shift = part.give(t);
                }
                self.pulls = self.bits < 8 && self.shift >> (7 - self.bits) & 1 == 0;
            }
            _ if self.bits == 8 => {
                self.pulls = match self.phase {
                    Phase::Address => self.shift >> 1 == part.address() && part.addressed(self.shift & 1 == 1),
                    _ => part.take(self.shift, t),
                };
                if !self.pulls {
                    self.phase = Phase::Idle;
                }
            }
            _ if self.bits == 9 => {
                self.pulls = false;
                self.bits = 0;
                if self.phase == Phase::Address && self.shift & 1 == 1 {
                    self.phase = Phase::Sending;
                    self.shift = part.give(t);
                    self.pulls = self.shift >> 7 == 0;
                } else {
                    self.phase = Phase::Taking;
                }
                if self.phase == Phase::Taking {
                    self.shift = 0;
                }
            }
            _ => {}
        }
    }
}

/// The MCP4728: Multi-Write of the input registers, and its read (DS22187E, Figures 5-8 and 5-15).
#[derive(Default)]
pub struct Dac {
    pub absent: bool,
    /// Its address is not acknowledged for a read.
    pub unreadable: bool,
    /// Bits of channel A's and B's codes that never set.
    pub dead_bits: [u16; 2],
    /// Times its address was seen, answered or not.
    pub addressed: u32,
    regs: [[u8; 2]; 4],
    /// (time, channel, code) of every register written.
    pub set_at: Vec<(u64, usize, u16)>,
    got: Vec<u8>,
    given: usize,
}

impl Dac {
    /// Its supply gone and back: code 0 on both, as its EEPROM ships (DS22187E Table 4-2).
    pub fn power_cycle(&mut self) {
        self.regs = [[0x80, 0]; 4];
    }
}

impl Part for Dac {
    fn address(&self) -> u8 {
        0x60
    }
    fn addressed(&mut self, read: bool) -> bool {
        self.got.clear();
        self.given = 0;
        self.addressed += !read as u32;
        !self.absent && !(read && self.unreadable)
    }
    fn take(&mut self, b: u8, t: u64) -> bool {
        self.got.push(b);
        if self.got.len() == 3 {
            let g = core::mem::take(&mut self.got);
            assert_eq!(g[0] & 0b1111_1001, 0b0100_0000, "a Multi-Write with UDAC 0");
            let ch = (g[0] >> 1 & 3) as usize;
            let dead = self.dead_bits.get(ch).copied().unwrap_or(0);
            let code = (u16::from_be_bytes([g[1] & 0xF, g[2]])) & !dead;
            self.regs[ch] = [g[1] & 0xF0 | (code >> 8) as u8, code as u8];
            self.set_at.push((t, ch, code));
        }
        true
    }
    fn give(&mut self, _t: u64) -> u8 {
        let (ch, eeprom, at) = (self.given / 6 % 4, self.given / 3 % 2 == 1, self.given % 3);
        self.given += 1;
        match at {
            0 => 0xC0 | (ch as u8) << 4 | (eeprom as u8) << 3,
            _ if eeprom => [0x80, 0x00][at - 1],
            _ => self.regs[ch][at - 1],
        }
    }
}

/// The OPT4001: its configuration and its result (SBOS993A §8.6.1).
pub struct Light {
    pub absent: bool,
    /// Exponent and mantissa of the light on it.
    pub lit: (u8, u32),
    /// From its configuration to the end of its first conversion.
    pub first_after: u64,
    /// When it was set to convert.
    since: Option<u64>,
    pointer: u8,
    got: Vec<u8>,
    given: usize,
    result: [u8; 4],
    /// When each reading of its result began.
    pub read_at: Vec<u64>,
}

impl Light {
    fn new() -> Self {
        Light {
            absent: false,
            lit: (3, 0x8_1234),
            first_after: 6_500_000,
            since: None,
            pointer: 0,
            got: vec![],
            given: 0,
            result: [0; 4],
            read_at: vec![],
        }
    }

    /// Its supply gone and back: its registers at their reset values, asleep.
    pub fn power_cycle(&mut self) {
        self.since = None;
    }
}

impl Part for Light {
    fn address(&self) -> u8 {
        0x44
    }
    fn addressed(&mut self, _read: bool) -> bool {
        self.got.clear();
        self.given = 0;
        !self.absent
    }
    fn take(&mut self, b: u8, t: u64) -> bool {
        self.got.push(b);
        self.pointer = self.got[0];
        if self.got.len() == 3 && self.pointer == 0x0A {
            let config = u16::from_be_bytes([self.got[1], self.got[2]]);
            // Continuous conversions, 6.5 ms. Written again to one that converts, it goes on.
            self.since = (config >> 4 & 0b11 == 3 && config >> 6 & 0xF == 4).then(|| self.since.unwrap_or(t));
        }
        true
    }
    fn give(&mut self, t: u64) -> u8 {
        assert_eq!(self.pointer, 0);
        if self.given == 0 {
            self.read_at.push(t);
            let done = self.since.and_then(|s| (t - s).checked_sub(self.first_after)).map(|x| x / 6_500_000 + 1);
            self.result = done.map_or([0; 4], |n| {
                let ((e, m), c) = (self.lit, (n & 0xF) as u8);
                let r0 = (e as u16) << 12 | (m >> 8) as u16;
                let r1 = (m as u16 & 0xFF) << 8 | (c as u16) << 4 | opt4001::crc(e, m, c) as u16;
                let ([a, b], [c, d]) = (r0.to_be_bytes(), r1.to_be_bytes());
                [a, b, c, d]
            });
        }
        self.given += 1;
        self.result[self.given - 1]
    }
}

/// A TLA2024 (SBAS846): its configuration and result registers, single conversions and continuous ones.
pub struct Converter {
    addr: u8,
    pub absent: bool,
    /// The code at each input.
    pub inputs: [i16; 4],
    /// One conversion: 128 a second, within 10 % (SBAS846 p. 5).
    pub conversion_ns: u64,
    /// It lets go of SDA while it is read: every byte is ones.
    pub mute: bool,
    /// After its address it holds SDA low so long.
    pub jams_ns: u64,
    jammed_until: u64,
    config: u16,
    result: u16,
    /// A single conversion under way: when it ends.
    single: Option<u64>,
    /// Converting continuously since.
    since: Option<u64>,
    pointer: u8,
    got: Vec<u8>,
    given: usize,
    sent: u16,
    /// Results read while the conversion asked for was still under way.
    pub too_early: u32,
    /// When it was addressed, answered or not.
    pub addressed_at: Vec<u64>,
    t: u64,
}

impl Converter {
    fn new(addr: u8, inputs: [i16; 4]) -> Self {
        Converter {
            addr,
            absent: false,
            inputs,
            conversion_ns: 7_812_500 * 10 / 9,
            mute: false,
            jams_ns: 0,
            jammed_until: 0,
            config: 0x8583,
            result: 0,
            single: None,
            since: None,
            pointer: 0,
            got: vec![],
            given: 0,
            sent: 0,
            too_early: 0,
            addressed_at: vec![],
            t: 0,
        }
    }

    /// Its supply gone and back: every register at its reset value, asleep (SBAS846 §8.4.1).
    pub fn power_cycle(&mut self) {
        (self.config, self.result, self.single, self.since) = (0x8583, 0, None, None);
    }

    fn converted(&mut self) {
        let mux = (self.config >> 12 & 0b111) as usize;
        // Against ground from 100 on; the pairs below are not used by the hub.
        self.result = if mux >= 4 { (self.inputs[mux - 4] << 4) as u16 } else { 0x7FF0 };
    }

    fn update(&mut self, t: u64) {
        if self.single.is_some_and(|end| t >= end) {
            self.single = None;
            self.converted();
        }
        if self.since.is_some_and(|s| t >= s + self.conversion_ns) {
            self.converted();
        }
    }
}

impl Part for Converter {
    fn address(&self) -> u8 {
        self.addr
    }
    fn addressed(&mut self, _read: bool) -> bool {
        self.got.clear();
        self.given = 0;
        self.addressed_at.push(self.t);
        if !self.absent && self.jams_ns > 0 {
            self.jammed_until = self.t + self.jams_ns;
        }
        !self.absent
    }
    fn take(&mut self, b: u8, t: u64) -> bool {
        self.update(t);
        self.got.push(b);
        self.pointer = self.got[0];
        assert!(self.pointer <= 1, "it has two registers");
        if self.got.len() == 3 {
            assert_eq!((self.pointer, self.got[2] & 0x1F), (1, 0x03), "the reserved bits: always write 03h");
            self.config = u16::from_be_bytes([self.got[1], self.got[2]]);
            assert_eq!(self.config >> 9 & 0b111, 0b001, "the 4.096 V range");
            let (start, single) = (self.config >> 15 == 1, self.config >> 8 & 1 == 1);
            self.since = (!single).then_some(t);
            self.single = (single && start).then_some(t + self.conversion_ns);
        }
        true
    }
    fn give(&mut self, t: u64) -> u8 {
        self.update(t);
        if self.given == 0 {
            self.too_early += (self.pointer == 0 && self.single.is_some()) as u32;
            // The OS bit reads 1 when it is not converting, and 0 in continuous mode.
            let os = (self.single.is_none() && self.since.is_none()) as u16;
            self.sent = if self.pointer == 0 { self.result } else { self.config & 0x7FFF | os << 15 };
        }
        self.given += 1;
        if self.mute { 0xFF } else { self.sent.to_be_bytes()[self.given - 1] }
    }
}

pub struct Parts {
    pub dac: Dac,
    pub light: Light,
    /// 0x48, the door's; 0x49, the air's and the spare switch's.
    pub door: Converter,
    pub air: Converter,
    ports: [Port; 4],
}

pub struct Chip1 {
    world: Rc<World>,
    t: Cell<u64>,
    /// Released by the master.
    master: (bool, bool),
    level: (bool, bool),
    /// SDA, SCL shorted low.
    pub held: (bool, bool),
    /// SCL is held low from this time on, too.
    pub scl_held_from: u64,
    /// Changes of either line.
    pub edges: u64,
    /// Stops seen on the bus.
    pub stops: u32,
    pub parts: Parts,
    pub ambient_fault: bool,
    pub idles: Vec<u64>,
    fed: Rc<RefCell<Vec<u64>>>,
}

impl Chip1 {
    /// The sensor in the middle of sending a byte of zeros, `left` bits of it (1 to 8) on the line or to
    /// come, and both lines released by a hub that has just restarted: SDA stays low.
    pub fn leave_light_sending(&mut self, left: u8) {
        self.parts.ports[1] = Port { phase: Phase::Sending, shift: 0, bits: 9 - left, pulls: true };
        self.level = (false, true);
    }

    fn settle(&mut self) {
        loop {
            let t = self.t.get();
            let jammed = t < self.parts.door.jammed_until.max(self.parts.air.jammed_until);
            let pulled = jammed || self.parts.ports.iter().any(|p| p.pulls);
            let now = (self.master.0 && !self.held.0 && !pulled, self.master.1 && !self.held.1 && self.t.get() < self.scl_held_from);
            if now == self.level {
                return;
            }
            let was = core::mem::replace(&mut self.level, now);
            self.stops += (was == (false, true) && now == (true, true)) as u32;
            self.edges += 1;
            let Parts { dac, light, door, air, ports: [a, b, c, d] } = &mut self.parts;
            (door.t, air.t) = (t, t);
            a.edge(was, now, t, dac);
            b.edge(was, now, t, light);
            c.edge(was, now, t, door);
            d.edge(was, now, t, air);
        }
    }
}

impl Lines for Chip1 {
    fn sda(&mut self, released: bool) {
        self.settle();
        self.master.0 = released;
        self.settle();
    }
    fn scl(&mut self, released: bool) {
        self.master.1 = released;
        self.settle();
    }
    fn sda_high(&mut self) -> bool {
        self.settle();
        self.level.0
    }
    fn scl_high(&mut self) -> bool {
        self.settle();
        self.level.1
    }
    fn wait_ns(&mut self, ns: u32) {
        self.t.set(self.t.get() + ns as u64);
    }
    fn now_ns(&self) -> u64 {
        self.t.set(self.t.get() + 100);
        self.t.get()
    }
}

impl core1::Chip for Chip1 {
    fn tick_pos(&self) -> usize {
        self.t.set(self.t.get() + 1_000);
        self.world.ticks_landed(self.t.get()) as usize % TICK_N
    }
    fn feed_watchdog(&mut self) {
        self.fed.borrow_mut().push(self.t.get());
    }
    fn send_idle(&mut self) {
        self.idles.push(self.t.get());
    }
    fn ambient_supply_fault(&mut self) -> bool {
        self.ambient_fault
    }
    fn house(&mut self) -> HouseCodes {
        self.t.set(self.t.get() + 12_000);
        // 7.4 V in bay A, none in B; both mics drawing 4.8 mA.
        HouseCodes { bays: [Some(2577), Some(0)], mics: [Some(596); 2], temp: Some(870), usb: false }
    }
}

type Edges = Rc<RefCell<Vec<(u64, bool)>>>;

/// Both cores on their chip.
pub struct Sim {
    pub world: Rc<World>,
    cross: Cross,
    core0: Core0<Box<dyn FnMut(bool)>>,
    core1: Option<Core1>,
    pub chip0: Chip0,
    pub chip1: Chip1,
    pub core0_runs: bool,
    pub busy: Edges,
    pub fed: Rc<RefCell<Vec<u64>>>,
    pub longest_pass: u64,
}

impl Sim {
    pub fn new(world: World) -> Self {
        Self::with_adc(world, true)
    }

    pub fn with_adc(world: World, adc_ok: bool) -> Self {
        let world = Rc::new(world);
        let busy: Edges = Rc::default();
        let clock = Rc::new(Cell::new(0));
        let fed: Rc<RefCell<Vec<u64>>> = Rc::default();
        let (edges, at) = (busy.clone(), clock.clone());
        let level: Box<dyn FnMut(bool)> = Box::new(move |high| edges.borrow_mut().push((at.get(), high)));
        Sim {
            cross: Cross::new(),
            core0: Core0::new(Hub::new(UnitBlock::DEFAULT, FW), adc_ok, Busy::new(level)),
            core1: None,
            chip0: Chip0 {
                world: world.clone(),
                t: Cell::new(0),
                adc: Box::new([const { AtomicU32::new(0) }; ADC_N]),
                adc_written: Cell::new(0),
                sent: vec![],
                busy_until: 0,
                channel_jams_at: u64::MAX,
                bytes: vec![],
                clock,
            },
            chip1: Chip1 {
                world: world.clone(),
                t: Cell::new(0),
                master: (true, true),
                level: (true, true),
                held: (false, false),
                scl_held_from: u64::MAX,
                edges: 0,
                stops: 0,
                parts: Parts {
                    dac: Dac::default(),
                    light: Light::new(),
                    // The door closed; the spare switch open; 22.1 degC, 44.8 %RH at a supply of 3.24 V.
                    door: Converter::new(0x48, [528, 0, 0, 0]),
                    air: Converter::new(0x49, [659, 743, 1620, 1200]),
                    ports: [Port::default(); 4],
                },
                ambient_fault: false,
                idles: vec![],
                fed: fed.clone(),
            },
            core0_runs: true,
            busy,
            fed,
            longest_pass: 0,
            world,
        }
    }

    /// Both cores enter their loops at `t`, the ticks having begun long before.
    pub fn start_both_at(&mut self, t: u64) {
        self.chip0.t.set(t);
        self.chip1.t.set(t);
    }

    pub fn run(&mut self, until: u64) {
        loop {
            let (t0, t1) = (self.chip0.t.get(), self.chip1.t.get());
            if t0.min(t1) >= until {
                return;
            }
            if t0 <= t1 {
                if self.core0_runs {
                    self.core0.pass(&mut self.chip0, &self.cross);
                }
                self.chip0.t.set(self.chip0.t.get() + 50);
            } else {
                let core1 = self.core1.get_or_insert_with(|| Core1::new(&self.chip1, &self.cross));
                core1.pass(&mut self.chip1, &self.cross);
                self.longest_pass = self.longest_pass.max(self.chip1.t.get() - t1);
            }
        }
    }

    pub fn frames(&self) -> Vec<Sent> {
        self.chip0.sent.clone()
    }

    /// Sub-slot `sub` as last sent by `until`.
    pub fn last_slow(&self, sub: u8, until: u64) -> u16 {
        self.chip0.sent.iter().rev().find(|f| f.t <= until && f.data.counter == sub).expect("it was sent").data.slow
    }

    /// The codes channels A and B of the DAC hold.
    pub fn dac_codes(&self) -> [u16; 2] {
        [0, 1].map(|ch| {
            let [hi, lo] = self.chip1.parts.dac.regs[ch];
            assert_eq!(hi >> 4, 0b1000, "the internal reference, on, gain 1");
            u16::from_be_bytes([hi & 0xF, lo])
        })
    }

    /// The watchdog was fed throughout, never 2 ms apart (its period is 50 ms), and no idle byte sent
    /// in core 0's place.
    pub fn never_near_a_restart(&self) {
        let fed = self.fed.borrow();
        let end = self.chip1.t.get();
        let gap = fed.windows(2).map(|w| w[1] - w[0]).max().unwrap_or(u64::MAX).max(end - fed.last().unwrap());
        assert!(gap < 2_000_000, "the watchdog went {gap} ns unfed");
        assert!(self.chip1.idles.is_empty());
    }
}
