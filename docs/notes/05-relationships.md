# 05 Relationships, handoff 1 and the back end of handoff 3: observed communication edges

Roadmap: [docs/roadmap/05-relationships.md](../roadmap/05-relationships.md). This change covers
implementation handoff 1 and the server-side parts of handoff 3: group co-posting, the capped
one-hop view, the complete paged table and scale checks. Built on `1c844b0` (main). The
Communications case view, its Playwright spec and export are not part of this change.

## What was built

- **Importer capability inventory.** `IMPORTER_CAPABILITIES` in
  `packages/core/textstyle_core/relationships.py` records it in code, and each payload repeats it
  per exhibit. I checked each adapter in `ingest/importers.py` and `ingest/parsers.py`:

  | Importer | Native reply ids | Explicit recipient | Conversation kind (direct / group) |
  | --- | --- | --- | --- |
  | `discord` | yes (`reference.messageId`) | no | yes (`channel.type`, new in this change) |
  | `telegram` | yes (`reply_to_message_id`) | no | yes (export `type`, new in this change) |
  | `email` | yes (`In-Reply-To`) | no (`To`/`Cc` are not imported) | no |
  | `whatsapp`, `txt`, `json`, `mapped` | no | no | no |

  Slack is not an upload format. Before this change no importer stated a conversation kind, so
  direct and co-posting edges could not be derived at all. The Discord and Telegram exports do
  state the kind, so both importers now read it into a new `RawMessage.conversation_kind`.
  - Discord: `DirectTextChat` is direct. `DirectGroupTextChat`, `GuildTextChat`,
    `GuildVoiceChat`, `GuildPublicThread` and `GuildPrivateThread` are groups.
  - Telegram: `personal_chat` is direct. `private_group`, `private_supergroup` and
    `public_supergroup` are groups.
  - Anything else (news or broadcast channels, saved messages, bot chats, a missing field) states
    no kind.
  - The field has `compare=False` and changes no parsed value, so `PARSER_VERSION`, parse
    revisions and every existing `MessageRef` are unchanged. This is the same approach as
    `time_basis` in Phase 01.
  - An edge type an exhibit cannot produce is reported as `unavailable` with a reason, never
    guessed. The reasons are `importer_has_no_reply_ids`, `importer_has_no_conversation_kind`,
    `conversation_kind_unknown`, `not_a_direct_conversation`, `not_a_group_conversation` and
    `source_unavailable`.
