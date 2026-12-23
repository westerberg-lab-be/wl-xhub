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


def _button_corners(spread: float = 0.0, offset_v: float = 0.0):
    """(pull-up, series, across, the shares of +3V3 at BUTTON_V18, V12 and V78) at every corner of the drawn parts' `spread`
    and the comparators' offset."""
    parts = [_ohms(v) for v in (sheet_booth.BUTTON_PULLUP, sheet_booth.BUTTON_SERIES, sheet_booth.BUTTON_ACROSS,
                                *sheet_booth.BUTTON_STRING)]
    for corner in itertools.product(sorted({1 - spread, 1 + spread}), repeat=len(parts)):
        pull, series, across, *s = (v * c for v, c in zip(parts, corner))
        for off in {-offset_v / 3.3, offset_v / 3.3}:
            yield pull, series, across, *(sum(s[i:]) / sum(s) + off for i in (3, 2, 1))


def _button_reads(film: float = float("inf"), held: bool = False, corroded: float = 0.0, joint: float = 0.0,
                  to: tuple = (0.0, float("inf")), **worst) -> set:
    """What the hub reads, over the corners: the contact normally closed (closed at rest), `film` ohm from the button's wire
    to ground, `corroded` ohm in the contact, `joint` ohm in the wire, and `to` = (volts, ohm) another wire on it."""
    out = set()
    for pull, series, across, v18, v12, v78 in _button_corners(**worst):
        contact = across if held else 1 / (1 / across + 1 / max(corroded, 1e-3))
        volts, through = to
        loop = 1 / (joint + series + contact)
        share = (1 / pull + volts / 3.3 / through) / (1 / pull + loop + 1 / film + 1 / through)
        out.add("not measured" if not v18 <= share <= v78 else "pressed" if share > v12 else "released")
    return out


WORST = {"spread": 0.015, "offset_v": 0.002}  # 1 % parts, taken as 1.5 % with drift, and 2 mV (SNOSDA3H p.9)


def test_a_film_to_ground_is_never_a_press():
    """(The PI's choice of 2026-12-23, docs/asks/button-contact.md; ARITH from the values drawn.) At rest: 550 ohm to 3.3 kohm,
    which once read as a press, and anything drier, is rest; wetter is not measured; and no film is a press, at any corner."""
    assert _button_reads() == {"released"} and _button_reads(held=True) == {"pressed"}
    assert _button_reads(**WORST) == {"released"} and _button_reads(held=True, **WORST) == {"pressed"}
    films = np.geomspace(1, 1e6, 400)
    for film in films:
        want = {"released"} if film >= 550 else {"not measured"} if film <= 540 else {"released", "not measured"}
        assert _button_reads(film) <= want, film
        assert "pressed" not in _button_reads(film, **WORST), film
    assert _button_reads(610, **WORST) == _button_reads(3300, **WORST) == {"released"}


