"""Parsed phone numbers and device identifiers (lane XCASE-PHONE; parser `ident-v1`).

Deterministic, versioned parsing of identifier values a reader already holds:
- the `address` of an SMS-backup XML row (BT07 export);
- the `contact_information.phone_number` of a Telegram shared contact card (contacts);
- the cells of device-log and cell-sector record exhibits (BT01, BT05) in the columns the
  examiner declares as identifier columns (`IdentifierColumnsDeclaration`). Only declared
  columns are read; a column is never guessed from its header name or its values.

Call records (Telegram `phone_call`, Discord `Call`) carry account ids, never numbers, so a call
has no phone identifier.

Phone numbers: a value written with a leading `+` is normalized to E.164 (`+` and the digits,
separators removed) when its country code is an ITU-assigned code and its length is 7 to 15
digits. Anything else written without a country (a national number, a `00` prefix, whose meaning
depends on the country it was dialled from) is `ambiguous`: kept as written with its digits, and
never given a country. The original is always kept.

Device ids are typed by the declared column: an IMEI (15 digits with a valid Luhn check digit; 14
digits is an IMEI without its check digit; 16 digits is an IMEISV), a vendor serial (kept as
written after trimming), or an advertising id (a UUID, compared lower-cased; the all-zero id a
device reports when tracking is limited is not an identifier).
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .artifacts import ArtifactRef
from .evidence import DIGEST_ID_PATTERN, _Frozen

IDENTIFIER_PARSER_VERSION: Literal["ident-v1"] = "ident-v1"
IDENTIFIER_VALUE_MAX = 64
IDENTIFIER_COLUMNS_MAX = 8
IDENTIFIERS_SHOWN_MAX = 200

PhoneStatus = Literal["e164", "ambiguous", "short_code", "not_a_number", "invalid"]
"""`e164`: normalized; `ambiguous`: digits with no stated country (never guessed); `short_code`:
3 to 6 digits (a service number, only meaningful inside one network); `not_a_number`: letters
(an alphanumeric sender id); `invalid`: a `+` number that cannot be E.164."""
PhoneReason = Literal[
    "no_country",
    "international_prefix_without_country",
    "unknown_country_code",
    "too_short",
    "too_long",
    "empty",
    "letters",
    "bad_characters",
]
DeclaredDeviceKind = Literal["imei", "serial", "advertising_id"]
DeviceIdKind = Literal["imei", "imeisv", "serial", "advertising_id"]
DeviceIdStatus = Literal["valid", "check_digit_absent", "invalid"]
DeviceReason = Literal[
    "check_digit_failed", "wrong_length", "not_digits", "not_uuid", "zeroed", "bad_characters"
]
IdentifierColumnKind = Literal["phone_number", "imei", "serial", "advertising_id"]
IdentifierSource = Literal["sms_backup_address", "telegram_shared_contact", "record_column"]
ArtifactIdentifiersStatus = Literal["parsed", "none", "not_declared", "not_parsed", "unavailable"]
"""`parsed`: identifiers listed; `none`: a reader parses identifiers here and found none;
`not_declared`: a record exhibit with no declared identifier columns; `not_parsed`: no reader
parses identifiers from this kind of artifact; `unavailable`: the source can't be read now."""


class ParsedPhoneNumber(_Frozen):
    original: str = Field(max_length=IDENTIFIER_VALUE_MAX)
    status: PhoneStatus
    reason: PhoneReason | None = None
    e164: str | None = Field(default=None, pattern=r"^\+[1-9]\d{6,14}$")
    country_code: str | None = Field(default=None, pattern=r"^[1-9]\d{0,2}$")
    digits: str | None = Field(default=None, pattern=r"^\d{1,40}$")
    """The digits as written, separators and a leading `+` removed (no country added)."""

    @model_validator(mode="after")
    def _check(self) -> ParsedPhoneNumber:
        if (self.status == "e164") != (self.e164 is not None):
            raise ValueError("only an e164 number has an E.164 form")
        if (self.e164 is None) != (self.country_code is None):
            raise ValueError("an E.164 form comes with its country code")
        return self


class ParsedDeviceId(_Frozen):
    original: str = Field(max_length=IDENTIFIER_VALUE_MAX)
    declared: DeclaredDeviceKind
    kind: DeviceIdKind
    status: DeviceIdStatus
    reason: DeviceReason | None = None
    value: str | None = Field(default=None, max_length=IDENTIFIER_VALUE_MAX)
    """The compared form: IMEI digits, the serial as written (trimmed), a lower-case UUID."""
    imei_body: str | None = Field(default=None, pattern=r"^\d{14}$")
    """IMEI and IMEISV: the 14-digit TAC and serial number shared by every written form."""

    @model_validator(mode="after")
    def _check(self) -> ParsedDeviceId:
        if (self.status == "invalid") != (self.value is None):
            raise ValueError("an invalid device id has no compared form")
        return self


class IdentifierColumn(_Frozen):
    column: str = Field(min_length=1, max_length=200)
    kind: IdentifierColumnKind


class IdentifierColumnsDeclaration(_Frozen):
    """The examiner's statement of which header columns of a record exhibit hold phone numbers
    or device ids, and of which type."""

    columns: tuple[IdentifierColumn, ...] = Field(min_length=1, max_length=IDENTIFIER_COLUMNS_MAX)

    @model_validator(mode="after")
    def _distinct(self) -> IdentifierColumnsDeclaration:
        names = [c.column for c in self.columns]
        if len(names) != len(set(names)):
            raise ValueError("each declared column is a different column")
        return self


class ParsedIdentifier(_Frozen):
    """One identifier value where the source holds it: an SMS-backup row ordinal, a Telegram
    message id, or a record's index and declared column."""

    source: IdentifierSource
    item: int = Field(ge=0)
    """SMS backup: the row's ordinal; Telegram: the message's position in the export; record:
    the record index."""
    column: str | None = Field(default=None, max_length=200)
    phone: ParsedPhoneNumber | None = None
    device: ParsedDeviceId | None = None

    @model_validator(mode="after")
    def _one(self) -> ParsedIdentifier:
        if (self.phone is None) == (self.device is None):
            raise ValueError("a parsed identifier is a phone number or a device id")
        return self


class ArtifactIdentifiersRequest(_Frozen):
    ref: ArtifactRef


class IdentifierColumnsState(_Frozen):
    file_id: str
    declaration: IdentifierColumnsDeclaration | None = None
    declaration_sha256: str | None = None


class ArtifactIdentifiersResponse(_Frozen):
    parser_version: Literal["ident-v1"] = IDENTIFIER_PARSER_VERSION
    ref: ArtifactRef
    snapshot_id: str = Field(pattern=DIGEST_ID_PATTERN)
    status: ArtifactIdentifiersStatus
    declaration: IdentifierColumnsDeclaration | None = None
    declaration_sha256: str | None = None
    identifiers: tuple[ParsedIdentifier, ...] = ()
    n_identifiers: int = Field(ge=0)
    """All parsed values of the artifact; at most `IDENTIFIERS_SHOWN_MAX` are listed."""
