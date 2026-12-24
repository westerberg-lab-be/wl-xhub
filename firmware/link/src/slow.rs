//! The slow word (§8.4): one 16-bit word per data frame, its sub-slot chosen by the hub's 6-bit
//! frame counter (`seq` bits 7..2), so each of the 64 sub-slots refreshes every 64 frames.
//!
//! The layout bit by bit is §8.7's table (the plan's Call 6, agreed with wl-sync on 2026-12-19),
//! format v1.2: sub-slot 0's high byte is `0x12`; v1.2 adds the booth inputs' lockout (17), the
//! lever's threshold and hysteresis in force (24, 25), and channels 8-15's flags and reasons
//! (26-28), laid out as channels 0-7's are in 19-21. Multi-byte values go low part first.
//! Sub-slots 18 and 29-63 are reserved and sent as `0x0000`.
//!
//! [`slow_word`] sends only each field's own bits: a value wider than its sub-slot is masked to
//! it, never spilled into a neighbour's bits. The fields that are narrower than their Rust type
//! are the power bits (9 bits), the threshold codes (12), the ack's opcode, check, result and
//! count (5, 5, 2, 4), the ambient exponent (4) and mantissa (20), the conversion-time field (4),
//! each not-measured reason (4) and the lever's threshold and hysteresis (15). The phantom currents are bytes already; whoever fills them
//! saturates a larger current at 255, as Call 6 says. [`read_slow`] is the board's reading of the
//! 64 words, and gives back exactly a state whose every field fits its width.
//!
//! The golden `slow` cases (`golden/link-v1.2/cases.json`, made by the independent Python
//! reference `tools/linkref.py`) pin the layout; `tests/frame.rs` reproduces each and
//! `tests/slow.rs` tests the rest.
//!
//! Hot path: nothing here allocates or logs, and each call does a fixed amount of work.

use crate::command::Verdict;
use crate::consts::FORMAT_VERSION;

/// The hub's default in sub-slots 11, 12 and 24: bit 15 set means the hub's own threshold, not
/// one set by command.
const DEFAULT_BIT: u16 = 0x8000;

/// A threshold code's 12 bits (§8.5).
const THRESH_BITS: u16 = 0xFFF;

/// A lever value's 15 bits (§8.5).
const LEVER_BITS: u16 = 0x7FFF;

/// Sub-slot 8's used bits: 0-3 bay A, 4-7 bay B, 8 USB power present.
const POWER_BITS: u16 = 0x1FF;

/// The ambient mantissa's 20 bits.
const MANTISSA_BITS: u32 = 0xF_FFFF;

/// A 4-bit field: the ambient exponent, the conversion-time field, one not-measured reason, the
/// accepted-command count.
const NIBBLE: u8 = 0xF;

/// The ack's 5-bit opcode and check (a chunk's data bits).
const FIVE_BITS: u8 = 0x1F;

/// The ack's 2-bit result.
const RESULT_BITS: u8 = 0x3;

/// One photodiode's edge threshold in force (sub-slots 11, 12).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Threshold {
    /// The 12-bit code: t × 5.000 V / 4096 at the TIA output (§8.5).
    pub code: u16,
    /// True while it is the hub's own default (819 after power-up), false once set by command.
    pub default: bool,
}

/// The lever's threshold and hysteresis in force (sub-slots 24, 25; §5.6).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct LeverThreshold {
    /// In channel 8's codes, 15 bits.
    pub threshold: u16,
    /// In channel 8's codes, 15 bits.
    pub hysteresis: u16,
    /// True while it is the hub's default (the unit block's, or 16384 and 1638), false once set
    /// by LEVER_THRESH. Sent in sub-slot 24's bit 15.
    pub default: bool,
}

/// The last command's acknowledgement (sub-slot 13). All zero before the first command: opcode 0
/// is never a command.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Ack {
    /// The data value of the last run's first chunk (5 bits).
    pub opcode: u8,
    /// The data value of the last run's last chunk (5 bits).
    pub check: u8,
    /// 0 accepted, 1 bad check, 2 unknown opcode, 3 bad length (2 bits).
    pub result: u8,
    /// Commands accepted, mod 16 (4 bits).
    pub accepted: u8,
}

