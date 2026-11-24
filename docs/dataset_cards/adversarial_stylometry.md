# Dataset card: adversarial_stylometry (Riddell-Juola corpus + Extended Brennan-Greenstadt)

Status: RJ APPROVED, EBG LIMITED (user decision 2026-11-24)

Checked 2026-11-24 by reading the replication paper's text and the source APIs. Nothing has
been downloaded.

## Why it matters
These corpora test **deliberate disguise**: the biggest untested forensic risk. Each author
supplied normal writing plus essays written while trying to hide their style:
- **obfuscation:** write differently than usual
- **imitation:** write like novelist Cormac McCarthy

Classic stylometry drops to about 20% accuracy among 10 candidates under both strategies [1].
Whether LUAR resists disguise better is untested.

## Corpora [1]
| corpus | authors (task) | known writing per author | questioned essay |
|---|---|---|---|
| Riddell-Juola (RJ), 2026 replication | 21 control, 27 obfuscation, 17 imitation | ~7,000–7,800 words | ~570–583 words |
| Extended Brennan-Greenstadt (EBG), 2012 | 45 obfuscation, 45 imitation | ~8,700 words | ~564–574 words |

- RJ adds a **control** group (people writing a fresh essay normally), which the original
  study lacked. Without it, disguise effects are overstated [1].
- Known writing = pre-existing formal writing (≥6,500 words, no extensive dialogue or
  quotations) [1].

## Rights and access
| | RJ | EBG |
|---|---|---|
| source | Zenodo 10.5281/zenodo.18729526, `rr_bundle.zip` (2.4 MB) [2] | github.com/psal/anonymouth, `jsan_resources/corpora/amt` (per-author folders) [3] |
| license | **CC0 1.0** for the corpus, metadata and materials; code ISC [1][2] | **not stated** (repo license NOASSERTION) [3]. The replication paper treats it as a third-party dataset "distributed by the original authors" and does not redistribute it [1] |
| participants | crowdworkers (MTurk); metadata.csv included [1] | Drexel participants and paid crowdworkers [4] |
| proposed use | local research; aggregates only | **limited**: local research only, never redistributed |

## Pairing for TextStyle
- Known side = the author's pre-existing writing (split into ~200-word chunks as
  "messages").
- Questioned side = the elicited essay (one ~570-word text).
- Positives: same author × {control, obfuscation, imitation}.
- Negatives: other authors' essays under the same task.
- **Primary readout:** does LUAR's same-author LR collapse under obfuscation or imitation
  relative to control? Do imitation essays look like "McCarthy", i.e. like each other
  (raising false SUPPORTS between imitators)?

## Caveats
Small author counts. The task genre is formal essays, not chat. Imitating a famous novelist
is a specific kind of disguise.

## Sources
[1] H. Wang, P. Juola, A. Riddell, "Reproduction and Replication of an Adversarial
    Stylometry Experiment", arXiv:2208.07395v2; Replication Research 2 (2026).
[2] https://doi.org/10.5281/zenodo.18729526 (license read via the Zenodo API: cc-zero)
[3] https://github.com/psal/anonymouth (read via the GitHub API, 2026-11-24)
[4] Brennan, Afroz, Greenstadt (2012), "Adversarial stylometry", ACM TISSEC 15(3).

## Rights decision (2026-11-24, project owner)
- `adversarial_rj-approved-2026-11-24`: Riddell-Juola corpus, **approved** (CC0).
- `adversarial_ebg-limited-2026-11-24`: Extended Brennan-Greenstadt, **limited**: local
  research only, never redistributed (license unstated).
- CLAUDE.md rules apply to both: data stays in `data/`; no text in logs, artifacts or commits.
