//! Prints the link's CRC-16 of each line of hex on stdin, one 4-digit hex word per line, for
//! `tests/test_crc.py`, which checks it against Python's `binascii.crc_hqx` (an independent
//! implementation of CRC-16/IBM-3740 when started from 0xFFFF).

use std::io::{BufRead, Write};

fn main() {
    let stdin = std::io::stdin();
    let mut out = std::io::stdout().lock();
    for line in stdin.lock().lines() {
        let line = line.expect("stdin");
        let hex = line.trim();
        assert!(hex.len() % 2 == 0, "odd-length hex: {hex:?}");
        let bytes: Vec<u8> = (0..hex.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).expect("hex"))
            .collect();
        writeln!(out, "{:04x}", xmultitap_link::crc::crc16(&bytes)).expect("stdout");
    }
}
