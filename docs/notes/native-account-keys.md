# Native account keys (fix-native-account-keys)

The bug was found by the RP06 lane (see `docs/notes/RP06.md`, flag `name_has_several_native_ids`).
The Telegram and Discord importers keyed accounts by display name. Two different users with
the same display name became one speaker and one `AccountRef`. That pooled two writers into one
known or questioned sample in comparisons, Cross-compare, the Evidence account filter,
Communications, Writing features and Style change.

## Reproduction

The synthetic fixture has two Telegram users named "Sam" (`from_id` user1001 and user2002) and
two Discord authors named "Sam" (`author.id` 111 and 222). Before the fix each export gave one
speaker and one account ref. After the fix each gives two.
`tests/w1_b_ingest/test_native_account_keys.py` covers this case plus the RP06 fixture
`context_mixed/E2-crew-chat.json`, which contains a real collision: "Dana Reyes" with ids user7
and user12.

## What changed

- **Core parse** (`ingest/parsers.py`, `ingest/importers.py`):
  - `RawMessage.speaker_id` holds the platform's account id (Telegram `from_id`, Discord
    `author.id`).
  - An account is now (native id, display name).
  - When one display name belongs to more than one account in an export, each account with an
    id gets the speaker name `Name (id …1234)`. The suffix is the shortest tail of 4 or more
    characters that tells it apart. Telegram's `user` prefix is dropped first, so user7 becomes
    `…7`. If no tail is unique, or the label is already taken, the whole id is used. This is
    done by `account_labels`.
  - An account without an id keeps the bare name.
  - With no collision, nothing changes.
  - A renamed account (one id, two names) stays two speakers, exactly as before. It is not
    merged. Merging is the examiner's decision, through links.
- **Projection** (`ingest/projection.py`):
  - With a native id, `account_ref` adds the id to the key.
  - Without one, the key is the label alone. The digest is the same as before, so WhatsApp,
    Slack, text, JSON, mapped and email account refs are unchanged.
  - `event_identity_basis(event)` reads the basis from an event alone. It compares the
    event's ref with the label-only ref.
- **Identity basis** (new module `schemas/account_identity.py`, `IdentityBasis`):
  - The values are `native_id`, `email_address` and `display_name_only`.
  - `display_name_only` covers WhatsApp, Slack, chat text and mapped files, and a
    Telegram/Discord message without an id. It means same-name merging cannot be ruled out.
  - No hashed Phase 01 contract was touched. The basis is carried beside the account in:
    - `SpeakerSummary.identity_basis` (file preview);
    - `CrossAccount.identity_basis`;
    - `CommunicationAccountsPage.identity_basis` (a map from account ref to basis), which is
      the list behind the Evidence account filter.
- **Contacts and calls** (`context_views.py`, RP06):
  - Contacts are now keyed by the Phase 01 account ref, not the label.
  - A context-reader sender maps to the imported account of its message (by native message
    id). Otherwise it gets the importer's own rule.
  - The two "Dana Reyes" accounts are now two contacts. Each is flagged `display_name_shared`:
    the bare name is kept as a display name. Before, they were one contact flagged
    `name_has_several_native_ids`.
  - The UI wording of `display_name_shared` now says "another account" instead of "another
    address", because it now applies to chat as well as email.
- **Stored previews** (`cases.py`, one condition): when a case file's stored preview was
  written by a different `PARSER_VERSION`, opening the case re-reads the kept bytes once. The
  speaker choice then offers the split accounts. If the bytes can't be read, the stored facts
  stay.

## Versions and pinned values (deliberate)

- `INGEST_REVISION` went from 1 to 2, so `PARSER_VERSION` is now `textstyle-core-ingest-2+…`.
  The version rule asks for this: parsing output (speaker names) changes for collision exports.
- `PROJECTION_REVISION` went from 1 to 2. The rule asks for this because account refs change
  for Telegram and Discord.
- Consequences:
  - Every `parse_revision` changes, for every importer, because it digests both values.
  - So every case snapshot id changes.
  - Reproducibility manifests made before the fix report `dependencies_differ`
    (parser_version).
  - Screenings report `screening_stale`.
  - New eval runs record the new `preproc_revision`. No eval dataset uses these importers.
