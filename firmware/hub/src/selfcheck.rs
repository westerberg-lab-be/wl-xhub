//! The ADS8588S's start-up check (reason 5, "self-check failed", §11).
//!
//! The ADC is reset at power-up, as its data sheet requires ("must always be reset after
//! power-up", SBAS642A §8.4.1.6, p. 35): RESET high at least tPH_RST, 50 ns, then at least tD_RSTCN, 25 µs,
//! before the first CONVST (§7.15, p. 13). Then core 0, driving CONVST, CS and SCLK as plain GPIO
//! before the PIO machines take them, makes one conversion and one read, and watches:
//!
//! 1. **BUSY rises** after CONVST (tD_CNBSY, 15 ns at most; seen here within [`BUSY_RISE_NS`],
//!    the polling loop's bound) **and falls** within tCONV's 3.9 µs maximum (§7.15, p. 13),
//!    with [`BUSY_FALL_NS`] allowed for the polling;
//! 2. **FRSTDATA is high** once CS has fallen (tD_CSFD, 10 ns at most) and **low** after the 16th
//!    SCLK falling edge (tDZ_CKFD, 15 ns at most): the device is in serial mode and its first
//!    channel came out first on DOUTA (§7.18, p. 14).
//!
//! Any of these missing is a failed check: every ADC channel is sent "not measured", reason 5,
//! until the hub restarts. A chip that is absent, unpowered, held in reset, strapped for another
//! interface or stuck converting fails it. The check does not read the results' values (an input
//! may sit anywhere in range), only that the chip converts and shifts out on the lines the `adc`
//! program reads.

/// The longest wait, after CONVST, for BUSY to be seen high: tD_CNBSY is 15 ns, and the poll on
/// the RP2354A takes a few system cycles; 1 µs is a bound no working chip comes near.
pub const BUSY_RISE_NS: u32 = 1_000;

/// The longest wait, after CONVST, for BUSY to be seen low again: tCONV's maximum, 3.9 µs
/// (SBAS642A §7.15, p. 13), and 1 µs for the poll.
pub const BUSY_FALL_NS: u32 = 3_900 + 1_000;

/// What core 0 saw.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Seen {
    /// When BUSY was first seen high, ns after CONVST rose; `None` if not within `BUSY_RISE_NS`.
    pub busy_rose_ns: Option<u32>,
    /// When BUSY was next seen low, ns after CONVST rose; `None` if not within `BUSY_FALL_NS`.
    pub busy_fell_ns: Option<u32>,
    /// FRSTDATA just after CS fell.
    pub frstdata_at_cs: bool,
    /// FRSTDATA just after the 16th SCLK falling edge.
    pub frstdata_after_16: bool,
}

/// Why the check failed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Fail {
    BusyNeverRose,
    BusyNeverFell,
    FrstdataNotHighAtCs,
    FrstdataNotLowAfter16,
}

/// The check's verdict on what was seen.
pub fn judge(s: &Seen) -> Result<(), Fail> {
    match s.busy_rose_ns {
        Some(t) if t <= BUSY_RISE_NS => {}
        _ => return Err(Fail::BusyNeverRose),
    }
    match (s.busy_rose_ns, s.busy_fell_ns) {
        (Some(r), Some(f)) if f > r && f <= BUSY_FALL_NS => {}
        _ => return Err(Fail::BusyNeverFell),
    }
    if !s.frstdata_at_cs {
        return Err(Fail::FrstdataNotHighAtCs);
    }
    if s.frstdata_after_16 {
        return Err(Fail::FrstdataNotLowAfter16);
    }
    Ok(())
}
