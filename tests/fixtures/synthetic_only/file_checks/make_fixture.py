"""Writes the synthetic file-triage fixture next to this file (deterministic; synthetic only).

    uv run python tests/fixtures/synthetic_only/file_checks/make_fixture.py

- E1-ops-mail.mbox: two emails. The first attaches `gate-photo.jpg` (declared image/jpeg) whose
  bytes are a PDF, and `crew-list.txt` (plain text). The second attaches `map-scan.png`, a real
  PNG whose SHA-256 is in the flag set.
- E2-dock-camera.jpg: a PNG named .jpg (an image exhibit: the reader detects PNG by magic bytes).
- E3-manifest.pdf: a ZIP archive named .pdf; its SHA-256 is in the flag set.
- E4-readme.txt: plain text; its SHA-256 is in the known-good set.
- E5-blob.bin: bytes no signature identifies and an extension the table does not know.
- known-good.csv: NSRL-style header (`"SHA-256","FileName","FileSize"`).
- flag.csv: the documented format (`sha256,file_name`) with a comment line.
"""

from __future__ import annotations

import base64
import hashlib
import io
import struct
import zipfile
import zlib
from pathlib import Path

OUT = Path(__file__).resolve().parent


def png(w: int, h: int, rgb: tuple[int, int, int]) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        crc = zlib.crc32(t + d) & 0xFFFFFFFF
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", crc)

    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def b64(d: bytes) -> str:
    s = base64.b64encode(d).decode()
    return "\n".join(s[i : i + 76] for i in range(0, len(s), 76))


def sha(d: bytes) -> str:
    return hashlib.sha256(d).hexdigest()


PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"
SCAN = png(3, 2, (10, 120, 200))
CAMERA = png(2, 2, (200, 40, 40))
CREW = b"Synthetic crew list: Ada, Bram, Cleo.\n"
README = b"Synthetic reference file shipped with the harbour dispatch toolkit.\n"
BLOB = bytes((i * 37 + 11) % 256 for i in range(96))


def zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        z.writestr(zipfile.ZipInfo("manifest/list.csv", (2026, 1, 1, 0, 0, 0)), "crate\nC-1\n")
    return buf.getvalue()


MBOX = f"""From ops@harbour.example Mon Jan  5 09:00:00 2026
From: Ops Desk <ops@harbour.example>
To: Berth Crew <crew@harbour.example>
Subject: Gate photos
Date: Mon, 05 Jan 2026 09:00:00 +0000
Message-ID: <fc-1@harbour.example>
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="fc1"

--fc1
Content-Type: text/plain; charset=utf-8

Gate photos and the crew list are attached.
--fc1
Content-Type: image/jpeg; name="gate-photo.jpg"
Content-Disposition: attachment; filename="gate-photo.jpg"
Content-Transfer-Encoding: base64

{b64(PDF)}
--fc1
Content-Type: text/plain; name="crew-list.txt"
Content-Disposition: attachment; filename="crew-list.txt"
Content-Transfer-Encoding: base64

{b64(CREW)}
--fc1--

From crew@harbour.example Mon Jan  5 10:30:00 2026
From: Berth Crew <crew@harbour.example>
To: Ops Desk <ops@harbour.example>
Subject: Re: Gate photos
Date: Mon, 05 Jan 2026 10:30:00 +0000
Message-ID: <fc-2@harbour.example>
In-Reply-To: <fc-1@harbour.example>
MIME-Version: 1.0
Content-Type: multipart/mixed; boundary="fc2"

--fc2
Content-Type: text/plain; charset=utf-8

Thanks. The berth map scan is attached.
--fc2
Content-Type: image/png; name="map-scan.png"
Content-Disposition: attachment; filename="map-scan.png"
Content-Transfer-Encoding: base64

{b64(SCAN)}
--fc2--
"""


def main() -> None:
    zipped = zip_bytes()
    files = {
        "E1-ops-mail.mbox": MBOX.encode(),
        "E2-dock-camera.jpg": CAMERA,
        "E3-manifest.pdf": zipped,
        "E4-readme.txt": README,
        "E5-blob.bin": BLOB,
    }
    for name, data in files.items():
        (OUT / name).write_bytes(data)
    unrelated = [sha(f"synthetic-unrelated-{i}".encode()) for i in range(3)]
    (OUT / "known-good.csv").write_text(
        '"SHA-256","FileName","FileSize"\n'
        f'"{sha(README)}","readme.txt","{len(README)}"\n'
        + "".join(f'"{u}","tool-{i}.dll","1024"\n' for i, u in enumerate(unrelated))
    )
    (OUT / "flag.csv").write_text(
        "# Synthetic flag set for tests: hashes of fixture files only.\n"
        "sha256,file_name\n"
        f"{sha(SCAN)},berth-map.png\n"
        f"{sha(zipped)},\n"
    )


if __name__ == "__main__":
    main()
