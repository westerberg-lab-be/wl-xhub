//! The unit block (the plan's Call 9): 32 bytes in the hub's flash holding what was measured on
//! this one unit, read once at start.
//!
//! | Bytes | Content |
//! |---|---|
//! | 0-3 | `XMTP`, the magic |
//! | 4 | the layout version, 1 |
//! | 5 | 0 |
//! | 6-9 | the unit ID, u32; never `0xFFFF_FFFF`, which the slow word sends for "no valid unit block" |
//! | 10-11 | Tilt's raw code at 0.125 V, i16 |
//! | 12-13 | Tilt's raw code at 4.000 V, i16 (both 819 and 26214 before Tilt is calibrated) |
//! | 14-15 | the tick-to-sample delay, ns, u16; `0xFFFF` = not yet measured (slow word sub-slot 4) |
//! | 16-17 | the booth inputs' lockout, 0.1 ms, u16: 0 = the default 5.0 ms, 1-1000 (design §8.8) |
//! | 18-19 | the lever's default threshold, channel 8's code, u16: 0 = 16384, 1-32767 (§5.6) |
//! | 20-21 | the lever's default hysteresis, the same: 0 = 1638, 1-32767 (§5.6) |
//! | 22-29 | 0, reserved |
//! | 30-31 | the CRC-16/IBM-3740 of bytes 0-29 (the link's CRC, Call 3) |
//!
//! Bytes 16-21 came with the plan's Task 8, in what Task 5 left reserved and zero; 0 in each means
//! "the default", so a block with Task 5's fields only still reads, with the defaults, and the layout version
//! stays 1. A value the hub would not run (a lockout above 1000, a lever value above 32767) makes
//! the block invalid, as implausible Tilt points do (design §8.8).
//!
//! The magic was the project's old name, `XHUB`, until the rename of 2026-12-23. No unit had been made, so
//! no block with it exists in any flash, and the layout version stays 1; such a block is refused.
//!
//! Every value little-endian. A block whose CRC, magic, version or reserved bytes are wrong, whose
//! unit ID is `0xFFFF_FFFF`, whose Tilt points are not plausible, or whose booth fields are out of
//! range is no block: the hub runs as
//! [`UnitBlock::DEFAULT`] (unit ID `0xFFFF_FFFF`, Tilt uncorrected, delay `0xFFFF`), which the
//! console shows as "unit not set up". Erased flash (all `0xFF`) is such a block.
//!
//! `tools/unit_block.py` writes these blocks (Tasks 18, 20 and 22 fill in the delay and Tilt
//! points); `tests/fixtures/unit-block.json` holds blocks it wrote, which `tests/unit.rs` reads.

use crate::tilt::TiltCal;
use xmultitap_link::consts::{LEVER_CODE_MAX, LOCKOUT_DEFAULT_100US, LOCKOUT_MAX_100US};
use xmultitap_link::crc::crc16;
use xmultitap_link::digital::LeverThresh;

/// The block's first four bytes.
pub const MAGIC: [u8; 4] = *b"XMTP";
/// The layout above. A different layout is a new version, read by a firmware that knows it.
pub const LAYOUT_VERSION: u8 = 1;
/// The unit ID the slow word sends when there is no valid unit block (§8.7, sub-slots 2-3).
pub const NO_UNIT_ID: u32 = 0xFFFF_FFFF;
/// The tick-to-sample delay of a unit not yet measured (§8.4, sub-slot 4).
pub const DELAY_NOT_MEASURED: u16 = 0xFFFF;

/// What one unit's flash says about it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct UnitBlock {
    /// This unit's ID (slow word sub-slots 2-3).
    pub unit_id: u32,
    /// Its Tilt calibration (§5.2).
    pub tilt: TiltCal,
    /// Its tick-to-sample delay, ns (sub-slot 4); `0xFFFF` = not yet measured.
    pub tick_to_sample_ns: u16,
    /// The booth inputs' lockout as the block holds it, 0.1 ms: 0 = the default, else 1-1000
    /// (§8.8). What the hub runs is [`lockout_in_force`](Self::lockout_in_force).
    pub booth_lockout_100us: u16,
    /// The lever's default threshold and hysteresis as the block holds them, channel 8's codes:
    /// each 0 = its default, else 1-32767 (§5.6). What the hub runs until a LEVER_THRESH arrives is
    /// [`lever_in_force`](Self::lever_in_force).
    pub lever: LeverThresh,
}

