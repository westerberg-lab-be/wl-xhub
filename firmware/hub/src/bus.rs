//! The I²C bus of the threshold DAC, the ambient sensor and the ambient board's two converters, driven by core 1 as two open-drain
//! pins: every transfer has a time limit, and a stuck bus is freed.
//!
//! The RP2350's I²C block is not used: rp235x-hal 0.4's transfers wait on it with no time limit
//! (`i2c/controller.rs`), and core 1, which makes them, also feeds the watchdog. A line held low (the
//! ambient cable, its PCA9615, a sensor left in the middle of a byte by a restart) would then restart the
//! hub for ever and cost every channel, where design §11 lets it cost channel 7. Driving the pins keeps
//! the whole of it here, tested on the host against simulated parts and faults (`tests/cores.rs`).
//!
//! - **Limit:** a transfer, freeing the bus included, ends within [`LIMIT_NS`] and at most one more bit.
//! - **Freeing:** nine clocks with SDA released, then a STOP: a part caught sending a byte sees its
//!   acknowledge refused and lets go. Done before the first transfer after a start (a restarted hub does not
//!   know what it interrupted) and before the first after any [`BusError::Stuck`]. A part cut off in its own
//!   address's last bit takes the clocks for a read and starts to send: that try ends as stuck, and the next
//!   frees it.
//! - **Clock:** at most 1 / (2.0 + 1.0 µs), 333 kHz (calculated from the waits; not measured), within fast
//!   mode's limits: SCL low 1.3 µs, high 0.6 µs, start, stop and their set-ups 0.6 µs, bus free 1.3 µs
//!   (DS22187E, "I2C Serial Timing Specifications").

/// The two pins and a clock. `true` releases a line, `false` pulls it low; nothing drives one high.
pub trait Lines {
    fn sda(&mut self, released: bool);
    fn scl(&mut self, released: bool);
    fn sda_high(&mut self) -> bool;
    fn scl_high(&mut self) -> bool;
    /// Waits at least `ns`.
    fn wait_ns(&mut self, ns: u32);
    fn now_ns(&self) -> u64;
}

/// The longest one transfer may take, freeing the bus first included. The longest there is, the DAC's
/// nine-byte read, is 91 bits with its start and stop and 10 more to free the bus: about 0.32 ms at 333 kHz
/// (calculated).
pub const LIMIT_NS: u64 = 600_000;

const HOLD_NS: u32 = 300;
const LOW_NS: u32 = 2_000;
const HIGH_NS: u32 = 1_000;

/// Why a transfer failed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum BusError {
    /// No acknowledge of the address: the part is not there.
    NoAck,
    /// The part refused a byte after its address.
    Refused,
    /// A line held low, or the time limit passed.
    Stuck,
}

/// The bus, as core 1 knows it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Bus {
    /// It must be freed before the next transfer.
    dirty: bool,
}

impl Bus {
    /// After a start: freed before its first transfer.
    pub const fn new() -> Self {
        Bus { dirty: true }
    }

    /// The last transfer left it stuck (or there was none yet): the next will free it first.
    pub const fn stuck(&self) -> bool {
        self.dirty
    }

    /// Writes `bytes` to the part at `addr` (7 bits).
    pub fn write(&mut self, l: &mut impl Lines, addr: u8, bytes: &[u8]) -> Result<(), BusError> {
        self.transfer(l, |w| {
            w.start()?;
            w.send(addr << 1, bytes)
        })
    }

    /// Reads `into` from the part at `addr`.
    pub fn read(&mut self, l: &mut impl Lines, addr: u8, into: &mut [u8]) -> Result<(), BusError> {
        self.transfer(l, |w| {
            w.start()?;
            w.receive(addr, into)
        })
    }

    /// Writes `bytes`, then, after a repeated start, reads `into`.
    pub fn write_read(&mut self, l: &mut impl Lines, addr: u8, bytes: &[u8], into: &mut [u8]) -> Result<(), BusError> {
        self.transfer(l, |w| {
            w.start()?;
            w.send(addr << 1, bytes)?;
            w.start_again()?;
            w.receive(addr, into)
        })
    }

