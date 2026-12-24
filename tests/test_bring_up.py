"""docs/bring-up.md, the runbook of Tasks 18 to 23: it leaves out no backlog item that waits on the bench, names
only things that exist, and gives the battery figures parts.md and the design give."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = (ROOT / "docs/bring-up.md").read_text(encoding="utf-8")
BACKLOG = (ROOT / "docs/backlog.md").read_text(encoding="utf-8")
DESIGN = (ROOT / "docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md").read_text(encoding="utf-8")
CASE = (ROOT / "docs/superpowers/specs/2026-12-20-hub-case-design.md").read_text(encoding="utf-8")
PARTS = (ROOT / "docs/hardware/parts.md").read_text(encoding="utf-8")

ITEMS = dict(re.findall(r"^- \*\*(XH-\d{3})\*\* (.*)$", BACKLOG, re.M))
BENCH = re.compile(r"Tasks? (18|19|2[0-3])\b|\btest [ABLP]\d|unit 1\b|first unit|first case|first install|at rig 1")


def waits_on_the_bench(items: dict[str, str]) -> set[str]:
    return {i for i, line in items.items() if BENCH.search(line.split("waits on:")[-1])}


def test_every_backlog_item_that_waits_on_the_bench_is_in_the_runbook():
    waiting = waits_on_the_bench(ITEMS)
    assert len(waiting) > 10, "the pattern no longer finds the items"
    assert waiting - set(re.findall(r"XH-\d{3}", RUNBOOK)) == set()


def test_the_runbook_names_only_items_that_exist():
    known = set(ITEMS) | set(re.findall(r"XH-07[0-4]", CASE))
    assert set(re.findall(r"XH-\d{3}", RUNBOOK)) - known == set()


@pytest.mark.parametrize("test", ["A1", "A2", "A3", "A4", "A5", "A6", "L1", "L2", "L3", "L4", "P1", "P2", "B1", "B2", "B3"])
def test_every_test_of_the_design_has_a_step(test):
    assert re.search(rf"^\*\*\d\.\d+ .*\b{test}\b", RUNBOOK, re.M) or re.search(rf"^\*\*\d\.\d+ {test}:", RUNBOOK, re.M)


def test_every_command_names_a_script_and_options_it_has():
    text = " ".join(RUNBOOK.split())
    commands = re.findall(r"`python3 (tools/\w+\.py)([^`]*)`", text)
    assert len({script for script, _ in commands}) >= 15
    for script, rest in commands:
        sub = [w for w in rest.split()[:1] if w in ("record", "send", "summary", "write")]
        usage = subprocess.run([sys.executable, script, *sub, "--help"], cwd=ROOT, capture_output=True, text=True)
        assert usage.returncode == 0, script
        for option in re.findall(r"--[a-z][a-z-]*", rest):
            assert option in usage.stdout, (script, option)


def test_every_step_says_what_is_good():
    steps = re.split(r"^\*\*(?=\d\.\d+ )", RUNBOOK.split("## Two small readers")[0], flags=re.M)[1:]
    assert len(steps) >= 40
    for step in steps:
        body = re.split(r"^(?:---|## )", step, flags=re.M)[0]
        assert "*Good:*" in body or "- *Good" in body or "| Good |" in body or "Every step has a record" in body, step[:60]


def test_the_battery_figures_agree():
    assert "off at 5.30 V typical (5.11 to 5.52), on at 7.14 V typical (6.73 to 7.43)" in PARTS
    for text in (RUNBOOK, DESIGN):
        for figure in ("5.11 V, 2.55 V a cell", "7.14 V typical", "7.43 V", "175 µA typical", "295 µA at most"):
            assert figure in " ".join(text.split()).replace("**", ""), figure
    assert "| 175 uA, 4.2 mAh a day | 295 uA, 7.1 mAh a day |" in PARTS
    # The sum itself (ARITH), microamperes at 5.3 V: diode controller, divider, converter, bay divider.
    assert round(80 + 91 + 0.3 + 3.8) == 175 and round(130 + 91 + 70 + 3.8) == 295
