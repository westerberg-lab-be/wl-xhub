//! The data frame's CRC-16 (§8.3): CRC-16/IBM-3740, as agreed with wl-sync on 2026-12-19.

use xmultitap_link::crc::{Crc16, crc16};

/// A small deterministic generator (SplitMix64), so the random cases are the same on every run
/// and the crate needs no dependency for its tests.
struct SplitMix(u64);

impl SplitMix {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n as u64) as usize
    }

    fn bytes(&mut self, len: usize) -> Vec<u8> {
        (0..len).map(|_| self.next() as u8).collect()
    }
}

#[test]
fn test_crc16_check_value() {
    // The catalogue's check value for CRC-16/IBM-3740 over ASCII "123456789".
    assert_eq!(crc16(b"123456789"), 0x29B1);
    // Over nothing, the CRC is the initial value (no final XOR).
    assert_eq!(crc16(b""), 0xFFFF);
}

#[test]
fn test_crc16_streaming_equals_one_shot() {
    let mut rng = SplitMix(0x5EED_0001);
    let mut inputs: Vec<Vec<u8>> = vec![b"123456789".to_vec(), Vec::new()];
    for _ in 0..50 {
        let len = rng.below(65);
        inputs.push(rng.bytes(len));
    }
    for data in &inputs {
        let want = crc16(data);
        // Every split into two pieces and every split into three.
        for i in 0..=data.len() {
            for j in i..=data.len() {
                let mut c = Crc16::new();
                c.update(&data[..i]);
                c.update(&data[i..j]);
                c.update(&data[j..]);
                assert_eq!(c.finish(), want, "split at {i}, {j} of {data:02x?}");
            }
        }
        // One byte at a time, and random cuts into many pieces.
        let mut c = Crc16::new();
        for b in data {
            c.update(core::slice::from_ref(b));
        }
        assert_eq!(c.finish(), want, "byte by byte over {data:02x?}");
        for _ in 0..20 {
            let mut c = Crc16::new();
            let mut at = 0;
            while at < data.len() {
                let step = rng.below(data.len() - at + 1);
                c.update(&data[at..at + step]);
                at += step;
            }
            assert_eq!(c.finish(), want, "random cuts over {data:02x?}");
        }
        // `finish` does not end the CRC: more bytes may follow it.
        let mut c = Crc16::new();
        c.update(data);
        let _ = c.finish();
        c.update(b"tail");
        let mut whole = data.clone();
        whole.extend_from_slice(b"tail");
        assert_eq!(c.finish(), crc16(&whole));
    }
}

/// The frame the plan's Task 1 names: 8 channels, CRC 0x9FA9 over bytes 1-20, little-endian.
const FRAME: [u8; 23] = [
    0xa5, 0x17, 0x08, 0x00, 0x00, 0x01, 0x00, 0xff, 0xff, 0xff, 0x7f, 0x67, 0x86, 0x00, 0x80,
    0x64, 0x00, 0x9c, 0xff, 0x00, 0x01, 0xa9, 0x9f,
];

/// The board's check: the CRC over bytes 1 to 20 equals the little-endian word in 21-22.
fn passes(frame: &[u8; 23]) -> bool {
    crc16(&frame[1..21]) == u16::from_le_bytes([frame[21], frame[22]])
}

fn flipped(bits: &[usize]) -> [u8; 23] {
    let mut f = FRAME;
    for &bit in bits {
        // Bits 0..176 cover bytes 1..=22: the checked bytes and the CRC itself.
        f[1 + bit / 8] ^= 1 << (bit % 8);
    }
    f
}

#[test]
fn test_every_one_two_and_three_bit_error_in_a_frame_is_caught() {
    assert!(passes(&FRAME), "the unbroken frame must pass, or no flip below shows anything");
    const BITS: usize = 22 * 8;
    for a in 0..BITS {
        assert!(!passes(&flipped(&[a])), "1-bit error at bit {a} passed the check");
        for b in a + 1..BITS {
            assert!(!passes(&flipped(&[a, b])), "2-bit error at bits {a}, {b} passed the check");
        }
    }
    let mut rng = SplitMix(0x5EED_0003);
    let mut tried = 0;
    while tried < 100_000 {
        let (a, b, c) = (rng.below(BITS), rng.below(BITS), rng.below(BITS));
        if a == b || b == c || a == c {
            continue; // three distinct bits, or it is not a 3-bit error
        }
        assert!(!passes(&flipped(&[a, b, c])), "3-bit error at bits {a}, {b}, {c} passed the check");
        tried += 1;
    }
}
