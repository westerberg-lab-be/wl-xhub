"""Sheet "link": the board's ticks in on an AFBR-2624Z, the hub's frames out on an AFBR-1624Z (design
section 4), each supply filtered and each Data In held low as Broadcom's recommended circuit shows
(AV02-4369EN, Figure 2: 1 uH, 10 uF and 100 nF per supply; 4.7 kOhm from Data In to ground).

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


def _supply(s: Sheet, rail: str, local: str) -> None:
    s.l("1u", rail, local, FILTER_L, {"Note": "inductor part UNVERIFIED (XH-023)"})
    s.c("10u", local, "GND", C0805)
    s.c("100n", local, "GND", C0603)
    s.flag(local)


def receiver(s: Sheet, data: str, rail: str, local: str, housing: str) -> None:
    s.part("wl-xhub", "AFBR-2624Z", "AFBR-2624Z",
           {"1": data, "2": "GND", "3": local, "4": "GND", "5": housing, "8": housing},
           "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "U", {"MPN": "AFBR-2624Z"})
    _supply(s, rail, local)


def transmitter(s: Sheet, data: str, rail: str, local: str, housing: str) -> None:
    s.part("wl-xhub", "AFBR-1624Z", "AFBR-1624Z",
           {"4": data, "1": local, "3": "GND", "2": None, "5": housing, "8": housing},
           "OptoDevice:Broadcom_AFBR-16xxZ_Horizontal", "U", {"MPN": "AFBR-1624Z"})
    s.r("4.7k", data, "GND")
    _supply(s, rail, local)


def build(s: Sheet) -> None:
    receiver(s, "TICK_RX", "+3V3", "LINK_VCCR", "CASE")
    transmitter(s, "LINK_TX", "+3V3", "LINK_VCCT", "CASE")
    s.note("Ticks in: AFBR-2624Z to GPIO2 (TICK_RX). Frames out: GPIO4 (LINK_TX) to AFBR-1624Z. 25 MBd, 8N1.")
    test_point(s, "TICK_RX")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    test_point(s, "LINK_TX")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
