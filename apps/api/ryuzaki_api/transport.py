"""HTTP request/response envelopes. Domain records come from ryuzaki_core.schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from ryuzaki_core.schemas import (
    AnalysisResult,
    CaseSnapshot,
    ComparisonReport,
    EvidenceEvent,
    EvidenceScope,
    MessageRef,
    ScoreSemantics,
    SnapshotSource,
    UndatedPolicy,
)
from ryuzaki_core.schemas.account_identity import IdentityBasis
from ryuzaki_core.schemas.activity import EventWindowsResult, HeatmapResult, TurnLatencyResult
from ryuzaki_core.schemas.artifacts import ArtifactKind, ArtifactRef, FieldName, ResolveStatus
from ryuzaki_core.schemas.clocks import (
    CLOCK_ANCHORS_MAX,
    CLOCK_RESETS_MAX,
    CLOCK_TARGETS_MAX,
    ClockAnchorDeclaration,
    ClockResetDeclaration,
    ClocksResult,
    DeviceLogDeclaration,
    DeviceRecord,
    DeviceRecordRef,
)
from ryuzaki_core.schemas.evidence import DIGEST_ID_PATTERN as _DIGEST
from ryuzaki_core.schemas.file_checks import FileCheckFilter
from ryuzaki_core.schemas.hypotheses import HypothesisMatrix
from ryuzaki_core.schemas.relationships import (
    CommunicationAccount,
    CommunicationAccountSummary,
    CommunicationEdge,
    CommunicationRecord,
    CommunicationsResult,
    CoPostConversation,
    EdgeSort,
    EdgeType,
)
from ryuzaki_core.schemas.reuse import ReuseResult
from ryuzaki_core.schemas.style_change import StyleChangeResult
from ryuzaki_core.schemas.timeline import TimelineResult, TimelineSelection, TimelineTimePolicy
from ryuzaki_core.schemas.writing_features import (
    Applicability,
    EligibilityPolicy,
    WritingFeatureRecord,
    WritingFeaturesResult,
    WritingSensitivity,
)

# Outline 12.5 job states.
JobStatus = Literal[
    "CREATED",
    "UPLOADED",
    "QUEUED",
    "VALIDATING",
    "PREPROCESSING",
    "ENCODING",
    "SCORING",
    "REPORTING",
    "COMPLETED",
    "FAILED_PERMANENT",
    "FAILED_RETRY_EXHAUSTED",
    "INCONCLUSIVE",
    "CANCELLED",
    "EXPIRED",
]
Stage = Literal["VALIDATED", "PREPROCESSED", "ENCODED", "SCORED", "REPORTED"]
ChatFormat = Literal["txt", "json", "whatsapp", "discord", "telegram", "email", "mapped"]
"""Upload format. `txt`/`json` are the plain chat formats; the others are real-world exports
read by the core importers (WhatsApp .txt, Discord/Telegram .json, email .mbox/.eml). `mapped`
is a CSV, JSON array or JSON Lines file read with an examiner-approved field mapping (F7b)."""

# Automatic pre-compare checks (A7, POST /v1/plan-review): warning ids and how they were worded.
ReviewWarningId = Literal[
    "sides_linked",
    "same_file",
    "register_mismatch",
    "time_gap",
    "ai_era",
    "dates_unknown",
    "heavy_quote_removal",
    "shared_or_bot_name",
    "name_pattern",
    "small_side",
    "side_has_links",
    "register_unchecked",
]
ReviewPhrasing = Literal["deterministic", "assistant"]


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class HealthResponse(_Out):
    status: Literal["ok", "ready"]


class ModelProfileOut(_Out):
    model_profile: str
    model_version: str
    is_mock: bool
    description: str
    score_semantics: ScoreSemantics
    calibrated: bool
    calibration_population: str | None


class ModelsResponse(_Out):
    models: list[ModelProfileOut]


class SizeBandRules(_Out):
    """A separately calibrated size band (e.g. W5: IRC with >= 100 known messages)."""

    min_known: int
    min_questioned: int
    max_known_used: int
    max_questioned_used: int
    calibration_population: str


class RegisterRules(_Out):
    calibration_population: str
    min_known: int
    """Fewer known messages: INCONCLUSIVE (insufficient_known_text)."""
    min_questioned: int
    """Fewer questioned messages: no categorical conclusion."""
    max_known_used: int
    """More are sampled evenly down to this (never extrapolated)."""
    max_questioned_used: int
    bands: list[SizeBandRules]


class ProfileRulesResponse(_Out):
    """The deployed profile's per-register rules, so clients never hard-code them."""

    model_profile: str
    model_version: str
    registers: dict[str, RegisterRules]
    """Calibrated kinds of writing, keyed by the API's register name (irc = chat)."""
    unsupported_registers: list[str]


class RegisterVerdict(_Out):
    """The deployed register gate's reading of one message collection (a whole file, or one
    speaker in it). No text is returned. A comparison runs the gate again on the chosen
    speaker of each side and also checks that both sides are the same kind of writing."""

    status: Literal["detected", "unknown", "unavailable"]
    """detected: the gate classified the text. unknown: too few eligible messages for the gate
    to be asked (no guess is made). unavailable: no loaded profile has a register gate (e.g.
    only the mock profile is loaded)."""
    writing_register: str | None
    """API register name (sms, email, forum, irc = chat, essay, wiki_article, wiki_talk);
    None unless detected."""
    supported: bool | None
    """Whether the profile has a calibrated policy for `writing_register`; None unless detected."""
    reason: Literal["too_few_messages", "no_register_gate"] | None
    """Why there is no verdict; None when detected."""
    gate_score: float | None
    """The gate classifier's output for `writing_register` (its largest class share, 0..1). Not a
    probability that the text is this kind of writing; None unless detected."""
    gate_score_semantics: Literal["uncalibrated_classifier_output"] | None
    n_messages: int
    """Eligible messages the gate read (or would have read)."""
    min_messages: int
    """Fewest eligible messages the gate is asked to classify."""
    model_profile: str | None
    """Profile whose gate gave the verdict; None when unavailable."""
    gate_version: str | None


class SpeakerSummary(_Out):
    speaker: str
    n_messages: int
    n_tokens: int
    first_message_utc: datetime | None = None
    """Earliest timestamp among the speaker's eligible messages (None if none are dated)."""
    last_message_utc: datetime | None = None
    register_check: RegisterVerdict
    """The register gate on this speaker's eligible messages."""
    identity_basis: IdentityBasis
    """What tells this speaker's account apart in its file. `display_name_only`: the export
    gives only a name, so two people who used this name in it would show as one speaker.
    `native_id`: the platform's account id; a name shared by two such accounts is shown as
    `Name (id …1234)` for each."""


FIELD_PATH_PATTERN = r"^[^\x00-\x1f\x7f]{1,200}$"
"""A field of a CSV column name or a dotted JSON path (e.g. `from.name`)."""


class FieldMapping(_Out):
    """Which field of a CSV / JSON / JSON Lines record holds what (F7b, core `import_mapped`).
    Field paths only: never a value from the file."""

    speaker: str = Field(min_length=1, max_length=200, pattern=FIELD_PATH_PATTERN)
    """The account that wrote the message."""
    text: str = Field(min_length=1, max_length=200, pattern=FIELD_PATH_PATTERN)
    """The message text."""
    timestamp: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=FIELD_PATH_PATTERN
    )
    """ISO-8601 time or epoch seconds (optional)."""
    conversation_id: str | None = Field(
        default=None, min_length=1, max_length=200, pattern=FIELD_PATH_PATTERN
    )
    """Thread, channel or conversation (optional)."""


MappingSource = Literal["assistant", "heuristic", "examiner"]
MappingCheckCode = Annotated[str, Field(pattern=r"^[a-z_]{1,48}$")]


class MappingProposalShown(_Out):
    """The suggestion the examiner was shown before approving a field mapping (recorded even
    when the approved mapping differs from it). Field paths and check codes only."""

    source: Literal["assistant", "heuristic"]
    mapping: FieldMapping | None = None
    """The suggested mapping; None when no suggestion could be made."""
    rejected_because: list[MappingCheckCode] = Field(default_factory=list, max_length=20)
    """Codes of the checks the assistant's own proposal failed."""


class ParsePreviewResponse(_Out):
    format: ChatFormat
    parser_version: str
    sha256: str
    """SHA-256 of the uploaded bytes, so the file can be identified as evidence."""
    n_bytes: int
    n_messages: int
    n_unparsed_lines: int
    excluded_reason_counts: dict[str, int]
    speakers: list[SpeakerSummary]
    register_check: RegisterVerdict
    """The register gate on all eligible messages in the file (every speaker together)."""
    warnings: list[str]
    mapping: FieldMapping | None = None
    """`mapped` files only: the field mapping the file was read with."""


class JobStatusResponse(_Out):
    """Outline 12.3."""

    job_id: str
    status: JobStatus
    stages_completed: list[Stage]
    model_profile: str
    model_version: str
    created_at: datetime
    expires_at: datetime
    warnings: list[str]


LinkBasis = Literal["account_names", "case_documents", "examiner_knowledge", "other"]
"""Why the examiner linked two accounts: similar account names, case documents (such as
subscriber records), their own knowledge, or something else (explained in a note)."""

MAX_POOLED = 8
"""Linked accounts that can be pooled into one side of a comparison (F6b)."""


class PooledAccount(_Out):
    """A linked account whose messages were pooled into a side (F6b). The link is the
    examiner's assumption that the accounts are one person; Ryuzaki did not establish it."""

    sha256: str
    """SHA-256 of the file the account was read from."""
    n_bytes: int
    format: ChatFormat
    speaker: str
    file_id: str | None = None
    """The exhibit the account is in, when the client named it."""
    link_basis: LinkBasis | None = None
    """What the examiner based the link on (code only); None = not recorded."""
    n_messages_used: int
    """Usable messages this account added to the side, after de-duplication."""
    n_duplicates_removed: int = 0
    """Usable messages of this account dropped because the same message (timestamp + text) was
    already in the pooled side, e.g. overlapping exports."""


