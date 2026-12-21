# ruff: noqa: E501, RUF005  (fixture bytes kept on one line each)
"""Builds the FF08 mail-and-containers fixture (synthetic only, deterministic).

    uv run python tests/fixtures/synthetic_only/mail_containers/make_mail_fixture.py

Writes E1-inbox.mbox, E2-bundle.zip, E3-truncated.zip, E4-mailbox.pst and expected.json. The
expectations are stated from how the files are built here, never read back through the app.
E4 is a PST *header only* (no folders or messages): enough to test detection and the
unsupported reason, not a mailbox.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import struct
import warnings
import zipfile
import zlib
from pathlib import Path

warnings.filterwarnings("ignore", "Duplicate name")

HERE = Path(__file__).resolve().parent
T = (2026, 3, 1, 9, 0, 0)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (
    b"\x89PNG\r\n\x1a\n"
    + _chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    + _chunk(b"IDAT", zlib.compress(b"\x00\xff\x80\x00"))
    + _chunk(b"IEND", b"")
)
NOTES = b"Synthetic crew roster, fictional names only.\nShift A: Pilot Vesk\nShift B: Pilot Arro\n"
DUP = b"Same bytes stored twice under one name.\n"
DEEP = b"Fourth level down.\n"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def zip_bytes(members: list[tuple[str, bytes, int, int]]) -> bytes:
    """(name, data, compression, flag_bits). A flag of 1 only *declares* encryption (set in the
    local and central headers after writing): the fixture never needs real ciphertext because
    nothing tries to decrypt it."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data, method, _ in members:
            info = zipfile.ZipInfo(name, date_time=T)
            info.compress_type = method
            z.writestr(info, data)
    out = bytearray(buf.getvalue())
    for name, _, _, flags in members:
        if not flags:
            continue
        raw = name.encode()
        for sig, flag_at, name_at in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
            pos = out.find(sig)
            while pos >= 0:
                if out[pos + name_at : pos + name_at + len(raw)] == raw:
                    out[pos + flag_at] |= flags
                pos = out.find(sig, pos + 4)
    return bytes(out)


ST, DF = zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED
LEVEL3 = zip_bytes([("deep.txt", DEEP, ST, 0)])
LEVEL2 = zip_bytes([("level3.zip", LEVEL3, ST, 0)])
INNER = zip_bytes([("level2.zip", LEVEL2, ST, 0)])
REPORT = zip_bytes(
    [
        ("docs/notes.txt", NOTES, DF, 0),
        ("../escape.txt", b"outside\n", ST, 0),
        ("/etc/abs.txt", b"absolute\n", ST, 0),
        ("C:\\win\\drive.txt", b"drive\n", ST, 0),
        ("dup.txt", DUP, ST, 0),
        ("dup.txt", DUP, ST, 0),
        ("locked.txt", b"declared encrypted\n", ST, 1),
        ("inner.zip", INNER, ST, 0),
        ("zeros.bin", b"\x00" * 3_000_000, DF, 0),
    ]
)
_PARTIAL_FULL = zip_bytes(
    [("a.txt", b"first member\n", ST, 0), ("b.txt", b"second member\n", ST, 0)]
    + [("c.bin", bytes(range(256)) * 8, ST, 0)]
)
PARTIAL = _PARTIAL_FULL[: _PARTIAL_FULL.index(b"PK\x03\x04", 60) + 30 + 5 + 100]
"""Cut inside c.bin's data: no central directory, two complete members, one cut short."""

OLD_EML = (
    b"From: erin@harbour.example\r\nTo: ops@harbour.example\r\nDate: Mon, 02 Feb 2026 08:00:00 +0000"
    b"\r\nMessage-ID: <old-1@harbour.example>\r\nSubject: Archived\r\n\r\nArchived synthetic note.\r\n"
)
BUNDLE = zip_bytes(
    [
        ("mail/old.eml", OLD_EML, DF, 0),
        ("photos/logo.png", PNG, ST, 0),
        ("copies/notes.txt", NOTES, DF, 0),
        ("copies/notes-again.txt", NOTES, DF, 0),
    ]
)

