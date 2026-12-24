"""This repository is public: no file may hold a path into a user's home folder, an e-mail
address, or one of the lab's retired navies.

The patterns are written so that none matches its own text, so this file is scanned with the rest.
Names are not caught here; they are the builder's to catch (CLAUDE.md).
"""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PATTERNS = {
    "a macOS home folder": re.compile(r"/Users/[A-Za-z0-9._-]+"),
    "a Linux home folder": re.compile(r"/home/[A-Za-z0-9._-]+"),
    "a Windows home folder": re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+", re.IGNORECASE),
    "an e-mail address": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    # The lab's navies retired on 2026-08-01 and 2026-11-21, as hex and as rgb().
    "a retired navy": re.compile(
        r"#0[5]0[Cc]19\b|#0[Dd]1[Bb]33\b|rgba?\(\s*5\s*,\s*12\s*,\s*25\b|rgba?\(\s*13\s*,\s*27\s*,\s*51\b"
    ),
}


def repository_files():
    """Every file git would commit: tracked, or new and not ignored."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    paths = sorted({p for p in out.decode().split("\0") if p})
    return [ROOT / p for p in paths if (ROOT / p).is_file()]


def findings(text):
    return [(what, m.group(0)) for what, pattern in PATTERNS.items() for m in pattern.finditer(text)]


def test_the_scan_sees_the_repository():
    names = {p.relative_to(ROOT).as_posix() for p in repository_files()}
    assert {"CLAUDE.md", "wl.yaml", "tests/test_public.py", "docs/backlog.md"} <= names


def test_each_pattern_catches_what_it_names():
    # Built from pieces so that this file itself holds none of them.
    examples = {
        "a macOS home folder": "/Use" + "rs/someone/GitHub",
        "a Linux home folder": "/ho" + "me/someone/src",
        "a Windows home folder": "C:" + "\\Users\\someone\\src",
        "an e-mail address": "someone" + "@" + "example.org",
        "a retired navy": "#05" + "0C19",
    }
    for what, text in examples.items():
        assert what in {w for w, _ in findings(text)}, f"{what} not caught in {text!r}"
    for text in ("#0d" + "1b33", "rgb(" + "13, 27, 51)", "rgb(" + "5,12,25)", "c:/" + "users/x"):
        assert findings(text), f"not caught: {text!r}"
    # What the repository legitimately holds must not be caught.
    for text in ("#030711", "git+https://github.com/x/y.git@eadd902bf49ef52f049e8a3267316bd510d87120",
                 "@pytest.mark.kicad", "/Users/[A-Za-z]", "/home/[a-z]"):
        assert not findings(text), f"caught wrongly: {text!r}"


def test_no_file_holds_a_home_path_an_email_or_a_retired_navy():
    found = []
    for path in repository_files():
        text = path.read_bytes().decode("utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            for what, match in findings(line):
                found.append(f"{path.relative_to(ROOT)}:{lineno}: {what}: {match!r}")
    assert not found, "\n".join(found)
