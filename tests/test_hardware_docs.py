"""The hardware's written record against what computes it (Task 12), with no KiCad needed.

- The A1 noise budget (`tools/a1_noise_budget.py`) stays within A1's 2.8 uV, and
  docs/hardware/parts.md quotes the tool's output as it is today, not as it once was.
- The generator files copied from wl-sync (the plan's Call 17) are wl-sync's, byte for byte, below
  their headers: a fix belongs upstream first.
- The front ends' responses (`tools/frontend_response.py`, Task 13) meet what design sections 5 and 6
  ask, from the values the generator draws, and parts.md quotes them as computed.
"""

from __future__ import annotations

import hashlib
import itertools
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "hardware" / "gen")]

import a1_noise_budget  # noqa: E402
import frontend_response as fe  # noqa: E402
import numpy as np  # noqa: E402
import sheet_booth  # noqa: E402

PARTS_MD = ROOT / "docs" / "hardware" / "parts.md"
HEADER_LINES = 12

# sha256 of each file at wl-sync a49ee29aa32b450192996dac60505ea4941e5253 (wl.yaml, forked_from),
# read with `git show <commit>:hardware/gen/<file>` on 2026-12-19.
COPIED = {
    "kicad_sch.py": "dbe1ca856e5f496a76b596248e9e86128e1300c91afd3101fbf97b81b4469b99",
    "kicad_pcb.py": "9fda8f25959c72e65f7055c02c50c35e61fe44ad3b9f12f742587e84033370c9",
    "export_fab.py": "b1bc061fc759eceae9b2991671ae32d9c3c289570add648fe978294f8d3d4d7a",
    "silk_art.py": "56ae0607a33cc5067ce4d9434097b31f0f9027e681a80b906be8cc12f66cd33d",
}
# sha256 of wl-shook's at 649a59d1e23b1509ffcd0c3348b021036482e815 (wl.yaml, forked_from), read the
# same way on 2026-12-19 (Task 15).
COPIED_FROM_SHOOK = {
    "board_schematic_diff.py": "3a3aaf0d250abea73fb034ed8b467d249b6513aaa5a4699d0ebaa26191a347cd",
}


def test_a1_budget_is_within_the_limit():
    b = a1_noise_budget.budget()
    worst = max(b["total_min_noeq"], b["total_min_eq"])
    assert 0 < worst <= a1_noise_budget.LIMIT_V, f"{worst * 1e6:.3f} uV against 2.8 uV: it goes to the PI"
    assert a1_noise_budget.LIMIT_V == 2.8e-6
    assert a1_noise_budget.main() == 0


def test_parts_md_quotes_the_budget_as_computed():
    text = PARTS_MD.read_text(encoding="utf-8")
    lines = a1_noise_budget.report(a1_noise_budget.budget())
    assert len(lines) == 8
    missing = [line for line in lines if line not in text.splitlines()]
    assert not missing, f"parts.md does not quote: {missing}"


def test_copied_generators_are_wl_syncs():
    for origin, copied in ((b"wl-sync", COPIED), (b"wl-shook", COPIED_FROM_SHOOK)):
        for name, digest in copied.items():
            lines = (ROOT / "hardware" / "gen" / name).read_bytes().splitlines(keepends=True)
            assert lines[0].startswith(b"# Copied from " + origin + b" "), name
            body = b"".join(lines[HEADER_LINES:])
            assert hashlib.sha256(body).hexdigest() == digest, name


def test_parts_md_quotes_the_front_ends_as_computed():
    text = PARTS_MD.read_text(encoding="utf-8").splitlines()
    missing = [line for line in fe.report() if line not in text]
    assert not missing, f"parts.md does not quote: {missing}"


