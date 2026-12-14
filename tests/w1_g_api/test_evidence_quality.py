"""T07: evidence-quality checks before scoring. All text is synthetic and generated here.

Fixtures: copied text, overlapping exports, identical evidence, missing and partial dates,
in-side repeats, thin and unreadable input, unequal sizes, and legitimate same-topic writing
that shares vocabulary but no verbatim word sequences (topic alone is not duplication).
"""

from __future__ import annotations

import json
import random
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api import evidence_quality as eq
from textstyle_api.audit import AuditLog, sha256_hex
from textstyle_api.parsing import parse_upload
from textstyle_api.settings import Settings
from textstyle_api.transport import EvidenceQuality, FieldMapping

from .conftest import FakeClock

MARK = f"zqxevq{uuid.uuid4().hex[:12]}"
"""A token in every synthetic message: it must never come back in a response or the audit."""

# One shared topic vocabulary (harbour weather): both writers use it, in their own word order.
TOPIC = [
    "tide",
    "harbour",
    "gulls",
    "nets",
    "boats",
    "pier",
    "storm",
    "wind",
    "rain",
    "fog",
    "morning",
    "evening",
    "north",
    "south",
    "crew",
    "engine",
    "rope",
    "buoy",
    "anchor",
    "waves",
    "swell",
    "forecast",
]


def _sentences(seed: int, n: int, length: int = 12) -> list[str]:
    """`n` messages drawn from the shared topic vocabulary in a writer-specific random order:
    same topic, no verbatim sequences shared between seeds."""
    rng = random.Random(seed)
    return [" ".join(rng.choice(TOPIC) for _ in range(length)) + f" {MARK}" for _ in range(n)]


def _txt(speaker: str, texts: list[str], day: int = 1, dated: bool = True) -> str:
    lines = []
    for i, t in enumerate(texts):
        stamp = f"[2026-01-{day:02d} 10:{i // 60:02d}:{i % 60:02d}] " if dated else ""
        lines.append(f"{stamp}{speaker}: {t}")
    return "\n".join(lines) + "\n"


def _json(speaker: str, texts: list[str], dated: list[bool]) -> str:
    rows: list[dict[str, Any]] = []
    for i, (t, d) in enumerate(zip(texts, dated, strict=True)):
        row: dict[str, Any] = {"speaker": speaker, "content": t}
        if d:
            row["timestamp"] = f"2026-02-01T10:{i // 60:02d}:{i % 60:02d}Z"
        rows.append(row)
    return json.dumps(rows)


KNOWN = _sentences(1, 30)
OTHER = _sentences(2, 30)


def _check(known: str, questioned: str, kfmt: str = "txt", qfmt: str = "txt") -> EvidenceQuality:
    cfg = Settings().quality
    pk = parse_upload(known.encode(), kfmt, source_id="a", max_bytes=10**7)  # type: ignore[arg-type]
    pq = parse_upload(questioned.encode(), qfmt, source_id="b", max_bytes=10**7)  # type: ignore[arg-type]
    k_name = pk.messages[0].speaker
    q_name = pq.messages[0].speaker
    files = ([(sha256_hex(known), None)], [(sha256_hex(questioned), None)])
    return eq.evidence_checks([(pk, k_name)], [(pq, q_name)], cfg, files)


def _codes(q: EvidenceQuality) -> list[str]:
    return [i.code for i in q.issues]


def _issue(q: EvidenceQuality, code: str) -> Any:
    return next(i for i in q.issues if i.code == code)


# -- the checks ----------------------------------------------------------------------------------


def test_same_topic_writing_is_not_duplication() -> None:
    """Two writers on the same topic with the same vocabulary: nothing is flagged as shared."""
    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER, day=3))
    assert q.status == "clear" and q.issues == []
    assert q.known.n_messages == q.questioned.n_messages == 30
    # Same topic indeed: most content words are shared.
    k_words = {w for t in KNOWN for w in t.split()}
    q_words = {w for t in OTHER for w in t.split()}
    assert len(k_words & q_words) / len(k_words | q_words) > 0.8


