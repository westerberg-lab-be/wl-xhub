//! The link's constants, each from the design's §8 (format v1.3) or §5.6 (the lever and button).

/// Line rate both ways, in baud (§8, the PI's choice of 2026-12-19). The 12.5 MBd fallback is a
/// change to this one line at each end (§4, the plan's Call 11), never a second format.
pub const LINK_BAUD: u32 = 25_000_000;

/// Frames per second, set by the board's crystal: one tick byte and one data frame each (§8.1).
pub const FRAME_RATE_HZ: u32 = 50_000;

/// The data frame's first byte (§8.3).
pub const SYNC: u8 = 0xA5;

/// The idle byte the hub sends while the link is starting or down (§8.6): it holds a rising edge.
pub const IDLE: u8 = 0x55;

/// A tick chunk's command flag, bit 5 (§8.2, §8.5). A chunk with it clear is idle, whatever its
/// data bits (§8.7); every chunk of a command has it set.
pub const CHUNK_FLAG: u8 = 0x20;

/// Channels the hub sends since v1.2 (§8.3): v1.1's eight and the lever's position, channel 8 (§5.6).
pub const N_CH: usize = 9;

/// The fewest channels a frame may carry: the board accepts 8 ≤ n_ch ≤ 16 (§8.3). It stays 8
/// when later format versions append channels, so it is not `N_CH`.
pub const N_CH_MIN: usize = 8;

/// The most channels a frame may carry; a frame outside 8..=16 is a bad frame (§8.3).
pub const N_CH_MAX: usize = 16;

/// "Not measured" for one channel in one frame (`0x8000`, §8.3). Never sent for a real sample.
pub const NOT_MEASURED: i16 = i16::MIN;

/// The lowest code a real sample may take (`0x8667`, −4.7499 V at the board's DAC, §8.3).
/// A real sample below it, the ADC's −32768 included, is sent as this value with its clip flag.
pub const CLAMP_MIN: i16 = -31129;

/// The format version sent in the slow word's sub-slot 0's high byte (§8.4, §8.8): the major
/// version in bits 7..4, the minor in 3..0, so `0x13` is 1.3. (v1.1 sent `1` there.)
pub const FORMAT_VERSION: u8 = 0x13;

/// The rule for versions (§8.8), agreed with wl-sync: a receiver takes a frame whose sub-slot 0 high
/// byte `v` states major 1 and a minor of 2 or more. `0x01`, v1.1's form, reads as major 0: refused.
pub const fn version_accepted(v: u8) -> bool {
    v >> 4 == FORMAT_VERSION >> 4 && v & 0xF >= 2
}

/// The longest data frame in bytes: 9 + 2 · `N_CH_MAX`, with both the slow and the digital word
/// (§8.3).
pub const FRAME_MAX: usize = 41;

/// The booth inputs' lockout when the unit block holds 0: 50 × 0.1 ms = 5.0 ms, 250 frames (§8.8).
pub const LOCKOUT_DEFAULT_100US: u16 = 50;

/// The longest lockout the hub accepts, 1000 × 0.1 ms = 100 ms (§8.8); 1 is the shortest.
pub const LOCKOUT_MAX_100US: u16 = 1000;

/// The largest value of LEVER_THRESH's threshold and hysteresis: 15 bits, channel 8's codes from
/// 0 to 32767 (§8.5).
pub const LEVER_CODE_MAX: u16 = 32767;

/// The lever's threshold when no LEVER_THRESH has come: mid-span, 2.5 V (§5.6, [call],
/// unmeasured; to be set again once a real lever's travel is measured).
pub const LEVER_THRESH_DEFAULT: u16 = 16384;

/// The lever's hysteresis when no LEVER_THRESH has come: 5 % of the span, 0.25 V (ARITH:
/// 0.05 × 32768 = 1638.4; §5.6, [call], unmeasured).
pub const LEVER_HYST_DEFAULT: u16 = 1638;
