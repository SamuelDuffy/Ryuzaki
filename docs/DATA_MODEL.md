# Data model: one canonical record, any platform, any model

```
raw source ──adapter──► Message records ──cleaning/windows──► Corpus A, Corpus B ──Scorer──► ComponentScore
(per platform)          (same for all)                          (models only see these)
```
- **Adding a platform** = one adapter (`packages/eval/textstyle_eval/datasets/`, or
  `textstyle_core/ingest` for user uploads).
- **Adding a model** = one class implementing `Scorer.score(corpus_a, corpus_b)`, registered
  as a runner comparator kind.
- Nothing else changes. The same models ran unchanged on Reddit and Enron.

## Canonical `Message` (`packages/core/textstyle_core/schemas/data.py`)
| field | meaning | notes |
|---|---|---|
| `message_id` | unique within the dataset | |
| `author_id` | the account/mailbox/persona that wrote it | an account, not a verified person |
| `conversation_id` | thread proxy | Reddit thread, email normalized subject, Discord channel+day, SMS conversation |
| `reply_to_id` | the message this replies to | Reddit `reply_to`; email `In-Reply-To` when present. Added 2026-11-23 |
| `platform` | `reddit`, `email`, `synthetic`, `upload`, … | used for domain warnings |
| `timestamp_utc` | when written | enables time-gap slices |
| `text` | **authored text only**, after platform cleaning | never logged or committed |
| `topic` | coarse topic label if the source has one | subreddit; None for email |
| `split` | train / val / test, assigned by AUTHOR | |

## Why replies and threads matter
1. **Contamination:** replies quote the other person, so quotes must be removed or the model
   matches the wrong author. (Enron lesson: unstripped signatures and quotes produced a
   false finding, retracted in X1b.)
2. **Accommodation:** people mirror the style of whoever they reply to. Same-thread
   negatives are the honest hard test.
3. **Audience changes register** (boss vs friend, public vs DM). That's a future
   `audience` field: 1:1, group, public.

## Per-platform cleaning checklist (adapter must do all that apply)
| platform | keep | strip / handle |
|---|---|---|
| Email | sent mail by the owner | quoted history ("Original Message", Lotus headers, `>`), forwards, **per-author repeated signatures**, legal disclaimers |
| Reddit | comments/posts | `>` quotes, bots/AutoModerator, `[deleted]`/`[removed]` |
| Discord | user messages | bot messages, `@mention`/channel tokens, reaction-only and embed-only lines, edited-message duplicates; **group bursts into turns** |
| SMS / iMessage | sent messages | reaction text ("Liked …", "Emphasized …"), multipart splits (rejoin); note that **autocorrect is the keyboard's style, not the person's** |
| Wikipedia (MAC) | an editor's added text | templates/markup, reverts, bot edits |

## Known gaps (planned)
- **Turn grouping:** "25 messages" means very different amounts of text on Discord/SMS vs email.
  Windows by tokens partly cover this; explicit turn merging is still to do.
- **`audience` field:** not yet in the contract.