    fn transfer<L: Lines>(
        &mut self,
        l: &mut L,
        body: impl FnOnce(&mut Wire<'_, L>) -> Result<(), BusError>,
    ) -> Result<(), BusError> {
        let deadline = l.now_ns() + LIMIT_NS;
        let mut w = Wire { l, deadline };
        let done = if self.dirty { w.free() } else { Ok(()) }.and_then(|()| match body(&mut w) {
            Err(BusError::Stuck) => Err(BusError::Stuck),
            // The STOP ends a refused transfer as it does a whole one.
            r => w.stop().and(r),
        });
        self.dirty = done == Err(BusError::Stuck);
        w.l.sda(true);
        w.l.scl(true);
        done
    }
}

impl Default for Bus {
    fn default() -> Self {
        Self::new()
    }
}

/// One transfer under way. Between its steps SCL is low, but before `start` and after `stop`.
struct Wire<'a, L> {
    l: &'a mut L,
    deadline: u64,
}

impl<L: Lines> Wire<'_, L> {
    /// Releases SCL and waits until it is high: a part may hold it a while, no longer than the limit.
    fn clock_high(&mut self) -> Result<(), BusError> {
        self.l.scl(true);
        while !self.l.scl_high() {
            if self.l.now_ns() > self.deadline {
                return Err(BusError::Stuck);
            }
        }
        self.l.wait_ns(HIGH_NS);
        Ok(())
    }

    fn clock_low(&mut self) {
        self.l.scl(false);
        self.l.wait_ns(HOLD_NS);
    }

    /// One bit out; SDA as it stood while SCL was high.
    fn bit(&mut self, released: bool) -> Result<bool, BusError> {
        if self.l.now_ns() > self.deadline {
            return Err(BusError::Stuck);
        }
        self.l.sda(released);
        self.l.wait_ns(LOW_NS - HOLD_NS);
        self.clock_high()?;
        let seen = self.l.sda_high();
        self.clock_low();
        Ok(seen)
    }

    fn free(&mut self) -> Result<(), BusError> {
        self.l.sda(true);
        self.clock_high()?;
        self.clock_low();
        for _ in 0..9 {
            self.bit(true)?;
        }
        self.stop()
    }

    fn start(&mut self) -> Result<(), BusError> {
        if !(self.l.sda_high() && self.l.scl_high()) {
            return Err(BusError::Stuck);
        }
        self.l.sda(false);
        self.l.wait_ns(HIGH_NS);
        self.clock_low();
        Ok(())
    }

    fn start_again(&mut self) -> Result<(), BusError> {
        self.l.sda(true);
        self.l.wait_ns(LOW_NS);
        self.clock_high()?;
        self.start()
    }

    fn stop(&mut self) -> Result<(), BusError> {
        self.l.sda(false);
        self.l.wait_ns(LOW_NS);
        self.clock_high()?;
        self.l.sda(true);
        self.l.wait_ns(LOW_NS);
        if self.l.sda_high() { Ok(()) } else { Err(BusError::Stuck) }
    }

    /// One byte out; whether it was acknowledged.
    fn byte_out(&mut self, b: u8) -> Result<bool, BusError> {
        for i in (0..8).rev() {
            let one = b >> i & 1 == 1;
            if self.bit(one)? != one {
                return Err(BusError::Stuck); // a released line that stays low
            }
        }
        Ok(!self.bit(true)?)
    }

    /// The address byte, then `bytes`.
    fn send(&mut self, first: u8, bytes: &[u8]) -> Result<(), BusError> {
        if !self.byte_out(first)? {
            return Err(BusError::NoAck);
        }
        for &b in bytes {
            if !self.byte_out(b)? {
                return Err(BusError::Refused);
            }
        }
        Ok(())
    }

    fn receive(&mut self, addr: u8, into: &mut [u8]) -> Result<(), BusError> {
        self.send(addr << 1 | 1, &[])?;
        let last = into.len() - 1;
        for (k, b) in into.iter_mut().enumerate() {
            *b = 0;
            for _ in 0..8 {
                *b = *b << 1 | self.bit(true)? as u8;
            }
            self.bit(k == last)?; // acknowledged, but the last
        }
        Ok(())
    }
}