impl Ack {
    /// Record a verdict: its opcode, check and result, and one more accepted command if it was
    /// accepted (mod 16). A rejection leaves the count. The count of rejections (sub-slot 22) is
    /// the state's `rejected`, not the ack's.
    pub fn record(&mut self, v: &Verdict) {
        match *v {
            Verdict::Accepted { cmd, check } => {
                self.opcode = cmd.opcode();
                self.check = check;
                self.result = 0;
                self.accepted = self.accepted.wrapping_add(1) & NIBBLE;
            }
            Verdict::Rejected { opcode, check, why } => {
                self.opcode = opcode;
                self.check = check;
                self.result = why as u8;
            }
        }
    }
}

/// Everything the slow word reports, one field per item of §8.4.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SlowState {
    /// Firmware major, minor, patch (sub-slots 0, 1).
    pub fw: [u8; 3],
    /// The unit ID (2, 3); `0xFFFF_FFFF` = no valid unit block.
    pub unit_id: u32,
    /// This unit's tick-to-sample delay, ns (4); `0xFFFF` = not yet measured.
    pub tick_to_sample_ns: u16,
    /// The mic FIR's group delay, 0.1 µs (5).
    pub fir_delay_100ns: u16,
    /// Bay A, bay B voltage, mV; 0 = absent (6, 7).
    pub bay_mv: [u16; 2],
    /// Bits 0-3 bay A present, supplying, low, critical; 4-7 bay B the same; 8 USB power (8).
    pub power_bits: u16,
    /// Bay A, bay B charge estimate, %; `0xFF` = unknown (9).
    pub charge_pct: [u8; 2],
    /// Hub temperature, 0.1 °C (10).
    pub temp_decic: i16,
    /// PD1, PD2 thresholds in force (11, 12).
    pub thresholds: [Threshold; 2],
    /// The last command's acknowledgement (13).
    pub ack: Ack,
    /// The ambient sensor's raw result: its exponent, 4 bits (15).
    pub amb_exponent: u8,
    /// The ambient sensor's raw result: its mantissa, 20 bits (14, 15).
    pub amb_mantissa: u32,
    /// The OPT4001's conversion-time field as written to it (16).
    pub amb_conv: u8,
    /// The booth inputs' lockout in force, 0.1 ms, never 0 from a running hub (17; §8.8).
    pub booth_lockout_100us: u16,
    /// Bit k = channel k not measured, latched since its sub-slot last went out (19's low byte
    /// for channels 0-7, 26's for 8-15). The latching is the caller's.
    pub nm_flags: u16,
    /// Bit k = channel k clipped, latched the same way (19's high byte, 26's).
    pub clip_flags: u16,
    /// Per channel, the latest not-measured reason since last sent, 0 if none (20, 21 for
    /// channels 0-7; 27, 28 for 8-15; §11).
    pub reasons: [u8; 16],
    /// Lost or doubled ticks, wrapping (22, low byte).
    pub lost_ticks: u8,
    /// Rejected commands of any reason, wrapping (22, high byte).
    pub rejected: u8,
    /// Mic 1, mic 2 phantom current, 0.1 mA, saturated at 255 (23).
    pub phantom_100ua: [u8; 2],
    /// The lever's threshold and hysteresis in force (24, 25).
    pub lever: LeverThreshold,
}

/// Two bytes as one word, low byte first.
const fn lo_hi(lo: u8, hi: u8) -> u16 {
    (hi as u16) << 8 | lo as u16
}

