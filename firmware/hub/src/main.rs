//! The hub's firmware for the RP2354A on its board (design §7): the glue between the chip and the
//! library (`xmultitap_fw`, `xmultitap_core`). Built with
//! `cargo build --release -p xmultitap-fw --target thumbv8m.main-none-eabihf`; on the host this file is
//! an empty program. It has been built, never run: no hub board exists yet.
//!
//! Pins are the pin map's (`hardware/hub/pinmap.toml`, through `build.rs`: `hub_gpio!` and
//! `xmultitap_fw::pins`); a net missing there fails the build.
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
//! (`xmultitap_fw::selfcheck::start`, reason 5), reads the unit block (Call 9), sets the machines up, starts
//! core 1, starts the tick receiver last, and then runs `xmultitap_fw::core0::Core0`, one pass after another.
//! EXP_SCLK is high while it works on a tick, the wait for the ADC's records left out (`busy::Busy`: the
//! frame budget's pin).
//!
//! **Core 1** runs `xmultitap_fw::core1::Core1`: the guard on core 0, the MCP4728 and the OPT4001 over two
//! open-drain pins (`bus`; the I²C block is not used), and the housekeeping on the chip's ADC and USB power.
//!
//! **What this file holds** is register writes and pin set-up: what decides anything is in the library,
//! where the host tests run it. No test runs what is here; the build and the bench cover it, and
//! `tests/test_pin_setup.py` holds the pins' set-up, as text, to its table.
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
    use rp235x_hal as hal;

    use hal::Clock;
    use hal::gpio::{
        DynPinId, FunctionPio0, FunctionPio1, FunctionSioInput, InOutPin, OutputDriveStrength, OutputSlewRate, Pin,
        PinState, Pins, PullNone,
    };
    use hal::multicore::{Multicore, Stack};
    use hal::pio::{Buffers, PIOBuilder, PIOExt, PinDir, ShiftDirection};

    use xmultitap_core::fir::R;
    use xmultitap_core::hub::Hub;
    use xmultitap_core::unit::UnitBlock;
    use xmultitap_fw::bus::Lines;
    use xmultitap_fw::busy::Busy;
    use xmultitap_fw::core0::{self, Core0};
    use xmultitap_fw::core1::{self, Core1, HouseCodes};
    use xmultitap_fw::mailbox::Cross;
    use xmultitap_fw::selfcheck::{self, BUSY_FALL_NS, BUSY_RISE_NS, Seen};
    use xmultitap_fw::{ADC_N, FW, TICK_N, UNIT_BLOCK_ADDR, pins};
    use xmultitap_link::consts::IDLE;
    use xmultitap_pio::{LINK_DIVIDER, SYS_CLK_HZ};

    include!(concat!(env!("OUT_DIR"), "/pins_macro.rs"));

    #[unsafe(link_section = ".start_block")]
    #[used]
    pub static IMAGE_DEF: hal::block::ImageDef = hal::block::ImageDef::secure_exe();

    /// The ABM8-272-T3 on the board (`hardware/gen/sheet_mcu.py`).
    const XTAL_HZ: u32 = 12_000_000;

    /// `adc`'s ring, aligned to its size, as a DMA ring must be.
    #[repr(C, align(1024))]
    struct AdcRing([AtomicU32; ADC_N]);
    static ADC_RING: AdcRing = AdcRing([const { AtomicU32::new(0) }; ADC_N]);

    /// `tick_rx`'s ring, the same.
    #[repr(C, align(256))]
    struct TickRing([AtomicU32; TICK_N]);
    static TICK_RING: TickRing = TickRing([const { AtomicU32::new(0) }; TICK_N]);

    /// What the two cores share.
    static CROSS: Cross = Cross::new();

    static mut CORE1_STACK: Stack<8192> = Stack::new();

    /// The watchdog's period. A pass of core 1's loop is far shorter: at most one transfer on the I²C
    /// bus, limited to 0.6 ms, and the chip's own ADC (TARGET; not measured).
    const WATCHDOG_US: u32 = 50_000;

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

    /// pio 0.4's program (xmultitap-pio) as the HAL's pio 0.3 one, as the stand-in does.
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
        // Every cycle count in the PIO programs assumes this clock (xmultitap_pio::SYS_CLK_HZ).
        assert_eq!(clocks.system_clock.freq().to_Hz(), SYS_CLK_HZ);
        let timer = hal::Timer::new_timer0(pac.TIMER0, &mut pac.RESETS, &clocks);
        core.DCB.enable_trace();
        core.DWT.enable_cycle_counter();
        let mut sio = hal::Sio::new(pac.SIO);
        let pins = Pins::new(pac.IO_BANK0, pac.PADS_BANK0, sio.gpio_bank0, &mut pac.RESETS);

        // The status LED is not used by this firmware: held off.
        let _led = hub_gpio!(pins, STATUS_LED).into_push_pull_output_in_state(PinState::Low);
        // The expansion header's own conversion start: no board uses it, so it is held low.
        let _exp_convst = hub_gpio!(pins, EXP_CONVST).into_push_pull_output_in_state(PinState::Low);
        // Core 0's busy pin (xmultitap_fw::busy), at the expansion header: the weakest, slowest driver, since it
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
        let hub = Hub::new(unit, FW);

        // The PIO machines' pins. The booth's five go to PIO1 as inputs only, so `adc` reads them.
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
        let _b4 = hub_gpio!(pins, BUTTON_FAULT_N).into_pull_type::<PullNone>().into_function::<FunctionPio1>();
        let _link_pin = hub_gpio!(pins, LINK_TX).into_function::<FunctionPio1>();

        let (mut pio0, sm00, sm01, _, _) = pac.PIO0.split(&mut pac.RESETS);
        let (mut pio1, sm10, sm11, _, _) = pac.PIO1.split(&mut pac.RESETS);

        let adc_prog = pio1.install(&to_pio03(&xmultitap_pio::adc())).unwrap();
        let (mut adc_sm, _, _) = PIOBuilder::from_installed_program(adc_prog)
            .in_pin_base(pins::ADC_DOUTA)
            .side_set_pin_base(pins::ADC_CS)
            .in_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyRx)
            .clock_divisor_fixed_point(1, 0)
            .build(sm10);
        adc_sm.set_pins([(pins::ADC_CS, hal::pio::PinState::High), (pins::ADC_SCLK, hal::pio::PinState::High)]);
        adc_sm.set_pindirs([(pins::ADC_CS, PinDir::Output), (pins::ADC_SCLK, PinDir::Output)]);

        let link_prog = pio1.install(&to_pio03(&xmultitap_pio::link_tx())).unwrap();
        let (mut link_sm, _, _) = PIOBuilder::from_installed_program(link_prog)
            .out_pins(pins::LINK_TX, 1)
            .side_set_pin_base(pins::LINK_TX)
            .out_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyTx)
            .clock_divisor_fixed_point(LINK_DIVIDER, 0)
            .build(sm11);
        link_sm.set_pins([(pins::LINK_TX, hal::pio::PinState::High)]);
        link_sm.set_pindirs([(pins::LINK_TX, PinDir::Output)]);

        let tick_prog = pio0.install(&to_pio03(&xmultitap_pio::tick_rx())).unwrap();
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
        let timer_prog = pio0.install(&to_pio03(&xmultitap_pio::sample_timer())).unwrap();
        let (timer_sm, _, mut timer_tx) = PIOBuilder::from_installed_program(timer_prog)
            .side_set_pin_base(pins::CONVST)
            .clock_divisor_fixed_point(1, 0)
            .build(sm01);
        for w in xmultitap_pio::sample_timer_config(R as u32) {
            timer_tx.write(w);
        }

        // The DMA, out of reset, then its two rings.
        pac.RESETS.reset().modify(|_, w| w.dma().clear_bit());
        while pac.RESETS.reset_done().read().dma().bit_is_clear() {}
        let adc_ring = ADC_RING.0.as_ptr() as u32;
        let tick_ring = TICK_RING.0.as_ptr() as u32;
        dma_ring(DMA_ADC, PIO1_RXF0, adc_ring, ADC_N, TREQ_PIO1_RX0);
        dma_ring(DMA_TICK, PIO0_RXF0, tick_ring, TICK_N, TREQ_PIO0_RX0);

        // Start: the readout and the link first, then the timer. The ticks start last, below.
        let _adc_sm = adc_sm.start();
        let _link_sm = link_sm.start();
        let _timer_sm = timer_sm.start();

        // Core 1's peripherals. The bus's two pins are open drain, against the board's pull-ups.
        let sda = InOutPin::new(hub_gpio!(pins, I2C_SDA).into_pull_type::<PullNone>());
        let scl = InOutPin::new(hub_gpio!(pins, I2C_SCL).into_pull_type::<PullNone>());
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
                let mut chip =
                    Chip1 { timer, watchdog, sda, scl, adc, bays, mics, temp, usb, amb_fault, tick_ring };
                let mut core1 = Core1::new(&chip, &CROSS);
                chip.watchdog.start(hal::fugit::MicrosDurationU32::micros(WATCHDOG_US));
                loop {
                    core1.pass(&mut chip, &CROSS);
                }
            })
            .unwrap();

        let mut chip = Chip0 { timer, adc_ring, tick_ring };
        let mut core0 = Core0::new(hub, adc_ok, Busy::new(busy_level));
        // The ticks last: none is taken in before both cores are ready for it.
        let _tick_sm = tick_sm.start();
        loop {
            core0.pass(&mut chip, &CROSS);
        }
    }

    /// Core 0's chip: the DMA's rings and channels, the pins, the link's FIFO.
    struct Chip0 {
        timer: Timer,
        adc_ring: u32,
        tick_ring: u32,
    }

    impl core0::Chip for Chip0 {
        #[inline(always)]
        fn now_ns(&self) -> u64 {
            now_ns(&self.timer)
        }
        #[inline(always)]
        fn tick_pos(&self) -> usize {
            ring_pos(DMA_TICK, self.tick_ring)
        }
        #[inline(always)]
        fn tick_word(&self, at: usize) -> u32 {
            TICK_RING.0[at].load(Ordering::Relaxed)
        }
        #[inline(always)]
        fn adc_pos(&self) -> usize {
            ring_pos(DMA_ADC, self.adc_ring)
        }
        #[inline(always)]
        fn adc_ring(&self) -> &[AtomicU32; ADC_N] {
            &ADC_RING.0
        }
        #[inline(always)]
        fn gpio(&self) -> u32 {
            // SAFETY: a read of SIO's GPIO_IN, which gives every pin's input whatever its function.
            unsafe { (*hal::pac::SIO::ptr()).gpio_in().read().bits() }
        }
        #[inline(always)]
        fn send_byte(&mut self, b: u8) {
            send_byte(b);
        }
        #[inline(always)]
        fn frame_busy(&self) -> bool {
            dma().ch(DMA_FRAME).ch_ctrl_trig().read().bits() & BUSY != 0
        }
        #[inline(always)]
        fn start_frame(&mut self, frame: &[u8]) {
            let ch = dma().ch(DMA_FRAME);
            // Every byte of the frame is in memory before the channel starts.
            core::sync::atomic::fence(Ordering::Release);
            // SAFETY: the channel is idle, and `Core0`, which lives as long as the program, leaves
            // `frame` unwritten until the frame after it has been started.
            unsafe {
                ch.ch_read_addr().write(|w| w.bits(frame.as_ptr() as u32));
                ch.ch_write_addr().write(|w| w.bits(PIO1_TXF1));
                ch.ch_trans_count().write(|w| w.bits(frame.len() as u32));
                ch.ch_ctrl_trig().write(|w| w.bits(EN | INCR_READ | chain_to(DMA_FRAME) | treq(TREQ_PIO1_TX1)));
            }
        }
    }

    /// Core 1's chip: the I²C bus's two pins, the watchdog, the chip's own ADC, the slow inputs.
    struct Chip1<D, C, U, F> {
        timer: Timer,
        watchdog: hal::Watchdog,
        sda: D,
        scl: C,
        adc: hal::adc::Adc,
        bays: [AdcIn; 2],
        mics: [AdcIn; 2],
        temp: hal::adc::TempSense,
        usb: U,
        amb_fault: F,
        tick_ring: u32,
    }

    // No GPIO read or write below can fail: each is one or two register accesses.
    impl<D: InputPin + OutputPin, C: InputPin + OutputPin, U, F> Lines for Chip1<D, C, U, F> {
        fn sda(&mut self, released: bool) {
            let _ = self.sda.set_state(released.into());
        }
        fn scl(&mut self, released: bool) {
            let _ = self.scl.set_state(released.into());
        }
        fn sda_high(&mut self) -> bool {
            self.sda.is_high().unwrap_or(false)
        }
        fn scl_high(&mut self) -> bool {
            self.scl.is_high().unwrap_or(false)
        }
        fn wait_ns(&mut self, ns: u32) {
            cortex_m::asm::delay((ns as u64 * SYS_CLK_HZ as u64).div_ceil(1_000_000_000) as u32);
        }
        fn now_ns(&self) -> u64 {
            now_ns(&self.timer)
        }
    }

    impl<D: InputPin + OutputPin, C: InputPin + OutputPin, U: InputPin, F: InputPin> core1::Chip for Chip1<D, C, U, F> {
        fn tick_pos(&self) -> usize {
            ring_pos(DMA_TICK, self.tick_ring)
        }
        fn feed_watchdog(&mut self) {
            self.watchdog.feed();
        }
        fn send_idle(&mut self) {
            send_byte(IDLE);
        }
        fn ambient_supply_fault(&mut self) -> bool {
            self.amb_fault.is_low().unwrap_or(true)
        }
        fn house(&mut self) -> HouseCodes {
            let [bay_a, bay_b] = &mut self.bays;
            let [mic1, mic2] = &mut self.mics;
            HouseCodes {
                bays: [self.adc.read(bay_a).ok(), self.adc.read(bay_b).ok()],
                mics: [self.adc.read(mic1).ok(), self.adc.read(mic2).ok()],
                temp: self.adc.read(&mut self.temp).ok(),
                usb: self.usb.is_high().unwrap_or(false),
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