# --- Evidence-quality checks before scoring (T07) ----------------------------------------------
# Facts about the two sides' messages that decide whether a style comparison can be read at all:
# the same text on both sides, repeats, thin or unreadable input, missing dates, very unequal
# amounts of writing. Counts and fixed codes only; never message text. These checks do not detect
# machine-generated text or deliberate imitation.

EVIDENCE_CHECKS_VERSION = "evidence-checks-v2"
"""v2: `checks_sha256` also covers `sources` (the checked files, accounts, mappings and
pooling). v1 checks (no `sources`) are still read from kept reports and specs."""
EvidenceIssueCode = Literal[
    "identical_evidence",
    "overlapping_exports",
    "copied_text",
    "duplicate_messages",
    "sparse_input",
    "unparseable_input",
    "dates_missing",
    "dates_partial",
    "unbalanced_writing",
]
EvidenceEffect = Literal[
    "not_comparable",
    "may_inflate_similarity",
    "distorts_sample",
    "inconclusive_expected",
    "conditions_unknown",
    "outside_scope_possible",
]
"""How an issue bears on eligibility (for the validation-eligibility states):
- `not_comparable`: the two sides are largely the same text, so a style comparison cannot test
  the propositions.
- `may_inflate_similarity`: material on both sides can make different writers look alike.
- `distorts_sample`: repeated or unreadable material changes what the side's sample represents.
- `inconclusive_expected`: the quality gate the service applies will answer INCONCLUSIVE.
- `conditions_unknown`: a condition validation depends on (the time between the sides) cannot
  be established.
- `outside_scope_possible`: the sides' sizes may fall outside the validated conditions."""


class EvidenceIssue(_Out):
    code: EvidenceIssueCode
    severity: Literal["review", "info"]
    """`review`: the examiner must review it before Compare (the review is recorded);
    `info`: shown and recorded."""
    effect: EvidenceEffect
    side: Literal["known", "questioned", "both", "across"]
    """`across`: found by comparing the two sides."""
    counts: dict[str, int]
    message: str
    """A fixed sentence with counts only."""
    effect_text: str
    """A fixed sentence: how this issue bears on the comparison."""


class EvidenceSideFacts(_Out):
    """One side as it would be scored (the quality gate's selection)."""

    n_messages: int
    """Usable messages."""
    n_words: int
    n_dated: int
    """Usable messages with a readable timestamp."""
    n_unparsed_lines: int
    n_bad_timestamps: int
    n_repeated: int
    """Usable messages of 6+ words repeating an earlier one on this side (case and spacing
    ignored)."""
    quality_warnings: list[str]
    sufficient: bool
    """The quality gate the service applies would accept this side."""


class EvidenceSourceRef(_Out):
    """One checked account, by hashes only (never its name or text)."""

    file_sha256: str
    account_sha256: str
    """SHA-256 of the exact account name."""
    mapping_sha256: str | None
    """SHA-256 of the canonical field mapping; None = the file's own format."""


class EvidenceSources(_Out):
    """What the checks were run on: each side's account first, then its pooled accounts."""

    known: list[EvidenceSourceRef]
    questioned: list[EvidenceSourceRef]
    known_side: Literal["single_account", "pooled_union_dedup"]
    questioned_side: Literal["single_account", "pooled_union_dedup"]


class EvidenceQuality(_Out):
    checks_version: Literal["evidence-checks-v1", "evidence-checks-v2"] = "evidence-checks-v2"
    checks_sha256: str
    """SHA-256 of the canonical content of every other field: the examiner's review names it,
    and through `sources` it names the exact files, accounts, mappings and pooling."""
    sources: EvidenceSources | None = None
    """None = checks made before evidence-checks-v2 (not bound to their sources)."""
    params: dict[str, float]
    """The fixed review triggers these checks used (not model thresholds)."""
    status: Literal["clear", "review", "info"]
    """`review`: at least one issue needs the examiner's review."""
    known: EvidenceSideFacts
    questioned: EvidenceSideFacts
    issues: list[EvidenceIssue]
    limits: str
    """What the checks cannot do (fixed sentence)."""


class EvidenceReview(_Out):
    """The examiner's review of the evidence checks for this comparison."""

    checks_sha256: str
    reviewed: list[EvidenceIssueCode]
    via: Literal["workspace_review", "spec_confirmation"]
    """`spec_confirmation`: the checks were pinned in the confirmed comparison specification."""


class EvidenceFile(_Out):
    """An uploaded evidence file, identified by content hash (the file itself is not kept
    beyond the job)."""

    sha256: str
    n_bytes: int
    format: ChatFormat
    speaker: str
    n_messages_used: int
    mapping: FieldMapping | None = None
    """`mapped` files only: the field mapping the file was read with."""
    mapping_source: MappingSource | None = None
    """`mapped` files: where the approved mapping came from, when the client said so."""
    pooled_with: list[PooledAccount] = []
    """Linked accounts the examiner chose to pool into this side (F6b); empty = this account
    only. When set, `n_messages_used` counts the whole pooled side."""


class Evidence(_Out):
    file_a: EvidenceFile
    """Known writing (side A)."""
    file_b: EvidenceFile
    """Questioned writing (side B)."""
    declared_register: str | None
    """Genre stated by the examiner; None = detected automatically."""
    review_warning_ids: list[ReviewWarningId] | None = None
    """Ids of the automatic pre-compare checks (POST /v1/plan-review) shown to the examiner for
    this pair before Compare; None = the checks did not run or were not sent."""
    review_phrasing: ReviewPhrasing | None = None
    """How those warnings were worded: `deterministic` (fixed rules) or `assistant`."""
    spec_id: str | None = None
    """T02: the confirmed comparison specification this comparison was run from (None = a
    direct comparison of uploaded files)."""
    spec_sha256: str | None = None
    """SHA-256 of that specification's canonical content, as the examiner confirmed it."""
    screening_id: str | None = None
    """The exploratory Cross-compare screen the specification's pair was picked from, if any."""
    genre_confirmed: str | None = None
    """T03: the declared genre the examiner confirmed for this comparison (sent with it, after
    the automatic check challenged the declaration); None = no confirmation was given."""
    evidence_quality: EvidenceQuality | None = None
    """T07: the evidence-quality checks of exactly the scored sides (None = older comparison)."""
    evidence_review: EvidenceReview | None = None
    """T07: the examiner's review of those checks; None = not reviewed (e.g. an API client that
    sent no review)."""


class ReportResponse(_Out):
    """Job metadata around the shared ComparisonReport contract."""

    job_id: str
    status: JobStatus
    generated_at: datetime
    deletion_deadline: datetime
    report: ComparisonReport
    evidence: Evidence | None = None
    case_reference: str | None = None
    examiner: str | None = None
    report_sha256: str | None = None
    """SHA-256 of the canonical JSON of `report`; printed on the signed document."""
    audit_entry_sha256: str | None = None
    """Hash of the audit-trail entry that recorded this comparison."""
    code_version: str | None = None


# --- Saved cases (F3) -------------------------------------------------------------------------
# A case lives on this machine only: its files' bytes, the parse-preview facts (counts, names,
# hashes), the examiner's choices and notes. Ids are strict so they can never name a path.

CASE_ID_PATTERN = r"^[0-9a-f]{32}$"
CASE_FILE_ID_PATTERN = r"^E[1-9][0-9]{0,3}$"
"""Case files are named by exhibit label (E1, E2, ...), unique within the case."""


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class EvidenceReviewIn(_In):
    """The examiner reviewed these checks (sent as JSON in the `evidence_review` form field)."""

    checks_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reviewed: list[EvidenceIssueCode] = Field(max_length=20)
    """Codes of the issues the examiner reviewed: must cover every `review` issue."""


class PooledAccountIn(_In):
    """One linked account to pool into a side of a comparison (F6b), sent as a JSON array in the
    `pool_a` / `pool_b` form fields. The examiner linked it to that side's account as one
    person; the API checks only that it exists and is on one side only."""

    file: int = Field(ge=0, lt=MAX_POOLED * 2)
    """Index into the `pool_files` uploads."""
    speaker: str = Field(min_length=1, max_length=200)
    file_id: str | None = Field(default=None, pattern=CASE_FILE_ID_PATTERN)
    """The account's exhibit label (recorded, not checked against a case)."""
    link_basis: LinkBasis | None = None
    """The basis code of the examiner's link; None = not recorded."""


class PooledRef(_Out):
    """comparison_started: a pooled account's exhibit and link basis (never its name)."""

    file_id: str | None = None
    link_basis: LinkBasis | None = None


class CaseChoice(_Out):
    file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    account: str = Field(min_length=1, max_length=200)
    """Exact speaker name from the file's parse preview."""


class CaseChoices(_Out):
    known: CaseChoice | None = None
    questioned: CaseChoice | None = None


LINK_NOTE_MAX = 200


class CaseLink(_Out):
    """Two accounts the examiner linked as one person. A comparison uses one account per side
    unless the examiner opts in to pooling linked accounts into a side (F6b: `pool_a` /
    `pool_b` on POST /v1/comparisons)."""

    a: CaseChoice
    b: CaseChoice
    source: Literal["examiner", "suggestion"]
    """`suggestion`: the examiner accepted a name-based suggestion; `examiner`: linked by hand."""
    basis: LinkBasis | None = None
    """What the examiner based the link on. None = not recorded (links saved before the basis
    existed). Required for a link added now."""
    basis_note: str | None = Field(default=None, max_length=LINK_NOTE_MAX)
    """The examiner's short note on the basis (required when `basis` is `other`). Kept with the
    case only: never written to the audit trail, because it may name people."""


class CaseFileOut(_Out):
    file_id: str
    filename: str
    added_at: datetime
    preview: ParsePreviewResponse
    """Facts read from the file when it was added (counts and hashes, never message text)."""
    mapping_source: MappingSource | None = None
    """Mapped files: where the approved mapping (`preview.mapping`) came from."""
    tags: list[str] = []
    """The examiner's own labels for the file (F10), in the order added. Labels only: they
    never change what is compared, any score or any gate."""


CASE_DESCRIPTION_MAX = 500


class CaseComparison(_Out):
    """A comparison run from the case, kept with the case (not in the audit trail, which holds
    account hashes only): which accounts were compared and the answer."""

    job_id: str
    time: datetime
    questioned: CaseChoice
    known: list[CaseChoice]
    """The known side: the first account, then any linked accounts pooled into it."""
    decision: Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]
    log10_likelihood_ratio: float | None = None
    spec_id: str | None = None
    """T02: the confirmed specification it was run from (None = a direct comparison)."""


