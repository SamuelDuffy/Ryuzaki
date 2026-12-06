# Case workspace: product and frontend backlog

Status: IDEAS, recorded 2026-11-24 from the owner's direction. Not scheduled.
- `CLAUDE.md` still lists the Agentic Audit Lab as out of scope. Promoting this is the owner's
  call.
- Constraints that apply throughout:
  - `docs/backlog/forensic-scope.md`: no population search to name someone.
  - `docs/OUTLINE.md` Mode F: agents never assign a probability or change a calibrated score.

## The idea in one paragraph
The analyst uploads a case's raw exports (email mailboxes, chat exports, several files) and asks
a specific question: "Is account A the same person as account B?" Agents do the preparation:
parse the files, find the accounts, clean the text, pick comparable subsets, and check the
gates. They show the plan for approval. The **validated deterministic pipeline** then produces
the LR and the conclusion. The UI shows the result with its calibration population, its known
error rates (from `docs/VALIDATION_REPORT.md`), warnings, an explanation, and a full audit trail.

## A. Normalizer: raw exports to the model's Message format
Today, `textstyle_core.ingest` parses plain-text chat, single-author text, and a JSON chat list
into `Message`s, and has speaker selection.

To add:
- [x] **Deterministic importers** (2026-11-24): `textstyle_core/ingest/importers.py` with
  8 synthetic-fixture tests, plus the CLI `scripts/normalize.py` (auto-detects the format and
  writes model-ready JSON Lines with a per-speaker summary, never printing text).
  - [x] email: `.mbox` and `.eml`, with quoted-reply, "On … wrote:", "Original Message",
    forward and signature removal; thread from References, In-Reply-To or subject;
  - [x] WhatsApp `.txt` (Android and iOS; day/month order inferred; 12- and 24-hour clock);
  - [x] Slack export directory (users.json, channels, threads; subtypes skipped);
  - [x] Discord (DiscordChatExporter JSON; bots skipped);
  - [x] Telegram Desktop JSON (service messages skipped; rich text flattened);
  - [x] generic CSV, JSON or JSON Lines with a dotted-path field mapping (`mapped`);
  - [ ] still to do: Slack zip without unzipping, HTML email bodies (plain part only today),
    WhatsApp locale variants beyond `/`-dates, iMessage, Signal, Teams.
- [ ] **Agent-assisted mapping for unknown formats.** An agent inspects the file *structure*
  only (field names, types, a few redacted rows) and proposes a mapping spec, e.g.
  `{author: "from.name", text: "body", time: "ts"}`.
  - The deterministic converter applies the spec, and the user previews and approves it.
  - The agent never rewrites or summarises message text.
  - The spec is saved with the case for reproducibility.
- [ ] Per-message provenance: source file, line or offset, transformation steps.
- [ ] Cleaning report per account: what was removed (quotes, signatures, bots, pasted code,
  URLs) and how much.
- [ ] Account resolution: suggest likely aliases (`bob`, `bob_`, an email display name vs an
  address). The user confirms merges; merges are never automatic.

## B. Agentic preparation: plan, approve, run
- [ ] Turn the question into a plan: which messages form K (known) and Q (questioned), and why.
- [ ] Gate checks, with plain-language warnings, any of which forces INCONCLUSIVE or asks the
  user:
  - too little questioned text (fewer than 5 messages);
  - register or genre mismatch between K and Q (X7, X9);
  - possible disguise or AI-assisted text (X8, X10);
  - language mismatch;
  - no calibration population for this genre.
- [ ] Propose a comparable alternative, e.g. "Use A's Slack messages instead of emails."
- [ ] Pick the calibration population and comparator by genre (X9: STAR on Wikipedia-style
  prose, LUAR on email and chat).
- [ ] Skeptical-reviewer pass: a second agent challenges the plan (topic leakage, quoted text,
  shared templates) before running.
- [ ] Audit trail: every agent proposal, every user approval or edit, the code and model
  revisions, and the input hashes.

## C. Results and reporting UI
- [ ] Result card: conclusion, LR (with a verbal scale), calibration population, the error
  rates for this genre and size slice, and warnings.
- [ ] Evidence explorer: side by side, the distinctive features that drove the result (char
  n-grams, punctuation and casing habits, function words), each with how rare it is in the
  reference population.
- [ ] Sufficiency meter: how the LR would change with more text (from the quantity curves).
- [ ] Exportable case report (PDF): method, data, plan, result, limits. It reuses the
  validation-report sections.
- [ ] Bounded suspect-list mode (X9): rank a *short list that came from other evidence*, with a
  "none of these" option. No population search (forensic-scope.md).
- [ ] Optional sockpuppet view inside one case: which accounts in this case's data are probably
  the same person. Clearly exploratory, with the same base-rate warnings.

## D. Trust, privacy, polish
- [ ] Local-only processing by default; text never leaves the machine and never appears in
  logs (rule 4).
- [ ] Case retention and deletion controls; redaction view for sharing screenshots.
- [ ] The demo mode with synthetic personas (exists) extended to the full case flow.
- [ ] Accessibility: keyboard flow, colour-blind-safe charts (the `docs/figures` palette), and
  dark mode.
- [ ] Design pass with the `frontend-design` plugin (installed 2026-11-24). Prototype the flow
  first as a clickable mock, then build it in `apps/web`.

## E. Case workspace mock (2026-11-29, `docs/notes/web-workspace-mock.md`)
- [x] Clickable mock at `/mock/workspace`: file pool, detail panel, question sentence, live
  pre-comparison checks; three blind reviews applied.
- [x] Add files through the API preview (WhatsApp, Discord, Telegram, email, chat txt/json):
  real counts, dates, SHA-256 (2026-11-29).
- [ ] Register per file from the register gate, size rules from the deployed profile, case
  storage, Compare wired to `/v1/comparisons`.
- [ ] Message preview per account before choosing it (examiner review).
- [ ] Alias linking across files, always user-confirmed (see A).
- [ ] Case audit log: who chose what, when; export of the comparison setup.
- [ ] "Review removed text" view for cleaning, and the field-mapping/extraction flows behind E6.
- [ ] AI-written file descriptions (agentic phase; default structure-only, content opt-in).

## Removed from the earlier plan
- "Search mode: rank 10,000+ candidates" (suggested 2026-11-24). It conflicts with
  forensic-scope.md and is replaced by the bounded suspect list in C.
