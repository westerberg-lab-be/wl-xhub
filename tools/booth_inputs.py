#!/usr/bin/env python3
"""The ambient board's switch and climate inputs, worked out from the values the generator draws
(`hardware/gen/sheet_ambient.py`): the four readings of a switch, the bands that tell them apart, the
air sensor's conversion and the bus's rise time. ARITH throughout; nothing here was measured.

    python3 tools/booth_inputs.py      # the lines docs/hardware/parts.md quotes

A share is the voltage at the connector over the 3.3 V supply. The door's and the spare switch's lead ends
in 470 ohm in series with (the contact beside 2.2 kohm), at the switch, so each fault has its own share.
"""

from __future__ import annotations

import itertools
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hardware" / "gen"))

import sheet_ambient as sa  # noqa: E402


def ohms(v: str) -> float:
    return float(v[:-1]) * {"k": 1e3, "M": 1e6}[v[-1]] if v[-1] in "kM" else float(v)


PULLUP, SWITCH_FILTER = ohms(sa.SWITCH_PULLUP), ohms(sa.SWITCH_FILTER)
SERIES, ACROSS = ohms(sa.SWITCH_SERIES), ohms(sa.SWITCH_ACROSS)
AIR_SUPPLY, AIR_FILTER, BUS_SUPPLY = ohms(sa.AIR_SUPPLY), ohms(sa.AIR_FILTER), ohms(sa.BUS_SUPPLY)
BUS_PULLUP = ohms(sa.BUS_PULLUP)
AIR_PULLDOWN, AIR_PULLUP = ohms(sa.AIR_PULLDOWN), ohms(sa.AIR_PULLUP)
INPUT = 6e6          # a converter input to ground at +-4.096 V (SBAS846 p.5)
CLAMP = 50e-9        # an ESD diode's leakage at the most (SLVSFW5D p.6)
SPREAD = 0.015       # 1 % parts, taken as 1.5 % with drift
SUPPLY = 0.02        # the converter reads against its own reference: the LDO's 1.5 % and the converter's error
LEAD = 10.0          # ohm, the most a lead and a sound contact add
BANDS = {"shorted": (0.0, 0.16), "closed": (0.26, 0.38), "open": (0.67, 0.79), "cut": (0.88, 1.1)}
VALID = (0.09, 0.91)  # the humidity's share of the air sensor's own supply, as the firmware takes it: 0.1 to 0.9 is 0 to 100 %RH
T_VALID = (0.306, 0.534)  # the temperature's: 0 to 50 C. Either share outside its band: neither value is measured
# PCA9615 10 pF at the most (Rev. 2 p.17), OPT4001 3 pF (SBOS993A p.6), the converters' own capacitance not given
# in SBAS846 (10 pF each taken), 8 pF of track (UNVERIFIED); a 10 cm spare lead 10 pF, its clamp 3.5, one part 10.
BUS_PF, SPARE_PF = 10 + 3 + 2 * 10 + 8, 10 + 3.5 + 10


def share(contact: float = math.inf, lead: float = 0.0, pull=PULLUP, series=SERIES, across=ACROSS) -> float:
    """The share with `contact` ohm across the switch: 0 closed, infinite open."""
    both = across if math.isinf(contact) else across * contact / (across + contact)
    low = lead + series + both
    return low / (pull + low)


def corners() -> dict[str, tuple[float, float]]:
    """state -> (least, most) of the share the converter reads, over every corner."""
    out = {}
    for name, contact in (("closed", 0.0), ("open", math.inf)):
        v = [share(contact, lead, PULLUP * a, SERIES * b, ACROSS * c) * s
             for a, b, c in itertools.product((1 - SPREAD, 1 + SPREAD), repeat=3)
             for lead in (0.0, LEAD) for s in (1 - SUPPLY, 1 + SUPPLY)]
        out[name] = (min(v), max(v))
    out["shorted"] = (0.0, LEAD / (PULLUP * (1 - SPREAD) + LEAD) * (1 + SUPPLY))
    out["cut"] = (1 - SUPPLY, 1 + SUPPLY)
    return out


def state(s: float) -> str | None:
    """The state whose band holds the share, or None: not known."""
    return next((k for k, (a, b) in BANDS.items() if a <= s <= b), None)


def rh_share(rh: float) -> float:
    return (rh + 12.5) / 125          # SNAS758A p.17: %RH = -12.5 + 125 V/VDD


