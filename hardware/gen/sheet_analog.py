"""Sheet "analog": Tilt (the chair-motion sensor, wl-xtilt), joystick X and Y, the lever's position and the two photodiodes, each from its
connector to its ADC input (design sections 5.2-5.4 and 5.6).

    Tilt     BNC -> 1 MOhm to AGND, ESD -> 10 kOhm -> OPA2197 follower -> 1 kOhm / 150 nF (1.06 kHz) -> ADC_TILT
    JOYX/Y   BNC -> 1 MOhm to AGND, ESD -> 10 kOhm -> OPA2197 follower -> ADC_JOYX, ADC_JOYY
    lever    booth connector pin 9 (sheet "booth") -> the joystick's front end, its pull-down 6.8 kOhm, so a
             broken wire falls out of the lever's window in microseconds (design 5.6) -> ADC_LEVER
    PD1/2    BNC (cathode on the centre) -> ESD -> 2.2 kOhm -> OPA2197 TIA, 180 kOhm || 10 pF (trim position
             unfitted) -> PDn_TIA -> Sallen-Key 22.9 kHz, Q 0.91 -> ADC_PDn
             PDn_TIA also feeds the edge comparator on sheet "edges", before the filter

Protection against +-15 V: each input reaches an op amp only through 10 kOhm (2.2 kOhm at a TIA), so
+-15 V drives at most 1.45 mA (6.6 mA at a TIA) into the op amp's input clamps with its supplies off,
inside the OPA2197's +-10 mA (SBOS737C p.5). ESD: an ESD2CAN24 at every connector, 24 V working, so
neither +-15 V nor the signal turns it on (SLVSFW5D p.6).

The joystick's and the lever's anti-alias filter is the ADC's own (SBAS642A section 8.3.5: third-order
Butterworth, 16 kHz, 19 us group delay typical): the builder's call (design section 5.3), with the
reasoning in parts.md, "Front ends". tools/frontend_response.py computes every path here.

Every BNC shell is AGND, the star point's net (design section 11).
"""

from __future__ import annotations

from hub_common import Sheet
from sheet_booth import LEVER_PULLDOWN
from sheet_power import test_point

TITLE = "analog"
FILE = "analog.kicad_sch"

C0603 = "Capacitor_SMD:C_0603_1608Metric"
C1206 = "Capacitor_SMD:C_1206_3216Metric"
C0G = {"Dielectric": "C0G", "Tolerance": "5%"}
BNC = "Connector_Coaxial:BNC_Amphenol_B6252HB-NPP3G-50_Horizontal"

# The values tools/frontend_response.py computes from (tests/test_schematic.py finds them again).
PULLDOWN = "1M"  # Tilt's pull-down (wl-xtilt), and the joystick's input resistance
SERIES = "10k"  # into each follower: the +-15 V current limit
TILT_R, TILT_C = "1k", "150n"  # first order, 1.06 kHz
TIA_RS = "2.2k"  # into each TIA
TIA_RF, TIA_CF = "180k", "10p"  # wl-sync's 180 kOhm; 10 pF, not 22 (parts.md, "Front ends")
PD_SK_R, PD_SK_C1, PD_SK_C2 = "3.83k", "3.3n", "1n"  # 22.9 kHz, Q 0.91: lifts 10 kHz +0.24 dB against the board's droop


def _bnc(s: Sheet, net: str, function: str) -> None:
    s.part("Connector", "Conn_Coaxial", function, {"1": net, "2": "AGND"}, BNC, "J",
           {"MPN": "B6252HB-NPP3G-50", "Function": function,
            "Note": "its own drawing unread; its 75 ohm sibling's read (XH-031)"})
    s.part("wl-xmultitap", "ESD2CAN24", "ESD2CAN24", {"1": net, "2": None, "3": "AGND"},
           "Package_TO_SOT_SMD:SOT-23", "D", {"MPN": "ESD2CAN24DBZRQ1"})


def follower_input(s: Sheet, inp: str, buf_in: str, pulldown: str = PULLDOWN) -> None:
    """The joystick's (and the lever's) input: 1 MOhm (the lever's 6.8 kOhm) to AGND and 10 kOhm into a
    follower."""
    s.r(pulldown, inp, "AGND", props={"Tolerance": "1%"})
    s.r(SERIES, inp, buf_in, props={"Tolerance": "1%"})


