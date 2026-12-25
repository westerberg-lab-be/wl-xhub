//! Core 1's housekeeping, as numbers: the RP2354A's own ADC readings turned into the slow word's
//! units, and the I²C parts' registers (`dac`, `light` and `climate` take their turns at the bus).
//!
//! The chip's ADC is 12 bits against ADC_AVDD, which the hub ties to +3V3 (`pinmap.toml`); the
//! conversions below take that rail as exactly 3.300 V (ARITH: its regulator's tolerance is not
//! corrected for; bench stage L1 measures the readings, design §13).

use xmultitap_core::ambient::SensorError;
use xmultitap_core::battery::ABSENT_BELOW_MV;

/// ADC_AVDD, mV, taken as the chip ADC's full scale.
pub const AVDD_MV: u32 = 3_300;
/// The bay sense dividers' ratio, ×10⁴: 0.2806 (`pinmap.toml`, GPIO 26 and 27).
pub const BAY_DIVIDER_E4: u32 = 2_806;
/// A mic's phantom current at its ADC pin, mV per mA (`pinmap.toml`: 0.1 V/mA): the INA181's
/// 0.2 V/mA (gain 20 across 10 ohm) halved by its 10k/10k divider, which keeps its +5V_A output
/// within the pin's 3.3 V (Task 15e, review I-4).
pub const PHANTOM_MV_PER_MA: u32 = 100;

/// A 12-bit code from the chip's ADC, in mV at its pin.
pub const fn pin_mv(code: u16) -> u32 {
    (code as u32 & 0xFFF) * AVDD_MV / 4096
}

/// A bay's voltage, mV, from its sense pin's code.
pub const fn bay_mv(code: u16) -> u16 {
    let mv = (code as u64 & 0xFFF) * AVDD_MV as u64 * 10_000 / (4096 * BAY_DIVIDER_E4 as u64);
    if mv > u16::MAX as u64 { u16::MAX } else { mv as u16 }
}

/// A mic's phantom current, 0.1 mA, saturated at 255 (sub-slot 23), from its INA181's code.
pub const fn phantom_100ua(code: u16) -> u8 {
    let i = pin_mv(code) * 10 / PHANTOM_MV_PER_MA;
    if i > 255 { 255 } else { i as u8 }
}

/// The chip's temperature, 0.1 °C, from its sensor's code: T = 27 − (V − 0.706) / 0.001721
/// (RP2350 data sheet §12.4.6, "typically"; the per-chip spread is not calibrated).
pub const fn temp_decic(code: u16) -> i16 {
    let uv = (code as i64 & 0xFFF) * AVDD_MV as i64 * 1_000 / 4096;
    (270 - (uv - 706_000) * 10 / 1_721) as i16
}

/// Which bays carry the load. The ideal-diode OR has no pin that says (design §9), so the hub
/// infers it: a bay present (at least `ABSENT_BELOW_MV`) whose voltage is at least the other's
/// supplies; on a tie both do. A call of Task 16's, until a board measures the OR's behaviour.
pub const fn supplying(bay_mv: [u16; 2]) -> [bool; 2] {
    let p = [bay_mv[0] >= ABSENT_BELOW_MV, bay_mv[1] >= ABSENT_BELOW_MV];
    [p[0] && (!p[1] || bay_mv[0] >= bay_mv[1]), p[1] && (!p[0] || bay_mv[1] >= bay_mv[0])]
}

/// The OPT4001 (TI SBOS993A), at its address with ADDR to GND.
pub mod opt4001 {
    use super::SensorError;

    /// Its 7-bit address, ADDR to GND: 1000100 (SBOS993A p. 21; `hardware/gen/sheet_ambient.py`).
    pub const ADDR: u8 = 0x44;
    /// The result registers, 0h and 1h, read as one burst (§8.6.1).
    pub const RESULT: u8 = 0x00;
    /// The configuration register, Ah.
    pub const CONFIG: u8 = 0x0A;
    /// The device ID register, 11h: 0x0121 (DIDH, §8.6.1.14).
    pub const DEVICE_ID: u8 = 0x11;
    pub const DEVICE_ID_VALUE: u16 = 0x0121;

    /// Register Ah (Figure 8-32): auto-range (RANGE 12), the conversion time `field`, continuous
    /// conversions (OPERATING_MODE 3), latched flags (LATCH 1, its reset value), QWAKE, INT_POL
    /// and FAULT_COUNT 0.
    pub const fn config(field: u8) -> u16 {
        12 << 10 | ((field as u16) & 0xF) << 6 | 3 << 4 | 1 << 3
    }

    fn parity(x: u32) -> u32 {
        x.count_ones() & 1
    }

