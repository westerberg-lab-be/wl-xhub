//! Prints the hub's PIO programs as JSON, for the interpreter's tests (`tests/test_pio.py`):
//!
//! ```text
//! {name: {"words": [u16...], "wrap_target": n, "wrap": n,
//!         "side_set": {"count": n, "optional": bool, "pindirs": bool}, "origin": n | null}}
//! ```
//!
//! `side_set.count` is the state machine's SIDESET_COUNT: the top bits of each word's
//! delay/side-set field that are side-set, the enable bit included when `optional`.
//!
//! With `--config` it prints instead the constants the firmware configures the state machines
//! with, so the tests run the programs as the firmware will.

use std::fmt::Write as _;

use xhub_pio::{
    CONVST_DELAY_CYCLES, CONVST_HIGH_CYCLES, CONVST_IRQ, CYCLES_PER_BIT, FRAMING_ERROR,
    SYS_CYCLES_PER_FRAME, pio_divider, programs, sample_timer_config,
};

fn words_json() -> String {
    let mut out = String::from("{");
    for (i, (name, program)) in programs().iter().enumerate() {
        let words: Vec<String> = program.code.iter().map(|w| w.to_string()).collect();
        let origin = program.origin.map_or("null".to_string(), |o| o.to_string());
        let side_set = program.side_set;
        if i > 0 {
            out.push(',');
        }
        write!(
            out,
            "\"{name}\":{{\"words\":[{}],\"wrap_target\":{},\"wrap\":{},\
             \"side_set\":{{\"count\":{},\"optional\":{},\"pindirs\":{}}},\"origin\":{origin}}}",
            words.join(","),
            program.wrap.target,
            program.wrap.source,
            side_set.bits(),
            side_set.optional(),
            side_set.pindirs(),
        )
        .unwrap();
    }
    out.push('}');
    out
}

fn config_json() -> String {
    let timer: Vec<String> = (2..=4)
        .map(|r| {
            let [a, b] = sample_timer_config(r);
            format!("\"{r}\":[{a},{b}]")
        })
        .collect();
    format!(
        "{{\"CYCLES_PER_BIT\":{CYCLES_PER_BIT},\"CONVST_DELAY_CYCLES\":{CONVST_DELAY_CYCLES},\
         \"CONVST_HIGH_CYCLES\":{CONVST_HIGH_CYCLES},\"CONVST_IRQ\":{CONVST_IRQ},\
         \"FRAMING_ERROR\":{FRAMING_ERROR},\"SYS_CYCLES_PER_FRAME\":{SYS_CYCLES_PER_FRAME},\
         \"sample_timer_config\":{{{}}},\
         \"pio_divider\":{{\"25000000\":{},\"12500000\":{}}}}}",
        timer.join(","),
        pio_divider(25_000_000),
        pio_divider(12_500_000),
    )
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [] => println!("{}", words_json()),
        [flag] if flag == "--config" => println!("{}", config_json()),
        _ => {
            eprintln!("usage: pio_words [--config]");
            std::process::exit(2);
        }
    }
}
