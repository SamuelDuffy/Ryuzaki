"""file-triage core: the signature detector, claim checks and the hash-set CSV reader. Every
input is synthetic bytes built here (wrong extensions on purpose)."""

from __future__ import annotations

import io
import struct
import zipfile

import pytest
from pydantic import ValidationError
from ryuzaki_core.file_checks import (
    HashSetError,
    check_type,
    detect_type,
    extension_of,
    parse_hash_set,
)
from ryuzaki_core.schemas.file_checks import FileTypeCheck, TypeClaim


def _zip(names: list[str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, "x")
    return buf.getvalue()


def _pe() -> bytes:
    data = bytearray(b"MZ" + b"\x00" * 0x7E)
    struct.pack_into("<I", data, 0x3C, 0x40)
    data[0x40:0x44] = b"PE\x00\x00"
    return bytes(data)


def _bmp() -> bytes:
    body = bytearray(b"BM" + b"\x00" * 28)
    struct.pack_into("<I", body, 2, len(body))
    return bytes(body)


@pytest.mark.parametrize(
    ("data", "media_type", "signature"),
    [
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, "image/png", "png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 8, "image/jpeg", "jpeg_soi"),
        (b"GIF89a" + b"\x00" * 8, "image/gif", "gif"),
        (b"II*\x00" + b"\x00" * 8, "image/tiff", "tiff"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp", "riff_webp"),
        (b"RIFF\x00\x00\x00\x00WAVEfmt ", "audio/wav", "riff_wave"),
        (b"%PDF-1.7\n", "application/pdf", "pdf"),
        (b"\n\n%PDF-1.4\n", "application/pdf", "pdf"),
        (_zip(["a.txt"]), "application/zip", "zip"),
        (
            _zip(["[Content_Types].xml", "word/document.xml"]),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "zip",
        ),
        (
            _zip(["[Content_Types].xml", "xl/workbook.xml"]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "zip",
        ),
        (b"PK\x03\x04broken", "application/zip", "zip"),
        (b"\x1f\x8b\x08\x00", "application/gzip", "gzip"),
        (b"SQLite format 3\x00" + b"\x00" * 8, "application/vnd.sqlite3", "sqlite3"),
        (b"\x7fELF\x02\x01", "application/x-elf", "elf"),
        (_pe(), "application/vnd.microsoft.portable-executable", "pe"),
        (b"ID3\x04\x00", "audio/mpeg", "id3"),
        (b"\x00\x00\x00\x18ftypisom\x00\x00", "video/mp4", "iso_bmff_ftyp"),
        (b"\x00\x00\x00\x18ftypqt  \x00\x00", "video/quicktime", "iso_bmff_ftyp"),
        (b"\x00\x00\x00\x18ftypheic\x00\x00", "image/heic", "iso_bmff_ftyp"),
        (_bmp(), "image/bmp", "bmp"),
    ],
)
def test_signatures(data: bytes, media_type: str, signature: str) -> None:
    d = detect_type(data)
    assert (d.method, d.media_type, d.signature) == ("signature", media_type, signature)
    assert d.label


def test_text_and_nothing() -> None:
    assert detect_type("plain text, café\n".encode()).media_type == "text/plain"
    assert detect_type(b"\xef\xbb\xbfwith a BOM").method == "utf8_text"
    assert detect_type(b"MZ not a program").method == "utf8_text"  # no PE header: just text
    assert detect_type(b"BM is text too").method == "utf8_text"  # no matching BMP size
    for data in (b"", b"\x00\x01\x02\x03", b"text\x00with a NUL", b"\xff\xfe\xfd"):
        assert detect_type(data).method == "none"
        assert detect_type(data).media_type is None


def test_extension_of() -> None:
    assert extension_of("Photo.JPG") == ".jpg"
    assert extension_of("dir/archive.tar.gz") == ".gz"
    assert extension_of(r"C:\x\report.pdf") == ".pdf"
    for name in (None, "", "README", ".bashrc", "x.", "x.a b"):
        assert extension_of(name) is None


def test_claims_and_statuses() -> None:
    png = detect_type(b"\x89PNG\r\n\x1a\n" + b"\x00" * 8)
    status, claims = check_type(png, "camera.jpg")
    assert status == "mismatch"
    assert [(c.value, c.recognised, c.consistent) for c in claims] == [(".jpg", True, False)]
    assert check_type(png, "camera.png")[0] == "consistent"
    assert check_type(png, "camera.PNG", "image/png; name=x")[0] == "consistent"
    # The extension agrees, the declared type does not: still a mismatch.
    assert check_type(png, "camera.png", "image/jpeg")[0] == "mismatch"
    # Aliases and generic types.
    jpeg = detect_type(b"\xff\xd8\xff\xe0")
    assert check_type(jpeg, None, "image/jpg")[0] == "consistent"
    status, claims = check_type(jpeg, "blob.bin", "application/octet-stream")
    assert status == "no_claim"
    assert all(not c.recognised and c.consistent is None for c in claims)
    assert check_type(jpeg, None)[0] == "no_claim"
    # Text claims accept text content; a document claim does not.
    text = detect_type(b"hello\n")
    assert check_type(text, "chat.json", "application/json")[0] == "consistent"
    assert check_type(text, "notes.eml", "message/rfc822")[0] == "consistent"
    assert check_type(text, "photo.jpg")[0] == "mismatch"
    # A docx is a ZIP: a .zip claim accepts it, a .docx claim refuses a plain ZIP.
    docx = detect_type(_zip(["[Content_Types].xml", "word/document.xml"]))
    assert check_type(docx, "bundle.zip")[0] == "consistent"
    assert check_type(detect_type(_zip(["a.txt"])), "letter.docx")[0] == "mismatch"
    # Unidentified content is never a mismatch; unread bytes are not_read.
    none = detect_type(b"\x00\x01")
    status, claims = check_type(none, "photo.jpg")
    assert status == "undetermined"
    assert claims[0].recognised and claims[0].consistent is None
    assert check_type(None, "photo.jpg", "image/jpeg")[0] == "not_read"


def test_the_contract_keeps_the_status_honest() -> None:
    base = {"detector": "d", "detector_version": "1"}
    with pytest.raises(ValidationError):
        FileTypeCheck(**base, method=None, status="consistent")
    with pytest.raises(ValidationError):  # a mismatch needs a disagreeing claim
        FileTypeCheck(
            **base,
            method="signature",
            signature="png",
            detected_media_type="image/png",
            status="mismatch",
        )
    with pytest.raises(ValidationError):  # an unrecognised claim is not judged
        FileTypeCheck(
            **base,
            method="none",
            claims=(
                TypeClaim(source="extension", value=".bin", recognised=True, consistent=None),
                {"source": "extension", "value": ".x", "recognised": False, "consistent": False},
            ),
            status="undetermined",
        )


H1, H2 = "a" * 64, "b" * 64


def test_hash_set_formats() -> None:
    plain = f"# a comment\n\nsha256,file_name\n{H1},one.png\n{H2.upper()},\n{H1},\n".encode()
    assert parse_hash_set(plain) == {H1: "one.png", H2: None}
    nsrl = f'"SHA-256","MD5","FileName"\n"{H1}","x","report.pdf"\n'.encode()
    assert parse_hash_set(b"\xef\xbb\xbf" + nsrl) == {H1: "report.pdf"}
    assert parse_hash_set(f"SHA256\n{H2}\n".encode()) == {H2: None}


@pytest.mark.parametrize(
    ("data", "code", "line"),
    [
        (f"sha256\n{H1}\nzz\n".encode(), "hash_set_invalid", "Line 3"),
        (b"md5,name\nx,y\n", "hash_set_invalid", "Line 1"),
        (b"\xff\xfe", "hash_set_invalid", None),
        (b"", "hash_set_empty", None),
        (b"sha256,name\n", "hash_set_empty", None),
    ],
)
def test_hash_set_errors(data: bytes, code: str, line: str | None) -> None:
    with pytest.raises(HashSetError) as e:
        parse_hash_set(data)
    assert e.value.code == code
    if line:
        assert e.value.message.startswith(line)
    assert "zz" not in e.value.message
