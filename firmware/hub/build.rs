//! The hub firmware's pins come from `hardware/hub/pinmap.toml`, the one file the schematic is held
//! to (`tests/test_schematic.py`), and from nowhere else: this script reads it and writes
//! `$OUT_DIR/pins.rs` (a constant per net, the ADC's input per link channel) and
//! `$OUT_DIR/pins_macro.rs` (`hub_gpio!`, the HAL's typed pin for a net). A net the firmware needs
//! that the map lacks, or a map the PIO programs cannot run on, fails the build here, naming it.
//!
//! `XMULTITAP_PINMAP` names another map: `tests/test_pio.py` (`test_pins_from_the_pinmap` and the two beside it)
//! builds with altered copies to see the build fail. On the Pico 2's target it also puts `memory.x` on the linker's path.

use std::collections::BTreeMap;
use std::fmt::Write as _;
use std::{env, fs, path::PathBuf};

use xmultitap_pio::{ADC_BUSY_INDEX, ADC_LEVELS_COUNT};

/// Every net the firmware drives or reads, and what for. The booth's five are the last five.
const NETS: &[(&str, &str)] = &[
    ("TICK_RX", "tick_rx's input and JMP pin"),
    ("CONVST", "tick_rx's and sample_timer's side-set pin"),
    ("LINK_TX", "link_tx's output"),
    ("ADC_CS", "adc's side-set base"),
    ("ADC_SCLK", "adc's second side-set pin"),
    ("ADC_DOUTA", "adc's IN base"),
    ("ADC_DOUTB", "adc's IN base + 1"),
    ("ADC_BUSY", "adc's WAIT pin; the start-up check"),
    ("ADC_RESET", "the ADC's reset, at start-up"),
    ("ADC_FRSTDATA", "the start-up check"),
    ("I2C_SDA", "the threshold DAC's and the ambient sensor's bus, open drain (xmultitap_fw::bus)"),
    ("I2C_SCL", "the same bus's clock"),
    ("USB_PRESENT", "sub-slot 8's USB bit"),
    ("STATUS_LED", "held off"),
    ("EXP_CONVST", "the expansion header's own conversion start, held low"),
    ("EXP_SCLK", "high while core 0 works, at J601 pin 3 (xmultitap_fw::busy)"),
    ("AMB_FAULT_N", "the ambient cable's supply"),
    ("BAY_A_SENSE", "bay A's voltage (ADC)"),
    ("BAY_B_SENSE", "bay B's voltage (ADC)"),
    ("MIC1_PH_I", "mic 1's phantom current (ADC)"),
    ("MIC2_PH_I", "mic 2's phantom current (ADC)"),
    ("BUTTON_N", "the booth's button, read by adc at each sample instant"),
    ("LEVER_PRESENT_N", "the lever plug's presence pin, read by adc"),
    ("BUTTON_PRESENT_N", "the button plug's presence pin, read by adc"),
    ("BUTTON_FAULT_N", "the button's fault line, read by adc"),
    ("BOOTH_FAULT_N", "the lever's fault line, read by adc"),
];

/// The RP2354A's bank 0: GPIO0-29 (RP2350 data sheet §9.4, Table 677).
const GPIO_MAX: i64 = 29;

fn fail(msg: String) -> ! {
    panic!("hardware/hub/pinmap.toml: {msg}");
}