HTML = (
    '<html><head><title>t</title><meta http-equiv="refresh" content="0;url=http://tracker.invalid/r">'
    '<link rel="stylesheet" href="http://tracker.invalid/s.css">'
    "<style>@import url(http://tracker.invalid/i.css); body{background:url(http://tracker.invalid/b.png)}</style>"
    '<script>fetch("http://tracker.invalid/script")</script></head>'
    '<body background="http://tracker.invalid/bg.png" onload="parent.document.title=\'pwned\'">'
    '<p style="color:red">Crew update for <b>Friday</b>.</p>'
    '<p><img src="cid:logo@harbour.example" alt="Harbour logo"></p>'
    '<p><img src="http://tracker.invalid/pixel.png" width="1" height="1"></p>'
    '<p><img src="cid:missing@harbour.example" alt="gone"></p>'
    '<p><a href="http://tracker.invalid/link">Roster portal</a></p>'
    '<iframe src="http://tracker.invalid/frame"></iframe>'
    '<form action="http://tracker.invalid/f"><input name="q"><button>Go</button></form>'
    '<p><img src="x" onerror="parent.document.title=\'pwned\'"></p>'
    "</body></html>"
)


def b64(data: bytes) -> bytes:
    raw = base64.b64encode(data)
    return b"\r\n".join(raw[i : i + 76] for i in range(0, len(raw), 76))


def record0() -> bytes:
    return b"\r\n".join(
        [
            b"From: Alice Vesk <alice@harbour.example>",
            b"To: crew@harbour.example",
            b"Date: Sun, 01 Mar 2026 09:00:00 +0100",
            b"Message-ID: <r0@harbour.example>",
            b"Subject: Crew update",
            b"MIME-Version: 1.0",
            b'Content-Type: multipart/mixed; boundary="MIX"',
            b"",
            b"--MIX",
            b'Content-Type: multipart/related; boundary="REL"',
            b"",
            b"--REL",
            b'Content-Type: multipart/alternative; boundary="ALT"',
            b"",
            b"--ALT",
            b"Content-Type: text/plain; charset=utf-8",
            b"",
            b"Crew update for Friday. The roster is attached.",
            b"--ALT",
            b"Content-Type: text/html; charset=utf-8",
            b"Content-Transfer-Encoding: base64",
            b"",
            b64(HTML.encode()),
            b"--ALT--",
            b"--REL",
            b"Content-Type: image/png",
            b"Content-ID: <logo@harbour.example>",
            b"Content-Disposition: inline",
            b"Content-Transfer-Encoding: base64",
            b"",
            b64(PNG),
            b"--REL--",
            b"--MIX",
            b"Content-Type: application/zip",
            b'Content-Disposition: attachment; filename="report.zip"',
            b"Content-Transfer-Encoding: base64",
            b"",
            b64(REPORT),
            b"--MIX",
            b"Content-Type: text/plain; charset=utf-8",
            b'Content-Disposition: attachment; filename="notes.txt"',
            b"Content-Transfer-Encoding: base64",
            b"",
            b64(NOTES),
            b"--MIX--",
            b"",
        ]
    )


def simple(sender: bytes, n: int, body_type: bytes, body: bytes, extra: list[bytes]) -> bytes:
    return b"\r\n".join(
        [
            b"From: " + sender,
            b"To: crew@harbour.example",
            b"Date: Sun, 01 Mar 2026 1%d:00:00 +0000" % n,
            b"Message-ID: <r%d@harbour.example>" % n,
            b"Subject: Follow-up",
            b"MIME-Version: 1.0",
            b'Content-Type: multipart/mixed; boundary="B%d"' % n,
            b"",
            b"--B%d" % n,
            b"Content-Type: " + body_type + b"; charset=utf-8",
            b"",
            body,
            *extra,
            b"--B%d--" % n,
            b"",
        ]
    )


def attach(n: int, name: bytes, ctype: bytes, data: bytes) -> list[bytes]:
    return [
        b"--B%d" % n,
        b"Content-Type: " + ctype,
        b'Content-Disposition: attachment; filename="' + name + b'"',
        b"Content-Transfer-Encoding: base64",
        b"",
        b64(data),
    ]


def record3() -> bytes:
    return b"\r\n".join(
        [
            b"From: dave@harbour.example",
            b"Date: Sun, 01 Mar 2026 13:00:00 +0000",
            b"Message-ID: <r3@harbour.example>",
            b"MIME-Version: 1.0",
            b'Content-Type: multipart/encrypted; protocol="application/pgp-encrypted"; boundary="ENC"',
            b"",
            b"--ENC",
            b"Content-Type: application/pgp-encrypted",
            b"",
            b"Version: 1",
            b"--ENC",
            b"Content-Type: application/octet-stream",
            b"",
            b"-----BEGIN PGP MESSAGE-----",
            b"c3ludGhldGljIG5vdCByZWFsIGNpcGhlcnRleHQ=",
            b"-----END PGP MESSAGE-----",
            b"--ENC--",
            b"",
        ]
    )


