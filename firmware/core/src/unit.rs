//! The unit block (the plan's Call 9): 32 bytes in the hub's flash holding what was measured on
//! this one unit, read once at start.
//!
//! | Bytes | Content |
//! |---|---|
//! | 0-3 | `XHUB`, the magic |
//! | 4 | the layout version, 1 |
//! | 5 | 0 |
//! | 6-9 | the unit ID, u32; never `0xFFFF_FFFF`, which the slow word sends for "no valid unit block" |
//! | 10-11 | the Shook's raw code at 0.125 V, i16 |
//! | 12-13 | the Shook's raw code at 4.000 V, i16 (both 819 and 26214 before Shook is calibrated) |
//! | 14-15 | the tick-to-sample delay, ns, u16; `0xFFFF` = not yet measured (slow word sub-slot 4) |
//! | 16-29 | 0, reserved |
//! | 30-31 | the CRC-16/IBM-3740 of bytes 0-29 (the link's CRC, Call 3) |
//!
//! Every value little-endian. A block whose CRC, magic, version or reserved bytes are wrong, whose
//! unit ID is `0xFFFF_FFFF`, or whose Shook points are not plausible is no block: the hub runs as
//! [`UnitBlock::DEFAULT`] (unit ID `0xFFFF_FFFF`, Shook uncorrected, delay `0xFFFF`), which the
//! console shows as "unit not set up". Erased flash (all `0xFF`) is such a block.
//!
//! `tools/unit_block.py` writes these blocks (Tasks 18, 20 and 22 fill in the delay and the Shook
//! points); `tests/fixtures/unit-block.json` holds blocks it wrote, which `tests/unit.rs` reads.

use crate::shook::ShookCal;
use xhub_link::crc::crc16;

/// The block's first four bytes.
pub const MAGIC: [u8; 4] = *b"XHUB";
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
    /// Its Shook calibration (§5.2).
    pub shook: ShookCal,
    /// Its tick-to-sample delay, ns (sub-slot 4); `0xFFFF` = not yet measured.
    pub tick_to_sample_ns: u16,
}

impl UnitBlock {
    /// A unit with no valid block (Call 9).
    pub const DEFAULT: UnitBlock =
        UnitBlock { unit_id: NO_UNIT_ID, shook: ShookCal::IDENTITY, tick_to_sample_ns: DELAY_NOT_MEASURED };

    /// The block's 32 bytes, sealed with its CRC.
    pub fn to_bytes(&self) -> [u8; 32] {
        let mut b = [0u8; 32];
        let (r0, r1) = self.shook.points();
        b[0..4].copy_from_slice(&MAGIC);
        b[4] = LAYOUT_VERSION;
        b[6..10].copy_from_slice(&self.unit_id.to_le_bytes());
        b[10..12].copy_from_slice(&r0.to_le_bytes());
        b[12..14].copy_from_slice(&r1.to_le_bytes());
        b[14..16].copy_from_slice(&self.tick_to_sample_ns.to_le_bytes());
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
            || b[16..30].iter().any(|&x| x != 0)
        {
            return None;
        }
        let unit_id = u32::from_le_bytes([b[6], b[7], b[8], b[9]]);
        let (r0, r1) = (i16::from_le_bytes(word(10)), i16::from_le_bytes(word(12)));
        if unit_id == NO_UNIT_ID || !ShookCal::plausible(r0, r1) {
            return None;
        }
        Some(UnitBlock {
            unit_id,
            shook: ShookCal::from_points(r0, r1),
            tick_to_sample_ns: u16::from_le_bytes(word(14)),
        })
    }

    /// What the hub runs as, given its flash's 32 bytes: their block, or [`DEFAULT`](Self::DEFAULT).
    pub fn from_flash(b: &[u8; 32]) -> UnitBlock {
        Self::from_bytes(b).unwrap_or(Self::DEFAULT)
    }
}
