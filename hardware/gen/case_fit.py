#!/usr/bin/env python3
"""The hub's front connectors in its case (case design section 5 and 6): each one's height from its
maker's drawing, so the panel's cut-outs and the standoffs come from one place.

Heights are in mm above the bottom cover's inside face. Everything here is ARITH from the drawings
named; the case's own figures are to be confirmed on the case received (XH-084).

    python3 hardware/gen/case_fit.py      # the table of the case design's section 6
"""

from __future__ import annotations

from dataclasses import dataclass

# The standoffs, bottom cover to the board's underside: a stock length of both parts, WE 970170365
# (WA-SPAII, polyamide, M3, 17.0 +-0.1 mm, 6 mm across flats; data sheet rev 001.003, 2023-09-28)
# under H1 to H3 and WE 970170321 (WA-SSTII, zinc-plated steel, M3, 17 mm, 5.5 mm across flats; rev
# 001.003, 2022-06-01) under H301. Both read 2026-12-23.
STANDOFF = 17.0
BOARD = 1.55  # finished, gen_pcb.HUB_STACKUP

# The opening between the front panel's two support frames (Takachi AUPE66-36-16, sheet 5: "Max dim.
# 302 +-0.5 x 32.6 +-0.3", centered on the panel; the case is 59 mm high inside, sheet 2).
OPENING_CENTER = 59.0 / 2
OPENING = 32.6
OPENING_TOL = 0.3
# The least room a body needs to an edge of the opening: its drawing's tolerance, the board's and the
# standoff's [call].
CLEAR = 1.0


@dataclass(frozen=True)
class Front:
    """One connector: `axis` and `top` above the board's top face, `below` its pins' reach under it."""

    axis: float
    top: float
    below: float  # pins, below the body's seat
    cutout: str
    source: str


FRONT = {
    # The body stands on the board: 12.5 mm from its underside to the axis and 12.5 to its top. The 3.6
    # mm of the same view is the pins' length below the body.
    "NC3FAAH2": Front(12.5, 25.0, 3.6, "Ø22 with the PUSH tab's notch, two Ø3.2 at ±9.9 mm", "Neutrik ST-NC3FAAH2 index B, 17.11.08"),
    "B6252HB-NPP3G-50": Front(8.18, 15.6, 4.1, "Ø12.83, flat 11.7",
                              "Amphenol RF 31-5431 rev L, 2012-10-02, the drawn equivalent (XH-031)"),
    "RJHSE5380": Front(6.73, 15.5, 3.18, "body-sized (XH-039)",
                       "KiCad's STEP model: 13.46 body, its springs to 15.5; no drawing read, UNVERIFIED"),
    "AFBR-2624Z": Front(4.2, 7.6, 3.8, "the port's outline", "Broadcom AV02-4369EN p.3"),
    "AFBR-1624Z": Front(4.2, 7.6, 3.8, "the port's outline", "Broadcom AV02-4369EN p.3"),
    "HFBR-1414TZ": Front(5.1, 10.2, 3.6, "3/8-32 UNEF barrel", "Broadcom AV02-0176EN p.10"),
}


# The XLR's PUSH tab (Neutrik ST-NC3FAAH2 index B, read 2026-12-23): not dimensioned, so scaled from the
# drawing's own 19.5 mm. It stands wholly in front of the panel and higher than the Ø22 hole reaches, and
# the panel goes on from the front, over it: hence a notch above the hole (hardware review 5's I-3).
TAB_TOP = 16.64  # above the axis
TAB_WIDTH = 10.0
TAB_FORWARD = 6.83  # its front, before the panel's rear face
XLR_HOLE = 22.0
NOTCH_WIDTH, NOTCH_TOP = 12.0, 17.5  # centered on the axis; its top above the axis [call]
NOTCH_CLEAR = 0.8  # the least room round the tab: more than 1:3 scaling and the drawing's ISO 2768-m can hide
PANEL_HIGH = 53.0  # centered on the case, like the opening


def notch_faults() -> list[str]:
    """What stops the panel from going on over the XLRs from the front, or leaves it too weak."""
    axis = board_top() + FRONT["NC3FAAH2"].axis
    out = []
    if NOTCH_TOP - TAB_TOP < NOTCH_CLEAR or (NOTCH_WIDTH - TAB_WIDTH) / 2 < NOTCH_CLEAR:
        out.append("the PUSH tab does not pass its notch")
    if OPENING_CENTER + PANEL_HIGH / 2 - (axis + NOTCH_TOP) < 5.0:
        out.append("less than 5 mm of panel left above the notch")
    if 9.9 - 3.2 / 2 - NOTCH_WIDTH / 2 < 2.0:
        out.append("less than 2 mm between the notch and the XLR's screw hole")
    return out


def tab_over_opening() -> float:
    """How far the tab's top stands above the frames' opening at its smallest, the board let down until the
    XLR's pins touch the opening's lower edge: what a tilt must win as the board goes in."""
    lo, hi = opening()
    pins = board_top() - FRONT["NC3FAAH2"].below
    return board_top() + FRONT["NC3FAAH2"].axis + TAB_TOP - (pins - lo) - hi


def board_top(standoff: float = STANDOFF) -> float:
    return standoff + BOARD


def opening() -> tuple[float, float]:
    """The opening's lower and upper edges, at its smallest."""
    half = (OPENING - OPENING_TOL) / 2
    return OPENING_CENTER - half, OPENING_CENTER + half


def spans(standoff: float = STANDOFF) -> dict[str, tuple[float, float, float]]:
    """Each connector's (body bottom, axis, body top) in the case."""
    z = board_top(standoff)
    return {name: (z, z + c.axis, z + c.top) for name, c in FRONT.items()}


def faults(standoff: float = STANDOFF) -> list[str]:
    """What does not pass the opening with CLEAR to spare: each body, and the pins under the board."""
    lo, hi = opening()
    out = []
    for name, (_, _, top) in spans(standoff).items():
        if top > hi - CLEAR:
            out.append(f"{name}: top at {top:.2f} mm, {hi - top:.2f} mm under the opening's edge at {hi:.2f}")
        pins = standoff + min(0.0, BOARD - FRONT[name].below)
        if pins < lo:
            out.append(f"{name}: pins at {pins:.2f} mm, below the opening's edge at {lo:.2f}")
    return out


def table(standoff: float = STANDOFF) -> list[str]:
    rows = ["| Connector | Axis | Body, bottom to top | Cut-out | Drawing |", "|---|---|---|---|---|"]
    for name, (lo, axis, hi) in spans(standoff).items():
        c = FRONT[name]
        rows.append(f"| {name} | {axis:.2f} | {lo:.2f} to {hi:.2f} | {c.cutout} | {c.source} |")
    return rows


if __name__ == "__main__":
    print("\n".join(table()))
    print("\n".join(faults() + notch_faults()) or "every connector passes the opening")
