//! The hub's firmware for the RP2354A on its board (design §7): the glue between the chip and the
//! library (`xhub_fw`, `xhub_core`). Built with
//! `cargo build --release -p xhub-fw --target thumbv8m.main-none-eabihf`; on the host this file is
//! an empty program. It has been built, never run: no hub board exists yet.
//!
//! Pins are the pin map's (`hardware/hub/pinmap.toml`, through `build.rs`: `hub_gpio!` and
//! `xhub_fw::pins`); a net missing there fails the build.
//!
//! **PIO0:** SM0 `tick_rx` (TICK_RX in, CONVST side-set), SM1 `sample_timer` (CONVST): R
//! conversions a tick. **PIO1:** SM0 `adc` (ADC_DOUTA .. in, ADC_CS and ADC_SCLK side-set), SM1
//! `link_tx` (LINK_TX). The four programs are 41 words, more than one block's 32; they split so
//! that `tick_rx` and `sample_timer`, which share IRQ 0, share a block.
//!
//! **DMA:** channel 0 copies `adc`'s RX FIFO round `ADC_RING` and channel 1 `tick_rx`'s round
//! `TICK_RING`, both for ever (TRANS_COUNT mode ENDLESS and a write-address ring; RP2350 data
//! sheet §12.6, p. 1012); channel 2 copies each frame, once, into `link_tx`'s TX FIFO ("queued by
//! firmware each frame", Call 12).
//!
//! **Core 0** waits for the ADC's supply, resets the ADS8588S and checks it, with retries
//! (`xhub_fw::selfcheck::start`, reason 5), reads the unit
//! block (Call 9), starts the machines, then for each tick word: locates its conversion
//! (`front::Assoc`), waits for its records (reason 4 past `RECORD_WAIT_NS`), builds the samples
//! (`front::Front`) and the frame (`Hub::on_tick`, commands included, Call 19), and queues it. EXP_SCLK
//! is high while it does, the wait for the records left out (`busy::Busy`: the frame budget's pin).
//! Between ticks it runs `Hub::on_timer` (idle bytes while not `Up`), since `Hub` is core 0's.
//!
//! **Core 1** reads the bays, the phantom currents and the temperature on the chip's ADC and USB
//! power, reads the OPT4001 and writes the MCP4728's thresholds over I²C, and hands core 0 a
//! `Shared` through the mailbox. It guards core 0 with `Watch` (preflight F5b): it sees every tick
//! word in the DMA's count and every frame core 0 queues, feeds the watchdog only while `Watch`
//! says core 0 frames, and writes the idle byte once core 0 has stalled (Call 12).
//!
//! Timing on silicon is not measured here: every figure in a comment is ARITH or TARGET.

#![cfg_attr(target_os = "none", no_std)]
#![cfg_attr(target_os = "none", no_main)]

#[cfg(not(target_os = "none"))]
fn main() {}

#[cfg(target_os = "none")]
mod hub {
    use core::panic::PanicInfo;
    use core::sync::atomic::{AtomicU32, Ordering};

    use embedded_hal::digital::{InputPin, OutputPin};
    use embedded_hal::i2c::{ErrorKind, I2c, NoAcknowledgeSource};
    use rp235x_hal as hal;

    use hal::Clock;
    use hal::fugit::RateExtU32;
    use hal::gpio::{
        DynPinId, FunctionI2c, FunctionPio0, FunctionPio1, FunctionSioInput, OutputDriveStrength, OutputSlewRate, Pin,
        PinState, Pins, PullNone,
    };
    use hal::multicore::{Multicore, Stack};
    use hal::pio::{Buffers, PIOBuilder, PIOExt, PinDir, ShiftDirection};

    use xhub_core::ambient::{Ambient, DEFAULT_CONVERSION_FIELD, SensorError, conversion_time_ns};
    use xhub_core::battery::{Battery, BatteryReport, PROVISIONAL};
    use xhub_core::fir::R;
    use xhub_core::hub::{Housekeeping, Hub, PD_THRESH_DEFAULT};
    use xhub_core::link_state::{Watch, WatchAction};
    use xhub_core::unit::UnitBlock;
    use xhub_fw::busy::Busy;
    use xhub_fw::front::{Assoc, Front, RECORD_WAIT_NS, Records, Sync, records_needed};
    use xhub_fw::house::{self, mcp4728, opt4001};
    use xhub_fw::mailbox::{Mailbox, SHARED_WORDS, Shared};
    use xhub_fw::ring::{self, Count};
    use xhub_fw::selfcheck::{self, BUSY_FALL_NS, BUSY_RISE_NS, Seen};
    use xhub_fw::{FW, UNIT_BLOCK_ADDR, pins};
    use xhub_link::consts::{FRAME_MAX, IDLE};
    use xhub_pio::{FRAMING_ERROR, LINK_DIVIDER, SYS_CLK_HZ};

