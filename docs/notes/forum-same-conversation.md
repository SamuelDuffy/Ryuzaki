# Forum route: same conversation is not validated for SUPPORTS

Date: 2026-12-14. This implements the owner decision of the same date. The forum route stays.
"The known and questioned writing come from the same conversation" is a NOT-VALIDATED
condition for SUPPORTS on that route.

The evidence is the forum re-check (`docs/notes/forum-recheck.md`,
`experiments/notes/forum-recheck.md`). Same-conversation false SUPPORTS failed the
predeclared rule in every size condition, for the deployed profile and for the candidate.
The pooled different-author rates passed.

No model, threshold, calibration or profile value changed.

## What was built
- **`apps/api/textstyle_api/conversations.py`** works from parse metadata only, never from text.
  - `side_conversations` / `account_conversations` read every usable message of a side
    (core `classify`), across its own account and any pooled accounts. A message's key is
    *(exhibit SHA-256, native conversation id)*.
  - The exhibit is the file's bytes. This follows Phase 01's ConversationRef: refs are
    exhibit-scoped and never merged by label. Some importers give the whole file as the
    conversation (`conversation_id = source_id`). That id is recorded as the exhibit itself,
    so the same bytes sent as `file_a` and `file_b` count as one conversation.
  - `ConversationFacts.status()` gives one of four results:
    - `shared`: a key is on both sides.
    - `ids_missing`: a side has messages with no conversation id.
    - `ids_repeat_across_exhibits`: two different exhibits use the same native id. They are
      not merged, but separation isn't established either.
    - `separate`: neither of the above.
  - `forum_evidence(bundle_sha256)` loads the re-check fresh-test apply that measured *this
    exact bundle*. It matches the report's `profile_bundle_sha256`:
    - deployed `bac18e3a` → `artifacts/analyses/forum_recheck-deployed-fresh2016-c46d83ed`;
    - candidate `f097d30a` → `artifacts/analyses/forum_recheck-candidate-fresh2016-e9d17ce1`.

    Each `report.json` is checked against its committed `checksums.sha256` before use. Rates
    are copied as stored, never typed or recomputed. `cell_for` cites the largest measured
    condition not above the case's scored sizes, the same rule as `lookup`.
- **`eligibility.conversation_entry`** adds a new condition, `conversation`.

  | case | state | reason | withholds |
  |---|---|---|---|
  | shared | `outside_validated_scope` | `same_conversation` | SUPPORTS |
  | no ids on a side (or none supplied) | `unknown_case_conditions` | `conversation_ids_missing` | SUPPORTS |
  | same native id in two exhibits | `unknown_case_conditions` | `conversation_ids_repeat_across_exhibits` | SUPPORTS |
  | separate, ids on both sides | `validated` | `separate_conversations` | nothing |

  - The source is the re-check `report.json`.
  - When a shared conversation was measured for the loaded profile, `false_supports` carries
    the re-check's `negative_same_conversation` SUPPORTS rate. It comes with its count, CI and
    distinct authors, for the case's size condition.
  - The LR and INCONSISTENT are always kept.
  - Abstention codes:
    - `same_conversation_not_validated` (shared);
    - `conversation_separation_unknown` (unknown).
- **Pipeline (`scoring_wiring.py`).**
  - `LuarPipeline(..., bundle_sha256)`. `from_bundle` hashes the bytes it loads.
  - `__call__(..., conversation=ConversationFacts | None)`.
  - Only on the `forum` route, `_scored` adds the entry through `assess_conditions(extra=...)`.
    The same `withhold` rule as every other condition then applies.
  - `None` (the caller gave no metadata) reads as unknown.
- **Callers pass the facts.**
  - `routes.run_comparison`: direct uploads, T02 spec runs and T05 replays. It covers own and
    pooled accounts, with file bytes.
  - `cross.py`: per account, from the screened file's SHA-256.
  - `explain_messages.py`.

  `scoring.compare` passes `conversation` only to a `LuarPipeline`, so smoke and test pipelines
  are unchanged.