class CaseSummary(_Out):
    case_id: str
    name: str
    description: str = ""
    """The examiner's short description of the case (kept with the case, never audited)."""
    created_at: datetime
    updated_at: datetime
    retention_days: int
    delete_after: datetime
    """The case and its files are deleted from this machine at this time."""
    n_files: int
    """Message files only (the exhibits a comparison can read)."""
    n_exhibits: int = 0
    """Every exhibit of the case, message or not (message files plus RP01 artifacts)."""
    n_comparisons: int = 0
    n_links: int = 0


class CaseResponse(CaseSummary):
    choices: CaseChoices
    notes: str
    """The examiner's free-text notes on the case. Kept with the case only, never in the audit
    trail or logs (each save is recorded as `note_saved` with revision, length and SHA-256)."""
    notes_revision: int = 0
    """How many times the notes were saved (0 = never)."""
    notes_saved_at: datetime | None = None
    """When the notes were last saved (None = never)."""
    files: list[CaseFileOut]
    links: list[CaseLink]
    """Accounts the examiner linked as one person (F6)."""
    comparisons: list[CaseComparison] = []
    """Comparisons run from this case, oldest first."""


class CaseListResponse(_Out):
    cases: list[CaseSummary]
    """Most recently updated first."""


class CaseFilesResponse(_Out):
    files: list[CaseFileOut]


class CaseCreateRequest(_In):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=CASE_DESCRIPTION_MAX)
    retention_days: int | None = Field(default=None, ge=1)
    """Days the case is kept after it is created; omitted = the server default."""


class CaseUpdateRequest(_In):
    """Only the fields sent are changed. `known`/`questioned` set to null clear that side."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=CASE_DESCRIPTION_MAX)
    notes: str | None = Field(default=None, max_length=20_000)
    notes_base_revision: int | None = Field(default=None, ge=0)
    """The `notes_revision` the sent notes were edited from. When sent and the stored notes have
    been saved since (another tab or window), the notes are refused with 409 `notes_conflict`
    and nothing is saved. Omitted = last write wins."""
    known: CaseChoice | None = None
    questioned: CaseChoice | None = None
    retention_days: int | None = Field(default=None, ge=1)
    links: list[CaseLink] | None = Field(default=None, max_length=200)
    """Replaces the whole list of linked accounts."""


CASE_TAG_MAX_CHARS = 40
"""A tag's length after trimming."""
CASE_TAGS_MAX = 12
"""At most this many tags on one file."""


class CaseFileTagsRequest(_In):
    """Replaces the file's tags (F10). Each tag is trimmed and inner runs of spaces become one
    space; repeats (ignoring case) are dropped. Tags are the examiner's labels only: they never
    change what is compared, any score or any gate."""

    tags: list[Annotated[str, Field(max_length=200)]] = Field(max_length=50)


# --- Case history and plan approvals (F8) ------------------------------------------------------
# The history is read back from the audit trail: ids, hashes, counts and times only. Names,
# notes, filenames and message text are never in an event (the trail holds names as SHA-256
# only, and the history does not return even those).

CaseEventName = Literal[
    "case_created",
    "case_file_added",
    "case_updated",
    "note_saved",
    "case_file_deleted",
    "plan_proposed",
    "plan_approved",
    "plan_reviewed",
    "comparison_started",
    "content_viewed",
    "accounts_linked",
    "accounts_unlinked",
    "file_tagged",
    "file_untagged",
    "report_exported",
    "comparison_deleted",
    "comparison_specified",
    "case_exported",
    "case_device_log_added",
    # Reserved for the review platform lanes (RP02 intake, RP04 search, RP05 review).
    "intake_batch_opened",
    "intake_item_stored",
    "intake_item_failed",
    "intake_item_duplicate",
    "intake_batch_cancelled",
    "intake_batch_abandoned",
    "search_run",
    "search_saved",
    "derivative_added",
    "derivative_approved",
    "derivative_revoked",
    "review_bulk_applied",
    "review_note_saved",
    "review_note_deleted",
    # ER07 sequential disclosure.
    "review_session_started",
    "review_stage_released",
    "review_decision_recorded",
    "review_session_ended",
    "hypotheses_saved",
    "hypotheses_deleted",
    "exhibit_package_created",
    # ER09: examiner-declared derived-from links.
    "dependency_declared",
    "dependency_withdrawn",
    "acquisitions_saved",
    "acquisitions_deleted",
    "objections_reviewed",
    "objection_decided",
    "fragility_run_saved",
    # AI-3: original-first verification of agent-drafted leads.
    "lead_review_queued",
    "lead_review_started",
    "lead_interpretation_revealed",
    "lead_review_decided",
    "lead_promoted",
    "lead_review_invalidated",
    # Optional 11: entity mentions.
    "entity_mention_reviewed",
    "entity_saved",
    # Phase 08: reconstruction decisions (ids and codes only).
    "reconstruction_decided",
    "reconstruction_withdrawn",
    # Lab slice: examination requests, processing runs, retention policy.
    "lab_request_submitted",
    "lab_request_updated",
    "lab_request_transitioned",
    "lab_run_started",
    "lab_run_retried",
    "lab_run_cancelled",
    "retention_declared",
    "retention_enforced",
    "hash_set_imported",
    "hash_set_removed",
    "case_clock_declaration_saved",
    "audio_mark_saved",
    "audio_mark_deleted",
    "audio_conditions_saved",
    "investigation_job_created",
    "investigation_job_run",
    "investigation_notes_authorized",
    "investigation_notes_reconciled",
    # XCASE: cross-case correlation pool membership and queries.
    "correlation_pool_joined",
    "correlation_pool_left",
    "correlation_queried",
    "correlation_searched",
    # XCASE-PHONE: the examiner's identifier-column declaration of a record exhibit.
    "identifier_columns_declared",
    "identifier_columns_cleared",
    # Case findings: ids, revisions, counts and hashes only.
    "finding_saved",
    "finding_deleted",
    "findings_report_exported",
    # Phase 10 cross-platform eligibility: ids, codes and directions only.
    "cross_platform_spec_declared",
    "cross_platform_spec_withdrawn",
    "cross_platform_enrollment_added",
    "cross_platform_enrollment_withdrawn",
    # LE01 custody log: ids, codes, role labels and hashes only.
    "custody_item_registered",
    "custody_transferred",
    "custody_received",
    "custody_relinked",
    "custody_corrected",
    # LE03 legal holds, deferred expiry, purge and restore.
    "legal_hold_placed",
    "legal_hold_released",
    "deletion_blocked",
    "retention_expiry_deferred",
    "case_purged",
    "case_restore_refused",
    "case_restored",
    "purged_case_destroyed",
    # FF11 portable backup (export) and restore, recorded separately.
    "case_backup_created",
    "case_backup_downloaded",
    "case_backup_restored",
    "case_backup_restore_refused",
]


