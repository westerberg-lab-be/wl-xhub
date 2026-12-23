//! A DMA ring: a channel writing a PIO machine's RX FIFO round a buffer of `N` words for ever
//! (RP2350 DMA, `TRANS_COUNT.MODE` ENDLESS and the write address ring). The CPU sees only where it
//! last wrote; [`Count`] turns that into the number of words written since the start, which only
//! grows, as long as it is read at least once every `N` - 1 words. The ring itself is atomic
//! words: the DMA writes them while the CPU reads, and an atomic load is one plain `LDR`.

use core::sync::atomic::{AtomicU32, Ordering};

/// Words written, from the ring's write position.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Count<const N: usize> {
    pos: usize,
    total: u64,
}

impl<const N: usize> Count<N> {
    const POW2: () = assert!(N.is_power_of_two(), "a DMA ring is a power of two in size");

    /// Nothing written yet; the ring starts at its first word.
    pub const fn new() -> Self {
        let () = Self::POW2;
        Count { pos: 0, total: 0 }
    }

    /// Counting from here: the ring's write position is `pos` and what it holds is not counted.
    pub const fn from(pos: usize) -> Self {
        let () = Self::POW2;
        Count { pos: pos & (N - 1), total: 0 }
    }

    /// The ring's write position now (the word it writes next, 0..N): the words written in all.
    pub fn update(&mut self, pos: usize) -> u64 {
        let pos = pos & (N - 1);
        self.total += (pos.wrapping_sub(self.pos) & (N - 1)) as u64;
        self.pos = pos;
        self.total
    }

    /// The words written in all, as of the last update.
    pub const fn total(&self) -> u64 {
        self.total
    }
}

/// Copy words `first .. first + out.len()` (counted from the start) out of `ring`, whose count is
/// `total`. False, and nothing copied, when they are not all there: some not yet written, or some
/// already written over (more than `N` - `margin` words ago, `margin` words being what may land
/// while this copies).
pub fn copy<const N: usize>(ring: &[AtomicU32; N], total: u64, first: u64, margin: u64, out: &mut [u32]) -> bool {
    let end = first + out.len() as u64;
    if end > total || total - first > (N as u64).saturating_sub(margin) {
        return false;
    }
    for (i, o) in out.iter_mut().enumerate() {
        // The bound above keeps every word read out of the DMA's reach while this copies.
        *o = ring[((first + i as u64) as usize) & (N - 1)].load(Ordering::Relaxed);
    }
    true
}
