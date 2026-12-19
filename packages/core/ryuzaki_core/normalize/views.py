"""The two parallel text views (outline 06.4).

VIEW 1 (style-preserving): only encoding and line endings are normalized. Case,
punctuation, emoji, whitespace, spelling and abbreviations are left untouched.

VIEW 2 (sensitive-token masked): emails, URLs, phone numbers, @handles, long
numeric IDs and caller-supplied names are replaced by typed placeholders such as
``<EMAIL>``. Phone numbers need a separator or a leading ``+``; bare digit runs of
9+ digits become ``<ID>`` (so an unformatted phone number is masked as ``<ID>``).
Placeholders add ``<``/``>`` characters, so punctuation-sensitive
features should be computed on the style view (the masking counts are returned
so callers can account for what was replaced).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

PLACEHOLDER_URL = "<URL>"
PLACEHOLDER_EMAIL = "<EMAIL>"
PLACEHOLDER_PHONE = "<PHONE>"
PLACEHOLDER_HANDLE = "<HANDLE>"
PLACEHOLDER_ID = "<ID>"
PLACEHOLDER_NAME = "<NAME>"

_BOM = "﻿"


def style_view(text: str) -> str:
    """Normalize encoding artefacts and line endings only.

    - CRLF and lone CR become LF.
    - A leading byte-order mark is removed.
    - Unicode is put in NFC form (canonical composition only; NFKC is NOT used
      because it would fold deliberate full-width or stylised characters).
    """
    if text.startswith(_BOM):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return unicodedata.normalize("NFC", text)


_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.IGNORECASE)
# Sentence punctuation after a URL is the writer's, not part of the URL.
_URL_TRAILING = ".,;:!?)]}"
_EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_HANDLE_RE = re.compile(r"(?<![\w@])@[A-Za-z0-9_](?:[A-Za-z0-9_.]{0,38}[A-Za-z0-9_])?")
_PHONE_RE = re.compile(r"(?<![\w+])\+?\d[\d ().-]{5,}\d(?!\w)")
_ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ID_RE = re.compile(r"(?<!\w)\d{9,}(?!\w)")
_MIN_PHONE_DIGITS = 7


@dataclass(frozen=True)
class MaskedText:
    """Masked text plus how many replacements of each placeholder type were made."""

    text: str = field(repr=False)
    replacements: dict[str, int]


def mask_sensitive(text: str, known_names: Iterable[str] = ()) -> MaskedText:
    """Return VIEW 2 of `text`.

    `known_names` are exact strings (e.g. other participants' speaker names or
    known usernames) replaced case-sensitively by ``<NAME>``; longest first.
    Masking is regex based and conservative: it will miss some PII (street
    addresses and unlisted personal names are not detected).
    """
    counts: dict[str, int] = {}

    def _sub(pattern: re.Pattern[str], placeholder: str, value: str) -> str:
        new, n = pattern.subn(placeholder, value)
        if n:
            counts[placeholder] = counts.get(placeholder, 0) + n
        return new

    def _url(match: re.Match[str]) -> str:
        url = match.group(0)
        trail = len(url) - len(url.rstrip(_URL_TRAILING))
        counts[PLACEHOLDER_URL] = counts.get(PLACEHOLDER_URL, 0) + 1
        return PLACEHOLDER_URL + url[len(url) - trail :]

    out = _URL_RE.sub(_url, text)
    out = _sub(_EMAIL_RE, PLACEHOLDER_EMAIL, out)
    out = _sub(_HANDLE_RE, PLACEHOLDER_HANDLE, out)

    def _phone(match: re.Match[str]) -> str:
        candidate = match.group(0)
        digits = sum(ch.isdigit() for ch in candidate)
        # Separator-free digit runs are left to the <ID> rule (>= 9 digits).
        if candidate.isdigit() or digits < _MIN_PHONE_DIGITS or _ISO_DATE_RE.fullmatch(candidate):
            return candidate
        counts[PLACEHOLDER_PHONE] = counts.get(PLACEHOLDER_PHONE, 0) + 1
        return PLACEHOLDER_PHONE

    out = _PHONE_RE.sub(_phone, out)
    out = _sub(_ID_RE, PLACEHOLDER_ID, out)
    names = sorted({n for n in known_names if n.strip()}, key=len, reverse=True)
    if names:
        name_re = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(n) for n in names) + r")(?!\w)")
        out = _sub(name_re, PLACEHOLDER_NAME, out)
    return MaskedText(text=out, replacements=counts)
