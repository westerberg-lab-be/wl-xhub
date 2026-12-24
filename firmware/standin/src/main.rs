//! The stand-in's firmware for the Pico 2 (RP2350): the glue between the PIO blocks, the USB and
//! the library (`xmultitap_standin`). Built with
//! `cargo build --release -p xmultitap-standin --target thumbv8m.main-none-eabihf`; on the host this
//! file is an empty program. It has been built, never run: no Pico 2 has been flashed with it.
//!
//! Pins (GPIO numbers on the Pico 2's header, chosen here; the bench stage wires them):
//!   GP2  tick out to the hub (idle lit, as a fiber transmitter's input)
//!   GP3  frames in from the hub
//!   GP4  PD1's edge line, GP5 PD2's
//!
//! The adapter (`hardware/standin/`, Task 12) puts an AFBR-1624Z on GP2 and an AFBR-2624Z on GP3,
//! both non-inverting (light on for a 1, a 1 out for light), and an HFBR-2412TZ on each of GP4 and
//! GP5, whose open-collector output is low while lit (Broadcom AV02-0176EN p.26). Those two pins'
//! inputs are inverted in the pad (`InputOverride::Invert`, GPIO_CTRL.INOVER), so `edge_stamp` and
//! every record still read 1 = lit (`EDGE_LEVEL`).
//!
//! PIO0: SM0 `tick_tx` (GP2), SM1 `frame_rx` (GP3). PIO1: SM0 and SM1 `edge_stamp` A and B on
//! GP4, SM2 and SM3 on GP5. All six start in one system cycle: the write that enables PIO0's
//! two also enables PIO1's four (CTRL's NEXTPREV_SM_ENABLE with NEXT_PIO_MASK, and the clock
//! dividers restarted, RP2350 data sheet Table 1038, pp. 850-851), so every cycle counted in a
//! record is from that one instant.
//!
//! Core 1 serves the PIO: it keeps `tick_tx` fed, drains every RX FIFO into the library, and
//! counts words lost to a full FIFO (FDEBUG.RXSTALL). Core 0 runs the USB serial port: it sends
//! the records ring's bytes and passes the PC's bytes to core 1 through a second ring.
//!
//! What goes to the PC of each frame is the PC's to say: whole FRAME records from power-up, or,
//! after a CAPTURE record, SAMPLES records of only the channels and words a bench test reads
//! (`tools/standin.py`'s `SUBSETS`), so a test's run fits Full Speed USB unbroken (backlog
//! XH-014's ruling). The library does the batching; this file only passes the PC's bytes on.

#![cfg_attr(target_os = "none", no_std)]
#![cfg_attr(target_os = "none", no_main)]

#[cfg(not(target_os = "none"))]
fn main() {}

#[cfg(target_os = "none")]
mod pico {
    use core::panic::PanicInfo;

    use rp235x_hal as hal;

    use hal::gpio::{FunctionPio0, FunctionPio1, Pins};
    use hal::multicore::{Multicore, Stack};
    use hal::pio::{Buffers, PIOBuilder, PIOExt, PinDir, ShiftDirection};
    use usb_device::prelude::*;
    use usbd_serial::SerialPort;

    use xmultitap_standin::Standin;
    use xmultitap_standin::edges::Machine;
    use xmultitap_standin::ring::Ring;

    #[unsafe(link_section = ".start_block")]
    #[used]
    pub static IMAGE_DEF: hal::block::ImageDef = hal::block::ImageDef::secure_exe();

    const XTAL_HZ: u32 = 12_000_000;
    /// `tick_tx`'s and `frame_rx`'s clock divider: 1 at 25 MBd (`DIVIDER = 2` for the fallback).
    const DIVIDER: u16 = 1;
    const TICK_PIN: u8 = 2;
    const FRAME_PIN: u8 = 3;
    const PD_PINS: [u8; 2] = [4, 5];

    /// Records for the PC. 64 KiB: 1,600 FRAME records, about 30 ms of frames.
    static TO_HOST: Ring<65536> = Ring::new();
    /// The PC's SEND records, on their way to core 1.
    static FROM_HOST: Ring<1024> = Ring::new();
    static mut CORE1_STACK: Stack<8192> = Stack::new();

