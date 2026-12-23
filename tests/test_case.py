"""The hub in its case (case design sections 5 and 6): what stands on the front passes the opening.

Hardware review 4's B-1: the design's text had put the XLR's axis 3.6 mm above the board, its pins'
length, and chosen 25 mm standoffs, on which its body stood 5.9 mm into the case's frame.
"""

import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "hardware" / "gen"))

import case_fit  # noqa: E402

DESIGN = REPO / "docs/superpowers/specs/2026-12-20-hub-case-design.md"
BOARD_FILE = REPO / "hardware/hub/hub.kicad_pcb"

# What each maker's drawing dimensions, above the board's top face (its body's seat), entered here apart
# from case_fit's own figures: (axis from the seat, body top from the seat), read 2026-12-23.
DRAWN = {
    "NC3FAAH2": (12.5, 12.5 + 12.5),  # ST-NC3FAAH2: 12.5 below the axis and 12.5 above; the pins 3.6 more
    "B6252HB-NPP3G-50": (8.18, 15.6),  # 31-5431: 8.18 seat to axis, 15.6 the body's height
    "RJHSE5380": (13.46 / 2, 15.5),  # KiCad's STEP model (XH-039)
    "AFBR-2624Z": (4.2, 7.6),
    "AFBR-1624Z": (4.2, 7.6),
    "HFBR-1414TZ": (5.1, 10.2),
}
OPENING = (59 / 2 - 32.3 / 2, 59 / 2 + 32.3 / 2)  # AUPE66-36-16 sheets 2 and 5: 59 inside, 32.6 +-0.3


def test_every_front_connector_has_its_height():
    """test_layout.PANEL's connectors, which it holds to the board's front edge."""
    from test_layout import PANEL, _mpn
    assert {_mpn(ref) for ref in PANEL["hub"]} == set(case_fit.FRONT) == set(DRAWN)


@pytest.mark.parametrize("mpn", sorted(DRAWN))
def test_front_connector_passes_the_case_opening(mpn):
    """Its body, from its drawing's figures on the chosen standoffs, is inside the opening."""
    axis, top = DRAWN[mpn]
    seat = case_fit.STANDOFF + 1.55
    assert seat >= OPENING[0], f"the board's top at {seat} mm is under the opening's edge at {OPENING[0]:.2f}"
    assert seat + top <= OPENING[1] - case_fit.CLEAR, f"{mpn}: top at {seat + top:.2f}, the edge at {OPENING[1]:.2f}"
    assert case_fit.spans()[mpn] == pytest.approx((seat, seat + axis, seat + top))


def test_nothing_faults_and_25_mm_does():
    assert case_fit.faults() == []
    assert [f.split(":")[0] for f in case_fit.faults(25.0)] == ["NC3FAAH2"]


def test_the_panel_goes_on_over_the_xlr_tab():
    """(Hardware review 5, I-3) The tab, 16.64 mm above the axis and 10 mm wide, passes the notch, which
    leaves panel above it; the Ø22 hole alone does not pass it; the design states the notch."""
    assert case_fit.notch_faults() == []
    assert case_fit.TAB_TOP > case_fit.XLR_HOLE / 2
    text = " ".join(DESIGN.read_text(encoding="utf-8").split())
    assert f"notch {case_fit.NOTCH_WIDTH:g} mm wide, its top {case_fit.NOTCH_TOP:g} mm above the axis" in text
    assert f"{case_fit.tab_over_opening():.1f} mm too high" in text


def test_the_board_is_as_thick_as_its_stackup():
    """1.504 mm drawn (copper and laminate), 1.55 finished as gen_pcb.HUB_STACKUP's source orders it, +-10 %."""
    text = BOARD_FILE.read_text()
    assert float(re.search(r"\(general\s+\(thickness ([\d.]+)\)", text).group(1)) == pytest.approx(case_fit.BOARD, rel=0.1)


def test_the_design_says_what_case_fit_says():
    """Section 6's table of heights is case_fit's, and no other standoff length is left in the text."""
    text = DESIGN.read_text()
    for row in case_fit.table():
        assert row in text, row
    assert set(re.findall(r"([\d.]+) mm standoffs", text)) == {f"{case_fit.STANDOFF:g}"}