def test_copied_text_is_flagged_for_review() -> None:
    copied = KNOWN[:3]
    passage = [" ".join(KNOWN[5].split()[:10]) + " plus extra words of mine " + MARK]
    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER[:25] + copied + passage, day=3))
    assert _codes(q) == ["copied_text"]
    i = _issue(q, "copied_text")
    assert (i.severity, i.effect, i.side) == ("review", "may_inflate_similarity", "across")
    assert i.counts == {"n_same_message": 3, "n_shared_passage": 1}
    assert q.status == "review"


def test_overlapping_exports_share_timestamp_and_text() -> None:
    """The same conversation exported twice, the account renamed: 10 messages coincide."""
    known = _txt("Kit Synth", KNOWN)
    questioned = _txt("Kit Synth (old)", KNOWN[:10] + OTHER[10:30])  # same day and times
    q = _check(known, questioned)
    assert _codes(q) == ["overlapping_exports"]
    assert _issue(q, "overlapping_exports").counts == {"n_messages": 10}


def test_identical_evidence_is_not_comparable() -> None:
    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", KNOWN, day=4))
    assert _codes(q) == ["identical_evidence"]
    i = _issue(q, "identical_evidence")
    assert i.effect == "not_comparable" and i.severity == "review"
    assert i.counts == {"n_shared": 30, "n_questioned": 30, "n_same_time": 0}


def test_missing_and_partial_dates() -> None:
    undated = _json("Lou Synth", OTHER, [False] * 30)
    q = _check(_txt("Kit Synth", KNOWN), undated, qfmt="json")
    i = _issue(q, "dates_missing")
    assert (i.side, i.effect, i.severity) == ("questioned", "conditions_unknown", "review")
    assert i.counts == {"n_undated_questioned": 30}

    partial = _json("Lou Synth", OTHER, [k % 3 != 0 for k in range(30)])
    q = _check(_txt("Kit Synth", KNOWN), partial, qfmt="json")
    assert _codes(q) == ["dates_partial"]
    i = _issue(q, "dates_partial")
    assert (i.side, i.severity) == ("questioned", "info")
    assert i.counts == {"n_dated": 20, "n_messages": 30}

    both = _check(_json("Kit Synth", KNOWN, [False] * 30), undated, kfmt="json", qfmt="json")
    assert _issue(both, "dates_missing").side == "both"


def test_repeats_thin_unreadable_and_unbalanced_input() -> None:
    repeated = OTHER[:20] + [OTHER[0]] * 5
    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", repeated, day=3))
    i = _issue(q, "duplicate_messages")
    assert (i.side, i.effect) == ("questioned", "distorts_sample")
    assert i.counts == {"n_repeated": 5, "n_messages": 25}

    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER[:3], day=3))
    i = _issue(q, "sparse_input")
    assert (i.side, i.effect, i.severity) == ("questioned", "inconclusive_expected", "info")
    assert not q.questioned.sufficient
    assert _issue(q, "unbalanced_writing").counts == {
        "n_words_known": q.known.n_words,
        "n_words_questioned": q.questioned.n_words,
    }

    garbled = "header line without a speaker\n" * 5 + _txt("Lou Synth", OTHER, day=3)
    q = _check(_txt("Kit Synth", KNOWN), garbled)
    i = _issue(q, "unparseable_input")
    assert i.counts == {"n_unparsed_lines": 5, "n_bad_timestamps": 0}
    assert i.severity == "review"  # 5 unread lines for 30 messages


def test_checks_are_reproducible_and_text_free() -> None:
    q = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER[:25] + KNOWN[:3], day=3))
    again = _check(_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER[:25] + KNOWN[:3], day=3))
    assert q == again
    assert eq.checks_sha256(q.model_dump(mode="json")) == q.checks_sha256
    dumped = q.model_dump_json()
    assert MARK not in dumped and "tide" not in dumped and "Synth" not in dumped
    assert "machine-generated" in q.limits and "imitation" in q.limits


