# Dataset card: ubuntu_irc

Status: APPROVED (user decision 2026-11-24: "download them"). Downloaded 2026-11-24.

## What it is
The full #ubuntu IRC channel logs from 2004 to 2019, released with Kummerfeld et al. (2019),
"A Large-Scale Corpus for Conversation Disentanglement" (ACL, P19-1374), as
`acl19-irc-disentanglement_auto-data-full.txt.bz2`. It contains 496,469 automatically
disentangled conversations. [1][2]
- **Real multi-party technical help chat.** It fills the project's biggest gap: real group
  chat. So far the closest genre was SMS.
- Format: one line per message, `<YYYY-MM-DD>-ubuntu.txt:[HH:MM] <nick> text`.
- Measured locally: 4,052,227 lines and 222,240 distinct nicks. **9,463 nicks have ≥50
  messages, 1,436 have ≥200, and 212 have ≥1,000.**

## Rights and access
| field | value |
|---|---|
| upstream | https://github.com/jkkummerfeld/irc-disentanglement (root file; the repo also publishes the data on Hugging Face and TFDS) [1][2] |
| license | The repo's LICENSE.md puts its data under **CC-BY-4.0**, and the Hugging Face card lists CC BY 4.0. [1][2] The full-log archive sits at the repo root rather than in `data/`, so the attribution requirement is followed regardless. |
| local copy | `data/raw/ubuntu_irc/` (gitignored): the archive, LICENSE.md, and SHA256SUMS (`781662bd…5259dc1148`). `bzip2 -t` passes. |
| privacy | Public channel logs. People are identified only by self-chosen nicks, but the text may contain personal information. [2] Never commit, quote or display text; aggregates only. Hash nicks in all artifacts. |
| proposed use | A chat-genre benchmark at scale: train/val/test split by nick, then verification and closed-set attribution. Local only. |

## Author-ID semantics
A nick is an IRC nickname, not a verified person.
- One person may use several nicks (e.g. `bob`, `bob_`, `bob|away`). This makes negatives
  noisy: some "different author" pairs are really the same person.
- One nick can occasionally be used by different people.
- The adapter should merge obvious variants (trailing `_`, `|suffix`, digits) or flag them.
- Join/part and bot lines (e.g. `ubottu`) must be removed.

## Known leaks to handle in the adapter (cf. the X7 Wikipedia signature leak)
- **Addressing by name:** messages start with "nick: …" or contain other users' nicks. Strip
  leading addressee prefixes and replace any known nick in the text with a placeholder.
- **Copy-paste:** command output and pasted logs aren't the author's style. Filter lines
  that are mostly code or paths, or tag them.
- **Topic:** almost everything is Ubuntu tech support, so the topic is nearly constant. That
  is good for style isolation but narrow as a genre.

## Pretraining-overlap risk
Ubuntu IRC is a common NLP corpus (the Ubuntu Dialogue Corpus), so it may appear in model
pretraining data. LUAR's authorship training was Reddit only (docs/references/luar.md).

## Sources
[1] https://github.com/jkkummerfeld/irc-disentanglement
[2] https://huggingface.co/datasets/irc_disentangle
