"""Cross-comparison inside a saved case: one questioned account (or every account of a file)
against every account of another file. Each pair goes through exactly the single-comparison
pipeline (`scoring.compare`: quality, register and AI-text gates, calibrated LR, decision
policy); nothing here adds a score or a threshold.

It is a lead list. Testing one account against many multiplies the chance that some stranger
passes, so the client must present it as candidates for a full comparison, never as a finding.

Accounts below the quality gate are listed with a reason and never paired (saves the work and
the pair would be INCONCLUSIVE anyway). The run is capped at CROSS_MAX_PAIRS pairs and
`plan_only` returns the counts without running anything, so the client can say up front how
big the job is.

Planning is bounded (T09): each parsed file is grouped by speaker in one pass, each account
is selected and prepared once (in one file, the questioned accounts reuse the candidates'
preparation), an account whose eligible messages are below the gate's message floor is never
windowed, the pair count is arithmetic, and the cap is checked before any pair is built or
scored. File reading, parsing and preparation run off the event loop.

Audit: one `cross_compare_run` case event with file ids, account hash, counts and decision
tallies. Never message text or account names in clear (CLAUDE.md rule 4).
"""

from __future__ import annotations

import json
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any

from starlette.concurrency import run_in_threadpool
from textstyle_core.ingest import (
    ParseResult,
    RawMessage,
    below_message_floor,
    group_by_speaker,
    prepare_selection,
    select_speaker,
)
from textstyle_core.ingest.parsers import identity_basis
from textstyle_core.schemas import Corpus, QualityReport
from textstyle_core.schemas.account_identity import IdentityBasis

from .audit import sha256_hex
from .cases import CaseIdPath, CaseStore, Store, _audit_failed, _get, cases_router
from .conversations import ConversationFacts, SideConversations, account_conversations
from .embed_cache import CachingEncoder
from .errors import ApiError, error_responses
from .log_redaction import SafeStr
from .parsing import refine_format
from .routes import _SUFFIXES, Svc, _parse
from .scoring import ModelProfile, compare
from .specs import new_screening, with_pair_refs
from .transport import (
    CROSS_MAX_PAIRS,
    ChatFormat,
    CrossAccount,
    CrossCompareRequest,
    CrossCompareResponse,
    CrossPair,
    FieldMapping,
)

log = logging.getLogger("textstyle_api.cross")


def _read_case_file(
    svc: Svc, store: CaseStore, case: dict[str, Any], file_id: str
) -> tuple[ParseResult, dict[str, Any], ChatFormat]:
    """The parsed file, the screening facts (SHA-256 and mapping) of the exact bytes and
    mapping parsed (the screen records these, never a later read of the file), and the format
    it was read as."""
    f = next((x for x in case["files"] if x["file_id"] == file_id), None)
    data = None if f is None else store.file_bytes(case["case_id"], file_id)
    if f is None or data is None:
        raise ApiError(404, "not_found", f"{file_id} is not a file of this case.")
    name = str(f["filename"]).lower()
    mapping = None if f.get("mapping") is None else FieldMapping.model_validate(f["mapping"])
    fmt: ChatFormat
    if mapping is not None:
        fmt = "mapped"
    else:
        base = next((v for s, v in _SUFFIXES.items() if name.endswith(s)), None)
        if base is None:
            raise ApiError(415, "unsupported_media_type", f"{file_id}: unsupported file type.")
        fmt = refine_format(base, name, data)
    facts = {"file_id": file_id, "sha256": sha256_hex(data), "mapping": f.get("mapping")}
    return _parse(svc, data, fmt, file_id, mapping), facts, fmt


Side = tuple[str, Corpus, QualityReport, SideConversations]


@dataclass(frozen=True)
class _Account:
    """One (file, exact speaker) account, selected and prepared once for the whole run."""

    name: str
    index: int
    """Position among the accounts listed for its side (names the corpus id)."""
    n_messages: int
    """Eligible messages after cleaning."""
    corpus: Corpus | None
    quality: QualityReport | None
    """Both None when the account is below the gate's message floor (never windowed)."""
    conversations: SideConversations | None = None
    """The account's conversation metadata (forum same-conversation condition)."""
    identity_basis: IdentityBasis = "display_name_only"
    """What tells the account apart in its file (see `CrossAccount.identity_basis`)."""

    @property
    def usable(self) -> bool:
        return self.quality is not None and self.quality.sufficient

    def side(self, slot: str) -> Side:
        """The account as one side of a pair, labelled as `prepare_side` labels it."""
        if self.corpus is None or self.quality is None:
            raise ValueError("an account below the message floor is never a pair side")
        if self.conversations is None:
            raise ValueError("a pair side needs its conversation metadata")
        corpus = self.corpus.model_copy(
            update={
                "corpus_id": f"cross-{slot}-{self.index}",
                "author_slot": "A" if slot == "k" else "B",
            }
        )
        return (self.name, corpus, self.quality, self.conversations)


