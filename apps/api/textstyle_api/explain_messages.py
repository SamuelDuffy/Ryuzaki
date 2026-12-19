"""Message contributions (I3): which messages move one comparison's likelihood ratio.

POST /v1/explain/messages takes the inputs of POST /v1/comparisons for one pair (no pooling),
runs the same pipeline with the deployed scorer's windows and encoder, and keeps each message's
LUAR document vector from that one encoding pass. Leaving a message out reruns only LUAR's set
head (attention, max, linear) on the cached vectors, so the explanation costs little more than
the score. Validated as faithful on validation pairs (docs/notes/R3.md, R3b.md).

contribution(i) = log10 LR(all scored messages) - log10 LR(message i left out of its side),
with the calibrator held at the case's sizes, so it measures the message and not the size
change. It explains the model's score, not authorship: a message can pull because of its topic.

Returned are positions only (the reader's message `index`), never text; nothing is logged but
counts. For a saved case the viewing is recorded (`content_viewed`, kind
`message_contributions`) for both files before anything is returned. `Cache-Control: no-store`.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal, Protocol, runtime_checkable

import numpy as np
import numpy.typing as npt
from fastapi import APIRouter, File, Form, Response, UploadFile
from textstyle_core.ingest import ParseResult
from textstyle_core.normalize import classify
from textstyle_core.schemas import ComparisonReport, Message, Window
from textstyle_core.scoring import EmbeddingCosineScorer

from .cases import Store
from .conversations import ConversationFacts, facts_for
from .errors import ApiError, error_responses
from .log_redaction import SafeStr
from .parsing import prepare_side
from .routes import Svc, _check_speaker, _parse, _read_upload, mapping_form
from .scoring_wiring import LuarPipeline
from .transport import (
    CASE_FILE_ID_PATTERN,
    CASE_ID_PATTERN,
    MessageContribution,
    MessageExplanation,
)

log = logging.getLogger("textstyle_api.explain_messages")

explain_messages_router = APIRouter(prefix="/v1", tags=["comparisons"])

NOTE = (
    "How much each message moves this likelihood ratio (log10, leaving that message out). It "
    "explains the model's score for this sample, not authorship: a message can pull because "
    "of its topic, and a different sample can rank messages differently."
)

F32 = npt.NDArray[np.float32]


@runtime_checkable
class DocumentEncoder(Protocol):
    """An encoder that can return per-message document vectors from its scoring pass and
    re-embed subsets of them (core LuarEncoder)."""

    name: str
    revision: str

    def encode(self, windows: Sequence[Window], messages: Mapping[str, Message]) -> F32: ...

    def encode_with_documents(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> tuple[F32, list[F32]]: ...

    def set_embeddings(self, documents: F32, sets: Sequence[Sequence[int]]) -> F32: ...


class _Capture:
    """Encoder in the scorer's place: the deployed encode output, plus the document vectors
    of the same pass, kept per window for the explanation (vectors and ids only)."""

    def __init__(self, inner: DocumentEncoder) -> None:
        self.inner = inner
        self.name = inner.name
        self.revision = inner.revision
        self.windows: list[tuple[Window, F32]] = []

    def encode(self, windows: Sequence[Window], messages: Mapping[str, Message]) -> F32:
        emb, docs = self.inner.encode_with_documents(windows, messages)
        self.windows.extend(zip(windows, docs, strict=True))
        return emb


def _document_encoder(encoder: Any) -> DocumentEncoder | None:
    """The encoder behind the deployed scorer, unwrapping caches (CachingEncoder.inner)."""
    while encoder is not None:
        if isinstance(encoder, DocumentEncoder):
            return encoder
        encoder = getattr(encoder, "inner", None)
    return None


def _fitted_for(bundle: dict[str, Any], population: str | None) -> Any | None:
    """The calibration the pipeline used, found by its population (default route or band)."""
    for pol in bundle.get("policies", {}).values():
        for fitted in [pol["fitted"], *(b["fitted"] for b in pol.get("bands") or [])]:
            if fitted.policy.population == population:
                return fitted
    return None


def _reader_index(parsed: ParseResult) -> dict[int, int]:
    """Parsed-file position -> the reader's `index` (1-based among the file's usable messages,
    as POST /v1/account-messages numbers them)."""
    out: dict[int, int] = {}
    for raw in parsed.messages:
        if classify(raw.text, raw.speaker).reason is None:
            out[raw.index] = len(out) + 1
    return out


def _parsed_position(message_id: str) -> int:
    """core select_speaker names messages `{source_id}_m{index:06d}`."""
    return int(message_id.rsplit("_m", 1)[1])


def _cos(a: F32, b: F32) -> npt.NDArray[np.float64]:
    a64, b64 = a.astype(np.float64), b.astype(np.float64)
    a64 = a64 / np.maximum(np.linalg.norm(a64, axis=-1, keepdims=True), 1e-12)
    b64 = b64 / np.maximum(np.linalg.norm(b64, axis=-1, keepdims=True), 1e-12)
    return np.asarray((a64 * b64).sum(axis=-1), dtype=np.float64)


def leave_one_out(
    enc: DocumentEncoder,
    docs_k: F32,
    docs_q: F32,
    llr: Any,
    threshold: float | None,
    supports: bool,
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], float | None, bool]:
    """Contributions (known, questioned) in log10 LR, top-3 share, and whether a SUPPORTS rests
    on its two most supporting messages. A side of one message has no leave-one-out."""
    nk, nq = len(docs_k), len(docs_q)
    full_k, full_q = list(range(nk)), list(range(nq))
    loo_k = [full_k[:i] + full_k[i + 1 :] for i in full_k] if nk > 1 else []
    loo_q = [full_q[:i] + full_q[i + 1 :] for i in full_q] if nq > 1 else []
    ek = enc.set_embeddings(docs_k, [full_k, *loo_k])
    eq = enc.set_embeddings(docs_q, [full_q, *loo_q])
    base = float(llr(float(_cos(ek[0], eq[0]))))
    ck = np.array([base - llr(float(c)) for c in _cos(ek[1:], eq[0:1])]) if loo_k else np.zeros(0)
    cq = np.array([base - llr(float(c)) for c in _cos(ek[0:1], eq[1:])]) if loo_q else np.zeros(0)
    allc = np.concatenate([ck, cq])
    a = np.sort(np.abs(allc))[::-1]
    share = float(a[:3].sum() / a.sum()) if a.size and a.sum() > 0 else None
    rests = False
    if supports and threshold is not None and allc.size >= 2:
        top2 = np.argsort(-allc, kind="stable")[:2]
        rk = {int(j) for j in top2 if j < len(ck)}
        rq = {int(j) - len(ck) for j in top2 if j >= len(ck)}
        keep_k = [i for i in full_k if i not in rk]
        keep_q = [i for i in full_q if i not in rq]
        if keep_k and keep_q:
            after = float(
                _cos(
                    enc.set_embeddings(docs_k, [keep_k])[0], enc.set_embeddings(docs_q, [keep_q])[0]
                )
            )
            rests = bool(llr(after) < threshold)
    return ck, cq, share, rests


def _unavailable(report: ComparisonReport, reason: str | None) -> MessageExplanation:
    return MessageExplanation(
        status="unavailable",
        reason=reason,
        calibration_population=report.calibration_population,
        decision=report.decision,
        log10_likelihood_ratio=report.log10_likelihood_ratio,
        support_threshold_log10_lr=None,
        known=[],
        questioned=[],
        top3_share=None,
        rests_on_two=None,
        note=NOTE,
    )


def explain(
    pipe: LuarPipeline,
    sides: tuple[tuple[Any, Any, ParseResult], tuple[Any, Any, ParseResult]],
    declared_register: str | None,
    conversation: ConversationFacts | None = None,
) -> MessageExplanation:
    """Run the deployed pipeline once with a capturing encoder, then leave one message out.
    `conversation`: the sides' conversation metadata, as the comparison passes it."""
    (ca, qa, pa), (cb, qb, pb) = sides
    base = pipe.scorer
    enc = _document_encoder(getattr(base, "encoder", None))
    if not isinstance(base, EmbeddingCosineScorer) or enc is None:
        report = pipe(
            ca, qa, cb, qb, declared_register=declared_register, conversation=conversation
        )
        return _unavailable(report, "not_supported_by_profile")
    cap = _Capture(enc)
    scorer = EmbeddingCosineScorer(cap, base.windower, pooling=base.pooling)
    report = LuarPipeline(pipe.bundle, scorer, pipe.model_version, pipe.bundle_sha256)(
        ca, qa, cb, qb, declared_register=declared_register, conversation=conversation
    )
    if report.log10_likelihood_ratio is None:
        return _unavailable(report, report.abstention_reason)
    by_corpus: dict[str, list[tuple[Window, F32]]] = {}
    for w, d in cap.windows:
        by_corpus.setdefault(w.corpus_id, []).append((w, d))
    wk, wq = by_corpus.get(ca.corpus_id, []), by_corpus.get(cb.corpus_id, [])
    if len(wk) != 1 or len(wq) != 1:
        return _unavailable(report, "multiple_windows")
    fitted = _fitted_for(pipe.bundle, report.calibration_population)
    if fitted is None:
        return _unavailable(report, "not_supported_by_profile")
    (win_k, docs_k), (win_q, docs_q) = wk[0], wq[0]
    nk, nq = len(win_k.message_ids), len(win_q.message_ids)

    def llr(cos: float) -> float:
        return float(fitted.log10_lr({"E2": cos}, nk, nq))

    threshold = float(fitted.policy.support_log10_lr)
    ck, cq, share, rests = leave_one_out(
        enc, docs_k, docs_q, llr, threshold, report.decision == "SUPPORTS"
    )

    def items(win: Window, parsed: ParseResult, c: npt.NDArray[np.float64]) -> list[Any]:
        idx = _reader_index(parsed)
        return [
            MessageContribution(index=idx[_parsed_position(mid)], contribution=round(float(v), 6))
            for mid, v in zip(win.message_ids, c, strict=True)
        ]

    return MessageExplanation(
        status="available",
        reason=None,
        calibration_population=report.calibration_population,
        decision=report.decision,
        log10_likelihood_ratio=report.log10_likelihood_ratio,
        support_threshold_log10_lr=threshold,
        known=items(win_k, pa, ck),
        questioned=items(win_q, pb, cq),
        top3_share=None if share is None else round(share, 4),
        rests_on_two=rests,
        note=NOTE,
    )