class CaseEvent(_Out):
    seq: int
    """Position in the audit trail (hash-chained)."""
    time: datetime
    event: CaseEventName
    entry_sha256: str
    file_id: str | None = None
    file_sha256: str | None = None
    file_bytes: int | None = None
    format: str | None = None
    changed: list[str] | None = None
    """case_updated: names of the fields that changed (never their values)."""
    note_revision: int | None = None
    """note_saved: which save of the case's notes this was (1 = the first)."""
    declaration_version: int | None = None
    """case_clock_declaration_saved (BT01): the device's declaration version saved."""
    note_length: int | None = None
    """note_saved: length of the saved notes in characters (never the text; its SHA-256 stays
    in the trail and is not returned)."""
    retention_days: int | None = None
    delete_after: datetime | None = None
    tool: str | None = None
    """plan_proposed / plan_approved: the proposed or approved action."""
    known_file_id: str | None = None
    questioned_file_id: str | None = None
    job_id: str | None = None
    """comparison_started, and report exports / deletions of comparisons started from the case."""
    decision: str | None = None
    reviewed: Literal["proposal", "question"] | None = None
    """plan_reviewed (A7): the assistant's proposed pair, or the pair in the question bar."""
    warning_ids: list[str] | None = None
    """plan_reviewed (A7): ids of the reviewer's warnings (never their text or any name).
    comparison_started: ids of the automatic checks shown before Compare (None = not run)."""
    review_phrasing: ReviewPhrasing | None = None
    """comparison_started: how the warnings shown were worded (deterministic or assistant)."""
    kind: (
        Literal[
            "removed_text",
            "account_messages",
            "chat_messages",
            "message_contributions",
            "evidence_message",
            "artifact_image",
            "artifact_record",
            "artifact_audio",
            "artifact_audio_overview",
            "artifact_locations",
            "search_context",
            "artifact_identifiers",
        ]
        | None
    ) = None
    """content_viewed: what message text (or, from RP03, which artifact content) was shown to
    the examiner (never the content itself)."""
    row_index: int | None = None
    """content_viewed (evidence_message): the viewed message's ref row (Phase 01)."""
    parse_revision: str | None = None
    """content_viewed (evidence_message): the parse revision the ref resolved against."""
    reasons: list[str] | None = None
    """content_viewed (removed_text): the removal reasons whose examples were shown."""
    n_shown: int | None = None
    """content_viewed: how many removed examples or messages were shown."""
    link_source: Literal["examiner", "suggestion"] | None = None
    """accounts_linked / accounts_unlinked: linked by hand or from a name-based suggestion."""
    link_basis: LinkBasis | None = None
    """accounts_linked / accounts_unlinked: the basis code the examiner gave (never their note);
    None = not recorded."""
    a_file_id: str | None = None
    b_file_id: str | None = None
    """accounts_linked / accounts_unlinked: the exhibits of the two linked accounts (the
    accounts themselves are in the trail as SHA-256 only)."""
    mapping: dict[str, str] | None = None
    """case_file_added for a mapped file: role -> field path (names of fields, never values)."""
    mapping_source: str | None = None
    """Where the approved mapping came from: assistant, heuristic or examiner."""
    mapping_proposal: MappingProposalShown | None = None
    """The suggestion shown before the mapping was approved (field paths and codes only)."""
    pooled_known: list[PooledRef] | None = None
    pooled_questioned: list[PooledRef] | None = None
    """comparison_started (F6b): linked accounts pooled into that side, as exhibit and basis
    code (the accounts are in the trail as SHA-256 only). None = that side was not pooled."""
    spec_id: str | None = None
    """comparison_specified / comparison_started (T02): the comparison specification."""
    screening_id: str | None = None
    """comparison_specified (T02): the exploratory screen the pair was picked from, if any."""
    genre_confirmed: str | None = None
    """comparison_started (T03): the declared genre the examiner confirmed for that run."""
    export_sha256: str | None = None
    """case_exported (Phase 01): SHA-256 of the exported document's canonical JSON."""
    n_items: int | None = None
    """case_exported: how many selected results the export holds."""
    reader: str | None = None
    """case_file_added for a non-message exhibit (RP01): the reader it is read with."""
    artifact_kind: str | None = None
    """case_file_added for a non-message exhibit (RP01): image, record or unsupported."""
    artifact_id: str | None = None
    """content_viewed of an artifact (RP03): the viewed ArtifactRef's id."""
    intake_batch_id: str | None = None
    intake_item_id: str | None = None
    """intake_* and case_file_added from intake (RP02): the batch and item."""
    detected_type: str | None = None
    """intake_item_stored (RP02): the type read from the magic bytes."""
    failure_code: str | None = None
    """intake_item_failed (RP02): the fixed failure code."""
    duplicate_of: str | None = None
    """intake_item_duplicate (RP02): the exhibit or item with the same SHA-256."""
    search_id: str | None = None
    query_sha256: str | None = None
    query_length: int | None = None
    n_hits: int | None = None
    """search_run / search_saved (RP04): the run, the query as a hash and length, never the
    query itself."""
    derivative_id: str | None = None
    derivative_kind: str | None = None
    """derivative_* (RP04): the derivative and its kind."""
    op_id: str | None = None
    action: str | None = None
    selection_sha256: str | None = None
    n_requested: int | None = None
    n_applied: int | None = None
    n_conflict: int | None = None
    """review_bulk_applied (RP05): the operation, its action, the selection's digest and its
    counts."""
    note_id: str | None = None
    """review_note_saved / review_note_deleted (RP05)."""
    review_session_id: str | None = None
    """review_* (ER07): the review session."""
    stage_index: int | None = None
    """review_stage_released / review_decision_recorded (ER07): the stage (0 = the first)."""
    n_stages: int | None = None
    declaration_sha256: str | None = None
    """review_session_started (ER07): the declared stage plan's count and SHA-256;
    identifier_columns_declared (XCASE-PHONE): the declaration's SHA-256 (never column names)."""
    released_file_ids: list[str] | None = None
    released_context: list[str] | None = None
    """review_stage_released (ER07): what the stage released (exhibit labels and context item
    names, never their content)."""
    access_sha256: str | None = None
    statement_length: int | None = None
    """review_decision_recorded (ER07): SHA-256 of the access record (what could be read at
    decision time) and the decision's length (its SHA-256 stays in the trail)."""
    end_reason: Literal["completed", "ended_early"] | None = None
    """review_session_ended (ER07)."""
    matrix_id: str | None = None
    matrix_revision: int | None = None
    n_hypotheses: int | None = None
    n_observations: int | None = None
    n_tests: int | None = None
    n_uncertainties: int | None = None
    n_sources: int | None = None
    """hypotheses_saved / hypotheses_deleted (ER04): the matrix, its revision and its entry and
    distinct source counts (its SHA-256 stays in the trail; never its text)."""
    finding_id: str | None = None
    finding_revision: int | None = None
    """finding_saved / finding_deleted: the finding and its revision; `n_sources` is its
    reference count (its SHA-256 stays in the trail; never its text). A findings report export
    (`findings_report_exported`) carries `snapshot_id`, `export_sha256` and `n_items`."""
    n_originals: int | None = None
    n_previews: int | None = None
    n_redacted: int | None = None
    package_includes: list[str] | None = None
    contains_message_text: bool | None = None
    """exhibit_package_created (RP09): how many original exhibits and previews the package
    holds, how many redacted copies (RP10) it holds, which examiner text the examiner opted in
    to (note_text, tag_labels, query_text), and whether an included original holds message
    text. `export_sha256` is the manifest's SHA-256 and `n_items` its item count."""
    plan_revision: int | None = None
    n_candidates: int | None = None
    n_authorized: int | None = None
    """acquisitions_saved / acquisitions_deleted (ER06): the matrix, the plan's revision and its
    hypothesis, candidate and authorized-candidate counts (its SHA-256 stays in the trail)."""
    objection_id: str | None = None
    objection_rule: str | None = None
    objection_state: str | None = None
    objection_revision: int | None = None
    """objection_decided (ER02): the objection, its rule, the examiner's decision and the
    revision it made (the reason's SHA-256 stays in the trail; never its text)."""
    n_objections: int | None = None
    n_new: int | None = None
    n_not_current: int | None = None
    """objections_reviewed (ER02): objections the review proposed, how many are new, and how
    many earlier ones it no longer proposes."""
    lead_review_id: str | None = None
    lead_id: str | None = None
    investigation_job_id: str | None = None
    lead_round: int | None = None
    """lead_* (AI-3): the review, the drafted lead and its investigation job, and the review
    round (a new round begins when a verification is invalidated)."""
    lead_draft_digest: str | None = None
    lead_snapshot_id: str | None = None
    """lead_* (AI-3): the draft's content digest and the case snapshot the round is pinned to."""
    n_cited: int | None = None
    n_opened: int | None = None
    """lead_* (AI-3): distinct cited originals, and how many were opened in this round."""
    lead_decision: Literal["verified", "rejected", "unresolved"] | None = None
    rationale_length: int | None = None
    """lead_review_decided (AI-3): the reviewer's decision and the rationale's length (its
    SHA-256 stays in the trail; never its text)."""
    invalidation_reason: (
        Literal["snapshot_changed", "cited_artifact_changed", "draft_changed"] | None
    ) = None
    changed_artifact_ids: list[str] | None = None
    """lead_review_invalidated (AI-3): why the review was reopened and which cited originals
    changed."""
    pool_sha256: str | None = None
    """correlation_* (XCASE): SHA-256 of the correlation pool's name (the name stays with the
    case)."""
    query_id: str | None = None
    peer_case_id: str | None = None
    n_cases: int | None = None
    n_matches: int | None = None
    n_collisions: int | None = None
    """correlation_queried (in the querying case: pool cases searched and hits found) and
    correlation_searched (in each searched pool case: which case asked, and its hits there).
    One query_id pairs them. Identifiers themselves are never in the trail."""
    mention_id: str | None = None
    entity_id: str | None = None
    export_kind: Literal["entities"] | None = None
    """entity_mention_reviewed / entity_saved (optional 11): the mention and the entity (the
    entity's label stays in the trail as SHA-256 and length; never a mention's value).
    case_exported from the entity export: `export_kind` is `entities`."""
    lab_request_id: str | None = None
    lab_run_id: str | None = None
    actor_role: str | None = None
    """lab_* and retention_declared: the request, the processing run and the declared role
    label that acted (a label, not an identity)."""
    from_state: str | None = None
    to_state: str | None = None
    reason_code: str | None = None
    """lab_request_submitted / lab_request_transitioned: the state step and the closing reason
    code (the requester, question and assignee stay in the trail as SHA-256 only)."""
    priority: str | None = None
    due_date: str | None = None
    n_exhibits: int | None = None
    """lab_request_submitted / lab_request_updated: priority, due date, linked exhibit count."""
    attempt: int | None = None
    """lab_run_started / lab_run_retried: the run's attempt number (1 = the first)."""
    policy_revision: int | None = None
    retention_basis: str | None = None
    retain_until: str | None = None
    export_rule: str | None = None
    share_rule: str | None = None
    """retention_declared: the case's retention policy revision and its rules (the reference's
    SHA-256 stays in the trail)."""
    retention_action: str | None = None
    retention_outcome: str | None = None
    retention_rule: str | None = None
    """retention_enforced: export or share, what the policy did (refused, ack_required,
    acknowledged) and why (policy_refuses, policy_warns, retention_period_ended)."""
    hash_set_id: str | None = None
    hash_set_disposition: Literal["known_good", "flag"] | None = None
    n_hashes: int | None = None
    """hash_set_imported / hash_set_removed (file-triage): the set, its disposition and how many
    hashes it lists (the CSV's SHA-256 stays in the trail; never the set's name)."""
    custody_item_id: str | None = None
    custody_event_id: str | None = None
    custody_condition: str | None = None
    supersedes_event_id: str | None = None
    acknowledges_event_id: str | None = None
    n_requests: int | None = None
    """custody_* (LE01): the item, the event appended, the condition code, the event a
    correction supersedes or a receipt acknowledges, and the linked exhibit and request counts.
    `reason_code` is the transfer's reason or the correction's. Parties, locations and the
    description stay in the trail as SHA-256 only."""
    hold_id: str | None = None
    hold_basis: str | None = None
    release_reason: str | None = None
    deletion_kind: str | None = None
    n_holds: int | None = None
    purge_reason: str | None = None
    scope_sha256: str | None = None
    n_missing: int | None = None
    n_changed: int | None = None
    n_unexpected: int | None = None
    """LE03: the hold and its basis or release reason; what deletion a hold refused
    (case_delete, exhibit_delete, purge) and how many holds were active; a purge's reason and
    the digest of the scope the examiner confirmed; a refused restore's manifest differences."""
    backup_id: str | None = None
    package_sha256: str | None = None
    backup_reason: str | None = None
    n_trail_entries: int | None = None
    prior_head_sha256: str | None = None
    refusal_codes: list[str] | None = None
    """case_backup_* (FF11): the backup, its ZIP's SHA-256 (`export_sha256` is the manifest's),
    the reason it was made, how many audit entries of the case it carries, the head of those
    entries when restored, and a refused restore's refusal codes."""


class CaseHistoryResponse(_Out):
    case_id: str
    events: list[CaseEvent]
    """Oldest first."""
    audit_persistent: bool
    """False = the trail is kept in memory only and is lost when the service stops."""


