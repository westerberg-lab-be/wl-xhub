"""The stand-in's adapter (its own project, hardware/standin/): a Pico 2 on sockets with the hub's two
Versatile Link parts and the board's two ST receivers (design section 13, the plan's Task 10).

    GP2 (pin 4) -> AFBR-1624Z: ticks out, idling lit
    GP3 (pin 5) <- AFBR-2624Z: frames in
    GP4 (pin 6) <- HFBR-2412TZ: PD1's edge; GP5 (pin 7) <- HFBR-2412TZ: PD2's edge

These are firmware/standin/src/main.rs's TICK_PIN, FRAME_PIN and PD_PINS; the Pico 2's pin numbers
are its data sheet's Figure 2 (p.4). The HFBR-2412TZ's open-collector output is low when lit
(AV02-0176EN p.26: VOL at PR > -24 dBm), so main.rs inverts GP4 and GP5's input (INOVER) and the
edge records keep "1 = lit". The AFBRs run from the Pico's 3V3 (OUT), the HFBRs from VBUS (5 V
from the bench PC's USB), each pulled up to 3V3 through 470 ohm.
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_link import receiver, transmitter

TITLE = "standin"
FILE = "standin.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"

PICO = {str(n): None for n in range(1, 41)}
PICO.update({"4": "TICK_OUT", "5": "FRAME_IN", "6": "PD1_EDGE", "7": "PD2_EDGE",
             "3": "GND", "8": "GND", "13": "GND", "18": "GND", "23": "GND", "28": "GND", "38": "GND",
             "36": "+3V3", "40": "VBUS"})


def _edge(s: Sheet, n: int) -> None:
    s.part("wl-xmultitap", "HFBR-2412TZ", "HFBR-2412TZ",
           {"2": "VBUS", "3": "GND", "7": "GND", "6": f"PD{n}_EDGE", "1": None, "4": None, "5": None, "8": None},
           "wl-xmultitap:HFBR_ST", "U", {"MPN": "HFBR-2412TZ"})
    s.c("100n", "VBUS", "GND", C0603)  # "a bypass capacitor (100 nF ceramic) ... Pin 2 to Pin 3" (p.25)
    s.r("470", "+3V3", f"PD{n}_EDGE")


def build(s: Sheet) -> None:
    s.part("MCU_Module", "RaspberryPi_Pico", "Pico 2", PICO, "Module:RaspberryPi_Pico_Common_THT", "U",
           {"MPN": "SC1631", "Note": "on two 1x20 sockets"})
    s.newline()
    transmitter(s, "TICK_OUT", "+3V3", "SI_VCCT", "GND")
    receiver(s, "FRAME_IN", "+3V3", "SI_VCCR", "GND")
    s.newline()
    _edge(s, 1)
    _edge(s, 2)
    s.note("Fiber: Versatile Link (1 mm POF) to the hub; ST (glass) from the hub's edge transmitters.")