- Pinned values updated, each one an intended consequence:
  - `tests/fixtures/synthetic_only/context_mixed/expected.json`:
    - the E2 "Dana Reyes" contact becomes "Dana Reyes (id …7)" (2 sent, 1 call) and
      "Dana Reyes (id …12)" (1 sent);
    - call 103's `caller_label` is now "Dana Reyes (id …7)".
  - `tests/w1_g_api/test_context_views.py` and `apps/web/e2e/case-context.spec.ts`: these
    pick the "Dana Reyes (id …7)" record.
  - `tests/w1_g_api/test_cross_compare.py`: a test spy's return type, for the 3-tuple from
    `_read_case_file`, and the new `identity_basis` field in the pinned account dict.
  - `tests/w1_g_api/test_artifact_manifest.py`: the RP01 pins of the demo case's snapshot id
    and its per-importer parse revisions. These change only because of the version bump; the
    test still checks that the manifest and events route agree.
  - `tests/w1_g_api/test_email_recipients.py`: `test_versions_are_unchanged` now pins
    ingest 2 and projection 2.
  - `tests/w1_g_api/test_parse_preview.py`: the preview's speaker keys now include
    `identity_basis`.
- **Exports without a collision keep identical speaker groupings.**
  `test_committed_fixtures_keep_identical_speaker_groupings` parses every committed
  Telegram/Discord fixture (13 files) with and without the relabelling step. The speakers and
  groups are identical, except in the one collision fixture.

## Impact on existing saved cases

- Old refs become stale after the bump, and the existing stale handling covers them:
  - a snapshot-bound read or cursor answers 409 `snapshot_changed`;
  - a message-view or review ref with the old `parse_revision` answers 409
    `revision_incompatible`;
  - a case export lists old results as `snapshot_changed`, `result_changed` or
    `revision_incompatible`;
  - modules show "Read the current exhibits".
- Account refs saved in a workspace URL scope still resolve for WhatsApp, Slack, text, JSON,
  mapped and email accounts, because those refs are unchanged. Telegram and Discord account
  refs change, and an old one answers 422 `unknown_account_ref`.
- Saved choices, links and comparisons name speakers. In an export with no collision the names
  are the same, so nothing changes. In an export with a collision, the pooled name
  (e.g. "Sam") no longer exists. A comparison or Cross-compare with it answers 422
  `speaker_not_found`, so it never silently uses one of the two. The examiner picks
  "Sam (id …1001)" or "Sam (id …2002)" again.
- Comparisons already saved keep their stored results. These were computed on the pooled
  sample, and nothing recomputes them.

## Checked and unchanged

- The comparison report, profiles, the scoring model, thresholds, calibration and the
  validation-condition logic are unchanged. They all work on one selected speaker string per
  side, and that string is now one account.
- `agent_tools.resolve_name("Sam", …)` over two suffixed labels reports "matches several
  accounts". It does not guess.

## Known limits

- **Slack** labels by `users.json` name with the user id as a fallback. Same-name merging is
  possible if two users share a `name`. Slack is reported as `display_name_only`, and this fix
  does not change it.
- Eligibility checks for system and bot names run on the speaker string. A suffixed label
  ("System (id …1234)") would no longer match a configured system name. Only exports with a
  collision on such a name are affected.
- A real display name that is literally `X (id …1234)` is avoided when labelling, but such
  names are not otherwise reserved.
- **UI**: speaker names show the suffix wherever a speaker is chosen. The owner approved a
  marker in the full-site review (docs/notes/full-site-review.md):
  - the scope sidebar shows a muted "name only" after a `display_name_only` account;
  - Contacts shows "Display name only: same-name accounts cannot be told apart".
- Nothing needs Codex evaluation: no model, score or metric is involved.

## Tests

- `tests/w1_b_ingest/test_native_account_keys.py` (10 tests):
  - Telegram and Discord splits;
  - suffix growth and short ids;
  - no-collision identity, renamed accounts and committed fixtures;
  - the `display_name_only` fallback, with refs identical to before;
  - mixed id and no-id accounts;
  - label collisions;
  - other importers;
  - the revision bump.
- `tests/w1_g_api/test_native_account_keys_api.py` (5 tests):
  - the preview basis;
  - Cross-compare listing and exact selection: the bare name answers 422, and each account has
    its own 12 messages, never the pooled 24;
  - the `display_name_only` basis in Cross-compare;
  - the communications account list and the Evidence account filter, which admits one
    account's events only;
  - the re-read of a stored preview from the older parser.
- `apps/web/e2e/cross-compare.spec.ts`: two same-name accounts are two options, and the chosen
  one is sent by its exact label.
