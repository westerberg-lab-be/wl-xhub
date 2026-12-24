//! The mic decimator (design §6; the plan's Task 6, preflight F5a): the fixed-point filter keeps
//! 0-20 kHz within ±0.1 dB and holds what folds into it ≥ 60 dB down, its delay is the one the
//! slow word reports, and a sound past full scale stays a clipped sound, never "not measured".
//!
//! Every R the hardware may choose (2, 3, 4) is tested, not only the provisional `R`.

use xmultitap_core::fir::{Decimator, N_MAX, R, delay_100ns, group_delay_100ns, taps};
use xmultitap_core::{Sample, to_wire};

const FS_OUT: f64 = 50_000.0;
const HALF_SCALE: f64 = 16384.0; // −6 dBFS: 0.5 × 32768

fn value(s: Sample) -> i16 {
    match s {
        Sample::Value(v) => v,
        other => panic!("the decimator returned {other:?}: it only ever has a value"),
    }
}

/// One frame's R conversions of `f(i)`, i the input sample's index.
fn block<const RATIO: usize>(b: usize, f: impl Fn(usize) -> i16) -> [i16; RATIO] {
    core::array::from_fn(|k| f(b * RATIO + k))
}

fn sine<const RATIO: usize>(freq: f64, amp: f64) -> impl Fn(usize) -> i16 {
    let fs = RATIO as f64 * FS_OUT;
    move |i| (amp * (2.0 * std::f64::consts::PI * freq * i as f64 / fs).sin()).round() as i16
}

/// The tone's gain through the decimator, rms out over rms in, over 0.2 s after the filter has
/// filled (10,000 frames: a whole number of cycles of every tone used here), at `amp` peak.
fn gain_db<const RATIO: usize>(freq: f64, amp: f64) -> f64 {
    let settle = taps(RATIO).len().div_ceil(RATIO) + 1;
    let frames = 10_000;
    let x = sine::<RATIO>(freq, amp);
    let mut d = Decimator::<RATIO>::new();
    let (mut e_in, mut e_out) = (0.0f64, 0.0f64);
    for b in 0..settle + frames {
        let xs = block::<RATIO>(b, &x);
        let y = value(d.push(xs)) as f64;
        if b >= settle {
            e_out += y * y;
            e_in += xs.iter().map(|&s| (s as f64) * (s as f64)).sum::<f64>();
        }
    }
    let rms_out = (e_out / frames as f64).sqrt();
    let rms_in = (e_in / (frames * RATIO) as f64).sqrt();
    20.0 * (rms_out / rms_in).log10()
}

/// The taps' generated file, and the analog response it may equalize (Call 15, Task 14): when its
/// command names `--analog hardware/spice/mic_analog.csv`, the FIR is flat only times that
/// response, so the passband is judged on the two together, as tests/test_fir_design.py does.
const COEFFS: &str = include_str!("../src/fir_coeffs.rs");
const ANALOG_CSV: &str = include_str!("../../../hardware/spice/mic_analog.csv");
const ANALOG_ARG: &str = "--analog hardware/spice/mic_analog.csv";

/// The analog chain's gain at `freq` (dB, linear between the CSV's rows), or 0 if the taps were
/// designed without one.
fn analog_db(freq: f64) -> f64 {
    let command = COEFFS.lines().find(|l| l.starts_with("// Command: ")).expect("the file records its command");
    if !command.contains("--analog") {
        return 0.0;
    }
    assert!(command.ends_with(ANALOG_ARG) || command.contains(&format!("{ANALOG_ARG} ")),
            "the taps equalize an analog response this test does not read: {command}");
    let rows: Vec<(f64, f64)> = ANALOG_CSV
        .lines()
        .filter(|l| !l.starts_with('#') && !l.trim().is_empty())
        .map(|l| {
            let (f, g) = l.split_once(',').expect("rows of f_hz, gain_db");
            (f.trim().parse().unwrap(), g.trim().parse().unwrap())
        })
        .collect();
    let i = rows.iter().position(|&(f, _)| f >= freq).expect("the CSV runs past every passband tone");
    if i == 0 {
        return rows[0].1;
    }
    let ((f0, g0), (f1, g1)) = (rows[i - 1], rows[i]);
    g0 + (g1 - g0) * (freq - f0) / (f1 - f0)
}

fn tones<const RATIO: usize>() {
    for f in [1_000.0, 19_900.0] {
        // At the level the analog chain hands the ADC a −6 dBFS sound at its input: the FIR's
        // boost restores it, so no tone here reaches full scale and clips.
        let a = analog_db(f);
        let g = gain_db::<RATIO>(f, HALF_SCALE * 10f64.powf(a / 20.0)) + a;
        assert!(g.abs() <= 0.1, "R = {RATIO}: {f} Hz came out at {g:+.4} dB with the analog chain, outside ±0.1 dB");
    }
    // 30.1 kHz folds to 19.9 kHz; R × 25 kHz − 100 Hz is the last tone below the input's Nyquist.
    for f in [30_100.0, RATIO as f64 * 25_000.0 - 100.0] {
        let g = gain_db::<RATIO>(f, HALF_SCALE);
        assert!(g <= -60.0, "R = {RATIO}: {f} Hz came out at {g:+.2} dB, not 60 dB down");
    }
}

