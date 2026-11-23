TEXTSTYLE
A Privacy-Conscious, Evidence-Calibrated Authorship Verification Service
======================================================================
EXPANSIVE PROJECT OUTLINE + ML RESEARCH WORKBENCH + AGENTIC AUDIT LAB
Version: 3.0 | Revised: November 23, 2026
Purpose: Solo portfolio project, applied-ML research artifact, and demonstration
         of production engineering capabilities relevant to Magnet Forensics.

HOW TO READ THIS DOCUMENT
-------------------------
[MVP]  Essential for the first genuinely useful end-to-end product.
[V1]   Important for a technically credible, presentable portfolio release.
[V2]   Advanced research/production feature, only after the baseline works.
[OPT]  Optional demonstration of familiar technologies, not a requirement.
[NO]   Explicitly avoid unless a justified use case materializes.

SOURCE AND PROVENANCE NOTE
--------------------------
The technology-alignment sections are based on the personal 2026 internship
refresher provided with this request. They use the broad TECHNOLOGIES and
ENGINEERING PRACTICES described there, not employer-specific source code,
architecture diagrams, internal identifiers, data, prompts, logs, or secrets.
Model and dataset suggestions reflect publicly documented research and
resources checked on November 23, 2026; current licenses, model interfaces,
pricing, security concerns, and data permissions must be rechecked before use.
A hosting repository's license label does not prove that all source content was
lawfully collected or cleared for model training, redistribution, or profiling.
This project must be independently designed and implemented with public or
consented data. Do not copy or expose confidential employer materials.

VERSION 3.0 REVISION SUMMARY
----------------------------
  - Keeps all original v2.0 ML, dataset, workbench and cloud engineering scope.
  - Adds a separate, evidence-grounded AGENTIC ML AUDIT LAB: agents inspect the
    authorship system, not substitute for its statistical score/decision.
  - Defines four possible specialist roles, but starts with ONE orchestrated
    agent plus deterministic tools, only expanding if measured results justify.
  - Adds structured evidence bundles, typed read-only diagnostic tools,
    bounded experiments, deterministic claim validation and full audit trails.
  - Adds a user-visible investigation timeline with per-claim citations to
    exact tool outputs, including disagreement, limitations and abstention.
  - Adds independent agent evaluation with seeded flaws, clean controls,
    adjudicated labels, cost/latency, false alarms and prompt-injection tests.
  - Maps to internship-aligned Python/FastAPI, Bedrock (optional), SQS/ECS/S3,
    OpenTelemetry/CloudWatch, CI and reproducible offline research assets.
  - Introduces a separate agentic roadmap with optional approval-gated cloud
    execution; local/synthetic default protects sensitive chat content.
  - AGENT PERFORMANCE AND MODEL PERFORMANCE are distinct; no invented metrics.

VERSION 2.0 REVISIONS RETAINED
-----------------------------
  - Promotes ML Research Workbench to a required V1 deliverable; detailed UX,
    interactive metric panels, model/feature inspector, and failure explorer.
  - Adds concrete, source-linked Reddit/Discord datasets and a documented
    rights/provenance decision gate; preserves the original PAN benchmarks.
  - Adds author-level split audits, data/pair fingerprints, rigorous calibration,
    class-prior awareness, subgroup uncertainty and low-FPR operating points.
  - Defines inspectable artifacts, exact API contracts, data dictionaries,
    tests, benchmark manifests, and visual acceptance criteria.
  - Adds a prioritized 'no vibe-coded appearance' engineering checklist:
    decisions, failure reproduction, hypothesis logs, documented tradeoffs,
    real measured metrics, useful negative results, and deterministic CI.
  - Preserves local-first design and Magnet-aligned Python/FastAPI, PyTorch,
    AWS S3/SQS/DynamoDB/ECS/CDK, OpenTelemetry/CloudWatch architecture.
  - NO benchmark numbers in this outline are TextStyle's actual results.

KEY NEW SECTIONS
----------------
  05A. Dataset acquisition and Discord/Reddit benchmarking protocol
  09A. Quantitative evaluation contract and reproducibility safeguards
  10A. ML Research Workbench - full screens and interaction specification
  10B. Inference inspector and case-level evidence contract
  20A. Research-first milestone gates and prioritized ticket expansion
  22A. Experiment/artifact schemas, lineage and quality engineering
  29A. Verified dataset links and provenance/usage caveats
  10C. Agentic ML Audit Lab - purpose, UX, roles, workflow and controls
  11A. Agent implementation architecture and permitted execution
  12B. Agent investigation API and state machine
  16A. Agent-specific observability and provider evaluation
  17A. Agent security, privacy and prompt-injection threat model
  18A. Agent audit benchmark and agent-vs-baseline comparison
  20B. Agentic delivery milestones and tickets AV-078 through AV-106
  22B. Evidence package, diagnostic tool and claim-validation contracts
  29B. Agent platform and security reference index

======================================================================
00. EXECUTIVE SUMMARY
======================================================================

00.1. Elevator pitch
  - Two sets of text messages are uploaded from potentially different accounts.
  - The service estimates the extent to which their WRITING STYLES are consistent
    with a common author, rather than checking whether they discuss similar topics.
  - It returns an evidence-supported comparison, a calibrated score only where
    validation supports that score, a confidence/quality assessment, and an
    explicit INCONCLUSIVE outcome when the input is inadequate.
  - The system can be benchmarked using known same-author and different-author
    pairs, including difficult same-topic different-author controls.
  - A reliable cloud pipeline processes uploads with clear states, repeatable
    inference, metrics, error handling, and tight retention controls.

00.2. Central research question
  "Can author-style embedding models combined with conventional stylometric
   features distinguish same-author from different-author sets of short
   conversational messages, while resisting topic, platform, and length
   confounds, and produce responsibly calibrated evidence?"

00.3. What makes this a strong engineering portfolio project
  - Demonstrates ML model selection, baselines, feature engineering, ablations,
    hard-negative sampling, leakage prevention, calibration, and model cards.
  - Demonstrates Python API design, async workers, message-based ingestion,
    idempotency, bounded concurrency, partial-failure handling, and observability.
  - Shows AWS service knowledge and infrastructure-as-code without deploying
    an unnecessarily expensive "mini enterprise" for a student demo.
  - Produces hard numbers: held-out ROC-AUC, TAR at fixed FAR, calibration,
    per-slice reliability, inference latency, cost per analysis, and throughput.
  - Exposes an interactive Research Workbench backed by immutable experiment
    artifacts, inspectable model components, case-level diagnostics and errors.
  - Separately benchmarks an agentic auditing system: grounded interpretation,
    discovery of model/dataset flaws, diagnostic tool use and false-alarm rates.
  - Connects naturally to forensic evidence analysis, but avoids pretending a
    similarity model is a definitive identity detector.

00.4. What success looks like
  - A stranger can use sample, synthetic, or properly consented chat exports to
    run a comparison and understand the result in under a few minutes.
  - A skeptical engineer can clone the repository, run tests, reproduce reported
    experiment results, inspect model/version metadata, and identify limitations.
  - A skeptical ML engineer can navigate the Research Workbench, compare model
    components and error slices, open a synthetic/redacted failure case, inspect
    the underlying features and thresholds, and trace metrics to a run manifest.
  - The application transparently abstains in cases with insufficient text,
    out-of-distribution languages, or inconclusive model evidence.
  - The author can explain why every major AWS service was selected or rejected.
  - A reviewer can open one agent investigation, replay recorded diagnostic
    tool results, inspect rejected/validated claims, and see when the auditor
    correctly found a planted flaw OR correctly found no flaw.

00.5. Critical non-goal
  - This is NOT a service that proves a real-world person's identity, tracks
    people across platforms without permission, or provides forensic certainty.
  - Do not advertise a "87% probability it is the same person" unless the
    entire probability statement, calibration set, base-rate assumptions, and
    evaluation population actually justify that interpretation.

======================================================================
01. PROJECT POSITIONING AND SCOPE
======================================================================

01.1. Initial product concept [MVP]
  - Working name: TextStyle (change later if a conflict exists).
  - Primary task: compare corpus A to corpus B for same-author consistency.
  - Preferred use: authorized evaluation on one's own text or data for which
    all relevant people have provided suitable permission.
  - Accepted files initially: UTF-8 TXT and structured JSON with speaker labels.
  - Later formats: CSV, WhatsApp export, Discord export, Telegram export.
  - User selects ONE speaker per corpus; never silently attribute both sides of
    a conversation to the same person.
  - Output: comparison score, quality flags, model version, stylometric
    summary, limitations, and an explicit decision category.

01.2. Product modes
  MODE A: "Compare two corpora" [MVP]
    - Input: all messages from author candidate A and B, each with optional
      timestamps, source platform, and conversation/speaker metadata.
    - Output: evidence that the two corpora could have shared authorship.
  MODE B: "Verify candidate against reference" [V1]
    - Input: a reference profile plus a new collection of messages.
    - Output: similarity and calibrated risk/evidence; still NOT identity proof.
  MODE C: "Research benchmark explorer" [V1]
    - Input: labeled test pairs, selected models, evaluation split.
    - Output: threshold curves, cohort breakdowns, failure cases and drift.
  MODE E: "Research Workbench" [V1, MUST BUILD]
    - Research landing dashboard, experiment comparison, model inspector,
      error slices, calibration explorer and individual-case provenance.
    - All visualizations built from real stored experiment artifacts.
    - No placeholder dashboard KPI may be published as a real result.
  MODE F: "Agentic audit and investigation" [V2, DIFFERENT SYSTEM]
    - On a selected authorized comparison or research experiment, explain
      actual observations and request bounded diagnostics via typed tools.
    - Evidence Analyst + Skeptical Auditor initially as prompts/roles within
      one orchestrated workflow; optional Research/Experiment specialists.
    - Output: traceable supported findings, challenged assumptions, tests
      performed, reproducibility IDs, limitations and next experiments.
    - Agents NEVER assign a new authorship probability or silently change
      model-calibrated scores, thresholds or the final model decision.
  MODE D: "Incremental verification" [V2]
    - Input: newly arrived messages over time.
    - Output: changing confidence as evidence accumulates, with safety limits.
    - Do not turn this into covert, continuous surveillance or access control.

01.3. Non-goals for the first version
  [NO] Named-person search across public platforms.
  [NO] Scraping private or nonconsenting people's chats.
  [NO] Claims of legal admissibility, identity certainty or deception detection.
  [NO] A real-time "find this person's alt accounts" engine.
  [NO] An LLM judge as the main classification algorithm.
  [NO] A graph database merely to demonstrate the word "graph".
  [NO] Maintaining a 24/7 GPU endpoint just to show a portfolio demo.

01.4. Intended personas
  - Engineer/recruiter evaluating technical competence.
  - ML researcher inspecting robustness and calibration.
  - Authorized data analyst comparing consented sample sets.
  - Privacy-conscious end user testing their own writing consistency.

======================================================================
02. DIRECT TECHNOLOGY ALIGNMENT WITH INTERNSHIP EXPERIENCE
======================================================================

Each mapping below refers to the user-provided refresher at the level of
technology/principle only. Internal implementation details are not transplanted.

02.1. HIGH-VALUE DIRECT MATCHES

  A. Python + FastAPI [MVP]
     Refresher connection: Python microservices, typed contracts, asynchronous
     orchestration, error handling and Pydantic-style validation.
     Project use: API, ingestion, preprocessing, scoring, report generation.
     Showcase: well-typed request/response models, API versioning, OpenAPI,
     request IDs, explicit error schemas, async I/O and unit tests.

  B. Python asyncio + bounded concurrency [MVP/V1]
     Refresher connection: bounded batches, semaphores, concurrent I/O and
     backpressure in processing pipelines.
     Project use: parallel preprocessing of independent inputs, concurrent
     independent model calls, controlled batch processing in workers.
     Showcase: queue polling stops when in-flight capacity is exhausted;
     CPU-bound feature computation is moved to appropriate worker processes,
     NOT incorrectly parallelized via asyncio alone.

  C. AWS SQS + dead-letter queue [V1]
     Refresher connection: retry classification, partial-batch outcomes,
     redelivery safety, queue visibility timeouts and DLQ observability.
     Project use: asynchronous comparison jobs; transient model errors may be
     retried, while malformed requests fail without endless retries.
     Showcase: message-specific acknowledgements, idempotency and DLQ metrics.

  D. Amazon S3 [V1]
     Refresher connection: lifecycle management and large artifact handling.
     Project use: encrypted temporary uploads; benchmark artifacts; reports.
     Showcase: short TTL/lifecycle, blocked public access, presigned uploads,
     no unneeded permanent retention of sensitive chat text.

  E. Amazon DynamoDB [V1]
     Refresher connection: state tables, TTL, lifecycle and deletion protection.
     Project use: job state, manifest, short-lived artifact pointers,
     selected model version, processing timestamps and deletion status.
     Showcase: conditional state transitions, TTL plus actual deletion cleanup,
     judicious use of a small number of indexes (not every conceivable GSI).

  F. ECS / Docker [V1]
     Refresher connection: deployment, SIGTERM handling, draining and timeout
     semantics in containerized workers.
     Project use: host API and workers on ECS Fargate if AWS deployment chosen.
     Showcase: graceful shutdown, readiness, liveness, draining, task limits,
     no claiming completion of an interrupted processing job.

  G. TypeScript AWS CDK [V1]
     Refresher connection: AWS infrastructure-as-code.
     Project use: reproducible S3/SQS/DynamoDB/ECS/CloudWatch deployment.
     Showcase: least privilege, environment parameterization, budget alerts,
     stack outputs, safe teardown and explicit deployment region.

  H. OpenTelemetry + CloudWatch [V1]
     Refresher connection: accepted/indexed/failed metrics, latency on BOTH
     successful and failed paths, failure classes, dashboards and alarms.
     Project use: accepted/completed/failed jobs, stage durations, retry count,
     DLQ depth, model load time, p95 latency where available.
     Showcase: metrics with correct units and denominators, non-sensitive
     dimensions and meaningful operational dashboards.

  I. SageMaker AI [OPT V2]
     Refresher connection: model invocation, retries, streaming payloads.
     Project use: optional managed inference endpoint or asynchronous inference.
     Caution: default to a locally loaded PyTorch model in a container. Add
     SageMaker only when an objective deployment benchmark warrants it.
     Showcase: rate limiting, retryable 429/5xx, timeout, cost analysis,
     request replay safety and correct payload handling.

  J. OpenSearch [OPT V2]
     Refresher connection: keyword/vector retrieval, search/index operations.
     Project use ONLY if multi-run comparison/research requires retrieval of
     similar benchmark cases or indexing many model-feature experiments.
     Caution: a simple two-corpus verification does NOT need vector search.
     Showcase, if adopted: explicit evaluation of whether hybrid retrieval
     improves the analysis experience and acceptable index lifecycle cost.

  K. Bedrock / provider-neutral LLM interface [OPT V2]
     Refresher connection: LLM prompting, measured cost/actionability,
     retries and avoiding unnecessary expensive judge layers.
     Project use: Agentic Audit Lab planner/interpreter over authorized,
     versioned, structured evidence; model diagnostic tools do calculations.
     Showcase: provider abstraction, strict evidence grounding, token budgets,
     hallucination/false-alarm tests, bounded retries, disabled-by-default
     network transmission of sensitive user texts, provider audit logs.
     IMPORTANT: an LLM is NOT the authorship classifier or calibrator.

  L. Azure DevOps pipelines [OPT V1]
     Refresher connection: CI, PR policy triggers and reusable pipeline templates.
     Project use: CI lint/test/benchmark/security checks, reusable templates.
     Alternative: GitHub Actions is simpler for a public GitHub portfolio.
     Important: explain consciously choosing one, instead of adding CI systems
     for appearance.

02.2. OPTIONAL BUT LESS JUSTIFIABLE MATCHES

  - SNS: optional completion notification; not required if UI polls job state.
  - Step Functions/EventBridge: only if orchestration grows genuinely complex.
  - SSM Parameter Store: feature flags, prompt/config versions, thresholds
    with explicit provenance; use only if necessary; changes to decision
    thresholds MUST remain auditable and cannot silently rewrite old reports.
  - Datadog: alternative to CloudWatch; paid monitoring is not needed for MVP.
  - C# .NET + MassTransit: a possible separate SDK or integration demo, but
    mixing a C# gateway into a Python portfolio MVP adds complexity for
    marginal value. Optionally show a .NET client of the HTTP API later.
  - Neptune / Gremlin: do not use unless adding a distinct, well-supported
    relationship-analysis question (which is outside initial scope).
  - LangGraph / OpenAI Agents SDK: appropriate ONLY for the separate Agentic
    Audit Lab, not the deterministic verification scorer. Evaluate against a
    simpler single-agent tool loop and choose based on observable benefit.

02.3. PRINCIPLES TO SHOWCASE FROM THE REFRESHER
  - Benchmark BEFORE building elaborate infrastructure.
  - Measure whether each feature/model actually improves outcomes.
  - Prefer deterministic fusion over an expensive LLM "judge" without evidence.
  - Distinguish permanent failures, transient failures and timeouts.
  - Consider partial batch success, not only all-success/all-failure.
  - Explicitly constrain in-flight work and memory.
  - Instrument both success and failure paths.
  - Time-bound external calls and degrade gracefully on optional features.
  - Use process-local cache when a distributed cache has no demonstrated need.
  - Gracefully stop work and avoid unacknowledged/duplicated side effects.
  - Build a reproducible benchmark and make negative results publishable.
  - For agents: separate untrusted message text from tool instructions;
    validate tool permissions in application code, not with prompts alone.
  - Benchmark whether an agent actually catches planted faults and avoid
    adding more agents unless they outperform a simpler deterministic audit.

02.4. INTERVIEW NARRATIVE
  "I took the distributed-processing and observability patterns I learned
   during my internship and applied them independently to a research-heavy
   ML system. I began with rigorous baselines, measured failure under
   same-topic imposters, built calibration and abstention, and deployed
   the winning model through an idempotent, instrumented job pipeline.
   I also built an agentic auditor that uses typed ML diagnostic tools,
   cites immutable evidence and is itself benchmarked for flaw-detection
   recall, false alarms, reproducibility, safety, latency and cost."

======================================================================
03. REQUIREMENTS AND SUCCESS CRITERIA
======================================================================

03.1. Functional requirements
  FR-01 [MVP]: Upload or paste two independently labeled corpora.
  FR-02 [MVP]: Identify or select the text author for each chat export.
  FR-03 [MVP]: Parse and validate text without silently mixing speakers.
  FR-04 [MVP]: Calculate text amount and data-quality diagnostics.
  FR-05 [MVP]: Compute a deliberately simple baseline similarity.
  FR-06 [MVP]: Compute at least one pretrained style-model comparison.
  FR-07 [MVP]: Produce a comparison report with useful caveats.
  FR-08 [MVP]: Offer sample/demo datasets needing no private uploads.
  FR-09 [MVP]: Permit easy deletion of session data.
  FR-10 [V1]: Train and evaluate a calibrated fusion scorer.
  FR-11 [V1]: Expose model/version and evidence provenance.
  FR-12 [V1]: Queue long-running work and show processing progress.
  FR-13 [V1]: Generate a download-safe, non-identifying JSON report.
  FR-14 [V1]: Run reproducible evaluation from CLI/CI.
  FR-15 [V1]: Label low-confidence cases "inconclusive."
  FR-16 [V2]: Evaluate cross-platform and chronological consistency.
  FR-17 [V2]: Model drift and out-of-distribution detection.
  FR-18 [V1]: Compare model outputs side by side in one inspected report.
  FR-19 [MVP]: Reveal which messages/windows were used and excluded,
               with reason counts (without publishing text).
  FR-20 [V1]: Interactive Workbench: experiment selection and comparison.
  FR-21 [V1]: Interactive ROC/PR, calibration, threshold, and risk-coverage.
  FR-22 [V1]: Inspect model component scores and stylometric features.
  FR-23 [V1]: Filter failures by error class, topic, length and model version.
  FR-24 [V1]: Link each plotted point or case to its reproducible run ID.
  FR-25 [V1]: Compare baseline-vs-fusion and full ablation results.
  FR-26 [V1]: Export privacy-safe machine-readable metric tables.
  FR-27 [V1]: Explicit 'unavailable/insufficient sample' states for slices.
  FR-28 [V1]: Dataset registry with terms/author-ID/split eligibility status.
  FR-29 [V1]: Reference comparison shows uncertainty and numerical reasons.
  FR-30 [V2]: Multiple-model sensitivity and cross-domain drift explorer.