def _accounts(
    svc: Svc,
    parsed: ParseResult,
    groups: dict[str, tuple[RawMessage, ...]],
    names: list[str],
    slot: str,
    sha256: str,
    importer: str,
) -> list[_Account]:
    """Prepare `names` of one parsed file exactly as `parsing.prepare_side` does, reading each
    account's own messages from `groups` (`group_by_speaker(parsed)`, one pass per file)."""
    cfg = svc.settings.quality
    out = []
    for i, name in enumerate(names):
        basis = identity_basis(importer, groups[name][0])
        sel = select_speaker(parsed, name, author_id=name, platform="upload", groups=groups)
        if below_message_floor(len(sel.messages), cfg):
            out.append(_Account(name, i, len(sel.messages), None, None, identity_basis=basis))
            continue
        prepared = prepare_selection(
            parsed,
            sel,
            corpus_id=f"cross-{slot}-{i}",
            author_slot="A" if slot == "k" else "B",
            quality_config=cfg,
        )
        conv = account_conversations([(groups[name], parsed.source_id, sha256)])
        out.append(
            _Account(name, i, len(sel.messages), prepared.corpus, prepared.quality, conv, basis)
        )
    return out


@dataclass(frozen=True)
class _Plan:
    same_file: bool
    questioned: list[_Account]
    candidates: list[_Account]
    n_pairs: int
    n_messages_to_read: int
    files: tuple[dict[str, Any], dict[str, Any]]
    """Screening facts of the questioned and candidates files, from the bytes parsed here."""


def _plan(svc: Svc, store: CaseStore, case: dict[str, Any], body: CrossCompareRequest) -> _Plan:
    """Read, parse and prepare both sides and count the work, without building any pair.

    CPU-bound; the route runs it in the threadpool.
    """
    parsed_q, facts_q, fmt_q = _read_case_file(svc, store, case, body.questioned_file_id)
    same_file = body.candidates_file_id == body.questioned_file_id
    parsed_k, facts_k, fmt_k = (
        (parsed_q, facts_q, fmt_q)
        if same_file
        else _read_case_file(svc, store, case, body.candidates_file_id)
    )
    groups_q = group_by_speaker(parsed_q)
    groups_k = groups_q if same_file else group_by_speaker(parsed_k)
    names_q = list(groups_q)  # order of first appearance
    if body.account is not None:
        if body.account not in groups_q:
            # Exact name only; the name is not echoed back.
            raise ApiError(422, "speaker_not_found", "account has no messages in its file.")
        names_q = [body.account]
    candidates = _accounts(svc, parsed_k, groups_k, list(groups_k), "k", facts_k["sha256"], fmt_k)
    if same_file:
        # Same file, same exact speaker: the same account. Reuse its preparation.
        by_name = {a.name: a for a in candidates}
        questioned = [
            _Account(
                n,
                i,
                by_name[n].n_messages,
                by_name[n].corpus,
                by_name[n].quality,
                by_name[n].conversations,
                by_name[n].identity_basis,
            )
            for i, n in enumerate(names_q)
        ]
    else:
        questioned = _accounts(svc, parsed_q, groups_q, names_q, "q", facts_q["sha256"], fmt_q)
    use_q = {a.name for a in questioned if a.usable}
    use_k = {a.name for a in candidates if a.usable}
    # Arithmetic, not enumeration; names are distinct within a side.
    n_pairs = len(use_q) * len(use_k) - (len(use_q & use_k) if same_file else 0)
    # Each distinct account is read once (embeddings are cached); in one file, the questioned
    # accounts are among the candidates.
    n_read = sum(a.n_messages for a in candidates if a.usable) + (
        0 if same_file else sum(a.n_messages for a in questioned if a.usable)
    )
    return _Plan(same_file, questioned, candidates, n_pairs, n_read, (facts_q, facts_k))


def _ordered(pairs: list[CrossPair]) -> list[CrossPair]:
    """Group pairs by reference population, first appearance first, pairs without a ratio last.

    File order is kept inside each group. Pairs are never sorted by strength: this is exploratory
    screening, and ratios calibrated on different populations are not comparable (T01).
    """
    first: dict[str, int] = {}
    for p in pairs:
        if p.log10_likelihood_ratio is not None and p.calibration_population:
            first.setdefault(p.calibration_population, len(first))

    def key(p: CrossPair) -> int:
        if p.log10_likelihood_ratio is None or not p.calibration_population:
            return len(first)
        return first[p.calibration_population]

    return sorted(pairs, key=key)