    /// The four CRC bits for exponent `e`, mantissa `r` and counter `c` (Figure 8-14).
    pub fn crc(e: u8, r: u32, c: u8) -> u8 {
        let (e, c) = (e as u32 & 0xF, c as u32 & 0xF);
        // Bit masks: the odd bits, and every fourth from 3, and every eighth from 3.
        let x0 = parity(e) ^ parity(r & 0xF_FFFF) ^ parity(c);
        let x1 = parity(c & 0b1010) ^ parity(r & 0xA_AAAA) ^ parity(e & 0b1010);
        let x2 = parity(c & 0b1000) ^ parity(r & 0x8_8888) ^ parity(e & 0b1000);
        let x3 = parity(r & 0x8_0808);
        (x0 | x1 << 1 | x2 << 2 | x3 << 3) as u8
    }

    /// Registers 0h and 1h as the exponent, the 20-bit mantissa and the counter, or `Fault` when
    /// the CRC does not match.
    pub fn decode(r0: u16, r1: u16) -> Result<(u8, u32, u8), SensorError> {
        let e = (r0 >> 12) as u8;
        let m = ((r0 as u32 & 0xFFF) << 8) | (r1 as u32 >> 8);
        let c = ((r1 >> 4) & 0xF) as u8;
        if crc(e, m, c) != (r1 & 0xF) as u8 {
            return Err(SensorError::Fault);
        }
        Ok((e, m, c))
    }
}

/// The TLA2024 (TI SBAS846), the ambient board's two converters: ±4.096 V, 2 mV a code, 128 a second.
pub mod tla2024 {
    /// The door's, on input 0: ADDR to GND (`hardware/gen/sheet_ambient.py`).
    pub const DOOR: u8 = 0x48;
    /// The air sensor's temperature, humidity and supply on inputs 0 to 2, the spare switch on 3: ADDR to VDD.
    pub const OTHER: u8 = 0x49;
    /// The result register: the code in bits 15 to 4, the rest 0 (Table 6).
    pub const RESULT: u8 = 0;
    pub const CONFIG: u8 = 1;

    /// Input `ain` against ground, converting for ever: OS 0, MUX 100 + `ain`, PGA 001, MODE 0, DR 000, 03h in
    /// the reserved bits (Table 7).
    pub const fn continuous(ain: u8) -> u16 {
        (4 + ain as u16) << 12 | 1 << 9 | 0x03
    }

    /// The same, one conversion, begun by the write: OS 1, MODE 1.
    pub const fn single(ain: u8) -> u16 {
        continuous(ain) | 1 << 15 | 1 << 8
    }

    /// Whether a configuration read back is the one written. Bit 15 says only whether it is converting.
    pub const fn holds(read: u16, written: u16) -> bool {
        (read ^ written) & 0x7FFF == 0
    }
}

/// The MCP4728 (Microchip DS22187E), the photodiodes' threshold DAC: channel A is PD1's, B PD2's
/// (`hardware/gen/sheet_edges.py`).
pub mod mcp4728 {
    /// Its 7-bit address: 1100 and the factory's A2-A0, 000 (§5.3, p. 30).
    pub const ADDR: u8 = 0x60;

    /// The Multi-Write command's bytes after the address (Figure 5-8, p. 39) setting channel A to
    /// `pd1` and B to `pd2`: each with the internal 2.048 V reference (VREF 1), gain 1, normal
    /// power (PD 00) and UDAC 0, so each output follows its fourth byte's acknowledge. Codes past
    /// 12 bits are held at 4095.
    pub fn multi_write(pd1: u16, pd2: u16) -> [u8; 6] {
        let byte = |ch: u8, code: u16| {
            let d = code.min(4095);
            [0b0100_0000 | ch << 1, 0b1000_0000 | (d >> 8) as u8, d as u8]
        };
        let (a, b) = (byte(0, pd1), byte(1, pd2));
        [a[0], a[1], a[2], b[0], b[1], b[2]]
    }

    /// The bytes read back after the address (Figure 5-15, p. 45): channel A's input register, its
    /// EEPROM, channel B's input register, three each. The rest, B's EEPROM on, is not asked for.
    pub const READ_LEN: usize = 9;

    /// Whether channels A and B hold `pd1` and `pd2` as [`multi_write`] writes them: the reference,
    /// power and gain bits and the code, in the register the reading says is that channel's.
    pub fn holds(read: &[u8; READ_LEN], pd1: u16, pd2: u16) -> [bool; 2] {
        let sent = multi_write(pd1, pd2);
        core::array::from_fn(|ch| {
            let r = &read[6 * ch..][..3];
            (r[0] >> 4 & 0b11) as usize == ch && r[1..] == sent[3 * ch + 1..][..2]
        })
    }
}
