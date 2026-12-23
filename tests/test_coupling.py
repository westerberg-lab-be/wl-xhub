"""No noisy trace runs beside a sensitive one (Task 15j, hardware review 5's I-1).

The limits are board_rules.py's (COUPLE_MM, NOISY, SENSITIVE), the measuring is coupling.py's. Every
re-route before this check put some new pair side by side, found only by a reader.
"""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "hardware" / "gen"))
sys.path.insert(0, str(ROOT / "tests"))

import board_rules  # noqa: E402
import coupling  # noqa: E402
import test_layout  # noqa: E402

OLD = ROOT / "tests" / "fixtures" / "coupling-review-5.json"


def _b(tracks, vias=(), zones=()):
    return {"tracks": list(tracks), "vias": list(vias), "zones": list(zones)}


def _t(net, layer, y, x0=0.0, x1=10.0, w=0.15):
    return (net, layer, w, (x0, y), (x1, y))


def test_no_noisy_trace_runs_beside_a_sensitive_one():
    found = coupling.findings(test_layout.board("hub"))
    assert not found, "\n".join(found)


def test_the_check_finds_what_review_5_found():
    """On the board the review read, the check names the two pairs the review found by eye."""
    old = json.loads(OLD.read_text())
    found = coupling.findings(_b(old["tracks"], old["vias"]))
    for pair in ("PD1_CMP (comparator inputs) beside CONVST", "PD2_CMP (comparator inputs) beside ADC_FRSTDATA"):
        assert any(f.startswith(pair) for f in found), (pair, found)


@pytest.mark.parametrize("gap, length, hit", [(0.45, 10.0, True), (0.55, 10.0, False), (0.2, 0.4, False),
                                              (0.2, 0.6, True)])
def test_spacing_and_length_both_count(gap, length, hit):
    """The comparator inputs' 0.5 mm of spacing and 0.5 mm of run, either side of each limit."""
    b = _b([_t("PD1_CMP", "In2.Cu", 0.0, 4.0, 4.0 + length), _t("CONVST", "In2.Cu", gap + 0.15)])
    assert bool(coupling.findings(b)) == hit


def test_a_plane_between_two_layers_shields_them():
    tracks = [_t("PD1_CMP", "F.Cu", 0.0), _t("CONVST", "In2.Cu", 0.0)]
    plane = np.array([(-5.0, -5.0), (15.0, -5.0), (15.0, 5.0), (-5.0, 5.0)])
    assert "no plane between" in coupling.findings(_b(tracks))[0]
    assert not coupling.findings(_b(tracks, zones=[{"net": "AGND", "fill": [("In1.Cu", plane)]}]))
    # the plane of the other pair of layers does not help, and a gap of 1 mm in the right one does harm
    assert coupling.findings(_b(tracks, zones=[{"net": "AGND", "fill": [("In4.Cu", plane)]}]))
    left, right = plane.copy(), plane.copy()
    left[left[:, 0] > 0, 0], right[right[:, 0] < 0, 0] = 5.0, 6.0
    split = _b(tracks, zones=[{"net": n, "fill": [("In1.Cu", p)]} for n, p in (("AGND", left), ("GND", right))])
    assert "1.0 mm nearer" in coupling.findings(split)[0]


def test_vias_and_fills_count_as_the_noisy_net():
    via = [{"net": "CONVST", "x": 5.0, "y": 0.5, "d": 0.6}]
    assert coupling.findings(_b([_t("PD2_CMP", "B.Cu", 0.0)], via))
    fill = np.array([(2.0, 0.3), (8.0, 0.3), (8.0, 2.0), (2.0, 2.0)])
    assert coupling.findings(_b([_t("MIC1_INP", "F.Cu", 0.0)], zones=[{"net": "+14V", "fill": [("F.Cu", fill)]}]))


def test_every_listed_net_is_on_the_board():
    """A renamed net would leave the check looking at nothing."""
    b = test_layout.board("hub")
    nets = {p["net"] for f in b["fps"].values() for p in f["pads"]}
    listed = set(board_rules.noisy_nets("hub")) | {n for ns, _ in board_rules.SENSITIVE["hub"].values() for n in ns}
    assert listed <= nets, sorted(listed - nets)


def test_drc_and_the_router_hold_the_same_spacing():
    """Every sensitive net but the senses' MCU halves (COUPLE_NO_DRC) stands in a clearance rule of COUPLE_MM
    in the board's own rule file, against every noisy net."""
    text = (ROOT / "hardware" / "hub" / "hub.kicad_dru").read_text()
    rules = [r for r in text.split("(rule ") if r.startswith('"noise off the ')]
    assert rules and all(f"(constraint clearance (min {board_rules.COUPLE_MM}mm))" in r for r in rules)
    for nets, _ in board_rules.SENSITIVE["hub"].values():
        for a in set(nets) - set(board_rules.COUPLE_NO_DRC):
            for z in board_rules.noisy_nets("hub"):
                held = any(f"A.NetName == '{a}'" in r and f"B.NetName == '{z}'" in r for r in rules)
                assert held or (a, z) in board_rules.COUPLE_ALLOWED, (a, z)
