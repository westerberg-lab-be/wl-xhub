"""The Rust CRC-16 against an independent one: Python's binascii.crc_hqx started from 0xFFFF is
CRC-16/IBM-3740 (polynomial 0x1021, not reflected, no final XOR), the CRC of design §8.3."""

import binascii
import random
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def rust_crc16(inputs):
    """Run firmware/link/examples/crc.rs over the inputs, one line of hex each."""
    cargo = shutil.which("cargo")
    assert cargo, "cargo is not on PATH: this test compares the Rust CRC and cannot run without it"
    proc = subprocess.run(
        [cargo, "run", "--quiet", "--locked", "-p", "xmultitap-link", "--example", "crc"],
        input="".join(data.hex() + "\n" for data in inputs),
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr
    return [int(word, 16) for word in proc.stdout.split()]


def test_crc16_matches_python_crc_hqx():
    assert binascii.crc_hqx(b"123456789", 0xFFFF) == 0x29B1  # the reference is the CRC we mean
    rng = random.Random(0x5EED)
    inputs = [rng.randbytes(rng.randint(0, 64)) for _ in range(1000)]
    got = rust_crc16(inputs)
    assert len(got) == len(inputs)
    for data, crc in zip(inputs, got):
        assert crc == binascii.crc_hqx(data, 0xFFFF), f"{data.hex()}: Rust {crc:04x}"