- **Contracts** (`packages/core/textstyle_core/schemas/relationships.py`, new):
  - `CommunicationsPayload` and `CommunicationsResult`: an `AnalysisResult` with feature
    `communication_edges` and class `observed_fact`, using the same typed-payload pattern as
    `TimelineResult`.
  - `CommunicationEdge`:
    - `edge_id` is a digest of the type and the scoped endpoints. Direction is kept; a
      co-posting pair is sorted.
    - `count` with its `count_unit`: `message`, `reply_event` or `shared_conversation`.
    - `n_records`: the distinct records listed in the drilldown.
    - Co-posting only: posts per account.
    - Replies only: parents outside the scope.
    - First and last UTC of the counted records, plus counts of assumed and unknown times.
  - `GraphNeighbor`, `EdgeTypeStatus`, `SourceCapability` and `ImporterCapability`.
  - `ReplyCounts`: reply events, resolved, ambiguous, target missing, self-replies and the focus
    account's unresolved replies.
  - `DirectCounts`: recipient unobserved, and conversations with conflicting participants.
  - `FocusCounts`, `CommunicationRecord` (the record's role and `outside_scope`),
    `CoPostConversation` and `CommunicationAccountSummary`.
  - Validators enforce the invariants: units, directions, partitions, graph ranks, and
    omitted = neighbours − shown.
- **Algorithm** (`packages/core/textstyle_core/relationships.py`, pure functions over
  `EvidenceEvent`s and the stated conversation kinds):
  - **Direct.** The conversation's kind must be `direct` and it must have exactly two observed
    posters (counted over the whole exhibit, at any time). Each admitted message counts in its
    direction.
    - With one observed poster, the recipient is unknown: the message is counted in
      `n_recipient_unobserved` and no edge is made.
    - With more than two posters, the metadata contradicts itself: the conversation is counted in
      `n_conflicting_conversations` and no edge is made.
  - **Reply.** Uses the foundation's same-exhibit `ReplyLink`. The reply is filtered by its own
    time. The parent is always shown, and is labelled `outside_scope` when the range or the
    undated policy excludes it.
    - Ambiguous and missing targets are counted over all selected exhibits, for every author,
      as the roadmap requires.
    - Self-replies are counted and make no edge.
  - **Co-posting.** For each group conversation the focus account posted in under the filters,
    one candidate is added per other poster. No pair of two non-focus accounts is ever formed.
    The focus account's per-conversation statistics are computed once, not once per neighbour,
    so a 1,000-account group costs O(posts).
  - Because accounts are exhibit-scoped, every edge lies inside the focus account's exhibit.
    The other selected exhibits add only reply-resolution counts.
  - **Ranking (graph).** Neighbours are ranked by directed count (direct plus reply), then
    shared conversations, then the most recent observation, then exhibit number, label and ref.
  - **Table sorts.** `evidence` (type, then direction), `count` and `recent`, each with the same
    canonical tie-break, so the order is total and stable.
- **API** (`apps/api/textstyle_api/communications.py`, on `cases_router`; the wire types are in
  `transport.py`):
  - `GET /v1/cases/{id}/communications`:
    - Query: `focus`*, `file_id`*, `start`/`end`, `edge_type`* (default `direct`, `reply`;
      `co_post` is opt-in), `graph_limit` (≤50) and optional `snapshot_id`.
    - Returns `CaseCommunicationsResponse {snapshot, sources, result}`.
    - Status is `partial` when a source is unreadable or a requested edge type is unavailable,
      and `unavailable` when every requested type is unavailable. The reasons are
      `source_unavailable` and `edge_type_unavailable`.
  - `GET …/communications/edges`: the complete table. `snapshot_id` is required; it also takes
    `sort`, `q` (a case-insensitive label substring), `limit` (≤200) and `cursor`.
  - `GET …/communications/edges/{edge_id}/records`: the distinct records of one edge. Their
    number always equals the edge's `n_records`. A co-posting edge also lists its shared
    conversations (at most 200, plus the total).
  - `GET …/communications/accounts`: the focus picker. It lists exhibit-scoped accounts with
    their record counts under the scope, and accepts `q`.
  - All routes:
    - send `no-store`;
    - return metadata only, never text;
    - read the timeline projection cache (bytes are re-checked on every hit);
    - use the foundation cursors, bound to the snapshot, the query and source availability.
  - New error codes: 404 `edge_not_found`, and 409 `source_unavailable` when the focus account's
    exhibit can't be read. Everything else is the Phase 01/02 set (`unknown_account_ref`,
    `snapshot_changed`, `cursor_mismatch`, `invalid_scope`, …).
- **Small backward-compatible changes:**
  - `_Loaded` gained `conversation_kinds` (`conversation_kinds(parsed)` in
    `evidence_events.py`).
  - The timeline projection cache stores it alongside the events.
  - `app.py` registers the module last, so the existing route order in OpenAPI is unchanged.
- **Benchmark:** `scripts/bench_communications.py`.
- `apps/api/openapi.json` and `apps/web/lib/api/schema.d.ts` were regenerated (additions only).

## Decisions (owner to confirm)

1. **Conversation kinds are read from the export, never inferred.** Two observed posters do not
   make a direct conversation, and a Discord guild or a Telegram channel id says nothing about
   membership. The Discord `channel.type` names follow DiscordChatExporter's channel-kind enum.
   They were checked only against synthetic files: confirm them against a real export before
   relying on direct edges.
2. **No importer reads an explicit recipient.** Email `To`/`Cc` would give directed recipients,
   but the email importer does not keep them, and recipient-only addresses would be accounts with
   no events. I left this out and report it as unavailable. Owner decision: add recipients to the
   email importer in a later change?