    include!(concat!(env!("OUT_DIR"), "/pins_macro.rs"));

    #[unsafe(link_section = ".start_block")]
    #[used]
    pub static IMAGE_DEF: hal::block::ImageDef = hal::block::ImageDef::secure_exe();

    /// The ABM8-272-T3 on the board (`hardware/gen/sheet_mcu.py`).
    const XTAL_HZ: u32 = 12_000_000;

    /// `adc`'s ring: 256 words, 51 records, about 340 µs at 150 kS/s (ARITH); core 0 reads its
    /// position far more often. Aligned to its size, as a DMA ring must be.
    const ADC_N: usize = 256;
    #[repr(C, align(1024))]
    struct AdcRing([AtomicU32; ADC_N]);
    static ADC_RING: AdcRing = AdcRing([const { AtomicU32::new(0) }; ADC_N]);

    /// `tick_rx`'s ring: 64 tick words, 1.28 ms of ticks (ARITH).
    const TICK_N: usize = 64;
    #[repr(C, align(256))]
    struct TickRing([AtomicU32; TICK_N]);
    static TICK_RING: TickRing = TickRing([const { AtomicU32::new(0) }; TICK_N]);

    /// Words that may land in `ADC_RING` while core 0 copies a tick's 15 out: far fewer than this.
    const COPY_MARGIN: u64 = 32;

    /// Frames core 0 has queued (core 1's `Watch` reads it).
    static FRAMES: AtomicU32 = AtomicU32::new(0);
    /// PD1's and PD2's thresholds in force, from core 0's `Hub` to core 1's DAC writes.
    static THRESHOLDS: AtomicU32 = AtomicU32::new(PD_THRESH_DEFAULT as u32 * 0x1_0001);
    /// Core 1's housekeeping and ambient reading, for core 0.
    static SHARED: Mailbox<SHARED_WORDS> = Mailbox::new();

    static mut CORE1_STACK: Stack<8192> = Stack::new();

    /// The watchdog's period. Core 1's loop, with its I²C transfers at 400 kHz, is far shorter
    /// (TARGET; not measured).
    const WATCHDOG_US: u32 = 50_000;
    /// How often core 1 reads the chip's ADC and publishes.
    const HOUSE_PERIOD_NS: u64 = 1_000_000;

    const DMA_ADC: usize = 0;
    const DMA_TICK: usize = 1;
    const DMA_FRAME: usize = 2;
    // TREQ_SEL (RP2350 data sheet §12.6.4.1): PIO0's RX FIFO 0, PIO1's TX FIFO 1 and RX FIFO 0.
    const TREQ_PIO0_RX0: u32 = 4;
    const TREQ_PIO1_TX1: u32 = 9;
    const TREQ_PIO1_RX0: u32 = 12;
    // CH_CTRL_TRIG's fields (the PAC's offsets).
    const EN: u32 = 1 << 0;
    const SIZE_WORD: u32 = 2 << 2;
    const INCR_READ: u32 = 1 << 4;
    const INCR_WRITE: u32 = 1 << 6;
    const RING_WRITE: u32 = 1 << 12;
    const BUSY: u32 = 1 << 26;
    const fn ring_size(bytes_log2: u32) -> u32 {
        bytes_log2 << 8
    }
    const fn chain_to(ch: usize) -> u32 {
        (ch as u32) << 13
    }
    const fn treq(t: u32) -> u32 {
        t << 17
    }
    /// CH_TRANS_COUNT's MODE, ENDLESS.
    const ENDLESS: u32 = 0xF << 28;

    /// PIO1's TX FIFO 1 (`link_tx`) and the two RX FIFOs 0, by address (the blocks' bases and
    /// TXF/RXF offsets, RP2350 data sheet §11.7).
    const PIO0_RXF0: u32 = 0x5020_0000 + 0x20;
    const PIO1_RXF0: u32 = 0x5030_0000 + 0x20;
    const PIO1_TXF1: u32 = 0x5030_0000 + 0x10 + 4;