_REGISTER = Literal[
    "sms", "email", "email_technical", "forum", "irc", "essay", "wiki_article", "wiki_talk"
]
_FILE_ID = Annotated[str | None, Form(pattern=CASE_FILE_ID_PATTERN)]


@explain_messages_router.post(
    "/explain/messages",
    response_model=MessageExplanation,
    responses=error_responses(400, 404, 413, 415, 422, 500),
    summary="How much each scored message moves one comparison's likelihood ratio (no text)",
)
async def explain_messages(
    response: Response,
    svc: Svc,
    store: Store,
    file_a: Annotated[UploadFile, File()],
    file_b: Annotated[UploadFile, File()],
    speaker_a: Annotated[str, Form(min_length=1, max_length=200)],
    speaker_b: Annotated[str, Form(min_length=1, max_length=200)],
    model_profile: Annotated[str, Form(max_length=100)] = "luar",
    writing_register: Annotated[
        _REGISTER | None, Form(description="As for POST /v1/comparisons.")
    ] = None,
    mapping_a: Annotated[str | None, Form(max_length=2000)] = None,
    mapping_b: Annotated[str | None, Form(max_length=2000)] = None,
    case_id: Annotated[
        str | None,
        Form(
            pattern=CASE_ID_PATTERN,
            description="Saved case both files belong to: the viewing is recorded in its history "
            "for each file (hashed account, how many messages; never text or positions).",
        ),
    ] = None,
    known_file_id: _FILE_ID = None,
    questioned_file_id: _FILE_ID = None,
) -> MessageExplanation:
    """Inputs of POST /v1/comparisons for one unpooled pair. Message text is never returned,
    logged or kept; only reader positions and numbers."""
    response.headers["Cache-Control"] = "no-store"
    if case_id is not None and (known_file_id is None or questioned_file_id is None):
        raise ApiError(
            400, "malformed_request", "case_id needs known_file_id and questioned_file_id."
        )
    store.check_view(case_id, known_file_id)
    store.check_view(case_id, questioned_file_id)
    profile = svc.profiles.get(model_profile)
    if profile is None:
        raise ApiError(422, "unknown_model_profile", "model_profile is not available.")
    if not isinstance(profile.pipeline, LuarPipeline):
        raise ApiError(
            422, "explanation_unavailable", "This model profile has no message explanation."
        )
    fm_a, fm_b = mapping_form(mapping_a, "mapping_a"), mapping_form(mapping_b, "mapping_b")
    data_a, fmt_a = await _read_upload(file_a, "file_a", svc, fm_a)
    data_b, fmt_b = await _read_upload(file_b, "file_b", svc, fm_b)
    parsed_a = _parse(svc, data_a, fmt_a, "file_a", fm_a)
    parsed_b = _parse(svc, data_b, fmt_b, "file_b", fm_b)
    _check_speaker(parsed_a, speaker_a, "speaker_a")
    _check_speaker(parsed_b, speaker_b, "speaker_b")
    ca, qa = prepare_side(
        parsed_a,
        speaker_a,
        corpus_id="explain-A",
        author_slot="A",
        quality_config=svc.settings.quality,
    )
    cb, qb = prepare_side(
        parsed_b,
        speaker_b,
        corpus_id="explain-B",
        author_slot="B",
        quality_config=svc.settings.quality,
    )
    try:
        conv = facts_for([(parsed_a, speaker_a, data_a)], [(parsed_b, speaker_b, data_b)])
        out = explain(
            profile.pipeline, ((ca, qa, parsed_a), (cb, qb, parsed_b)), writing_register, conv
        )
    except Exception as e:
        log.error("explain failed type=%s", SafeStr(type(e).__name__))
        raise ApiError(500, "internal_error", "Explaining the comparison failed.") from None
    if case_id is not None and known_file_id is not None and questioned_file_id is not None:
        # Recorded before anything is returned, as for the reader's own pages.
        store.record_view(
            case_id, known_file_id, data_a, "message_contributions", len(out.known), speaker_a
        )
        store.record_view(
            case_id,
            questioned_file_id,
            data_b,
            "message_contributions",
            len(out.questioned),
            speaker_b,
        )
    log.info(
        "explain status=%s n_known=%d n_questioned=%d",
        SafeStr(out.status),
        len(out.known),
        len(out.questioned),
    )
    return out
