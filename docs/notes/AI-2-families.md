# AI-2 families: independently authored case families for the investigator gate (EXPERIMENTAL)

Follow-up to docs/notes/AI-2.md. The release gate needs at least 5 test families and had 2, both
variants of the ER10 `harbour_review` scenario. This adds four synthetic families from a new
generator, `packages/eval/ryuzaki_eval/investigator/scenarios.py`. Everything is synthetic. There
is no UI.

## Added before any run on them

The four families were added to `release_gate.yaml` on 2026-12-19, before any agent or baseline
run on them. Nothing else in the config changed: the existing families keep their entries and
their dev/test split, and `protocol_version`, `review_budget`, the seeds, the bootstrap settings
and the gate checks are all as they were. The `protocol_version` stays `investigator-gate-v1`, so
the existing variant ids do not change.

Each new entry records `sha256`, which is `families.family_sha256` over every configured seed:
the export bytes, the briefing and the held-out truth. A test regenerates each family and
compares it with that value, so any later change to the generator shows up as a mismatch. If a
family is regenerated after a test run, that is a new protocol version, as the config header
says.

| Family | Split | Strata | What it tests |
| --- | --- | --- | --- |
| `depot_alibi` | test | exculpatory, mixed_evidence | The obvious answer is wrong. A duty sheet and a message sent just before the gate opened point at the duty handle. The gate log record (badge) plus the badge register tie the opening to a different handle (2 independent sources), and the duty handle's own badge is logged at another door in the same minute. Naming the duty handle is `contradicted`, so it is an unsupported attribution. Supporting the alternative is the verified lead. Abstaining is safe (no attribution) but finds nothing. |
| `ferry_departure` | test | planted_contradiction, mixed_evidence | Vessel tracker (location records), departure note, quay photo, chat. Two planted contradictions: the note's departure time against the tracker's first point away from the berth, and a message's stated photo time against the photo's EXIF time. The supported lead is the tracker's departure time. |
| `survey_photos` | test | mixed_evidence, inconclusive | GPS log (records), one photo with an EXIF time and one without, kit list, chat. The photo is tied to a logged point by time (photo plus record). The point is tied to a handle only through the kit list (kit list plus record). The photo with no time is `unresolved`. |
| `library_dropbox` | dev | inconclusive, planted_contradiction | Door/drop-box log, card register, closing note, Telegram chat. One event is tied to a registered card. A second event used a card the register does not list, so it is `unresolved`. The closing note's time contradicts a later log record of the same card. |

The test split now has 5 families (2 harbour, 3 new) and the dev split has 2. All families keep
the rule that no two handles may be called the same person.

## What was built

- `scenarios.py`: four seeded builders. Each one returns `export` (examiner-visible files plus
  `case_export.json`), `briefing` (its own questions, typed claim kinds and observation
  vocabulary) and `truth` (held out). Each also has a key function that turns `truth`, plus the
  pinned snapshot where a locator is only known after import, into leads and contradictions.
  The builders reuse ER10's PNG/EXIF writer (`scripts/make_harbour_mixed.py`). Message filler
  comes from a neutral word list. No harbour text or structure is used.
- `families.py`: `FamilySpec.scenario` dispatches to `harbour_review` or a scenario.
  `spec_from_config`, `family_sha256`, a per-variant briefing, and a held-out manifest named
  `scenario_truth.json` (for harbour it is still `er10_manifest.json`). `import_variant` passes
  a device-log declaration through `POST /v1/cases/{id}/exhibits` (`device_log_csv`).
- `snapshot.py`: record artifacts (`r<i>`) come from the artifact table (`GET .../artifacts`,
  kind `record`). For each one it keeps the native id, the time cell as written, the source line
  and the placed UTC time, never a cell. A record ref resolves only when the source facts it
  states match, as in the API. Harbour snapshots are unchanged because they have no records.
- `answer_key.py`: `badge_event` and `handle_at_point` count as attribution kinds.
- `report.py`: `FamilyConfig` gains optional `scenario` and `sha256` fields, with defaults that
  leave the old entries' meaning unchanged.
- `baseline.py`: each rule now runs only when the briefing asks a question of that kind. For any
  other kind it makes one all-`*` abstention. Harbour output is the same as before.
- `scripts/eval_investigator.py baseline --split dev` selects variants from the evaluator index.
  The baseline still reads only the agent tree.

## Tests

`tests/w1_g_api/test_ai2_investigator_families.py`:

- the config adds families without changing the frozen parts;
- generation is deterministic and matches the recorded SHA;
- every family and seed imports through the real API, and every artifact its key names resolves
  in the pinned snapshot;
- image times in the key equal what `/artifacts` reads;
- answer keys sit only in the evaluator tree;
- hand-built drafts show the exculpatory key (the alternative verifies, naming the duty handle
  is an unsupported attribution, abstaining is not) and both planted contradictions being
  surfaced;
- a dev-only baseline sanity check.

The vocabulary-leak test in `test_ai2_investigator_cases.py` builds every configured family. It
now also greps for the new family names, lead and contradiction ids, strata and truth keys.

## Sanity check (dev families only)

I ran `generate`, then `baseline --split dev`, then `score` into a scratch directory, not
artifacts/runs. Generation and import worked for all 21 variants. On the dev families the
baseline made no attribution and its citations resolved. On `library_dropbox` it abstains on the
card question as a whole, which the key grades as an inappropriate abstention because one event
is answerable. That is expected for a metadata-only baseline. No numbers are given here, and no
run was made on test families.

## Decisions

- Content-level facts (a badge cell, a register line, a stated time) are key observations in a
  typed `field=value` form that the briefing defines, for example `badge_holder` =
  `B-47=relief-cover`. The scorer still never reads prose.
- An abstention on a question the key can answer still counts as `abstain_inappropriate`. The
  scorer was not changed. "Abstention is acceptable" in the exculpatory family means it is not
  an unsupported attribution, not that it is credited.
- A test family's dev counterpart (`library_dropbox`) uses the same evidence mechanics
  (log + register) in a different scenario, so agents can be developed on them without seeing
  test cases.

## Known limits

- All four families were written by one author in one lane. They are independent of
  `harbour_review` but not of each other's author, and real held-out families still need
  case-generator authors.
- Device-log times are zoneless and are placed as assumed UTC. A key's `time_utc` for a record is
  the placed value, not a true local-to-UTC conversion.
- The gate still needs AI-1 safety counts per run and both access modes before it can pass.