    /// pio 0.4's program (xmultitap-pio) as the HAL's pio 0.3 one: the same words, origin, wrap and
    /// side-set.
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
            // V0 runs on either chip; anything newer is the RP2350's.
            version: match p.version {
                pio04::PioVersion::V0 => pio03::PioVersion::V0,
                _ => pio03::PioVersion::V1,
            },
        }
    }

    #[hal::entry]
    fn main() -> ! {
        let mut pac = hal::pac::Peripherals::take().unwrap();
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
        let mut sio = hal::Sio::new(pac.SIO);
        let pins = Pins::new(pac.IO_BANK0, pac.PADS_BANK0, sio.gpio_bank0, &mut pac.RESETS);
        let _tick = pins.gpio2.into_function::<FunctionPio0>();
        let _frame = pins.gpio3.into_function::<FunctionPio0>();
        // The HFBR-2412TZ pulls its line low while lit: invert at the pad so the PIO sees 1 = lit.
        let mut _pd1 = pins.gpio4.into_function::<FunctionPio1>();
        let mut _pd2 = pins.gpio5.into_function::<FunctionPio1>();
        _pd1.set_input_override(hal::gpio::InputOverride::Invert);
        _pd2.set_input_override(hal::gpio::InputOverride::Invert);

        let (mut pio0, sm00, sm01, _, _) = pac.PIO0.split(&mut pac.RESETS);
        let (mut pio1, sm10, sm11, sm12, sm13) = pac.PIO1.split(&mut pac.RESETS);
        let div = (DIVIDER, 0u8);

        let tick = pio0.install(&to_pio03(&xmultitap_pio::standin::tick_tx())).unwrap();
        let (mut tick_sm, mut tick_rx, mut tick_tx) = PIOBuilder::from_installed_program(tick)
            .out_pins(TICK_PIN, 1)
            .side_set_pin_base(TICK_PIN)
            .out_shift_direction(ShiftDirection::Right)
            .clock_divisor_fixed_point(div.0, div.1)
            .build(sm00);
        tick_sm.set_pins([(TICK_PIN, hal::pio::PinState::High)]);
        tick_sm.set_pindirs([(TICK_PIN, PinDir::Output)]);
        // The gap's loop count first: the program's first `pull block` takes it into Y.
        tick_tx.write(xmultitap_pio::standin::tick_tx_gap(DIVIDER));

        let frame = pio0.install(&to_pio03(&xmultitap_pio::standin::frame_rx())).unwrap();
        let (mut frame_sm, mut frame_rx, _) = PIOBuilder::from_installed_program(frame)
            .in_pin_base(FRAME_PIN)
            .jmp_pin(FRAME_PIN)
            .in_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyRx)
            .clock_divisor_fixed_point(div.0, div.1)
            .build(sm01);
        frame_sm.set_pindirs([(FRAME_PIN, PinDir::Input)]);

        let (edge, entry_a, entry_b) = xmultitap_pio::standin::edge_stamp_with_entries();
        let edge = pio1.install(&to_pio03(&edge)).unwrap();
        let (e0s, e0) = edge_machine(&edge, sm10, PD_PINS[0], entry_a);
        let (e1s, e1) = edge_machine(&edge, sm11, PD_PINS[0], entry_b);
        let (e2s, e2) = edge_machine(&edge, sm12, PD_PINS[1], entry_a);
        let (e3s, e3) = edge_machine(&edge, sm13, PD_PINS[1], entry_b);

        // Enable all six in one write: PIO0's two, and through NEXT_PIO_MASK PIO1's four, each
        // with its clock divider restarted.
        // SAFETY: a write to PIO0's CTRL, the machines configured above and not yet running.
        unsafe {
            let pio0_regs = &*hal::pac::PIO0::ptr();
            pio0_regs.ctrl().write(|w| {
                w.sm_enable().bits(0b0011);
                w.clkdiv_restart().bits(0b0011);
                w.next_pio_mask().bits(0b1111);
                w.nextprev_sm_enable().set_bit();
                w.nextprev_clkdiv_restart().set_bit()
            });
        }
        // The HAL's handles stay as they are (Stopped in its types): the machines run from here.
        let _ = (tick_sm, frame_sm, e0s, e1s, e2s, e3s);

        let mut mc = Multicore::new(&mut pac.PSM, &mut pac.PPB, &mut sio.fifo);
        let cores = mc.cores();
        // SAFETY: the stack is taken once, here, for core 1.
        let stack = unsafe { &mut *core::ptr::addr_of_mut!(CORE1_STACK) };
        cores[1]
            .spawn(stack.take().unwrap(), move || {
                let mut standin = Standin::new(DIVIDER, &TO_HOST);
                let (mut e0, mut e1, mut e2, mut e3) = (e0, e1, e2, e3);
                let mut host = [0u8; 64];
                loop {
                    while !tick_tx.is_full() {
                        tick_tx.write(standin.next_tick_word());
                    }
                    while let Some(w) = tick_rx.read() {
                        standin.on_tick_pushed(w);
                    }
                    while let Some(w) = frame_rx.read() {
                        standin.on_frame_word(w);
                    }
                    while let Some(w) = e0.read() {
                        standin.on_edge_word(0, Machine::A, w);
                    }
                    while let Some(w) = e1.read() {
                        standin.on_edge_word(0, Machine::B, w);
                    }
                    while let Some(w) = e2.read() {
                        standin.on_edge_word(1, Machine::A, w);
                    }
                    while let Some(w) = e3.read() {
                        standin.on_edge_word(1, Machine::B, w);
                    }
                    standin.poll_edges();
                    let n = FROM_HOST.peek(&mut host);
                    if n > 0 {
                        standin.on_host_bytes(&host[..n]);
                        FROM_HOST.consume(n);
                    }
                    standin.on_overflows(take_rx_stalls());
                    standin.flush_lost();
                }
            })
            .unwrap();

        let usb_bus = usb_device::bus::UsbBusAllocator::new(hal::usb::UsbBus::new(
            pac.USB,
            pac.USB_DPRAM,
            clocks.usb_clock,
            true,
            &mut pac.RESETS,
        ));
        let mut serial = SerialPort::new(&usb_bus);
        // pid.codes' test VID:PID, for devices that never leave the lab (UNVERIFIED: its terms
        // were not read for this task); the bench stage confirms or replaces it.
        let mut usb = UsbDeviceBuilder::new(&usb_bus, UsbVidPid(0x1209, 0x0001))
            .strings(&[StringDescriptors::default().manufacturer("wl-xmultitap").product("xmultitap stand-in").serial_number("0")])
            .unwrap()
            .device_class(usbd_serial::USB_CLASS_CDC)
            .build();
        let mut out = [0u8; 64];
        let mut inb = [0u8; 64];
        loop {
            if usb.poll(&mut [&mut serial]) {
                if let Ok(n) = serial.read(&mut inb) {
                    // A SEND is at most 21 bytes and a CAPTURE 8; the PC sends one at a time.
                    let _ = FROM_HOST.push(&inb[..n]);
                }
            }
            let n = TO_HOST.peek(&mut out);
            if n > 0 {
                if let Ok(sent) = serial.write(&out[..n]) {
                    TO_HOST.consume(sent);
                }
            }
        }
    }

    /// One `edge_stamp` machine on `pin`, set to start at `entry` (relative to the program):
    /// A's or B's.
    #[allow(clippy::type_complexity)]
    fn edge_machine<SM: hal::pio::StateMachineIndex>(
        edge: &hal::pio::InstalledProgram<hal::pac::PIO1>,
        sm: hal::pio::UninitStateMachine<(hal::pac::PIO1, SM)>,
        pin: u8,
        entry: u8,
    ) -> (hal::pio::StateMachine<(hal::pac::PIO1, SM), hal::pio::Stopped>, hal::pio::Rx<(hal::pac::PIO1, SM)>) {
        // SAFETY: one installed program shared by the four machines, never uninstalled.
        let prog = unsafe { edge.share() };
        let (mut s, rx, _) = PIOBuilder::from_installed_program(prog)
            .jmp_pin(pin)
            .in_shift_direction(ShiftDirection::Right)
            .buffers(Buffers::OnlyRx)
            .build(sm);
        s.set_pindirs([(pin, PinDir::Input)]);
        s.exec_instruction(pio03::Instruction {
            operands: pio03::InstructionOperands::JMP {
                condition: pio03::JmpCondition::Always,
                address: edge.offset() + entry,
            },
            delay: 0,
            side_set: None,
        });
        (s, rx)
    }

    /// RX FIFOs that refused a push since the last call (FDEBUG.RXSTALL, one bit per machine,
    /// cleared by writing it), across both PIO blocks. A count of stall events seen, not of
    /// words: each set bit is at least one word lost.
    fn take_rx_stalls() -> u32 {
        // SAFETY: reads and write-one-to-clears of the two FDEBUG registers only.
        unsafe {
            let mut n = 0;
            for regs in [&*hal::pac::PIO0::ptr(), &*hal::pac::PIO1::ptr()] {
                let stalls = regs.fdebug().read().rxstall().bits();
                if stalls != 0 {
                    regs.fdebug().write(|w| w.rxstall().bits(stalls));
                    n += stalls.count_ones();
                }
            }
            n
        }
    }

    #[panic_handler]
    fn panic(_: &PanicInfo) -> ! {
        loop {
            cortex_m::asm::udf();
        }
    }
}