3. **Harbour Dispatch was not extended.** Adding grouped replies or a channel type to E1 changes
   its bytes, and so its SHA-256 and every pinned ref in the Phase 01 and 02 tests. As committed,
   the fixture shows:
   - the explicit reply edge (`tide-replies` → `harbour-desk`, child `1002` and parent `1001`,
     with refs);
   - the unresolved `0999` reply;
   - direct and co-posting edges `unavailable` (`conversation_kind_unknown`, and
     `importer_has_no_reply_ids` for the mapped E2);
   - the same label in E1 and E2 as two accounts.

   The roadmap's grouped-reply and same-label rows are covered by synthetic Discord and Telegram
   files generated inside the tests. Extending the committed fixture needs a coordinated
   regeneration across phases.
4. **Time scope.**
   - With `start`/`end`, the scope is `dated_range`: undated records are excluded from every
     count.
   - Without them, the scope is `all_observations`: undated records count and are labelled
     (`n_time_unknown`).
   - Assumed (zoneless) times count as dated and are labelled (`n_time_assumed`). This follows
     `EvidenceScope.admits`, not the timeline's opt-in.
5. **The participants of a direct conversation come from the whole exhibit, at any time.** The
   other participant is a property of the conversation, not of the filter. The counted messages
   are still filtered.
6. **Co-posting time bounds include the focus account's posts.** So in one group every edge can
   share the same `last_utc`; the `recent` sort then falls back to the canonical tie-break. This
   is visible in the 1,000-account test.
7. **Reviewed account links are not consumed.** Results use the base snapshot
   (`links_sha256=None`), and same-label accounts are never merged.

## Fixture gates (synthetic; `tests/w1_g_api/test_communications.py`, 17 tests; the oracle test runs 250 seeds)

| Roadmap row | Result |
| --- | --- |
| Direct conversation D, A→B and B→A plus B's reply to A | Edges: direct out 1, direct in 1, reply in 1. `n_distinct_records` is 2. The reply drilldown is child then parent. Passes. |
| Group G with A twice and C once | One co-post edge A—C (A 2 posts, C 1). No direct edge. With the kind unstated there are no edges, and direct is `conversation_kind_unknown`. Passes. |
| Outside-range parent, a duplicate id and a missing id | One inbound reply with `n_parents_outside_scope=1`, and the parent row is labelled `outside_scope`. Unresolved replies: 1 ambiguous and 1 missing. No co-post edge. Passes. |
| "C" with native id 42 in two exhibits | Two accounts. Each exhibit's reply resolves inside that exhibit only, and every edge stays in the focus account's exhibit. Passes. |
| Group with 1,000 accounts | 999 co-post neighbours: 50 in the graph and 949 omitted. The table pages all 999. Only focus-incident candidates exist, and a non-member focus enumerates none. Passes in core and over the API. |
| Brute-force oracle | 250 random graphs (1–3 exhibits; Discord, Telegram, email and mapped importers; direct, group and unstated kinds; duplicate ids, self-replies, missing targets; explicit, zoneless, missing and unreadable times; random ranges and exhibit filters). Edges, counts, records, bounds, time labels and reply counts match the oracle exactly. Across the seeds there are 73 reply, 54 direct and 51 co-post edges. Passes. |
| Aggregate equals drilldown | For every edge, the paged records (limit 2) equal `n_records` with no duplicates, the table total equals `n_edges`, and co-posting conversations equal `count`, all in one snapshot. Passes. |
| Pagination, privacy and retention | Two page sizes give the same order. A cursor reused with another sort gives 400 `cursor_mismatch`; a new exhibit gives 409 `snapshot_changed`; a changed exhibit gives 409; a deleted case gives 404. No fixture text appears in any payload or log. Passes. |

## Measured numbers

`uv run python scripts/bench_communications.py --records 10000 100000 --cold 5 --warm 20`

- **Host and method:** Apple silicon (arm64), macOS Darwin 25.6.0, Python 3.11.16. Measured in
  process with the FastAPI TestClient (no network).
- **Workload:** Telegram `private_supergroup` exhibits with 200 accounts each (Zipf-like
  activity) over 20 days; 30% of messages are replies and 2% point at missing ids.
- **Focus:** the most active account.
- **Cold / warm:** cold is a fresh app (5 samples), warm repeats the request (20 samples).
- **Memory:** "alloc" is the peak Python allocation of one warm request (tracemalloc).