class PlanApprovalRequest(_In):
    """The examiner approved the assistant's proposal (possibly after editing it)."""

    tool: Literal["compare_accounts"]
    known: CaseChoice
    questioned: CaseChoice


# --- Account preview and alias links (F6) ------------------------------------------------------
# The account preview is the only route that returns uploaded message text: a few messages of
# one account, on the examiner's request, for their eyes only (never logged, stored or cached).

ACCOUNT_SAMPLE_MAX = 10
"""At most this many messages from each end of the account (first N and last N)."""
ACCOUNT_SAMPLE_MAX_CHARS = 500
"""Each message shown is cut to this many characters."""


class SampleMessage(_Out):
    position: int
    """1-based position among the account's usable messages, in file order."""
    timestamp_utc: datetime | None
    text: str
    """The message as Ryuzaki reads it (after cleaning), cut to ACCOUNT_SAMPLE_MAX_CHARS."""
    truncated: bool


class AccountSampleResponse(_Out):
    n_messages: int
    """The account's usable messages in the file."""
    first: list[SampleMessage]
    last: list[SampleMessage]
    """The last messages, not overlapping `first` (empty when `first` already holds them all)."""


READER_PAGE_MAX = 100
"""The message reader fetches at most this many messages per request."""
READER_MAX_CHARS = 4000
"""Each message in the reader is cut to this many characters."""
READER_QUERY_MAX = 200


class ReaderMessage(_Out):
    index: int
    """1-based position among the whole file's usable messages (stable across both views)."""
    speaker: str
    account_position: int
    """1-based position among this speaker's usable messages."""
    timestamp_utc: datetime | None
    text: str
    """The message as Ryuzaki reads it (after cleaning), cut to READER_MAX_CHARS."""
    truncated: bool


class AccountMessagesResponse(_Out):
    n_messages: int
    """Usable messages in view: the account's, or the whole file's without an account."""
    n_matching: int
    """Of those, the ones containing `query` (all of them without a query)."""
    offset: int
    """Index into the matching messages of the first one returned."""
    messages: list[ReaderMessage]
    """Matching messages in file order."""


# --- Review removed text (F7a) -----------------------------------------------------------------
# What cleaning left out of one file, on the examiner's request, for their eyes only (never
# logged, stored or cached): counts per reason plus a few examples of the removed text.

REMOVED_SAMPLE_MAX = 5
"""At most this many examples per reason."""
REMOVED_SAMPLE_MAX_CHARS = 500
"""Each example is cut to this many characters."""

RemovedReason = Literal[
    # Whole messages left out (core `classify`).
    "system",
    "bot",
    "quote",
    "forward",
    "empty",
    "media",
    # Parts cut from messages that were kept.
    "quoted_lines",
    "quoted_reply",
    "forwarded_part",
    "signature",
    # Items the importer skipped while reading the file (count only).
    "not_read",
]


class RemovedExample(_Out):
    position: int
    """1-based position in the file: the message among the messages read, or for an email cut,
    the email among the emails in the upload."""
    speaker: str
    timestamp_utc: datetime | None
    text: str
    """The removed text, cut to REMOVED_SAMPLE_MAX_CHARS."""
    truncated: bool


class RemovedGroup(_Out):
    reason: RemovedReason
    label: str
    """The reason in plain words."""
    scope: Literal["message", "part", "item"]
    """`message`: whole messages left out. `part`: text cut from messages (count = messages
    affected). `item`: lines or items skipped while reading the file (count only)."""
    count: int
    has_examples: bool
    """False when there is no text to show (empty messages, skipped items)."""
    examples: list[RemovedExample]
    """At most `n` examples in file order: the first ones, or spread across the file."""


class RemovedSampleResponse(_Out):
    groups: list[RemovedGroup]
    """Only reasons that occurred, in a fixed order."""


# ---- Cross-comparison (find closest matches inside a case) ---------------------------------

CROSS_MAX_PAIRS = 2500
"""Largest number of account pairs one cross-comparison runs (it runs synchronously)."""


class CrossCompareRequest(_In):
    """Compare accounts of one case file (questioned side) with every account of another
    (candidates, known side). `account` names one questioned account; omitted = every account
    in `questioned_file_id` (all against all)."""

    questioned_file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    account: str | None = Field(default=None, min_length=1, max_length=200)
    candidates_file_id: str = Field(pattern=CASE_FILE_ID_PATTERN)
    model_profile: str = Field(default="mock", max_length=100)
    writing_register: (
        Literal[
            "sms", "email", "email_technical", "forum", "irc", "essay", "wiki_article", "wiki_talk"
        ]
        | None
    ) = None
    plan_only: bool = False
    """True: count accounts, pairs and messages to read, run nothing."""


class CrossAccount(_Out):
    side: Literal["questioned", "candidate"]
    account: str
    identity_basis: IdentityBasis
    """As `SpeakerSummary.identity_basis`: `display_name_only` means same-name merging of two
    writers in this file cannot be ruled out."""
    n_messages: int
    """Eligible messages after cleaning (the comparison's own selection)."""
    usable: bool
    reason: str | None = None
    """Why an account is left out: `insufficient_input` (quality gate)."""


class CrossPair(_Out):
    questioned: str
    candidate: str
    decision: Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]
    abstention_reason: str | None
    log10_likelihood_ratio: float | None
    """Validation-calibrated, for `calibration_population` only; None when abstaining."""
    calibration_population: str | None
    similarity: float | None
    """Raw cosine: an UNCALIBRATED similarity, never a probability."""
    n_questioned: int
    n_candidate: int
    pair_ref: str | None = None
    """T02: opaque reference to this pair of the recorded screen, for POST
    /v1/cases/{case_id}/specs (`screening_pair`). Carries no account name."""


class CrossCompareResponse(_Out):
    mode: Literal["one_vs_all", "all_vs_all"]
    model_profile: str
    model_version: str
    is_mock: bool
    accounts: list[CrossAccount]
    n_pairs: int
    """Pairs of usable accounts (self-pairs skipped when both sides are the same file)."""
    n_messages_to_read: int
    """Eligible messages across usable accounts (an upper bound: large samples are subsampled
    to the calibrated range)."""
    max_pairs: int
    planned_only: bool
    pairs: list[CrossPair]
    """Best first: by log10 LR, then by similarity. Empty when planned_only."""
    elapsed_ms: float | None
    encoder_cache: dict[str, int] | None = None
    """Window embeddings reused vs computed during this run (real profiles only)."""
    screening_id: str | None = None
    """T02: id of this run as kept with the case (None when planned_only). An exploratory
    screen: a pair taken from it to the Bench gets its own comparison specification."""


# --- Message contributions (I3, POST /v1/explain/messages) --------------------------------------
# Which messages move one comparison's likelihood ratio: leave-one-message-out on the LUAR set
# head, from the same encoding pass as the score (validation R3/R3b). Positions only, no text.


class MessageContribution(_Out):
    index: int
    """The message's `index` in its file, as the reader numbers it (ReaderMessage.index)."""
    contribution: float
    """log10 LR of the comparison minus log10 LR with this message left out of its side, with
    the calibrator held at the case's sizes. Positive = pulls toward the same writer."""


class MessageExplanation(_Out):
    status: Literal["available", "unavailable"]
    reason: str | None
    """Why there is no explanation: the comparison's abstention reason (no likelihood ratio),
    or `not_supported_by_profile` / `multiple_windows`."""
    method: Literal["leave_one_out_luar_v1"] = "leave_one_out_luar_v1"
    units: Literal["log10_lr_at_case_sizes"] = "log10_lr_at_case_sizes"
    calibration_population: str | None
    decision: Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]
    log10_likelihood_ratio: float | None
    """The comparison's own value (the same as POST /v1/comparisons for these inputs)."""
    support_threshold_log10_lr: float | None
    known: list[MessageContribution]
    """Every scored known message (after subsampling to the calibrated range), in file order."""
    questioned: list[MessageContribution]
    top3_share: float | None
    """Share of the total absolute contribution carried by the 3 strongest messages."""
    rests_on_two: bool | None
    """SUPPORTS, and leaving out the 2 most supporting messages together takes the likelihood
    ratio below the support threshold. None when there is no explanation."""
    note: str


# --- Comparison specifications (T02) -----------------------------------------------------------
# An immutable record of exactly what one comparison scores: ordered sources with their content
# hashes and field mappings, the exact accounts, the declared genre, the resolved model profile
# and version, and the selection rules. Kept with the case (it names accounts, like links); the
# audit trail gets ids, hashes and codes only. A spec's id is derived from its content, so a spec
# can never change: an edit makes a new spec.

SPEC_VERSION = "comparison-spec-v1"
SPEC_ID_PATTERN = r"^[0-9a-f]{32}$"
SCREENING_PAIR_PATTERN = r"^[0-9a-f]{32}\.[0-9]{1,5}\.[0-9]{1,5}$"
"""`<screening_id>.<questioned index>.<candidate index>`: indices into the screen's usable
accounts as kept with the case. Opaque to the client; never an account name."""

WritingRegister = Literal[
    "sms", "email", "email_technical", "forum", "irc", "essay", "wiki_article", "wiki_talk"
]


class SpecSource(_Out):
    """One account of one case file, pinned to the file's exact bytes."""

    file_id: str
    account: str
    """Exact speaker name as parsed (kept with the case, never in the audit trail)."""
    sha256: str
    """SHA-256 of the case file's bytes when the spec was made."""
    n_bytes: int
    format: ChatFormat
    mapping: FieldMapping | None = None
    """`mapped` files: the field mapping the file is read with."""
    mapping_source: MappingSource | None = None


class SpecSelection(_Out):
    """How messages are selected from the sources (any change blocks a rerun)."""

    parser_version: str
    speaker_match: Literal["exact"] = "exact"
    """Accounts are matched by their exact parsed name; nothing is merged."""
    known_side: Literal["single_account", "pooled_union_dedup"]
    """`pooled_union_dedup`: the known accounts after the first are pooled into the known side
    (F6b), dropping messages already in it (same timestamp and text)."""
    quality_config_sha256: str
    """SHA-256 of the quality-gate configuration the service applies."""
    profile_rules_sha256: str | None
    """SHA-256 of the profile's per-genre size rules (calibrated ranges and sampling caps);
    None when the profile has none (the mock)."""


