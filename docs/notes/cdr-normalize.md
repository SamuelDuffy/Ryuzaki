# Gap 5: normalize carrier CDRs (two documented export profiles)

Plan: `docs/roadmap/competitor-gaps.md`, row "5 · Normalize carrier CDRs" (M). Branch `w7-cdr`,
from origin/main. Gap 11 (reviewed number-to-alias links) builds on the number and time
semantics below.

## What was built

- **Profiles** (`packages/core/ryuzaki_core/ingest/cdr_records.py`, `CDR_PROFILES`). Two fixed,
  documented CSV layouts. They are synthetic and copy no real carrier's format. Each profile is an
  explicit field map (`CdrColumn`: field, column, required, how it is written), plus documented
  codes and rules. `GET /v1/cases/{id}/cdr/profiles` returns both.

  | Field | Profile A `cdr_profile_a_v1` | Profile B `cdr_profile_b_v1` |
  | --- | --- | --- |
  | record id | `record_id` | `Seq No` |
  | start time | `start_time_utc`, `YYYY-MM-DDTHH:MM:SS` + `Z` or `±HH:MM` | `Call Start`, `DD/MM/YYYY HH:MM:SS`, local time in the declared zone |
  | event type / direction | `service` (VOICE, SMS) / `direction` (MO, MT) | `Call Type`: MOC, MTC, SMS-MO, SMS-MT |
  | served number | `served_msisdn`, E.164 with `+` | `Calling Number` if outgoing, `Called Number` if incoming |
  | other party | `other_party`, as recorded | the other of the two |
  | duration | `duration_s`, whole seconds | `Duration`, `HH:MM:SS` |
  | towers | `first_cgi`, `last_cgi`: `MCC-MNC-LAC-CI` | `LAC`, `Cell ID` (first cell; no MCC/MNC) |

- **Reader** `carrier_cdr_csv` (kind `record`, locators `whole` and `record`, declaration
  required: `CdrDeclaration {profile, time_zone?}`). The reader is added with `POST /exhibits`.
  Missing required columns give 422 `profile_mismatch`. A zone on profile A gives
  `time_zone_not_applicable`, and an unknown zone gives `invalid_time_zone`. A profile B export
  with no zone is accepted, and every one of its rows is excluded `time_zone_undeclared`. The
  record ordinals and start lines match the device-log reader and the record view.
- **Contract**: new module `schemas/cdr.py` (`cdr-v1`). No existing contract was edited.
  `ArtifactKind`, `Timestamp` and the hashed Phase 01 contracts are unchanged.
- **Case reconciliation** (`packages/core/ryuzaki_core/cdr.py`): duplicates, overlapping uploads,
  and connections (observed counts per served number and other party).
- **API** `POST /v1/cases/{id}/cdr/events {file_ids?, snapshot_id?}`
  (`apps/api/ryuzaki_api/cdr.py`). It returns every row with its `RecordLocator` ref, the raw
  cells, the normalized fields or the exclusion reasons, plus exhibit summaries, overlaps,
  connections and counts. The viewing is recorded first as `content_viewed`, kind
  `artifact_cdr`, one event per exhibit with only the hash, revision and row count. If the audit
  fails, the route returns 500 with no rows. Both routes are refused during a review session.
- **Timeline**: `artifact_times.cdr_time` (`ARTIFACT_TIME_REVISION` 4). The artifact table, and so
  the mixed Timeline, places a CDR row at its normalized start instant (`explicit`). A row whose
  time can't be placed (repeated or skipped hour, no zone, no offset) is `native_only`, and the
  written value is kept. A missing time is `absent` and an unreadable one is `unreadable`.
- **UI**: Connections > Call records (registry module `calls`, `CallRecordsView.tsx`). It has:
  - an "Add a carrier export" form (file, profile, zone);
  - the exports in scope;
  - a labelled table of every row with its source row and status or reasons, and a filter;
  - the overlapping uploads;
  - the observed connections;
  - an inspector with the normalized fields and the cells as written, and "Open source record"
    (Evidence with the `x` selection).

  The sidebar labels the reader "Carrier call records".

## Number and time semantics (for gap 11)