| Workload | Query | Cold p50 / p95 ms | Warm p50 / p95 ms | Bytes | Alloc MB |
| --- | --- | --- | --- | --- | --- |
| 10k, 1 exhibit (focus 1,709 records; 199 neighbours, 459 edges) | ego, direct+reply, all time | 379.1 / 429.5 | 31.2 / 34.5 | 64,717 | 1.6 |
| | ego, reply+co_post, one week | 376.6 / 487.1 | 40.0 / 41.9 | 84,956 | 1.9 |
| | edges page 100 by count | 373.6 / 422.1 | 49.0 / 56.6 | 51,235 | 2.3 |
| | edge records page 100 | 356.8 / 438.3 | 32.6 / 36.9 | 93,264 | 2.3 |
| 100k, 10 exhibits (focus 1,746 records) | ego, direct+reply, all time | 3883.1 / 4659.8 | 247.3 / 271.6 | 70,929 | 3.8 |
| | ego, reply+co_post, one week | 3648.1 / 4576.0 | 186.6 / 247.9 | 90,656 | 3.8 |
| | edges page 100 by count | 3143.4 / 3805.8 | 111.5 / 135.9 | 51,870 | 3.9 |
| | edge records page 100 | 3218.0 / 3538.5 | 90.3 / 100.6 | 82,950 | 3.9 |
| 100k, 1 exhibit (focus 17,064 records; 596 edges) | ego, direct+reply, all time | 2385.3 / 2734.1 | 212.3 / 219.5 | 65,035 | 14.3 |
| | ego, reply+co_post, one week | 2355.1 / 2683.8 | 227.5 / 232.6 | 90,955 | 14.3 |
| | edges page 100 by count | 2567.4 / 3008.7 | 311.0 / 322.8 | 51,528 | 14.3 |
| | edge records page 100 | 2792.1 / 2856.4 | 342.6 / 355.4 | 104,932 | 14.3 |
| 1,000-account group (1,049 records; 999 neighbours, 50 shown, 949 omitted) | ego, direct+reply, all time | 45.4 / 45.7 | 5.9 / 6.3 | 3,954 | 1.5 |
| | edges page 100 by count (co_post) | 55.8 / 57.2 | 16.6 / 17.6 | 52,065 | 3.9 |
| | edge records page 100 | 89.8 / 95.4 | 15.9 / 51.2 | 43,200 | 3.9 |

- **Warm:** every query meets the roadmap target (p95 < 750 ms). The worst is 355 ms, for an
  edge drilldown with the focus account's 17k records in one 100k-record exhibit.
- **Cold:** at 100k it does not meet the target (2.4–4.7 s). As in Phase 02, the time goes to
  the first parse and projection of every exhibit.
- **Payloads:** the main view stays under 91 kB whatever the group size, because the graph is
  capped and the complete table is paged. No payload contains message text.
- **Peak RSS:** 338 MB at 10k and 1,248 MB at 100k. This is the peak of the whole benchmark
  process, including building the synthetic files and upload copies in the same process. It is
  not the route's own memory, which the alloc column gives.
- The 1,000-account one-week row is omitted: its synthetic posts all fall on the first day, so
  that query is an empty view.

## Commands and outcomes

- `uv run ruff check .` and `uv run ruff format --check .` passed.
- `uv run mypy` reported no issues in 362 files.
- `uv run pytest -m "not slow"`:
  - Full run: 1588 passed, 1 skipped (torch). The only failure was
    `test_committed_openapi_matches_app`, because the run started before `openapi.json` was
    regenerated.
  - `tests/w1_g_api` re-run after regeneration: 930 passed.
- `uv run python -m textstyle_api.openapi_export`, then `cd apps/web && npm run gen:api`.
- `cd apps/web && npm run lint`: 0 errors. The 68 warnings were already there.

## Known limits

- Cold requests at 100k records take seconds, which the UI handoff must handle as Phase 02
  noted. Each warm request still re-scans the focus account's exhibit (no per-snapshot index is
  kept). That is enough for the targets, and is the next step if a larger exhibit needs it.
