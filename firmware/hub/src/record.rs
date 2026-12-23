//! The `adc` program's records (`firmware/pio/adc.pio`): five words per conversion.
//!
//! Record k is pushed during conversion k: word 0 is GPIO `ADC_DOUTA` .. `ADC_DOUTA` + 14 as they
//! stood when BUSY rose for conversion k (the booth's four pins among them, read at the sample
//! instant), and words 1-4 are conversion **k − 1**'s results, read while conversion k runs. Data
//! word w holds DOUTA's input w + 1 and DOUTB's input w + 5 (`xhub_pio::adc_split`).

use crate::pins;
use xhub_link::digital::BoothRaw;
use xhub_pio::{ADC_LEVELS_COUNT, ADC_RECORD_WORDS, adc_split};

/// One record.
pub type Record = [u32; ADC_RECORD_WORDS];

/// The eight inputs' codes in a record's data words, input i + 1 at index i: the results of the
/// conversion before the record's own.
pub fn inputs(rec: &Record) -> [i16; 8] {
    let mut out = [0i16; 8];
    for w in 0..4 {
        let (a, b) = adc_split(rec[1 + w]);
        out[w] = a;
        out[w + 4] = b;
    }
    out
}

/// Link channel `ch`'s code (0-6 or 8) among the inputs, as the pin map wires them
/// (`[adc.input]`). Channel 7, ambient light, is not the ADC's.
pub fn channel(inputs: &[i16; 8], ch: usize) -> i16 {
    match pins::ADC_INPUT[ch] {
        Some(i) => inputs[i as usize - 1],
        None => panic!("channel 7 is not the ADC's"),
    }
}

/// Whether `gpio` was high in a record's levels word.
fn high(levels: u32, gpio: u8) -> bool {
    (levels >> (gpio - pins::ADC_DOUTA)) & 1 == 1
}

/// A record's levels word from every GPIO's level (GPIO k in bit k): the booth's pins as they are
/// now, for a tick that has no record.
pub const fn levels(gpio: u32) -> u32 {
    (gpio >> pins::ADC_DOUTA) & ((1 << ADC_LEVELS_COUNT) - 1)
}

/// Whether the booth's supply is good, from the levels word of the sample instant and from every GPIO as
/// core 0 read them when it took the tick (`gpio`): bad at either is bad. **Every input that can say the
/// supply is bad belongs here**, whatever GPIO it is on: a false marks the button and the lever not
/// measured from this frame on (§8.8).
fn supply_ok(at_sample: u32, gpio: u32) -> bool {
    high(at_sample, pins::BOOTH_FAULT_N) && gpio >> pins::BOOTH_FAULT_N & 1 == 1
}

/// The booth from the levels word of the tick's sample instant, every GPIO as core 0 took the tick, and
/// the lever's code from the tick's conversion. Every booth pin is active low (`pinmap.toml`): the button closed, a plug present,
/// the supply faulted.
pub fn booth(at_sample: u32, gpio: u32, lever_code: Option<i16>) -> BoothRaw {
    BoothRaw {
        lever_code,
        button_closed: !high(at_sample, pins::BUTTON_N),
        present: [!high(at_sample, pins::LEVER_PRESENT_N), !high(at_sample, pins::BUTTON_PRESENT_N)],
        supply_ok: supply_ok(at_sample, gpio),
    }
}