class ScreeningOrigin(_Out):
    """The exploratory Cross-compare screen a pair was picked from. Testing one account against
    many raises the chance that some stranger looks alike: the screen is a lead list, and this
    origin stays with every spec derived from it."""

    screening_id: str
    time: datetime
    mode: Literal["one_vs_all", "all_vs_all"]
    n_pairs: int
    """Pairs scored in that screen."""


class ComparisonSpec(_Out):
    spec_version: Literal["comparison-spec-v1"] = "comparison-spec-v1"
    spec_id: str
    """First 32 hex characters of `spec_sha256`."""
    spec_sha256: str
    """SHA-256 of the canonical JSON of every field except spec_id, spec_sha256 and created_at."""
    case_id: str
    created_at: datetime
    questioned: SpecSource
    """Questioned writing (side B of the comparison)."""
    known: list[SpecSource]
    """Known writing in order: the first account is side A; any further accounts are pooled
    into it (the examiner's assumption that they are one person)."""
    declared_register: WritingRegister | None
    """Genre declared by the examiner; None = detected automatically by the comparison."""
    model_profile: str
    model_version: str
    is_mock: bool
    selection: SpecSelection
    screening: ScreeningOrigin | None = None
    supersedes: str | None = None
    """The spec this one replaces after the examiner edited the pair."""
    evidence_quality: EvidenceQuality | None = None
    """T07: the evidence-quality checks of the specified sides, pinned with the spec, so
    confirming the spec's hash is the examiner's review of them. None = a spec made before T07
    (left out of its hash)."""


SpecProblemCode = Literal[
    "spec_altered",
    "evidence_missing",
    "evidence_inaccessible",
    "evidence_changed",
    "evidence_unreadable",
    "mapping_changed",
    "account_missing",
    "parser_changed",
    "profile_unavailable",
    "profile_changed",
    "selection_rules_changed",
    "evidence_checks_changed",
]


class SpecProblem(_Out):
    code: SpecProblemCode
    file_id: str | None = None
    message: str
    """A fixed sentence: never an account name or file content."""


class SpecCheck(_Out):
    """Whether the spec can be scored now, exactly as specified."""

    status: Literal["ready", "blocked"]
    problems: list[SpecProblem]


class ComparisonSpecResponse(_Out):
    spec: ComparisonSpec
    check: SpecCheck


class ComparisonSpecCreateRequest(_In):
    """Either `screening_pair` alone (a pair from a recorded Cross-compare screen: the files,
    genre and profile are taken from that screen, never from the client), or an explicit
    `questioned` + `known` (+ options), typically after editing a spec (`supersedes`)."""

    screening_pair: str | None = Field(default=None, pattern=SCREENING_PAIR_PATTERN)
    questioned: CaseChoice | None = None
    known: list[CaseChoice] | None = Field(default=None, min_length=1, max_length=MAX_POOLED + 1)
    declared_register: WritingRegister | None = None
    model_profile: str | None = Field(default=None, max_length=100)
    supersedes: str | None = Field(default=None, pattern=SPEC_ID_PATTERN)
    """The spec being replaced; its screening origin is kept on the new spec."""


class SpecRunRequest(_In):
    confirmed_spec_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    """The `spec_sha256` the examiner was shown and confirmed. A different value is refused
    (409 spec_not_confirmed) and nothing is scored."""
    confirm_declared_register: WritingRegister | None = None
    """T03: the examiner confirms the specification's declared genre after the automatic check
    challenged it. Must equal the spec's `declared_register` (else 422 genre_not_declared).
    Recorded with the comparison (evidence, audit entry, case history)."""


# --- Replay manifests (T05) --------------------------------------------------------------------
# A canonical, versioned record of one comparison: the immutable spec (accounts as SHA-256 only),
# the input hashes, the parser/selection versions, the model profile and its artifact hash, the
# build and dependency pins, and the report and audit hashes. No message text, no account names,
# no examiner name or case reference. `manifest_sha256` is a checksum of the rest, not a
# signature: anyone can recompute it. What binds a manifest to a comparison is the cross-check
# against the independently kept report and audit trail (see docs/notes/T05.md).

MANIFEST_VERSION = "replay-manifest-v1"
ManifestRole = Annotated[str, Field(pattern=r"^(known|questioned)(\.pool[1-9][0-9]?)?$")]
"""`known` / `questioned`: the side's own account; `known.pool1`, ...: accounts pooled into it
(F6b), in order."""


class ManifestInput(_Out):
    """One account of one evidence file, by content hash."""

    role: ManifestRole
    file_id: str | None = None
    """The case exhibit label (E1, ...), when the comparison named one."""
    sha256: str
    """SHA-256 of the file's bytes."""
    n_bytes: int
    format: ChatFormat
    """The format the file was read as (replay reads it the same way)."""
    account_sha256: str
    """SHA-256 of the exact account name (UTF-8), as in the audit trail. Replay finds the account
    by hashing the parsed names of the supplied file; the name is never stored here."""
    mapping: FieldMapping | None = None
    """`mapped` files: the field paths read (no values)."""
    mapping_source: MappingSource | None = None
    link_basis: LinkBasis | None = None
    """Pooled accounts: what the examiner based the link on (code only)."""


class ManifestOptions(_Out):
    declared_register: str | None
    genre_confirmed: str | None
    """T03: the declared genre the examiner confirmed for the run, or None."""
    evidence_checks_sha256: str | None
    """T07: `checks_sha256` of the evidence checks of the scored sides (None = not recorded)."""
    evidence_issues: list[EvidenceIssueCode]
    evidence_review: EvidenceReview | None
    """The examiner's review of those checks, as recorded (None = not reviewed)."""


class ManifestSelection(_Out):
    parser_version: str
    """Core ingest version: parsing, the exclusion (normalisation) rules and the tokenizer."""
    speaker_match: Literal["exact"] = "exact"
    known_side: Literal["single_account", "pooled_union_dedup"]
    questioned_side: Literal["single_account", "pooled_union_dedup"]
    quality_config_sha256: str
    """SHA-256 of the quality-gate configuration the service applied."""
    profile_rules_sha256: str | None
    """SHA-256 of the profile's size rules (None for profiles without them, such as the mock)."""
    evidence_checks_version: str
    register_gate_version: str


class ManifestModel(_Out):
    model_profile: str
    model_version: str
    is_mock: bool
    profile_sha256: str | None
    """SHA-256 of the profile artifact (the bundle file for `luar`). The comparator, the
    calibrators, the decision thresholds and the gates live inside it, so this hash covers them;
    there is no separate calibrator file to hash. None = the profile has no artifact hash (the
    code-defined mock, or a profile registered without one)."""
    calibration_population: str | None
    """As named in the report (None = no calibrated result)."""
    component_versions: dict[str, str]
    """The report's `model_versions`."""


class ManifestBuild(_Out):
    build_id: str
    """The service's code version (RYUZAKI_BUILD_COMMIT, else the API version string, which
    does not pin the code: a replay check of such a run is `build_unpinned`)."""
    api_version: str
    report_schema_version: str
    spec_version: str
    audit_version: str
    python: str
    platform: str
    """Recorded, not compared: a replay on another platform may differ in floating point."""
    uv_lock_sha256: str | None
    """SHA-256 of the repository's uv.lock as the service found it (None = not found: the
    dependencies are then not pinned by this manifest)."""
    packages: dict[str, str | None]
    """Installed versions of the numeric and model packages (None = not installed)."""


class ManifestResult(_Out):
    report_sha256: str
    """SHA-256 of the canonical JSON of the report, as printed on the signed document."""
    decision: Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]
    abstention_reason: str | None
    log10_likelihood_ratio: float | None
    audit_entry_sha256: str
    """The `comparison_created` entry of the audit trail."""
    audit_persistent: bool
    """False: the service kept its audit trail in memory, so the entry cannot be checked later."""


class ReplayManifest(_Out):
    manifest_version: Literal["replay-manifest-v1"] = "replay-manifest-v1"
    manifest_sha256: str
    """SHA-256 of the canonical JSON of every other field (a checksum, not a signature)."""
    job_id: str
    analysed_at: datetime
    spec: dict[str, Any] | None
    """T02 spec runs: the confirmed specification exactly as kept, except that each source's
    `account` is replaced by `account_sha256`. The verifier puts the names found in the supplied
    files back and recomputes `spec_sha256`. None = a direct comparison of uploaded files."""
    inputs: list[ManifestInput]
    options: ManifestOptions
    selection: ManifestSelection
    model: ManifestModel
    build: ManifestBuild
    result: ManifestResult
    limits: str
    """What a local hash check attests to and what it does not (fixed sentence)."""


ManifestCheckName = Literal[
    "manifest", "inputs", "spec", "report", "audit", "profile", "dependencies", "replay"
]
ManifestCheckCode = Literal[
    # failed: something differs from what the manifest records
    "manifest_invalid",
    "manifest_altered",
    "input_changed",
    "account_not_found",
    "spec_altered",
    "report_changed",
    "report_mismatch",
    "audit_chain_broken",
    "audit_entry_mismatch",
    "profile_changed",
    "evidence_checks_changed",
    "replay_mismatch",
    # incomplete: something needed for the check was not supplied or cannot run here
    "input_missing",
    "report_missing",
    "audit_missing",
    "audit_entry_not_found",
    "profile_missing",
    "profile_unhashed",
    "dependency_missing",
    "dependencies_unpinned",
    "build_unpinned",
    "dependencies_differ",
    "selection_rules_differ",
    "replay_not_run",
    "replay_platform_differs",
]


class ManifestCheck(_Out):
    name: ManifestCheckName
    status: Literal["pass", "fail", "incomplete", "not_applicable"]
    code: ManifestCheckCode | None = None
    detail: str
    """Fixed wording with roles, versions and hashes only: never text or account names."""


class ReplayOutcome(_Out):
    """The re-run's own result (from the pipeline just run, nothing copied)."""

    report_sha256: str
    decision: Literal["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"]
    abstention_reason: str | None
    log10_likelihood_ratio: float | None
    evidence_checks_sha256: str
    matches: bool


