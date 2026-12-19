# P11: case-local entity mentions (first slice)

Brief: `docs/roadmap/11-entities.md` (optional 11, first slice). Base: `origin/rename-to-ryuzaki`
(PR #70), with `origin/main` merged in before the PR. Nothing here is research-gated by
`experiments/forensic_research/README.md`: no model, score or threshold is involved.

## What was built

- **Extractor** (`packages/core/ryuzaki_core/entities.py`, `structured-mentions` version `1`).
  It is deterministic, offline and makes no model calls. It finds ASCII email addresses and
  `@handles` in a message's parsed text.
  - Combining marks stay inside a handle's span, so a highlight never splits a character. An
    emoji ends a handle.
  - Malformed identifiers give nothing: `.ana@x`, `ana@@x`, `ana@localhost`, `a..b@x`, `@x`,
    `@1930`, `@@double`.
  - Spans on a `>` line carry `in_quote`.
  - Names are never extracted. The examiner marks them.
  - One tested helper converts code points to UTF-16 and back. It refuses a span past the end,
    one inside a surrogate pair, one that splits a mark from its letter, and one that holds
    only spaces.
- **Contracts** (`packages/core/ryuzaki_core/schemas/entities.py`, a new module): `MentionSpan`,
  `MentionProvenance`, `Mention` and `MentionLink`.
  - A span is a half-open code-point range plus its UTF-16 bounds, the declared view
    (`parsed`) and the view's SHA-256.
  - Provenance is the extractor and its version, or the examiner. Selection scope is
    `message`.
  - A handle's namespace is its exhibit (`exhibit:E1`, as `AccountRef` already does). An
    address's namespace is `email`.
  - No existing contract was edited.
- **API** (`apps/api/ryuzaki_api/entities.py`, wire types in `transport_entities.py`). Every
  answer is `no-store` and holds ids and spans, never a value.
  - `POST /v1/cases/{id}/entities/mentions {ref, view_sha256}`: one message's mentions. It
    returns 409 `view_changed` when the caller's view is not the current one.
  - `POST /entities/mentions/review`: `add` (mark a span), `confirm`, `retype`, `adjust`,
    `dismiss`, `link`, `unlink` or `undo`.
    - Each request carries `expected_rev`. A stale one gets 409 `mention_conflict`.
    - Refs go through the RP01 order: `ref_other_case` first, then `source_deleted`, then
      `revision_incompatible`.
    - Audited as `entity_mention_reviewed` (mention, artifact, op, action, entity ids).
  - `POST /entities {label, kind}` makes an entity. Audited as `entity_saved`; the label goes
    to the trail as SHA-256 and length only.
  - `GET /entities`: the whole case. It returns:
    - counts by type;
    - every entity with each supporting mention (ref, artifact id, assertion, op id);
    - string groups that need attention;
    - every mention.
  - `POST /entities/export`. By default it returns refs, spans, types, provenance and
    history only.
    - Values are copied only with `include_values` **and** an explicit `mention_ids`
      selection; without the selection it is 400.
    - Entity labels are included only with `include_labels`.
    - Audited as `case_exported` with `export_kind: entities`, `package_includes` and
      `contains_message_text`.
  - `GET /artifacts?mention=email|handle|name|other|e.<entity>|g.<group>` filters the
    artifact table, and the cursor is bound to the filter.
  - `ReviewRangeScope.mention` makes a Shift-range (review bulk and the RP09 package) cover
    the filtered rows only.
- **Storage** (inside the case directory). Extractor results are recomputed and never stored.
  - The examiner's operations live in `derivatives/entities/<file_id>/mentions.json`. A record
    is the mention as first found or marked, then the append-only operations. The extractor's
    record is never changed.
  - Entities live in `entities/entities.json`.
  - Deleting an exhibit deletes its directory through the existing
    `derivatives/*/<file_id>` rule in `cases.delete_file`, which also drops its links.
    Deleting or expiring the case deletes everything.
- **Web.**
  - `MentionsSection.tsx` is the "Mentions" section of an opened message in the Evidence
    detail pane, below the thread. It holds:
    - a labelled table, one mention per row: the value read from the already-audited view,
      the type, the extractor or "Marked by examiner", the status, the entity, and "Same string
      N times · K namespaces · linked to J entities";
    - the selected mention's actions: Confirm, Dismiss, Undo last change, Retype, Adjust to
      selected text, Link to an existing entity, Make and link a new one, Unlink, and "Rows
      with the same string" / "Rows linked to this entity";
    - its review history;
    - "Mark selected text as …";
    - "Export these mentions" (values only when ticked).
  - `MarkedText.tsx` draws the marks in the opened text. `EvidenceDetail` got an optional
    `marks` prop; the text nodes still concatenate to the plain text, so RP05 and RP10
    selections are unchanged.
  - `MentionFacets.tsx` is in the ScopeSidebar `sections` slot (one line in `CaseView`). It
    has radio rows for type, entity and "Needs attention" string groups, and sets URL key
    `mn`. The key holds a type or an id, never a value.
  - `caseHistory.ts` has sentences for both events and for the entity export.
- **Annotation sets** (`scripts/make_entities_fixture.py` → `tests/fixtures/synthetic_only/entities/`).
  - The dev set (16 messages) is also built as two chats (E1 Discord, E2 Telegram) for the API
    tests and the browser spec.
  - The frozen held-out set (36 messages) holds:
    - repeated names for different people (Alex, Jo);
    - `@sam` in two unrelated namespaces for two people;
    - combining marks and astral emoji next to mentions;
    - malformed identifiers;
    - quoted references.
  - `scripts/eval_entities.py` writes `eval-heldout.json`. A test checks the committed file
    against a fresh run.

## Held-out span quality (from `tests/fixtures/synthetic_only/entities/eval-heldout.json`)

Synthetic, written by the same author as the extractor, evaluated once after the extractor was
fixed against the dev set. The intervals are Wilson 95%; the sample is small.

| Measure | Count | Rate | Wilson 95% |
| --- | --- | --- | --- |
| Exact-span precision (email + handle) | 28 of 28 predicted | 1.0 | 0.8794–1.0 |
| Exact-span recall (email + handle) | 28 of 29 annotated | 0.9655 | 0.8282–0.9939 |
| Email recall | 12 of 13 | 0.9231 | 0.6669–0.9863 |
| Handle recall | 16 of 16 | 1.0 | 0.8064–1.0 |
| Type accuracy (on exact matches) | 28 of 28 | 1.0 | 0.8794–1.0 |
| Quote-flag accuracy (on exact matches) | 28 of 28 | 1.0 | 0.8794–1.0 |

- **The one miss** is an internationalised address (`zoë@…`). The extractor finds ASCII
  addresses only.
- **Examiner-only types.** 6 gold mentions are names, which are not extracted.
- **String collisions.** 3 same-string groups have several referents: `@sam`, `Alex` and `Jo`.
- **False merges.** No link is computed: extraction only lists candidates, and the API test
  `test_extraction_links_nothing` checks that. False merges among *reviewed* links need
  examiner review data, which this set does not hold. That rate is not measured here.

## Decisions

- **No value leaves the case display path.** No API answer, log line, audit entry, URL or
  stored record holds a mention value. The pane reads values from the message view it already
  opened, and that view is already audited as `content_viewed`. So listing mentions needs no
  new audited view. Only the export copies values, and only for an explicit selection, audited
  with `contains_message_text`.
- **Groups are a digest of the case and the normalized string** (NFC, case-folded, whitespace
  collapsed). They are shown, never merged: "Needs attention" lists groups that span several
  namespaces, are linked to several entities, or are only partly linked.
- **Undo** reverts the latest operation still in effect. An undo is itself recorded, so the
  history is append-only. Redo is not offered. An examiner's first mark can't be undone; it
  can be dismissed.
- **Dismiss clears a link.** Linking also confirms the mention.
- **Hotspot edits are small and additive.** They touch:
  - `CaseEventName`, plus three `CaseEvent` fields (`mention_id`, `entity_id`, `export_kind`);
  - two event names in `cases.py`;
  - one `ReviewRangeScope` field;
  - the `mention` filter block in `artifacts_routes.py`;
  - four lines in `review.py`;
  - one import in `app.py`;
  - the `marks` prop in `EvidenceDetail`;
  - three lines in `ArtifactDetail`;
  - the `mn` wiring in `EvidencePanel`, `artifacts.ts` and `caseScope.ts`;
  - one line in `CaseView`.

  No hashed Phase 01 contract changed.
- **The importers NFC-normalize the parsed view.** The dev chats therefore put their combining
  mark on a letter with no precomposed form (`n̈`), so the mark survives parsing. The held-out
  set is evaluated on the annotation strings themselves.

## Known limits

- Emails are ASCII only, so internationalised addresses are missed. Handles accept any script.
  URLs such as `…/@name` give a handle.
- Only messages are read. Records, OCR text and documents are not, and no further category
  (phones, names) is extracted until its span quality and reviewer workload are measured, as
  the brief requires.
- The sidebar counts are over the whole case, not the current scope.
- Every mention route recomputes extraction over the case's messages. That is fine at case
  scale (at most 100 exhibits of 2 MiB) but there is no cache.
- A span beyond the 4,000 characters the view shows is listed ("Beyond the shown text") but not
  drawn.
- An extractor version change gives new mention ids. Reviewed mentions keep their first
  record, so an old and a new candidate for the same span can both be listed.
- The existing RP09 exhibit package and the Phase 01 case export do not carry mentions. The
  entity export is its own route.
- There is no entity rename or delete in this slice. An entity with no links stays listed.
- While an ER07 review session is active, the entity routes are refused (409
  `review_session_active`), like other examiner-record routes. The Mentions section then shows
  the error, and the sidebar section is empty. They are classified in
  `test_review_sessions.py`.

## Tests

- `tests/test_entities_core.py` covers:
  - extractor cases, including malformed, quoted, emoji and combining-mark inputs;
  - the UTF-16 helper and span refusals;
  - normalization;
  - fold and undo;
  - the contracts and the Wilson interval;
  - fixture and evaluation files matching fresh builds;
  - acceptance coverage of the held-out set.
- `tests/w1_g_api/test_entities.py` covers:
  - spans and UTF-16 bounds against the annotations;
  - `view_changed`, and that extraction links nothing;
  - confirm, retype, adjust, dismiss and undo, and conflicts;
  - split-character, out-of-range and empty spans;
  - marking a name;
  - explicit links and collisions, and two namespaces;
  - the table filter by type, entity and group, and a range inside the filter;
  - isolation across cases;
  - reopening an app;
  - exhibit and case deletion;
  - an unresolved span;
  - default and opted-in export;
  - no value or label in the trail, the history or the logs.
- `apps/web/e2e/case-entities.spec.ts` (live API, 1280 px) covers:
  - marks next to an emoji and on a combining mark;
  - confirm, make and link, undo, relink, and the history;
  - the "Needs attention" sidebar;
  - no value in the URL or the history, and no sideways scroll;
  - adjust from a selection, mark a name, and reload;
  - the sidebar filter by type and entity;
  - isolation in a second case;
  - deletion of E1.

  With `RP_GALLERY=<dir>` it writes `P11-linked.png`, `P11-marked-name.png` and
  `P11-sidebar-filter.png`.
- **New visual pattern.** The mark style reuses the Reuse pair's marked span. The Mentions
  table and the sidebar rows reuse the review and sidebar classes. There is no "before"
  screenshot, because the section did not exist.

## Needs Codex evaluation

Nothing model-based. An independent annotation set (written by someone other than the
extractor's author) and examiner-review data for reviewed-link false merges would be needed
before more categories or any accuracy claim.
