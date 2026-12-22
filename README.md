<div align="center">

# Ryuzaki

**A local-first digital forensics workstation with calibrated authorship verification built in.**

Bring in chats, email, device logs, images, audio and video. Search them, place them in time, trace
every observation back to its source bytes, and hand over a package someone else can verify offline.

[![CI](https://github.com/SamuelDuffy/Ryuzaki/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/SamuelDuffy/Ryuzaki/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009688)
![Next.js](https://img.shields.io/badge/web-Next.js%20%2B%20TypeScript-000000)
![Runs locally](https://img.shields.io/badge/evidence-stays%20on%20your%20machine-2f6f4f)

[Results](#sealed-test-results) · [What it does](#what-it-does) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Docs](#documentation)

</div>

![The evidence view: every artifact in the case, with a message's source, thread and review state in the inspector](docs/media/evidence-dark.png)

*Every screenshot is the real app on a synthetic case. Every person and message is invented.*

## Why it's different

- **It has been tested on authors it never saw.** Each profile was frozen, then scored once
  on sealed test authors, across five genres. The results are below, misses included.
- **It can say "I don't know".** Too little text, the wrong genre or a mismatched register returns
  INCONCLUSIVE instead of a guess.
- **Everything leads back to the evidence.** Observations carry a reference to the exact exhibit and
  record. Files are hashed, and comparisons, exports and message views go into a hash-chained audit trail.
- **AI has to earn its place.** Drafted leads hide their interpretation until the examiner has opened
  every cited original. The server enforces it.
- **Evidence stays local.** There is no cloud service to sign up for, and the containers run with the
  model hub forced offline.

## Sealed test results

Given *questioned* writing and a person's *known* writing, how often does Ryuzaki find the true match
while wrongly matching at most 5% of the hardest different-author pairs?

| Genre | Unseen test authors | True matches found at ≤ 5% false matches | ROC-AUC |
|---|---:|---:|---:|
| Technical email (Apache lists) | 290 | **90.3%** [85.2, 94.2] | 0.984 |
| Forum (Reddit)\* | 200 | **85.7%** [76.3, 92.9] | 0.985 |
| Email (Enron) | 41 | **79.3%** [55.8, 89.3] | 0.948 |
| IRC chat (Ubuntu) | 386 | **73.3%** [66.7, 79.5] | 0.948 |
| SMS (NUS) | 47 | **65.6%** [48.2, 84.0] | 0.943 |

Brackets are 95% confidence intervals, bootstrapped by author. The metric was declared before testing.

**More known writing helps.** On 1,959 fresh IRC users, going from 25 to 100 known messages (against
10 questioned) raised the match rate from 88.8% to 93.3%, a gain of 4.4 points [0.2, 9.6].

<details>
<summary><b>Conditions, error rates of the deployed thresholds, and sources</b></summary>

<br>

The SUPPORTS label uses its own thresholds, set on validation authors. Its worst false-SUPPORTS rate per genre:

| Genre | Worst false-SUPPORTS rate |
|---|---|
| Technical email | 3.4% [1.1, 6.8] |
| Forum | 4.3% [1.8, 7.8] |
| Email | 0% (upper bound 8.6%) |
| IRC | 2.5% [0.8, 4.7] |
| SMS | 1.1% [0, 5.2] |

- \* The style encoder (LUAR) was trained on Reddit, so forum results may benefit from overlap.
- **Forum, same conversation:** a later re-check failed its false-SUPPORTS rule when both sides came
  from the same conversation. Ryuzaki now withholds SUPPORTS there, and when separation can't be
  established ([note](docs/notes/forum-same-conversation.md)).
- **Technical email** applies only when that genre is declared, with 10–25 known and 10–25 questioned
  messages. Below 10 questioned, the answer is INCONCLUSIVE.
- **Email and SMS** have few calibration authors, so they rarely reach a categorical SUPPORTS (email
  0–11%, SMS 2–52% of true pairs). Their reports rest on the likelihood ratio and validation table.
- **IRC with 100+ known messages** says SUPPORTS for 92.2% of true pairs at 3.5% false SUPPORTS.
- **Known ways to break it:** deliberate disguise, register shift and AI rewriting.

Sources: `artifacts/analyses/w4a_apply-*-test-*/report.json`, `artifacts/runs/w4a_sealed_*`,
`artifacts/runs/w5_sealed_*`, `artifacts/runs/w6_sealed_asf-233bb5e4-6a18eaf7`. Write-ups:
[W4-A](docs/notes/W4-A.md), [W5](docs/notes/W5.md), [W6](docs/notes/W6.md),
[validation report](docs/VALIDATION_REPORT.md), [model card](docs/MODEL_CARD.md).

</details>

> [!IMPORTANT]
> Ryuzaki is a research prototype and is **not accredited for casework**. It compares writing styles;
> it does not identify people, and it has no "search everyone" mode.

## What it does

<table>
<tr>
<td width="50%"><img src="docs/media/timeline-dark.png" alt="Timeline with separate lanes for messages, device records and images"><br><b>Timeline.</b> Messages, device records and images on one axis. Undated and assumed-clock records are counted separately, never blended in.</td>
<td width="50%"><img src="docs/media/communications.png" alt="Communications view with a relationship's supporting records in the inspector"><br><b>Connections.</b> Who wrote to whom, with the basis for each link and the records behind it.</td>
</tr>
<tr>
<td width="50%"><img src="docs/media/locations.png" alt="Location points drawn on a local plane with their stated accuracy"><br><b>Locations.</b> Points drawn with their stated accuracy. No map tiles, so nothing is fetched.</td>
<td width="50%"><img src="docs/media/sqlite-inspector.png" alt="SQLite page inspector showing pages, freelist and WAL"><br><b>Low-level inspection.</b> SQLite and WAL files read byte by byte, without running SQL from the evidence.</td>
</tr>
</table>

Each analysis is labelled in the app as **validated**, **descriptive** or **experimental**. Authorship
comparison is the only validated one. Experimental output never feeds a verdict.

| Area | What you can do |
|---|---|
| **Intake** | Import Discord, Telegram, WhatsApp and email exports, mapped CSV/JSON, device logs, locations, PNG, MP4 and WAV through a queue that survives a restart. Flag mismatched file types and check known-file hash sets. |
| **Review** | Search the whole case; tag, bookmark, annotate and track review state; follow threads, contacts, calls and attachments. |
| **Authorship** | Compare a questioned account with a known writer and get a calibrated likelihood ratio, readable style habits and error rates for similar conditions. |
| **Text analysis** | Find reused passages and profile writing habits. *Experimental:* style change, author boundaries, conversational accommodation and cross-platform eligibility. |
| **Time and events** | *Experimental:* reconcile device clocks from declared anchors, and rebuild one conversation from overlapping exports with the conflicts shown. |
| **Media and devices** | Listen to original audio samples and read image metadata. *Experimental:* video frame timing, measurements from a photo, cell-sector checks and footwear comparison. |
| **Challenge the case** | Weigh competing hypotheses, raise the objections an opposing expert might, see which exhibit a result depends on, and rank what to acquire next. |
| **Blinded review** | Release evidence in stages and record each decision before the next stage is shown. |
| **Lab operations** | Handle examination requests, custody logs, legal holds, retention, purge and restore. |
| **Hand over** | Export findings with citations, redacted copies checked for leaks, and a review package with a script-free viewer that verifies offline. |

### Authorship verification

![Comparing a questioned account with a known writer, then with a different writer](docs/media/demo.gif)

*Recorded before the December 2026 redesign; the comparison flow now lives inside the case.*

A report states the competing propositions, the log10 likelihood ratio with a verbal scale, the
validation results for cases like this one, the method versions and the evidence hashes. It never states
"the probability it's the same person". The answer is one of three:

- **SUPPORTS:** the styles are consistent with a common author.
- **INCONSISTENT:** the styles point to different authors.
- **INCONCLUSIVE:** the evidence is insufficient or outside what was validated, with the reason.

### An AI investigator with a gate it can fail

*Experimental.* An investigation job searches the case through read-only, scoped tools and drafts leads
with their citations. Before any agent can be released it must pass a gate whose thresholds were frozen
in advance, on synthetic case families that include exculpatory and contradictory evidence.

**No agent has passed yet.** The rule-based baseline ran the full gate and failed, and
[that result is committed](docs/notes/AI-GATE.md). The groundwork for local models is in place: pinned
revisions, hash-checked offline installs and a loopback-only runtime. The model-driven agent is in
review ([#116](https://github.com/SamuelDuffy/Ryuzaki/pull/116)).

## Landing next

These are open pull requests and are **not on `main` yet**:

- **Speech and documents:** local transcription and translation
  ([#132](https://github.com/SamuelDuffy/Ryuzaki/pull/132)), PDF and Office readers with OCR
  ([#125](https://github.com/SamuelDuffy/Ryuzaki/pull/125)), mail containers and archives
  ([#128](https://github.com/SamuelDuffy/Ryuzaki/pull/128)).
- **Media:** JPEG, WebP, TIFF and HEIC ([#135](https://github.com/SamuelDuffy/Ryuzaki/pull/135)),
  playback that seeks to a cited frame ([#127](https://github.com/SamuelDuffy/Ryuzaki/pull/127)),
  video structure review ([#134](https://github.com/SamuelDuffy/Ryuzaki/pull/134)).
- **Phones and systems:** carrier call records ([#120](https://github.com/SamuelDuffy/Ryuzaki/pull/120)),
  offline tower lookup ([#119](https://github.com/SamuelDuffy/Ryuzaki/pull/119)), plist, registry and
  $MFT parsers ([#121](https://github.com/SamuelDuffy/Ryuzaki/pull/121)), Sigma and YARA rules
  ([#126](https://github.com/SamuelDuffy/Ryuzaki/pull/126)).
- **Case handling:** resumable intake ([#136](https://github.com/SamuelDuffy/Ryuzaki/pull/136)), verified
  backup and restore ([#133](https://github.com/SamuelDuffy/Ryuzaki/pull/133)), a unified examiner report
  ([#137](https://github.com/SamuelDuffy/Ryuzaki/pull/137)).

The full plan is in the [roadmap](docs/roadmap/README.md).

## Quick start

You need [uv](https://docs.astral.sh/uv/) and Node 22. No model or dataset is required.

```bash
git clone https://github.com/SamuelDuffy/Ryuzaki.git && cd Ryuzaki
make bootstrap                                          # locked Python packages

# terminal 1: the API
RYUZAKI_CASES_DIR=/tmp/ryuzaki-cases uv run uvicorn ryuzaki_api.main:app

# terminal 2: the web app
cd apps/web && npm ci && npm run dev                    # http://localhost:3000
```

Choose **Open sample case**, or load the larger Harbour Dispatch case and open it from Cases:

```bash
uv run python scripts/seed_demo_case.py --mixed
```

The [walkthrough](docs/demo/harbour-dispatch.md) explains what is planted in it. Without a model
installed, Ryuzaki uses a labelled mock that never returns a verdict.

**See the scoring path end to end, offline.** `make demo` runs three synthetic comparisons, replays each
from its manifest, then flips one bit in an input to prove the tampering is caught.

<details>
<summary><b>Run with the validated authorship model</b></summary>

<br>

The profile bundle is not in git because it contains text fragments from licensed datasets. Building it
needs those datasets and the validated runs:

```bash
uv sync --all-packages --all-extras                     # adds torch and the encoders
uv run python scripts/build_profile.py --with-candidate email_technical

RYUZAKI_PROFILE_BUNDLE=data/models/profile-luar-<hash>.pkl \
RYUZAKI_AUDIT_LOG=/secure/path/audit.jsonl \
RYUZAKI_BUILD_COMMIT=$(git rev-parse HEAD) \
  uv run uvicorn ryuzaki_api.main:app
```

The deployed profile is `profile-luar-bac18e3a`. To run everything in containers bound to `127.0.0.1`, see
[`docs/OFFLINE.md`](docs/OFFLINE.md).

</details>

<details>
<summary><b>Tests and checks</b></summary>

<br>

```bash
make check                                              # ruff, mypy, pytest, web lint and build
(cd apps/web && npx playwright install chromium)        # once
make e2e                                                # every browser test, including the live API
make workflow-gate                                      # comparison workflow, browser tests, offline demo
make mixed-smoke                                        # intake to export on mixed evidence
uv run python scripts/verify_artifacts.py artifacts/runs/<run_id>
uv run python scripts/verify_audit_log.py <audit.jsonl>
```

On a fresh clone `verify_artifacts.py` reports PARTIAL: per-pair prediction files stay local because of
dataset licences, so it checks every other file and prints their recorded hash.

</details>

## How it works

```mermaid
flowchart LR
    A[Exports, logs<br/>and media] --> B[Intake<br/>hash and parse]
    B --> C[(Local case store<br/>evidence references)]
    C --> D[Review<br/>search, timeline, connections]
    C --> E[Analysis<br/>validated, descriptive, experimental]
    C --> F[Investigation job<br/>read-only tools]
    F --> G[Originals-first<br/>lead review]
    D --> H[Findings]
    E --> H
    G --> H
    H --> I[Reports and<br/>verifiable packages]
    C -.-> J[[Hash-chained<br/>audit trail]]
    I -.-> J
```

| Path | Contents |
|---|---|
| [`apps/web`](apps/web) | Next.js workstation |
| [`apps/api`](apps/api) | FastAPI service: cases, analyses, investigation jobs, audit trail |
| [`packages/core`](packages/core) | Shared contracts, parsers, stylometry, encoders, calibration and decision policy |
| [`packages/eval`](packages/eval) | Dataset adapters, author-disjoint splits, metrics, benchmark runner and case simulator |
| [`experiments`](experiments) | Experiment configs, write-ups and the [forensic research lane](experiments/forensic_research/README.md) |
| [`artifacts`](artifacts) | Checksummed runs and analyses behind the published numbers |
| [`packages/workers`](packages/workers), [`infrastructure/cdk`](infrastructure/cdk) | Optional AWS pipeline: not deployed, and its worker still uses a mock scorer |

### Rules the project holds itself to

1. Authors are split before any pairs are built, and nothing is fitted on test data.
2. Published metrics trace to a checksummed artifact. A missing metric is shown as unavailable.
3. A raw similarity score is never called a probability.
4. A simpler model stays unless the complex one wins beyond its confidence interval.
5. Failed gates and negative results are kept and published.

## Documentation

| Read this | For |
|---|---|
| [Model card](docs/MODEL_CARD.md) · [Validation report](docs/VALIDATION_REPORT.md) | What the authorship model can and can't support |
| [Five-minute demo](docs/DEMO.md) · [Harbour Dispatch](docs/demo/harbour-dispatch.md) | Guided tours on synthetic data |
| [Offline install](docs/OFFLINE.md) | Running it where evidence can't leave the machine |
| [Roadmap](docs/roadmap/README.md) · [Status](docs/roadmap/STATUS.md) | What is built and what is planned |
| [Decisions](docs/decisions/) · [Build notes](docs/notes/) · [Experiments](experiments/notes/) | Why things are the way they are, including what failed |
| [Dataset cards](docs/dataset_cards/) · [Data model](docs/DATA_MODEL.md) | Data sources, licences and contracts |
| [`CLAUDE.md`](CLAUDE.md) · [Module guide](docs/redesign/README.md) | Rules and patterns for contributing |