    type Timer = hal::Timer<hal::timer::CopyableTimer0>;
    type AdcIn = hal::adc::AdcPin<Pin<DynPinId, FunctionSioInput, PullNone>>;

    /// pio 0.4's program (xhub-pio) as the HAL's pio 0.3 one, as the stand-in does.
    fn to_pio03(p: &pio04::Program<32>) -> pio03::Program<32> {
        let mut code = pio03::ArrayVec::<u16, 32>::new();
        for &w in p.code.iter() {
            code.push(w);
        }
        let ss = &p.side_set;
        pio03::Program {
            code,
            origin: p.origin,
            wrap: pio03::Wrap { source: p.wrap.source, target: p.wrap.target },
            side_set: pio03::SideSet::new(ss.optional(), ss.bits() - ss.optional() as u8, ss.pindirs()),
            version: match p.version {
                pio04::PioVersion::V0 => pio03::PioVersion::V0,
                _ => pio03::PioVersion::V1,
            },
        }
    }

    fn dma() -> &'static hal::pac::dma::RegisterBlock {
        // SAFETY: the DMA's registers. Each channel is set up once and then written only by core
        // 0; core 1 only reads channel 1's write address.
        unsafe { &*hal::pac::DMA::ptr() }
    }

    /// A channel copying a PIO RX FIFO round `ring` (`n` words) for ever.
    fn dma_ring(ch: usize, fifo: u32, ring: u32, n: usize, t: u32) {
        let c = dma().ch(ch);
        let bytes_log2 = (n * 4).trailing_zeros();
        // SAFETY: plain register writes; the addresses are a FIFO and a static ring aligned to its
        // size.
        unsafe {
            c.ch_read_addr().write(|w| w.bits(fifo));
            c.ch_write_addr().write(|w| w.bits(ring));
            c.ch_trans_count().write(|w| w.bits(ENDLESS | 1));
            c.ch_ctrl_trig().write(|w| {
                w.bits(EN | SIZE_WORD | INCR_WRITE | RING_WRITE | ring_size(bytes_log2) | chain_to(ch) | treq(t))
            });
        }
    }

    /// Where a ring channel writes next, as a word index into its ring.
    fn ring_pos(ch: usize, ring: u32) -> usize {
        (dma().ch(ch).ch_write_addr().read().bits().wrapping_sub(ring) / 4) as usize
    }

    fn now_ns(t: &Timer) -> u64 {
        t.get_counter().ticks() * 1_000
    }

    /// One byte to `link_tx`.
    fn send_byte(b: u8) {
        // SAFETY: one write to link_tx's TX FIFO register.
        unsafe { core::ptr::write_volatile(PIO1_TXF1 as *mut u32, b as u32) };
    }

    /// The start-up check's view of the board: the timer, and the ADC on plain GPIO.
    struct OnBoard<N, L> {
        now: N,
        look: L,
    }

    impl<N: FnMut() -> u64, L: FnMut() -> Seen> selfcheck::Bench for OnBoard<N, L> {
        fn now_ns(&mut self) -> u64 {
            (self.now)()
        }
        fn reset_and_look(&mut self) -> Seen {
            (self.look)()
        }
    }

    #[hal::entry]
    fn main() -> ! {
        let mut pac = hal::pac::Peripherals::take().unwrap();
        let mut core = cortex_m::Peripherals::take().unwrap();
        let mut watchdog = hal::Watchdog::new(pac.WATCHDOG);
        let clocks = hal::clocks::init_clocks_and_plls(
            XTAL_HZ,
            pac.XOSC,
            pac.CLOCKS,
            pac.PLL_SYS,
            pac.PLL_USB,
            &mut pac.RESETS,
            &mut watchdog,
        )
        .unwrap();
        // Every cycle count in the PIO programs assumes this clock (xhub_pio::SYS_CLK_HZ).
        assert_eq!(clocks.system_clock.freq().to_Hz(), SYS_CLK_HZ);
        let timer = hal::Timer::new_timer0(pac.TIMER0, &mut pac.RESETS, &clocks);
        core.DCB.enable_trace();
        core.DWT.enable_cycle_counter();
        let mut sio = hal::Sio::new(pac.SIO);
        let pins = Pins::new(pac.IO_BANK0, pac.PADS_BANK0, sio.gpio_bank0, &mut pac.RESETS);

        // The status LED is not used by this firmware: held off.
        let _led = hub_gpio!(pins, STATUS_LED).into_push_pull_output_in_state(PinState::Low);
        // Core 0's busy pin (xhub_fw::busy), at the expansion header: the weakest, slowest driver, since it
        // switches four times a frame.
        let mut busy_pin = hub_gpio!(pins, EXP_SCLK).into_push_pull_output_in_state(PinState::Low);
        busy_pin.set_drive_strength(OutputDriveStrength::TwoMilliAmps);
        busy_pin.set_slew_rate(OutputSlewRate::Slow);
        let busy_level = move |high: bool| {
            // Neither can fail: a GPIO's set is one register write.
            let _ = if high { busy_pin.set_high() } else { busy_pin.set_low() };
        };

        // The ADS8588S: reset, then the start-up check on plain GPIO.
        let mut reset = hub_gpio!(pins, ADC_RESET).into_push_pull_output_in_state(PinState::Low);
        let mut convst = hub_gpio!(pins, CONVST).into_push_pull_output_in_state(PinState::Low);
        let mut cs = hub_gpio!(pins, ADC_CS).into_push_pull_output_in_state(PinState::High);
        let mut sclk = hub_gpio!(pins, ADC_SCLK).into_push_pull_output_in_state(PinState::High);
        let mut busy = hub_gpio!(pins, ADC_BUSY).into_floating_input();
        let mut frst = hub_gpio!(pins, ADC_FRSTDATA).into_floating_input();
        // Core 1 has not started, so neither has the watchdog: the wait for the supply feeds nothing.
        let adc_ok = selfcheck::start(&mut OnBoard {
            now: || now_ns(&timer),
            look: || {
                let cyc = cortex_m::peripheral::DWT::cycle_count;
                let ns = |c: u32| (c as u64 * 1_000_000_000 / SYS_CLK_HZ as u64) as u32;
                let _ = reset.set_high();
                cortex_m::asm::delay(150); // 1 µs, against tPH_RST's 50 ns
                let _ = reset.set_low();
                cortex_m::asm::delay(150 * 30); // 30 µs, against tD_RSTCN's 25 µs
                let t0 = cyc();
                let _ = convst.set_high();
                cortex_m::asm::delay(8); // about 53 ns, against tPH_CN's 25 ns
                let _ = convst.set_low();
                let mut s = Seen::default();
                while ns(cyc().wrapping_sub(t0)) <= BUSY_RISE_NS {
                    if busy.is_high().unwrap_or(false) {
                        s.busy_rose_ns = Some(ns(cyc().wrapping_sub(t0)));
                        break;
                    }
                }
                while s.busy_rose_ns.is_some() && ns(cyc().wrapping_sub(t0)) <= BUSY_FALL_NS {
                    if busy.is_low().unwrap_or(false) {
                        s.busy_fell_ns = Some(ns(cyc().wrapping_sub(t0)));
                        break;
                    }
                }
                let _ = cs.set_low();
                cortex_m::asm::delay(4);
                s.frstdata_at_cs = frst.is_high().unwrap_or(false);
                for i in 1..=64 {
                    let _ = sclk.set_low();
                    cortex_m::asm::delay(8);
                    if i == 16 {
                        s.frstdata_after_16 = frst.is_high().unwrap_or(true);
                    }
                    let _ = sclk.set_high();
                    cortex_m::asm::delay(8);
                }
                let _ = cs.set_high();
                s
            },
        })
        .is_ok();

        // The unit block (Call 9), read once.
        // SAFETY: 32 bytes of the flash's last sector, mapped by XIP and never written while
        // the firmware runs.
        let unit = UnitBlock::from_flash(unsafe { &*(UNIT_BLOCK_ADDR as *const [u8; 32]) });
        let mut hub = Hub::new(unit, FW);
        if !adc_ok {
            hub.adc_failed_self_check();
        }

        // The PIO machines' pins. The booth's four go to PIO1 as inputs only, so `adc` reads them.
        let _tick_pin = hub_gpio!(pins, TICK_RX).into_pull_type::<PullNone>().into_function::<FunctionPio0>();
        let _convst = convst.into_function::<FunctionPio0>();
        let _cs = cs.into_function::<FunctionPio1>();
        let _sclk = sclk.into_function::<FunctionPio1>();
        let _douta = hub_gpio!(pins, ADC_DOUTA).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _doutb = hub_gpio!(pins, ADC_DOUTB).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _busy = busy.into_function::<FunctionPio1>();
        let _frst = frst;
        let _b0 = hub_gpio!(pins, BUTTON_N).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _b1 = hub_gpio!(pins, LEVER_PRESENT_N).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _b2 = hub_gpio!(pins, BUTTON_PRESENT_N).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _b3 = hub_gpio!(pins, BOOTH_FAULT_N).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _link_pin = hub_gpio!(pins, LINK_TX).into_function::<FunctionPio1>();

        let (mut pio0, sm00, sm01, _, _) = pac.PIO0.split(&mut pac.RESETS);
        let (mut pio1, sm10, sm11, _, _) = pac.PIO1.split(&mut pac.RESETS);

        let adc_prog = pio1.install(&to_pio03(&xhub_pio::adc())).unwrap();
        let (mut adc_sm, _, _) = PIOBuilder::from_installed_program(adc_prog)
            .in_pin_base(pins::ADC_DOUTA)
            .side_set_pin_base(pins::ADC_CS)
            .in_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyRx)
            .clock_divisor_fixed_point(1, 0)
            .build(sm10);
        adc_sm.set_pins([(pins::ADC_CS, hal::pio::PinState::High), (pins::ADC_SCLK, hal::pio::PinState::High)]);
        adc_sm.set_pindirs([(pins::ADC_CS, PinDir::Output), (pins::ADC_SCLK, PinDir::Output)]);

        let link_prog = pio1.install(&to_pio03(&xhub_pio::link_tx())).unwrap();
        let (mut link_sm, _, _) = PIOBuilder::from_installed_program(link_prog)
            .out_pins(pins::LINK_TX, 1)
            .side_set_pin_base(pins::LINK_TX)
            .out_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyTx)
            .clock_divisor_fixed_point(LINK_DIVIDER, 0)
            .build(sm11);
        link_sm.set_pins([(pins::LINK_TX, hal::pio::PinState::High)]);
        link_sm.set_pindirs([(pins::LINK_TX, PinDir::Output)]);

        let tick_prog = pio0.install(&to_pio03(&xhub_pio::tick_rx())).unwrap();
        let (mut tick_sm, _, _) = PIOBuilder::from_installed_program(tick_prog)
            .in_pin_base(pins::TICK_RX)
            .jmp_pin(pins::TICK_RX)
            .side_set_pin_base(pins::CONVST)
            .in_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyRx)
            .clock_divisor_fixed_point(LINK_DIVIDER, 0)
            .build(sm00);
        tick_sm.set_pins([(pins::CONVST, hal::pio::PinState::Low)]);
        tick_sm.set_pindirs([(pins::CONVST, PinDir::Output), (pins::TICK_RX, PinDir::Input)]);

        // sample_timer at divider 1 (preflight F6c), its two words queued before it starts.
        let timer_prog = pio0.install(&to_pio03(&xhub_pio::sample_timer())).unwrap();
        let (timer_sm, _, mut timer_tx) = PIOBuilder::from_installed_program(timer_prog)
            .side_set_pin_base(pins::CONVST)
            .clock_divisor_fixed_point(1, 0)
            .build(sm01);
        for w in xhub_pio::sample_timer_config(R as u32) {
            timer_tx.write(w);
        }

        // The DMA, out of reset, then its two rings.
        pac.RESETS.reset().modify(|_, w| w.dma().clear_bit());
        while pac.RESETS.reset_done().read().dma().bit_is_clear() {}
        let adc_ring = ADC_RING.0.as_ptr() as u32;
        let tick_ring = TICK_RING.0.as_ptr() as u32;
        dma_ring(DMA_ADC, PIO1_RXF0, adc_ring, ADC_N, TREQ_PIO1_RX0);
        dma_ring(DMA_TICK, PIO0_RXF0, tick_ring, TICK_N, TREQ_PIO0_RX0);

        // Start: the readout and the link first, then the timer, then the ticks.
        let _adc_sm = adc_sm.start();
        let _link_sm = link_sm.start();
        let _timer_sm = timer_sm.start();
        let _tick_sm = tick_sm.start();

        // Core 1's peripherals.
        let i2c = hal::I2C::i2c0_with_external_pull_up(
            pac.I2C0,
            hub_gpio!(pins, I2C_SDA).into_pull_type::<PullNone>().into_function::<FunctionI2c>(),
            hub_gpio!(pins, I2C_SCL).into_pull_type::<PullNone>().into_function::<FunctionI2c>(),
            400.kHz(),
            &mut pac.RESETS,
            clocks.system_clock.freq(),
        );
        let mut adc = hal::adc::Adc::new(pac.ADC, &mut pac.RESETS);
        let adc_in = |p: Pin<DynPinId, FunctionSioInput, PullNone>| hal::adc::AdcPin::new(p).ok().unwrap();
        let bays = [
            adc_in(hub_gpio!(pins, BAY_A_SENSE).into_floating_input().into_dyn_pin()),
            adc_in(hub_gpio!(pins, BAY_B_SENSE).into_floating_input().into_dyn_pin()),
        ];
        let mics = [
            adc_in(hub_gpio!(pins, MIC1_PH_I).into_floating_input().into_dyn_pin()),
            adc_in(hub_gpio!(pins, MIC2_PH_I).into_floating_input().into_dyn_pin()),
        ];
        let temp = adc.take_temp_sensor().unwrap();
        let usb = hub_gpio!(pins, USB_PRESENT).into_floating_input();
        let amb_fault = hub_gpio!(pins, AMB_FAULT_N).into_floating_input();

        let mut mc = Multicore::new(&mut pac.PSM, &mut pac.PPB, &mut sio.fifo);
        let cores = mc.cores();
        // SAFETY: the stack is taken once, here, for core 1.
        let stack = unsafe { &mut *core::ptr::addr_of_mut!(CORE1_STACK) };
        cores[1]
            .spawn(stack.take().unwrap(), move || {
                core1(timer, watchdog, i2c, adc, bays, mics, temp, usb, amb_fault, tick_ring)
            })
            .unwrap();

        core0(timer, hub, adc_ok, adc_ring, tick_ring, Busy::new(busy_level))
    }

    /// Core 0's loop (see the file's description). Hot path: no allocation, no logging, no lock;
    /// each wait is bounded (a tick's records by `RECORD_WAIT_NS`, the frame channel by a frame).
    fn core0(
        timer: Timer,
        mut hub: Hub,
        adc_ok: bool,
        adc_ring: u32,
        tick_ring: u32,
        mut busy: Busy<impl FnMut(bool)>,
    ) -> ! {
        let mut ticks = Count::<TICK_N>::new();
        let mut adc_words = Count::<ADC_N>::new();
        let mut assoc = Assoc::new();
        let mut front = Front::new(adc_ok);
        let mut ambient = Ambient::new(conversion_time_ns(DEFAULT_CONVERSION_FIELD).unwrap_or(u64::MAX));
        let mut shared = Shared {
            battery: BatteryReport::default(),
            temp_decic: 0,
            phantom_100ua: [0; 2],
            usb: false,
            ambient: Err(SensorError::NoAck),
            ambient_count: 0,
        };
        let (mut last_seq, mut last_amb) = (0u32, 0u8);
        let mut frames = [[0u8; FRAME_MAX]; 2];
        let mut which = 0;
        let mut consumed = 0u64;
        let mut idle_poll = false;
        loop {
            let total = ticks.update(ring_pos(DMA_TICK, tick_ring));
            if total == consumed {
                idle_poll = true;
                if let Some(b) = hub.on_timer(now_ns(&timer)) {
                    send_byte(b);
                }
                continue;
            }
            // Waited: polling found the ring empty just before, and one word has landed since.
            let waited = idle_poll && total == consumed + 1;
            let words = adc_words.update(ring_pos(DMA_ADC, adc_ring));
            let now = now_ns(&timer);
            idle_poll = false;
            busy.tick(|busy| {
                if total - consumed > TICK_N as u64 / 2 {
                    // Too far behind to trust the ring: take only the newest tick (the skipped ones
                    // are lost ticks to the link) and let a waited tick start the chain again.
                    consumed = total - 1;
                    assoc = Assoc::new();
                }
                let word = TICK_RING.0[(consumed as usize) & (TICK_N - 1)].load(Ordering::Relaxed);
                consumed += 1;
                let k = assoc.locate(if waited { Sync::Waited { adc_words: words } } else { Sync::Late });
                // The records' last word, and their first, once they are all there.
                let ready = busy.wait(|| {
                    let (first, need) = k.and_then(records_needed)?;
                    let deadline = now + RECORD_WAIT_NS;
                    loop {
                        let total = adc_words.update(ring_pos(DMA_ADC, adc_ring));
                        if total >= need {
                            return Some((total, first));
                        }
                        if now_ns(&timer) > deadline {
                            return None; // BUSY did not come back in time: reason 4
                        }
                    }
                });
                let recs = ready.and_then(|(total, first)| {
                    let mut r: Records = [0; 15];
                    ring::copy(&ADC_RING.0, total, first, COPY_MARGIN, &mut r).then_some(r)
                });
                if let Some((seq, w)) = SHARED.read() {
                    if seq != last_seq {
                        last_seq = seq;
                        shared = Shared::from_words(&w);
                        if shared.ambient_count != last_amb {
                            last_amb = shared.ambient_count;
                            ambient.on_reading(now, shared.ambient);
                        }
                    }
                }
                let ts = front.on_tick(now, recs.as_ref(), shared.phantom_100ua, ambient.sample(now));
                if word & FRAMING_ERROR != 0 {
                    // A tick whose stop bit was dark: its byte is not trusted, so it gets no frame and
                    // the link counts it lost at the next; its conversions still went to the mics.
                    return;
                }
                let (e, m) = ambient.raw().unwrap_or((0, 0));
                let hk = Housekeeping {
                    battery: shared.battery,
                    temp_decic: shared.temp_decic,
                    ambient: (e, m, DEFAULT_CONVERSION_FIELD),
                    phantom_100ua: shared.phantom_100ua,
                    usb: shared.usb,
                };
                let n = hub.on_tick(now, word as u8, &ts.samples, ts.clip_in, &ts.booth, &hk, &mut frames[which]);
                let [t1, t2] = hub.thresholds();
                THRESHOLDS.store(t1.code as u32 | (t2.code as u32) << 16, Ordering::Relaxed);
                if n > 0 {
                    let ch = dma().ch(DMA_FRAME);
                    let deadline = now + 20_000;
                    while ch.ch_ctrl_trig().read().bits() & BUSY != 0 && now_ns(&timer) < deadline {}
                    if ch.ch_ctrl_trig().read().bits() & BUSY == 0 {
                        // SAFETY: the channel is idle; `frames[which]` is not written again until the
                        // other buffer has been sent, a frame period later.
                        unsafe {
                            ch.ch_read_addr().write(|w| w.bits(frames[which].as_ptr() as u32));
                            ch.ch_write_addr().write(|w| w.bits(PIO1_TXF1));
                            ch.ch_trans_count().write(|w| w.bits(n as u32));
                            ch.ch_ctrl_trig()
                                .write(|w| w.bits(EN | INCR_READ | chain_to(DMA_FRAME) | treq(TREQ_PIO1_TX1)));
                        }
                        FRAMES.fetch_add(1, Ordering::Release);
                        which ^= 1;
                    }
                }
            });
        }
    }

    fn sensor_error<E: embedded_hal::i2c::Error>(e: E) -> SensorError {
        match e.kind() {
            ErrorKind::NoAcknowledge(NoAcknowledgeSource::Address) => SensorError::NoAck,
            _ => SensorError::Fault,
        }
    }

    /// Core 1's loop (see the file's description).
    #[allow(clippy::too_many_arguments)]
    fn core1<I: I2c, U: InputPin, F: InputPin>(
        timer: Timer,
        mut watchdog: hal::Watchdog,
        mut i2c: I,
        mut adc: hal::adc::Adc,
        mut bays: [AdcIn; 2],
        mut mics: [AdcIn; 2],
        mut temp: hal::adc::TempSense,
        mut usb: U,
        mut amb_fault: F,
        tick_ring: u32,
    ) -> ! {
        let mut watch = Watch::new();
        let mut ticks = Count::<TICK_N>::new();
        let mut frames_seen = FRAMES.load(Ordering::Acquire);
        let mut battery = Battery::new(&PROVISIONAL);
        let conv_ns = conversion_time_ns(DEFAULT_CONVERSION_FIELD).unwrap_or(u64::MAX);
        let mut shared = Shared {
            battery: BatteryReport::default(),
            temp_decic: 0,
            phantom_100ua: [0; 2],
            usb: false,
            ambient: Err(SensorError::NoAck),
            ambient_count: 0,
        };
        let mut amb_configured = false;
        let mut amb_counter: Option<u8> = None;
        let (mut next_house, mut next_amb) = (0u64, 0u64);
        let mut dac_written: Option<u32> = None;
        watchdog.start(hal::fugit::MicrosDurationU32::micros(WATCHDOG_US));
        loop {
            let now = now_ns(&timer);
            // The guard on core 0: every tick word the DMA has written, every frame queued.
            let before = ticks.total();
            for _ in before..ticks.update(ring_pos(DMA_TICK, tick_ring)) {
                watch.on_tick_seen(now);
            }
            let f = FRAMES.load(Ordering::Acquire);
            if f != frames_seen {
                frames_seen = f;
                watch.on_frame_queued(now);
            }
            match watch.poll(now) {
                WatchAction::None => watchdog.feed(),
                WatchAction::SendIdle => send_byte(IDLE),
                WatchAction::StopFeedingWatchdog => {}
            }
            if watch.stalled() {
                continue; // the watchdog resets the hub
            }

            // The threshold DAC, whenever core 0's thresholds change (and once at start).
            let th = THRESHOLDS.load(Ordering::Relaxed);
            if dac_written != Some(th) {
                let bytes = mcp4728::multi_write(th as u16, (th >> 16) as u16);
                if i2c.write(mcp4728::ADDR, &bytes).is_ok() {
                    dac_written = Some(th);
                }
            }

            // The ambient sensor, once a conversion period.
            if now >= next_amb {
                next_amb = now + conv_ns;
                let reading = if amb_fault.is_low().unwrap_or(true) {
                    amb_configured = false;
                    Some(Err(SensorError::Fault))
                } else if !amb_configured {
                    let c = opt4001::config(DEFAULT_CONVERSION_FIELD).to_be_bytes();
                    match i2c.write(opt4001::ADDR, &[opt4001::CONFIG, c[0], c[1]]) {
                        Ok(()) => {
                            amb_configured = true;
                            None
                        }
                        Err(e) => Some(Err(sensor_error(e))),
                    }
                } else {
                    let mut b = [0u8; 4];
                    match i2c.write_read(opt4001::ADDR, &[opt4001::RESULT], &mut b) {
                        Err(e) => {
                            amb_configured = false;
                            Some(Err(sensor_error(e)))
                        }
                        Ok(()) => {
                            let (r0, r1) = (u16::from_be_bytes([b[0], b[1]]), u16::from_be_bytes([b[2], b[3]]));
                            match opt4001::decode(r0, r1) {
                                // The counter has not moved: no new conversion. A sensor stuck
                                // so goes stale on its own (xhub_core::ambient).
                                Ok((_, _, c)) if amb_counter == Some(c) => None,
                                Ok((e, m, c)) => {
                                    amb_counter = Some(c);
                                    Some(Ok((e, m)))
                                }
                                Err(e) => Some(Err(e)),
                            }
                        }
                    }
                };
                if let Some(r) = reading {
                    shared.ambient = r;
                    shared.ambient_count = shared.ambient_count.wrapping_add(1);
                    SHARED.write(shared.to_words());
                }
            }

            // The chip's ADC and USB power, every millisecond.
            if now >= next_house {
                next_house = now + HOUSE_PERIOD_NS;
                let bay_mv = [adc.read(&mut bays[0]).ok().map(house::bay_mv), adc.read(&mut bays[1]).ok().map(house::bay_mv)];
                for (m, pin) in mics.iter_mut().enumerate() {
                    shared.phantom_100ua[m] = adc.read(pin).ok().map_or(0, house::phantom_100ua);
                }
                if let Ok(code) = adc.read(&mut temp) {
                    shared.temp_decic = house::temp_decic(code);
                }
                shared.usb = usb.is_high().unwrap_or(false);
                let supplying = house::supplying([bay_mv[0].unwrap_or(0), bay_mv[1].unwrap_or(0)]);
                shared.battery = battery.update(bay_mv, supplying, shared.usb);
                SHARED.write(shared.to_words());
            }
        }
    }

    #[panic_handler]
    fn panic(_: &PanicInfo) -> ! {
        loop {
            cortex_m::asm::udf();
        }
    }
}
