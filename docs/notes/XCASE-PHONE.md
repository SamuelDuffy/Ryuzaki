# XCASE-PHONE: phone numbers and device ids in cross-case correlation

Follows `docs/notes/XCASE.md`, which reported phone numbers and device ids as `not_parsed`.
Branch `xcase-phone-device`, from origin/main.

## What was built

- **Parser `ident-v1`** (`packages/core/ryuzaki_core/identifiers.py`). It is deterministic and
  versioned, and it keeps the original as written.
  - Phone numbers: a `+` number is E.164 (the `+` and digits, with separators removed) when its
    country code is an ITU-assigned code and it has 7 to 15 digits.
    - A number written without a country is `ambiguous` and never given one. That covers a
      national form and a `00` prefix (whose meaning depends on where it was dialled from).
    - 3 to 6 digits is a `short_code`, letters are `not_a_number` (an alphanumeric sender), and
      anything else is `invalid`. Each of these carries a reason code.
  - Device ids are typed by the declared column:
    - IMEI: 15 digits with a valid Luhn check digit. 14 digits is `check_digit_absent`, 16
      digits is an IMEISV, and a failing check digit is `invalid`.
    - Serial: kept as written after trimming.
    - Advertising id: a UUID, lower-cased. The all-zero id is `invalid` (`zeroed`).
- **Contract**: a new module, `schemas/identifiers.py`. `schemas/correlation.py` is now
  `xcase-v2`. It adds only:
  - fields `sms_address`, `shared_contact_phone` and `record_column`;
  - four collision reasons;
  - kind status `not_declared`;
  - `identifier_parser`.

  No hashed Phase 01 contract was edited.
- **Sources** (fields the readers already hold):
  - an SMS-backup XML's row `address` (the BT07 streaming parser; an MMS group address splits on `~`);
  - a Telegram export's shared contact cards (`contact_information.phone_number`, "contacts");
  - the declared identifier columns of record exhibits (`device_log_csv`). That reader covers
    both BT01 device logs and BT05 carrier sector records.
  - Calls: Telegram `phone_call` and Discord `Call` carry account ids, never numbers, so a call
    has no phone identifier.
- **API** (`apps/api/ryuzaki_api/identifiers.py`):
  - `GET`, `PUT` and `DELETE /v1/cases/{id}/exhibits/{file_id}/identifier-columns` manage the
    examiner's declaration. It is checked against the header, nothing is echoed, and it is
    stored bound to the exhibit SHA-256. Changes are audited as `identifier_columns_declared` /
    `_cleared`, with the declaration SHA-256 only.
  - `POST /v1/cases/{id}/identifiers {ref}` returns the parsed values. Showing any value is
    recorded first as `content_viewed`, kind `artifact_identifiers` (ids and counts only).
  - All four routes are refused during an ER07 review session.
- **Correlation** (`correlation.py`). The pool boundary, the audit in both cases, the
  identifiers-only results and the per-revision cache are unchanged.
  - A match is the same typed value: E.164 to E.164, or IMEI, IMEISV, serial or advertising id
    to the same type and value. A number with no country is never matched.
  - Collisions are listed and never counted as matches:
    - `same_digits_different_normalization`: an E.164 number against a country-less form, or
      against another country code with the same national number;
    - `same_digits_no_country`: both sides country-less;
    - `same_imei_body_different_form`: the same 14-digit IMEI body in another written form;
    - `same_serial_different_case`: serials that differ only in letter case.
  - Collision keys are the national significant number, the full digits, and the digits
    without a trunk `0` or a `00` + country code. Keys shorter than 6 digits are ignored.
  - Record hits carry `RecordLocator` refs. SMS and contact hits name the whole exhibit and
    count its rows.
- **UI**:
  - A "Parsed identifiers" section in the shared inspector (`ParsedIdentifiers.tsx`), for
    record and `.xml` exhibits. For a record exhibit it first has the identifier-column form
    (four labelled header-name fields). "Show identifiers" then lists a labelled table with
    the source, type, the value as written, the compared form and the status.
  - "Seen in other cases" labels the new fields, collision reasons and namespaces, and shows
    the other side's form for a collision. Its "Not compared" line now says why: no reader, or
    columns not declared.
  - The case history has wording for the new events and the view kind.
  - Registry: a new within-evidence module, `parsed-identifiers`.

## Decisions

- Device and record phone columns are read only once the examiner declares them. Header names
  are never guessed, matching the BT01 "only declared columns" rule.
- `00` is treated as ambiguous, not as international. It is the IDD in most countries but not
  all, so `ident-v1` never fixes a country from it. It only feeds collision keys.
- The country-code table is the ITU assigned list. National numbering plans, such as valid
  lengths per country, are not checked.

## HANDOFF gate

This lane ports no research method and shows no research output. It is examiner tooling: exact
equality of typed values, with collisions shown. A match is not evidence that two cases
concern the same person, line or device (`LIMITS` in the route).

## Tests

- `uv run pytest tests/xcase_phone tests/w1_g_api/test_correlation_identifiers.py tests/w1_g_api/test_correlation.py tests/w1_g_api/test_review_sessions.py`
  - The parser tests cover the ambiguity cases: national, `00` prefix, bare digits, short code,
    sender name, unassigned code. They also cover the IMEI forms, the serial and advertising
    id, and record ordinals equal to the device-log reader's.
  - The API tests cover the pool boundary, audit in both cases, no text in results, matches
    and every collision reason, the declaration lifecycle, view audit, and Telegram contacts.
- E2E (live API), from `apps/web`:
  `E2E_PORT=1407 E2E_API_PORT=1417 npx playwright test e2e/case-correlation-phone.spec.ts`
  (neighbours: `case-correlation`, `case-parser-compare`, `case-sectors`). It writes the
  screenshots `xcase-phone-identifiers.png` and `xcase-phone-seen.png` under `CASE_SHOTS=<dir>`.
- Fixtures: `tests/fixtures/synthetic_only/xcase_phone/`. They use fictional ranges (+44 7700
  900xxx, 555-01xx) and the published example IMEI.

## Known limits

- A Telegram shared contact card is not a message row (the importer skips empty-text items). Its
  number is therefore an exhibit-level identifier: it is found when the whole exhibit is queried
  or searched, and is not shown on a message row in the inspector.
- No vCard, contacts database or call-log XML reader exists yet, so those numbers are not parsed.
- IMSI, MEID, ICCID and MAC addresses are not typed in `ident-v1`.
- A serial is compared as written. Vendor-specific forms are not normalized.