def test_what_the_normally_closed_button_still_gets_wrong():
    """The limits design section 5.6, parts.md and the runbook state (ARITH), and that each says them."""
    # A film hides a real press: 330 ohm to 3.3 kohm reads as rest, less as not measured.
    assert _button_reads(325, held=True) == {"not measured"} and _button_reads(3320, held=True) == {"pressed"}
    assert all(_button_reads(f, held=True) == {"released"} for f in (335, 1000, 3000, 3280))
    assert _button_reads(3600, held=True, **WORST) == {"pressed"} and _button_reads(305, held=True, **WORST) == {"not measured"}
    # A contact that closes badly is a steady press, from about 2 kohm to never closing; so is a joint of 1.5 to 14.7 kohm.
    assert _button_reads(corroded=1900) == {"released"}
    assert all(_button_reads(corroded=c) == {"pressed"} for c in (2000, 1e4, 1e9))
    assert _button_reads(joint=1450) == {"released"} and _button_reads(joint=15_000) == {"not measured"}
    assert _button_reads(joint=1500) == _button_reads(joint=14_600) == {"pressed"}
    # The button's wire on the lever's position wire: a false press with the lever at 33 to 58 %; on its 5 V, a film of 0.55 to 2.2 kohm.
    lever = {pc: _button_reads(to=(4.97 * pc / 100, 0.01)) for pc in (10, 32, 34, 50, 58, 59, 80)}
    assert [pc for pc, r in lever.items() if r == {"pressed"}] == [34, 50, 58], lever
    assert lever[10] == lever[32] == {"released"} and lever[59] == lever[80] == {"not measured"}
    fives = {ohm: _button_reads(to=(4.97, ohm)) for ohm in (500, 560, 1000, 2190, 2230)}
    assert [ohm for ohm, r in fives.items() if r == {"pressed"}] == [560, 1000, 2190], fives
    for name in ("docs/hardware/parts.md", "docs/bring-up.md", "docs/superpowers/specs/2026-12-19-wl-xhub-design.md",
                 "docs/asks/button-contact.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").replace("Ω", "ohm").replace("kOhm", "kohm").split())
        for figure in ("330 ohm", "3.3 kohm", "33 to 58 %", "2 kohm", "steady press"):
            assert figure in text, (name, figure)


def test_the_runbooks_table_of_leaks_is_what_the_circuit_gives():
    """docs/bring-up.md step 5.13, row by row, the lever's 1 kohm potentiometer as what stands behind its wire (ARITH)."""
    text = (ROOT / "docs/bring-up.md").read_text(encoding="utf-8").split("**5.13 ")[1].split("\n---")[0]
    rows = re.findall(r"^  \| ([^|]*) \| ([^|]*) \| ([^|]*) \|$", text, re.M)[1:]

    def pot(pc):
        return {"to": (4.97 * pc / 100, 1000 * pc / 100 * (1 - pc / 100))}

    want = {"150 Ω to 3": {"film": 150}, "1 kΩ to 3": {"film": 1000}, "3 kΩ to 3": {"film": 3000}, "6.8 kΩ to 3": {"film": 6800},
            "1 kΩ to 6": {"to": (4.97, 1000)}, "wire 2 opened, 2.2 kΩ across the break": {"joint": 2200},
            **{f"short to 9, lever at {pc} %": pot(pc) for pc in (10, 50, 80)}}
    assert [r[0] for r in rows] == list(want)
    for name, up, down in rows:
        for cell, held in ((up, False), (down, True)):
            if cell != "-":
                (reads,) = _button_reads(held=held, **want[name])
                assert cell.replace("*", "").startswith(reads), (name, held, reads)
                assert cell.startswith("**") == (reads == ("released" if held else "pressed")), (name, held)


def test_each_booth_socket_carries_one_input():
    """(The PI's two sockets, 2026-12-23.) parts.md's "One header feeds both" table sends every wired pin of J901 to exactly one
    socket, the button's three to one and the lever's five to the other, by the signals of J901's own pin-out table."""
    text = PARTS_MD.read_text(encoding="utf-8")
    rows = [[c.strip() for c in line.strip("|").split("|")] for line in
            text.split("| J901 | Signal |")[1].split("\n\n")[0].splitlines()[2:]]
    pinout = {c[0].strip(): c[1].strip() for c in (line.strip("|").split("|") for line in
              text.split("#### Booth connector pinout")[1].split("\n\n")[1].splitlines()[2:])}
    assert {pin: signal for pin, signal, *_ in rows} == {p: s for p, s in pinout.items() if s != "spare"}
    for _, signal, button, lever in rows:
        assert (button == "-") == signal.startswith("lever") and (lever == "-") == signal.startswith("button"), signal
    used = [c for row in rows for c in (row[2],) if c != "-"]
    assert sorted(used) == ["1", "3", "4"]
    lever = [n for row in rows for n in re.findall(r"\d+", row[3])]
    assert len(lever) == len(set(lever)) and max(map(int, lever)) <= 12, lever
