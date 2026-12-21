# XCASE: cross-case correlation

Competitor gap: Autopsy Central Repository (`docs/roadmap/competitive-landscape.md`). Branch
`cross-case-correlation`, based on `origin/rename-to-ryuzaki` (ryuzaki_* names).

## What was built

- **Contract.** A new module, `packages/core/ryuzaki_core/schemas/correlation.py`
  (`xcase-v1`). No existing schema module and no hashed Phase 01 contract was edited.
  Hits carry `ArtifactRef`s with the other case's `case_id`, so they never resolve in the
  querying case (`ref_other_case`).
- **API** (`apps/api/ryuzaki_api/correlation.py`):
  - `GET`, `PUT` and `DELETE /v1/cases/{id}/correlation-pool` read, join or leave a named pool.
    A case is in at most one pool, and joining another pool leaves the first. Membership is
    `<case>/correlation_pool.json`, so deleting or expiring a case also removes it from its
    pool. Audit events are `correlation_pool_joined` and `correlation_pool_left`, and they
    record only the SHA-256 of the pool name.
  - `POST /v1/cases/{id}/correlations {ref}` takes one artifact of the case. It returns each
    identifier the artifact carries, together with that identifier's hits in the other pool
    members.
    - A case that is not in a pool gets 409 `correlation_pool_not_joined`, and nothing is read.
    - The ref goes through `resolve_ref`.
    - Cases outside the pool are never opened.
    - The query is audited as `correlation_queried` in the querying case and as
      `correlation_searched` in every member searched. Each member's entry names the querying
      case and its own match and collision counts. One `query_id` links all of these entries.
    - If the audit trail cannot be written, the route returns 500 and no results.
- **Identifiers**, each read from a field an existing reader already parses:

  | Kind | Source field | How values are compared |
  | --- | --- | --- |
  | `file_sha256` | Intake SHA-256 of any exhibit kind (message, image, record, unsupported) | Exact |
  | `native_account` | `RawMessage.speaker_id` (Telegram `from_id`, Discord `author.id`) | Exact, namespaced by importer. A Telegram id never equals a Discord id |
  | `email_address` | Email sender address and To/Cc/Bcc recipients | Case-folded. A sender address matches a recipient address |
  | `phone_number`, `device_id` | SMS-backup addresses, Telegram shared contacts, declared record columns (see `XCASE-PHONE.md`) | E.164 or typed device id; other normalizations are collisions |

- **Collisions.** These reuse the native-account-keys rule: an account is (platform, native
  id), and display names are never identifiers.
  - Same display name, different native id: `same_display_name_different_native_id`.
  - Same display name where either side has no native id: `same_display_name_no_native_id`.
  - Both are listed with relation `collision` and never counted as matches.
  - A sender known by display name only (WhatsApp, chat text, Telegram without `from_id`) is
    returned under `uncorrelated`, with same-name accounts listed as collisions.
  - The importer's `Name (id …1234)` label is stripped back to the written name before
    comparing. The stripping is checked against the native id.
- **Hit shape.** Each hit gives the other case's id, the exhibit (a whole-exhibit ref), the
  field there, the total item count and up to 20 message refs. Responses hold identifiers and
  refs only. They never hold message text, file names or display names, and nothing beyond
  ids is logged.
- **UI**, inside the existing workspace (no new tab):
  - **Overview, "Correlation pool" panel** (the case settings): pool name, Join / Move / Leave,
    and a labelled table of the other cases in the pool.
  - **Artifact detail pane, "Seen in other cases"** (`SeenInOtherCases.tsx`, next to "Link to
    hypothesis", for every artifact kind). The search runs on request, because every search
    is audited in both cases. Results are a two-column labelled table with one hit per row:
    the identifier, then the result ("Match" or "Not a match: …"), the other case, a link to
    its exhibit, the field and the count. The link opens the other case's Evidence tab on the
    first supporting item.
    - It shows "Inconclusive" when no other case is in the pool, and "Partial" when a
      member's exhibit could not be read.
    - It lists the identifier kinds that were not compared, and puts the limits under "What
      a match means".
  - Case history wording for the four new events is in `lib/caseHistory.ts`.

## Decisions

- Membership is per case, with one pool per case, and pools are matched by exact name. There
  is no global registry, so the only cross-case state is each case's own opt-in file.
- The result is a dedicated contract, not an `AnalysisResult`. It spans several cases'
  snapshots, so it reports the querying case's `snapshot_id` and each member's `snapshot_id`
  instead of binding one snapshot.
- A member case is read through `CaseStore.get`. A member that has an ER07 review session
  running therefore exposes only its released exhibits. The querying case cannot run a
  correlation while it has a session running itself, because the guard refuses the route.
- Member case names are not in the response. The UI takes them from the existing case list.
- The search runs on request, not every time a row is selected, so that browsing does not
  fill both cases' audit trails.
- Identifiers per exhibit revision are kept in a bounded in-process cache keyed by (case,
  exhibit, SHA-256, parse revision). The projection cache drops the parse result, and the
  speaker id is only in the parse result.
- New fields on `CaseEvent`: `pool_sha256`, `query_id`, `peer_case_id`, `n_cases`,
  `n_matches` and `n_collisions`. Four names were added to `CaseEventName` and `_CASE_EVENTS`.
  These additions touch the shared hotspots only and add nothing beyond those names and
  fields.

## Before and after

A new visual pattern needs screenshots. Both screens reuse existing panel, table and fold
styles.
- Before: no pool panel, and no "Seen in other cases" button.
- After: the gallery screenshots `xcase-pool.png` and `xcase-seen.png`, made with
  `CASE_SHOTS=<dir>` from `e2e/case-correlation.spec.ts`.

## Tests

- API: `tests/w1_g_api/test_correlation.py` (9 tests) covers:
  - a case outside a pool is refused, and nothing is audited;
  - membership is explicit, switching leaves the old pool, and the pool name is never in
    the trail;
  - an identical exhibit, of any kind, is found only inside the pool;
  - a native id matches, a same-named account with a different id collides, and the same
    digits on another platform do not match;
  - a display-name-only sender is never matched;
  - email addresses match between the sender and recipient fields;
  - a query leaves one audit entry in each case, paired by `query_id`, with no identifier or
    text in the trail;
  - a pool with no other member returns `no_other_members`, and a foreign ref gets 422;
  - a deleted member leaves the pool.
- E2E (live API): `apps/web/e2e/case-correlation.spec.ts`. The examiner is refused before
  joining, joins in Overview, then sees 3 matches and 1 collision in the pool member and none
  from the case in another pool. The test also checks that no message text is shown, that
  both cases record the search, and that the hit link opens case B with the colliding item
  selected.

## Known limits

- Superseded by `XCASE-PHONE.md` (xcase-v2): phone numbers and device ids are now parsed
  (`ident-v1`) and compared.
- Email addresses are compared case-folded. No other normalization is applied: plus-tags,
  dots and aliases are not merged.
- Each query re-reads every member case's exhibits. The per-revision identifier cache makes
  repeat queries cheap. A large pool on a cold start costs one parse per member exhibit.
- The pool name is not a secret or an access control between users. The tool has one
  examiner on one machine, and the boundary is the case's explicit opt-in. Multi-tenant auth
  is out of scope.
- A match means the values are identical. It does not show that two cases concern the same
  person, device or copy history (see `LIMITS` in the route).
