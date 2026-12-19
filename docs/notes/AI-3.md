# AI-3: original-first verification of agent-drafted leads

Brief: `docs/roadmap/agent-investigator.md`, slice 3. Base: `origin/rename-to-ryuzaki` (PR #70)
with `origin/ai1-investigation-job` merged for AI-1's `LeadDraft` contract
(`packages/core/ryuzaki_core/schemas/investigation.py`). No contract was defined or edited
here. The wire envelopes are API-only, in `apps/api/ryuzaki_api/transport_lead_reviews.py`.

## What was built

- **Routes** in `apps/api/ryuzaki_api/lead_reviews.py`. All are `no-store`.
  - `GET /v1/cases/{id}/lead-reviews` lists the reviews. `GET .../{review_id}` returns one.
  - `POST /v1/cases/{id}/lead-reviews {draft: LeadDraft}` queues a draft for review.
    - The draft must be of this case and drafted on the case's current snapshot. Otherwise it
      gets 409 `lead_snapshot_stale`.
    - Every cited ref must resolve now (RP01 `resolve_ref` codes).
    - Every cited ref must be a message, record or image locator that the artifact detail can
      open. Otherwise it gets 422 `citation_not_viewable`.
    - Queueing the same job and lead again with the same digest changes nothing. A changed
      digest reopens the review (`draft_changed`).
  - `POST .../start {round}` begins the round and records `lead_review_started`.
  - `POST .../reveal {round}` shows the interpretation. It answers 409 `lead_review_not_started`
    before the start, and 409 `originals_not_opened` ("n of m opened") until every cited
    original is opened in this round. Then it records `lead_interpretation_revealed`.
  - `POST .../decision {round, decision, rationale}` records `verified`, `rejected` or
    `unresolved` with a required rationale. It needs this round's reveal (409
    `interpretation_not_shown`).
  - `POST .../promote {round}` promotes a lead. It works only when this round's latest
    decision is `verified` (409 `lead_not_verified`).
  - A stale `round` gets 409 `lead_round_conflict`.
- **Original first, enforced on the server from the audit trail** (the ER07 mechanism:
  recorded events, not client state).
  - An original counts as opened when the trail has a `content_viewed` event recorded *after*
    this round's `lead_review_started`, for the same exhibit, `file_sha256` and
    `parse_revision`:
    - a message: `evidence_message` with the cited row;
    - a record: `artifact_record` with the cited ref's `artifact_id`, or the id of the same
      record as the artifact table refers to it, which is what the detail sends;
    - an image: `artifact_image` (the whole image is shown; a cited region is an overlay).
  - Views made before the round began do not count. Neither do views of another row or
    another revision.
  - "Each cited original" means the observed facts, the supporting refs and the contrary refs
    alike.
- **Before the reveal**, a review shows:
  - the lead id and question;
  - the originals, deduplicated and in exhibit order, *without roles*;
  - their resolve status and whether each was opened.

  The claim, uncertainty, alternative, discriminator, the agent's draft status and each
  citation's role (observed fact, supporting, contrary) are not in any response until the
  reveal. After the reveal the contrary evidence is labelled.
- **Invalidation.** Each round is pinned to a snapshot, which is the draft's at round 1. On
  every read and before every action (under the store lock), a review is reopened in a new
  round when either of these holds:
  - the case snapshot differs from the pinned one;
  - a cited original stopped resolving.

  Reopening does this:
  - pins the current snapshot;
  - clears the promotion;
  - needs a new start, new views, a new reveal and a new decision;
  - records `lead_review_invalidated` with the reason and the affected cited artifact ids.

  The reason is `cited_artifact_changed` when a cited original is affected, otherwise
  `snapshot_changed`. A changed draft gives `draft_changed`.
- **Originals that can't be opened.** When a cited original no longer resolves it cannot be
  opened. The reviewer can still reject the lead or mark it unresolved. Those decisions are
  recorded with `opened_originals: false`. The lead can never be verified while that lasts.
- **Audit.** Six events are recorded: `lead_review_queued`, `lead_review_started`,
  `lead_interpretation_revealed`, `lead_review_decided`, `lead_promoted` and
  `lead_review_invalidated`. They carry only ids, round, draft digest, snapshot, counts,
  decision, rationale length and SHA-256, and the invalidation reason.
  - The six events are added to `_CASE_EVENTS`, `CaseEventName` and `CaseEvent`.
  - Each event has a history sentence in `lib/caseHistory.ts`.
  - The draft text and the rationale are kept in `<case>/lead_reviews.json` (0600). That file
    is restored if the trail write fails.
  - Decisions are append-only across rounds.
- **ER07.** The seven new routes are refused (409) during a blinded review session. They are
  classified in `test_review_sessions.py`. Their events do not start with `review_`, so they
  are hidden from a session's history by default.