def test_checks_hash_binds_files_accounts_mappings_and_pooling() -> None:
    """Inputs that leave every count and issue unchanged still give another checks_sha256:
    renamed accounts, other file bytes, another mapping, a pooled side. The sources are hashes
    only."""
    cfg = Settings().quality
    known, questioned = _txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER, day=3)

    def run(k_text: str, k_name: str, k_mapping: Any = None, pool: str | None = None) -> Any:
        pk = parse_upload(k_text.encode(), "txt", source_id="a", max_bytes=10**7)
        pq = parse_upload(questioned.encode(), "txt", source_id="b", max_bytes=10**7)
        k_parts = [(pk, k_name)]
        k_files = [(sha256_hex(k_text), k_mapping)]
        if pool is not None:
            pp = parse_upload(pool.encode(), "txt", source_id="c", max_bytes=10**7)
            k_parts.append((pp, pp.messages[0].speaker))
            k_files.append((sha256_hex(pool), None))
        files = (k_files, [(sha256_hex(questioned), None)])
        return eq.evidence_checks(k_parts, [(pq, "Lou Synth")], cfg, files)

    base = run(known, "Kit Synth")
    variants = [
        run(known.replace("Kit Synth", "Kim Synth"), "Kim Synth"),  # renamed account
        run(_txt("Kit Synth", KNOWN, day=2), "Kit Synth"),  # other bytes, same counts
        run(known, "Kit Synth", FieldMapping(speaker="speaker", text="text")),  # mapping
        run(known, "Kit Synth", pool=known.replace("Kit Synth", "Kat Synth")),  # pooled, deduped
    ]
    for v in variants:
        assert (v.known, v.questioned, v.issues, v.status) == (
            base.known,
            base.questioned,
            base.issues,
            base.status,
        )
        assert v.checks_sha256 != base.checks_sha256
        assert eq.checks_sha256(v.model_dump(mode="json")) == v.checks_sha256
    assert len({v.checks_sha256 for v in variants}) == len(variants)
    assert base.sources is not None and base.sources.known_side == "single_account"
    assert variants[3].sources is not None
    assert variants[3].sources.known_side == "pooled_union_dedup"
    assert base.sources.known[0].account_sha256 == sha256_hex("Kit Synth")
    assert base.sources.known[0].file_sha256 == sha256_hex(known)
    dumped = json.dumps([v.model_dump(mode="json") for v in [base, *variants]])
    assert "Synth" not in dumped and MARK not in dumped


# -- HTTP ----------------------------------------------------------------------------------------


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def ec(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _pair(known: str, questioned: str) -> dict[str, Any]:
    return {
        "files": {
            "file_a": ("k.txt", known.encode(), "text/plain"),
            "file_b": ("q.txt", questioned.encode(), "text/plain"),
        },
        "data": {"speaker_a": "Kit Synth", "speaker_b": "Lou Synth"},
    }


COPIED = (_txt("Kit Synth", KNOWN), _txt("Lou Synth", OTHER[:25] + KNOWN[:3], day=3))


def test_endpoint_returns_the_checks_without_text(ec: TestClient) -> None:
    r = ec.post("/v1/evidence-checks", **_pair(*COPIED))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["code"] for i in body["issues"]] == ["copied_text"]
    assert body["status"] == "review" and body["checks_version"] == "evidence-checks-v2"
    assert MARK not in r.text and "Synth" not in r.text
    r = ec.post(
        "/v1/evidence-checks",
        **_pair(*COPIED) | {"data": {"speaker_a": "Kit Synth", "speaker_b": "Nobody"}},
    )
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert "Nobody" not in r.text


def _compare(c: TestClient, pair: tuple[str, str], **extra: str) -> Any:
    p = _pair(*pair)
    return c.post("/v1/comparisons", files=p["files"], data=p["data"] | extra)


