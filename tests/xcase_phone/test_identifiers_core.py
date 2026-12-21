"""XCASE-PHONE: deterministic phone-number and device-id parsing (`ident-v1`). Every number and
id here is synthetic (fictional ranges, the published example IMEI)."""

from __future__ import annotations

from pathlib import Path

import pytest
from ryuzaki_core.identifiers import (
    IdentifierColumnsError,
    parse_device_id,
    parse_phone,
    phone_collision_keys,
    record_identifiers,
    sms_backup_identifiers,
    telegram_contact_identifiers,
)
from ryuzaki_core.ingest.device_records import device_log_revision, read_device_log
from ryuzaki_core.schemas.clocks import DeviceLogDeclaration
from ryuzaki_core.schemas.identifiers import IdentifierColumnsDeclaration

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "xcase_phone"
DECL = IdentifierColumnsDeclaration.model_validate(
    {
        "columns": [
            {"column": "msisdn", "kind": "phone_number"},
            {"column": "imei", "kind": "imei"},
            {"column": "serial", "kind": "serial"},
            {"column": "adid", "kind": "advertising_id"},
        ]
    }
)


@pytest.mark.parametrize(
    ("raw", "status", "reason", "e164"),
    [
        ("+44 7700 900123", "e164", None, "+447700900123"),
        ("+1 (202) 555-0100", "e164", None, "+12025550100"),
        ("+447700900123", "e164", None, "+447700900123"),
        # Ambiguous: no country is ever guessed, whatever the digits look like.
        ("07700 900123", "ambiguous", "no_country", None),
        ("2025550100", "ambiguous", "no_country", None),
        ("447700900123", "ambiguous", "no_country", None),
        ("0044 7700 900123", "ambiguous", "international_prefix_without_country", None),
        ("12345", "short_code", None, None),
        ("BANKCO", "not_a_number", "letters", None),
        ("+999 1234 5678", "invalid", "unknown_country_code", None),
        ("+44 12", "invalid", "too_short", None),
        ("+1234567890123456", "invalid", "too_long", None),
        ("+44 7700 #900", "invalid", "bad_characters", None),
        ("   ", "invalid", "empty", None),
    ],
)
def test_phone_parsing(raw: str, status: str, reason: str | None, e164: str | None) -> None:
    p = parse_phone(raw)
    assert (p.status, p.reason, p.e164) == (status, reason, e164)
    assert p.original == raw  # the original is always kept


def test_phone_country_codes_of_each_length() -> None:
    assert parse_phone("+7 912 345 6789").country_code == "7"
    assert parse_phone("+44 7700 900123").country_code == "44"
    assert parse_phone("+353 85 123 4567").country_code == "353"


def test_collision_keys_join_forms_of_one_number_but_never_match() -> None:
    e164 = phone_collision_keys(parse_phone("+447700900123"))
    national = phone_collision_keys(parse_phone("07700 900123"))
    prefixed = phone_collision_keys(parse_phone("0044 7700 900123"))
    bare = phone_collision_keys(parse_phone("447700900123"))
    assert e164 & national and e164 & prefixed and e164 & bare
    assert not phone_collision_keys(parse_phone("12345"))
    assert not phone_collision_keys(parse_phone("BANKCO"))


@pytest.mark.parametrize(
    ("raw", "kind", "status", "reason", "value"),
    [
        ("490154203237518", "imei", "valid", None, "490154203237518"),
        ("49-015420-323751-8", "imei", "valid", None, "490154203237518"),
        ("490154203237519", "imei", "invalid", "check_digit_failed", None),
        ("49015420323751", "imei", "check_digit_absent", None, "49015420323751"),
        ("4901542032375101", "imeisv", "valid", None, "4901542032375101"),
        ("4901542032", "imei", "invalid", "wrong_length", None),
        ("49015420323751X", "imei", "invalid", "not_digits", None),
    ],
)
def test_imei(raw: str, kind: str, status: str, reason: str | None, value: str | None) -> None:
    d = parse_device_id(raw, "imei")
    assert (d.kind, d.status, d.reason, d.value) == (kind, status, reason, value)
    if value is not None:
        assert d.imei_body == "49015420323751"


def test_serial_and_advertising_id() -> None:
    assert parse_device_id(" SN-ab12CD34 ", "serial").value == "SN-ab12CD34"
    assert parse_device_id("ab", "serial").reason == "wrong_length"
    assert parse_device_id("a b c d", "serial").reason == "bad_characters"
    ad = parse_device_id("6F9619FF-8B86-D011-B42D-00CF4FC964FF", "advertising_id")
    assert ad.value == "6f9619ff-8b86-d011-b42d-00cf4fc964ff"
    assert parse_device_id("00000000-0000-0000-0000-000000000000", "advertising_id").reason == (
        "zeroed"
    )
    assert parse_device_id("not-a-uuid", "advertising_id").reason == "not_uuid"


def test_parsing_is_deterministic() -> None:
    assert parse_phone("07700 900123") == parse_phone("07700 900123")
    assert parse_device_id("490154203237518", "imei") == parse_device_id("490154203237518", "imei")


def test_sms_backup_addresses() -> None:
    ids = sms_backup_identifiers((FIX / "sms-a.xml").read_bytes())
    got = [(i.item, i.phone.status if i.phone else None) for i in ids]
    # Row 2 is an MMS-style group address: two numbers on one row.
    assert got == [
        (0, "e164"),
        (1, "ambiguous"),
        (2, "e164"),
        (2, "e164"),
        (3, "not_a_number"),
        (4, "short_code"),
    ]
    assert sms_backup_identifiers(b"time,id\n") == []


def test_telegram_shared_contacts() -> None:
    ids = telegram_contact_identifiers((FIX / "telegram-contacts.json").read_bytes())
    assert [(i.item, i.phone.status if i.phone else None) for i in ids] == [
        (1, "e164"),
        (2, "ambiguous"),
    ]
    assert telegram_contact_identifiers(b"{not json") == []


def test_record_columns_follow_the_device_log_record_ordinals() -> None:
    data = (FIX / "devices-b.csv").read_bytes()
    ids = record_identifiers(data, DECL)
    by = {(i.item, i.column): i for i in ids}
    assert by[(0, "msisdn")].phone is not None
    assert by[(0, "msisdn")].phone.reason == "international_prefix_without_country"
    assert by[(1, "imei")].device is not None and by[(1, "imei")].device.kind == "imeisv"
    assert by[(2, "imei")].device is not None and by[(2, "imei")].device.status == "invalid"
    assert (1, "serial") not in by  # empty cells are not identifiers
    decl = DeviceLogDeclaration(
        device_kind="other_device_log",
        time_column="time",
        record_id_column="id",
        time_format="iso_local",
        resolution_s=1,
        rounding="floor",
    )
    log = read_device_log(
        data,
        decl,
        case_id="c" * 32,
        file_id="E1",
        file_sha256="0" * 64,
        parse_revision=device_log_revision("0" * 64),
    )
    assert len(log.records) == 3 and {i.item for i in ids} == {0, 1, 2}


def test_a_declared_column_must_be_in_the_header() -> None:
    bad = IdentifierColumnsDeclaration.model_validate(
        {"columns": [{"column": "nope", "kind": "imei"}]}
    )
    with pytest.raises(IdentifierColumnsError) as e:
        record_identifiers((FIX / "devices-a.csv").read_bytes(), bad)
    assert e.value.code == "declaration_mismatch"
    with pytest.raises(ValueError):
        IdentifierColumnsDeclaration.model_validate(
            {"columns": [{"column": "a", "kind": "imei"}, {"column": "a", "kind": "serial"}]}
        )
