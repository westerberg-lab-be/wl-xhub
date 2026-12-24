"""firmware/hub/src/main.rs's pin set-up, read as text: no host test runs that file, so this holds each pin's
set-up to the table below (hardware review 7, M-1).

What is held: every net of the pin map that the firmware uses is set up once, by the exact chain of calls given here
(its pull, its function, its starting level), and what is set up is exactly the pin map less `UNUSED`. What is not: that
the HAL and the chip then do what the call says, which only the bench shows (docs/bring-up.md, 2.16 and 5.6)."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "firmware/hub/src/main.rs"
GPIO = tomllib.loads((ROOT / "hardware/hub/pinmap.toml").read_text(encoding="utf-8"))["gpio"]

PIO = ".into_pull_type::<PullNone>().into_function::<FunctionPio{}>()"
OUT = ".into_push_pull_output_in_state(PinState::{})"
FLOATING = ".into_floating_input()"
SETUP = {
    # Inputs a PIO block reads, never with a pull. The booth's five: with a pull-up, or left out, a fault line that a
    # comparator does not drive would read as a level of the chip's making.
    "TICK_RX": PIO.format(0),
    **{net: PIO.format(1) for net in ("ADC_DOUTA", "ADC_DOUTB", "BUTTON_FAULT_N", "BUTTON_N", "LEVER_PRESENT_N",
                                      "BUTTON_PRESENT_N", "BOOTH_FAULT_N")},
    "LINK_TX": ".into_function::<FunctionPio1>()",
    # Outputs, and the level each starts at. EXP_CONVST is held low: nothing on the expansion header converts (XH-061).
    **{net: OUT.format("Low") for net in ("STATUS_LED", "EXP_CONVST", "EXP_SCLK", "ADC_RESET", "CONVST")},
    **{net: OUT.format("High") for net in ("ADC_CS", "ADC_SCLK")},
    # Plain inputs, and the chip's own ADC's.
    **{net: FLOATING for net in ("ADC_BUSY", "ADC_FRSTDATA", "USB_PRESENT", "AMB_FAULT_N")},
    **{net: FLOATING + ".into_dyn_pin()" for net in ("BAY_A_SENSE", "BAY_B_SENSE", "MIC1_PH_I", "MIC2_PH_I")},
    # Open drain, against the board's pull-ups (`InOutPin`).
    "I2C_SDA": ".into_pull_type::<PullNone>()",
    "I2C_SCL": ".into_pull_type::<PullNone>()",
}
UNUSED = {"EXP_MISO", "EXP_CS", "EXP_MOSI"}  # the expansion header's: no board uses them, left at the chip's reset state
# After the start-up check, the ADC's lines go to the PIO blocks by the names they were given.
HANDED_OVER = ("let _convst = convst.into_function::<FunctionPio0>();", "let _cs = cs.into_function::<FunctionPio1>();",
               "let _sclk = sclk.into_function::<FunctionPio1>();", "let _busy = busy.into_function::<FunctionPio1>();")


def code(text: str) -> str:
    """The source without its line comments and without white space."""
    return re.sub(r"\s+", "", re.sub(r"//.*", "", text))


def setups(text: str) -> list[tuple[str, str]]:
    """(net, the chain of calls after it) of every `hub_gpio!(pins, NET)`."""
    return re.findall(r"hub_gpio!\(pins,(\w+)\)((?:\.\w+(?:::<\w+>)?\([\w:]*\))*)", code(text))


def test_every_pin_is_set_up_once_as_the_table_says():
    found = setups(MAIN.read_text(encoding="utf-8"))
    assert sorted(found) == sorted((net, "".join(chain.split())) for net, chain in SETUP.items())


def test_the_table_and_the_pin_map_hold_the_same_nets():
    assert SETUP.keys() | UNUSED == GPIO.keys() and not SETUP.keys() & UNUSED


def test_nothing_reaches_a_pin_another_way():
    """No pin taken from `pins` without the macro, the held outputs never driven again, the ADC's lines handed over."""
    text = code(MAIN.read_text(encoding="utf-8"))
    assert not re.search(r"\bpins\.gpio\d", text)
    assert [text.count(n) for n in ("_exp_convst", "_led")] == [1, 1]
    for line in HANDED_OVER:
        assert text.count("".join(line.split())) == 1, line