#[test]
fn test_tones_through_the_fixed_point_decimator() {
    tones::<2>();
    tones::<3>();
    tones::<4>();
}

/// Feed one impulse at input `at`; return every output.
fn impulse<const RATIO: usize>(at: usize, frames: usize) -> Vec<i16> {
    let mut d = Decimator::<RATIO>::new();
    (0..frames).map(|b| value(d.push(block::<RATIO>(b, |i| if i == at { 16384 } else { 0 })))).collect()
}

fn delay<const RATIO: usize>() {
    let h = taps(RATIO);
    let n = h.len();
    assert!(n % 2 == 1, "R = {RATIO}: an odd length");
    let half = (n - 1) / 2;
    let frames = 3 * n.div_ceil(RATIO) + 10;
    // Output j is computed when input (j + 1) × R − 1 arrives. An impulse placed `half` inputs
    // before such an instant must peak in that very output, at the centre tap's value.
    let j0 = n.div_ceil(RATIO) + 5;
    let at = (j0 + 1) * RATIO - 1 - half;
    let y = impulse::<RATIO>(at, frames);
    let peak = (0..y.len()).max_by_key(|&j| (y[j].unsigned_abs(), usize::MAX - j)).unwrap();
    assert_eq!(peak, j0, "R = {RATIO}: the impulse's peak is not (N - 1) / 2 = {half} inputs later");
    assert_eq!(y[j0] as i32, (16384 * h[half] as i32 + (1 << 14)) >> 15);
    // At every other phase the peak is the output nearest (N - 1) / 2 inputs after the impulse.
    for p in 1..RATIO {
        let y = impulse::<RATIO>(at + p, frames);
        let peak = (0..y.len()).max_by_key(|&j| (y[j].unsigned_abs(), usize::MAX - j)).unwrap();
        let done = (peak + 1) * RATIO - 1;
        let off = done as i64 - (at + p + half) as i64;
        assert!(off.unsigned_abs() as usize <= RATIO / 2, "R = {RATIO}, phase {p}: peak {off} inputs off");
    }
    // The slow word's sub-slot 5: that delay in 0.1 µs, rounded.
    let want = (half as f64 / (RATIO as f64 * FS_OUT) * 1e7).round() as u16;
    assert_eq!(group_delay_100ns(RATIO), want, "R = {RATIO}");
}

#[test]
fn test_group_delay_reported() {
    delay::<2>();
    delay::<3>();
    delay::<4>();
    // Hand-worked from the committed tables (fir_coeffs.rs: 45, 69 and 97 taps, equalizing the
    // analog chain since Task 14): 22 samples at 100 kS/s, 34 at 150 kS/s, 48 at 200 kS/s.
    assert_eq!([group_delay_100ns(2), group_delay_100ns(3), group_delay_100ns(4)], [2200, 2267, 2400]);
    // The rounding, over every odd length the tool may write (the tables above never land on a
    // fraction of one half or more for R = 3, so they alone would not show it).
    for r in 2..=4 {
        for n in (1..=255).step_by(2) {
            let want = ((n - 1) as f64 / 2.0 / (r as f64 * FS_OUT) * 1e7).round() as u16;
            assert_eq!(delay_100ns(n, r), want, "{n} taps at R = {r}");
        }
    }
    for r in [0, 1, 5, 8] {
        assert_eq!(group_delay_100ns(r), u16::MAX, "R = {r} has no filter, so no delay to report");
    }
    assert!((2..=4).contains(&R) && group_delay_100ns(R) != u16::MAX, "the provisional R must be one of §6's");
}

