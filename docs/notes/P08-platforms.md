# P08 platforms: event reconstruction for Telegram, email and WhatsApp

Extends the first slice (`docs/notes/P08.md`), which only joined Discord exports. Nothing here
is research-gated. The acceptance set is synthetic only.

## What was built

- **Identity rules per format** (`packages/core/ryuzaki_core/reconstruction.py`,
  `read_namespaces`, `RECONSTRUCTION_REVISION = "2"`). Equal native message ids join only inside
  one native conversation read from the export. Content is never used to join.

  | Format | Conversation (namespace) | Joins |
  | --- | --- | --- |
  | `discord` | the export's `channel.id` | yes; `no_conversation_id` without a channel id |
  | `telegram` | the export's chat `id`, only for `private_supergroup`, `public_supergroup`, `private_channel`, `public_channel` | yes |
  | `telegram` personal chat, basic group, saved messages, bot chat, or no `type` | none: ids are numbered per exporting account, which the export does not state | no (`no_conversation_id`) |
  | `email` (.mbox/.eml) | `email:thread:<root>`, the root the message's own headers state (first References id, else In-Reply-To, else its own Message-ID); the id is the Message-ID | yes; a message without a Message-ID joins nothing, and the subject is never used |
  | `whatsapp` and every other format | none: the text export has no message id | no (`format_not_supported`) |

  An email exhibit holds many threads, so namespaces are per message. Its exhibit-level label is
  `email:message-id`. "Overlapping exports" now means two exhibits that share any message-level
  namespace.
- **Replies outside the conversation.** A Telegram reply with `reply_to_peer_id`, or a Discord
  reply whose `reference.channelId` names another channel, is never resolved inside this
  conversation, even when the same id exists here. It stays `target_missing` with its cited
  occurrence.
- **Guarantees kept.** Conflicts stay one flagged record and are never combined. Absent reply
  targets are never created. Bounds from row order keep the known caveat, which is now also in the
  API `limits` text. No contract was changed: `NamespaceState` values are reused, and the
  per-format wording is in the UI.
- **API** (`apps/api/ryuzaki_api/reconstruction.py`) passes each exhibit's stored bytes to
  `read_namespaces` (read for the chat `type` and the reply scope only), and computes overlap per
  message namespace. No route was added or changed.
- **Web.** The Exports table describes each format's rule: "Thread read from each message's
  headers" for email, "Ids numbered per account in this chat type" for an ungrounded Telegram
  export, and "No message ids to join on" for WhatsApp. The help and registry text list the
  supported formats.
- **Simulator** (`packages/eval/ryuzaki_eval/simulator/reconstruction.py`). One corruption plan
  is rendered per platform (`PLATFORMS`). The Discord seeds and bytes are unchanged, so the
  first-slice fixture is byte-identical.
  - Telegram adds E4, a basic group with the same chat id reusing ids. It must join nothing.
  - The email decoy is another thread root reusing the Message-IDs.
  - WhatsApp is the control: no ids, and it cannot omit a time.

  `HELD_OUT_EVERY` gives held-out threads per platform.
- **Run.** `scripts/reconstruction_eval.py --split {development,held_out} [--platform ..]
  [--run-dir artifacts/runs]`. The committed run is
  `artifacts/runs/reconstruction_platforms-e4279682bdfe/{development,held_out}.json`. Every
  ratio there carries its counts. No value is quoted in this note.
- **Fixtures.** `tests/fixtures/synthetic_only/reconstruction/{telegram,email,whatsapp}/`, made
  by `scripts/make_reconstruction_fixture.py`. Each `expected.json` is derived from the truth and
  the identity rule.

## Tests

- `tests/reconstruction/test_reconstruction_platforms.py`:
  - acceptance invariants for discord, telegram and email on the development and held-out splits:
    zero false merges, zero fabricated events, every conflict exposed, every absent target
    unresolved;
  - the WhatsApp control joins nothing;
  - Telegram: chat-scoped versus per-account chat types, no chat id, a cross-chat reply, and
    zoneless times shown as a conflict;
  - email: thread root, the same Message-ID in another thread, no Message-ID and subject, an
    absent target, and an altered body;
  - a Discord cross-channel reply.
- `tests/w1_g_api/test_reconstruction_platforms.py`:
  - Telegram and email through the real upload and route: counts against `expected.json`,
    exhibit states, and no text or labels in the payload, trail or logs;
  - an email decision;
  - WhatsApp is Inconclusive.
- `apps/web/e2e/case-reconstruction.spec.ts`: Telegram, email and WhatsApp live-API tests next
  to the Discord ones.

Commands: `uv run pytest tests/reconstruction tests/w1_g_api/test_reconstruction*.py`, and
`cd apps/web && E2E_PORT=1307 E2E_API_PORT=1317 npx playwright test e2e/case-reconstruction.spec.ts --workers=2`.

## Known limits

- **Telegram times carry no zone.** The importer reads them as UTC, so the status is `assumed`.
  The same message exported in two zones shows a time conflict. It is not reconciled, because the
  importer does not read `date_unixtime`.
- **Email bodies are compared after quote and signature removal.** Repeated-signature removal
  depends on the sender's other messages in that mbox, so a genuine copy can show "content
  differs" (a conflict, never a false merge).
- **A reply can show `target_missing` when its target is present.** This happens when the reply
  states only In-Reply-To (no References): its thread root is then its parent. Nothing is
  invented, but the link can be missed.
- **A cross-chat or cross-channel reply also shows as `target_missing`.** The wording is "missing
  from every export", even when the other chat is in the case.
- **Phase 01 still links cross-chat replies.** The Evidence projection's own reply link inside an
  exhibit does not know `reply_to_peer_id`, so a Telegram cross-chat reply can link to an
  unrelated message there. This lane does not own that code; it is reported for follow-up.
- **Only Telegram Desktop single-chat JSON is read.** Full-account exports are not.
- **`no_conversation_id` stands for two reasons.** It covers both "no conversation id" and "ids
  numbered per account". A separate state would be a contract change, so it is not added here.
  The UI words it per format.