def test_reviewed_checks_are_recorded_with_the_comparison(ec: TestClient, audit: AuditLog) -> None:
    checks = ec.post("/v1/evidence-checks", **_pair(*COPIED)).json()
    review = {"checks_sha256": checks["checks_sha256"], "reviewed": ["copied_text"]}
    r = _compare(ec, COPIED, evidence_review=json.dumps(review))
    assert r.status_code == 201, r.text
    ev = ec.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert ev["evidence_quality"] == checks
    assert ev["evidence_review"] == {
        "checks_sha256": checks["checks_sha256"],
        "reviewed": ["copied_text"],
        "via": "workspace_review",
    }
    entry = audit.entries()[-1]
    assert entry["evidence_checks"] == {
        "checks_sha256": checks["checks_sha256"],
        "issues": ["copied_text"],
        "reviewed": ["copied_text"],
        "review_via": "workspace_review",
    }
    assert MARK not in json.dumps(audit.entries())
    doc = ec.get(f"/v1/comparisons/{r.json()['job_id']}/report/document").text
    assert "reviewed by the examiner before comparing" in doc and "copied_text" in doc
    assert MARK not in doc


def test_stale_or_incomplete_review_is_refused_before_scoring(
    ec: TestClient, audit: AuditLog
) -> None:
    checks = ec.post("/v1/evidence-checks", **_pair(*COPIED)).json()
    n = len(audit.entries())
    stale = {"checks_sha256": "0" * 64, "reviewed": ["copied_text"]}
    r = _compare(ec, COPIED, evidence_review=json.dumps(stale))
    assert r.status_code == 409 and r.json()["code"] == "evidence_review_stale"
    partial = {"checks_sha256": checks["checks_sha256"], "reviewed": []}
    r = _compare(ec, COPIED, evidence_review=json.dumps(partial))
    assert r.status_code == 409 and r.json()["code"] == "evidence_review_incomplete"
    r = _compare(ec, COPIED, evidence_review="not json")
    assert r.status_code == 400
    assert len(audit.entries()) == n  # nothing scored, nothing audited


def test_review_of_other_accounts_is_stale(ec: TestClient, audit: AuditLog) -> None:
    """A review of one pair can't be presented for another pair with the same counts and
    issues (here the same writing under renamed accounts)."""
    checks = ec.post("/v1/evidence-checks", **_pair(*COPIED)).json()
    review = {"checks_sha256": checks["checks_sha256"], "reviewed": ["copied_text"]}
    renamed = (COPIED[0].replace("Kit Synth", "Kim Synth"), COPIED[1])
    n = len(audit.entries())
    p = _pair(*renamed)
    r = ec.post(
        "/v1/comparisons",
        files=p["files"],
        data=p["data"] | {"speaker_a": "Kim Synth", "evidence_review": json.dumps(review)},
    )
    assert r.status_code == 409 and r.json()["code"] == "evidence_review_stale"
    assert len(audit.entries()) == n


def test_unreviewed_comparison_still_records_its_checks(ec: TestClient) -> None:
    """API clients that send no review keep working; the checks are recorded as not reviewed."""
    r = _compare(ec, COPIED)
    assert r.status_code == 201, r.text
    ev = ec.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert [i["code"] for i in ev["evidence_quality"]["issues"]] == ["copied_text"]
    assert ev["evidence_review"] is None


# -- specifications ------------------------------------------------------------------------------


