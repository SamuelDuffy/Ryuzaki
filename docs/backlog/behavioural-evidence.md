# Behavioural evidence module: plan (sockpuppet and alt-account questions)

Status: PLAN, written 2026-11-25 at the owner's request. Not started. The owner asked for it to be
platform-neutral, useful for forensic casework generally, and not tied to any one community.

## 1. Why it belongs in the project
- **The question is real casework.** "Are accounts A and B operated by the same person?"
  comes up in harassment campaigns, ban evasion, astroturfing, coordinated fraud, insider
  leaks and platform sockpuppet investigations (e.g. Wikipedia's SPI process). Investigators
  routinely combine writing style with *behaviour*.
- **Style alone has known blind spots** (validation so far):
  - disguise (X8);
  - register shift (X7, X9);
  - AI-assisted text (X10b);
  - same-community homogeneity (`community-homogeneity.md`).
- Behavioural signals fail in different ways, so they are useful as independent evidence.
- **The research basis exists.** Sockpuppet studies find that sockpuppet pairs:
  - post at characteristic times;
  - rarely talk *to* each other but often back each other up;
  - cluster in the same threads;
  - write similarly.
  
  For example, Kumar et al. 2017, "An Army of Me: Sockpuppets in Online Discussion
  Communities", and Solorio et al. 2013 on Wikipedia sockpuppets. Read and digest both into
  `docs/references/` before building (P0). Kumar 2017 is digested from the abstract
  (`docs/references/kumar2017_sockpuppets.md`); the full paper and Solorio 2013 are still to read.

## 2. Scope (fits `forensic-scope.md`; nothing here changes it)
- **Hypothesis-driven only.** The examiner names A and B; the tool reports evidence for that
  pair.
- **No "find the alts of X" mode, and no ranking of a community's accounts.** That remains a
  non-goal (OUTLINE 01.3).
- Pairs other than A–B are scored **only** as the background distribution for calibration,
  inside one case's data, and are never shown or exported.
- **Text and metadata already in the case export only:** timestamps, threads, reply links.
  No IP or device data, no cross-platform lookups.
- **State what the evidence can and can't show.** Behaviour shows *coordination or shared
  operation*, which also fits a household sharing a device, a team running accounts, or
  "meatpuppets" (different people acting together). Reports must say "consistent with common
  operation", never "same person".

## 3. What it measures
All signals come from fields the importers already produce or should: `timestamp_utc`,
`conversation_id`, `reply_to_id`. Every signal is platform-neutral.

| family | signals | why it carries information |
|---|---|---|
| **Temporal** | activity-hour and weekday profiles; gap distributions; **co-activity**: are A and B active in the same minutes; switch latency (A stops, B starts) | One operator has one clock and one schedule. The direction is NOT assumed: Kumar et al. 2017 find sockpuppet pairs post in the same discussion at the same time *more* than ordinary pairs, while nick variants alternate. Fitted models learn the direction per setting (`docs/references/kumar2017_sockpuppets.md`) |
| **Interaction** | direct replies A↔B; agreement/support replies; shared interlocutors; joint thread participation; avoiding addressing each other | Sockpuppets support each other and avoid arguing with each other |
| **Response-conditioned style** (the owner's "both replied 'shut up' to 'I don't like raspberries'") | for similar *prompts* (the message replied to), how similar are A's and B's *responses*, against how other users respond to the same kind of prompt | It captures reflexes and pragmatics that whole-corpus style averages away; it only counts if the shared reaction is **rare** in the community |
| **Target overlap** | the same threads, people or topics engaged; first appearances | Coordinated accounts pursue the same targets |

## 4. The key design idea: calibrate inside the case
- The style LR is calibrated on an external population (Reddit, Enron…), which overstates
  evidence when A and B share a community.
- Behavioural evidence is naturally calibrated **within the case**: compare the A–B signal
  with the same signal for *all other account pairs in the same export* that have enough
  activity. That makes community slang, shared schedules (a school, a time zone) and busy
  threads part of the background automatically.
- **Output per signal family:** a within-case percentile and a likelihood ratio, from
  validation data, of "this extreme a value given common operation vs different operators",
  plus the size of the background (number of accounts and pairs).
- The same trick could later fix the style LR's community problem: S-norm or a re-centred LR
  using the case's own other accounts as the cohort.

## 5. Validation data (nothing ships without it; rule 3)
| source | what it gives | caveats |
|---|---|---|
| **Ubuntu IRC nick variants** (`bob` / `bob_` / `bob|away`, already in our data, currently merged) | real same-person alt pairs with natural timing and interaction | weak labels; variants are often sequential, not concurrent |
| **Synthetic splits**: one real account's messages randomly split into two pseudo-accounts | unlimited positives for style and timing | no deliberate deception or interaction behaviour; an upper bound only |
| **Wikipedia sockpuppet investigation archives** (public, confirmed cases) | real deceptive sockpuppets, with talk-page interaction | needs a dataset card and approval; MAC editor IDs map to accounts |
| Published sockpuppet datasets (e.g. Kumar et al.'s Disqus data, if obtainable) | labelled sockpuppet groups | access by request; licence check |

**Primary metric:** TPR at ≤5% FPR on same-community different-operator pairs, per family and
combined, with author-grouped bootstrap (as everywhere else).

## 6. Phases
| phase | deliverable | acceptance | effort |
|---|---|---|---|
| **P0** | Literature digests; importers keep `reply_to_id` (Discord `reference`, Slack `thread_ts`/parent, Telegram `reply_to_message_id`, email In-Reply-To); dataset cards for Ubuntu alts and Wikipedia SPI | reply links present in normalized output; tests | 1–2 days |
| **P1 temporal** | `textstyle_core/behaviour/temporal.py`: activity profiles, co-activity, switch latency; within-case percentile | validated on Ubuntu alts and synthetic splits; reported per family with CIs | 2–3 days |
| **P2 interaction** | reply graph between A, B and others: support/agree vs argue, shared interlocutors, thread co-presence | as P1, plus Wikipedia SPI if approved | 3–4 days |
| **P3 response-conditioned style** | match A's and B's replies to *similar prompts* (prompt similarity via embeddings); compare responses with LUAR or E1d; weigh by how common the response is in the case | must beat whole-corpus style on the same pairs beyond the CI (rule 8), or it is dropped | 4–6 days |
| **P4 report** | a separate "Behavioural evidence" section in the report: per-family LR + percentile + background size + the caveat in §2 | no fused number until P5 | 1–2 days |
| **P5 combination** | combine style and behaviour LRs only after measuring their dependence (they are **not** independent: sockpuppet operators coordinate both) | joint calibration validated; otherwise keep them separate | later |

## 7. Risks
- **Misuse as an alt-finder.** Mitigated by the hypothesis-only design, no ranking output, and
  audit logging of which pairs were requested.
- **Shared-device and household confounds** produce real behavioural matches by different
  people. The report wording handles this; validation should include a "same household"
  proxy if any data allows.
- **Weak labels** (Ubuntu nick variants) can inflate results; check against synthetic and
  SPI data.
- **Small cases.** With few active accounts the within-case background is too thin, so the
  result is INCONCLUSIVE below a minimum number of background pairs (set on validation data).
