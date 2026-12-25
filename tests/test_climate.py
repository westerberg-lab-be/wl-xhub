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


def test_the_shares_the_air_sensor_may_give():
    assert numbers("SHARE") == [round(v * 100) for v in b.VALID]


def test_a_cut_ground_wire_reads_as_an_implausible_heat():
    # Both outputs float to 0.45 to 0.8 of the supply: inside the shares, so only the range of a booth tells.
    lo, hi = numbers("PLAUSIBLE_CENTIC")
    assert (lo, hi) == (0, 5000)
    for share in (0.6, 0.7, 0.8, 0.95):
        assert b.VALID[0] < share <= b.VALID[1] and (share * 218.75 - 66.875) * 100 > hi
    assert (round(b.t_share(0), 3), round(b.t_share(50), 3)) == (0.306, 0.534)
    # The limit: at 0.45 it reads as air.
    assert lo < (0.45 * 218.75 - 66.875) * 100 < hi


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
