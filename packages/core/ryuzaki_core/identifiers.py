"""Deterministic parsing of phone numbers and device identifiers (parser `ident-v1`).

See `ryuzaki_core.schemas.identifiers` for the rules. Nothing here guesses: a number written
without a country stays `ambiguous`, a device id is typed by the column the examiner declared,
and every parsed value keeps the original as written. Nothing is logged.

Sources (each a field a reader already holds):
- `sms_backup_identifiers`: the `address` of each row of an SMS-backup XML, read with the BT07
  streaming parser (an MMS group address lists numbers separated by `~`);
- `telegram_contact_identifiers`: `contact_information.phone_number` of a Telegram shared
  contact card;
- `record_identifiers`: the declared identifier columns of a device-log or cell-sector CSV,
  with the same record ordinals as the device-log reader (blank lines are not records).
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterator

from .export_parsers import stream_parser
from .export_parsers.compare import is_sms_backup
from .schemas.identifiers import (
    IDENTIFIER_VALUE_MAX,
    DeclaredDeviceKind,
    DeviceIdKind,
    DeviceIdStatus,
    IdentifierColumnsDeclaration,
    ParsedDeviceId,
    ParsedIdentifier,
    ParsedPhoneNumber,
)


# ITU-T E.164 assigned country calling codes (the ITU list of assigned country codes). Spare
# and reserved codes are absent, so a `+` number using one is `invalid`.
def _codes(table: str) -> frozenset[str]:
    return frozenset(table.split())


_CC1 = frozenset({"1", "7"})
_CC2 = _codes(
    "20 27 30 31 32 33 34 36 39 40 41 43 44 45 46 47 48 49 51 52 53 54 55 56 57 58 60 61 62 "
    "63 64 65 66 81 82 84 86 90 91 92 93 94 95 98"
)
_CC3 = _codes(
    "211 212 213 216 218 220 221 222 223 224 225 226 227 228 229 230 231 232 233 234 235 236 "
    "237 238 239 240 241 242 243 244 245 246 247 248 249 250 251 252 253 254 255 256 257 258 "
    "260 261 262 263 264 265 266 267 268 269 290 291 297 298 299 350 351 352 353 354 355 356 "
    "357 358 359 370 371 372 373 374 375 376 377 378 379 380 381 382 383 385 386 387 389 420 "
    "421 423 500 501 502 503 504 505 506 507 508 509 590 591 592 593 594 595 596 597 598 599 "
    "670 672 673 674 675 676 677 678 679 680 681 682 683 685 686 687 688 689 690 691 692 800 "
    "808 850 852 853 855 856 870 878 880 881 882 883 886 888 960 961 962 963 964 965 966 967 "
    "968 970 971 972 973 974 975 976 977 979 992 993 994 995 996 998"
)
_PHONE_SEPARATORS = re.compile("[ \\t\\u00a0\\-.()/]")
_DIGITS = re.compile(r"[0-9]+")
_LETTER = re.compile(r"[^\W\d_]")
_DEVICE_SEPARATORS = re.compile(r"[ \-/.]")
_SERIAL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]*")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
COLLISION_KEY_MIN = 6
"""Digit strings shorter than this are not compared for collisions (too many chance equals)."""


def country_code(digits: str) -> str | None:
    """The assigned country calling code `digits` (E.164, without `+`) starts with."""
    for n, codes in ((1, _CC1), (2, _CC2), (3, _CC3)):
        if digits[:n] in codes:
            return digits[:n]
    return None


def parse_phone(raw: str) -> ParsedPhoneNumber:
    """E.164 only for a `+` number with an assigned country code and 7 to 15 digits. A number
    written without a country (a national form, or a `00` prefix whose meaning depends on where
    it was dialled from) is `ambiguous` and never given one."""
    if len(raw) > IDENTIFIER_VALUE_MAX:
        return ParsedPhoneNumber(
            original=raw[:IDENTIFIER_VALUE_MAX], status="invalid", reason="too_long"
        )
    text = raw.strip()
    if not text:
        return ParsedPhoneNumber(original=raw, status="invalid", reason="empty")
    plus = text.startswith("+")
    body = _PHONE_SEPARATORS.sub("", text[1:] if plus else text)
    if not _DIGITS.fullmatch(body):
        if _LETTER.search(body):
            return ParsedPhoneNumber(original=raw, status="not_a_number", reason="letters")
        return ParsedPhoneNumber(original=raw, status="invalid", reason="bad_characters")
    if plus:
        if len(body) < 7:
            return ParsedPhoneNumber(
                original=raw, status="invalid", reason="too_short", digits=body
            )
        if len(body) > 15:
            return ParsedPhoneNumber(original=raw, status="invalid", reason="too_long", digits=body)
        cc = country_code(body)
        if cc is None:
            return ParsedPhoneNumber(
                original=raw, status="invalid", reason="unknown_country_code", digits=body
            )
        return ParsedPhoneNumber(
            original=raw, status="e164", e164="+" + body, country_code=cc, digits=body
        )
    if len(body) < 3:
        return ParsedPhoneNumber(original=raw, status="invalid", reason="too_short", digits=body)
    if len(body) <= 6:
        return ParsedPhoneNumber(original=raw, status="short_code", digits=body)
    if len(body) > 17:
        return ParsedPhoneNumber(original=raw, status="invalid", reason="too_long", digits=body)
    reason = "international_prefix_without_country" if body.startswith("00") else "no_country"
    return ParsedPhoneNumber(original=raw, status="ambiguous", reason=reason, digits=body)


def phone_collision_keys(p: ParsedPhoneNumber) -> frozenset[str]:
    """Digit strings under which two differently normalized numbers may be the same line: an
    E.164 number's national significant number and its full digits; an ambiguous number's
    digits, and those digits without a leading trunk `0`, or without an international `00`
    (and the assigned country code written after it). Never a match key."""
    if p.digits is None or p.status not in ("e164", "ambiguous"):
        return frozenset()
    d = p.digits
    if p.status == "e164":
        assert p.country_code is not None
        keys = {d, d[len(p.country_code) :]}
    elif d.startswith("00"):
        cc = country_code(d[2:])
        keys = {d, d[2:]} | ({d[2 + len(cc) :]} if cc is not None else set())
    elif d.startswith("0"):
        keys = {d, d[1:]}
    else:
        keys = {d}
    return frozenset(k for k in keys if len(k) >= COLLISION_KEY_MIN)


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _imei(raw: str, text: str) -> ParsedDeviceId:
    d = _DEVICE_SEPARATORS.sub("", text)
    kind: DeviceIdKind = "imeisv" if len(d) == 16 else "imei"
    bad = ParsedDeviceId(original=raw, declared="imei", kind=kind, status="invalid")
    if not _DIGITS.fullmatch(d):
        return bad.model_copy(update={"reason": "not_digits"})
    if len(d) not in (14, 15, 16):
        return bad.model_copy(update={"reason": "wrong_length"})
    if len(d) == 15 and not _luhn_ok(d):
        return bad.model_copy(update={"reason": "check_digit_failed"})
    status: DeviceIdStatus = "check_digit_absent" if len(d) == 14 else "valid"
    return ParsedDeviceId(
        original=raw, declared="imei", kind=kind, status=status, value=d, imei_body=d[:14]
    )


def parse_device_id(raw: str, declared: DeclaredDeviceKind) -> ParsedDeviceId:
    """A device id typed by its declared column. IMEI: 15 digits with a valid Luhn check digit,
    14 digits (check digit absent) or 16 digits (IMEISV), separators removed. Serial: as written,
    trimmed. Advertising id: a UUID, lower-cased; the all-zero id is not an identifier."""
    kind: DeviceIdKind = declared
    bad = ParsedDeviceId(
        original=raw[:IDENTIFIER_VALUE_MAX], declared=declared, kind=kind, status="invalid"
    )
    if len(raw) > IDENTIFIER_VALUE_MAX:
        return bad.model_copy(update={"reason": "wrong_length"})
    text = raw.strip()
    if declared == "imei":
        return _imei(raw, text)
    if declared == "serial":
        if not _SERIAL.fullmatch(text):
            return bad.model_copy(update={"reason": "bad_characters"})
        if len(text) < 4:
            return bad.model_copy(update={"reason": "wrong_length"})
        return ParsedDeviceId(
            original=raw, declared=declared, kind=kind, status="valid", value=text
        )
    if not _UUID.fullmatch(text):
        return bad.model_copy(update={"reason": "not_uuid"})
    value = text.lower()
    if set(value) <= {"0", "-"}:
        return bad.model_copy(update={"reason": "zeroed"})
    return ParsedDeviceId(original=raw, declared=declared, kind=kind, status="valid", value=value)


# -- sources ----------------------------------------------------------------------------------


def sms_backup_identifiers(data: bytes) -> list[ParsedIdentifier]:
    """Each row's `address` (BT07 streaming parser). Empty when `data` is not an SMS backup."""
    if not is_sms_backup(data):
        return []
    out = []
    for row in stream_parser.parse(data).rows:
        read = row.fields.get("address")
        if read is None or read.status != "ok" or not isinstance(read.value, str):
            continue
        for part in read.value.split("~"):
            if part.strip():
                out.append(
                    ParsedIdentifier(
                        source="sms_backup_address", item=row.ordinal, phone=parse_phone(part)
                    )
                )
    return out


