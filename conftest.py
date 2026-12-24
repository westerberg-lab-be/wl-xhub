"""Test configuration for the whole repository.

Two markers name the outside tools a test needs:

- ``kicad``: ``kicad-cli`` (the schematic and board checks, from Task 12);
- ``ngspice``: ``ngspice`` (the circuit simulations, from Task 14).

A marked test whose tool is not on ``PATH`` is skipped, except when ``XMULTITAP_REQUIRE_TOOLS=1``,
which CI and the commit chain set: then it fails. A check of the board never passes by skipping.
"""

import os
import shutil

import pytest

# pytester runs a small inner pytest session; tests/test_conftest.py uses it to show that this
# file's rule holds (skip without the variable, fail with it).
pytest_plugins = ["pytester"]

TOOLS = {"kicad": "kicad-cli", "ngspice": "ngspice"}


def pytest_configure(config):
    config.addinivalue_line("markers", "kicad: needs kicad-cli on PATH (fails if XMULTITAP_REQUIRE_TOOLS=1)")
    config.addinivalue_line("markers", "ngspice: needs ngspice on PATH (fails if XMULTITAP_REQUIRE_TOOLS=1)")


def _missing_tools(item):
    return [exe for marker, exe in TOOLS.items() if item.get_closest_marker(marker) and shutil.which(exe) is None]


def _required():
    return os.environ.get("XMULTITAP_REQUIRE_TOOLS") == "1"


def pytest_runtest_setup(item):
    missing = _missing_tools(item)
    if missing and not _required():
        pytest.skip(f"not on PATH: {', '.join(missing)} (set XMULTITAP_REQUIRE_TOOLS=1 to make this a failure)")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    # In the call phase, so the test is reported as failed, not as an error in its setup.
    missing = _missing_tools(item)
    if missing and _required():
        pytest.fail(f"XMULTITAP_REQUIRE_TOOLS=1 and not on PATH: {', '.join(missing)}", pytrace=False)