def pst_header() -> bytes:
    h = bytearray(564)
    h[0:4] = b"!BDN"
    h[8:10] = b"SM"
    h[10:12] = struct.pack("<H", 23)  # Unicode
    h[12:14] = struct.pack("<H", 19)
    h[513] = 1  # compressible encryption
    return bytes(h)


def main() -> None:
    records = [
        record0(),
        simple(
            b"bob@harbour.example",
            1,
            b"text/plain",
            b"Roster again, plus the partial export.",
            attach(1, b"notes.txt", b"text/plain", NOTES)
            + attach(1, b"partial.zip", b"application/zip", PARTIAL),
        ),
        simple(
            b"carol@harbour.example",
            2,
            b"text/html",
            b"<p>HTML only, <b>no plain part</b>.</p>",
            attach(2, b"notes.txt", b"text/plain", NOTES),
        ),
        record3(),
    ]
    mbox = b"".join(b"From MAILER-DAEMON Sun Mar  1 09:00:00 2026\r\n" + r for r in records)
    files = {
        "E1-inbox.mbox": mbox,
        "E2-bundle.zip": BUNDLE,
        "E3-truncated.zip": PARTIAL,
        "E4-mailbox.pst": pst_header(),
    }
    for name, data in files.items():
        (HERE / name).write_bytes(data)
    expected = {
        "exhibits": {
            "E1": {"filename": "E1-inbox.mbox", "kind": "message", "profile": "mbox"},
            "E2": {"filename": "E2-bundle.zip", "kind": "artifact", "profile": "zip"},
            "E3": {"filename": "E3-truncated.zip", "kind": "artifact", "profile": "zip"},
            "E4": {"filename": "E4-mailbox.pst", "kind": "artifact", "profile": "pst"},
        },
        "sha256": {k: sha(v) for k, v in files.items()},
        "records": [
            {
                "item": 0,
                "row": 0,
                "parts": [
                    ["1", None, "multipart/related", "other"],
                    ["1.1", "1", "multipart/alternative", "other"],
                    ["1.1.1", "1.1", "text/plain", "body_plain"],
                    ["1.1.2", "1.1", "text/html", "body_html"],
                    ["1.2", "1", "image/png", "inline"],
                    ["2", None, "application/zip", "attachment"],
                    ["3", None, "text/plain", "attachment"],
                ],
                "html": {
                    "inline_resolved": 1,
                    "inline_unresolved": 1,
                    "scripts_removed": 1,
                    "links_disabled": 1,
                    "remote_host": "tracker.invalid",
                },
            },
            {"item": 1, "row": 1, "not_imported": None},
            {"item": 2, "row": None, "not_imported": "no_plain_body"},
            {"item": 3, "row": None, "not_imported": "no_plain_body", "encrypted_body": True},
        ],
        "attachments": {
            "notes.txt": {"sha256": sha(NOTES), "n_bytes": len(NOTES)},
            "report.zip": {"sha256": sha(REPORT), "n_bytes": len(REPORT)},
            "logo.png": {"sha256": sha(PNG), "n_bytes": len(PNG)},
        },
        "notes_occurrences_in_E1": [
            {"item": 0, "part": "2", "members": [0]},
            {"item": 0, "part": "3", "members": []},
            {"item": 1, "part": "2", "members": []},
            {"item": 2, "part": "2", "members": []},
        ],
        "report_zip": {
            "issues": {
                "../escape.txt": ["parent_traversal"],
                "/etc/abs.txt": ["absolute"],
                "C:\\win\\drive.txt": ["backslash", "drive_letter"],
                "dup.txt#5": ["duplicate_name"],
            },
            "read_state": {
                "locked.txt": "encrypted",
                "zeros.bin": "over_ratio_limit",
                "docs/notes.txt": "read",
            },
            "nesting": {"opened": "inner.zip", "depth_limited": "level2.zip"},
        },
        "truncated_zip": {"listed": ["a.txt", "b.txt", "c.bin"], "c.bin": "truncated"},
        "pst": {"variant": "Unicode, compressible encryption"},
    }
    (HERE / "expected.json").write_text(json.dumps(expected, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