/// The slow word for sub-slot `sub`. Only `sub`'s low 6 bits are read: they are the hub's frame
/// counter as `seq` carries it, and so the sub-slot the board reads.
pub fn slow_word(s: &SlowState, sub: u8) -> u16 {
    match sub & 0x3F {
        0 => lo_hi(s.fw[0], FORMAT_VERSION),
        1 => lo_hi(s.fw[2], s.fw[1]),
        2 => s.unit_id as u16,
        3 => (s.unit_id >> 16) as u16,
        4 => s.tick_to_sample_ns,
        5 => s.fir_delay_100ns,
        6 => s.bay_mv[0],
        7 => s.bay_mv[1],
        8 => s.power_bits & POWER_BITS,
        9 => lo_hi(s.charge_pct[0], s.charge_pct[1]),
        10 => s.temp_decic as u16,
        k @ (11 | 12) => {
            let t = s.thresholds[k as usize - 11];
            t.code & THRESH_BITS | if t.default { DEFAULT_BIT } else { 0 }
        }
        13 => {
            let a = s.ack;
            ((a.opcode & FIVE_BITS) as u16) << 11
                | ((a.check & FIVE_BITS) as u16) << 6
                | ((a.result & RESULT_BITS) as u16) << 4
                | (a.accepted & NIBBLE) as u16
        }
        14 => s.amb_mantissa as u16,
        15 => ((s.amb_mantissa >> 16) as u16 & NIBBLE as u16) | ((s.amb_exponent & NIBBLE) as u16) << 4,
        16 => (s.amb_conv & NIBBLE) as u16,
        17 => s.booth_lockout_100us,
        19 => lo_hi(s.nm_flags as u8, s.clip_flags as u8),
        20 => reasons(s, 0),
        21 => reasons(s, 4),
        22 => lo_hi(s.lost_ticks, s.rejected),
        23 => lo_hi(s.phantom_100ua[0], s.phantom_100ua[1]),
        24 => s.lever.threshold & LEVER_BITS | if s.lever.default { DEFAULT_BIT } else { 0 },
        25 => s.lever.hysteresis & LEVER_BITS,
        26 => lo_hi((s.nm_flags >> 8) as u8, (s.clip_flags >> 8) as u8),
        27 => reasons(s, 8),
        28 => reasons(s, 12),
        _ => 0x0000, // 18, 29-63: reserved
    }
}

/// Four channels' reasons from channel `first` on, channel first + j in bits 4j+3..4j.
fn reasons(s: &SlowState, first: usize) -> u16 {
    let mut word = 0;
    for j in 0..4 {
        word |= ((s.reasons[first + j] & NIBBLE) as u16) << (4 * j);
    }
    word
}

/// The board's reading of the 64 sub-slots, `words[k]` being sub-slot k: the state they report,
/// each field read from its own bits only. The format version (sub-slot 0's high byte) and the
/// reserved bits are not part of the state. For a state whose every field fits its width,
/// `read_slow` gives back exactly the state [`slow_word`] was given.
pub fn read_slow(words: &[u16; 64]) -> SlowState {
    let lo = |w: u16| w as u8;
    let hi = |w: u16| (w >> 8) as u8;
    let threshold = |w: u16| Threshold { code: w & THRESH_BITS, default: w & DEFAULT_BIT != 0 };
    let w13 = words[13];
    SlowState {
        fw: [lo(words[0]), hi(words[1]), lo(words[1])],
        unit_id: (words[3] as u32) << 16 | words[2] as u32,
        tick_to_sample_ns: words[4],
        fir_delay_100ns: words[5],
        bay_mv: [words[6], words[7]],
        power_bits: words[8] & POWER_BITS,
        charge_pct: [lo(words[9]), hi(words[9])],
        temp_decic: words[10] as i16,
        thresholds: [threshold(words[11]), threshold(words[12])],
        ack: Ack {
            opcode: (w13 >> 11) as u8 & FIVE_BITS,
            check: (w13 >> 6) as u8 & FIVE_BITS,
            result: (w13 >> 4) as u8 & RESULT_BITS,
            accepted: w13 as u8 & NIBBLE,
        },
        amb_exponent: (words[15] >> 4) as u8 & NIBBLE,
        amb_mantissa: ((words[15] as u32) << 16 | words[14] as u32) & MANTISSA_BITS,
        amb_conv: words[16] as u8 & NIBBLE,
        booth_lockout_100us: words[17],
        nm_flags: (lo(words[26]) as u16) << 8 | lo(words[19]) as u16,
        clip_flags: (hi(words[26]) as u16) << 8 | hi(words[19]) as u16,
        // Channels 0-7 in sub-slots 20-21, 8-15 in 27-28.
        reasons: core::array::from_fn(|k| {
            let sub = if k < 8 { 20 + k / 4 } else { 27 + (k - 8) / 4 };
            (words[sub] >> (4 * (k % 4))) as u8 & NIBBLE
        }),
        lost_ticks: lo(words[22]),
        rejected: hi(words[22]),
        phantom_100ua: [lo(words[23]), hi(words[23])],
        lever: LeverThreshold {
            threshold: words[24] & LEVER_BITS,
            hysteresis: words[25] & LEVER_BITS,
            default: words[24] & DEFAULT_BIT != 0,
        },
    }
}