def _spec_case(c: TestClient, questioned: str) -> str:
    cid: str = c.post("/v1/cases", json={"name": "t07"}).json()["case_id"]
    for fid, text in (("E1", questioned), ("E2", _txt("Kit Synth", KNOWN))):
        r = c.post(
            f"/v1/cases/{cid}/files",
            files={"file": (f"{fid}.txt", text.encode(), "text/plain")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return cid


def _pin(c: TestClient, cid: str) -> Any:
    r = c.post(
        f"/v1/cases/{cid}/specs",
        json={
            "questioned": {"file_id": "E1", "account": "Lou Synth"},
            "known": [{"file_id": "E2", "account": "Kit Synth"}],
            "model_profile": "mock",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_spec_pins_the_checks_and_confirmation_records_the_review(
    ec: TestClient, audit: AuditLog
) -> None:
    cid = _spec_case(ec, COPIED[1])
    body = _pin(ec, cid)
    spec = body["spec"]
    assert body["check"]["status"] == "ready"
    pinned = spec["evidence_quality"]
    assert [i["code"] for i in pinned["issues"]] == ["copied_text"]
    # The pinned checks are exactly those of the direct route for the same files and accounts.
    assert pinned == ec.post("/v1/evidence-checks", **_pair(*COPIED)).json()
    r = ec.post(
        f"/v1/cases/{cid}/specs/{spec['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": spec["spec_sha256"]},
    )
    assert r.status_code == 201, r.text
    ev = ec.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert ev["spec_id"] == spec["spec_id"]
    assert ev["evidence_quality"] == pinned
    assert ev["evidence_review"]["via"] == "spec_confirmation"
    assert ev["evidence_review"]["reviewed"] == ["copied_text"]
    assert MARK not in json.dumps(audit.entries())


def test_spec_made_before_t07_keeps_its_hash_and_still_runs(ec: TestClient) -> None:
    """A kept spec without evidence checks still matches its own hash (the empty field is left
    out of it), and its run records the live checks as not reviewed."""
    from textstyle_api import specs

    cid = _spec_case(ec, _txt("Lou Synth", OTHER, day=3))
    spec = _pin(ec, cid)["spec"]
    old = {k: v for k, v in spec.items() if k != "evidence_quality"}
    sha = specs._content_sha256(old)
    assert specs._content_sha256(old | {"evidence_quality": None}) == sha
    legacy = old | {"spec_id": sha[:32], "spec_sha256": sha}
    store = ec.app.state.cases  # type: ignore[attr-defined]
    store.add_spec(cid, legacy)
    r = ec.get(f"/v1/cases/{cid}/specs/{legacy['spec_id']}")
    assert r.status_code == 200 and r.json()["check"]["status"] == "ready", r.text
    r = ec.post(
        f"/v1/cases/{cid}/specs/{legacy['spec_id']}/comparisons",
        json={"confirmed_spec_sha256": sha},
    )
    assert r.status_code == 201, r.text
    ev = ec.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["evidence"]
    assert ev["evidence_quality"]["status"] == "clear" and ev["evidence_review"] is None


def test_checks_count_each_source_once_however_it_is_packaged(ec: TestClient) -> None:
    """Two accounts pooled from one exhibit with unread lines: a spec (one shared parse) and
    the upload route (the exhibit sent again as a pool file, parsed separately) count the
    exhibit's parser diagnostics once and give the same checks_sha256."""
    unread = "header line without a speaker\n" * 5
    exhibit = unread + _txt("Kit Synth", KNOWN) + _txt("Kat Synth", _sentences(3, 30), day=2)
    questioned = _txt("Lou Synth", OTHER, day=3)
    cid: str = ec.post("/v1/cases", json={"name": "t07-pool"}).json()["case_id"]
    for fid, text in (("E1", questioned), ("E2", exhibit)):
        r = ec.post(
            f"/v1/cases/{cid}/files",
            files={"file": (f"{fid}.txt", text.encode(), "text/plain")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    r = ec.post(
        f"/v1/cases/{cid}/specs",
        json={
            "questioned": {"file_id": "E1", "account": "Lou Synth"},
            "known": [
                {"file_id": "E2", "account": "Kit Synth"},
                {"file_id": "E2", "account": "Kat Synth"},
            ],
            "model_profile": "mock",
        },
    )
    assert r.status_code == 201, r.text
    pinned = r.json()["spec"]["evidence_quality"]
    assert pinned["known"]["n_unparsed_lines"] == 5

    r = ec.post(
        "/v1/evidence-checks",
        files=[
            ("file_a", ("k.txt", exhibit.encode(), "text/plain")),
            ("file_b", ("q.txt", questioned.encode(), "text/plain")),
            ("pool_files", ("p0.txt", exhibit.encode(), "text/plain")),
        ],
        data={
            "speaker_a": "Kit Synth",
            "speaker_b": "Lou Synth",
            "pool_a": json.dumps([{"file": 0, "speaker": "Kat Synth"}]),
        },
    )
    assert r.status_code == 200, r.text
    uploaded = r.json()
    assert uploaded["known"]["n_unparsed_lines"] == 5
    assert uploaded["checks_sha256"] == pinned["checks_sha256"]
    assert uploaded == pinned