/// A booth field's 0: "the default".
const USE_DEFAULT: u16 = 0;

/// `v`, or `default` where the block holds 0.
const fn or_default(v: u16, default: u16) -> u16 {
    if v == USE_DEFAULT { default } else { v }
}

impl UnitBlock {
    /// A unit with no valid block (Call 9); its booth fields hold 0, the defaults.
    pub const DEFAULT: UnitBlock = UnitBlock {
        unit_id: NO_UNIT_ID,
        tilt: TiltCal::IDENTITY,
        tick_to_sample_ns: DELAY_NOT_MEASURED,
        booth_lockout_100us: USE_DEFAULT,
        lever: LeverThresh { threshold: USE_DEFAULT, hysteresis: USE_DEFAULT },
    };

    /// The lockout the hub runs, 0.1 ms: the block's, or 50 (5.0 ms) where it holds 0. Never 0.
    pub const fn lockout_in_force(&self) -> u16 {
        or_default(self.booth_lockout_100us, LOCKOUT_DEFAULT_100US)
    }

    /// The lever's threshold and hysteresis the hub runs until a LEVER_THRESH arrives: the
    /// block's, each 0 replaced by its default (16384, 1638).
    pub const fn lever_in_force(&self) -> LeverThresh {
        LeverThresh {
            threshold: or_default(self.lever.threshold, LeverThresh::DEFAULT.threshold),
            hysteresis: or_default(self.lever.hysteresis, LeverThresh::DEFAULT.hysteresis),
        }
    }

    /// Whether the booth fields hold values the hub runs: the lockout 0-1000, each lever value
    /// 0-32767.
    const fn booth_ok(lockout: u16, lever: LeverThresh) -> bool {
        lockout <= LOCKOUT_MAX_100US && lever.threshold <= LEVER_CODE_MAX && lever.hysteresis <= LEVER_CODE_MAX
    }

    /// The block's 32 bytes, sealed with its CRC.
    pub fn to_bytes(&self) -> [u8; 32] {
        let mut b = [0u8; 32];
        let (r0, r1) = self.tilt.points();
        b[0..4].copy_from_slice(&MAGIC);
        b[4] = LAYOUT_VERSION;
        b[6..10].copy_from_slice(&self.unit_id.to_le_bytes());
        b[10..12].copy_from_slice(&r0.to_le_bytes());
        b[12..14].copy_from_slice(&r1.to_le_bytes());
        b[14..16].copy_from_slice(&self.tick_to_sample_ns.to_le_bytes());
        b[16..18].copy_from_slice(&self.booth_lockout_100us.to_le_bytes());
        b[18..20].copy_from_slice(&self.lever.threshold.to_le_bytes());
        b[20..22].copy_from_slice(&self.lever.hysteresis.to_le_bytes());
        let crc = crc16(&b[..30]);
        b[30..32].copy_from_slice(&crc.to_le_bytes());
        b
    }

    /// The block 32 bytes hold, or `None` if they hold none (see the module's list).
    pub fn from_bytes(b: &[u8; 32]) -> Option<UnitBlock> {
        let word = |i: usize| [b[i], b[i + 1]];
        if u16::from_le_bytes(word(30)) != crc16(&b[..30])
            || b[0..4] != MAGIC
            || b[4] != LAYOUT_VERSION
            || b[5] != 0
            || b[22..30].iter().any(|&x| x != 0)
        {
            return None;
        }
        let unit_id = u32::from_le_bytes([b[6], b[7], b[8], b[9]]);
        let (r0, r1) = (i16::from_le_bytes(word(10)), i16::from_le_bytes(word(12)));
        let lockout = u16::from_le_bytes(word(16));
        let lever = LeverThresh { threshold: u16::from_le_bytes(word(18)), hysteresis: u16::from_le_bytes(word(20)) };
        if unit_id == NO_UNIT_ID || !TiltCal::plausible(r0, r1) || !Self::booth_ok(lockout, lever) {
            return None;
        }
        Some(UnitBlock {
            unit_id,
            tilt: TiltCal::from_points(r0, r1),
            tick_to_sample_ns: u16::from_le_bytes(word(14)),
            booth_lockout_100us: lockout,
            lever,
        })
    }

    /// What the hub runs as, given its flash's 32 bytes: their block, or [`DEFAULT`](Self::DEFAULT).
    pub fn from_flash(b: &[u8; 32]) -> UnitBlock {
        Self::from_bytes(b).unwrap_or(Self::DEFAULT)
    }
}
