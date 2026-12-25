"""The booth's switch bands and the air sensor's limits in the firmware (`firmware/core/src/climate.rs`)
against the board's own arithmetic (`tools/booth_inputs.py`), which follows the parts the generator draws."""

import re
from pathlib import Path

from tools import booth_inputs as b
from tools import linkref

SRC = (Path(__file__).parent.parent / "firmware/core/src/climate.rs").read_text()


def numbers(name: str) -> list[int]:
    return [int(x.replace("_", "")) for x in re.findall(r"-?\d[\d_]*", re.search(rf"const {name}: [^=]*=\s*(.*?);\n", SRC, re.S)[1])]


def bands() -> dict:
    text = re.search(r"const BANDS: [^=]*=\s*(.*?);\n", SRC, re.S)[1]
    return {s.lower(): (int(lo) / 100, int(hi) / 100) for s, lo, hi in re.findall(r"\(switch::(\w+), (\d+), (\d+)\)", text)}


def test_the_firmwares_bands_are_the_boards():
    assert bands() == b.BANDS


def test_every_corner_of_the_parts_is_inside_its_band():
    for name, (lo, hi) in b.corners().items():
        assert bands()[name][0] <= lo <= hi <= bands()[name][1], name


def test_the_humiditys_band_is_the_sensors_scale_and_a_hundredth():
    """0 %RH is a tenth of the supply and 100 %RH nine tenths (SNAS758A p.17): real air never leaves 9 to 91 %."""
    assert (b.rh_share(0), b.rh_share(100)) == (0.1, 0.9)
    assert numbers("RH_SHARE") == [9, 91]


def test_the_booths_temperatures_are_a_narrow_band_of_shares():
    assert numbers("PLAUSIBLE_CENTIC") == [0, 5000]
    assert (round(b.t_share(0), 3), round(b.t_share(50), 3)) == (0.306, 0.534)


def test_a_wet_cut_lead_can_read_as_a_sound_one():
    """What the firmware cannot see (its module's own words): a film across a cut lead, inside a band."""
    def seen(*ohm):
        return {b.state(r / (b.PULLUP + r)) for r in ohm}
    assert seen(2100.0, 3000.0, 3700.0) == {"open"}
    assert seen(360.0, 500.0, 610.0) == {"closed"}


def test_a_reserved_word_is_not_a_measurement():
    """No not-measured word of v1.3 is the 0 an older hub sends there."""
    lost = linkref.Climate(0, 0, -32768, -32768, 255, 255, (1, 1), (linkref.Switch(15, 1, 0, 255),) * 2)
    assert all(linkref.climate_word(lost, sub) for sub in linkref.CLIMATE_SUBS)