class ManifestVerification(_Out):
    verifier_version: Literal["manifest-verifier-v1"] = "manifest-verifier-v1"
    status: Literal["verified", "failed", "incomplete"]
    """`failed`: at least one check found a difference. `incomplete`: nothing differs, but at
    least one check could not run (see its code). `verified`: every check in `scope` passed."""
    scope: Literal["hashes", "hashes_and_replay"]
    manifest_sha256: str | None
    checks: list[ManifestCheck]
    replay: ReplayOutcome | None = None
    limits: str


# -- Phase 01 case evidence (contracts in ryuzaki_core.schemas.evidence) -----------------------

EVIDENCE_PAGE_MAX = 200
"""Most events on one metadata page."""
EVIDENCE_VIEW_MAX_CHARS = 4000
"""Longest text the message view returns (cut, with `truncated`)."""

EvidenceSourceProblem = Literal[
    "source_missing", "source_inaccessible", "source_changed", "source_unreadable"
]
"""Why a source can't be read for this snapshot: its bytes are gone (deleted or expired), can't
be read (permissions, I/O), differ from the hash the case recorded, or no longer parse."""


class EvidenceSourceStatus(_Out):
    file_id: str
    status: Literal["available", "unavailable"]
    reason: EvidenceSourceProblem | None = None
    n_events: int | None = None
    """Events this source contributes before scope filters (None when unavailable)."""


class EvidenceEventsPage(_Out):
    """One bounded page of metadata events (no text) for a normalized scope. Events sort by
    UTC time (undated last), then exhibit number, then source ordinal (`row_index`).
    `next_cursor` is bound to the snapshot and this exact scope. An unavailable source is
    listed in `sources` and makes `coverage.status` `partial`; an empty page with every
    source available is a real empty result."""

    snapshot: CaseSnapshot
    scope: EvidenceScope
    sources: list[EvidenceSourceStatus]
    events: list[EvidenceEvent]
    n_events_in_scope: int
    next_cursor: str | None = None
    coverage: AnalysisResult
    """`import_coverage` over the whole scope (not just this page): observed facts."""


class EvidenceMessageViewRequest(_In):
    ref: MessageRef


class EvidenceMessageView(_Out):
    """The text of one resolved message, shown to the examiner only after the viewing was
    recorded (`content_viewed`, kind `evidence_message`). Never cached, logged or kept."""

    event: EvidenceEvent
    view: Literal["parsed"] = "parsed"
    """The importer's style-preserving text (before scoring exclusions)."""
    view_sha256: str
    """SHA-256 of the full parsed text: span offsets are only valid against this view."""
    text: str
    truncated: bool


class CaseTimelineResponse(_Out):
    """Timeline counts for one scope of the case's current snapshot (Phase 02). `result` is a
    `timeline_counts` AnalysisResult; `sources` lists every scoped exhibit, and an unreadable one
    makes `result.status` `partial`."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: TimelineResult


class CaseStyleChangeResponse(_Out):
    """An exploratory within-account style-change scan (Phase 04) on the case's current
    snapshot. `result` is a `style_change_scan` AnalysisResult whose payload says
    `claim_enabled: false`; it never enters a comparison verdict or report."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: StyleChangeResult


class CaseReuseResponse(_Out):
    """Verified reuse for one scope of the case's current snapshot (Phase 03). `result` is a
    `text_reuse` AnalysisResult whose matches are refs and spans (no text); `sources` lists
    every scoped exhibit, and an unreadable one makes `result.status` `partial`."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: ReuseResult


class TimelineRecordsPage(_Out):
    """One page of the records behind a timeline count (metadata only, no text), in the
    evidence order (UTC time, exhibit number, source ordinal). `n_records` is the whole
    selection and equals the count it drills into when scope, policy and snapshot match."""

    snapshot_id: str
    scope: EvidenceScope
    selection: TimelineSelection
    sources: list[EvidenceSourceStatus]
    records: list[EvidenceEvent]
    n_records: int
    next_cursor: str | None = None


# -- Phase 01 step 5: case export (selected results, canonical JSON, no message text) -----------

CASE_EXPORT_VERSION: Literal["case-export-v1"] = "case-export-v1"
CASE_EXPORT_ITEMS_MAX = 50
"""Most results one export carries."""

ExportItemReason = Literal[
    "snapshot_changed",
    "result_changed",
    "source_deleted",
    "source_missing",
    "source_inaccessible",
    "source_changed",
    "source_unreadable",
    "revision_incompatible",
    "ref_not_found",
    "ref_other_case",
    "hypotheses_deleted",
    "hypotheses_changed",
]
"""Why a selected result is exported as unavailable: the case's sources changed since it was
selected (or it would compute to another result), its exhibit was deleted (recorded in the
trail) or its bytes are gone, unreadable or changed, or a message ref names another revision,
row or case, or a hypothesis matrix was deleted or saved again since it was selected (ER04).
A case that was deleted or expired as a whole is a 404, not an export."""


class ExportScopeIn(_In):
    """The selection a scoped result was computed over (as in the evidence routes)."""

    file_ids: list[str] = Field(default_factory=list, max_length=100)
    account_refs: list[str] = Field(default_factory=list, max_length=100)
    start: datetime | None = None
    """Inclusive UTC start (needs an offset)."""
    end: datetime | None = None
    """Exclusive UTC end (needs an offset)."""


class ExportCoverageIn(_In):
    kind: Literal["coverage"]
    scope: ExportScopeIn = Field(default_factory=ExportScopeIn)
    undated: Literal["include", "exclude", "only"] = "include"
    result_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    """The result the examiner saw: exported only if it still computes to this id."""


class ExportTimelineIn(_In):
    kind: Literal["timeline"]
    scope: ExportScopeIn = Field(default_factory=ExportScopeIn)
    timezone: str = Field(default="UTC", max_length=64)
    granularity: Literal["hour", "day", "week", "month"] = "day"
    include_assumed: bool = False
    result_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class ExportMessageIn(_In):
    kind: Literal["message"]
    ref: MessageRef


class ExportHypothesesIn(_In):
    """One hypothesis matrix of the case (ER04), at the revision the examiner saw."""

    kind: Literal["hypotheses"]
    matrix_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: int | None = Field(default=None, ge=1)
    """Exported only if the matrix is still at this revision (None: its current one)."""


REVIEW_RANGE_MAX = 5000
"""Most rows one server-resolved range may cover (RP05; also bounds an exported range)."""
ReviewStateFilter = Literal["unreviewed", "reviewed", "needs_follow_up", "not_relevant"]


class ReviewRangeScope(_In):
    """The artifact table's query (the same filters as GET /artifacts), so the server orders the
    rows exactly as the table does."""

    file_ids: tuple[str, ...] = ()
    account_refs: tuple[str, ...] = ()
    start: datetime | None = None
    end: datetime | None = None
    undated: UndatedPolicy = "include"
    kinds: tuple[ArtifactKind, ...] = ()
    has: tuple[FieldName, ...] = ()
    lacks: tuple[FieldName, ...] = ()
    review_states: tuple[ReviewStateFilter, ...] = ()
    bookmarked: bool = False
    tag_id: str | None = Field(default=None, pattern=_DIGEST)
    search_id: str | None = Field(default=None, pattern=_DIGEST)
    """RP04: the table lists one search run's hits only."""
    mention: str | None = Field(
        default=None, pattern=r"^(email|handle|name|other|e\.[0-9a-f]{32}|g\.[0-9a-f]{32})$"
    )
    """Optional 11: the table lists rows with a mention of this type, entity or string group."""
    file_checks: tuple[FileCheckFilter, ...] = ()
    """file-triage: the table's file-check filters (GET /artifacts `file_check`)."""


class ReviewRangeIn(_In):
    """A Shift-range, resolved on the server by position in the pinned snapshot and the
    ArtifactScope order (rows not yet loaded by the caller are included)."""

    anchor_id: str = Field(pattern=_DIGEST)
    focus_id: str = Field(pattern=_DIGEST)
    scope: ReviewRangeScope
    snapshot_id: str = Field(pattern=_DIGEST)
    expected_revs: dict[str, int] = Field(default_factory=dict, max_length=REVIEW_RANGE_MAX)
    """Revisions the caller saw for the rows it had loaded (artifact_id -> rev). A listed row
    whose revision moved on is a conflict; a row the caller never loaded is not checked."""


EXPORT_SELECTION_MAX = 200
"""Most artifacts one `selection` export item may hold (the exhibit builder's bound)."""


class ExportSelectionIn(_In):
    """The rows ticked in the Evidence table (the review toolbar's selection): listed refs, or a
    Shift-range resolved on the server exactly as RP05 resolves it. Each artifact is exported as
    metadata only (its ref, kind and status; a message's event without labels and the trail
    entries of any viewing of its text). Never text, never labels."""

    kind: Literal["selection"]
    snapshot_id: str = Field(pattern=_DIGEST)
    """The snapshot the selection was made on (a range is positions in it)."""
    items: list[ArtifactRef] | None = Field(default=None, max_length=EXPORT_SELECTION_MAX)
    range: ReviewRangeIn | None = None

    @model_validator(mode="after")
    def _one_selection(self) -> ExportSelectionIn:
        if (self.items is None) == (self.range is None):
            raise ValueError("give either items or range")
        if self.items is not None and not self.items:
            raise ValueError("items is empty")
        return self


class ExportDependenciesIn(_In):
    """ER09: the case's evidence dependency graph and its distinct-source counts."""

    kind: Literal["dependencies"]
    result_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


class ExportReconstructionIn(_In):
    """Phase 08: the conversation reconstruction of the given exhibits (all when empty): its
    records, occurrence refs, checks and chronology constraints."""

    kind: Literal["reconstruction"]
    file_ids: list[str] = Field(default_factory=list, max_length=100)
    result_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")


ExportItemIn = Annotated[
    ExportCoverageIn
    | ExportTimelineIn
    | ExportMessageIn
    | ExportHypothesesIn
    | ExportDependenciesIn
    | ExportReconstructionIn
    | ExportSelectionIn,
    Field(discriminator="kind"),
]


class CaseExportRequest(_In):
    """Exactly the results to export, in this order. Nothing else from the case is included."""

    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    """The snapshot the selection was made on. When it is not the current one, every scoped
    result reads unavailable (`snapshot_changed`); message refs still resolve if their exact
    exhibit revision is in the case."""
    items: list[ExportItemIn] = Field(min_length=1, max_length=CASE_EXPORT_ITEMS_MAX)