fn main() {
    let manifest = PathBuf::from(env::var_os("CARGO_MANIFEST_DIR").expect("CARGO_MANIFEST_DIR"));
    let map_path = env::var_os("XMULTITAP_PINMAP")
        .map(PathBuf::from)
        .unwrap_or_else(|| manifest.join("../../hardware/hub/pinmap.toml"));
    println!("cargo:rerun-if-env-changed=XMULTITAP_PINMAP");
    println!("cargo:rerun-if-changed={}", map_path.display());
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=memory.x");

    let text = fs::read_to_string(&map_path).unwrap_or_else(|e| fail(format!("cannot read {}: {e}", map_path.display())));
    let map: toml::Table = text.parse().unwrap_or_else(|e| fail(format!("not TOML: {e}")));
    let gpio = map.get("gpio").and_then(|v| v.as_table()).unwrap_or_else(|| fail("no [gpio] table".into()));

    let mut pins: BTreeMap<&str, u8> = BTreeMap::new();
    for &(net, what) in NETS {
        let n = match gpio.get(net) {
            None => fail(format!("{net} is not in [gpio]: the firmware needs it ({what})")),
            Some(v) => v.as_integer().unwrap_or_else(|| fail(format!("{net} is not a GPIO number"))),
        };
        if !(0..=GPIO_MAX).contains(&n) {
            fail(format!("{net} = {n} is not one of the RP2354A's GPIO0-{GPIO_MAX}"));
        }
        pins.insert(net, n as u8);
    }
    let mut taken: BTreeMap<u8, &str> = BTreeMap::new();
    for (net, &n) in &pins {
        if let Some(other) = taken.insert(n, net) {
            fail(format!("{net} and {other} are both GPIO{n}"));
        }
    }

    // What the PIO programs assume of the pins (firmware/pio/*.pio).
    let p = |net: &str| pins[net] as i64;
    let need = |ok: bool, msg: &str| {
        if !ok {
            fail(msg.into());
        }
    };
    need(p("ADC_DOUTB") == p("ADC_DOUTA") + 1, "ADC_DOUTB must be the GPIO after ADC_DOUTA (adc reads both with one IN)");
    need(
        p("ADC_BUSY") == p("ADC_DOUTA") + ADC_BUSY_INDEX as i64,
        "ADC_BUSY must be ADC_DOUTA + ADC_BUSY_INDEX (adc's WAIT index)",
    );
    need(p("ADC_SCLK") == p("ADC_CS") + 1, "ADC_SCLK must be the GPIO after ADC_CS (adc's two side-set pins)");
    for &(net, _) in &NETS[NETS.len() - 5..] {
        let off = p(net) - p("ADC_DOUTA");
        need(
            (0..ADC_LEVELS_COUNT as i64).contains(&off),
            &format!("{net} must lie within ADC_DOUTA .. ADC_DOUTA + {} (adc reads the booth's pins there)", ADC_LEVELS_COUNT - 1),
        );
    }
    for net in ["BAY_A_SENSE", "BAY_B_SENSE", "MIC1_PH_I", "MIC2_PH_I"] {
        need((26..=29).contains(&p(net)), &format!("{net} must be one of GPIO26-29, the ADC inputs"));
    }
    // The firmware drives the two pins itself (xmultitap_fw::bus); they stay a pair the I2C block could take.
    // I2C0's SDA is on GPIO 4n and its SCL on 4n + 1 (RP2350 data sheet §9.4, Table 677).
    need(p("I2C_SDA") % 4 == 0 && p("I2C_SCL") % 4 == 1, "I2C_SDA, I2C_SCL must be an I2C0 pair (GPIO 4n, 4n + 1)");

    // The ADC's input for each link channel (design §6: every channel but 7, ambient light).
    let inputs = map
        .get("adc")
        .and_then(|v| v.get("input"))
        .and_then(|v| v.as_table())
        .unwrap_or_else(|| fail("no [adc.input] table".into()));
    let mut adc_input = [None::<u8>; 9];
    for ch in 0..adc_input.len() {
        if ch == 7 {
            if inputs.contains_key("7") {
                fail("channel 7 is the ambient sensor's, never the ADC's".into());
            }
            continue;
        }
        let v = inputs
            .get(&ch.to_string())
            .and_then(|v| v.as_integer())
            .unwrap_or_else(|| fail(format!("[adc.input] has no ADS8588S input for channel {ch}")));
        if !(1..=8).contains(&v) {
            fail(format!("channel {ch}'s ADC input {v} is not 1-8"));
        }
        if adc_input.iter().flatten().any(|&o| o as i64 == v) {
            fail(format!("ADC input {v} is given twice"));
        }
        adc_input[ch] = Some(v as u8);
    }

    let mut out = String::from(
        "// @generated by firmware/hub/build.rs from hardware/hub/pinmap.toml: do not edit.\n",
    );
    for &(net, what) in NETS {
        writeln!(out, "/// {what}.\npub const {net}: u8 = {};", pins[net]).unwrap();
    }
    writeln!(
        out,
        "/// The ADS8588S's input (1-8) for each link channel 0-8; `None` for channel 7, ambient light.\n\
         pub const ADC_INPUT: [Option<u8>; 9] = {adc_input:?};"
    )
    .unwrap();
    let mut mac = String::from(
        "// @generated by firmware/hub/build.rs from hardware/hub/pinmap.toml: do not edit.\n\
         /// The HAL's typed pin for a net of the pin map, from `Pins`.\nmacro_rules! hub_gpio {\n",
    );
    for &(net, _) in NETS {
        writeln!(mac, "    ($pins:expr, {net}) => {{ $pins.gpio{} }};", pins[net]).unwrap();
    }
    mac.push_str("}\n");

    let out_dir = PathBuf::from(env::var_os("OUT_DIR").expect("OUT_DIR"));
    fs::write(out_dir.join("pins.rs"), out).expect("pins.rs");
    fs::write(out_dir.join("pins_macro.rs"), mac).expect("pins_macro.rs");

    if env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("none") {
        fs::copy(manifest.join("memory.x"), out_dir.join("memory.x")).expect("memory.x");
        println!("cargo:rustc-link-search={}", out_dir.display());
        println!("cargo:rustc-link-arg-bins=--nmagic");
        println!("cargo:rustc-link-arg-bins=-Tlink.x");
    }
}
