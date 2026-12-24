//! Core 0's "busy" pin, for the frame budget (`tools/frame_budget.py`; the runbook's step 2.10):
//! high while core 0 works on a tick, low while it only waits for the ADC's record and between
//! ticks. The board has no free pin at a test point; the pin is `EXP_SCLK` (GPIO14), which the
//! expansion header J601 carries at its pin 3, beside ground at pin 4. No expansion board exists; one
//! that uses the bus takes the pin back.
//!
//! **Every tick word gives exactly two high times,** whatever becomes of it: before the wait (the tick
//! found, its conversion located) and after it (the samples, the frame, its queuing). The tool adds the
//! two. [`Busy::tick`] lowers the pin on every way out of the work it is given, and [`Busy::wait`] raises
//! it again whether or not the record came.
//!
//! Not in the high times: core 0 noticing the tick word and reading the ADC ring's count, a few register
//! reads that stand before the first write so that they are not delayed (`front`'s "waited" rule).

/// The pin, as something that sets its level: four calls a tick, each one register write on the chip.
pub struct Busy<F: FnMut(bool)> {
    set: F,
}

impl<F: FnMut(bool)> Busy<F> {
    /// Low from the start.
    pub fn new(mut set: F) -> Self {
        set(false);
        Busy { set }
    }

    /// All of core 0's work on one tick word.
    #[inline(always)]
    pub fn tick<T>(&mut self, work: impl FnOnce(&mut Self) -> T) -> T {
        (self.set)(true);
        let out = work(self);
        (self.set)(false);
        out
    }

    /// The wait inside it, which is not work.
    #[inline(always)]
    pub fn wait<T>(&mut self, poll: impl FnOnce() -> T) -> T {
        (self.set)(false);
        let out = poll();
        (self.set)(true);
        out
    }
}
