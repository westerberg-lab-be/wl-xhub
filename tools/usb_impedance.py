"""The hub's USB pair: its differential impedance on the six-layer build (Task 15c; XH-041).

    python3 tools/usb_impedance.py

ARITH from the closed-form edge-coupled microstrip approximations (IPC-2141's single-ended form,
Z0 = 87 / sqrt(er + 1.41) * ln(5.98 h / (0.8 w + t)), and the coupled form Zdiff = 2 Z0 (1 - 0.48
exp(-0.96 s / h)); both as textbooks give them, UNVERIFIED here, and neither counts the solder mask,
which lowers the figure a few percent). The inputs are the board's own: the pair's width and pitch
(board_rules.py's USB class, gen_pcb.HUB_USB) and the prepreg between F.Cu and In1.Cu's ground
(gen_pcb.HUB_STACKUP, PCBWay's six-layer build read 2026-12-20). USB 2.0 asks for 90 ohm
differential (UNVERIFIED here); the RP2354A's port runs at Full Speed (12 Mbit/s, UNVERIFIED here),
whose edges are slow enough that the figure matters little. A field solver, or PCBWay's own
impedance calculator, would give a firmer figure; the order can ask PCBWay for controlled
impedance (XH-041).
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hardware" / "gen"))

import gen_pcb  # noqa: E402


def microstrip_z0(w: float, h: float, t: float, er: float) -> float:
    return 87.0 / math.sqrt(er + 1.41) * math.log(5.98 * h / (0.8 * w + t))


def edge_coupled_zdiff(w: float, s: float, h: float, t: float, er: float) -> float:
    return 2.0 * microstrip_z0(w, h, t, er) * (1.0 - 0.48 * math.exp(-0.96 * s / h))


def usb_pair() -> dict:
    """The pair's geometry and its impedance, from the generator's own figures."""
    copper, (_, h, _, er) = gen_pcb.HUB_STACKUP[0], gen_pcb.HUB_STACKUP[1]
    w, pitch = gen_pcb.HUB_USB.width, gen_pcb.HUB_USB.pitch
    s = pitch - w
    return {"w": w, "s": round(s, 4), "h": h, "t": copper, "er": er,
            "z0": microstrip_z0(w, h, copper, er), "zdiff": edge_coupled_zdiff(w, s, h, copper, er)}


def report() -> list[str]:
    p = usb_pair()
    return [f"F.Cu over In1.Cu: prepreg {p['h']} mm, er {p['er']}, copper {p['t']} mm",
            f"pair: {p['w']} mm lines, {p['s']} mm apart",
            f"single-ended {p['z0']:.0f} ohm, differential {p['zdiff']:.0f} ohm (ARITH)"]


def main() -> int:
    print("\n".join(report()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