- **Contract (`schemas/reports.py`).**
  - Report schema is now **1.6**. `EligibilityCondition` adds `conversation`, and
    `NotValidatedReason` adds the two codes.
  - Older reports still load.
  - `openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated.
  - This is a shared-contract change. It was made because the owner's decision requires it.
    The diff is additive.
- **Wording (T04).**
  - `report_format.py` and `apps/web/lib/reportFormat.ts`: the condition label
    "Conversation" and both reason texts.
  - `CrossResults.tsx`: short reasons.
  - The web report, the printable document and the Bench "conditions not covered" list already
    render every eligibility condition. They show the new one without layout changes.
  - The parity fixture `t04_report.json` gained a conversation condition. Goldens were
    regenerated with `T04_REGEN=1`. The diff is only the two reason texts, the label, and the
    four `elig.3.*` facts.
- **Replay (T05).**
  - Conversation facts are a fixed function of the input bytes and the accounts that the
    manifest already pins. The cited artifact is committed and checksum-checked. So replay
    inputs did not change.
  - The report schema bump goes into the manifest's `report_schema_version`.
  - Manifests recorded under 1.5 will flag that build difference on replay, as intended.

## Decisions
- **Profile metadata: read from the committed analysis artifact, not the bundle.** R7 cells are
  copied into the bundle by `build_profile.py`. Doing that here would need a new profile build,
  because the default build must keep reproducing `bac18e3a` byte for byte.
  - Instead the runtime reads the re-check reports, pinned by path and checksum, and matches
    them by bundle hash.
  - **A new profile build is not required, and none was made.** If the owner prefers the
    evidence inside the bundle, a future `build_profile` can copy `forum_evidence(...)` into
    `conditions`. That gives a new profile id, which would then need deploying.
- **A profile the re-check did not measure** still has the condition on its forum route,
  because it is a route-level decision. It shows no rates and no source, and the detail says
  the profile was not measured. All synthetic test bundles fall in this case.
- **The whole side is read, not only the scored subsample.** This is conservative: a shared
  conversation, or a missing id, anywhere in the side counts.
- **The same native id in two exhibits reads as unknown.** It is not read as shared (no merge
  by label) and not as separate.
  - In the bench demo this case catches the Telegram excerpt and the full Telegram export.
    They are genuinely the same chat.
- **Granularity.** A Discord or Telegram id is the channel or chat, and WhatsApp/txt_chat is
  the file. These are coarser than the re-check's submission thread (`root`). Within one such
  export, every pair of accounts is "shared". That is conservative.
- **Other routes are unchanged** (email, IRC, SMS, email_technical). Each needs its own
  same-conversation evidence. None was measured, so none is applied.

## How often conversation metadata is missing (fixtures, run through the importers)
These counts were produced by running the fixtures through the importers and
`ConversationFacts.status()`. They are ordered (known, questioned) account pairs with at least
one usable message, and they ignore the register gate.

| fixture set | messages with a conversation id | pairs: shared / separate / repeat id / missing |
|---|---|---|
| bench demo: Discord, 2 Telegram, WhatsApp | all, in every file | 20 / 64 / 6 / 0 |
| Harbour Dispatch: E1 Discord and E2 CSV with the approved mapping (`thread`) | all | 8 / 12 / 0 / 0 |
| the same, with E2 mapped without `thread` | E2: 0 of 8 | 2 / 0 / 0 / 18 |
| Other port (Telegram) | all | 2 / 0 / 0 / 0 |

Which importers carry conversation metadata:
- **Always:**
  - Discord (channel id, or the file);
  - Telegram (chat id, or the file);
  - Slack (channel or thread);
  - WhatsApp and txt_chat (the file);
  - email (thread root, else `subject:`). A message with no References, no In-Reply-To and no
    Subject has none.
- **Only when present:**
  - `json_chat` (`conversation_id` per item);
  - `mapped` CSV/JSON/JSONL (only if the mapping sets `conversation_id`).
- **Never:** `txt_single`.

The unknown case therefore comes up only for mapped files without a conversation field,
`json_chat` without ids, `txt_single`, and the rare email above.

## Trade-off (needs owner confirmation)
**A forum case from an export without conversation ids never gets SUPPORTS.** This is the
conservative reading the owner asked for. It applies to:
- a mapped CSV/JSON with no thread column;
- a JSON array without `conversation_id`;
- one message per line.

The likelihood ratio and INCONSISTENT are still given. The reason says that conversation
separation could not be checked.

**The opposite side of the trade-off.** On the real chat-platform exports (Discord, Telegram,
WhatsApp), the id is the channel, chat or file. So two accounts *in the same export* always
share a conversation and never get SUPPORTS on the forum route. Accounts in different exports
are separate. Forum data usually comes in as mapped files. Whether the forum route stays
usable then depends on the mapping including the thread field. The mapping helper already
suggests `thread`/`conversation`/`subreddit` columns for that role.

This is the one point that needs owner confirmation. Unknown → withheld leaves the forum route
usable only for exports that carry thread ids.

## Tests
- `tests/w1_g_api/test_forum_same_conversation.py` (11) covers:
  - the status from parse metadata, the file-level id read as the exhibit, and pooled accounts;
  - rates copied from the committed artifact;
  - shared → SUPPORTS withheld, with the LR unchanged and the rate and source cited;
  - shared still gives INCONSISTENT;
  - different conversations → unaffected;
  - missing or no metadata → unknown and withheld;
  - an unmeasured profile;
  - a non-forum route → unaffected;
  - the API end to end (same file and thread / other thread / no ids).
- T04 parity goldens were regenerated.
- `apps/web/e2e/workspace-report.spec.ts` adds 2 tests: shared (state, withheld, rate, source,
  LR shown) and unknown.

## Known limits
- Ids are matched exactly. Two exports of the same thread with different native ids, or with
  file-level ids, read as separate conversations. No importer establishes a platform
  namespace that would allow more.
- Discord/Telegram/WhatsApp ids are coarser than a forum thread, so "shared" is
  over-inclusive there.
- The cited rate is for the case's size condition only. The detail states how many size
  conditions failed.
- Other routes have no same-conversation evidence. They are unchanged, not validated for this
  condition.
