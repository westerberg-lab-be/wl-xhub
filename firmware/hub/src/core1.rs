//! Core 1's loop, one pass at a time: the guard on core 0, the threshold DAC, the ambient sensor,
//! the booth's air, door and spare switch, and the housekeeping. `main.rs` gives it the chip ([`Chip`]) and calls [`Core1::pass`] for ever;
//! `tests/cores.rs` runs it against a simulated chip and simulated parts on the bus.
//!
//! A pass makes at most one transfer on the bus, so it is short whatever the bus does: core 1 looks at
//! the tick ring again before it can wrap, and the watchdog is fed. The ambient board's converters come last, and only
//! where their transfer must end before the ambient sensor's next turn, whose timing they never move. A bus
//! that stays stuck costs channel 7 and the booth's slow words, and a threshold not yet set stays reported as not in force; nothing else waits on it.
//!
//! SLOW_BUS quiets the bus for the noise test (§8.5, §13): the ambient sensor alone, or no transfer at all,
//! the DAC's checks included; a threshold set meanwhile waits. It ends by itself.

use xmultitap_core::ambient::{DEFAULT_CONVERSION_FIELD, conversion_time_ns};
use xmultitap_core::battery::{Battery, PROVISIONAL};
use xmultitap_core::link_state::{FRAME_NS, Watch, WatchAction};
use xmultitap_link::slow::bus::{NORMAL, STOPPED};

use crate::TICK_N;
use crate::bus::{self, Bus, Lines};
use crate::climate::{Booth, Quiet};
use crate::dac::ThresholdDac;
use crate::house;
use crate::light::Light;
use crate::mailbox::{Cross, Shared};
use crate::ring::Count;

/// How often core 1 reads the chip's ADC and publishes.
pub const HOUSE_PERIOD_NS: u64 = 1_000_000;

/// The rest of a pass, allowed for: the chip's ADC readings and the guard (a bound assumed, not measured).
const REST_OF_PASS_NS: u64 = 200_000;
const _: () = assert!(
    bus::LIMIT_NS + REST_OF_PASS_NS < (TICK_N as u64 - 1) * FRAME_NS,
    "the tick ring must not wrap within a pass"
);

/// A converter's turn begins at least this long before the ambient sensor's next: the longest a transfer may
/// take, and the rest of a pass.
const BEFORE_LIGHT_NS: u64 = bus::LIMIT_NS + REST_OF_PASS_NS;

/// The chip's own ADC readings, 12-bit codes, and USB power.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct HouseCodes {
    pub bays: [Option<u16>; 2],
    pub mics: [Option<u16>; 2],
    pub temp: Option<u16>,
    pub usb: bool,
}

/// The chip as core 1 uses it.
pub trait Chip: Lines {
    /// Where the tick ring's DMA channel writes next (a word index).
    fn tick_pos(&self) -> usize;
    fn feed_watchdog(&mut self);
    /// The idle byte to `link_tx`, for a core 0 that has stopped.
    fn send_idle(&mut self);
    /// The ambient cable's supply switch reports a fault.
    fn ambient_supply_fault(&mut self) -> bool;
    fn house(&mut self) -> HouseCodes;
}

/// Core 1's state between passes.
pub struct Core1 {
    watch: Watch,
    ticks: Count<TICK_N>,
    answered: u32,
    battery: Battery,
    shared: Shared,
    bus: Bus,
    dac: ThresholdDac,
    light: Light,
    booth: Booth,
    quiet: Quiet,
    next_house: u64,
    next_light: u64,
}

impl Core1 {
    /// The watch begins now: ticks already in the ring are not its, however long the start-up took.
    pub fn new(chip: &impl Chip, cross: &Cross) -> Self {
        Core1 {
            watch: Watch::new(),
            ticks: Count::from(chip.tick_pos()),
            answered: cross.ticks_answered(),
            battery: Battery::new(&PROVISIONAL),
            shared: Shared::NOTHING,
            bus: Bus::new(),
            dac: ThresholdDac::new(),
            light: Light::new(),
            booth: Booth::new(),
            quiet: Quiet::new(),
            next_house: 0,
            next_light: 0,
        }
    }

    /// One pass.
    pub fn pass(&mut self, chip: &mut impl Chip, cross: &Cross) {
        let now = chip.now_ns();
        // The guard on core 0: every tick word the DMA has written, every tick core 0 answered.
        for _ in self.ticks.total()..self.ticks.update(chip.tick_pos()) {
            self.watch.on_tick_seen(now);
        }
        let answered = cross.ticks_answered();
        if answered != self.answered {
            self.answered = answered;
            self.watch.on_tick_answered(now);
        }
        match self.watch.poll(now) {
            WatchAction::None => chip.feed_watchdog(),
            WatchAction::SendIdle => chip.send_idle(),
            WatchAction::StopFeedingWatchdog => {}
        }
        if self.watch.stalled() {
            return; // the watchdog resets the hub
        }

        let quiet = self.quiet.at(now, cross.slow_bus());
        if quiet.0 != NORMAL {
            self.booth.quieted();
        }

        // One transfer at most: the thresholds first, then the ambient sensor once a conversion period, then
        // the converters in the time between its turns.
        if quiet.0 == STOPPED {
            // None.
        } else if quiet.0 == NORMAL && self.dac.turn(now, cross.thresholds(), &mut self.bus, chip) {
            if self.shared.pd_in_force != self.dac.in_force() {
                self.shared.pd_in_force = self.dac.in_force();
                cross.shared.write(self.shared.to_words());
            }
        } else if now >= self.next_light {
            self.next_light = now + conversion_time_ns(DEFAULT_CONVERSION_FIELD).unwrap_or(u64::MAX / 2);
            let fault = chip.ambient_supply_fault();
            if let Some(r) = self.light.turn(fault, &mut self.bus, chip) {
                self.shared.ambient = r;
                self.shared.ambient_count = self.shared.ambient_count.wrapping_add(1);
                cross.shared.write(self.shared.to_words());
            }
        } else if quiet.0 == NORMAL && now + BEFORE_LIGHT_NS <= self.next_light {
            let fault = chip.ambient_supply_fault();
            self.booth.turn(now, fault, &mut self.bus, chip);
        }

        // The chip's ADC and USB power, every millisecond.
        if now >= self.next_house {
            self.next_house = now + HOUSE_PERIOD_NS;
            let h = chip.house();
            let bay_mv = h.bays.map(|c| c.map(house::bay_mv));
            self.shared.phantom_100ua = h.mics.map(|c| c.map_or(0, house::phantom_100ua));
            if let Some(code) = h.temp {
                self.shared.temp_decic = house::temp_decic(code);
            }
            self.shared.usb = h.usb;
            let supplying = house::supplying(bay_mv.map(|v| v.unwrap_or(0)));
            self.shared.battery = self.battery.update(bay_mv, supplying, h.usb);
            self.shared.climate = self.booth.read(now, quiet);
            cross.shared.write(self.shared.to_words());
        }
    }
}
