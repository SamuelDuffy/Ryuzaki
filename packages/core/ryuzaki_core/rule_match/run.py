"""Run a parsed profile over a bounded set of exhibits.

Order and limits are deterministic: exhibits are taken in the order asked, each checked
against the byte limits before it is read. Outcomes are complete; the candidate list stops at
`max_candidates` (the payload then says so, and the outcome table still shows every match). Only
YARA's per-exhibit timeout depends on the machine; it is a backstop behind the byte limits.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..schemas.evidence import digest_id
from ..schemas.rule_match import (
    MatchCitation,
    Outcome,
    RuleCandidate,
    RuleOutcome,
    RuleTarget,
    TargetReason,
    TargetStatus,
)
from . import sigma, yara_scan
from .profile import LoadedRule, ParsedProfile

_RESOURCE: frozenset[TargetReason] = frozenset({"line_bytes", "records", "evaluations"})


@dataclass(frozen=True)
class Target:
    file_id: str
    file_sha256: str
    n_bytes: int
    data: bytes | None
    """None when the exhibit's bytes are not in the case (or no longer match its hash)."""


@dataclass(frozen=True)
class RunOutput:
    targets: tuple[RuleTarget, ...]
    outcomes: tuple[RuleOutcome, ...]
    candidates: tuple[RuleCandidate, ...]
    candidates_truncated: bool


@dataclass
class _Hits:
    n: int
    citations: list[MatchCitation]


def _candidate(profile_sha256: str, rule: LoadedRule, t: Target, hits: _Hits) -> RuleCandidate:
    rule_id = rule.info.rule_id
    assert rule_id is not None
    return RuleCandidate(
        candidate_id=digest_id(
            {
                "profile": profile_sha256,
                "rule": [rule.info.ordinal, rule.info.rule_sha256],
                "file": [t.file_id, t.file_sha256],
            }
        ),
        rule_ordinal=rule.info.ordinal,
        rule_id=rule_id,
        rule_sha256=rule.info.rule_sha256,
        file_id=t.file_id,
        file_sha256=t.file_sha256,
        n_hits=hits.n,
        citations=tuple(hits.citations),
        citations_truncated=hits.n > len(hits.citations),
    )


def _sigma_hits(
    profile: ParsedProfile, rules: list[LoadedRule], data: bytes
) -> tuple[dict[int, _Hits], int]:
    """Hits per rule ordinal and the number of records (raises `sigma.LogRefused`)."""
    limits = profile.limits
    records = sigma.read_log(
        data, max_records=limits.max_records, max_line_bytes=limits.max_line_bytes
    )
    if len(records) * len(rules) > limits.max_evaluations:
        raise sigma.LogRefused("evaluations")
    out: dict[int, _Hits] = {}
    for rule in rules:
        compiled = rule.sigma_rule
        assert compiled is not None
        hits = _Hits(0, [])
        for rec in records:
            held = compiled.evaluate(rec.values)
            if held is None:
                continue
            hits.n += 1
            if len(hits.citations) < limits.max_citations:
                hits.citations.append(
                    MatchCitation(
                        kind="record",
                        byte_offset=rec.byte_offset,
                        byte_length=rec.byte_length,
                        line=rec.line,
                        record_index=rec.index,
                        selections=held,
                        fields=compiled.fields_of(held),
                    )
                )
        if hits.n:
            out[rule.info.ordinal] = hits
    return out, len(records)


def _yara_hits(
    profile: ParsedProfile, compiled: yara_scan.CompiledSet, data: bytes
) -> dict[int, _Hits]:
    limits = profile.limits
    return {
        int(hit.namespace.removeprefix("r")): _Hits(
            hit.total,
            [
                MatchCitation(
                    kind="string", byte_offset=h.offset, byte_length=h.length, string_id=h.string_id
                )
                for h in hit.hits
            ],
        )
        for hit in compiled.scan(
            data, timeout=limits.timeout_seconds, max_citations=limits.max_citations
        )
    }


def _gate(profile: ParsedProfile, t: Target, used: int) -> tuple[TargetStatus, TargetReason] | None:
    limits = profile.limits
    if t.data is None:
        return "not_read", "source_unavailable"
    if t.n_bytes > limits.max_target_bytes:
        return "resource_limit", "target_bytes"
    if used + t.n_bytes > limits.max_total_bytes:
        return "resource_limit", "total_bytes"
    return None


def _scan(
    profile: ParsedProfile,
    rules: list[LoadedRule],
    compiled: yara_scan.CompiledSet | None,
    data: bytes,
) -> tuple[TargetStatus, TargetReason | None, int | None, int | None, dict[int, _Hits]]:
    """(status, reason, reason line, records read, hits per rule ordinal) of one exhibit."""
    try:
        if profile.engine.engine == "sigma":
            hits, n_records = _sigma_hits(profile, rules, data)
            return "scanned", None, None, n_records, hits
        return (
            "scanned",
            None,
            None,
            None,
            {} if compiled is None else _yara_hits(profile, compiled, data),
        )
    except sigma.LogRefused as e:
        status: TargetStatus = "resource_limit" if e.reason in _RESOURCE else "unsupported_format"
        return status, e.reason, e.line, None, {}
    except yara_scan.ScanTimeout:
        return "timeout", "timeout", None, None, {}
    except yara_scan.ScanFailed:
        return "engine_error", "engine_error", None, None, {}


def run_profile(profile: ParsedProfile, profile_sha256: str, targets: list[Target]) -> RunOutput:
    """Every loaded rule over every target. Outcomes are complete; candidates stop at the cap."""
    rules = [r for r in profile.rules if r.info.load_status == "loaded"]
    compiled = None
    if profile.engine.engine == "yara" and rules:
        compiled = yara_scan.compile_set({f"r{r.info.ordinal}": r.yara_source or "" for r in rules})
    out_targets: list[RuleTarget] = []
    outcomes: dict[tuple[int, str], Outcome] = {}
    candidates: list[RuleCandidate] = []
    truncated = False
    used = 0
    for t in targets:
        gate = _gate(profile, t, used)
        status: TargetStatus
        reason: TargetReason | None
        line: int | None
        n_records: int | None
        hits: dict[int, _Hits]
        if gate is not None:
            status, reason, line, n_records, hits = gate[0], gate[1], None, None, {}
        else:
            assert t.data is not None
            used += t.n_bytes
            status, reason, line, n_records, hits = _scan(profile, rules, compiled, t.data)
        n_cand = 0
        for rule in rules:
            key = (rule.info.ordinal, t.file_id)
            h = hits.get(rule.info.ordinal)
            if status != "scanned":
                outcomes[key] = "not_evaluated"
            elif h is None:
                outcomes[key] = "no_match"
            else:
                outcomes[key] = "match"
                if len(candidates) < profile.limits.max_candidates:
                    candidates.append(_candidate(profile_sha256, rule, t, h))
                    n_cand += 1
                else:
                    truncated = True
        out_targets.append(
            RuleTarget(
                file_id=t.file_id,
                file_sha256=t.file_sha256,
                n_bytes=t.n_bytes,
                status=status,
                reason=reason,
                reason_line=line,
                n_records=n_records,
                n_candidates=n_cand,
            )
        )
    ordered = tuple(
        RuleOutcome(
            rule_ordinal=r.info.ordinal,
            file_id=t.file_id,
            outcome=outcomes[(r.info.ordinal, t.file_id)],
        )
        for r in rules
        for t in targets
    )
    return RunOutput(tuple(out_targets), ordered, tuple(candidates), truncated)
