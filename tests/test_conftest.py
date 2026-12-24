"""The root conftest's rule: a test needing kicad-cli or ngspice skips when the tool is missing,
and fails instead when XMULTITAP_REQUIRE_TOOLS=1. Each case runs a small inner pytest session with the
repository's own conftest, on a PATH that holds the fake tools or not."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

INNER = """
import pytest

@pytest.mark.kicad
def test_needs_kicad():
    pass

@pytest.mark.ngspice
def test_needs_ngspice():
    pass

def test_needs_nothing():
    pass
"""


@pytest.fixture
def inner(pytester, monkeypatch, tmp_path):
    pytester.makeconftest((ROOT / "conftest.py").read_text())
    pytester.makepyfile(test_inner=INNER)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.delenv("XMULTITAP_REQUIRE_TOOLS", raising=False)

    def run(tools=(), require=None):
        for name in tools:
            exe = bin_dir / name
            exe.write_text("#!/bin/sh\nexit 0\n")
            exe.chmod(0o755)
        if require is not None:
            monkeypatch.setenv("XMULTITAP_REQUIRE_TOOLS", require)
        return pytester.runpytest("-p", "no:cacheprovider")

    return run


def test_a_missing_tool_skips_without_the_variable(inner):
    inner().assert_outcomes(passed=1, skipped=2)


def test_a_missing_tool_fails_with_the_variable(inner):
    result = inner(require="1")
    result.assert_outcomes(passed=1, failed=2)
    result.stdout.fnmatch_lines(["*XMULTITAP_REQUIRE_TOOLS=1 and not on PATH: kicad-cli*"])
    result.stdout.fnmatch_lines(["*XMULTITAP_REQUIRE_TOOLS=1 and not on PATH: ngspice*"])


def test_one_missing_tool_fails_only_its_own_tests(inner):
    inner(tools=["kicad-cli"], require="1").assert_outcomes(passed=2, failed=1)


def test_present_tools_run_with_the_variable(inner):
    inner(tools=["kicad-cli", "ngspice"], require="1").assert_outcomes(passed=3)