- Co-posting is per group conversation. A Discord export is one channel and a Telegram export is
  one chat, so there is one conversation per exhibit unless an importer splits threads.
- The table's `q` search runs over labels in process (substring match). The accounts route
  counts records under the scope but has no ranking.
- No export of rows or methodology yet; the foundation has no approved local artifact mechanism.

## Remaining handoffs

- **2:** the Communications case view: focus picker, shared filters, the complete table, the
  evidence drawer with source jumps and the empty states per unavailable reason, built with the
  generated types (`CaseCommunicationsResponse`, `CommunicationEdgesPage`,
  `CommunicationEdgeRecordsPage`, `CommunicationAccountsPage`).
- **3 (UI part):** the capped one-hop diagram synchronized with the table, and the Playwright
  spec (keyboard drilldown, node/table equivalence, edge type toggles, stale filters).

## Addendum: explicit email recipients (closes decision 2 for email)

The gap named in decision 2 (email `To`/`Cc` were not imported, so email gave reply edges only) is
closed for email. No other importer reads recipients; they keep reporting the edge type as
unavailable (`importer_has_no_recipient_field`).

- **Importer** (`ingest/importers.py`, `RawMessage.recipients`). `To`, `Cc` and, only when the
  stored message has one, `Bcc` are read into `MessageRecipients` (parse metadata).
  - Address: local part as written, domain case-folded. The display name is kept apart and is
    never used for identity or exposed by the API.
  - Counted as unreadable, never guessed: a named group (even one that lists members: it is not
    expanded), a header with parse defects (the whole header), and an address with no local part
    or domain. A repeated address is one entry (header fields merged, repeats counted).
  - `None` means the message has no recipient header at all.
- **Nothing existing changes.** `recipients` is `compare=False`, like `conversation_kind`, so no
  parsed value, `MessageRef`, text view or scoring corpus moves and `PARSER_VERSION` and
  `PROJECTION_REVISION` stay as they are. `test_email_recipients.py` parses the synthetic mail
  with and without every To/Cc/Bcc header (the new fixture and `harbour_demo/E3-ops-mail.mbox`)
  and asserts identical messages, events and refs.
- **Edge type `recipient`** (`relationships.py`, schema `communications-v1` extended in place).
  Sender -> a listed recipient, counted per direction as distinct messages; every record names
  its header field (`CommunicationRecord.header_fields`), the edge the union
  (`CommunicationEdge.header_fields`). The account key is the lowercased address, the same key a
  sender gets, so a recipient who also writes in the exhibit is that account; one who never
  writes gets an exhibit-scoped account of its own. No merge across exhibits or with chat
  accounts. A group message therefore gives no incoming edge to the group's members.
- **Capability and reasons.** `ImporterCapability.recipient_field = "To, Cc, Bcc"` for email.
  New unavailable reasons: `importer_has_no_recipient_field` and `recipients_not_stated` (an
  email exhibit where no message has a readable recipient). `payload.recipients`
  (`RecipientCounts`: focus messages, with recipients, unreadable entries, repeats, to self) is
  null, not zero, when the focus exhibit cannot state recipients.
- **Default.** The API default stays `direct`, `reply`: a default that included `recipient` would
  make every non-email request `partial`. The case view asks for `direct`, `recipient`, `reply`
  itself (URL default); `recipient` sits after `direct` in `EDGE_TYPES`. `RELATIONSHIPS_REVISION`
  is now 2.
- **UI.** Legend (dash-dot), filter toggle, status line with the unavailable reason, table rows,
  a "Recipients" fact, and the drawer ("Header field" and "listed in To/Cc/Bcc" per record).
- **Fixture.** `tests/fixtures/synthetic_only/email_recipients/E1-recipients.mbox`: To/Cc, a
  case-different domain, a named group, an undisclosed-recipients group, a malformed header, a
  duplicate across To/Cc, a repeated address, a Bcc and a message with no recipient header.
- **Known limits.** Group members are not expanded (a deliberate choice: a group address is not
  an explicit recipient list). Repeated `To`/`Cc`/`Bcc` headers in one message are all read. Address matching to senders is by full case-fold, because the
  sender key was already lowercased. Mailing-list expansion, aliases and `Reply-To` are not read.