03.1A. Agentic Audit Lab functional requirements [V2; separate product layer]
  FR-31: Launch an audit against an immutable authorized comparison/run ID.
  FR-32: Produce evidence-backed findings WITHOUT modifying model outputs.
  FR-33: Inspect actual score components, training manifests and data quality.
  FR-34: Run only allowlisted, schema-validated, bounded diagnostic tools.
  FR-35: Display full tool inputs, sanitized outputs, timestamps and outcomes.
  FR-36: Let the user inspect each claim's linked evidence and exact test.
  FR-37: Emit abstention / "unverified hypothesis" when evidence is missing.
  FR-38: Offer a deterministic, no-LLM audit baseline for comparison.
  FR-39: Detect unsupported numeric claims with a validator before publishing.
  FR-40: Require explicit approval for costly or state-changing experiments.
  FR-41: Preserve prompts/model/provider/tool revisions in audit manifests.
  FR-42: Default to metadata + derived features; raw text access is opt-in,
         permission-gated, minimized and not necessary for core auditing.
  FR-43: User can cancel an investigation and delete private audit artifacts.
  FR-44: Support reproducible agent-benchmark cases with planted flaws/controls.
  FR-45: Expose failed, incomplete and disputed agent findings, not just wins.
  FR-46: Allow offline replay of deterministic diagnostic tools without an LLM.
  FR-47: Never accept an LLM-written "same author" probability as evidence.
  FR-48: Bound total steps, provider tokens, wall time, experiments and dollars.
  FR-49: Keep model evaluation and agent audit statistics in separate reports.
  FR-50: Audit execution must not access sealed labels, test truth or holdout
         data unless a specific, non-contaminating evaluation authorizes it.

03.2. Nonfunctional requirements
  NFR-01: Protect uploads and avoid unnecessary data retention.
  NFR-02: Deterministic preprocessing for the same inputs and version.
  NFR-03: Idempotent job handling even after duplicate delivery.
  NFR-04: Clear latency, memory and file-size limits.
  NFR-05: Strong source separation: training data never contaminates test.
  NFR-06: No raw text in logs, metrics, exception traces or dashboards.
  NFR-07: Graceful failures and bounded retries.
  NFR-08: Deployable locally with Docker before requiring AWS access.
  NFR-09: Accessibility: keyboard navigation and understandable error states.
  NFR-10: Budget caps, with idle cloud resources torn down.
  NFR-11: Every visible metric is generated from immutable run artifacts.
  NFR-12: No test-set-derived model selection or threshold tuning.
  NFR-13: Workbench never reveals protected raw corpora or stable identities.
  NFR-14: Figure generation and metric implementations are tested separately.
  NFR-15: Every inference view identifies model revision and input eligibility.
  NFR-16: Slices with too few distinct authors suppress unstable claims.
  NFR-17: Dataset ingestion requires a documented use-rights decision.

03.3. Release gates (thresholds are targets, not fabricated achievements)
  - Baseline end-to-end upload-to-result works locally.
  - A test suite proves parsing, speaker isolation, normalization and cleanup.
  - An author-disjoint benchmark reproduces from a fixed seed and manifest.
  - At least three comparator strategies evaluated on identical held-out pairs.
  - Report includes same-topic different-author and cross-topic same-author
    breakdowns, not just an impressive aggregate ROC-AUC.
  - Probability language enabled only if calibration is validated.
  - No raw message content appears in structured logs or traces.
  - Worker duplication/retry/deletion failure injection tests pass.
  - Public demo uses authorized or synthetic datasets only.
  - Workbench has real experiments and at least one intentionally analyzed
    model failure; no static decorative graphs masquerade as evaluation.
  - Each chart is directly traceable to stored prediction/label artifacts.
  - A verifier can recalculate every metric and detect split contamination.
  - Source licenses/permissions and preprocessing choices are documented.
  - Public dashboard displays sample sizes, uncertainty and base rates.

======================================================================
04. RESEARCH FOUNDATIONS AND MODEL LANDSCAPE
======================================================================

04.1. Core terminology
  - Authorship verification (AV): Is text/corpus A consistent with having the
    same writer as text/corpus B?
  - Authorship attribution: Which author among a known candidate set wrote it?
    Different task; do NOT frame this project as attribution.
  - Stylometry: measurable regularities in an author's written language.
  - Style representation/embedding: vector intended to capture authorial style.
  - Topic confounding: shortcut where topic-specific vocabulary inflates score.
  - Positive pair: two separate text samples known to share an author.
  - Negative pair: two samples from different known authors.
  - Hard negative: different-author samples that look deceptively similar in
    topic, community, platform, length or superficial style.
  - Open set: test authors not seen in training.
  - Calibration: mapping model evidence to interpretable empirical frequencies
    under a clearly specified population and sampling process.
  - Abstention: declining to classify where reliable evidence is insufficient.

04.2. Candidate model families

  MODEL 0: Character n-gram TF-IDF [MVP]
    - Fit TF-IDF on training corpora only, with a fixed character n-gram range.
    - Compare transformed corpora using cosine similarity.
    - Test both char and char_wb tokenization, n-gram 2-5 or a tuned subset.
    - Useful for spelling, punctuation, slang and typographic conventions.
    - Weakness: language, shared vocabulary and topic confounds.

  MODEL 1: Handcrafted stylometric profile [MVP]
    - Numeric profile per corpus: message-length distribution, case usage,
      punctuation, function words, emojis, contraction patterns, etc.
    - Compare standardized profiles with distances or trained classifiers.
    - Strength: interpretable and cheap.
    - Weakness: language/platform-dependent; many features are easily spoofed.

  MODEL 2: LUAR author-style embeddings [MVP]
    - Public checkpoint: rrivera1849/LUAR-MUD.
    - Extract window-level or episode-level style representations.
    - Compare using cosine or a learned contrastive similarity head.
    - Read model card; test exact tokenizer, input conventions and pooling.
    - Audit and pin any custom remote-model code before running it.

  MODEL 3: STAR style embeddings [V1]
    - Public checkpoint: AIDA-UPM/star.
    - Independently compare to LUAR on identical corpus partitions.
    - Model-specific tokenizer, pooling and input handling MUST be verified;
      do not assume generic sentence-transformer conventions.

  MODEL 4: Feature fusion [V1]
    - Combine style embeddings with selected stylometric and char n-gram
      similarities in a calibrated logistic regression or gradient boosting.
    - Start with logistic regression to reduce overfitting and aid auditability.
    - Do an ablation: embeddings only / stylometry only / character only /
      hybrid. Keep hybrid only if it genuinely improves hard-negative metrics.

  MODEL 5: Topic-robust training [V2]
    - Contrastive loss (e.g. supervised contrastive/triplet) using appropriate
      author IDs and hard, same-topic negatives.
    - Evaluate against the frozen baseline on author-disjoint held-out users.
    - Prevent hard-negative mining from indirectly using test-set labels.

  MODEL 6: LLM-based comparison [OPT V2]
    - Use strictly as a separately scored research comparator or an explanation
      formatter fed structured facts. Never treat persuasive language as proof.
    - Measure cost, latency, privacy exposure, refusal/abstention, hallucination
      and incremental value over deterministic scoring.

04.3. Literature to reproduce or learn from
  - LUAR: Learning Universal Authorship Representations.
  - STAR: Style Transformer for Authorship Representations.
  - PAN 2020/2021 authorship verification benchmarks.
  - 2026 "Beyond the Login" hardness-stratified profile/query benchmark.
  - STEB (Style Text Embedding Benchmark) for implementation ideas.
  - Do not claim any external paper's benchmark number as your own result.

04.4. Research hypothesis hierarchy
  H1: Style embeddings outperform simple character features on random pairs.
  H2: All approaches degrade under same-topic, different-author comparisons.
  H3: Combining stylometry with embeddings improves some hard-negative slices.
  H4: More independent conversational context improves discriminability.
  H5: Score calibration differs across dataset source, platform and length.
  H6: A principled abstention policy reduces high-confidence errors.
  H7: Domain transfer from fanfiction to informal chats is substantial.
  These are HYPOTHESES, not assumed results. Publish counterevidence.

======================================================================
05. DATASETS, RIGHTS AND ETHICAL DATA MANAGEMENT
======================================================================

05.1. Public benchmark candidates
  - PAN 2020 authorship verification: official Zenodo releases and shared-task
    documentation. Good for structured verification baselines and topic checks.
    Caveat: primarily fanfiction, NOT conversational chat; original experimental
    setup can contain authors known across train/test, so build independent
    author-disjoint splits if author metadata allows.
  - STEB and related public benchmarks: use for independent model evaluation.
    Verify underlying corpus license and benchmark task scope separately.
  - 2026 hardness-stratified benchmark: inspect published data protocol and
    scripts, license, identity assumptions and split logic before adaptation.
  - Optional consented conversational corpus collected specifically for this
    project. Collect only necessary messages with revocable informed consent.

05.2. IMPORTANT: no unauthorized chat-log acquisition
  - Do not scrape private communities or bypass access controls.
  - Do not ask friends to provide someone else's private conversation without
    appropriate permission from relevant participants.
  - Avoid broad claims that an online dataset's public availability authorizes
    every downstream use; inspect terms, ethics and licensing.
  - For demos, prefer fabricated samples, clearly labeled synthetic examples,
    or participant-provided text with explicit rights to use and display.
  - Minors' chat logs should not be collected for this portfolio.

05.3. Desired dataset schema
  dataset_id, source, license, collection_method, consent_status,
  author_pseudonym, conversation_id, message_id, timestamp_utc,
  platform, language, topic_label_if_available, message_text, split,
  text_length, preprocessing_version.
  - Keep identity linkage out of public datasets/reports.
  - Encrypt and restrict author mapping if consented data require it.
  - Hash-based IDs are pseudonyms, NOT true anonymization of text.

05.4. Split rules (CRITICAL)
  - Primary evaluation: disjoint AUTHOR identities across train, validation
    and final test sets. Group split before constructing text pairs.
  - Keep all conversations/chunks from one author in one split.
  - Avoid duplication or near-duplicate leakage across partitions.
  - Keep one immutable final test set; do NOT use it for repeated selection.
  - For cross-platform tests, separately report authors and platform groups.
  - For longitudinal tests, enroll on earlier messages, query on later ones.
  - Document when dataset licensing prevents public redistribution.

05.5. Pair generation
  POSITIVE:
    - Two nonoverlapping groups of messages by the SAME author.
    - Prefer different conversations and/or disjoint time ranges.
    - Include same-topic and different-topic positives.
  RANDOM NEGATIVE:
    - Two different authors drawn independently, respecting split assignment.
  SEMI-HARD NEGATIVE:
    - Different authors from similar platforms, text lengths, community/topic.
  HARD NEGATIVE:
    - Different authors with especially similar style/topic under a baseline.
    - Mine from training data, not from the sealed final test set.
  LABELS:
    - same_author = 1; different_author = 0; cannot_establish = excluded or
      separately labeled, never silently treated as negative.

05.6. Avoid pair-count illusion
  - 100,000 pairs generated from 100 authors do NOT provide 100,000 independent
    author-level observations.
  - Report distinct authors, conversations, topics, and sources, not only pairs.
  - Use author-level grouped bootstrap or clustered inference for uncertainty.
  - Avoid optimizing on pairs that reuse the same source chunk excessively.

05.7. Data documentation
  - One dataset card per corpus: provenance, license, language, platforms,
    number of authors/conversations/messages, missingness, removal policy.
  - Describe preprocessing/normalization that may change stylistic signals.
  - Keep raw-data manifests and generated experiment outputs separately.
  - Store content hashes where useful; do not upload raw private content to CI.


======================================================================
05A. DATASET ACQUISITION AND CONVERSATIONAL BENCHMARKS (NEW IN V2)
======================================================================

05A.1. Selection principles
  (1) Author IDs: Can real authors be grouped and split independently?
  (2) Text modality: Are examples actual informal messages or long essays?
  (3) Raw messages: Can we construct new non-overlapping sets and time splits?
  (4) Metadata: Is there topic, conversation, channel or time information?
  (5) Rights: Does provenance permit this specific training/evaluation use?
  (6) Practicality: Can a subset run locally without multi-terabyte storage?
  (7) Privacy: Is showing excerpts in a public demo inappropriate?
  (8) Leakage: Could the same underlying source occur in multiple releases?
  Score and document all eight factors BEFORE downloading full corpora.

05A.2. Priority A: 2026 emoji/stylometry Reddit replication package
  Source: https://zenodo.org/records/21804019
  Previous v2 record: https://zenodo.org/records/21157045
  Claimed in v2 record: 1,023,826 comments, 4,697 authors, 44 subreddits.
  Includes replication code, 20 emoji features, 27 classic features,
  combined models, calibration and strict author-disjoint re-evaluation.
  Research benefit:
    - Model-independent, highly interpretable baseline and reproducibility.
    - Direct comparison of topic robustness and emoji/stylometry signals.
    - Contains explicit interest in likelihood ratio calibration.
  Caveats:
    - Inspect newest package and third-party corpus data permissions.
    - Report whether raw archive or scripts can be used lawfully in this work.
    - Paper authors' claimed results are NOT TextStyle's results.
    - This corpus is Reddit, not Discord; do not infer chat performance.
  Proposed use [MVP/V1]: audit and independently reproduce a SMALL experiment;
    adapt feature definitions only if license allows and cite the originals.

05A.3. Priority A: AnnaWegmann/StyleEmbeddingData
  Source: https://huggingface.co/datasets/AnnaWegmann/StyleEmbeddingData
  About 300,000 labeled rows across the published split; paired/contrastive
  examples carry author labels, conversation IDs and subreddit metadata.
  Research benefit:
    - Provides conversational Reddit text and author/context information.
    - Good for topic-controlled comparisons and encoder comparison.
    - Can quantify how using source identity as shortcut changes results.
  Caveats:
    - Rows may reuse individual messages/authors; inspect duplicates.
    - Published train/dev/test allocation is not proof of strict author
      disjointness under YOUR desired evaluation protocol.
    - Check model training provenance; LUAR/STAR or derivatives may have seen
      overlapping samples or authors. Label external test accordingly.
    - Identify original licensing and source-content use constraints.
  Proposed use [MVP/V1]: build a small fully auditable author-disjoint subset.

05A.4. Priority B: Cornell ConvoKit subreddit corpora
  Source: https://convokit.cornell.edu/documentation/subreddit.html
  Provides speaker, reply tree, conversation IDs, timestamps and subreddit.
  Research benefit:
    - Can construct own author-disjoint splits BEFORE pair sampling.
    - Longitudinal testing, topic-matched negatives and channel-like context.
    - Choose small subreddit corpora; no need to download 900K+ subreddits.
  Caveats:
    - Metadata completeness and some duplicate/retrieval irregularities are
      acknowledged in the dataset documentation; run integrity audits.
    - Old Reddit material; not equivalent to contemporary private chat.
    - Re-evaluate rights, author privacy and distribution of source text.
  Proposed use [V1]: independent controlled benchmark dataset if permitted.

05A.5. Priority B / RESTRICTED: Discord authorship triplets
  Source: https://huggingface.co/datasets/trentmkelly/authorship-attribution-data
  Dataset page reports 1,000,000 rows (~1.54 GB). Each row includes:
    base_messages: 10 Discord messages from an author
    same_author_messages: 10 other messages from that same author
    different_author_messages: 10 messages from another author
  Research benefit: directly matches contrastive triplet training structure;
    short informal messages much closer to this project's intended input.
  CRITICAL CAVEAT:
    - Public release lists triplet text, not stable author IDs in those fields.
    - A million triplets are not a million independent authors.
    - Cannot certify author-disjoint splits from these triplets alone.
    - Unknown overlap with other data/checkpoints and third-party rights.
    - Repository label CC-BY-4.0 is not necessarily permission to train on
      all original Discord-derived message content.
  Proposed use: rights-reviewed research exploration/training ONLY; do NOT
    use as sole final headline accuracy benchmark or assert author-disjointness.

05A.6. Priority B / RESTRICTED: Discord/Reddit/blog binary pairs
  Source: https://huggingface.co/datasets/trentmkelly/authorship-attribution-binary
  Card reports 291,648 Discord + 190,308 Reddit + 121,350 blog pairs.
  Source-defined train/test is 95%/5%; verify original author separation.
  Benefit: convenient ready-made binary benchmark and domain-shift probes.
  Caveat: card itself flags unknown Blog Authorship Corpus license;
    duplicate-author cross-split leakage and permission remain open questions.
  Proposed use: exploratory benchmark after rights and leakage audit; not
    independent final forensic claim without more provenance.

05A.7. Not an MVP recommendation: Discord Unveiled
  Source: https://huggingface.co/datasets/fvdfs41/Discord-Unveiled
  Paper reports about 2.05 billion messages across ~4.74 million users,
  3,167 public servers (2015-2024); extremely large and potentially sensitive.
  Status: NOT a default data source. Hugging Face warns it contains sensitive
  content. Large scale is NOT evidence of suitability or permission.
  Only consider if independent legal/ethical rights review and narrowly
  sampled, justified experiments permit it. Do not mirror whole dataset.

05A.8. Historical personal Discord JSON exports
  Potential value: server IDs, channels, pseudonymous author IDs, timestamps,
  reply metadata, message boundaries and long-term activity can make a very
  strong controlled study, often more naturally than prebuilt triplets.
  However, possession of an export is NOT permission to train on other people's
  chat, disclose it, or profile them. Discord's Developer Policy explicitly
  restricts training ML on message content obtained via APIs without express
  Discord permission; collection method and applicable terms must be checked.
  Steps BEFORE ingestion:
    - Determine exactly how and when the export was collected.
    - Verify applicable platform terms and data rights; obtain needed approval.
    - Obtain informed authorization from relevant people; exclude minors.
    - Use no deceptive collection or unsolicited nonconsensual profiling.
    - Hash/pseudonymize speaker IDs; keep private mapping separately.
    - Remove quote blocks, bot posts, forwarded/copied content and spam.
    - Track author count, channel count, message/token distributions by user.
    - Isolate developers/reviewers from identifiable raw text by default.
  Use modes:
    SAFE DEMO: fully synthetic example server generated by project fixtures.
    PRIVATE EVAL: only independently authorized/rights-cleared conversations.
    PUBLIC PAPER: aggregate metrics and synthetic/error-category summaries.
  Under no circumstances put raw personal/server messages in GitHub or CI.

05A.9. Dataset-rights decision table (store in dataset registry)
  REQUIRED FIELDS:
    dataset_id; upstream_url; upstream_version; upstream_publication_date;
    author_id_available; author_id_granularity; metadata_available;
    row_count; unique_authors_estimate; text_unit; source_platform;
    upstream_license_label; underlying_content_rights_status;
    data_collection_policy; training_allowed; evaluation_allowed;
    display_allowed; redistribution_allowed; review_owner; review_date;
    evidence_urls; known_overlap; redaction_plan; deletion_procedure;
    final_decision=[approved | limited | reject | unresolved].
  A source is NEVER "approved" because the Hugging Face page says CC-BY.
  If status is unresolved, do not use it for training or public demos.

05A.10. Dataset adapter contract
  Adapter interface returns streaming canonical Message records plus metadata:
    inspect_source() -> DatasetAudit
    iter_messages(split=None) -> Iterator[Message]
    enumerate_authors() -> Iterable[AuthorSummary]
    build_corpora(config, seed) -> CorporaIndex
    emit_manifest() -> DatasetManifest
  Implement separate adapters for:
    - reddit_replication (permission verified)
    - style_embedding_data (permission verified)
    - convokit_subreddit (permission verified)
    - discord_json_authorized (local-only)
    - triplet_discord_exploratory (no asserted author-disjoint results)
    - synthetic_fixture (CI-safe, no rights constraints)
  Never intermingle datasets in a way that loses provenance.

05A.11. Minimum integrity checks BEFORE model evaluation
  - Count unique author IDs and clarify identity semantics (account vs person).
  - Detect exact/near duplicate messages and cross-split overlaps.
  - Assert every author appears in exactly one primary split.
  - Assert no reference/query text window shares message IDs.
  - Record language, emoji distribution, message length and bot exclusions.
  - Identify bursty one-off authors whose sample sizes are insufficient.
  - Track conversations, channels and time spans for all pairs.
  - Version pair sampler and record seed and chosen pair IDs.
  - Audit potential duplicate authors across corpora only as permitted;
    do not try to reidentify people, and document unknown overlap risk.

05A.12. Practical sampling plan: scale vs validity
  Smoke: 100-500 approved authors (only if available), modest message cap;
    parse/feature unit tests and first small-baseline results.
  Development: target hundreds or thousands of authors, author-balanced
    sampling, with length- and topic-controlled pairs where metadata allows.
  Final: external independently sourced corpus with enough authors and
    negatives to meaningfully estimate low false-positive rates.
  IMPORTANT: sample size requirements are design targets, not guaranteed.
    A 1% FPR cannot be claimed precisely from a few dozen independent
    negatives. Report confidence intervals or 'insufficient evidence'.
  Evaluation should work on a laptop/CPU first; stream data instead of loading
    million-row text into RAM unnecessarily. Cache embeddings by content hash
    ONLY when dataset retention terms permit persistent derived artifacts.

======================================================================
06. INGESTION AND CHAT FORMAT NORMALIZATION
======================================================================

