//! The data frame's CRC-16 (§8.3): **CRC-16/IBM-3740**, as agreed with wl-sync on 2026-12-19
//! (the plan's Call 3). Polynomial 0x1021, initial value 0xFFFF, input and output not reflected,
//! no final XOR; check value 0x29B1 over ASCII `123456789`. The design's v1.1 text called it
//! "CRC-16/CCITT"; in the standard CRC catalogue that name is an alias of CRC-16/KERMIT, a
//! different CRC (reflected, initial value 0, check 0x2189), so the full name is used here.
//!
//! Table-driven, one lookup per byte, the same code on the host and the target. The frame sends
//! it little-endian over bytes 1 to the one before the CRC; the receiver recomputes and compares.

const POLY: u16 = 0x1021;
const INIT: u16 = 0xFFFF;

/// `TABLE[i]` is the CRC register after shifting the byte `i` through it from zero.
const TABLE: [u16; 256] = {
    let mut table = [0u16; 256];
    let mut i = 0;
    while i < 256 {
        let mut crc = (i as u16) << 8;
        let mut bit = 0;
        while bit < 8 {
            crc = if crc & 0x8000 != 0 { (crc << 1) ^ POLY } else { crc << 1 };
            bit += 1;
        }
        table[i] = crc;
        i += 1;
    }
    table
};

/// The CRC-16/IBM-3740 of `data`.
pub fn crc16(data: &[u8]) -> u16 {
    let mut c = Crc16::new();
    c.update(data);
    c.finish()
}

/// A CRC-16/IBM-3740 computed piece by piece: any split of the bytes into `update` calls gives
/// the same `finish` as [`crc16`] over all of them.
#[derive(Clone, Copy, Debug)]
pub struct Crc16 {
    state: u16,
}

impl Crc16 {
    /// A CRC over no bytes yet.
    pub const fn new() -> Self {
        Crc16 { state: INIT }
    }

    /// Add `data` to the bytes covered.
    pub fn update(&mut self, data: &[u8]) {
        for &byte in data {
            let index = ((self.state >> 8) as u8 ^ byte) as usize;
            self.state = (self.state << 8) ^ TABLE[index];
        }
    }

    /// The CRC of every byte given so far. It does not end the CRC: more bytes may follow.
    pub const fn finish(&self) -> u16 {
        self.state // no final XOR
    }
}

impl Default for Crc16 {
    fn default() -> Self {
        Self::new()
    }
}
