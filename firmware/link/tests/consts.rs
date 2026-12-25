//! The link's constants against the design's §8 (format v1.3) and §5.6, value by value.

use xmultitap_link::consts::*;

#[test]
fn test_a_receiver_accepts_major_1_from_minor_2_on() {
    // §8.8, every byte: 1.2 to 1.15; `0x01`, the old form, and every other major refused.
    for v in 0..=255u8 {
        assert_eq!(version_accepted(v), (0x12..=0x1F).contains(&v), "{v:#04x}");
    }
    assert!(version_accepted(FORMAT_VERSION));
}

#[test]
fn test_constants_are_section_8s() {
    assert_eq!(LINK_BAUD, 25_000_000);
    assert_eq!(FRAME_RATE_HZ, 50_000);
    assert_eq!(SYNC, 0xA5);
    assert_eq!(IDLE, 0x55);
    assert_eq!(N_CH, 9); // v1.2: the lever's position is channel 8
    assert_eq!(N_CH_MIN, 8);
    assert_eq!(N_CH_MAX, 16);
    assert_eq!(FORMAT_VERSION, 0x13); // major 1 in bits 7..4, minor 3 in 3..0 (§8.8)
    assert_eq!((FORMAT_VERSION >> 4, FORMAT_VERSION & 0xF), (1, 3));
    assert_eq!(CHUNK_FLAG, 0b10_0000); // bit 5 of a tick's 6-bit chunk
    // The sentinel and the clamp, as the 16-bit words that go on the wire.
    assert_eq!(NOT_MEASURED as u16, 0x8000);
    assert_eq!(CLAMP_MIN as u16, 0x8667);
    assert!(CLAMP_MIN > NOT_MEASURED);
    // −31129 × 5.000 V / 32768 = −4.7499 V: above the board's −4.75 V clamp, and above −4.90 V,
    // so a clamped real sample never reads as "not measured".
    let volts = CLAMP_MIN as f64 * 5.0 / 32768.0;
    assert!((volts - -4.7499).abs() < 0.0001 && volts >= -4.75, "{volts}");
    // Frame sizes: 9 + 2 · n_ch bytes with both words, so 27 for 9 channels and 41 for 16.
    assert_eq!(FRAME_MAX, 9 + 2 * N_CH_MAX);
    assert_eq!(FRAME_MAX, 41);
    assert_eq!(9 + 2 * N_CH, 27);
    // The booth inputs (§5.6, §8.8): the lockout in 0.1 ms, 0 in the unit block meaning 5.0 ms;
    // the lever's codes are channel 8's, 15 bits; its defaults are mid-span and 5 % of the span.
    assert_eq!((LOCKOUT_DEFAULT_100US, LOCKOUT_MAX_100US), (50, 1000));
    assert_eq!(LOCKOUT_DEFAULT_100US as u32 * 100 * FRAME_RATE_HZ / 1_000_000, 250, "5.0 ms is 250 frames");
    assert_eq!(LEVER_CODE_MAX, 32767);
    assert_eq!(LEVER_CODE_MAX as i16, i16::MAX);
    assert_eq!((LEVER_THRESH_DEFAULT, LEVER_HYST_DEFAULT), (16384, 1638));
    assert_eq!(LEVER_HYST_DEFAULT, (0.05f64 * 32768.0) as u16, "5 % of the span, 1638.4 rounded down");
    // A data frame and a tick both fit a frame period at 25 MBd: 10 bits a byte (8N1).
    assert!((FRAME_MAX as u32) * 10 * FRAME_RATE_HZ < LINK_BAUD);
}