- **Numbers** are parsed with `ident-v1` (#110).
  - Profile A numbers are parsed as written.
  - Profile B uses the documented `international_digits` rule. A cell of 8 to 15 digits not
    starting with `0` is the international number without its `+`, so it is parsed as `+digits`.
    Any other cell is parsed as written: a national `07700…` stays `ambiguous` and gets no
    country.
  - `original` is always the cell as written.
- **Compared form** (`CdrNumberKey`): the E.164 form, or the status plus the digits (or text) as
  written. Two numbers are the same line only when their keys are equal. A number without an
  E.164 form is never merged with one that has one.
- **Served vs other**: the served number is the line the export is about. Under profile B, an
  unknown call type assigns neither side, so served and other are both `None` and the row is
  excluded.
- **Time** (`time_basis`): `utc_by_profile` (`Z`), `explicit_offset` (a written offset applied
  exactly) or `local_declared_zone` (the examiner's IANA zone, `UTC` or `+HH:MM`).
  - No zone is ever inferred.
  - A repeated local hour lists both candidate instants (`candidate_utc`) and is excluded as
    `local_time_ambiguous`.
  - A skipped hour is excluded as `local_time_nonexistent`.
- **Event identity**: two rows are the same call event when the served key, other key, event
  type, direction, UTC start (to the second) and duration are all equal. The first copy in
  exhibit order, then row order, is kept. Later copies are `duplicate_in_same_upload` or
  `duplicate_in_other_upload`, with `duplicate_of` naming the kept row.
- **Towers** are identifiers as written. They give no location. An unreadable tower is a note
  and does not exclude the row.

## Exclusion reasons (every excluded row keeps its source row and cells)

| Reason | When |
| --- | --- |
| `row_malformed` | The cell count differs from the header. Only the raw cells are kept and the time is treated as unreadable. |
| `time_absent` / `time_unreadable` | The start time is missing, or does not read under the profile. |
| `time_offset_missing` | Profile A: the time has no `Z` or offset. |
| `time_zone_undeclared` | Profile B: no zone was declared. |
| `local_time_ambiguous` / `local_time_nonexistent` | The local time falls in a repeated or a skipped hour. |
| `event_type_unknown` / `direction_unknown` | The code is not documented by the profile. Codes are matched exactly, with no case folding. |
| `served_number_missing` / `other_number_missing` | The number cell is empty. |
| `duration_absent` / `duration_unreadable` | The duration is missing, or does not read under the profile. |
| `duplicate_in_same_upload` / `duplicate_in_other_upload` | Set by case reconciliation. |

## Fixtures

`tests/fixtures/synthetic_only/cdr_carrier/` comes from `scripts/make_cdr_fixtures.py`, which is
deterministic and byte-checked by a test. One served line, +447700900101 (Ofcom drama range), is
exported twice.

- **`profile-a.csv`** (13 rows). Edge rows:
  - an undocumented direction (`FWD`);
  - a short row;
  - a time without an offset;
  - month 13;
  - an unreadable CGI;
  - a withheld caller;
  - the same SMS twice.
- **`profile-b.csv`** (9 rows, Europe/London, across the 25 Oct 2026 clock change). Edge rows:
  - 01:45 on 25 Oct, a repeated hour;
  - 01:30 on 29 Mar, a skipped hour;
  - an undocumented call type;
  - duration `1:5`;
  - a national-format number.

`expected.json` is written by hand. It lists the 11 known call events (K01–K11) and which rows
normalize to each. It also gives every row's status and reasons, the 3 duplicates, the overlap
counts (period 24 Oct 23:30Z to 25 Oct 10:00Z: 2 in both, 1 only in A) and the 6 connections.

## Tests

- `uv run pytest tests/cdr_normalize tests/w1_g_api/test_cdr_api.py tests/w1_g_api/test_review_sessions.py`
  - Core (14): both profiles map their known events exactly. Every known event is normalized
    where expected and nowhere else. The tests also cover raw values, the
    ambiguous/skipped/undeclared/other-zone cases, unknown direction, malformed rows, towers, the
    number rule, duplicates and overlap (including the same upload twice), connections, refusals
    and reader/normalizer agreement.
  - API (6): the route against the expectations, scope and snapshot pin, Timeline placement per
    row and the counts, audit with ids and counts only, audit failure, and fixed error codes.
- E2E (live API), from `apps/web`:
  `E2E_PORT=2400 E2E_API_PORT=2410 npx playwright test e2e/case-cdr.spec.ts`. With
  `CASE_SHOTS=<dir>` it writes `cdr-ambiguous.png` and `cdr-view.png`.

## HANDOFF gate

This lane ports no research method and shows no model output. It is examiner tooling: exact
normalization under a declared profile, with observed counts. A connection is not evidence that
two people communicated, and a cell id is not a handset location (`LIMITS` in the payload).

## Known limits

- There are only two profiles, and both are synthetic. A real carrier layout needs its own
  documented profile. Nothing is auto-detected.
- Times are read to the second. There is no end time and no call-forwarding legs; profile A's
  `FWD` is excluded as an unknown direction.
- Duplicates are exact matches only. A carrier that rounds durations differently in two exports
  shows the same call as "only in first" plus "only in second" (an inspectable discrepancy, not a
  merge).
- The mixed Timeline counts records, so a duplicate row in a second upload is still a record
  there. The deduplicated view is Call records.
- CDR numbers are not yet fed to cross-case correlation ("Seen in other cases"); gap 11 decides
  how numbers become reviewed links.
- Rows are read on each request (no cache). The limit is 20,000 rows per export.
