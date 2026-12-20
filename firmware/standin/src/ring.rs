//! A byte ring between the stand-in's two cores: one core pushes whole records, the other takes
//! bytes out for the USB. Single producer, single consumer, no lock, no allocation.

use core::cell::UnsafeCell;
use core::sync::atomic::{AtomicUsize, Ordering};

/// `N` bytes. `head` and `tail` count bytes taken and pushed since `new`, wrapping, so all `N` are
/// usable and `tail - head` is the fill.
pub struct Ring<const N: usize> {
    buf: UnsafeCell<[u8; N]>,
    head: AtomicUsize,
    tail: AtomicUsize,
}

// One core calls only `push`, the other only `peek` and `consume`: each index has one writer, and
// the bytes between them belong to one side at a time (Release on publishing, Acquire on reading).
unsafe impl<const N: usize> Sync for Ring<N> {}

impl<const N: usize> Ring<N> {
    pub const fn new() -> Self {
        Ring { buf: UnsafeCell::new([0; N]), head: AtomicUsize::new(0), tail: AtomicUsize::new(0) }
    }

    /// Bytes held.
    pub fn len(&self) -> usize {
        self.tail.load(Ordering::Acquire).wrapping_sub(self.head.load(Ordering::Acquire))
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }

    /// Producer: append all of `data`, or nothing if it does not fit; whether it did.
    pub fn push(&self, data: &[u8]) -> bool {
        let tail = self.tail.load(Ordering::Relaxed);
        let head = self.head.load(Ordering::Acquire);
        if N - tail.wrapping_sub(head) < data.len() {
            return false;
        }
        let buf = self.buf.get() as *mut u8;
        for (k, &b) in data.iter().enumerate() {
            // SAFETY: the slots from tail to head + N are the producer's until `tail` is published.
            unsafe { buf.add(tail.wrapping_add(k) % N).write_volatile(b) };
        }
        self.tail.store(tail.wrapping_add(data.len()), Ordering::Release);
        true
    }

    /// Consumer: copy up to `out.len()` of the oldest bytes into `out`, leaving them held; how
    /// many.
    pub fn peek(&self, out: &mut [u8]) -> usize {
        let head = self.head.load(Ordering::Relaxed);
        let tail = self.tail.load(Ordering::Acquire);
        let n = tail.wrapping_sub(head).min(out.len());
        let buf = self.buf.get() as *const u8;
        for (k, o) in out[..n].iter_mut().enumerate() {
            // SAFETY: the slots from head to tail are the consumer's until `head` is published.
            *o = unsafe { buf.add(head.wrapping_add(k) % N).read_volatile() };
        }
        n
    }

    /// Consumer: drop the `n` oldest bytes (at most those held).
    pub fn consume(&self, n: usize) {
        let head = self.head.load(Ordering::Relaxed);
        let n = n.min(self.tail.load(Ordering::Acquire).wrapping_sub(head));
        self.head.store(head.wrapping_add(n), Ordering::Release);
    }
}

impl<const N: usize> Default for Ring<N> {
    fn default() -> Self {
        Self::new()
    }
}