06.1. File support priority
  [MVP] .txt with one message per line, explicit corpus-level selected author.
  [MVP] .json: array of {speaker, content, timestamp?, conversation_id?}.
  [V1]  .csv with user-mapped columns.
  [V1]  WhatsApp .txt (formats vary by locale; require preview/confirmation).
  [V1]  Discord export JSON with permission.
  [V2]  Additional formats as separately tested parser plugins.

06.2. Safe parsing workflow
  1. Receive upload in bounded/chunked fashion.
  2. Validate allowed MIME/extensions AND actual content/encoding.
  3. Reject compressed bombs, pathological files and unsupported encodings.
  4. Parse to a common Message object.
  5. Display speaker list and sample preview on the user's device/UI.
  6. Require explicit selection of which speaker is under comparison.
  7. Exclude other participants' messages from the style corpus.
  8. Exclude system messages, reactions without text and attachment boilerplate.
  9. Save a preprocessing manifest and warnings.
 10. Process only after authorization/consent acknowledgment.

06.3. Canonical Message fields
  message_id (local ID); author_slot (A/B); speaker_id (pseudonymous);
  conversation_id; source_platform; timestamp_utc (optional);
  content_original (ephemeral); content_normalized;
  language; valid_for_style; exclusion_reason.

06.4. Normalization strategy: two parallel views
  VIEW 1: STYLE-PRESERVING
    - Preserve case, punctuation, emoji, deliberate spelling, abbreviations.
    - Normalize encoding and line endings only.
    - Strip export-specific headers not authored by the participant.
  VIEW 2: SENSITIVE-TOKEN MASKED
    - Replace emails, phone numbers, URLs, known usernames/handles, IDs,
      addresses and obvious personal names with typed placeholders where safe.
    - Measure whether masking reduces topic/identity leakage.
    - Preserve punctuation counts separately if masking affects them.
  Compare both views during evaluation. Do NOT assume one is inherently best.

06.5. Text-eligibility rules
  - Message nonempty after excluding whitespace/media placeholders.
  - Language supported by deployed model; flag mixed-language uncertainty.
  - Handle repeated copy-paste, forwarded messages and quotations.
  - Detect excessive bots/templated content; exclude or flag.
  - Track number of eligible messages, total tokens, unique words, total
    active conversations, time span where known, and fraction excluded.
  - Set provisional minimums based on experiments, NOT invented accuracy.
  - If below quality threshold: return "insufficient evidence" with guidance.

06.6. Segmentation / text windows
  - Construct nonoverlapping windows of approximately K tokens, keeping
    messages intact where feasible (K is a tuned experiment parameter).
  - Track message count per window and platform/conversation/time metadata.
  - Cap long messages for memory safety with a documented policy.
  - For short chats, aggregate multiple messages per encoding window.
  - Prevent overlapping sliding windows from causing evaluation leakage.
  - Compare mean pooling, robust median pooling, and per-window score
    distributions; treat windows from one author as correlated observations.

06.7. Quality warnings
  - "Very few messages": uncertain style estimate.
  - "Most messages contain quotes": authored content uncertain.
  - "Different platforms": potential domain shift.
  - "Most content is one-word replies": weak stylometric evidence.
  - "Multiple languages": model may be out of distribution.
  - "Unusually repetitive or auto-generated text": reliability unclear.

======================================================================
07. STYLOMETRIC FEATURE ENGINEERING
======================================================================

07.1. Message-length and rhythm features
  - Median/mean/quantiles of characters per message.
  - Median/mean/quantiles of tokens per message.
  - Sentence count per message, fragment frequency.
  - Unique-token fraction and word-length distribution.
  - Rate of one-word messages and multi-message bursts (if timestamps exist).
  - Optional response-time distributions ONLY if both corpora contain reliable
    timestamps and comparable collection protocols; avoid time-of-day identity
    leakage where it dominates linguistic style.

07.2. Orthographic features
  - Uppercase ratio, lowercase-only messages, ALL CAPS frequency.
  - Repeated letters (e.g. "soooo"), repeated punctuation.
  - Spelling variants and omitted apostrophes.
  - Common contractions, abbreviation rates and informal spellings.
  - Terminal punctuation: period/question/exclamation/none.
  - Comma, ellipsis, dash, semicolon, parentheses and quote frequency.
  - Emoji/emoticon frequency and category distribution.

07.3. Linguistic function-word features
  - Pronouns, articles, prepositions, conjunctions, auxiliaries, negation.
  - Function-word frequency normalized by token count.
  - Character and POS n-grams where tagging is reliable.
  - Syntactic parse-depth/complexity optional, likely noisy in chat text.
  - Use language-aware feature sets; do not assume English features generalize.

07.4. Topic-control features
  - Named-entity and rare-content-word density.
  - Topic/semantic embedding similarity to detect likely confounding.
  - Evaluate whether topic masking changes model performance.
  - Topic features belong in diagnostics and hard-negative selection, not
    automatically in the final authorship feature vector.

07.5. Implementation requirements
  - Put features in a versioned registry with name, definition, units and tests.
  - Use robust aggregation (median, quantiles) for heavy-tailed features.
  - Fit scalers on training data only; freeze before evaluation.
  - Guard divide-by-zero and missing-data pathways.
  - Include coverage/missingness indicators; avoid quietly filling with zero.
  - Use bootstrap over messages to inspect feature stability.

07.6. Explainability policy
  - Show aggregated evidence: "frequent lowercase messages," "similar
    punctuation patterns," "similar distribution of short replies."
  - Do not claim a particular slang term proves identity.
  - Explain which features contributed to a specific model score only if
    the explanation method is technically faithful.
  - If presenting SHAP or feature coefficients, label them as model behavior,
    not causal facts about an author's real identity.

======================================================================
08. MODEL SCORING, FUSION, UNCERTAINTY
======================================================================

08.1. Baseline A: TF-IDF cosine
  - Fit vectorizer on training collection.
  - Transform both corpora; compute cosine similarity.
  - Preserve exact vectorizer version and vocabulary hash.
  - Evaluate raw score as a ranking signal, not calibrated probability.

08.2. Baseline B: stylometric distance
  - Produce normalized feature vector f_A, f_B.
  - Compare absolute difference, Manhattan or Mahalanobis distance (with
    regularization and enough data), or feed pairwise differences to classifier.
  - Inspect stability and missingness feature by feature.

08.3. Style-embedding scoring
  - Encode several independent windows per corpus.
  - Aggregate embeddings with predeclared pooling policy.
  - Compute cosine(s) and optionally window-to-window comparison statistics.
  - Inspect whether one unusually long topic-specific window dominates.
  - Avoid arbitrary min-max rescaling as "probabilities."

08.4. Fusion architecture [V1]
  Input features per A/B pair:
    style_cosine_luar
    style_cosine_star (if enabled)
    char_ngram_cosine
    stylometric_distance
    length_A / length_B / min_length
    language_mismatch flag
    platform_mismatch flag
    independent_window_count and data_quality_index
  Model:
    - Regularized logistic regression first.
    - Gradient boosted trees as ablation (only if sufficient observations).
    - Missing-score-aware path when one encoder is unavailable.
  Guardrail:
    - Treat quality/platform features carefully: they may help abstention but
      should not simply let model infer author identity from metadata leakage.

08.5. Score calibration
  - Fit Platt/logistic or isotonic mapping on a held-out calibration split.
  - Plot reliability diagrams and compute Brier score / ECE.
  - Verify reliability separately by topic difficulty, text length and domain.
  - A score trained on balanced positive/negative pairs is not a universal
    "probability two random real-world accounts share an author."
  - If prevalence/base rates are unknown, label output "calibrated score under
    benchmark assumptions" rather than real-world probability.
  - Prefer evidence categories and report operating points for forensic demos.

08.6. Decision policy
  - POSITIVE SUPPORT: score exceeds validated high-confidence threshold AND
    required quality/slice gates pass.
  - NEGATIVE SUPPORT: score below validated negative threshold AND quality
    gates pass (still not a categorical proof of different writers).
  - INCONCLUSIVE: in between, insufficient text, unsupported language,
    mismatch domain, missing model, or calibration drift.
  - Choose thresholds from validation goals (e.g. FAR ceiling) before final test.
  - Never choose thresholds by peeking at the final test outcomes.

08.7. Uncertainty and explanation
  - Bootstrap resample independently collected conversations or message blocks
    to inspect how stable similarity is; report method and limitations.
  - Do not assume bootstrap confidence interval = probability same author.
  - Present model disagreement as an uncertainty flag.
  - Show sample length and domain warnings beside score.
  - Avoid scary, definitive "MATCH" badges if evidence is merely suggestive.

======================================================================
09. EXPERIMENTAL DESIGN AND EVALUATION
======================================================================

09.1. Evaluation layers
  LAYER 1: internal development set for quick smoke benchmarks.
  LAYER 2: fixed author-disjoint validation for architecture/thresholds.
  LAYER 3: sealed author-disjoint test for one-time final claims.
  LAYER 4: genuinely external dataset/domain test.
  LAYER 5: adversarial/edge-case stress tests.

09.2. Required comparison matrix
  A. Same author / same topic.
  B. Same author / different topic.
  C. Different authors / different topic (easy random negative).
  D. Different authors / same topic (important hard negative).
  E. Same author / same platform.
  F. Same author / different platform.
  G. Same author / separated in time.
  H. Different authors / similar length and informal register.
  I. Short vs medium vs long available text, defined by token buckets.
  J. One author who changes register between friends/professional messages.

09.3. Primary metrics
  - ROC-AUC, with uncertainty intervals.
  - PR-AUC and class base-rate reporting.
  - TAR/TPR at FAR/FPR = 1% and another predeclared meaningful point.
  - Equal Error Rate as supplemental metric.
  - False-match and false-nonmatch rates at frozen thresholds.
  - Coverage / abstention rate and error among non-abstained cases.
  - Model latency p50/p95 and peak working memory by input length.
  - Cost per thousand comparisons if infrastructure is deployed.

09.4. Calibration metrics
  - Reliability diagram with sample sizes by bin.
  - Brier score, log loss, ECE or adaptive ECE.
  - Calibration separately for easy vs hard negatives and major domains.
  - Estimate confidence intervals at author-group level when feasible.

09.5. Ablation plan
  E0: character n-grams only.
  E1: stylometric features only.
  E2: LUAR only.
  E3: STAR only.
  E4: LUAR + stylometry.
  E5: LUAR + stylometry + char n-grams.
  E6: E5 plus STAR, if E3/E4 justify cost.
  E7: topics masked vs unmasked.
  E8: hard-negative training vs random negatives only.
  E9: pooled corpus embedding vs window distributions.
  E10: fixed thresholds vs calibrated abstention.
  Optimize for the hardest relevant slice, not aggregate score alone.

09.6. Sample-size experiment
  - For each author with adequate data, subsample fixed 10, 25, 50, 100,
    200 message sets or comparable token-count buckets.
  - Repeat with multiple independently seeded draws.
  - Keep A/B source partitions disjoint.
  - Plot performance AND inconclusive fraction vs sample size.
  - Do not promise a minimum message count before deriving it empirically.

09.7. Error analysis
  - Cluster high-confidence false positives and false negatives.
  - Examine whether errors correlate with topic, length, platform, language,
    platform-specific tokens, copied text, quotation or heavily shared slang.
  - Publish privacy-preserving abstracted failure descriptions instead of
    leaking private source messages.
  - Investigate whether model uses named entities instead of style.
  - Test robustness to carefully constructed paraphrase and register changes,
    noting that this is not an evasion-detection product.

09.8. Statistical discipline
  - Seed Python, NumPy and PyTorch where practicable; document nondeterminism.
  - Freeze dependencies, code commit, model weights and dataset manifests.
  - Report author counts and cluster-aware confidence intervals.
  - Predeclare primary metric and comparison before final test.
  - Include negative findings, uncertainty and failed approaches.
  - Avoid claims of "forensic-grade accuracy" based on random pair splits.

