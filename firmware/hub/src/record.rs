//! The `adc` program's records (`firmware/pio/adc.pio`): five words per conversion.
//!
//! Record k is pushed during conversion k: word 0 is GPIO `ADC_DOUTA` .. `ADC_DOUTA` + 14 as they
//! stood when BUSY rose for conversion k (the booth's five pins among them, read at the sample
//! instant), and words 1-4 are conversion **k − 1**'s results, read while conversion k runs. Data
//! word w holds DOUTA's input w + 1 and DOUTB's input w + 5 (`xmultitap_pio::adc_split`).

use crate::pins;
use xmultitap_link::digital::BoothRaw;
use xmultitap_pio::{ADC_BUSY_INDEX, ADC_LEVELS_COUNT, ADC_RECORD_WORDS, adc_split};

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
pub fn high(levels: u32, gpio: u8) -> bool {
    (levels >> (gpio - pins::ADC_DOUTA)) & 1 == 1
}

/// The levels word of a sample that is not in hand. Every fault line is active low, so it reads as
/// faulted: what is missing is never measured.
pub const MISSING: u32 = 0;

/// The levels from a record's word 0, or [`MISSING`] when the word cannot be one: `adc.pio` pushes it just
/// after BUSY rose, with BUSY in it high and nothing above bit 14. An idle ring's zero, a line stuck
/// high throughout and most data words fail one or the other.
pub const fn sampled(word0: u32) -> u32 {
    if word0 >> ADC_LEVELS_COUNT == 0 && word0 >> ADC_BUSY_INDEX & 1 == 1 { word0 } else { MISSING }
}

/// A levels word from every GPIO's level (GPIO k in bit k): the booth's pins as they are now, for a
/// tick that has no record.
pub const fn levels(gpio: u32) -> u32 {
    (gpio >> pins::ADC_DOUTA) & ((1 << ADC_LEVELS_COUNT) - 1)
}

/// The booth from three levels words in time order, the middle one the sample's own, and the lever's code
/// from the tick's conversion. Every booth pin is active low (`pinmap.toml`) but BUTTON_N: the button's contact is
/// normally closed and a press opens it, so BUTTON_N high = pressed (the PI's choice, 2026-12-23,
/// `docs/asks/button-contact.md`). A broken wire is high too, so only `button_ok` keeps it from being a press.
///
/// **The three-record rule** (design §5.6): an input is good only if its own fault line is high in all three
/// words. A fault line can fall a little after the level it guards has gone wrong, which the later
/// word catches, and the earlier one catches a fault that has just ended. The state and the plugs are the
/// middle word's alone. `BUTTON_FAULT_N` is the button's and `BOOTH_FAULT_N` the lever's; neither touches the other
/// input. A button that is not good is never given as pressed.
pub fn booth(words: [u32; 3], lever_code: Option<i16>) -> BoothRaw {
    let good = |fault_n: u8| words.iter().all(|&w| high(w, fault_n));
    let own = words[1];
    let button_ok = good(pins::BUTTON_FAULT_N);
    BoothRaw {
        lever_code,
        button_pressed: button_ok && high(own, pins::BUTTON_N),
        present: [!high(own, pins::LEVER_PRESENT_N), !high(own, pins::BUTTON_PRESENT_N)],
        lever_ok: good(pins::BOOTH_FAULT_N),
        button_ok,
    }
}