- **Web.**
  - `components/cases/LeadReviewPanel.tsx` sits in the Overview tab below Fragility. There is
    no new tab.
  - The "Drafted leads" table has one lead per row: lead, question, originals opened (n of m),
    round and state.
  - Selecting a lead (URL key `ld`, a review id) opens its review below the table:
    - "Begin review";
    - the "Cited originals" table, whose Role column shows "Hidden" until the reveal;
    - "Show interpretation", disabled until n of n are opened (the server decides anyway);
    - the interpretation as a definition list;
    - the decision form (decision and rationale);
    - "Promote to finding" with an inline confirm;
    - the "Review history" table.
  - Each original opens in the Evidence tab, scoped to its exhibit, with the cited row
    selected. The reviewer uses the existing detail there: "Open message", "Show record" or
    "Show image". The Overview tab brings them back with the lead still selected.
  - No new CSS and no new visual pattern. The panel reuses the module, hypothesis and evidence
    classes, so no before and after screenshots are needed.

## Decisions

- **The gate reads the trail, not a flag.** Start and reveal are audit events only, with no
  file write. Opened status is computed from `content_viewed` events after the round's start,
  so the existing viewers needed no change and cannot be bypassed by the client.
- **Roles are hidden before the reveal**, not just the claim. A role ("contrary") is part of
  the agent's reading, and listing the originals in exhibit order keeps the agent's emphasis
  out of the first look.
- **Snapshot change reopens every review**, as the brief says. Deleting an uncited exhibit
  reopens every lead with `snapshot_changed`. The cited lead is singled out by
  `cited_artifact_changed` and its artifact ids. The roadmap's "a changed exhibit reopens the
  correct reviewed item" is met by that reason. Narrowing reopening to cited exhibits only
  would mean dropping the snapshot comparison in `_sync`, a one-line change if the owner
  prefers it.
- **Promotion is a state of the review** (`promoted`, with time and round), not a copy into
  another store. There is no other "reviewed finding" store yet. ER04 hypotheses and RP05
  bookmarks are examiner records with their own semantics.
- **The queue takes a `LeadDraft` body.** Only AI-1's contract commit (`c57e0ec`) is merged
  here. Its job runner and draft store (`investigations.json`,
  `GET .../investigations/{job_id}/leads`) are on `ai1-investigation-job` and not merged into
  this branch, so the two PRs stay separate. The integration is a "Send to review" action
  that posts each lead from that route to `POST .../lead-reviews`. That can be done in either
  PR once both land. The contract did not change after `c57e0ec`.

## Known limits

- Single user, with no principal. "Reviewer" means whoever acts in the workspace. The agent
  cannot call these routes, but nothing tells two people apart (the same limit as ER07).
- "Opened" means the audited content view was returned. Reading it is not proven.
- Only message, record and image citations can be reviewed. Whole-file, page, video-frame and
  audio citations are refused at queueing, because the detail has no audited content view for
  them.
- Invalidation is recorded when a review is next read or acted on, not at the moment the
  exhibit changes. Nothing can be decided in between, because every action reads first.
- A parser or reader version change changes `parse_revision`, so it reopens the review as
  `cited_artifact_changed`. A change to AI-1's tool schema alone does not.
- Routing adverse decisions to existing human processes is not built. The workflow makes no
  guilt or court-acceptance claim, and none of its words do.

## Fields asked of AI-1

None are needed. The review uses `question`, `scoped_claim`, `uncertainty`,
`alternative_explanation`, `discriminator`, `status`, the three ref lists, `snapshot_id`,
`job_id`, `lead_id` and `draft_digest()`. A per-citation "observed detail" (in the roadmap) is
not in `LeadDraft`. If AI-1 adds it, it belongs to the interpretation and must stay hidden
before the reveal.

## Tests

- `tests/w1_g_api/test_lead_reviews.py` (8 tests):
  - The interpretation and roles are absent from every response before every original is
    opened. Views made before the start do not count. A partial set is refused. A decision
    before the reveal is refused. The trail order is start, three views, then reveal.
  - A view of another row does not open the cited message.
  - L2 resolves and is rejected. Promotion is refused until the reviewer verifies, then it is
    explicit. Every state is in the history.
  - A draft cannot carry review state.
  - Deleting E10 reopens both reviews: L2 with `cited_artifact_changed` and its ids, L1 with
    `snapshot_changed`. The promotion is cleared and the reopening is recorded once. An
    old-round action gets 409. L2 can't be verified but can be marked unresolved. L1 needs its
    originals opened again.
  - A changed draft reopens the review. A stale snapshot and a whole-file citation are refused.
  - The trail and the logs hold no draft text or rationale.
  - The reviews survive a reopen.
- `apps/web/e2e/case-lead-review.spec.ts` (live API, 1280 px):
  - The full flow in the browser: begin the review; the API refuses the reveal; open the three
    originals through the Evidence detail; show the interpretation with the contrary role;
    verify; promote.
  - L2 is rejected. Deleting E10 reopens both leads with the right reasons and hides the
    interpretation again.
  - There is no sideways scroll.

Nothing here needs Codex evaluation. The workflow computes no metric and no score.