def t_share(t: float) -> float:
    return (t + 66.875) / 218.75      # SNAS758A p.18: C = -66.875 + 218.75 V/VDD


def cut_wires() -> dict[str, float]:
    """Wire cut -> the share that gives it away: the least the temperature reads (ground, temperature), the most the
    humidity does (humidity). The supply's is what TI's typical figures give, and no limit: nothing specifies the
    outputs below the reset threshold, so only bring-up 5.15 can tell."""
    down = AIR_PULLDOWN * INPUT / (AIR_PULLDOWN + INPUT)
    leak = CLAMP * AIR_PULLUP / 3.2
    up = INPUT / (INPUT + AIR_PULLUP) - leak
    # Ground cut: what the temperature output takes can leave only through the humidity's pull-down, which then stands no
    # higher than the temperature, so the pull-up feeds the converter's input, the pull-down and both clamps' leakage.
    return {"ground": (1 - 2 * leak) / (1 + AIR_PULLUP / INPUT + AIR_PULLUP / down),
            "temperature": up,
            "humidity": CLAMP * down / 3.2,      # and what an open input drifts to, under 3 % (parts.md)
            "supply": 0.1 * 1.45 / 3.2}          # reset under 1.45 V typical, outputs then at a tenth (SNAS758A pp.7, 8)


def pullup_error_c(output_ohm: float = 10.0) -> float:
    """What the pull-up adds, C, at 0 C where it draws the most: the output's own resistance at DC is under 10 ohm (SNAS758A
    Figure 6-21, p.12, read from the plot)."""
    return (1 - t_share(0)) * output_ohm / AIR_PULLUP * 218.75


def rise_ns(pf: float) -> float:
    """30 to 70 % of the supply on the pull-up."""
    return math.log(7 / 3) * BUS_PULLUP * pf * 1e-3


def report() -> list[str]:
    c = corners()
    out = ["state     share    worst corners     band            volts    code (2 mV)"]
    for s, nominal in (("shorted", 0.0), ("closed", share(0.0)), ("open", share()), ("cut", 1.0)):
        a, b = BANDS[s]
        out.append(f"{s:<9} {nominal * 100:5.1f} %  {c[s][0] * 100:5.1f} to {c[s][1] * 100:5.1f} %  "
                   f"{a * 100:4.0f} to {b * 100:3.0f} %  {nominal * 3.3:5.2f} V  {round(nominal * 3300 / 2):5d}")
    out.append(f"switch lead: closed {3300 / (PULLUP + SERIES):.1f} mA, open {3300 / (PULLUP + SERIES + ACROSS):.1f} mA, "
               f"shorted {3300 / PULLUP:.1f} mA; filter {(SWITCH_FILTER + PULLUP * share()) * 1e-4:.1f} ms")
    out.append(f"air sensor: one 2 mV step is {2 / 3190 * 125:.3f} %RH, {2 / 3190 * 218.75:.2f} C; its supply shorted, "
               f"{3300 / AIR_SUPPLY:.0f} mA; the spare bus's, {3300 / BUS_SUPPLY:.0f} mA")
    c = cut_wires()
    out.append(f"air lead, one wire cut: ground, temperature {c['ground'] * 100:.0f} % or more; temperature, itself {c['temperature'] * 100:.0f} %; "
               f"humidity, itself {c['humidity'] * 100:.0f} to 3 %; supply, not known (about {c['supply'] * 100:.1f} % by typical figures)")
    out.append(f"temperature pull-up: {(1 - t_share(0)) * 3.2 / AIR_PULLUP * 1e6:.0f} uA at 0 C, {pullup_error_c():.3f} C of error at the most")
    out.append(f"spare bus supply: {3.35 ** 2 / BUS_SUPPLY / 0.99 * 1e3:.0f} mW in its resistor while shorted; at 4.2 mA it drops "
               f"{BUS_SUPPLY * 4.2e-3:.2f} V and leaves {3.3 * 0.985 - BUS_SUPPLY * 1.01 * 4.2e-3:.2f} V at the least")
    out.append(f"bus: {3.3 / BUS_PULLUP * 1e3:.1f} mA a line; rise {rise_ns(BUS_PF):.0f} ns at {BUS_PF} pF, "
               f"{rise_ns(BUS_PF + SPARE_PF):.0f} ns with the spare lead ({BUS_PF + SPARE_PF:g} pF); 300 ns allowed")
    return out


if __name__ == "__main__":
    print("\n".join(report()))
