"""Audit 2026-12-01: the W6 candidate route is opt-in (--with-candidate); the default build
reproduces the deployed profile byte for byte. Needs the local runs and gate models."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEPLOYED = ROOT / "data/models/profile-luar-2c424d74.pkl"
DEPLOYED_SHA256 = "c4b71acd266a05c25d5e22be5698acacc81e21f9a6b6bc516d0d09bbc654b066"


@pytest.mark.slow
@pytest.mark.skipif(not DEPLOYED.exists(), reason="local profile inputs not present")
def test_default_build_is_the_deployed_profile(tmp_path: Path) -> None:
    out = subprocess.run(
        [sys.executable, "scripts/build_profile.py", "--out", str(tmp_path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    built = Path(out[0])
    assert built.name == DEPLOYED.name
    assert hashlib.sha256(built.read_bytes()).hexdigest() == DEPLOYED_SHA256