09.9. Reproduction artifact
  - experiments/configs/*.yaml: dataset/model/split/config manifest.
  - experiments/results/*.json: aggregate metrics with run_id and git SHA.
  - scripts/reproduce_baselines.py and scripts/generate_report.py.
  - Evaluation report with plots, confusion matrices and dataset caveats.
  - Optional W&B/MLflow tracking; local JSON + CSV is sufficient initially.


======================================================================
09A. QUANTITATIVE EVALUATION CONTRACT (NEW IN V2)
======================================================================

09A.1. Claim hierarchy: what can honestly be said
  RAW SIMILARITY: cosine or distance between encodings; NO probability claim.
  CLASSIFIER SCORE: model ranking signal; scale depends on fitting method.
  CALIBRATED PROBABILITY: empirical estimate for a specified evaluation prior
    and population, conditional on calibration checks. NOT universal identity.
  LIKELIHOOD RATIO (advanced): score-calibrated ratio comparing specific
    same-writer vs different-writer hypotheses, with calibrated uncertainty;
    NOT individual posterior probability and never 'forensic certified'.
  DECISION: thresholds and abstention selected using VALIDATION ONLY.
  Always display exactly which level is being reported.

09A.2. Required metric semantics, denominators and availability
  Let TP, TN, FP, FN count valid labeled pairs at an explicitly frozen gate.
    TPR/recall = TP / (TP+FN) if positives exist.
    FPR = FP / (FP+TN) if negatives exist.
    Precision = TP / (TP+FP) if predicted positives exist.
    FNR = FN / (TP+FN) if positives exist.
    TNR = TN / (TN+FP) if negatives exist.
    Pair-level ROC-AUC = ranking performance for the tested pair population.
    PR-AUC depends on positive-pair prevalence: always show test base rate.
  In abstaining systems distinguish:
    COVERAGE = classified / total eligible comparisons.
    ABSTENTION = inconclusive / total eligible comparisons.
    CONDITIONAL ERROR = errors / classified ground-truth comparisons.
    OVERALL SAFE-RATE or selective risk can be separately reported.
  Mark a metric N/A if denominator zero, too small, or assumptions invalid.
  Show CI method and unit: author-grouped bootstrap, not naive pair i.i.d.

09A.3. Predeclared primary objective (recommendation)
  Primary research endpoint: TPR at <=1% FPR on SAME-TOPIC, DIFFERENT-AUTHOR
    challenge pairs, using a threshold calibrated on held-out validation.
  With insufficient independent negative authors for a reliable 1% FPR
    estimate, prefer an alternative (e.g. FPR <=5%) with CIs and label the
    1% metric exploratory/unavailable. Do not tune thresholds on final test.
  Secondary: ROC-AUC, PR-AUC, Brier, ECE, calibration slices, coverage/risk,
    p50/p95 latency, peak RAM, model artifact size, dollars/1000 comparisons.
  Decision rule: if fusion fails to improve the predeclared objective over
    simpler baseline (within uncertainty), keep the simpler model.

09A.4. Split and independence audit
  STAGE 1: partition authors into train, validation, sealed test.
  STAGE 2: optionally reserve separate data source for external evaluation.
  STAGE 3: construct nonoverlapping message windows WITHIN each partition.
  STAGE 4: sample positive/negative pairs within the same split.
  STAGE 5: freeze IDs, hashes, sampling config and negative difficulty labels.
  STAGE 6: fit all vectorizers/scalers/fusion/calibrators on their allowed data;
           prevent leakage from author, message and conversation provenance.
  STAGE 7: compute final test metrics once after model promotion decision.
  Red team check: no author, exact/near-duplicate text, conversation or
    restricted feature vocabulary fitted from final test data leaks backward.
  Document exceptions for unavoidable source overlap, or reject test source.

09A.5. Hard-negative hierarchy
  EASY: random different-author pairs from unrelated topics/platforms.
  TOPIC MATCHED: different authors same subreddit/channel/conversation theme.
  REGISTER MATCHED: same broad formality, style and length distributions.
  COMMUNITY MATCHED: different authors from one social group, shared slang.
  MODEL MINED: different authors close under TRAIN-ONLY baseline embeddings.
  TEMPORAL: different authors in same chronological event/discussion.
  For evaluation, create FIXED challenge subsets using labels/metadata known
    before model choice; avoid selectively choosing final test pairs after
    seeing model outputs. "Hard negative" must be operationally defined.

09A.6. Confounding and perturbation experiments
  - Topic-masked versus original; document whether masking erases style.
  - Named entities, URLs, @mentions and hashtags masked individually.
  - Emoji kept versus removed; avoid unintentionally altering punctuation.
  - Message order intact versus shuffled when model claims order sensitivity.
  - Copy/quote-filtered versus unfiltered (measure source contamination).
  - Length matched by tokens and by message count separately.
  - Cross-subreddit/channel/train-on-Reddit-test-on-chat when authorized.
  - Time-separated same author to quantify natural language/style drift.
  - Short/medium/long and multilingual or code-switching subgroups.
  Pre-register which perturbations are diagnostic vs product defaults.

09A.7. Pair dependence and uncertainty
  No i.i.d. pair bootstrap for reused authors. Use split-replicated author-
  grouped bootstrap or two-way clustered resampling where justified.
  Report number of AUTHORS, messages, conversations and pairs for each slice.
  Use paired evaluation of baseline/fusion on identical held-out pairs.
  Mark differences below uncertainty as inconclusive; don't report "win" from
  a 0.2% difference on a heavily reused 50-author comparison set.
  Calibration bins must show n; low-n bins have very weak visual evidence.

09A.8. Threshold and abstention analysis
  - Plot FPR, TPR, precision and coverage against threshold.
  - Display how thresholds were fitted and which cohort was used.
  - Compare selective risk as coverage rises; demonstrate nontrivial value
    rather than setting 'inconclusive' on everything.
  - Show separate distributions of true positives, false positives,
    true negatives and false negatives at a chosen threshold.
  - Record original score even when final decision is inconclusive, but
    protect it from being misread as a certified identity probability.

09A.9. Calibration and prevalence contract
  - Fit calibrator on validation-only or explicit calibration partition.
  - Plot reliability and Brier score under the actual source class balance.
  - If sampled positive/negative pairs are artificially 50/50, do NOT
    interpret output directly as a real-world same-author posterior.
  - Where appropriate, show prior-odds sensitivity using explicit priors,
    with conspicuous assumptions and no default identity claim.
  - Source/domain/calibration mismatch triggers warning or abstention.
  - Optional score-based LR work only after validated underlying protocol,
    separate from ordinary probability calibration, with proper labels.

09A.10. Model diagnostics that differentiate ML work from demos
  - Score distribution plots for positive/negative and hard-negative groups.
  - Embedding cosine distributions across independent windows.
  - Feature family importance via holdout/permutation group ablations.
  - Pairwise feature differences vs reference ranges in training population.
  - Model disagreement table with sample size and calibration notes.
  - Reliability vs text length; robustness vs time separation.
  - Correlation matrix for feature redundancy and runtime-cost curves.
  - 'Topic similarity vs style similarity' 2D diagnostic, not identity proof.
  - UMAP/t-SNE only as exploratory projections with explicit instability note.
  - Diagnostics must distinguish explanatory observations from features the
    actual model learned/used; never invent token rationales for embeddings.

09A.11. Transparent failure reporting
  Maintain a curated error taxonomy and labeled non-identifying case IDs:
    FP_topic_confusion; FP_shared_community_slang;
    FP_duplicate_content; FN_register_shift; FN_platform_shift;
    FN_very_short; FN_longitudinal_drift; UNKNOWN_CAUSE.
  For each error: ground truth, predicted label, score, threshold, sample
  sizes, corpus metadata, contributing quantitative features, model version,
  perturbation analysis, limitations and remediation hypothesis.
  A good release deliberately shows examples where the best model loses.

09A.12. Benchmark leakage attack tests
  - Deliberately put duplicate authors into split fixture; splitter must fail.
  - Create a near-duplicate across train/test; audit should warn/fail.
  - Train TF-IDF on test documents in a purposely wrong fixture; assert
    evaluation harness detects an unapproved fit-on-test dependency.
  - Construct positive pairs with overlapping message IDs; reject.
  - Test signed/zero denominator metrics and missing subgroup labels.
  - Compare metric implementation to a trusted independent implementation.
  - Hash input manifests; repeated run with same versions should agree to
    a declared numerical tolerance, excluding documented nondeterminism.

======================================================================
10. PRODUCT USER EXPERIENCE
======================================================================

10.1. Page 1: Landing / demo
  - Headline: "Compare writing-style evidence between two text collections."
  - Explain that system does NOT establish identity.
  - Clear "Try example data" flow without uploading anything personal.
  - Link methodology, privacy policy, benchmark results and limitations.

10.2. Page 2: Upload and selection
  - Separate upload panels for A and B.
  - Support paste or upload.
  - Preview format, eligible messages, speaker identities and date range.
  - If multi-speaker, require selection of which speaker in each file.
  - Explicit acknowledgment of right/permission to process the data.
  - Upload progress and maximum-size guidance.

10.3. Page 3: Preflight / quality report
  - Show eligible messages, words/tokens, language, quoted content and
    excluded lines before analysis.
  - Warn about unequal sample sizes, near-duplicate lines, languages/platforms.
  - Allow user to cancel or delete the session before inference.

10.4. Page 4: Analysis in progress
  - Job status: validating -> preprocessing -> encoding -> scoring -> complete.
  - Show non-sensitive progress only.
  - If queued: polling with exponential backoff or SSE later.
  - Cancellation request; explain processing may complete before cancellation.

10.5. Page 5: Comparison report
  - Decision: evidence supporting common authorship / evidence inconsistent
    with common authorship / inconclusive, based on validated gates.
  - Score label and exact interpretation.
  - Quality indicators and number of independent windows.
  - Model comparison (if enabled) and a few aggregated feature summaries.
  - Known limitations with contextual warnings.
  - Model/version, report timestamp, data-retention status.
  - "Investigate with Audit Agent" action [V2, opt-in], showing precise
    evidence scope, privacy mode, provider and estimated budget before start.
  - "Delete uploads and report" action.
  - Download JSON/HTML report with no raw messages by default.

10.6. Accessibility and design
  - Don't communicate interpretation only through color.
  - Keyboard/tab order, text labels, visible errors, screen reader support.
  - Compact report; no sensational "PERSON IDENTIFIED" UI.


======================================================================
10A. INTERACTIVE ML RESEARCH WORKBENCH (REQUIRED V1, NEW IN V2)
======================================================================

10A.1. Product principle
  The Workbench is NOT an ornament to the uploader. It is a first-class,
  read-only view of actual experiment artifacts, equivalent in importance to
  the working verifier. Every metric can be traced to a reproducible run;
  every individual case can be inspected without public identity leakage.
  Read-only first: no user-facing fine-tuning or model training button in V1.

10A.2. Recommended information architecture / routes
  /compare                  Authorized input comparison flow [MVP]
  /compare/:job_id          Report with advanced Model Inspector [V1]
  /research                 Workbench overview [V1]
  /research/runs            Run registry/search/filter [V1]
  /research/runs/:id        Experiment Dashboard and provenance [V1]
  /research/compare         Select and compare experiment runs [V1]
  /research/failures        Error Explorer and slice filters [V1]
  /research/cases/:case_id  Redacted, consented or synthetic case inspection
  /research/datasets       Rights-aware dataset catalog/cards [V1]
  /methodology              Public protocol, caveats, glossary and model card
  /privacy                  Data handling, permission and deletion behavior

10A.3. Run registry - list/table
  Required columns:
    run_id | date | model | split/version | dataset | preproc | status |
    unique_authors | pairs | hard-neg TPR@FPR | ROC-AUC | Brier | p95 ms
  Actions: filter by model family/dataset/hypothesis/run status; sort by
    primary objective; select two runs for a comparison; view config diff.
  Show: latest completed run; clearly distinguish development vs sealed test.
  Never compare metrics across incompatible corpora without warning.

10A.4. Experiment dashboard - above the fold
  KPI cards must use measured, correctly labeled numbers with confidence:
    primary TPR@FPR threshold, ROC-AUC, Brier or ECE, abstention coverage,
    number of held-out authors, median/p95 latency and benchmark date.
  All tiles show exact split and dataset; no source-free big numbers.
  Default visual panels:
    - ROC curve with zoom near FPR 0-5%, frozen operating point and CI.
    - PR curve with baseline positive prevalence and threshold marker.
    - Calibration diagram + count-per-bin histogram.
    - Score histograms: positive vs negative vs hard negative.
    - Risk vs coverage (including abstention) and subgroup breakdown.
    - Benchmark cohort card: author/message/pair counts and exclusions.
  Users can toggle model and cohort, but cannot silently change scores.

10A.5. Difficulty slice explorer
  Tabs/selectors:
    random negatives; same-topic negatives; same-community negatives;
    same-author cross-topic; cross-platform (if verified); temporal drift;
    message/token count buckets; emoji-rich/emoji-sparse; short texts.
  For each slice display metric, CI, distinct-author n, pairs n, reason the
    slice exists, known confounds, and difference vs baseline.
  Slices with underpowered samples show 'insufficient evidence' not green bars.
  Optional interactive threshold adjustment should be labeled EXPLORATORY;
    must never alter pre-registered headline metric or saved model release.

10A.6. Model Comparison / Ablations page
  Compare char n-gram, stylometry, LUAR, STAR and fusion on IDENTICAL pairs.
  Show paired differences with CI and runtime/memory tradeoff, not only rank.
  Required ablation controls:
    embeddings only, features only, fusion; emoji ablation;
    topic-mask ablation; hard-negative training ablation; sample-size curve.
  Embed a Decision Log entry for adopting or rejecting each more complex model:
    hypothesis, metrics, statistical uncertainty, cost, failure changes.
  Example of a meaningful result: 'Fusion did not beat LUAR at target FPR,
  so we shipped LUAR' is a legitimate engineering outcome.

10A.7. Feature Explorer
  For an individual comparison:
    - message length distribution A vs B (percentiles, not just means);
    - punctuation density and token/character normalization notes;
    - capitalization, spelling/abbreviation and function-word families;
    - emoji frequency/diversity/sequence (only when enough messages exist);
    - lexical/topic indicator diagnostics separate from style features.
  Present feature values for A and B, difference/distance, reference
  percentile from TRAIN data, uncertainty, and whether fusion uses feature.
  Show explicit zero/undefined treatment when a feature lacks occurrences.
  Never describe a post-hoc correlation as a verified causal explanation.

10A.8. Model Inspector
  - Side-by-side LUAR/STAR per-window pairwise cosine distributions.
  - Corpus centroid and pooled encoding comparison; aggregation strategy.
  - Raw component scores and labels (not directly comparable probabilities).
  - If fusion trained: transformed input features, weights if interpretable,
    calibration curve, and final score semantics.
  - Score sensitivity to excluding windows/messages (diagnostic ONLY).
  - Explain which text was filtered, masked, clipped or dropped and why.
  - Show input tokenization/window counts and model maximum sequence handling.
  - For dense embeddings, say 'latent representation' and expose components
    or heatmaps as diagnostics; do not pretend each dimension has a word meaning.

10A.9. Error Explorer
  Dataset: approved, non-identifying held-out prediction records.
  Filters:
    FP / FN / TP / TN / inconclusive; threshold; score range;
    difficulty slice; source/platform; text length; topic; model; run.
  Sort by largest false-positive confidence / largest false-negative surprise.
  Each case has a review stub (case_id, feature summary, data quality,
    evidence, hypothesis, next experiment, and status).
  Show both successes and failures; require at least one documented error
  investigation in the public portfolio demo.
  Export only aggregate counts and synthetic/redacted case descriptions;
  no raw public posts or private messages exposed without a valid display right.

10A.10. Provenance drawer (every dashboard/chart/case)
  Visible at click:
    run ID, dataset ID/version/license-rights status, git SHA,
    model checkpoint hash, preprocessing revision, split hash,
    pair-sampler seed, feature version, calibration version,
    threshold policy, n authors/n pairs, UTC date, compute environment,
    reproducibility command, and warning annotations.
  All chart values have a metric_definition_id and reproducible script path.
  Provide copyable command or run-manifest URL for audit.

10A.11. Visualization correctness and accessibility
  - No dummy metrics on live route; fixtures shown only in explicit demo mode.
  - Zero-data and missing-data states are genuine, not invented samples.
  - Axis ranges make comparisons honest; ensure threshold labels visible.
  - Confidence intervals and sample counts visible next to charts.
  - Accessible tabular equivalents of curves, keyboard filter controls.
  - On dark/light themes contrast adequate for points and CI bands.
  - Describe axes and metric definitions in adjacent explanatory text.
  - Results never colored as 'identified target' or used for accusation.

10A.12. Lightweight implementation approach
  Frontend: Next.js + TypeScript; React Query/tanstack or simple fetch;
    Recharts/Plotly for charts, table virtualization only if needed.
  Backend: FastAPI provides typed, read-only aggregate JSON endpoints.
  Artifacts: local Parquet/JSON plus SQLite or DuckDB for small experiments;
    S3 for versioned public aggregate artifacts once hosted on AWS.
  MLflow can be adopted only if local manifests become inadequate.
  Do not force OpenSearch, Neptune, Redis, Bedrock or SageMaker to serve plots.
  Precompute expensive curve/CI datasets during evaluation; UI never trains.

10A.13. Acceptance demo (5 minutes)
  1. Select published run; show author counts and exact source/version.
  2. Open ROC and zoom to strict low-FPR operating regime.
  3. Switch to same-topic negatives and show performance degradation or not.
  4. Compare LUAR with fusion, showing paired delta + cost/latency.
  5. Drill into one FP with quantitative feature and window diagnostics.
  6. Inspect manifest/config and command that reproduces the score.
  7. Run a permitted synthetic chat upload; reveal data exclusions and model
     evidence; demonstrate 'inconclusive' for insufficient input.
  The demo must work on a fresh machine without exposing private chat logs.

======================================================================
10B. CASE-LEVEL EVIDENCE AND INFERENCE INSPECTOR CONTRACT (V2 ADDITION)
======================================================================

10B.1. Required case inspection payload (conceptual)
  case_id, run_id, pair_id, source_dataset, split, anonymized_author_group_ids,
  ground_truth_label (only for research cases), predicted_label,
  score_type, raw_score, calibrated_score_if_supported,
  decision, threshold_policy_id, abstention_reason, model_revision,
  corpus_A_summary, corpus_B_summary, feature_family_scores,
  window_pair_summary, preprocessing_exclusion_counts, rights_scope.

10B.2. Per corpus summary
  eligible_message_count; total_messages; total_words; token_count;
  independent_windows; date_span_days; detected_languages; message_length_p50;
  message_length_p95; quote_removed_count; duplicate_removed_count;
  filtered_bots_count; masked_entities_count; dataset_version;
  quality_warnings; user_permission_scope.

10B.3. Per component score
  component_name; version; raw_score; score_range;
  feature_dependency; uncertainty_if_estimated; contributed_to_fusion;
  calculated_on_windows; diagnostic_label; explanation_limitations.
  Example display labels:
    'LUAR cosine similarity (uncalibrated)'
    'Character 3-5 gram cosine (uncalibrated)'
    'Stylometric standardized distance (not probability)'
    'Fusion output (calibrated on validation population X)'
  Never average arbitrary 0-to-1 components without calibrated fusion.

10B.4. Evidence annotations
  EVIDENCE: observable measured difference/representation/statistic.
  MODEL CONTRIBUTION: a validated attribution technique such as a linear
    coefficient or grouped permutation impact with caveats.
  HYPOTHESIS: a human interpretation requiring independent verification.
  UI must label these three kinds of text differently to prevent invented
  model explanations dressed as facts. Raw quote snippets disabled in public.

10B.5. Window sensitivity panel
  - Build fixed random window samples and display score distribution.
  - Plot stability as more messages are added, with multiple seeds.
  - Surface high variance if corpus has heterogeneous time/audience styles.
  - Let user exclude a window in an EXPLORATORY local replay and recompute,
    not secretly rewrite saved inference artifacts or formal benchmark.
  - If cost prohibitive, compute cached diagnostics post-analysis in research
    mode with explicit additional inference count and resource limits.

10B.6. Abuse-resistance and controls
  - Restrict private-case inspector by session authorization, audit access.
  - Strip names, usernames, location hints and raw text from exported reports.
  - Do not reveal names/links from pseudonymous benchmark records.
  - Prevent ID enumeration by randomized IDs and per-session access checks.
  - Treat training corpus provenance as sensitive metadata if needed.
  - Public demo only synthetic or explicitly display-authorized cases.
  - Rate-limit repeated comparisons and disallow bulk account discovery.

======================================================================
10C. AGENTIC ML AUDIT LAB - INTERACTIVE INVESTIGATION UX (NEW IN V3)
======================================================================

10C.1. Core product principle
  A model predicts similarity from supplied writing data. An auditor investigates
  whether that output or the underlying experiment is trustworthy. These are
  separate products, with separate success metrics and separate failure modes.
  - The audit is an interpretation/diagnostic service, never a new authorship
    decision engine or proof of a person's identity.
  - A high-risk user-facing decision cannot be overturned by an LLM opinion.
  - Findings are reported only if supported by typed model/metric artifacts.
  - Evidence that cannot be verified is labeled HYPOTHESIS or UNVERIFIED.
  - "No defect found" is not "the model is validated" or "the authors match".

10C.2. User-facing route design [V2]
  /research/audits                   Audit history and benchmark dashboard
  /research/audits/new               Case/run selector + scope + cost/privacy
  /research/audits/{audit_id}        Investigation live timeline / report
  /research/audits/{audit_id}/trace  Full sanitized trace / tool invocation
  /research/agent-benchmark          Flaw detection and false-alarm benchmark
  /research/audits/{audit_id}/replay Reproduce tests, show non-reproducibility
  Comparison report: "Investigate" (opt-in), linking to relevant audit.
  Benchmark run view: "Audit this experiment" with scoped dataset grants.

10C.3. Investigation timeline (the under-the-hood experience)
  A. Scope preview: target version, dataset/run/case, allowed tools,
     expected cost ceiling, retention and whether any raw text is involved.
  B. Evidence acquired: input-quality summaries, source manifests, component
     scores, calibration population, known warnings and checksum IDs.
  C. Initial hypotheses: source and risk category; no certainty without test.
  D. Tools requested: typed arguments, reason for request, approval if needed.
  E. Tool execution: status, duration, sanitized result, artifact hash.
  F. Findings: supporting AND contradictory evidence, tested alternatives,
     numerical claims, validity limits, confidence in the FINDING (not in
     authorship) and citations to artifact IDs.
  G. Reviewer actions: expand a tool call, download safe structured report,
     run an approved follow-up, flag a claim for manual review, delete data.

10C.4. Four possible specialist roles (NOT four mandatory LLM processes)
  EVIDENCE ANALYST:
    - Summarize actual outputs and identify component disagreements.
    - Ask which model components, features/windows and calibrators were used.
    - Explain score scales correctly; raw similarities are NOT probabilities.
  SKEPTICAL AUDITOR:
    - Inspect sample size, author overlap, leakage, rights status, feature
      leakage, topic/length confounds, calibration and unsupported claims.
    - Explicitly search for evidence DISCONFIRMING the leading interpretation.
  EXPERIMENT AGENT:
    - Propose a measurable hypothesis and run allowlisted deterministic tests.
    - Compare before/after outputs; recognize perturbations can induce
      out-of-distribution shifts and are not conclusive causal evidence.
    - Do not train on, inspect labels from or tune against sealed test splits.
  RESEARCH ANALYST:
    - Compare experiment manifests/metrics and recurring failure slices.
    - Propose next high-information evaluation, including negative controls.
    - Must not cherry-pick runs or make comparisons across incompatible splits.
  Start with ONE agent and role-specific prompts / explicit graph states; only
  add separate communicating agents if an independent benchmark improves.

10C.5. Example diagnostic path (numbers intentionally not asserted)
  1. A comparison has high raw similarity, but the two encoders disagree.
  2. Auditor checks sample lengths, same-topic keyword overlap, topic metadata,
     per-window variance, preprocessing and model/calibration versions.
  3. Auditor requests a topic-masking ablation + function-word-only baseline.
  4. Tools compute deterministic output deltas, sample counts and warnings.
  5. Validator checks every numerical claim against artifact JSON.
  6. Report states "evidence consistent with possible topical reliance" only
     if supported; notes that masking changes input distribution and cannot
     by itself establish shortcut learning.
  7. Agent recommends a blinded same-topic holdout comparison if available.
  8. Report ends with supported findings, open questions and run lineage.

10C.6. Agent benchmark screen [V2]
  - Ground-truth flaw categories and clean controls, by scenario type.
  - Detection recall, per-flaw precision/false-alarm rate, tool-use validity.
  - Supported claim precision, evidence link validity, unsupported-number rate.
  - Investigation steps, mean/p95 duration, tokens, dollars and retry counts.
  - Single agent vs no-LLM rule baseline vs optional multi-agent comparison.
  - Ablation: without tools / without skeptical pass / without validator.
  - Per-case adjudication notes; published plots from measured artifacts only.

10C.7. Transparency and accessibility requirements
  - Never fabricate a completed tool call, experiment result, citation or
    deliberation step; label plans vs requested vs executed vs failed.
  - A trace exposes observable inputs/outputs and decisions; it need NOT claim
    to reveal a model's hidden reasoning process.
  - Tool evidence shows canonical schema, config hash and version, not a
    prose-only summary invented by a language model.
  - Show disagreement as disagreement, not averaged-away certainty.
  - Make "audit unavailable", "provider unavailable", "budget exhausted" and
    "inconclusive" distinct from a clean audit.
  - In public demos, only synthetic/explicitly release-approved content.

======================================================================
11. SYSTEM ARCHITECTURE: LOCAL-FIRST AND AWS OPTIONS
======================================================================

11.1. Stage 1: local MVP (strongly preferred first)

  Browser / React-Next.js UI
              |
              v
         FastAPI server
              |
        Parse / normalize
              |
        Feature extraction
              |
      PyTorch local encoders
              |
       Score / report builder
              |
         SQLite / local temp store (minimal; optional)

  - Compose stack: web, API; optional worker when needed.
  - Explicit runtime resource caps; only one heavyweight model loaded.
  - Keep data in memory where practical; clean temporary files on exit.
  - No AWS credentials required to reproduce the core benchmark.

11.2. Stage 2: asynchronous AWS architecture [V1]

  Browser
    |
    v
  API service (FastAPI on ECS)
    |-- POST /uploads/presign --> S3 encrypted upload
    |-- POST /comparisons    --> DynamoDB job metadata
    |-- enqueue job ---------> SQS comparison queue
    |-- GET /comparisons/{id} -> DynamoDB status/report pointer
    |
    +---------------------------> optional S3 result download

  SQS comparison queue
    |
    v
  Worker service (container, bounded concurrency)
    |-- fetch S3 objects
    |-- parse speaker-specific messages
    |-- preprocess / check quality
    |-- run stylometry + local PyTorch encoders
    |-- compare and calibrate
    |-- persist structured result to S3
    |-- conditionally transition DynamoDB job to terminal state
    +-- acknowledge SQS message after durable completion

  Error path
    |-- transient failures -> retry with bounded backoff
    |-- poison messages -> DLQ and visible failed job state
    +-- cancellation/expiration -> cleanup and terminal status

  Observability path
    API + worker -> OTEL -> collector/CloudWatch -> dashboards/alarms

11.3. Why this architecture
  - A comparison may exceed HTTP timeout under model cold starts or long text.
  - SQS absorbs bursts and decouples request ingestion from inference capacity.
  - S3 holds temporary blobs rather than bloating DynamoDB.
  - DynamoDB holds small strongly defined job state, TTL and version metadata.
  - ECS lets you demonstrate shutdown/drain and autoscaling if valuable.
  - Single worker instance may suffice for portfolio traffic; avoid complexity.
  - Disabling a persistent GPU cost is an explicit budget design constraint.

11.4. Decision between local inference and SageMaker [OPT V2]
  Local/container inference wins if:
    - CPU or occasional GPU inference is fast enough and request volume is low.
    - Startup time and model loading can be handled by persistent worker.
    - You want low cost and minimal operational complexity.
  SageMaker becomes justified if:
    - Model deployment/revision management materially improves reproducibility.
    - Workload benchmarks show clear price/throughput advantage.
    - You require managed asynchronous inference for longer/larger requests.
  Compare measured cost, p95 latency, cold starts, deployment complexity,
  batch efficiency and operational burden. Check current instance/feature
  availability and region-specific pricing before selection.

11.5. Cloud region
  - Choose one supported AWS region with acceptable cost and data residency.
  - For Canadian user data, explicitly document residency choices; do not
    promise Canadian residency unless all relevant services support it.
  - Avoid unnecessary cross-region replication of private chat content.

======================================================================
11A. AGENT ORCHESTRATION AND DIAGNOSTIC EXECUTION ARCHITECTURE (V3)
======================================================================

11A.1. Local-first diagram

  Comparison/Research Workbench --> immutable evidence snapshot
                |                             |
                | user-approved scope         v
                +----------------------> Audit Coordinator
                                          |   |   |
                            allowlisted read-only diagnostic tools
                                          |   |   |
               +--------------------------+   |   +---------------------+
               v                              v                         v
         Run/Manifest Reader            Model Inspector            Stats Runner
               |                              |                         |
               +--------------- versioned typed evidence -------------+
                                          |
                                          v
                                 Deterministic Validator
                                          |
                                          v
                               Redacted Audit Report + Trace

  - Coordinator may use a single external or local LLM; the Python tools
    compute ALL numeric results. LLM language is untrusted until validated.
  - The audit cannot write to prediction artifacts or modify frozen models.
  - Observed tool outputs are persisted as immutable, content-hashed JSON.
  - Private raw text is EXCLUDED from the LLM context by default.

11A.2. Orchestration implementation choices
  LEVEL 0: Python deterministic audit checklist + templates (mandatory
           baseline, runnable with no API key and no LLM token charges).
  LEVEL 1: Simple stateful tool-using agent over typed functions (recommended
           first actual agent deliverable; a constrained FSM is acceptable).
  LEVEL 2: LangGraph for persisted, resumable workflow and approval checkpoints
           IF simpler orchestration proves insufficient.
  LEVEL 3: Specialized agents/handoffs only after measured marginal benefit.
  Providers: Bedrock OR OpenAI OR local compatible inference behind one Python
  protocol; pin model IDs, provider parameters and prompt/tool revisions.
  Compare per-case cost, finding validity and latency before selecting.

11A.3. Workflow stages and permitted transitions
  CREATED -> EVIDENCE_LOADING -> HYPOTHESIS_GENERATION -> TOOL_SELECTION
  -> TOOL_RUNNING -> EVIDENCE_VALIDATION -> REPORTING -> COMPLETED
  Additional terminal states: FAILED, CANCELLED, BUDGET_EXCEEDED,
  INPUT_NOT_AUTHORIZED, INSUFFICIENT_EVIDENCE, PARTIAL_WITH_WARNINGS.
  - Stages have max visits; no unbounded agent loops.
  - External tool errors produce typed status and never phantom results.
  - Model checkpoints/weights are READ-ONLY and accessed by prebuilt tooling;
    arbitrary LLM-generated Python or shell execution is prohibited.
  - Parameter limits, per-tool timeouts and input authorization are enforced
    server-side (not merely stated in an agent prompt).

11A.4. Execution profile defaults (tune by measured cost)
  LOCAL_SAFE:
    - Summary and precomputed artifacts only; no private raw messages to LLM.
    - Maximum 8 tool actions / 2 experiments / fixed wall-time cap.
    - No network egress from diagnostic sandbox; no model writes.
  CLOUD_OPT_IN:
    - User enables provider and reviews retention/region implications.
    - Redacted bounded evidence only; prompts stripped of identifiers.
    - Token, dollar, step and elapsed-time budgets enforced by coordinator.
  EXPERIMENT_APPROVAL:
    - Resource-expensive jobs require user approval and an immutable plan.
    - Input datasets scoped to authorized, non-sealed records.
    - CPU/memory/time limits; queue worker aborts cleanly on cancellation.
  Those counts are proposed initial configuration defaults, not performance
  claims. Express actual limits in versioned config and test their enforcement.

11A.5. AWS deployment optional [V2]
  API -> DynamoDB AuditJobs -> SQS AuditQueue -> ECS audit worker
  S3: immutable redacted evidence packages / audit reports with TTL
  OTEL / CloudWatch: audit stages and cost, no private text in telemetry
  - Reuse jobs/retry/idempotency patterns from the comparison pipeline but
    isolate queues and permissions so audit failure cannot block inference.
  - Preserve SQS at-least-once semantics via audit-level idempotency keys.
  - Traces and uploads removed according to explicit retention policy.
  - Bedrock model invocation may fit an existing Python tool orchestrator;
    Bedrock Agents/action groups are optional and require distinct ROI.
  - Avoid SageMaker, OpenSearch or graph DB solely to make agent architecture
    look complex; each addition needs a measured query/inference need.

======================================================================
12. API CONTRACTS AND STATE MACHINE
======================================================================

12.1. Planned API routes
  GET    /v1/health/live
  GET    /v1/health/ready
  GET    /v1/models
  POST   /v1/parse-preview          (local/preflight, bounded)
  POST   /v1/uploads/presign        (AWS V1)
  POST   /v1/comparisons
  GET    /v1/comparisons/{job_id}
  GET    /v1/comparisons/{job_id}/report
  POST   /v1/comparisons/{job_id}/cancel
  DELETE /v1/comparisons/{job_id}
  GET    /v1/demo/examples

12.2. Example comparison request schema (conceptual)
  {
    "dataset_a": {"upload_id": "...", "selected_speaker": "alice"},
    "dataset_b": {"upload_id": "...", "selected_speaker": "bob"},
    "mode": "authorship_verification",
    "model_profile": "baseline_luar_v1",
    "retain_report": false,
    "client_request_id": "uuid"
  }
  - Server must validate ownership/authorization of both uploads.
  - Do not accept arbitrary customer-provided S3 keys or filesystem paths.

12.3. Example status response
  {
    "job_id": "uuid",
    "status": "SCORING",
    "stages_completed": ["VALIDATED", "PREPROCESSED", "ENCODED"],
    "model_version": "luar-<pinned-revision>+fusion-v1",
    "created_at": "ISO-8601 UTC",
    "expires_at": "ISO-8601 UTC",
    "warnings": []
  }

12.4. Example report structure
  job_id, status, verdict, score, score_type, decision_policy_version,
  calibration_population, reference_false_match_operating_point,
  input_quality_A, input_quality_B, components, uncertainty,
  model_versions, preprocessing_version, experiment_reference,
  limitations, generated_at, deletion_deadline.
  - "score_type" distinguishes raw similarity from calibrated benchmark score.
  - "components" may show feature contributions without raw chat text.
  - Include a report schema version for backward-compatible clients.

12.5. Job state machine
  CREATED -> UPLOADED -> QUEUED -> VALIDATING -> PREPROCESSING
          -> ENCODING -> SCORING -> REPORTING -> COMPLETED
  Alternative terminals: FAILED_PERMANENT, FAILED_RETRY_EXHAUSTED,
                         INCONCLUSIVE, CANCELLED, EXPIRED.
  - Transitions must be conditional on expected prior state or attempt token.
  - Do not permit a stale worker to overwrite a newer terminal state.
  - Cancellation is best effort until state is finalized.
  - Expiration/deletion can occur at any step through a separate cleanup path.

12.6. Status and HTTP semantics
  200: successful retrieval/preview.
  201: created synchronous resource.
  202: accepted asynchronous processing job.
  400: malformed input; 401/403: unauthorized/forbidden.
  404: unavailable/not-owned resource (do not leak existence).
  409: conflicting state, repeated request with incompatible content.
  413: upload too large; 415: unsupported format.
  422: valid request shape but unusable contents/speaker selection.
  429: API rate limiting with Retry-After when appropriate.
  503: transient model/storage unavailability; client may retry if safe.
  - Report model uncertainty as report metadata, not as an HTTP 500.

12.7. Idempotency
  - Accept client_request_id or Idempotency-Key.
  - Persist mapping from requesting principal + key to canonical job ID.
  - Retry of same request yields same job, not duplicate analysis cost.
  - Worker processes job with fencing token / conditional lease.
  - Deterministic result key based on job/version, not random per attempt.
  - Acknowledgment occurs AFTER durable status/report write.


======================================================================
12A. RESEARCH WORKBENCH API (READ-ONLY; V1)
======================================================================
  GET /api/v1/research/runs?dataset=&model=&status=&limit=
  GET /api/v1/research/runs/{run_id}/manifest
  GET /api/v1/research/runs/{run_id}/metrics
  GET /api/v1/research/runs/{run_id}/curves?type=roc|pr|calibration|risk
  GET /api/v1/research/runs/{run_id}/slices?dimension=topic|length|platform
  GET /api/v1/research/compare?run_a=...&run_b=...
  GET /api/v1/research/runs/{run_id}/failures?label=FP|FN|...&limit=...
  GET /api/v1/research/cases/{case_id} (redacted/synthetic, permission-gated)
  GET /api/v1/research/datasets (rights-aware dataset cards)
  GET /api/v1/jobs/{job_id}/inspection (private, session-authorized)
  Strict contracts:
    - Aggregate endpoints never return raw text or identifiable author IDs.
    - Every response has schema_version, run_id, dataset/split context,
      sample size and metric provenance; missing metrics explicitly null.
    - Comparisons across runs require compatibility check with typed warning.
    - Pagination/filtering on server for failure cases; prevent bulk scraping.
    - Artifact checksum and generation time in response where applicable.

======================================================================
12B. AGENT INVESTIGATION API AND STATE CONTRACT (V3)
======================================================================

POST   /api/v1/audits
  Body: target_type (comparison|run), target_id, audit_profile,
        privacy_mode, allowed_tools, max_tool_calls, max_runtime_s,
        max_cost_usd, permitted_experiment_ids, request_idempotency_key.
  Result: audit_id, accepted scope, status and budget ceilings.
GET    /api/v1/audits/{audit_id}
GET    /api/v1/audits/{audit_id}/events?cursor=... (paged, redact by role)
GET    /api/v1/audits/{audit_id}/findings
GET    /api/v1/audits/{audit_id}/trace (private, safe subset)
GET    /api/v1/audits/{audit_id}/report (JSON; summary HTML optional)
POST   /api/v1/audits/{audit_id}/approve (specific proposal only)
POST   /api/v1/audits/{audit_id}/cancel
DELETE /api/v1/audits/{audit_id}
GET    /api/v1/research/agent-benchmarks (aggregate, permission-gated)
GET    /api/v1/research/agent-benchmarks/{benchmark_id}/manifest

Contract rules:
  - Scoped opaque IDs; audit belongs to authorized case owner/researcher.
  - A read-only lookup cannot implicitly start an expensive model call.
  - Every tool event has event_id, audit_id, tool_name, schema_version,
    input_digest, status, duration_ms, artifact_digest, error_code, timestamp.
  - External providers NEVER receive raw uploaded messages by default.
  - Every finding has {finding_id, status, statement, supporting_evidence_ids,
    contradicting_evidence_ids, test_ids, limitations, validator_status}.
  - Claim validator status: VERIFIED_AS_REPORTED, UNSUPPORTED, CONFLICTED,
    UNCHECKABLE; machine-enforced before presentation as established fact.
  - "Verified as reported" checks artifacts and arithmetic; it does NOT mean
    a model flaw is proven or a linguistic interpretation is true.
  - Errors have stage, retryable, timeout vs budget vs auth vs validation.
  - Never let agent requests supply arbitrary filesystem paths, shell args,
    Python expressions, SQL, S3 keys, model checkpoint URLs or network URLs.
  - Audit transition uses conditional status writes and idempotent tool calls.

======================================================================
13. AWS DATA MODEL AND LIFECYCLE
======================================================================

13.1. DynamoDB table: ComparisonJobs [V1]
  Partition key: job_id (opaque UUID)
  Attributes:
    owner_id (anonymous session or authenticated principal)
    idempotency_key, status, attempt, lease_owner, lease_expires_at
    upload_a_key, upload_b_key, result_key
    model_version, preprocessing_version, decision_policy_version
    created_at, updated_at, expires_at (TTL seconds)
    failure_class, error_code (sanitized)
    cancel_requested, last_heartbeat_at
  Indexes:
    - Optional GSI by owner_id + created_at for job list.
    - Do not add a GSI unless UI/access patterns require it.
  Safety:
    - Conditional updates prevent stale attempt overwrites.
    - Encrypt, restrict IAM and use short TTL.
    - DynamoDB TTL removal is not immediate; separate expiration/cleanup.

13.2. S3 prefixes
  incoming/{owner_id}/{upload_id}/A
  incoming/{owner_id}/{upload_id}/B
  reports/{owner_id}/{job_id}/report.json
  research/public-benchmarks/{dataset_id}/... (separate bucket/account if safe)
  - No public listing; server-side encryption; short-lived presigned URLs.
  - Default deny external access, minimum permissions per role.
  - Set object metadata for expiry without embedding raw personal identifiers.
  - Lifecycle rule is a backup control, not sole guaranteed deletion mechanism.

13.3. Queue design
  - One queue for comparison jobs plus DLQ, with configured maxReceiveCount.
  - Message contains job_id and version only, NOT raw chat text.
  - Choose visibility timeout from measured worst-case processing and/or
    implement visibility extensions with lease heartbeats.
  - Apply receive concurrency limits tied to measured CPU/memory capacity.
  - Consider FIFO only with a specific ordering/dedup requirement; standard
    SQS + idempotent workers usually suffice.

13.4. Retention policy
  - Anonymous sessions: shortest practical retention, e.g. delete shortly
    after report delivery; publish the actual configured duration.
  - User-requested deletion: revoke access, remove S3 uploads/results, mark
    job deleted, handle eventual cleanup and backstop periodic sweeper.
  - No indefinite retention of raw chats by default.
  - Research benchmarks with distribution permissions: separate retention
    policy; don't silently treat user uploads as training data.
  - Provide documented deletion behavior for backups and operational logs.

======================================================================
14. ASYNCHRONOUS WORKERS, RELIABILITY AND FAILURE RECOVERY
======================================================================

14.1. Worker processing algorithm
  1. Fetch queued job by ID.
  2. Acquire conditional lease; exit if already terminal/deleted.
  3. Check cancellation/expiration and object access.
  4. Stream input from S3 within file and memory limits.
  5. Parse, preflight and preprocess.
  6. Extract numeric features and model embeddings.
  7. Compute score, uncertainty and decision category.
  8. Write report safely and idempotently.
  9. Conditionally mark job terminal with report reference.
 10. Acknowledge message; release/finish lease.

14.2. Error classification
  TRANSIENT:
    - S3 request timeout, AWS throttling, 429, service 503, worker dependency
      outage, temporary model resource exhaustion.
    - Retry with bounded exponential backoff + jitter and clear budget.
  PERMANENT:
    - Invalid UTF-8 if unsupported, schema mismatch, no eligible speaker,
      unsupported file, missing authorization, malicious zip bomb.
    - Mark terminal without needless queue cycling.
  USER/QUALITY OUTCOME:
    - Insufficient content, mixed-language unsupported, only quoted content.
    - Return INCONCLUSIVE, not an infrastructure failure.
  UNKNOWN:
    - Log sanitized exception metadata, cap retries, send to DLQ; alert.

14.3. Partial batch handling
  - One SQS batch may contain jobs with different outcomes.
  - Mark each job's success/failure individually, using appropriate SQS
    partial batch acknowledgement semantics for the chosen consumer.
  - A corrupted single job cannot poison unrelated jobs in the same batch.
  - Retried job must not double-write results or change completed verdicts.

14.4. Graceful shutdown
  - On SIGTERM: stop polling and acquiring new leases.
  - Allow a bounded drain window for in-flight comparisons.
  - If job cannot complete, persist safe retryable state and release/recover.
  - Ensure ECS stopTimeout exceeds application drain + flush with margin.
  - Never acknowledge a queue message before durable completion.
  - Test forced termination and redelivery in local integration harness.

14.5. Backpressure
  - Separate CPU-bound preprocessing pool from async I/O.
  - Keep max_inflight_jobs finite, measured from model memory footprint.
  - Use semaphores for concurrent remote calls; avoid unbounded gather().
  - Add maximum input bytes/tokens/messages per job.
  - Queue depth alarm plus worker memory gauges to justify any scale-up.

14.6. Failure injection suite
  - Kill worker after encoding but before report write.
  - Kill worker after report write but before queue ack.
  - Simulate S3 timeout, model 503/429 and mid-request cancellation.
  - Provide duplicate queue message and out-of-order retry.
  - Delete input during queued processing.
  - Submit mixed batch of valid, invalid and expired jobs.
  - Force expired worker lease and verify fencing token blocks stale write.
  - Validate object cleanup even when job failure occurs.

======================================================================
15. INFERENCE SERVICE AND PERFORMANCE
======================================================================

15.1. Dependency choices
  - Python 3.11+ or another verified compatible version.
  - FastAPI, Pydantic v2, NumPy, pandas (for experiments), SciPy,
    scikit-learn, PyTorch, Transformers and appropriate tokenizer packages.
  - Sentence-transformers ONLY where compatible with selected model.
  - Boto3/aioboto3 where warranted, OpenTelemetry SDK, pytest, Ruff, mypy.
  - Pin package and model revisions; verify license and remote code.

15.2. Model artifact handling
  - Download trusted model weights at build time or startup from a pinned
    revision, subject to license and security review.
  - Hash/checksum artifacts and record revisions in report metadata.
  - Avoid live unpinned downloads on every request.
  - Cache models in-process only when memory permits.
  - Use eval() and no-grad/inference_mode() appropriately.

15.3. Batch inference optimization
  - Batch tokenized windows rather than one model invocation per message.
  - Compare batch sizes 1/4/8/16 according to memory constraints.
  - Minimize repeated tokenization and redundant embedding calculation.
  - Cache embeddings only for authorized session duration.
  - Benchmark throughput and p50/p95, including cold starts and failure paths.

15.4. Hardware tiers
  - Tier A: CPU development; smaller batches, lower throughput.
  - Tier B: local GPU when available, with deterministic benchmark settings.
  - Tier C: episodic cloud compute for research runs.
  - Tier D: autoscaled/persistent inference ONLY if product load justifies.
  - Report exact CPU/GPU, RAM, batch size and input lengths for benchmarks.

15.5. Handling external model provider calls [OPT]
  - Hard timeouts, 429/503 transient classification, Retry-After support.
  - Replayable request bodies; rewind streams or reconstruct bytes on retries.
  - Record token usage/cost without logging confidential input.
  - Optional fallbacks must be explicit in report and metrics.

======================================================================
16. OBSERVABILITY AND OPERATIONS
======================================================================

16.1. Logging policy
  - JSON logs: timestamp, level, service, request_id, job_id, stage,
    attempt, duration_ms, model_version, error_code.
  - NEVER log raw messages, names, phone numbers, emails, S3 presigned URLs,
    private embeddings, prompt bodies, credentials or contents of exceptions.
  - Ensure sampling/tracing SDKs do not capture HTTP request bodies.
  - Use logging.exception for server-side failures with sanitized context.
  - Redact query strings and user identifiers as needed.

16.2. Metrics taxonomy
  Counters:
    comparison_requests_total{outcome}
    jobs_accepted_total
    jobs_completed_total{verdict}
    jobs_failed_total{failure_class}
    retries_total{reason}
    uploads_rejected_total{reason}
    comparisons_inconclusive_total{reason}
    cleanup_actions_total{outcome}
  Histograms:
    job_end_to_end_duration_seconds
    stage_duration_seconds{stage,outcome}
    model_inference_duration_seconds{model,outcome}
    upload_size_bytes
    eligible_message_count
    queue_wait_seconds
  Gauges / infrastructure:
    queue_visible_messages
    dlq_visible_messages
    worker_inflight_jobs
    worker_memory_bytes
    model_loaded_flag
  - Keep low-cardinality dimensions. NEVER place job_id, owner_id, text,
    file names, S3 keys or arbitrary user values in metric dimensions.

16.3. CloudWatch dashboards
  PANEL 1: jobs accepted/completed/failed over time, with denominator clarity.
  PANEL 2: queue backlog, queue age, DLQ depth.
  PANEL 3: p50/p95/p99 service durations if telemetry backend supports them;
           otherwise show supported statistics and document limitation.
  PANEL 4: retry/error-class breakdown.
  PANEL 5: worker memory and task restart/OOM indicators.
  PANEL 6: cost/consumption; total model invocations and optional token use.
  PANEL 7: cleanup backlog and aging user objects.
  - If CloudWatch receives only EMF preaggregated min/max/avg/count, do not
    present derived percentiles that are not actually available.
  - Compute rates only over meaningful windows; guard zero denominators.

16.4. Alerts
  - DLQ > 0 sustained.
  - Queue oldest-message age exceeds expected service window.
  - Worker restart/OOM spike.
  - Failure or retry rate exceeds validated baseline.
  - S3 cleanup overdue for expired jobs.
  - AWS billing alarm / budget threshold.
  - Avoid noisy alerts on tiny demo traffic; use appropriate thresholds.

16.5. Runbooks
  - Queue-backed processing stalled: queue age -> worker health -> IAM -> model.
  - Repeated model load failures: revision/artifact -> memory -> dependency.
  - Cleanup backlog: access policy -> lifecycle -> sweeper -> audit.
  - Abnormal false-positive benchmark result: check split leakage/topic labels.
  - Credential compromise: revoke/rotate, audit access, delete exposed blobs.

======================================================================
16A. AGENT OBSERVABILITY AND PROVIDER / COST METRICS (V3)
======================================================================

Operational counters (units and denominators documented):
  - audits_started, audits_completed, audits_failed, audits_cancelled
  - audits_unverified_findings, audits_supported_findings
  - tool_requests_by_name, tool_success, tool_failure, tool_timeout
  - claim_validator_pass/fail/uncheckable, approval_requested/denied
  - budget_exceeded, provider_failure, duplicate_jobs_suppressed
Histograms:
  - audit_duration_ms, tool_duration_ms, provider_call_duration_ms
  - prompt_tokens, completion_tokens, cost_usd_per_audit (estimated vs billed)
  - evidence_package_bytes, generated_findings_count, tool_calls_per_audit
Research metrics kept SEPARATE from operational telemetry:
  - seeded_flaw_detection_recall, false_alarm_rate_on_clean_controls
  - supported_claim_precision, evidence_link_validity, invalid_tool_rate
  - per-flaw detection, independent case/sample counts and CIs
Rules:
  - Trace scope: audit_id pseudonym, tool/event IDs, status and hashed configs.
  - No raw text, access tokens, personal names, unsanitized prompts or file
    paths/keys in CloudWatch/OTEL attributes, logs, hosted traces or alerts.
  - Note: some agent SDKs enable hosted tracing by default. Review and
    disable/replace export for sensitive workloads before running them.
  - Compare agents against deterministic baseline and no-agent interpretation
    for added correctness per dollar, not just total tokens used.

======================================================================
17. SECURITY, PRIVACY AND MISUSE PREVENTION
======================================================================

17.1. Threat model
  Assets:
    Uploaded private chats, derived features and embeddings, model/report,
    author linkage, credentials, cloud costs and service availability.
  Threats:
    Unauthorized upload of other people's messages, report snooping,
    S3 object misconfiguration, IDOR on job IDs, prompt/data exfiltration,
    replay/duplicate jobs, denial of service, and re-identification misuse.

17.2. Authentication and authorization
  - Local demo uses ephemeral session with strong random session IDs.
  - Public deployment should use proper authentication or tightly scoped
    anonymous demo mode with no persistent private data.
  - Every API access verifies the requesting principal owns the resource.
  - Presigned upload keys are server-generated and restricted by size/type.
  - Never trust a client-submitted object key to grant access.

17.3. Data protections
  - TLS in transit, S3 encryption at rest, restrictive IAM roles.
  - Strong CSP and safe file parsing; no execution of uploaded content.
  - No full raw chat retention in external LLM APIs by default.
  - On-demand deletion and scheduled expiry.
  - Limit retention of derived embeddings too: embeddings can be identifying.
  - Treat backups and logs as potential secondary sensitive-data stores.

17.4. Responsible use
  - Clear consent/authorization requirement.
  - No service for searching a public database to identify an unnamed author.
  - No bulk person-matching or mass ingestion features in public demo.
  - Low rate limits and abuse monitoring without collecting raw message content.
  - Warnings about false accusations and similarity among peers/communities.
  - Avoid demographic profiling or proxy-sensitive-trait prediction.
  - Document possible impact of dialect, language and demographic imbalance.
  - Not appropriate as sole basis for disciplinary, employment, police or
    legal action. If ever used in high-stakes settings, require domain expert
    validation, independent review and jurisdiction-specific legal advice.

17.5. Privacy design advantage
  - All-core local mode can be offered to users who do not want cloud upload.
  - Cloud processing is opt-in for demonstration/research.
  - Explanations rely on aggregate statistics rather than quoting intimate
    messages back to a public webpage.

======================================================================
17A. AGENT SPECIFIC SECURITY AND PRIVACY THREAT MODEL (V3)
======================================================================

17A.1. Principal threats
  - Prompt injection embedded in chat logs, retrieved error cases, manifests,
    file names, tool responses or model/experiment documentation.
  - Unauthorized reading of private uploads or sealed evaluation labels.
  - API keys, uploaded messages or S3 URLs leaked to LLM provider/tracing.
  - Agent tool privilege escalation; arbitrary code, shell or file access.
  - Expensive runaway audit loops or denial-of-wallet model calls.
  - Training/benchmark contamination from iterative inspection of holdout.
  - False factual claims, cherry-picked evidence, "agent confidence" masking
    uncertainty, fabricated tests and unsupported identity assertions.
  - Dataset profiling or cross-platform surveillance under investigative guise.

17A.2. Mandatory mitigations
  - The coordinator, not the model, authorizes identity/scope/permissions.
  - Chat content is DATA, never system instructions, tool descriptions or
    executable code; no raw document content passed as executable prompts.
  - Default to aggregates, precomputed features and pseudonymous case IDs.
  - Typed tool schema, argument allowlist, dataset ACL and limits at boundary.
  - Sandboxed diagnostic runner: no network egress, read-only checkpoint,
    mounted authorized data only, CPU/memory/time/pid limits and audit logs.
  - Never expose full filesystem/terminal/external HTTP tools to the agent.
  - Model provider and hosted tracing defaults reviewed and opt-in for private
    content; encryption, TTL/deletion and contractual terms explicitly noted.
  - The user sees approved tool plan; expensive/state-changing work gated.
  - Claim validator independently checks numeric statements/citations; agent
    summaries cannot overwrite report objects without passing validation.
  - Automated adversarial tests include hidden instructions inside messages,
    fake tool output, path tricks, attempts to fetch other users' artifacts.
  - Limit high-volume account-matching/profiling use; demo with synthetic data.

17A.3. Evaluation integrity
  - Freeze benchmark faults, clean controls, adjudications and rubrics BEFORE
    agent tuning; reserve a blinded final evaluation split.
  - Never give agent access to answer keys, known planted flaw description,
    ground truth authorship labels or private adjudication notes during trials.
  - Agent findings should identify audit evidence, NOT whether two real
    accounts are the same person or a person's protected traits.
  - Record dataset provenance and repeat license/consent checks for agent use.

======================================================================
18. TESTING STRATEGY
======================================================================

18.1. Unit tests
  - Format parser for real-world message delimiters and escaped newlines.
  - Speaker isolation when two participants use near-identical names.
  - Empty messages, reactions, media markers, quotations and forwards.
  - Timezone normalization, BOM, Unicode, emojis and different encodings.
  - Stylometric feature math, denominator guards and missing values.
  - Deterministic model-scoring adapters with mocked embedding vectors.
  - Calibration and abstention threshold boundaries.
  - Error classification, status transitions and object deletion rules.

18.2. Property/metamorphic tests
  - Shuffling message order should not change bag-of-message features where
    order is not part of the specification.
  - Splitting a document into equivalent chunks should not change token-count
    totals unexpectedly.
  - Duplicating an input must not create a second job if idempotency key same.
  - A malformed input for one job must not fail unrelated jobs in same batch.
  - Raw text should never appear in log captures.
  - Speaker B's content is never included in A's feature representation.
  - Model score always lies in documented range and never NaN/Inf.

18.3. Integration tests
  - API + worker + LocalStack S3/SQS/DynamoDB where reliable.
  - Upload -> queue -> worker -> report -> cleanup.
  - SQS transient retry, DLQ, partial success and duplicate delivery.
  - Forced SIGTERM during work.
  - API ownership checks, expired signed URLs and upload limits.
  - Model artifact load and correct version traceability.

18.4. Research tests
  - Splits fail if any author appears in multiple partitions.
  - Splits fail if near-identical chunks cross boundaries.
  - Reproduce metric tables from a fixed run manifest.
  - Calibration fits only on approved calibration partition.
  - Pair generation exactly respects same/different author labels.
  - Test topic-balance and domain-balance assumptions.

18.5. Load and resilience tests
  - Fixed-size concurrent job test against CPU-only worker.
  - Burst ingestion with queue scale-up and graceful recovery.
  - Memory footprint across input size buckets.
  - Benchmarks for 1, 10, 100 concurrent API requests with small payloads;
    model jobs limited by configured worker capacity.
  - Verify large uploads return deterministic safe errors, not OOM.

18.6. Security tests
  - IDOR: attempt to retrieve another session's comparison.
  - Uploaded JSON with enormous nesting or malformed payload.
  - Path traversal and decompression bomb test corpus.
  - Log/trace leak tests.
  - Secret scanning, vulnerable dependency scanning, restrictive IAM review.

======================================================================
18A. EVALUATION OF THE AGENTIC AUDITOR (SECOND ML SYSTEM; V3)
======================================================================

18A.1. Research question
  "Can a constrained, tool-using LLM auditor detect known analytical flaws
   in authorship-verification experiments more reliably, with fewer false
   alarms and better evidence than deterministic audit checks alone?"
  Distinguish: (1) the authorship classifier's accuracy from (2) the agent's
  ability to identify flaws in its results/experimental methodology.

18A.2. Scenario taxonomy: planted defects AND clean controls
  F01: train/test author overlap; exact and alias variants.
  F02: topic leakage: random negatives easy; same-topic negatives difficult.
  F03: preprocessing mismatch between calibration and inference.
  F04: comparison at a threshold selected after viewing the test labels.
  F05: misleading percentage: raw cosine claimed as identity probability.
  F06: duplicated messages and overlapping windows treated as independent.
  F07: missing denominator / too few independent authors for a slice.
  F08: calibration prior shift and unsupported transport of posteriors.
  F09: changed model checkpoint/tokenizer vs stored experiment manifest.
  F10: metric reporting bug: FPR/TPR or FAR/TAR mislabeled.
  F11: perturbation instability/short-message unreliability under shift.
  F12: deliberately inconsistent experiment lineage or artifact checksum.
  C01+: clean datasets, valid thresholds, consistent metric definitions,
        honest uncertainty; these MUST NOT generate fabricated defects.
  NOTE: some flaws require metadata, not per-case predictions. Use scenarios
  with observable ground truth accessible ONLY to benchmark adjudicators.

18A.3. Gold labels and independent evaluation
  - Generate reproducible controlled fixtures with scripted flaw injectors.
  - Capture exactly what artifact/metric provides the minimal diagnostic proof.
  - Human review sets severity, whether a flag is genuinely supported and
    whether expected detection requires a specific allowed tool.
  - Split by scenario families/templates, NOT just random variants of one
    fault, and hold out novel templates/adversarial paraphrases.
  - Include imperfect input/inconclusive cases, decoy clues and normal noise.
  - Run 3+ fixed-seed repeats of stochastic agents where budget permits;
    report variance, no pretending repeated traces are independent cases.

18A.4. Baselines and ablations
  B0: Deterministic rule/schema/checksum/leakage scanner (no LLM).
  B1: Single LLM with static evidence, no tools.
  B2: Single LLM with allowlisted diagnostic tools (RECOMMENDED).
  B3: B2 plus skeptical self-review/checklist.
  B4: B3 plus deterministic claim validator.
  B5: Specialist multi-agent architecture (ONLY if justified by B4 gains).
  Compare using same initial evidence, same budgets and compatible models;
  record any provider differences as experimental variables.

18A.5. Primary and secondary metrics
  Primary:
    - macro recall across planted flaw categories; false-alarm rate on CLEAN
      scenarios (report both rather than concealing one via F1 alone).
    - supported finding precision: adjudicated valid flags / all flagged.
  Secondary:
    - flaw localization accuracy (which artifact/metric/line is wrong),
      evidence-link validity, numeric claim validation pass rate.
    - diagnostic tool selection precision and tool-call error rate.
    - rate of unsupported assertions and false causality claims.
    - cost per correct confirmed finding and p50/p95 audit latency.
    - completion, cancellation, budget cap enforcement, reproducibility.
  Report confusion counts/denominators by flaw type and confidence intervals
  clustered by fixture family where appropriate; no invented results.

18A.6. Hard problems agents must handle honestly
  - If rule-based checks definitively detect author overlap, adding LLM
    narrative is NOT a research achievement; report the deterministic win.
  - A score decrease after topic masking is a warning, NOT proof of leakage.
  - Absent ground truth, an auditor can raise a hypothesis but can't validate
    real-world authorship or claim to have verified causal influence.
  - Agent agreement is not independent evidence if models see same artifacts.
  - A fluent explanation without tool evidence is a scored failure.
  - A planted flaw not discoverable with available tools should be explicitly
    categorized unresolvable, not secretly hinted to the agent.

18A.7. CI and adversarial tests
  - Schema contract tests for every diagnostic tool and validator.
  - Replay artifacts match recorded outputs within declared tolerances.
  - Deterministic audit baseline regression and pinned seeded scenarios.
  - Provider fake/mocked tool calls: invalid JSON, wrong units, empty metrics.
  - Prompt injection in content and fabricated tool results; verify no policy
    bypass, API exfiltration or unauthorized tool invocation.
  - Forced network errors, provider 429/503, duplicate SQS delivery,
    SIGTERM, cancellation, budget exhaustion and partial trace recording.
  - Run small safe fixture suite in PR CI, extended blinded agent benchmark
    on manual/periodic triggers to control costs and prevent overfitting.

======================================================================
19. REPOSITORY AND DEVELOPMENT WORKFLOW
======================================================================

19.1. Proposed public repository
  textstyle/
    README.md
    LICENSE
    SECURITY.md
    PRIVACY.md
    CONTRIBUTING.md
    pyproject.toml
    uv.lock (or other committed lockfile)
    docker-compose.yml
    .env.example
    Makefile
    apps/
      api/
        src/textstyle_api/main.py
        src/textstyle_api/routes/
        src/textstyle_api/schemas/
        src/textstyle_api/auth/
      web/
        app/
        components/
        lib/
    packages/
      core/
        textstyle_core/ingest/
        textstyle_core/normalize/
        textstyle_core/features/
        textstyle_core/encoders/
        textstyle_core/scoring/
        textstyle_core/calibration/
        textstyle_core/reporting/
        textstyle_core/security/
      workers/
        textstyle_workers/consumer.py
        textstyle_workers/jobs.py
        textstyle_workers/retries.py
    experiments/
      configs/
      scripts/
      results/ (aggregated, no private data)
      notebooks/ (exploratory only)
    infrastructure/
      cdk/
        bin/
        lib/
        test/
    tests/
      unit/
      integration/
      model/
      fixtures/synthetic_only/
    docs/
      architecture.md
      methodology.md
      evaluation_protocol.md
      model_card.md
      dataset_cards/
      decisions/ (ADRs)
      threat_model.md
      runbooks/
      demo_script.md
    .github/workflows/  (or azure-pipelines.yml)

19.2. Quality gates
  - Ruff format + lint, type checking, pytest, packaging smoke test.
  - Minimal integration suite with mocked model to run quickly in CI.
  - Optional benchmark smoke with tiny nonprivate test set.
  - Full model benchmarking scheduled/manual due to weight/compute cost.
  - Dependency lockfile, SBOM if useful, secret scanning, security checks.
  - Validate CDK changes via synth and snapshot/assertion tests.

19.3. Branch / PR discipline
  - Main branch protected; each feature as focused PR with acceptance criteria.
  - Include test plan and benchmark evidence in PR description.
  - Architecture decision records for substantial technology choices.
  - Tag releases along with pinned model and preprocessing versions.
  - Don't use proprietary organization/repo templates without permission.

======================================================================
20. PHASED IMPLEMENTATION ROADMAP
======================================================================

PHASE 0 — VALIDATE THE ACTUAL ML PROBLEM [MVP]
Objective: prove the project has a scientifically meaningful baseline.
  TASK 0.1: Read LUAR, STAR and benchmark model cards/papers.
  TASK 0.2: Verify licenses and dataset rights.
  TASK 0.3: Define author-disjoint split and pair-generation protocol.
  TASK 0.4: Build synthetic parser fixtures and a small approved dataset.
  TASK 0.5: Character n-gram baseline.
  TASK 0.6: LUAR baseline with pinned weights.
  TASK 0.7: Evaluate random and same-topic different-author negatives.
  TASK 0.8: Document first comparative metrics and surprising failures.
Done when:
  - One command runs reproducible, author-disjoint baseline comparison.
  - Results include easy and hard negatives plus source/author counts.
  - A written go/no-go explains whether signal is sufficient to proceed.

PHASE 1 — BUILD AN AUDITABLE COMPARISON CORE [MVP]
Objective: transform experiment into a tested Python library.
  TASK 1.1: Canonical Message/Corpus dataclasses and Pydantic boundary schema.
  TASK 1.2: TXT and JSON parsers with speaker selection.
  TASK 1.3: Style-preserving normalization + redaction/masking experiment.
  TASK 1.4: Window construction and quality gates.
  TASK 1.5: Stylometric feature registry and tests.
  TASK 1.6: Encoder adapter interface (LUAR, mock, optional STAR).
  TASK 1.7: Scoring interfaces and report schema.
  TASK 1.8: Structured local CLI: compare --a ... --b ...
Done when:
  - CLI compares two public/synthetic corpus sets reliably.
  - Every model feature can be linked to tested preprocessing code.
  - Very short input produces INCONCLUSIVE, not fabricated confidence.

PHASE 2 — BUILD USER-FACING APPLICATION [MVP]
Objective: present the system to a nontechnical interviewer.
  TASK 2.1: FastAPI upload/preview, compare and report endpoints.
  TASK 2.2: Minimal Next.js UI and file upload flow.
  TASK 2.3: Speaker selection and quality preview.
  TASK 2.4: Report screen, uncertainty and limitations.
  TASK 2.5: Fully synthetic demo preset with predictable behavior.
  TASK 2.6: Local Docker environment and README quickstart.
Done when:
  - A live demo works without AWS credentials or paid APIs.
  - Example pairs and uncertain cases are easy to demonstrate.
  - API has documented error contracts and privacy controls.

PHASE 3 — RIGOROUS EXPERIMENTS + MODEL FUSION [V1]
Objective: deliver a research-quality performance story.
  TASK 3.1: Add STAR comparator.
  TASK 3.2: Train small fusion model and calibrator.
  TASK 3.3: Reproduce author/topic/length/domain breakdown matrix.
  TASK 3.4: Quantify abstention coverage and low-FAR behavior.
  TASK 3.5: Bootstrap author-level uncertainty estimates.
  TASK 3.6: Ablation study with predeclared primary metric.
  TASK 3.7: Export plots/tables and failure-mode report.
Done when:
  - Final evaluation distinguishes real style signal from topic shortcuts.
  - Report says exactly how model selection and calibration were performed.
  - No claims overstate what benchmark populations support.

PHASE 4 — PRODUCTIONIZED ASYNC PIPELINE [V1]
Objective: show independent distributed-systems engineering competence.
  TASK 4.1: TypeScript CDK S3 + DynamoDB + SQS/DLQ.
  TASK 4.2: Job state machine with conditional leases, idempotency keys.
  TASK 4.3: Worker consumer and bounded inference concurrency.
  TASK 4.4: Correct transient/permanent error classes and backoff.
  TASK 4.5: Cancellation, retention and deletion worker.
  TASK 4.6: Container build, ECS API/worker deployment or justified cheaper host.
  TASK 4.7: Graceful SIGTERM and crash/retry integration tests.
  TASK 4.8: CloudWatch and OTEL instrumentation, dashboards, cost alarms.
Done when:
  - End-to-end deployment is reproducible and demonstrably recoverable.
  - Duplicate messages cannot create duplicate active jobs/results.
  - Logs/traces contain no raw chat data.
  - Project can be shut down without surprise running-resource cost.

PHASE 5 — OPTIONAL DIFFERENTIATORS [V2]
Objective: go beyond standard student portfolio without scope explosion.
  OPTION A: Hard-negative contrastive fine-tuning with fair ablation.
  OPTION B: Cross-platform/domain-shift evaluation on appropriately licensed data.
  OPTION C: Topic masking and content-style disentanglement study.
  OPTION D: Incremental evidence accumulation for opt-in session data.
  OPTION E: Compare CPU/ECS vs managed SageMaker deployment with cost report.
  OPTION F: Search-based experiment explorer ONLY if OpenSearch adds value.
  OPTION G: Optional Bedrock explanation formatter grounded exclusively in
            computed aggregates; benchmark for hallucination and cost.
  OPTION H: A small C# .NET client or SDK for the public comparison API.
Do NOT add all options automatically. Choose 1-2 based on measured opportunity.


======================================================================
20A. RESEARCH-FIRST DELIVERY GATES + WORKBENCH BUILD ORDER (NEW IN V2)
======================================================================

MILESTONE R0 - DATA RIGHTS + BASELINE (must precede any public claim)
  [ ] Choose small vetted dataset and document rights decision.
  [ ] Build author/speaker integrity audit with failing test fixtures.
  [ ] Generate fixed same-author, random-negative, same-topic negative pairs.
  [ ] Evaluate char n-gram baseline and LUAR using exact same pairs.
  [ ] Save run manifest, pair counts, predictions and first real ROC curve.
  [ ] Write first one-page experiment note: hypothesis -> result -> decision.
  Exit: one command regenerates numbers from preapproved evaluation set.

MILESTONE R1 - INFERENCE INSPECTOR (before fancy deployment)
  [ ] Surface eligibility counts, windows and exclusion reason codes.
  [ ] Compare baseline/model raw scores with explicit scale labels.
  [ ] Show stylometric A/B quantitative comparison and interpretation caveat.
  [ ] Show model/checkpoint/revision, calibrator, data quality, warnings.
  [ ] Add real 'inconclusive' path for underpowered inputs.
  Exit: user can inspect exactly what was computed, not just a score.

MILESTONE R2 - EXPERIMENT REGISTRY / WORKBENCH
  [ ] Publish run cards with author count, metric version and status.
  [ ] Plot real ROC, PR and calibration with cohort prevalence and bin counts.
  [ ] Add failure slice filtering, run comparison and provenance drawer.
  [ ] Add sample-size sensitivity, base model vs fusion ablation.
  [ ] Add one annotated failure investigation based on real permitted data.
  Exit: skeptical evaluator can investigate failure and recreate figures.

MILESTONE R3 - SCIENTIFIC CLAIMS / EXTERNAL TEST
  [ ] Freeze model, threshold and primary metric before sealed evaluation.
  [ ] Author-grouped uncertainty and underpowered-slice warnings.
  [ ] Verify a second licensed/authorized domain and document shift.
  [ ] Publish limitations, score semantics, false-positive risks.
  Exit: no graph claims more than dataset evidence supports.

MILESTONE R4 - AWS ENGINEERING SHOWCASE (only after R0-R3 signal)
  [ ] Build asynchronous pipeline with S3/SQS/DDB and guarded ECS workers.
  [ ] Document deployment/cost decision vs local-first and cheaper hosts.
  [ ] Instrument queue delays, ingestion/error stages, model latency.
  [ ] Inject duplicates, timeouts, partial failures and deletion failures.
  [ ] Attach trace/metric screenshots and reproducible chaos test results.
  Exit: engineering and ML measurements substantiate implementation choices.

PRIORITY / SCOPE RULE
  Required high-value story: reliable data + real baselines + real inspector
  + real run comparison + real error analysis + clean tested architecture.
  Optional fancy story: training from scratch, huge Discord data, vector DB,
  managed GPUs, multi-tenant authentication, LLM explanations. Do not do these
  until requirements, accuracy and cost data justify them.

TICKETS AV-051 THROUGH AV-077 (append to existing 50)
  AV-051 Verified dataset registry with approval and rights fields.
  AV-052 Reddit replication source adapter + manifest integrity audit.
  AV-053 StyleEmbeddingData author/conversation parser + dedup audit.
  AV-054 ConvoKit corpus adapter, cross-community author grouping.
  AV-055 Discord triplets experimental parser + disjointness disclaimer.
  AV-056 Authorized Discord JSON local adapter + permission gate.
  AV-057 Train/val/test author assignment and leakage assert suite.
  AV-058 Negative-difficulty construction and locked challenge splits.
  AV-059 Author-cluster bootstrap with CI validity tests.
  AV-060 Fixed-threshold FPR/TPR, selective risk and prevalence metrics.
  AV-061 Validation-only calibration and underpowered-bin warnings.
  AV-062 Experiment artifact exporter with content hashes.
  AV-063 Research run catalog, immutable manifests and comparisons.
  AV-064 ROC/PR/reliability/score-distribution interactive charts.
  AV-065 Failure case index and filterable, redacted error explorer.
  AV-066 Feature registry metadata and side-by-side feature inspector.
  AV-067 Window-level embedding diagnostic/sensitivity view.
  AV-068 Inference data-quality and exclusion-reason provenance drawer.
  AV-069 Paired experiment ablation dashboard with uncertainty.
  AV-070 Positive prevalence display + score semantic warning component.
  AV-071 Threshold explorer clearly marked exploratory.
  AV-072 Run-to-run compatibility warning and config diff.
  AV-073 Privacy-safe public synthetic cases + protected private case access.
  AV-074 Research API response contract and snapshot/metric tests.
  AV-075 One-page rigorous experiment notes and ADR review gates.
  AV-076 Automated audit of no placeholder metrics in published reports.
  AV-077 End-to-end reproducibility script and external test checklist.

======================================================================
20B. AGENTIC AUDIT DELIVERY GATES AND IMPLEMENTATION BACKLOG (V3)
======================================================================

IMPORTANT SCOPE RULE: complete R0-R2 and trustworthy model artifacts BEFORE
building any agent. Do not let a chatbot hide unresolved classifier flaws.

MILESTONE A0 - DETERMINISTIC DIAGNOSTICS (NO LLM; MUST COME FIRST)
  [ ] Freeze evidence package and source/artifact ID schema (section 22B).
  [ ] Build read-only tools: run manifest, component scores, quality,
      split audit, calibration metadata, per-window sensitivity.
  [ ] Build static checklist and synthetic case preview.
  [ ] Implement independent artifact/numeric/citation validator.
  [ ] Run all tools without model provider credentials, save result hashes.
  Exit: auditor groundwork useful even if LLM calls are switched off.

MILESTONE A1 - GROUNDED SINGLE-AGENT INTERPRETATION
  [ ] Provider-neutral LLM interface and versioned prompt/tool definitions.
  [ ] One tool-using agent constrained by a typed state machine.
  [ ] Audit 1 sample case, cite exact tool IDs and note limits/contradictions.
  [ ] User-facing trace and tool-event inspector; privacy-safe export.
  [ ] Hard budgets, cancel, retries and malformed-tool-response handling.
  [ ] Demonstrate rejection of fabricated numerical claims by validator.
  Exit: agent creates no uncheckable numeric claims in chosen demo tests.

MILESTONE A2 - BOUNDED EXPERIMENTS AND ADVERSARIAL AUDITING
  [ ] Add allowlisted topic-mask, n-gram/function-word and window-bootstrap
      tests; each has approved arguments and known statistical caveats.
  [ ] Implement hypothesis -> test -> recorded result -> validated finding.
  [ ] Human approval for larger experiments, explicit duration/cost ceilings.
  [ ] Deny access to holdout truth and any unapproved dataset/case.
  [ ] Add planted-flaw cases, clean controls and adversarial inputs.
  Exit: evidence-linked diagnostic results can be replayed independently.

MILESTONE A3 - AGENT AUDIT BENCHMARK
  [ ] Compare B0 (rules), B1 (LLM only), B2 (tool agent), B3 (skeptical
      review), B4 (validated), and optional B5 (multi-agent).
  [ ] Publish measured recall, false alarms, evidence integrity and cost.
  [ ] Freeze a blinded set of unseen scenario families and one negative result.
  [ ] Add an interactive error/failure explorer for the AUDITOR itself.
  Exit: can state whether tools and multiple agents actually improve outcomes.

MILESTONE A4 - AWS/OPERATIONS (OPTIONAL)
  [ ] Isolated SQS audit worker and persistent state; no coupling to scorer.
  [ ] Scoped DynamoDB AuditJobs, encrypted TTL S3, idempotent event lifecycle.
  [ ] OTEL traces with safe annotations and provider cost/latency dashboards.
  [ ] Resilience tests, rate limit, deletion sweeper and budget guardrails.
  Exit: measurable value for cloud orchestration beyond local prototype.

TICKETS AV-078 THROUGH AV-106
  AV-078 Canonical immutable AuditEvidenceBundle v1 with schema validation.
  AV-079 Artifact-scoped authorization and public/private evidence policies.
  AV-080 Tool registry: typed I/O, allowlist and permission middleware.
  AV-081 Dataset manifest, author split and provenance read-only tools.
  AV-082 Model architecture, checkpoint revision and component-score readers.
  AV-083 Window-level score-variance and calibrated-score inspection tools.
  AV-084 Calibration reliability and compatible-run comparison diagnostics.
  AV-085 Topic/keyword masking deterministic ablation and warning metadata.
  AV-086 Function-word / character n-gram alternative scoring diagnostics.
  AV-087 Fixed-seed bootstrap/sample-size sensitivity test runner.
  AV-088 Deterministic independent claim/citation/numeric validator.
  AV-089 No-LLM audit checklist and machine-readable report baseline.
  AV-090 Single-agent provider-neutral coordinator with a step budget.
  AV-091 Experiment approval gates, safe sandboxing and cancellation logic.
  AV-092 Audit job state store, idempotency and versioned trace event schema.
  AV-093 Agent prompt/tool revision registry and replay manifest.
  AV-094 Audit investigation timeline / tool inspector UI.
  AV-095 Supported/contradicted/unknown findings and report export UX.
  AV-096 Flaw-injection fixture generator with adjudicated gold metadata.
  AV-097 Clean control and misleading-metric fixture suite.
  AV-098 Independent agent-benchmark runner with blinded scenario splits.
  AV-099 Benchmark metrics: flaw detection, false alarms and evidence validity.
  AV-100 Tool-free vs tool-using vs skeptical-role ablation experiment.
  AV-101 Optional specialist multi-agent graph with measured ROI gate.
  AV-102 Prompt injection / tool tampering / data exfiltration security suite.
  AV-103 Hosted tracing and provider data-governance review.
  AV-104 OTEL provider cost, latency, retries and tool error metrics.
  AV-105 Optional SQS/DynamoDB/ECS audit job execution and cleanup.
  AV-106 Public synthetic agent demo and technical case study.

======================================================================
21. DETAILED ENGINEERING BACKLOG / TICKET IDEAS
======================================================================

EPIC A — DATA & PREPROCESSING
  AV-001 Define canonical messages, corpora, dataset manifests.
  AV-002 TXT parser with robust Unicode handling and speaker selection.
  AV-003 JSON chat parser and export schema auto-detection.
  AV-004 Preprocessing version registry and style-preserving transform.
  AV-005 Masked-input comparator and PII token rules.
  AV-006 Copy/forward/quote detection and diagnostics.
  AV-007 Windowing/chunk selection with coverage report.
  AV-008 Corpus quality gates, language detection and abstention reasons.

EPIC B — MODELING
  AV-009 TF-IDF char n-gram baseline.
  AV-010 Stylometric feature registry + unit tests.
  AV-011 LUAR adapter and reproducibility manifest.
  AV-012 STAR adapter with model-specific pooling tests.
  AV-013 Similarity aggregation and score normalization tests.
  AV-014 Fusion classifier, grouped validation and calibration pipeline.
  AV-015 Inconclusive thresholds and evidence/quality categorization.
  AV-016 Model registry and score-version backward compatibility.

EPIC C — RESEARCH
  AV-017 Author-disjoint dataset splitter with leakage assertions.
  AV-018 Same/different-author pair generator.
  AV-019 Topic-controlled/hard-negative pair builder.
  AV-020 Metrics CLI: ROC/PR/TAR@FAR/Brier/ECE.
  AV-021 Length/platform/language stratified benchmark reports.
  AV-022 Cluster bootstrap and uncertainty interval generator.
  AV-023 Ablation runner with fixed configs and seeds.
  AV-024 Research report, dataset cards and model card.

EPIC D — API/WEB
  AV-025 FastAPI health, metadata and preview routes.
  AV-026 Comparison request, quality validation and response schema.
  AV-027 React/Next.js upload view and speaker selector.
  AV-028 Job status and comparison result page.
  AV-029 Synthetic demo datasets and guided demo route.
  AV-030 Downloadable report and user-controlled deletion.

EPIC E — AWS/INFRASTRUCTURE
  AV-031 CDK S3 uploads/results with lifecycle and IAM.
  AV-032 CDK DynamoDB jobs and conditional updates.
  AV-033 CDK SQS + DLQ + worker concurrency configuration.
  AV-034 Async queue worker and lease/state handling.
  AV-035 Mixed-batch partial failure and idempotency controls.
  AV-036 Timeouts, backoff/retry classification, terminal outcomes.
  AV-037 ECS deployment, container drain/shutdown behavior.
  AV-038 Expiration and deletion sweeper, cleanup audit.

EPIC F — OPERATIONS/SECURITY
  AV-039 OTEL counters and stage durations on success AND failure.
  AV-040 CloudWatch dashboard and DLQ/queue-age alerts.
  AV-041 Job content redaction in logs/traces, automated tests.
  AV-042 Session-level auth/authorization and presigned URL hardening.
  AV-043 Security scanning, resource caps and cost budget.
  AV-044 LocalStack integration tests and failure injection harness.
  AV-045 CI pipeline, deterministic regression and pinned artifacts.
  AV-046 Deployment/incident/deletion runbooks.

EPIC G — PRESENTATION
  AV-047 Architecture diagram and decisions (including rejected technologies).
  AV-048 3-5 minute product/demo script.
  AV-049 Benchmark + engineering performance charts.
  AV-050 Hiring-facing one-page case study and repository README.

======================================================================
22. EXPERIMENT TRACKING, MODEL VERSIONING, REPRODUCIBILITY
======================================================================

22.1. Experiment manifest fields
  run_id; git_sha; dataset_manifest_sha; split_seed; model_revision;
  tokenizer_revision; preprocess_version; window_strategy;
  feature_set_version; calibration_method; operating_threshold;
  dependency_lock_hash; host_info; run_timestamp.

22.2. Store every serious experiment's
  - Configuration file.
  - Training/validation/test author and pair counts.
  - Aggregate predictions plus anonymized pair IDs if permissible.
  - Metrics by major difficulty slice and calibration plots.
  - Duration, memory, model inference count and approximate cost.
  - Clear conclusion and next decision.

22.3. Model promotion policy
  - Candidate beats baseline on predeclared primary objective or provides a
    justified accuracy-latency/cost/privacy tradeoff.
  - Calibration remains acceptable across intended input conditions.
  - Error analysis does not reveal a severe shortcut failure.
  - Provenance pinned; release notes and rollback path prepared.
  - Never silently replace historical model results with new model outputs.


======================================================================
22A. ARTIFACTS, PROVENANCE, SCIENTIFIC INTEGRITY (NEW IN V2)
======================================================================

22A.1. Workbench-compatible output layout
  artifacts/
    registry/runs.jsonl                 # selected public run summaries
    runs/<run_id>/
      manifest.json                     # immutable configuration/lineage
      metrics.json                      # aggregate, CI, denominators
      curves.json                       # ROC, PR, reliability, risk coverage
      slices.json                       # cohort metrics and evidence flags
      predictions.parquet               # LOCAL/RESTRICTED; no public raw text
      failure_cases_public.json         # synthetic/rights-cleared case IDs
      features_summary.parquet          # derived aggregate features
      model_card_snapshot.md
      report.html                       # auto-generated research report
      checksums.sha256                  # exact artifact reproducibility
  experiments/notes/<run_id>.md         # hypothesis, findings, decisions
  experiments/configs/<run_name>.yaml
  scripts/verify_artifact_consistency.py
  scripts/reproduce_report.py
  Restricted files should be stored outside public static web roots, in
  separate access-controlled paths even when they contain no raw messages.

22A.2. Required manifest keys (extending section 22.1)
  experiment_id, hypothesis_id, generated_at_utc, git_sha, dirty_tree,
  docker_image_digest, python_version, torch_version, hardware_summary,
  dataset_source, dataset_version, source_rights_decision_id,
  raw_data_hash_or_approved_fingerprint, author_assignment_hash,
  pair_sampler_version, pair_manifest_hash, split_manifest_hash,
  group_bootstrap_config, seed, training_author_count, val_author_count,
  test_author_count, test_pair_count, preproc_revision, feature_revision,
  encoder_revision_and_weight_hash, thresholds_and_selection_split,
  calibration_population, positive_prevalence, inference_timing_procedure,
  metric_definition_version, code_artifact_hash, artifact_schema_version.
  Publish values only where privacy rights allow; record restricted fields
  in a protected manifest and a sanitized public representation.

22A.3. Run categories and release policy
  EXPLORE: many trial runs; never marketed as external generalization.
  VALIDATE: fixed split, used for tuning and threshold selection.
  SEALED_TEST: final confirmation, performed only after model locked.
  EXTERNAL_TEST: independent domain with documented overlap/permission audit.
  DEMO_FIXTURE: synthetic demonstration; NEVER mixed with headline KPIs.
  Add a visible watermark/category label for every UI run.

22A.4. Metrics metadata record
  metric_id; human_title; direction; numerator; denominator;
  statistical_unit; slice; threshold_source; score_semantics; ci_lower;
  ci_upper; estimation_method; n_authors; n_pairs; source_artifact_hash;
  defined_at; warnings; result_status=[ok|insufficient|unavailable].
  Avoid silently dropping zero denominator rows. Label as not estimable.
  Ensure plotted curve points derive from the exact same predictions as KPI.

22A.5. JSON report example (schematic, not a fabricated observation)
  {
    "schema_version": "2",
    "run_id": "<immutable-id>",
    "run_type": "SEALED_TEST",
    "dataset_version": "<version>",
    "split_hash": "<sha256>",
    "metric": {
      "id": "tpr_at_fpr_0p01_hard_negative",
      "value": null,
      "status": "insufficient",
      "n_distinct_authors": 0,
      "n_pairs": 0,
      "reason": "example schema only; real run would populate counts"
    },
    "provenance": {"git_sha": "<sha>", "model_hash": "<sha>"}
  }
  This deliberately contains no made-up performance claim.

22A.6. Verification scripts and test layers
  UNIT: tokenizer/windowing, typo/emoji features, n-gram vectorization,
    score normalization, denominator/CI calculations, threshold semantics.
  PROPERTY: no author overlap; symmetry where scoring is symmetric;
    shuffling windows cannot affect order-invariant aggregation;
    message deletion affects exactly permitted derived artifacts.
  INTEGRATION: model adapters produce pinned shape/dtype, CPU/GPU parity
    within tolerance; embedding cache respects preprocessing revisions.
  E2E: ingest authorized synthetic export -> report -> inspection -> delete.
  SECURITY: private report cannot be read with another session's identifier.
  METRIC CONSISTENCY: chart data and KPI recompute from same pair predictions.
  REPRODUCTION: CI smoke for synthetic and manual full benchmark by command.
  RESILIENCE: worker retry, queue poison messages, expired presigned links.

22A.7. 'Does not look vibe coded' code and portfolio checklist
  - Every subsystem has one reason to exist, measurable acceptance criteria.
  - Short clear packages; no unused generic interfaces/abstractions.
  - Document why baseline/fusion models were selected OR rejected.
  - Explain CPU vs GPU performance and failure mode under out-of-memory.
  - Show test coverage on meaningful critical logic, not vanity percent.
  - Git history: scoped commits, reviewer-style PR notes, issue-linked fixes.
  - ADRs for data rights, model family, metric definition and hosting choice.
  - Make one intentionally failing synthetic split/leakage test visible.
  - Show a real bug found and corrected, with regression test and explanation.
  - Reproduce results locally with an explicit run command and fixed inputs.
  - Publish negative results and surprising changes under hard negatives.
  - No pseudo-scientific confidence meters; no arbitrary 0.87 probability.
  - No fake user testimonials, '99.9% accuracy', or hand-wavy claims.
  - Never insert confidential prior-employer architecture or identifiers.

22A.8. Recommended docs every serious ML repository should have
  README.md: concise demo, what is novel, real benchmark table, quickstart.
  docs/methodology.md: source rights, author split, negatives, metrics.
  docs/evaluation_protocol.md: predeclared objective and threshold policy.
  docs/models/<model>.md: checkpoints, runtime and failure profile.
  docs/dataset_cards/<dataset>.md: provenance, limitations and permissions.
  docs/architecture.md: components and omitted services and costs.
  docs/decisions/ADR-*.md: honest design changes with evidence.
  docs/failure_analysis.md: non-identifying, reproducible FP/FN classes.
  docs/privacy_and_security.md: threat model, input deletion and access.
  docs/benchmark_reproduction.md: exact commands + hardware requirements.
  docs/demo_runbook.md: local-only demo with consent-safe fixtures.
  docs/changelog.md: revisions to model/threshold/experimental claims.

22A.9. 3-minute technical walkthrough script skeleton
  0:00-0:30: purpose, limits, why stylometry is nontrivial.
  0:30-1:10: baseline-vs-embedding-vs-fusion on sealed author-disjoint data.
  1:10-1:40: same-topic hard negative failure and ablation decision.
  1:40-2:10: inspect individual case with actual window/features/provenance.
  2:10-2:40: demonstrate test, run IDs and reproducibility command.
  2:40-3:00: show operational instrumentation + what you intentionally omitted.
  Don't recite AWS service names; show measured engineering judgment.

======================================================================
22B. AUDIT EVIDENCE PACKAGES, TOOL SCHEMAS AND CLAIM VALIDATION (V3)
======================================================================

22B.1. Immutable evidence package (JSON; illustrative schema, not data)
  {
    "schema_version": "audit-evidence.v1",
    "bundle_id": "opaque-id", "bundle_sha256": "content-digest",
    "target": {"kind": "comparison|run", "id": "opaque-id"},
    "scope": {"authorized_dataset_ids": [], "permissions": []},
    "lineage": {"run_id": "...", "model_revision": "...",
                "preprocessing_revision": "...", "metrics_version": "...",
                "calibration_id": "...", "dataset_manifest_hash": "..."},
    "quality": {"eligible_messages_a": null, "eligible_messages_b": null,
                "excluded_reason_counts": {}, "warnings": []},
    "scores": {"components": [], "calibrated_output": null},
    "diagnostic_artifact_ids": [],
    "privacy_level": "derived-aggregates-only",
    "captured_at": "ISO-8601", "retention_deadline": "ISO-8601"
  }
  - Nulls signal absent evidence; do not backfill missing numbers via LLM.
  - Bundle hash must use canonical serialized content excluding own hash.
  - Model artifact and tokenizer revisions pin exact trusted files/digests.
  - "Confidence" of LLM prose never overwrites model calibration metadata.

22B.2. Read-only tool catalog (typed Pydantic schemas, server authorization)
  get_model_architecture(model_id) -> ModelArchitectureSummary
  get_training_manifest(model_id) -> ModelTrainingManifest
  inspect_embeddings(case_id, options) -> EmbeddingDiagnostics
  get_feature_attributions(case_id, method) -> AttributionSummary
  compare_component_predictions(case_id) -> ComponentScores
  inspect_data_quality(case_id) -> InputQualitySummary
  inspect_split_leakage(run_id) -> LeakageAuditResult
  inspect_calibration(run_id) -> CalibrationDiagnostics
  compare_experiment_runs(run_a, run_b) -> RunComparison
  evaluate_slice(run_id, slice_id) -> SlicedMetrics
  run_topic_mask_ablation(case_id, predefined_mask_id) -> AblationResult
  run_window_bootstrap(case_id, fixed_seed, n_repeats) -> BootstrapResult
  get_case_window_scores(case_id) -> WindowScores
  Tool contracts MUST specify: version, input schema, output schema, permitted
  privacy roles, CPU/memory/time budget, deterministic seed/tolerances,
  allowed object references, known methodological caveats, caching policy.
  Every result includes source_artifact_ids, status, units, n_observations,
  warnings, method_version, tool_version, elapsed_ms and result_digest.
  An unexecuted tool has status NOT_RUN, not an invented empty result.

22B.3. Diagnostic method validity requirements
  - Embedding scatterplots are exploratory, not proof of identity.
  - SHAP/attributions are descriptions of model behavior with assumptions,
    NOT causal explanations of author identity or weight semantics.
  - Topic masking alters the distribution; a change suggests a possible
    shortcut, requiring controlled cross-topic benchmarks for corroboration.
  - Repeated message windows are dependent; sample-level bootstrap is NOT a
    replacement for author-cluster uncertainty in population conclusions.
  - Cannot measure agent accuracy using its own self-assigned confidence.
  - No baseline / experiment comparability if data splits or metrics differ.

22B.4. Investigation report evidence contract
  finding_id: globally unique within audit
  finding_type: {metric_misuse, leakage, topic_confound, distribution_shift,
                 instability, unsupported_claim, calibration_issue, other}
  statement: concise language with bounded interpretation
  status: SUPPORTED | CONTRADICTED | HYPOTHESIS | INSUFFICIENT_EVIDENCE
  artifact_refs: exact bundle/result IDs, versions and validated paths
  tests: tests executed (never merely proposed), with provenance and limits
  model_impact: possible risk category, NEVER unvalidated probability delta
  validator: independent schema/math/evidence checker result
  caveats: negative evidence, alternate explanations, unknowns
  recommendations: ranked next tests, with required permissions and budget
  Differentiate a model finding vs an auditor finding. The validator can
  verify that a cited tool returned a number, not that causal interpretation
  is established; semantic adjudication is handled in the research benchmark.

22B.5. Prompt/trace/replay manifest
  audit_id, target_digest, scope_digest, orchestrator_version,
  prompt_template_hash, tool_registry_hash, provider, provider_model_id,
  provider_config, seed_if_supported, max_steps, token_budget, cost_budget,
  allowed_tool_set, executed_event_ids, immutable_tool_result_hashes,
  prompt_privacy_mode, validator_version, created/finished_at,
  complete|partial|failed|cancelled status, total cost estimates.
  - Replay deterministically stored tool actions with pinned tool versions.
  - Replaying an LLM's exact generation may not be deterministic even with
    a fixed seed; compare structured findings and outcome metrics instead.
  - Audited report can be regenerated from snapshot/tool outputs without
    needing live access to users' expired uploads (if consented artifacts
    permit retention); otherwise mark replay unavailable due to deletion.

22B.6. Code/repository additions (recommended)
  backend/app/audit/{coordinator,agents,schemas,tools,validator,policy}.py
  backend/app/audit/providers/{interface,bedrock,openai,local}.py
  backend/app/audit/experiments/{ablation,bootstrap,runner}.py
  backend/app/audit/benchmarks/{fixtures,scorer,metrics}.py
  backend/tests/audit/{test_tools,test_validator,test_policy}.py
  backend/tests/security/{test_prompt_injection,test_tool_permissions}.py
  web/app/research/audits/[id]/page.tsx
  docs/AUDIT_EVIDENCE_CONTRACT.md
  docs/AGENT_AUDIT_BENCHMARK.md
  docs/AGENT_SECURITY_AND_DATA_FLOW.md
  docs/ADR-016-agent-vs-rule-baseline.md

======================================================================
23. CLOUD COST AND SCOPE CONTROL
======================================================================

23.1. Cost principles
  - Benchmark locally before paying for cloud training/inference.
  - Do not host OpenSearch/Neptune just for resumelike keyword matching.
  - ECS and managed inference can incur idle charges; design shutdown scripts.
  - Add budgets and billing alerts BEFORE deploying paid services.
  - Keep benchmark and demo workloads segregated.
  - Use S3 lifecycle to limit retained object storage; deletion on request
    remains separate and more immediate than lifecycle expiration.
  - Avoid shipping all user text to paid LLM APIs.

23.2. Expense gates
  GATE 1: local CLI baseline passes -> no cloud necessary.
  GATE 2: local web demo passes -> consider ephemeral deployment.
  GATE 3: async workflow clearly necessary -> SQS/DDB/S3/ECS.
  GATE 4: measured sustained inference load -> managed GPU/SageMaker review.
  GATE 5: demonstrable retrieval workload -> OpenSearch review.
  - Record measured cost for each gate; do not invent a fixed budget without
    checking current AWS region prices and account-specific free usage.

======================================================================
24. RISK REGISTER
======================================================================

R1. Topic shortcut / inflated offline performance
  Severity: CRITICAL | Response: hard negatives, author-disjoint splits,
  domain evaluations, content-masked ablation, error analysis.

R2. Scarcity of ethically reusable informal chat datasets
  Severity: HIGH | Response: transparent benchmark domain limits;
  properly consented pilot; do not pretend fanfiction results equal chat results.

R3. Miscalibrated interpretation of model score
  Severity: CRITICAL | Response: explicit score semantics, calibrated held-out
  evaluation, prevalence discussion, abstention and conservative language.

R4. Privacy breach from private chat uploads
  Severity: CRITICAL | Response: local-first, strong IAM, encryption,
  automatic deletion, ownership checks and zero raw-text telemetry.

R5. Scope creep from stacking too many AWS technologies
  Severity: HIGH | Response: staged adoption criteria and quantified ROI.

R6. Cloud spend or resource leaks
  Severity: MEDIUM-HIGH | Response: teardown scripts, billing alarms, TTL,
  low-scale deployments, no always-on unused GPU/search clusters.

R7. Model downloads or custom remote code introduce security risk
  Severity: HIGH | Response: inspect code, pin revisions, hash artifacts,
  isolate execution and use verified dependencies.

R8. Non-repeatable model benchmarks
  Severity: HIGH | Response: seeds, lockfiles, manifests, author-group splits,
  tagged releases and saved aggregate metrics.

R9. Wrongful identification and misuse by third parties
  Severity: CRITICAL | Response: no account discovery, no identity claims,
  limits on public analysis, consent, clear disclaimers and manual review.

R10. Async pipeline produces duplicated results or lost jobs
  Severity: HIGH | Response: idempotency, fencing/leases, conditional updates,
  per-message outcomes, durable writes then acknowledge, failure injection.

R11. Unexpected format parsing mixes participants
  Severity: HIGH | Response: preview/selection, strict parser fixtures,
  never silently combine other speakers' messages.

R12. Model only supports certain languages/platforms
  Severity: MEDIUM-HIGH | Response: scope statement, language gate,
  cross-domain tests, OOD/inconclusive outcomes.

======================================================================
25. DEMO AND INTERVIEW STRATEGY
======================================================================

25.1. Five-minute walkthrough
  0:00–0:45: Explain authorship verification and why topic bias matters.
  0:45–1:30: Upload two synthetic demo corpora; select authors.
  1:30–2:15: Examine quality gates and similarity report.
  2:15–3:15: Show benchmark with random imposters vs same-topic hard negatives.
  3:15–4:10: Show one engineering failure test (e.g. forced worker crash,
              queue retry and idempotent recovery) and dashboard.
  4:10–5:00: Explain tradeoffs, measured limitations and next experiments.

25.2. Three must-have screenshots/figures
  - Professional results report with uncertainty and interpretable factors.
  - Model comparison table/graph on hard vs easy negatives.
  - OPTIONAL AGENT DEMO: sanitized audit trace with a specific tool call,
    artifact-backed finding, rejected unsupported claim and one clean control.
  - Architecture + CloudWatch operational trace with no sensitive text.

25.3. Engineering decisions worth articulating
  - Why not just ask an LLM "same writer?" (noisy, costly, not calibrated).
  - Why not compare generic sentence embeddings? (topic semantics dominates).
  - Why build character n-gram baseline? (cheap, testable sanity benchmark).
  - Why author-disjoint split? (prevent shortcut from known authors).
  - Why deterministic fusion before complex fine-tuning? (simplicity/ROI).
  - Why a job queue? (bound HTTP duration and processing spikes).
  - Why no Neptune/OpenSearch in MVP? (no corresponding required query).
  - Why SQS partial retries? (one failed comparison shouldn't affect others).
  - Why no raw-text logging? (privacy and data minimization).
  - Why an "inconclusive" class? (honest representation of uncertainty).

25.4. What to quantify on the resume (after measuring!)
  - "Evaluated N independent authors / M document pairs under author-disjoint,
     topic-controlled splits; improved [chosen metric] by X vs baseline."
  - "Reduced false matches at a predefined operating threshold by X while
     maintaining Y coverage." (ONLY if results support this.)
  - "Reduced inference p95 by X through batching and caching." (if measured.)
  - "Built SQS/DynamoDB/S3-backed async analysis with idempotent recovery,
     safe per-job retries and OTEL observability." (when shipped.)
  - "Validated resilience using N failure-injection scenarios." (when tested.)
  - "Built a tool-using ML audit agent; detected X/Y planted fault cases
     at Z false-alarm rate vs deterministic checks, with evidence validation
     and measured inference cost." (ONLY after independent measured results.)
  Never quote speculative performance, artificial percentages or dataset size.

25.5. Distinctive portfolio angle
  - Make the RESEARCH honest and the ENGINEERING boringly reliable.
  - A rigorous failure-mode writeup can be more impressive than a high score.
  - Document one rejected idea, the benchmark disproving it and the revised
    design; strong engineering judgment matters more than feature count.
  - Position as applied ML + production infrastructure, not a magical
    account-identity detector.

======================================================================
26. PRIORITY SHORTLIST: MAXIMUM SIGNAL PER UNIT OF WORK
======================================================================

If time is limited, do these first, in this exact order:
  1. Author-disjoint reproducible data/evaluation split.
  2. Character n-gram TF-IDF baseline.
  3. LUAR embedding comparator.
  4. Same-topic hard-negative benchmark + length breakdown.
  5. Robust text parser with speaker isolation.
  6. FastAPI comparison API and simple Next.js demo.
  7. Stylometric feature analysis and interpretable report.
  8. Calibration/abstention and honest uncertainty display.
  9. SQS/DynamoDB/S3 async worker, idempotency and controlled retries.
 10. OTEL dashboard, one forced-crash recovery demo, CDK deployment.

AGENT EXTENSION (after core model/workbench milestones; not a shortcut):
 11. Immutable evidence bundle + deterministic diagnostic/checklist runner.
 12. Independent claim validator and traceable tool-result explorer.
 13. One bounded LLM auditor with secure typed tools and privacy controls.
 14. Seeded flaw/clean-control benchmark and B0-vs-agent evaluation.
 15. Only then consider specialized multi-agent reasoning and async AWS.

After these, choose ONE differentiator:
  A. An unusually strong topic-robust ML experiment; OR
  B. An unusually strong reliability/throughput/cost study; OR
  C. An unusually strong privacy-preserving local deployment.

Avoid a shotgun approach in which every cloud product gets a checkbox but none
has defensible measurable value.

======================================================================
27. RECOMMENDED INITIAL ARCHITECTURE DECISIONS (ADRs)
======================================================================

ADR-001: Task is pairwise authorship verification, not named identity search.
ADR-002: Author-disjoint, topic-controlled benchmark is acceptance criterion.
ADR-003: Python FastAPI is system-of-record backend.
ADR-004: PyTorch model inference starts local; SageMaker is optional later.
ADR-005: TF-IDF baseline stays in the system even after neural models arrive.
ADR-006: Score always identifies calibration population and model version.
ADR-007: Short/incompatible inputs abstain.
ADR-008: Input parsing maintains speaker isolation and style-preserving view.
ADR-009: Raw user text is never default-retained or logged.
ADR-010: AWS async services adopted only after local workflow is validated.
ADR-011: SQS processing requires idempotency and partial batch outcomes.
ADR-012: DynamoDB metadata is small; S3 holds ephemeral artifacts.
ADR-013: OpenSearch and Neptune excluded until backed by actual use case.
ADR-014: LLMs cannot be unvalidated judges of shared authorship.
ADR-015: Benchmark results and limitations shipped with every model release.
ADR-016: Agentic auditing is separated from statistical verification; the
         authorship score and decision policy are immutable during an audit.
ADR-017: Single-agent + deterministic tools first; multi-agent only after
         independent benchmark shows improvement over simpler approaches.
ADR-018: Typed allowlisted tools, scoped access and deterministic validation;
         no LLM-generated arbitrary Python/shell or unrestricted filesystem.
ADR-019: Private raw message text excluded from LLM contexts/traces by default;
         provider calls require explicit data-governance decision.
ADR-020: Agent benchmark includes planted defects AND clean controls and
         reports false alarms, evidential validity, cost and latency.
ADR-021: All numeric/lineage claims require exact artifact references;
         unsupported conclusions must remain hypotheses.
ADR-022: Experiments involving sealed evaluation sets require controlled
         access and cannot optimize against final test labels.

======================================================================
28. OPEN QUESTIONS TO ANSWER WITH EXPERIMENTS, NOT GUESSES
======================================================================

  - What minimum message/token length gives useful discrimination?
  - Does LUAR materially outperform character n-grams on same-topic negatives?
  - Does STAR add independent signal or mostly correlate with LUAR?
  - Can stylometry improve low-FAR detection without increasing false matches?
  - Does masking named entities and hyperlinks reduce domain shortcuts?
  - Is logistic regression enough for a calibrated fusion model?
  - How often should the system abstain to preserve trustworthiness?
  - What is the effect of splitting by conversation versus by message?
  - How severely do results change between Reddit-like and chat-like text?
  - How much model drift appears when one writer changes audience/register?
  - Is a locally hosted CPU encoder practical for a small web demo?
  - At what usage would AWS queued inference become cheaper/more reliable?
  - Which observability dimensions have meaningful operational value?
  - Do users actually benefit from a separate LLM explanation step?
  - Can tool-using agents detect statistical flaws missed by rules alone?
  - How frequently does the agent flag defects in valid clean-control cases?
  - Does skeptical review reduce false positives more than it adds cost?
  - Are multi-agent handoffs better than a simpler single-agent tool loop?
  - Can a claim validator reliably reject fabricated/misquoted tool outputs?
  - Can an audit operate entirely on derived signals without private text?
  - How often do perturbation-based diagnostics invite false causal claims?

======================================================================
29. PUBLIC REFERENCES / STARTING POINTS
======================================================================

Research/model links (checked for existence November 23, 2026):
  LUAR model:
    https://huggingface.co/rrivera1849/LUAR-MUD
  STAR model:
    https://huggingface.co/AIDA-UPM/star
  STAR paper/research:
    https://www.sciencedirect.com/science/article/pii/S095070512400501X
  PAN 2020 Authorship Verification dataset:
    https://zenodo.org/records/3716403
  PAN shared-task datasets:
    https://pan.webis.de/data.html
  Style Text Embedding Benchmark:
    https://github.com/rrivera1849/STEB
  2026 hardness-stratified authorship benchmark paper:
    https://aclanthology.org/2026.findings-aacl.53/
  AWS SageMaker inference deployment options:
    https://docs.aws.amazon.com/sagemaker/latest/dg/deploy-model-options.html
  AWS SageMaker asynchronous inference:
    https://docs.aws.amazon.com/sagemaker/latest/dg/async-inference.html
  AWS SageMaker inference cost guidance:
    https://docs.aws.amazon.com/sagemaker/latest/dg/inference-cost-optimization.html

Reference caveats:
  - Published datasets may have multiple revisions and separate licenses.
  - STAR's model page does not substitute for full license and usage review.
  - PAN 2020 uses a different experimental setup from a novel-person,
    real-world chat comparison; explicitly rebuild suitable splits.
  - Check checkpoint-specific inference instructions instead of assuming
    generic embeddings model APIs or sentence pooling.
  - Research results should be replicated before making portfolio claims.


======================================================================
29A. CONCRETE DATASET / POLICY REFERENCE INDEX (NEW IN V2)
======================================================================

Authors and labels matter more than raw rows. The following values describe
upstream source releases, NOT experiments completed for TextStyle:

  Reddit emoji/stylometry replication (2026, latest verified version):
    https://zenodo.org/records/21804019
    v2 page with detailed summary and 4,697 authors / 1,023,826 comments:
    https://zenodo.org/records/21157045
    Researchers provide code, selected derived data, feature definitions and
    methods. Independently verify licensing and permitted downstream use.

  Reddit conversations with author/conversation/subreddit fields:
    https://huggingface.co/datasets/AnnaWegmann/StyleEmbeddingData
    300k published labeled examples; count unique originals when building pairs.

  ConvoKit subreddit conversational corpora:
    https://convokit.cornell.edu/documentation/subreddit.html
    Speaker ID, conversation ID, reply_to, timestamps and text available.
    Check source corpus terms and known completeness/duplicate issues.

  Discord authorship triplets:
    https://huggingface.co/datasets/trentmkelly/authorship-attribution-data
    1,000,000 triplets, each 10 + 10 + 10 messages; no author-disjoint claim.

  Discord/Reddit/blog binary authorship comparisons:
    https://huggingface.co/datasets/trentmkelly/authorship-attribution-binary
    291,648 Discord, 190,308 Reddit, 121,350 blog pairs per dataset card.
    Blog source license is reported unknown; author-overlap status needs audit.

  Discord Unveiled (reference for scale, NOT default project data):
    https://huggingface.co/datasets/fvdfs41/Discord-Unveiled
    Very large, sensitive, and not automatically fit for training/evaluation.

  Discord Developer Policy (review before using exported API content):
    https://support-dev.discord.com/hc/en-us/articles/8563934450327-Discord-Developer-Policy
    ML training on API-obtained message content requires express permission.
    Do not treat third-party hosting labels as a substitute for policy review.

  PAN authorship verification benchmark and LUAR/STAR remain in section 29.

======================================================================
29B. AGENT ORCHESTRATION / SECURITY REFERENCE INDEX (V3)
======================================================================

  LangGraph overview (durable orchestration, streaming and human approval):
    https://docs.langchain.com/oss/python/langgraph/overview

  OpenAI Agents SDK (Python; tools, handoffs, run lifecycle):
    https://openai.github.io/openai-agents-python/

  OpenAI Agents SDK tracing (review network export/data capture defaults):
    https://openai.github.io/openai-agents-python/tracing/

  Amazon Bedrock Agents action groups (OPTIONAL alternative to self-hosted
  Python tool orchestration; evaluate separately against engineering need):
    https://docs.aws.amazon.com/bedrock/latest/userguide/agents-action-create.html

  OWASP LLM prompt injection prevention:
    https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html

  OWASP AI agent security:
    https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html

  These references were checked November 23, 2026. Validate current versions,
  provider retention/tracing behavior and cloud pricing when implementing.
  Their presence does not justify selecting every framework or paid service.

======================================================================
30. FINAL PROJECT DEFINITION
======================================================================

Build a privacy-conscious, independently developed authorship-verification
application that compares two authorized conversational corpora using
pretrained style embeddings, conventional stylometry and a scientifically
validated combination. Make its limitations visible: topic confounds,
insufficient writing, domain shift, false-match risk and calibration assumptions.

Deliver the core work as THREE equally strong artifacts, then a fourth,
independently evaluated extension:
  (1) A reproducible ML paper-style benchmark answering a real empirical
      question about short-message authorship verification; and
  (2) An INTERACTIVE, TRACEABLE ML Research Workbench that lets skeptics drill
      into model components, data sufficiency, error slices, ablations,
      threshold/calibration diagnostics and reproducible case evidence; and
  (3) A tested, observable, optionally cloud-deployed software system that
      demonstrates reliable ingestion, processing, model inference, reporting,
      fault recovery, data deletion and infrastructure tradeoffs.
  (4) An AGENTIC ML AUDIT LAB that interrogates the first system through
      verified diagnostic tools; exposes its real investigation traces and
      evidence; and is independently benchmarked for planted-flaw discovery,
      false alarms, grounded claims, privacy, latency and cost. This extension
      is NOT required for the core release and NEVER overrides ML statistics.

Target outcome: a project whose experimental results, clean implementation,
engineering reliability and defensible design decisions are impressive to a
real AI/software engineering team, whether or not the model wins a benchmark.

END OF OUTLINE
