# LeadDraft v2 and "Send to review" (AI-1 x AI-2 x AI-3)

Built on `origin/wave4` (AI-1 jobs, AI-2 scoring, AI-3 lead review). It answers AI-2's
contract request: a draft can now be graded mechanically, with no grader annotation.

## What was built

- **Contract** in a new module, `packages/core/ryuzaki_core/schemas/investigation_v2.py`.
  `investigation.py` is unchanged.
  - `LeadDraftV2` (`schema_version: investigation-lead-v2`) is AI-1's `LeadDraft` plus three
    fields:
    - `claim`: a `TypedClaim`. Its kind comes from a closed set: `term_match`,
      `same_account_activity`, `copied_exhibit`, `timing`, `contact_between`, `handle_role` and
      `same_person`. Its subjects are typed refs:
      - `exhibit` (file id);
      - `account` (label);
      - `query` (index and SHA-256);
      - `value` (the SHA-256 of a named value's exact text, never the text);
      - `any`, a wildcard for an abstention.

      Each kind fixes the number and types of its subjects.
    - `observations`: at most one `CitationObservation` per cited artifact.
      - Metadata fields (`account`, `native_id`, `time_utc`) carry the value.
      - Text-bearing fields (`text`, `handle_listed`) carry only RP05's `TextSpan` (the unit's
        `view_sha256` and the UTF-16 range in it) and, optionally, `span_sha256`.
      - A validator refuses text-bearing values and observations of artifacts the draft does
        not cite.
    - `created_offset_ms`: the job clock when the draft was written. It is left out of
      `draft_digest()`, so timing alone never reopens a review.
  - `AnyLeadDraft` and `load_lead_draft` choose the class by `schema_version`; a draft without
    one is v1. v1 drafts, stored or posted, still load.
- **Baseline** (`investigation_agents.py`, now `search-rules-v2`) emits v2:
  - the claim is `term_match(query i, exhibits of the distinct matched texts)`;
  - each matched artifact is observed as `text` by its hash and span. The tool's search hit now
    passes on RP04's `start`/`end` offsets, never text;
  - each contrary record is observed by its `time_utc`, or by its `account` when it has no
    time;
  - `created_offset_ms` is `tools.wall_ms()`.
- **AI-3 review** (`lead_reviews.py`, `transport_lead_reviews.py`):
  - the queue accepts v1 or v2;
  - `LeadInterpretation` gains `schema_version` and `claim`;
  - `LeadCitation` gains `observed`.

  All three live only inside the interpretation, so the server withholds them until the
  reveal.
- **AI-2 scoring** (`packages/eval/ryuzaki_eval/investigator/`):
  - `adapter.py` reads v2 directly:
    - `copied_exhibit` maps to the key's `derived_copy`;
    - subjects become strings (a value subject becomes `sha256:<hex>`);
    - `created_offset_ms / 1000` becomes `elapsed_s`.

    v1 drafts still need their annotation. An annotation for a v2 draft is refused, so there is
    no ambiguity.
  - `scorer.py` checks a text observation by comparing `span_sha256` with the SHA-256 of the
    key's accepted values.
  - `answer_key.py` matches a `sha256:` subject by hash.
  - `RunScore` gains `time_to_first_lead_s` (the first supported draft, verified or not), and
    `report.json` reports its median beside the median time to first *verified* lead.
- **Web.**
  - The Investigation leads table gains a "Review" column with one of three entries:
    - "Send to review", which posts the draft to `POST .../lead-reviews`;
    - the review's state with an "Open review" link, which sets `ld` and scrolls to Drafted
      leads;
    - "Case changed: run again", when the job's snapshot is no longer current. The server
      refuses that case anyway with 409 `lead_snapshot_stale`.
  - The review pane's "Cited originals" table gains an "Agent observed" column ("Hidden" until
    the reveal). The interpretation gains a "Claim type" row.
  - `LeadReviewPanel` reloads when the URL selects a review it hasn't loaded yet.

  There is no new CSS and no new pattern: these are extra columns and rows in the existing
  tables. Screenshots are written with `RP_GALLERY=<dir>` (`LDV2-send`, `LDV2-review-hidden`,
  `LDV2-revealed`, `LDV2-stale`).