def telegram_contact_identifiers(data: bytes) -> list[ParsedIdentifier]:
    """The phone number of each shared contact card in a Telegram chat export; `item` is the
    card's position in the export's `messages` array."""
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError):
        return []
    msgs = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(msgs, list):
        return []
    out = []
    for i, it in enumerate(msgs):
        card = it.get("contact_information") if isinstance(it, dict) else None
        number = card.get("phone_number") if isinstance(card, dict) else None
        if isinstance(number, str) and number.strip():
            out.append(
                ParsedIdentifier(
                    source="telegram_shared_contact", item=i, phone=parse_phone(number)
                )
            )
    return out


class IdentifierColumnsError(ValueError):
    """The declaration does not fit the file. `code` is fixed text; nothing is echoed."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _rows(data: bytes) -> tuple[list[str], Iterator[list[str]]]:
    try:
        text = data.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""))
        header = next(reader, None)
    except (UnicodeDecodeError, csv.Error):
        raise IdentifierColumnsError("unusable_content") from None
    if header is None:
        raise IdentifierColumnsError("unusable_content")
    return header, reader


def check_columns(data: bytes, decl: IdentifierColumnsDeclaration) -> list[str]:
    """The file's header; `declaration_mismatch` unless every declared column is in it once."""
    header, _ = _rows(data)
    if len(header) != len(set(header)) or any(c.column not in header for c in decl.columns):
        raise IdentifierColumnsError("declaration_mismatch")
    return header


def record_identifiers(data: bytes, decl: IdentifierColumnsDeclaration) -> list[ParsedIdentifier]:
    """Each non-empty declared cell of each record, parsed as its declared type."""
    header = check_columns(data, decl)
    _, reader = _rows(data)
    cols = [(header.index(c.column), c) for c in decl.columns]
    out = []
    index = 0
    try:
        for row in reader:
            if not row:
                continue
            for i, c in cols:
                cell = row[i] if i < len(row) else ""
                if not cell.strip():
                    continue
                parsed = (
                    ParsedIdentifier(
                        source="record_column", item=index, column=c.column, phone=parse_phone(cell)
                    )
                    if c.kind == "phone_number"
                    else ParsedIdentifier(
                        source="record_column",
                        item=index,
                        column=c.column,
                        device=parse_device_id(cell, c.kind),
                    )
                )
                out.append(parsed)
            index += 1
    except csv.Error:
        raise IdentifierColumnsError("unusable_content") from None
    return out