def _run(
    profile: ModelProfile,
    questioned: list[Side],
    candidates: list[Side],
    same_file: bool,
    register: str | None,
) -> list[CrossPair]:
    pairs = []
    for qname, qc, qq, qv in questioned:
        for kname, kc, kq, kv in candidates:
            if same_file and qname == kname:
                continue
            # Candidate = KNOWN writing (file A of the pipeline), questioned = file B.
            rep = compare(
                profile,
                kc,
                kq,
                qc,
                qq,
                declared_register=register,
                conversation=ConversationFacts(known=kv, questioned=qv),
            )
            sim = next((c.raw_score for c in rep.components), None)
            pairs.append(
                CrossPair(
                    questioned=qname,
                    candidate=kname,
                    decision=rep.decision,
                    abstention_reason=rep.abstention_reason,
                    log10_likelihood_ratio=rep.log10_likelihood_ratio,
                    calibration_population=rep.calibration_population,
                    similarity=sim,
                    n_questioned=len(qc.messages),
                    n_candidate=len(kc.messages),
                )
            )
    return _ordered(pairs)


@cases_router.post(
    "/{case_id}/cross-compare",
    response_model=CrossCompareResponse,
    responses=error_responses(400, 404, 415, 422, 500),
    summary="Compare one account (or all accounts) of a file with every account of another file",
)
async def cross_compare(
    case_id: CaseIdPath, body: CrossCompareRequest, svc: Svc, store: Store
) -> CrossCompareResponse:
    case = _get(store, case_id)
    profile = svc.profiles.get(body.model_profile)
    if profile is None:
        raise ApiError(422, "unknown_model_profile", "model_profile is not available.")
    plan = await run_in_threadpool(_plan, svc, store, case, body)
    n_pairs, n_read, same_file = plan.n_pairs, plan.n_messages_to_read, plan.same_file
    accounts = [
        CrossAccount(
            side=side,
            account=a.name,
            identity_basis=a.identity_basis,
            n_messages=a.n_messages,
            usable=a.usable,
            reason=None if a.usable else "insufficient_input",
        )
        for side, group in (("questioned", plan.questioned), ("candidate", plan.candidates))
        for a in group
    ]
    mode = "one_vs_all" if body.account is not None else "all_vs_all"
    base: dict[str, Any] = {
        "mode": mode,
        "model_profile": profile.model_profile,
        "model_version": profile.model_version,
        "is_mock": profile.is_mock,
        "accounts": accounts,
        "n_pairs": n_pairs,
        "n_messages_to_read": n_read,
        "max_pairs": CROSS_MAX_PAIRS,
    }
    if body.plan_only:
        return CrossCompareResponse(**base, planned_only=True, pairs=[], elapsed_ms=None)
    if n_pairs > CROSS_MAX_PAIRS:
        raise ApiError(
            422,
            "too_many_pairs",
            f"{n_pairs} pairs is more than {CROSS_MAX_PAIRS}; pick one questioned account or a "
            "smaller file.",
        )

    # Under the cap: only now are the usable accounts turned into pair sides.
    use_q = [a.side("q") for a in plan.questioned if a.usable]
    use_k = [a.side("k") for a in plan.candidates if a.usable]
    enc = getattr(profile.scorer, "encoder", None)
    cache = enc if isinstance(enc, CachingEncoder) else None
    before = (cache.hits, cache.misses) if cache else (0, 0)
    t0 = time.perf_counter()
    try:
        pairs = await run_in_threadpool(
            _run, profile, use_q, use_k, same_file, body.writing_register
        )
    except Exception as e:
        log.error(
            "cross-compare failed case=%s type=%s", SafeStr(case_id), SafeStr(type(e).__name__)
        )
        raise ApiError(500, "internal_error", "Scoring failed.") from None
    elapsed = (time.perf_counter() - t0) * 1000
    cache_stats = (
        {"reused": cache.hits - before[0], "computed": cache.misses - before[1]} if cache else None
    )
    tally = Counter(p.decision for p in pairs)
    # T02: keep what was screened, so a pair can be specified from it (opaque pair_ref).
    names = ([s[0] for s in use_q], [s[0] for s in use_k])
    screening = new_screening(svc, store, plan.files, body, profile, names, len(pairs))
    pairs = with_pair_refs(screening, pairs)
    try:
        store.record(
            case_id,
            "cross_compare_run",
            mode=mode,
            questioned_file_id=body.questioned_file_id,
            candidates_file_id=body.candidates_file_id,
            account_sha256=None if body.account is None else sha256_hex(body.account),
            n_pairs=len(pairs),
            n_accounts_skipped=sum(1 for a in accounts if not a.usable),
            decisions=json.loads(json.dumps(dict(sorted(tally.items())))),
            model_profile=profile.model_profile,
            model_version=profile.model_version,
            declared_register=body.writing_register,
            screening_id=screening["screening_id"],
        )
        store.add_screening(case_id, screening)
    except OSError:
        raise _audit_failed() from None
    log.info(
        "cross-compare case=%s mode=%s pairs=%d ms=%d",
        SafeStr(case_id),
        SafeStr(mode),
        len(pairs),
        int(elapsed),
    )
    return CrossCompareResponse(
        **base,
        planned_only=False,
        pairs=pairs,
        elapsed_ms=elapsed,
        encoder_cache=cache_stats,
        screening_id=screening["screening_id"],
    )