def _opamp(s: Sheet, nets: dict[str, str | None]) -> None:
    nets = {"8": "+12V_A", "4": "-12V_A", **nets}
    s.part("wl-xmultitap", "OPA2197", "OPA2197", nets, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "U",
           {"MPN": "OPA2197IDR"})
    s.c("100n", "+12V_A", "AGND", C0603)
    s.c("100n", "-12V_A", "AGND", C0603)


def _pd(s: Sheet, n: int) -> tuple[dict[str, str], dict[str, str]]:
    p = f"PD{n}"
    _bnc(s, f"{p}_IN", f"photodiode {n}")
    s.r(TIA_RS, f"{p}_IN", f"{p}_SJ", props={"Tolerance": "1%"})
    s.r(TIA_RF, f"{p}_TIA", f"{p}_SJ", props={"Tolerance": "1%"})
    s.c(TIA_CF, f"{p}_TIA", f"{p}_SJ", C0603, C0G)
    s.r("DNP", f"{p}_TIA", f"{p}_SJ", props={"Note": "gain trim, unfitted (wl-sync's design)"}, dnp=True)
    s.r(PD_SK_R, f"{p}_TIA", f"{p}_SKN", props={"Tolerance": "1%"})
    s.r(PD_SK_R, f"{p}_SKN", f"{p}_SKP", props={"Tolerance": "1%"})
    s.c(PD_SK_C1, f"{p}_SKN", f"ADC_{p}", C0603, C0G)
    s.c(PD_SK_C2, f"{p}_SKP", "AGND", C0603, C0G)
    tia = {"-": f"{p}_SJ", "+": "AGND", "o": f"{p}_TIA"}
    sk = {"-": f"ADC_{p}", "+": f"{p}_SKP", "o": f"ADC_{p}"}
    return tia, sk


def _pins(a: dict[str, str], b: dict[str, str]) -> dict[str, str | None]:
    return {"3": a["+"], "2": a["-"], "1": a["o"], "5": b["+"], "6": b["-"], "7": b["o"]}


def build(s: Sheet) -> None:
    # Tilt and joystick X share one OPA2197; joystick Y and the lever the next.
    _bnc(s, "TILT_IN", "Tilt")
    follower_input(s, "TILT_IN", "TILT_BUF_IN")
    s.r(TILT_R, "TILT_BUF", "ADC_TILT", props={"Tolerance": "1%"})
    s.c(TILT_C, "ADC_TILT", "AGND", C1206, C0G)
    _bnc(s, "JOYX_IN", "joystick X")
    follower_input(s, "JOYX_IN", "JOYX_BUF_IN")
    _opamp(s, _pins({"+": "TILT_BUF_IN", "-": "TILT_BUF", "o": "TILT_BUF"},
                    {"+": "JOYX_BUF_IN", "-": "ADC_JOYX", "o": "ADC_JOYX"}))
    s.newline()
    _bnc(s, "JOYY_IN", "joystick Y")
    follower_input(s, "JOYY_IN", "JOYY_BUF_IN")
    # the lever's connector, its ESD and its windows are on sheet "booth"
    follower_input(s, "LEVER_POS", "LEVER_BUF_IN", LEVER_PULLDOWN)
    _opamp(s, _pins({"+": "JOYY_BUF_IN", "-": "ADC_JOYY", "o": "ADC_JOYY"},
                    {"+": "LEVER_BUF_IN", "-": "ADC_LEVER", "o": "ADC_LEVER"}))
    s.newline()
    tia1, sk1 = _pd(s, 1)
    s.newline()
    tia2, sk2 = _pd(s, 2)
    s.newline()
    _opamp(s, _pins(tia1, tia2))
    _opamp(s, _pins(sk1, sk2))
    s.note("Joystick and lever: the ADC's own third-order 16 kHz low-pass is their anti-alias filter (19 us typical);",
           "no second filter adds delay (parts.md, Front ends). PDn_TIA feeds the edge comparators (sheet edges) before",
           "the photodiodes' Sallen-Key; the comparators never see the filter.")
    test_point(s, "PD1_TIA")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
    test_point(s, "PD2_TIA")  # Task 15e, review M-7: a bring-up test point, last so no reference moves