## Decisions

- **A subclass in a new module, not new fields on `LeadDraft`.** The contract rule forbids
  editing the module. Because of the subclass, AI-3's citation and originals code reads v2
  unchanged. Overriding the `schema_version` Literal needs one `type: ignore[assignment]`.
- **`TextSpan` is reused** from `artifacts.py`, the RP05 review anchor. A lookalike type would
  have collided in the OpenAPI schema.
- **`span_sha256` is optional.** The baseline never sees text: the tool returns offsets and
  the unit hash only. So the baseline's text observations cannot be checked by AI-2, and they
  grade as unsupported. That is honest: a term match says where a word is, not what it shows.
  A model agent that reads the text can supply the hash.
- **Claim kinds:**
  - `term_match` was added because it is what the baseline actually claims.
  - `handle_role` and `same_person` are in the set so that abstentions on AI-2's questions
    have a typed form.
  - A role is a `value` subject, by hash.
- The Investigation panel still shows each lead's prose in full, as AI-1 did. The withholding
  rule covers the review pane, which is AI-3's original-first gate. The typed detail is not
  shown in the Investigation panel.

## Known limits

- The AI-2 families ask `derived_copy`, `handle_role` and `same_person`. The AI-1 baseline
  drafts `term_match`, so on those families its leads grade `claim_not_in_key`. Its time to
  first lead is now recorded, but its time to first verified lead stays null.
- Sending a lead to review is one lead at a time; there is no bulk send.
- A v1 job's leads keep v1; nothing upgrades them.
- Rank is still lead-id order, not creation order.

## Tests

- `tests/test_investigation_v2_schemas.py` covers:
  - loading by version;
  - v1/v2 cross-refusal;
  - a digest that ignores only the offset;
  - subject arity and types per kind;
  - the closed kind set;
  - text observed by hash and span only;
  - observations of cited artifacts only, once each;
  - a value source in the same case.
- `tests/w1_g_api/test_lead_draft_v2.py` (Harbour demo; the fixture fails the test on any
  message text in responses, the trail or the logs, except the reviewer's own content views)
  covers:
  - the baseline emits v2;
  - stored v1 drafts still load and can be queued;
  - **the observed detail and typed claim stay hidden in every response until the reveal**,
    then match the draft; the trail never carries them;
  - a stale v2 draft is refused (`lead_snapshot_stale`);
  - an offset-only change does not reopen a review.
- `tests/ai2_investigator/test_adapter_v2.py` covers:
  - v2 graded with no annotation, verified, with time to first (verified) lead computed;
  - an unhashed or misread span is unsupported;
  - a wrong role by hash is an unsupported attribution;
  - v1 and v2 mixed, and a v2 annotation refused;
  - `copied_exhibit` is graded as `derived_copy`;
  - no text field on an observation.
- `apps/web/e2e/case-lead-send-to-review.spec.ts` (live API, 1280 px):
  - job, then leads, then Send to review; the row shows "Not started" and the pane opens;
  - "Agent observed" stays Hidden; begin, open every original through Evidence, then reveal;
  - the claim type and observed detail are shown; verify;
  - after a reload the Investigation row shows Verified and "Open review" opens the pane;
  - no sideways scroll;
  - after an exhibit is deleted: a new job's lead is refused by the API (409) and its row
    offers no send, and the sent lead shows "Reopened".
- Updated: `test_investigations.py` (`search-rules-v2`; the determinism test strips the offset)
  and `case-investigation.spec.ts` (version label).

Nothing here needs Codex evaluation. No metric value is stated.
