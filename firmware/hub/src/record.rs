//! The `adc` program's records (`firmware/pio/adc.pio`): five words per conversion.
//!
//! Record k is pushed during conversion k: word 0 is GPIO `ADC_DOUTA` .. `ADC_DOUTA` + 14 as they
//! stood when BUSY rose for conversion k (the booth's four pins among them, read at the sample
//! instant), and words 1-4 are conversion **k − 1**'s results, read while conversion k runs. Data
//! word w holds DOUTA's input w + 1 and DOUTB's input w + 5 (`xhub_pio::adc_split`).

use crate::pins;
use xhub_link::digital::BoothRaw;
use xhub_pio::{ADC_RECORD_WORDS, adc_split};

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

/// The booth as the levels word saw it, with the lever's code from the same conversion. Every
/// booth pin is active low (`pinmap.toml`): the button closed, a plug present, the supply faulted.
pub fn booth(levels: u32, lever_code: Option<i16>) -> BoothRaw {
    BoothRaw {
        lever_code,
        button_closed: !high(levels, pins::BUTTON_N),
        present: [!high(levels, pins::LEVER_PRESENT_N), !high(levels, pins::BUTTON_PRESENT_N)],
        supply_ok: high(levels, pins::BOOTH_FAULT_N),
    }
}
