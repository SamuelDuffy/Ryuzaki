"""FF05 intake fixtures (synthetic, deterministic). Re-run to regenerate:

    uv run python tests/fixtures/synthetic_only/ff05_intake/make_fixtures.py

`bundle.zip`: three members (a filler text, a nested ZIP, and a member flagged encrypted in the
central directory, whose bytes are plain), for the archive confirmation. The large stream for the
browser test is generated at run time by `large_stream()` (the same bytes every time), so no
multi-megabyte file is committed. `expected.json` records digests and counts the tests read.
"""

from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STAMP = (2026, 1, 1, 0, 0, 0)


def large_stream(n: int, seed: bytes = b"ff05-large") -> bytes:
    """`n` synthetic bytes: a SHA-256 counter stream behind a NUL-led 4-byte marker."""
    out = bytearray()
    k = 0
    while len(out) < n:
        out += hashlib.sha256(seed + k.to_bytes(8, "big")).digest()
        k += 1
    return b"\x00SYN" + bytes(out[: n - 4])


def _zip(members: dict[str, bytes], encrypted: tuple[str, ...] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in members.items():
            info = zipfile.ZipInfo(name, date_time=STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    out = bytearray(buf.getvalue())
    at = out.find(b"PK\x01\x02")
    while at >= 0:  # flag the named members encrypted in the central directory
        n = int.from_bytes(out[at + 28 : at + 30], "little")
        if out[at + 46 : at + 46 + n].decode() in encrypted:
            out[at + 8] |= 0x1
        at = out.find(b"PK\x01\x02", at + 46)
    return bytes(out)


def main() -> None:
    members = {
        "filler-synthetic.txt": b"synthetic filler line\n" * 2000,
        "inner-synthetic.zip": _zip({"inner.txt": b"synthetic inner\n" * 50}),
        "locked-synthetic.bin": large_stream(4096, b"ff05-locked"),
    }
    bundle = _zip(members, encrypted=("locked-synthetic.bin",))
    (HERE / "bundle.zip").write_bytes(bundle)
    large_n = 1536 * 1024
    expected = {
        "bundle": {
            "filename": "bundle.zip",
            "sha256": hashlib.sha256(bundle).hexdigest(),
            "n_members": len(members),
            "n_encrypted": 1,
            "n_nested_archives": 1,
            "expanded_bytes": sum(len(v) for v in members.values()),
        },
        "large_stream": {
            "n_bytes": large_n,
            "sha256": hashlib.sha256(large_stream(large_n)).hexdigest(),
        },
    }
    (HERE / "expected.json").write_text(json.dumps(expected, indent=2) + "\n")


if __name__ == "__main__":
    main()
