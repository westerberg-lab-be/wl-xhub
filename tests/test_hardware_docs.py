"""The hardware's written record against what computes it (Task 12), with no KiCad needed.

- The A1 noise budget (`tools/a1_noise_budget.py`) stays within A1's 2.8 uV, and
  docs/hardware/parts.md quotes the tool's output as it is today, not as it once was.
- The generator files copied from wl-sync (the plan's Call 17) are wl-sync's, byte for byte, below
  their headers: a fix belongs upstream first.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import a1_noise_budget  # noqa: E402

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
    for name, digest in COPIED.items():
        lines = (ROOT / "hardware" / "gen" / name).read_bytes().splitlines(keepends=True)
        assert lines[0].startswith(b"# Copied from wl-sync"), name
        body = b"".join(lines[HEADER_LINES:])
        assert hashlib.sha256(body).hexdigest() == digest, name