def test_the_front_ends_meet_the_design():
    # Mics: the analog path alone is at least 60 dB down where R = 3's images fold onto 0-20 kHz
    # (design section 6), and the stage itself keeps the band (the FIR takes the ADC's droop, XH-020).
    assert fe.db(fe.mic_path(np.array([130_000.0])))[0] <= -60
    assert abs(fe.mic_gain() / 34 - 1) <= 0.02
    # Joystick and lever: one frame of group delay at most, from the ADC's filter alone (design 5.3).
    assert fe.group_delay(fe.joystick_path, 10.0) <= fe.GROUP_DELAY_BOUND_S
    # Shook: first order near 1 kHz (design 5.2).
    assert 800 <= 1 / (2 * np.pi * fe.value(fe.sheet_analog.SHOOK_R) * fe.value(fe.sheet_analog.SHOOK_C)) <= 1300
    # Photodiodes: hub and board within 1 dB at 10 kHz at the worst corner (Task 13's ruling), and the
    # hub no higher than +0.5 dB there at any corner.
    lo, hi = fe.pd_corners(10_000.0)
    assert lo + fe.BOARD_PD_10K_DB["worst"] >= fe.PD_TARGET_DB
    assert hi <= 0.5


def test_parts_md_quotes_the_usb_pair_as_computed():
    """The USB pair's impedance on the hub's six-layer build (Task 15c, XH-041), as parts.md quotes it."""
    import usb_impedance
    text = PARTS_MD.read_text(encoding="utf-8")
    missing = [line for line in usb_impedance.report() if f"    {line}" not in text.splitlines()]
    assert not missing, f"parts.md does not quote: {missing}"
    assert 80 <= usb_impedance.usb_pair()["zdiff"] <= 100


def _ohms(value: str) -> float:
    return float(value[:-1]) * 1000 if value.endswith("k") else float(value)


def _leak_edges(string=sheet_booth.BUTTON_STRING, spread: float = 0.0, offset_v: float = 0.0):
    """The leaks from the button's wire to ground between which the released button reads pressed: (the least, the
    greatest) of the lower edge and of the upper, over every corner of the parts' `spread` and the offset."""
    parts = [_ohms(v) for v in (sheet_booth.BUTTON_PULLUP, sheet_booth.BUTTON_SERIES, sheet_booth.BUTTON_ACROSS, *string)]
    lower, upper = [], []
    for corner in itertools.product(sorted({1 - spread, 1 + spread}), repeat=len(parts)):
        pull, series, across, *s = (v * c for v, c in zip(parts, corner))
        for off in {-offset_v / 3.3, offset_v / 3.3}:
            for edges, k in ((lower, s[3] / sum(s) + off), (upper, (s[2] + s[3]) / sum(s) + off)):
                edges.append(1 / (1 / (pull * k / (1 - k)) - 1 / (series + across)))
    return (min(lower), max(lower)), (min(upper), max(upper))


def test_the_buttons_leak_range_is_what_the_documents_say():
    """330 ohm to 3.3 kOhm, 305 ohm to 3.6 kOhm at the worst (hardware review 7, I-1): ARITH from the values drawn."""
    (low, _), (high, _) = _leak_edges()
    assert round(low, -1) == 330 and round(high, -2) == 3300
    (low, _), (_, high) = _leak_edges(spread=0.015, offset_v=0.002)
    assert 305 <= low <= 315 and 3500 <= high <= 3600
    for name in ("docs/hardware/parts.md", "docs/bring-up.md", "docs/superpowers/specs/2026-12-19-wl-xhub-design.md",
                 "docs/asks/button-contact.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").replace("Ω", "ohm").replace("kOhm", "kohm").split())
        for figure in ("330 ohm", "3.3 kohm", "305 ohm", "3.6 kohm"):
            assert figure in text, (name, figure)
        for old in ("314 ohm to 2.2", "0.3 to 2.2"):
            assert old not in text, (name, old)


def test_the_narrower_window_of_button_contact_md():
    """Its option (b): R907 to R910 as 1.24k, 5.76k, 1.0k, 2.0k (ARITH)."""
    window = ("1.24k", "5.76k", "1.0k", "2.0k")
    (low, _), (high, _) = _leak_edges(window)
    assert round(low, -1) == 600 and round(high, -2) == 1100
    (low, _), (_, high) = _leak_edges(window, spread=0.015, offset_v=0.002)
    assert 560 <= low <= 570 and 1160 <= high <= 1180


def test_the_patch_in_button_contact_md_still_applies():
    """It is offered as exact, so it must stay so until the choice is made; then this test goes with the patch."""
    page = (ROOT / "docs/asks/button-contact.md").read_text(encoding="utf-8")
    [patch] = re.findall(r"^```diff\n(.*?)^```$", page, re.M | re.S)
    done = subprocess.run(["git", "apply", "--check", "-"], input=patch, cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