fn burst<const RATIO: usize>() {
    let n = taps(RATIO).len();
    let quiet = sine::<RATIO>(1_000.0, 3277.0); // −20 dBFS, the sound under the burst
    let half_period = RATIO * 25; // a 1 kHz square wave at R × 50 kS/s
    let square = |i: usize| if (i / half_period) % 2 == 0 { i16::MAX } else { i16::MIN };
    let (pre, len, post) = (200, 250, 3 * n.div_ceil(RATIO)); // 250 frames = 5 ms
    let mut d = Decimator::<RATIO>::new(); // hears the burst
    let mut r = Decimator::<RATIO>::new(); // hears only the quiet sound
    let mut clipped_out = 0;
    for b in 0..pre + len + post {
        let calm = block::<RATIO>(b, &quiet);
        let in_burst = (pre..pre + len).contains(&b);
        let y = d.push(if in_burst { block::<RATIO>(b, square) } else { calm });
        let y_ref = r.push(calm);
        let w = to_wire(y);
        assert_ne!(w.code as u16, 0x8000, "R = {RATIO}, frame {b}: a loud sound left as 'not measured'");
        assert_eq!(w.nm, None, "R = {RATIO}, frame {b}");
        if b < pre {
            assert_eq!(y, y_ref);
            assert!(!w.clip && !d.input_clipped(), "R = {RATIO}, frame {b}: clip before the burst");
        } else if in_burst {
            assert!(d.input_clipped(), "R = {RATIO}, frame {b}: rail inputs in the filter, no clip");
            clipped_out += w.clip as usize;
        } else {
            // k frames after the burst: its last rail input is k × R inputs old.
            let k = b - (pre + len) + 1;
            if k * RATIO < n {
                assert!(d.input_clipped(), "R = {RATIO}: the burst is still in the filter {k} frames on");
            } else {
                assert_eq!(y, y_ref, "R = {RATIO}: not recovered {k} frames (≥ N inputs) after the burst");
                assert!(!w.clip && !d.input_clipped(), "R = {RATIO}: clip still set {k} frames after");
            }
        }
    }
    // The square wave's edges overshoot past full scale: those outputs saturate at a rail and
    // leave with their clip flag (Call 7), never wrapped round to the other sign.
    assert!(clipped_out > 0, "R = {RATIO}: no output of a full-scale square wave carried a clip flag");
}

#[test]
fn test_a_clipped_burst_stays_a_clipped_sound() {
    burst::<2>();
    burst::<3>();
    burst::<4>();
}

fn dc<const RATIO: usize>() {
    let settle = taps(RATIO).len().div_ceil(RATIO) + 1;
    for level in [i16::MAX, 1234, 0, -1, -20_000, i16::MIN] {
        let mut d = Decimator::<RATIO>::new();
        let mut last = Sample::Value(0);
        for _ in 0..settle {
            last = d.push([level; RATIO]);
        }
        assert_eq!(last, Sample::Value(level), "R = {RATIO}: DC {level} is not passed exactly");
    }
}

#[test]
fn test_dc_passes_exactly_full_scale_included() {
    // The taps sum to 32768: DC gain exactly 1, so a held level comes out as itself, and a held
    // rail comes out at the rail, with no wrap and no rounding drift.
    dc::<2>();
    dc::<3>();
    dc::<4>();
}

#[test]
fn test_the_tables_are_linear_phase_and_fit() {
    for r in 2..=4 {
        let h = taps(r);
        assert!(h.len() % 2 == 1 && h.len() <= N_MAX, "R = {r}: {} taps", h.len());
        assert!(h.iter().eq(h.iter().rev()), "R = {r}: taps not symmetric");
        assert_eq!(h.iter().map(|&t| t as i32).sum::<i32>(), 32768, "R = {r}");
    }
    assert_eq!(N_MAX, (2..=4).map(|r| taps(r).len()).max().unwrap());
    assert!(taps(1).is_empty() && taps(5).is_empty());
}

/// Output j by the definition: Σ h[m] × x[(j + 1)R − 1 − m] over m, inputs before the first
/// being 0, then rounded half up from Q15 and held to the i16 range.
fn direct(h: &[i16], x: &[i16], ratio: usize, j: usize) -> i16 {
    let last = (j + 1) * ratio - 1;
    let acc: i64 = (0..h.len()).filter(|&m| m <= last).map(|m| h[m] as i64 * x[last - m] as i64).sum();
    ((acc + (1 << 14)) >> 15).clamp(i16::MIN as i64, i16::MAX as i64) as i16
}

fn against_direct<const RATIO: usize>() {
    let h = taps(RATIO);
    // A small xorshift: noise, runs at each rail, and full-scale steps, 4,000 frames.
    let mut s: u32 = 0x2545_F491;
    let mut next = || {
        s ^= s << 13;
        s ^= s >> 17;
        s ^= s << 5;
        s
    };
    let x: Vec<i16> = (0..4000 * RATIO)
        .map(|i| match (i / 500) % 4 {
            0 => next() as i16,
            1 => if (i / 7) % 2 == 0 { i16::MAX } else { i16::MIN },
            2 => (next() as i16) / 8,
            _ => if (i / 61) % 2 == 0 { i16::MAX } else { -32000 },
        })
        .collect();
    let mut d = Decimator::<RATIO>::new();
    for j in 0..4000 {
        let y = value(d.push(block::<RATIO>(j, |i| x[i])));
        assert_eq!(y, direct(h, &x, RATIO, j), "R = {RATIO}, frame {j}");
    }
}

#[test]
fn test_matches_the_direct_convolution() {
    // The ring buffer, the rounding and the saturation against the filter's definition, on inputs
    // that saturate the output (a wrap past a rail would differ here, even where to_wire's clamp
    // would hide it).
    against_direct::<2>();
    against_direct::<3>();
    against_direct::<4>();
}
