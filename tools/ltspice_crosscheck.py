"""Cross-check the mic chain's and the photodiode path's AC response in LTspice against ngspice (Task 15b).

    python3 tools/ltspice_crosscheck.py            # run both simulators, print the figures as Markdown

The PI's direction of 2026-12-19: LTspice, where installed, as an independent check of the key analog
simulations; ngspice stays the simulator the tests run (tests/test_spice.py). This tool is not part of
the suite and CI never runs it: its output is recorded in docs/hardware/parts.md ("LTspice
cross-check"), with the date and both simulators' versions.

Each bench's circuit is the committed one (hardware/spice/benches/*.cir, written by gen_benches.py from
KiCad's netlist), to its `.control` block, on the same makers' models and the same stand-ins. Both
simulators then run the same AC sweep (200 points a decade, 1 Hz to 1 MHz), and the figures are
computed here from each one's sweep, the same way:

- the gain at 1 kHz;
- the -3 dB points below and above 1 kHz, relative to that gain (interpolated in log frequency);
- the droop at 10 kHz and at 20 kHz, relative to 1 kHz.

The photodiode bench's transient noise source (ngspice's `trnoise`, which LTspice does not have) and
its ramp are left out: an AC sweep needs neither. LTspice is ADI's freeware (closed), run here through
the CrossOver wrapper its macOS installer ships, in batch mode (`-b`) with an ASCII raw file. SIMULATION,
not measurement: two simulators agreeing on the same models says the figures are the models', not that
a hub will show them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
SPICE = ROOT / "hardware" / "spice"
sys.path.insert(0, str(SPICE))

import models  # noqa: E402

LTSPICE_APP = Path("/Applications/LTspice.app")
WINE = LTSPICE_APP / "Contents/SharedSupport/ltspice/LTspice/wine"
LTSPICE_EXE = r"C:\Program Files\ADI\LTspice\LTspice.exe"

# bench -> (the node read, what drives it, a sentence for the record)
BENCHES = {
    "mic1_front": ("N_MIC1_PRE", "1 V differential at the XLR", "XLR to the THAT 1512's output"),
    "mic1_back": ("CODE_ADC_MIC1", "1 V at MIC1_PRE", "the THAT's output to the ADC's code"),
    "pd1": ("CODE_ADC_PD1", "1 A into PD1_IN", "photodiode current to the ADC's code (V/A)"),
}
DROP = {"pd1": ("Inoise ", ".param NA=")}  # the transient noise source: not for an AC sweep
REPLACE = {"pd1": (re.compile(r"^Ipd .*$", re.M), "Ipd N_PD1_IN 0 dc 0 ac 1")}


def circuit(bench: str) -> str:
    """The committed bench to its `.control` block, its includes made absolute."""
    text = (SPICE / "benches" / f"{bench}.cir").read_text()
    body = text.split("\n.control", 1)[0]
    body = body.replace(".include ../", f".include {SPICE}/")
    lines = [ln for ln in body.splitlines() if not ln.startswith(DROP.get(bench, ("\0",)))]
    body = "\n".join(lines)
    if bench in REPLACE:
        pat, new = REPLACE[bench]
        body, n = pat.subn(new, body)
        assert n == 1, f"{bench}: the source to replace is not in the bench"
    return body


def run_ngspice(bench: str, node: str, tmp: Path) -> tuple[np.ndarray, np.ndarray, str]:
    deck = tmp / f"{bench}_ng.cir"
    deck.write_text(circuit(bench) + f"""
.control
set wr_singlescale
set wr_vecnames
option numdgt=9
ac dec 200 1 1meg
wrdata {bench}_ng.data v({node})
.endc
.end
""")
    proc = subprocess.run(["ngspice", "-b", "-D", "ngbehavior=psa", str(deck)], cwd=tmp, capture_output=True,
                          text=True, timeout=600)
    data = tmp / f"{bench}_ng.data"
    if proc.returncode != 0 or not data.exists():
        raise SystemExit(f"ngspice failed on {bench}: {proc.stdout[-2000:]} {proc.stderr[-2000:]}")
    rows = np.array([[float(v) for v in ln.split()] for ln in data.read_text().splitlines()[1:] if ln.strip()])
    ver = subprocess.run(["ngspice", "-v"], capture_output=True, text=True).stdout
    version = re.search(r"ngspice-(\d+)", ver)
    return rows[:, 0], rows[:, 1] + 1j * rows[:, 2], f"ngspice-{version.group(1)}" if version else "ngspice"


def run_ltspice(bench: str, node: str, tmp: Path) -> tuple[np.ndarray, np.ndarray, str]:
    deck = tmp / f"{bench}_lt.net"
    deck.write_text(circuit(bench).replace(".options rshunt=1e12", "") + f"""
