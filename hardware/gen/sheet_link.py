"""Sheet "link": the board's ticks in on an AFBR-2624Z, the hub's frames out on an AFBR-1624Z (design
section 4), each supply filtered and each Data In held low as Broadcom's recommended circuit shows
(AV02-4369EN, Figure 2: 1 uH, 10 uF either side of it and 100 nF per supply; 4.7 kOhm from Data In to ground).

The housing pins go to the case net, "recommended to chassis GND" (p.6, note 3); the receiver's pin 4
to signal ground (note 4). Light on is logic 1 at the transmitter's input (note 1); the receiver's
output is low with no light (p.9, note 10), so the link idles lit and reads high at both ends.
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_power import test_point

TITLE = "link"
FILE = "link.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"
FILTER_L = "Inductor_SMD:L_0805_2012Metric"


def _supply(s: Sheet, rail: str, local: str, damped: bool) -> None:
    # On the hub, the inductor's rail end is 1 ohm from the rail (damping(), added last on the sheet)
    s.l("1u", f"{local}_IN" if damped else rail, local, FILTER_L)
    s.c("10u", local, "GND", C0805)
    s.c("100n", local, "GND", C0603)
    s.flag(local)


def receiver(s: Sheet, data: str, rail: str, local: str, housing: str, damped: bool = False) -> None:
    s.part("wl-xmultitap", "AFBR-2624Z", "AFBR-2624Z",
           {"1": data, "2": "GND", "3": local, "4": "GND", "5": housing, "8": housing},
           "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "U", {"MPN": "AFBR-2624Z"})
    _supply(s, rail, local, damped)


def transmitter(s: Sheet, data: str, rail: str, local: str, housing: str, damped: bool = False) -> None:
    s.part("wl-xmultitap", "AFBR-1624Z", "AFBR-1624Z",
           {"4": data, "1": local, "3": "GND", "2": None, "5": housing, "8": housing},
           "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "U", {"MPN": "AFBR-1624Z"})
    s.r("4.7k", data, "GND")
    _supply(s, rail, local, damped)


def build(s: Sheet) -> None:
    receiver(s, "TICK_RX", "+3V3", "LINK_VCCR", "CASE", damped=True)
    transmitter(s, "LINK_TX", "+3V3", "LINK_VCCT", "CASE", damped=True)
    s.note("Ticks in: AFBR-2624Z to GPIO2 (TICK_RX). Frames out: GPIO4 (LINK_TX) to AFBR-1624Z. 25 MBd, 8N1.")
    test_point(s, "TICK_RX")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    test_point(s, "LINK_TX")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    damping(s, "+3V3", "LINK_VCCR")
    damping(s, "+3V3", "LINK_VCCT")
    # Task 15g (hardware review 3, M-13): Figure 2's second 10 uF, on the inductor's supply side
    # (parts.md: "1 uH, 10 uF, 10 uF and 100 nF on each supply"); last, so no reference moves
    s.c("10u", "LINK_VCCR_IN", "GND", C0805)
    s.c("10u", "LINK_VCCT_IN", "GND", C0805)


def damping(s: Sheet, rail: str, local: str) -> None:
    """Task 15f (hardware review 2, N-24): 1 uH into 10 uF rings at 50 kHz with a Q near 100 on the
    capacitors' own ESR. 1 ohm in series makes it 1/R x sqrt(L/C) = 0.32, and drops 31 mV at the
    transmitter's 31 mA maximum (AV02-4369EN p.9). Last on the sheet, so no reference moves."""
    s.r("1", rail, f"{local}_IN")
