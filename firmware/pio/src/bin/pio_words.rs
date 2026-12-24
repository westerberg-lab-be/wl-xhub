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
//! With `--standin` it prints the bench stand-in's programs the same way (`xmultitap_pio::standin`),
//! each with `"public"`, its public labels' addresses (edge_stamp's two entry points).
//!
//! With `--config` it prints instead the constants the firmware configures the state machines
//! with, the stand-in's under `"standin"`, so the tests run the programs as the firmware will;
//! under `"adc"` the readout's, with the hub's R (`xmultitap_core::fir::R`, the one place it is set).

use std::fmt::Write as _;

use xmultitap_pio::standin::{
    self, EDGE_FIRST_LOOK_A, EDGE_FIRST_LOOK_B, EDGE_LEVEL, INPUT_SYNC_CYCLES, TICK_FED,
    TICK_PERIOD_CYCLES, tick_start_cycle, tick_tx_gap,
};
use xmultitap_pio::{
    ADC_BUSY_INDEX, ADC_LEVELS_COUNT, ADC_READ_CYCLES, ADC_RECORD_WORDS, ADC_SCLK_CYCLES,
    CONVST_DELAY_CYCLES, CONVST_HIGH_CYCLES, CONVST_IRQ, CYCLES_PER_BIT, FRAMING_ERROR,
    SYS_CYCLES_PER_FRAME, pio_divider, programs, sample_timer_config,
};

/// Each program's public labels, by name: only edge_stamp has any.
fn public_json(name: &str) -> String {
    if name == "edge_stamp" {
        let (_, a, b) = standin::edge_stamp_with_entries();
        format!(",\"public\":{{\"entry_a\":{a},\"entry_b\":{b}}}")
    } else {
        String::new()
    }
}

fn words_json(list: &[(&str, pio::Program<32>)], public: bool) -> String {
    let mut out = String::from("{");
    for (i, (name, program)) in list.iter().enumerate() {
        let words: Vec<String> = program.code.iter().map(|w| w.to_string()).collect();
        let origin = program.origin.map_or("null".to_string(), |o| o.to_string());
        let side_set = program.side_set;
        if i > 0 {
            out.push(',');
        }
        write!(
            out,
            "\"{name}\":{{\"words\":[{}],\"wrap_target\":{},\"wrap\":{},\
             \"side_set\":{{\"count\":{},\"optional\":{},\"pindirs\":{}}},\"origin\":{origin}{}}}",
            words.join(","),
            program.wrap.target,
            program.wrap.source,
            side_set.bits(),
            side_set.optional(),
            side_set.pindirs(),
            if public { public_json(name) } else { String::new() },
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
         \"pio_divider\":{{\"25000000\":{},\"12500000\":{}}},\
         \"adc\":{{\"BUSY_INDEX\":{ADC_BUSY_INDEX},\"LEVELS_COUNT\":{ADC_LEVELS_COUNT},\
         \"RECORD_WORDS\":{ADC_RECORD_WORDS},\"SCLK_CYCLES\":{ADC_SCLK_CYCLES},\
         \"READ_CYCLES\":{ADC_READ_CYCLES},\"R\":{}}},\"standin\":{}}}",
        timer.join(","),
        pio_divider(25_000_000),
        pio_divider(12_500_000),
        xmultitap_core::fir::R,
        standin_json(),
    )
}

fn standin_json() -> String {
    format!(
        "{{\"TICK_PERIOD_CYCLES\":{TICK_PERIOD_CYCLES},\"TICK_FED\":{TICK_FED},\
         \"tick_tx_gap\":{{\"1\":{},\"2\":{}}},\
         \"tick_start_cycle_0\":{{\"1\":{},\"2\":{}}},\
         \"EDGE_LEVEL\":{EDGE_LEVEL},\"EDGE_FIRST_LOOK_A\":{EDGE_FIRST_LOOK_A},\
         \"EDGE_FIRST_LOOK_B\":{EDGE_FIRST_LOOK_B},\"INPUT_SYNC_CYCLES\":{INPUT_SYNC_CYCLES}}}",
        tick_tx_gap(1),
        tick_tx_gap(2),
        tick_start_cycle(1, 0),
        tick_start_cycle(2, 0),
    )
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [] => println!("{}", words_json(&programs(), false)),
        [flag] if flag == "--standin" => println!("{}", words_json(&standin::programs(), true)),
        [flag] if flag == "--config" => println!("{}", config_json()),
        _ => {
            eprintln!("usage: pio_words [--standin | --config]");
            std::process::exit(2);
        }
    }
}