.ac dec 200 1 1meg
.save V({node})
.end
""")
    env = {"PATH": "/usr/bin:/bin", "HOME": str(Path.home()),
           "CX_BOTTLE_PATH": str(Path.home() / "Library/Application Support/LTspice/Bottles")}
    proc = subprocess.run([str(WINE), "--bottle", "ltspice", "--wait-children", "--", LTSPICE_EXE, "-ascii", "-b",
                           f"Z:{deck}"], cwd=tmp, capture_output=True, text=True, timeout=600, env=env)
    raw, log = deck.with_suffix(".raw"), deck.with_suffix(".log")
    if not raw.exists():
        raise SystemExit(f"LTspice wrote no raw file for {bench}: {proc.stdout[-1500:]} {proc.stderr[-1500:]}")
    log_text = log.read_text(errors="replace") if log.exists() else ""
    if re.search(r"\berror\b|singular", log_text, re.I):
        raise SystemExit(f"LTspice reported an error on {bench}:\n{log_text}")
    f, h = read_ascii_raw(raw, f"V({node})".lower())
    version = re.search(r"LTspice (\S+)", log_text)
    return f, h, f"LTspice {version.group(1)}" if version else "LTspice"


def read_ascii_raw(path: Path, var: str) -> tuple[np.ndarray, np.ndarray]:
    """An LTspice ASCII raw file's frequency and one complex variable."""
    raw = path.read_bytes()
    text = raw.decode("utf-16-le") if raw[1:2] == b"\0" else raw.decode("latin-1")
    head, values = text.split("Values:", 1)
    names = [ln.split("\t")[2].lower() for ln in head.split("Variables:", 1)[1].splitlines() if ln.count("\t") >= 3]
    k = names.index(var)
    nvar = len(names)
    tokens = values.split()
    freq, out = [], []
    i = 0
    while i < len(tokens):
        i += 1  # the point's index
        point = tokens[i:i + nvar]
        i += nvar
        re_, im = point[0].split(",")
        freq.append(float(re_))
        re_, im = point[k].split(",")
        out.append(complex(float(re_), float(im)))
    return np.array(freq), np.array(out)


def figures(f: np.ndarray, h: np.ndarray) -> dict[str, float]:
    db = 20 * np.log10(np.abs(h))
    lf = np.log10(f)
    g1k = float(np.interp(3.0, lf, db))

    def crossing(rng: np.ndarray) -> float:
        below = db[rng] < g1k - 3.0
        if not below.any():
            return float("nan")
        j = rng[np.argmax(below)]
        i = j - 1 if rng[1] > rng[0] else j + 1
        t = (g1k - 3.0 - db[i]) / (db[j] - db[i])
        return float(10 ** (lf[i] + t * (lf[j] - lf[i])))

    k1 = int(np.searchsorted(f, 1000.0))
    return {"g1k": g1k, "f_lo": crossing(np.arange(k1, -1, -1)), "f_hi": crossing(np.arange(k1, len(f))),
            "d10k": float(np.interp(4.0, lf, db)) - g1k, "d20k": float(np.interp(np.log10(20e3), lf, db)) - g1k}


def main() -> int:
    if not WINE.exists() or shutil.which("ngspice") is None:
        print("LTspice (its CrossOver wrapper) or ngspice is not installed here; nothing compared.")
        return 2
    models.fetch_all()
    rows, versions, resp = [], set(), {}
    with tempfile.TemporaryDirectory(prefix="xmultitap-ltspice-") as t:
        tmp = Path(t)
        for bench, (node, drive, what) in BENCHES.items():
            for sim, fn in (("ngspice", run_ngspice), ("LTspice", run_ltspice)):
                f, h, ver = fn(bench, node, tmp)
                versions.add(ver)
                resp[bench, sim] = (f, h)
                rows.append((bench, what, drive, sim, figures(f, h)))
    for sim in ("ngspice", "LTspice"):  # the whole mic chain: the two halves' responses multiplied
        (f1, h1), (f2, h2) = resp["mic1_front", sim], resp["mic1_back", sim]
        assert np.allclose(f1, f2, rtol=1e-6)
        rows.append(("mic1 (both)", "XLR to the ADC's code", "1 V differential at the XLR", sim, figures(f1, h1 * h2)))
    print(f"Simulators: {', '.join(sorted(versions))}\n")
    print("Largest difference between the two sweeps, 1 Hz to 100 kHz (same frequencies):")
    for bench in BENCHES:
        (f1, h1), (f2, h2) = resp[bench, "ngspice"], resp[bench, "LTspice"]
        m = f1 <= 100e3
        assert np.allclose(f1[m], f2[m], rtol=1e-6), f"{bench}: the sweeps' frequencies differ"
        d = np.abs(20 * np.log10(np.abs(h1[m])) - 20 * np.log10(np.abs(h2[m])))
        ph = np.abs(np.angle(h1[m] / h2[m], deg=True))
        print(f"- {bench}: {d.max():.2e} dB in gain, {ph.max():.2e} degrees in phase")
    print()
    print("| Bench | Path | Simulator | Gain at 1 kHz | -3 dB low | -3 dB high | At 10 kHz | At 20 kHz |")
    print("|---|---|---|---|---|---|---|---|")
    fmt = lambda v, u="": "none" if np.isnan(v) else (f"{v:.4g} {u}".strip())  # noqa: E731
    for bench, what, drive, sim, g in rows:
        unit = "dB re 1 V/A" if bench == "pd1" else "dB"
        print(f"| {bench} | {what} ({drive}) | {sim} | {g['g1k']:.3f} {unit} | {fmt(g['f_lo'], 'Hz')} | "
              f"{fmt(g['f_hi'], 'Hz')} | {g['d10k']:+.3f} dB | {g['d20k']:+.3f} dB |")
    return 0


if __name__ == "__main__":
    sys.exit(main())