class ExportAuditRef(_Out):
    """One audit-trail entry (its position and hash; the entry itself stays in the trail)."""

    event: str
    seq: int
    entry_sha256: str


class ExportSource(_Out):
    """Provenance of one exhibit named by the export: its revision in the current snapshot (None
    when it is no longer in the case) and the trail entries that added or deleted it."""

    file_id: str
    in_snapshot: SnapshotSource | None
    added: list[ExportAuditRef]
    deleted: list[ExportAuditRef]


class HypothesisSourceStatus(_Out):
    """Whether one source reference of a hypothesis matrix still resolves in the case (RP01
    `resolve_ref`; ER04)."""

    artifact_id: str
    file_id: str
    status: ResolveStatus


class ExportArtifact(_Out):
    """One artifact of a `selection` item: metadata only."""

    index: int
    """Position in the resolved selection (table order for a range)."""
    artifact_id: str
    ref: ArtifactRef
    kind: ArtifactKind | None
    """None when the artifact no longer resolves."""
    status: Literal["available", "unavailable"]
    reason: ExportItemReason | None = None
    event: dict[str, Any] | None = None
    """A message: its event metadata without display labels (as a `message` item)."""
    views: list[ExportAuditRef] = Field(default_factory=list)
    """A message: the trail entries recording that its text was shown to the examiner."""


class ExportItem(_Out):
    index: int
    """Position in the request's selection."""
    kind: Literal[
        "coverage",
        "timeline",
        "message",
        "hypotheses",
        "dependencies",
        "reconstruction",
        "selection",
    ]
    selection: dict[str, Any]
    """The selection as requested (ids, refs, UTC bounds and settings only)."""
    status: Literal["available", "unavailable"]
    reason: ExportItemReason | None = None
    observation_class: Literal["observed_fact", "derived_measurement", "examiner_assertion"]
    """coverage and message: source facts; timeline: a measurement; hypotheses: the examiner's
    assertions (ER04). No calibrated authorship results are exported here."""
    result: AnalysisResult | None = None
    """coverage / timeline / dependencies / reconstruction: the sealed result (None when
    unavailable)."""
    sources: list[EvidenceSourceStatus] | None = None
    """coverage / timeline: the scoped exhibits' readability when it was computed."""
    event: dict[str, Any] | None = None
    """message: the event's metadata without its display labels (no account label, no
    conversation name, never text). None when unavailable."""
    views: list[ExportAuditRef] = Field(default_factory=list)
    """message: the trail entries recording that its text was shown to the examiner."""
    hypotheses: HypothesisMatrix | None = None
    """hypotheses: the matrix as saved, with every entry and source ref (None when
    unavailable). Its statements are the examiner's text, not message text."""
    hypothesis_revision: int | None = None
    hypothesis_sources: list[HypothesisSourceStatus] | None = None
    """hypotheses: each distinct source ref once, with whether it still resolves."""
    saved: list[ExportAuditRef] = Field(default_factory=list)
    """hypotheses: the trail entries that saved this matrix (positions and hashes)."""
    artifacts: list[ExportArtifact] | None = None
    """selection: each ticked artifact once, in selection order (None when unavailable)."""


class ExportMethod(_Out):
    """What produced the export's content (all fixed per build)."""

    export_version: Literal["case-export-v1"] = CASE_EXPORT_VERSION
    parser_version: str
    projection_revision: str
    timeline_revision: str
    build_id: str
    api_version: str
    canonicalization: Literal["json-sorted-keys-compact-utf8"] = "json-sorted-keys-compact-utf8"
    """Keys sorted, no whitespace, UTF-8 without ASCII escaping (the audit trail's form)."""


class CaseExportDocument(_Out):
    """The exported content: a fixed function of the case state and the selection (no export
    time, no examiner), so the same selection on the same snapshot gives the same bytes."""

    export_version: Literal["case-export-v1"] = CASE_EXPORT_VERSION
    case_id: str
    snapshot: CaseSnapshot
    """The case's current snapshot when exported."""
    selected_snapshot_id: str | None
    method: ExportMethod
    sources: list[ExportSource]
    items: list[ExportItem]
    contains_message_text: Literal[False] = False
    limits: str


class CaseExportResponse(_Out):
    """The document, its SHA-256 over its canonical JSON, and the `case_exported` trail entry
    that recorded it (written before this response)."""

    document: CaseExportDocument
    document_sha256: str
    audit: ExportAuditRef


class CaseHeatmapResponse(_Out):
    """Weekday x local-hour counts for one scope (Phase 02, handoff 3). Each cell's
    `selection` drills into its records through `/timeline/records`."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: HeatmapResult


class CaseEventWindowsResponse(_Out):
    """Counts before and after an examiner-annotated event time (Phase 02, handoff 3)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: EventWindowsResult


class CaseTurnLatencyResponse(_Out):
    """Within-conversation change-of-speaker latency (Phase 02, handoff 3)."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: TurnLatencyResult


class CaseCommunicationsResponse(_Out):
    """The one-hop communications view of one focus account (Phase 05). `result` is a
    `communication_edges` AnalysisResult: counts, edge availability and the capped graph; the
    complete edge table and each edge's records are separate paged routes in the same
    snapshot. Metadata only, never message text."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: CommunicationsResult
    time_policy: TimelineTimePolicy
    """The case time policy the view was read under: in a dated range, assumed times count
    only under `explicit_and_assumed`."""


class CommunicationEdgesPage(_Out):
    """One page of the complete edge table for a focus account, in the requested order.
    `n_edges` is every edge matching the query (before paging)."""

    snapshot_id: str
    scope: EvidenceScope
    focus: CommunicationAccount
    edge_types_requested: list[EdgeType]
    sort: EdgeSort
    sources: list[EvidenceSourceStatus]
    edges: list[CommunicationEdge]
    n_edges: int
    next_cursor: str | None = None


class CommunicationEdgeRecordsPage(_Out):
    """One page of the records behind one edge (metadata only, no text). `n_records` equals
    the edge's `n_records` in the same snapshot and scope. `conversations` lists the shared
    group conversations of a co-posting edge (at most 200; `n_conversations` is the total)."""

    snapshot_id: str
    scope: EvidenceScope
    focus: CommunicationAccount
    edge: CommunicationEdge
    sources: list[EvidenceSourceStatus]
    records: list[CommunicationRecord]
    n_records: int
    conversations: list[CoPostConversation] = []
    n_conversations: int = 0
    next_cursor: str | None = None


class CommunicationAccountsPage(_Out):
    """One page of the scoped accounts a communications view can focus on, ordered by exhibit
    number, label and ref. The same label in two exhibits is two accounts."""

    snapshot_id: str
    scope: EvidenceScope
    sources: list[EvidenceSourceStatus]
    accounts: list[CommunicationAccountSummary]
    n_accounts: int
    next_cursor: str | None = None
    identity_basis: dict[str, IdentityBasis] = {}
    """Account ref -> identity basis, for the accounts on this page (see
    `SpeakerSummary.identity_basis`). Kept beside the hashed account contract, not in it."""


class CaseWritingFeaturesResponse(_Out):
    """Descriptive writing-feature profile for one scope of the case's current snapshot
    (Phase 09). `result` is a `writing_features` AnalysisResult; it states that it is
    descriptive only and has no reference cohort. No message text is returned."""

    snapshot: CaseSnapshot
    sources: list[EvidenceSourceStatus]
    result: WritingFeaturesResult


class CaseWritingFeaturesSensitivityResponse(CaseWritingFeaturesResponse):
    """The baseline response plus the reuse-sensitivity view (only when `sensitivity` is
    requested). The baseline fields are exactly those of a request without it."""

    sensitivity: WritingSensitivity


class WritingFeatureRecordsPage(_Out):
    """One page of the messages behind a writing-feature row: references with their
    numerator and denominator (metadata only, no text), in evidence order (UTC time, exhibit
    number, source ordinal). Text is read per message through the audited message view."""

    snapshot_id: str
    scope: EvidenceScope
    feature: str
    eligibility: EligibilityPolicy
    applicability: Applicability
    sources: list[EvidenceSourceStatus]
    records: list[WritingFeatureRecord]
    n_records: int
    next_cursor: str | None = None


# -- BT01 device logs and clock reconciliation (experimental) ---------------------------------

DEVICE_RECORDS_PAGE_MAX = 500
"""Most device records on one page."""


class DeviceLogOut(_Out):
    """A device-log exhibit as the case keeps it: identity, size and the examiner's reading."""

    file_id: str
    filename: str
    added_at: datetime
    sha256: str
    n_bytes: int
    declaration: DeviceLogDeclaration
    n_records: int
    n_time_unreadable: int
    n_time_absent: int


class DeviceLogSourceStatus(_Out):
    file_id: str
    status: Literal["available", "unavailable"]
    reason: EvidenceSourceProblem | None = None
    n_records: int | None = None


class DeviceRecordsPage(_Out):
    """Device records (locators, native readings and the declared label column) of the case's
    device-log snapshot, in exhibit then source-row order."""

    snapshot: CaseSnapshot
    logs: list[DeviceLogOut]
    sources: list[DeviceLogSourceStatus]
    records: list[DeviceRecord]
    n_records: int
    offset: int
    next_offset: int | None = None


class ClockReconcileRequest(_In):
    """Examiner declarations for one reconciliation. Nothing is matched automatically."""

    snapshot_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    reference_file_id: str = Field(pattern=r"^E[1-9][0-9]{0,3}$")
    anchors: list[ClockAnchorDeclaration] = Field(max_length=CLOCK_ANCHORS_MAX)
    resets: list[ClockResetDeclaration] = Field(default=[], max_length=CLOCK_RESETS_MAX)
    targets: list[DeviceRecordRef] = Field(min_length=1, max_length=CLOCK_TARGETS_MAX)
    model: Literal["offset"] = "offset"
    """Offset-only. Drift is not offered in this slice."""


class CaseClocksResponse(_Out):
    """A `clock_reconciliation` result (experimental) over the case's device-log snapshot."""

    snapshot: CaseSnapshot
    sources: list[DeviceLogSourceStatus]
    result: ClocksResult
