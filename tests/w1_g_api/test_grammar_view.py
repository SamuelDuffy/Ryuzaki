"""Grammar view (I4): LambdaG token table for one pair, technical email only, on a tiny synthetic
reference. Tokens go to the caller only: never logged or kept, `no-store`, and viewing a saved
case's file is recorded without text. All names and text are synthetic.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.lambdag_view import REFERENCE_ENV, PosNoise, sentences, write_reference
from textstyle_api.settings import Settings

from .conftest import FakeClock

# A word POSNoise keeps (it is in the synthetic pattern list), so it reaches the response.
MARKER = f"zqxgram{uuid.uuid4().hex[:12]}"
KNOWN = f"Alpha {MARKER}"
QUESTIONED = "Beta Synth"
PATTERNS = ["the", "of the", "and", "i", "to", "a", "is", "it", "we", "in", "for", "on", MARKER]
TEMPLATES = [
    "I think the build is broken on the branch and we should fix it {i}.",
    "We merged the patch for the parser in the release {i}.",
    "It is fine to {marker} the config on the server {i}.",
    "The tests fail for the module and I will look at it {i}.",
]


def _lines(name: str, n: int, offset: int = 0) -> list[str]:
    return [
        f"[2026-01-01 10:{(offset + i) // 60:02d}:{(offset + i) % 60:02d}] {name}: "
        + TEMPLATES[i % len(TEMPLATES)].format(i=i, marker=MARKER)
        for i in range(n)
    ]


def _chat(name: str, n: int) -> str:
    return "\n".join(_lines(name, n)) + "\n"


KNOWN_CHAT = _chat(KNOWN, 14)
Q_CHAT = _chat(QUESTIONED, 6)


@pytest.fixture(scope="module")
def reference(tmp_path_factory: pytest.TempPathFactory) -> Path:
    masker = PosNoise(PATTERNS)
    texts = [t.format(i=i, marker=MARKER) for i in range(60) for t in TEMPLATES]
    sents = [s for m in masker.mask_many(texts) for s in sentences(m)]
    path = tmp_path_factory.mktemp("models") / "lambdag_ref-synthetic.json.gz"
    write_reference(
        path, sents, PATTERNS, population="synthetic", n_authors=3, provenance={"test": True}
    )
    return path


@pytest.fixture
def with_reference(reference: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(REFERENCE_ENV, str(reference))
    return reference


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def _view(
    c: TestClient, register: str = "email_technical", known: str = KNOWN_CHAT, **data: str
) -> Any:
    files = {
        "file_a": ("known.txt", known.encode(), "text/plain"),
        "file_b": ("questioned.txt", Q_CHAT.encode(), "text/plain"),
    }
    form = {"speaker_a": KNOWN, "speaker_b": QUESTIONED, "writing_register": register, **data}
    return c.post("/v1/explain/grammar", files=files, data=form)


def test_token_rows_for_one_pair(client: TestClient, with_reference: Path) -> None:
    r = _view(client)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["status"] == "ok" and body["reason"] is None
    assert body["writing_register"] == "email_technical"
    assert (
        "uncalibrated" in body["score_semantics"] and "not a probability" in body["score_semantics"]
    )
    assert (body["n_known_used"], body["n_questioned_used"]) == (14, 6)
    ref = body["reference"]
    assert ref["sha256"] == hashlib.sha256(with_reference.read_bytes()).hexdigest()
    assert (ref["replications"], ref["order"], ref["n_authors"]) == (30, 10, 3)
    sents = body["sentences"]
    assert sents and {s["message"] for s in sents} == set(range(1, 7))
    tokens = [t for s in sents for t in s["tokens"]]
    assert len(tokens) == body["n_questioned_tokens"]
    assert body["lambdag"] == pytest.approx(sum(t["lambdag"] for t in tokens))
    kinds = {t["kind"] for t in tokens}
    assert {"word", "placeholder", "end"} <= kinds
    # Content words are replaced by POS placeholders; kept words come through.
    texts = {t["text"] for t in tokens}
    assert "build" not in texts and "#" in texts and "the" in texts
    assert all(s["tokens"][-1]["kind"] == "end" for s in sents)


def test_only_technical_email(client: TestClient, with_reference: Path) -> None:
    for register in ("email", "irc", "sms"):
        r = _view(client, register=register)
        assert r.status_code == 422 and r.json()["code"] == "grammar_view_email_only"
        assert MARKER not in r.text
    assert _view(client, register="poetry").status_code == 400


def test_no_reference_installed(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(REFERENCE_ENV, "/nonexistent/lambdag_ref-x.json.gz")
    r = _view(client)
    assert r.status_code == 503 and r.json()["code"] == "grammar_view_unavailable"


def test_too_little_known_text_is_inconclusive(client: TestClient, with_reference: Path) -> None:
    body = _view(client, known=_chat(KNOWN, 4)).json()
    assert body["status"] == "inconclusive" and body["reason"] == "too_few_known_messages"
    assert body["sentences"] == [] and body["lambdag"] is None


def test_unknown_speaker(client: TestClient, with_reference: Path) -> None:
    r = _view(client, known=_chat("Gamma Synth", 14))
    assert r.status_code == 422 and r.json()["code"] == "speaker_not_found"
    assert MARKER not in r.text


def test_never_logged_or_kept_without_a_case(
    cc: TestClient,
    with_reference: Path,
    audit: AuditLog,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        r = _view(cc)
        assert r.status_code == 200 and MARKER in r.text
    assert MARKER not in caplog.text
    assert audit.entries() == []
    store = tmp_path / "store"
    assert not store.exists() or not any(store.rglob("*"))


def _case(c: TestClient) -> str:
    case_id: str = c.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    r = c.post(
        f"/v1/cases/{case_id}/files",
        files={"file": ("q.txt", Q_CHAT.encode(), "text/plain")},
        data={"file_id": "E1"},
    )
    assert r.status_code == 201, r.text
    return case_id


def test_case_viewing_recorded_without_text(
    cc: TestClient, with_reference: Path, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(cc)
    with caplog.at_level(logging.DEBUG):
        r = _view(cc, case_id=case_id, file_id="E1")
    assert r.status_code == 200, r.text
    views = [e for e in audit.entries() if e["event"] == "content_viewed"]
    assert len(views) == 1
    assert views[0]["kind"] == "grammar_view"
    assert views[0]["n_shown"] == len(r.json()["sentences"])
    assert views[0]["account_sha256"] == hashlib.sha256(QUESTIONED.encode()).hexdigest()
    assert MARKER not in str(audit.entries()) and MARKER not in caplog.text
    # an unknown exhibit returns nothing
    r = _view(cc, case_id=case_id, file_id="E9")
    assert r.status_code == 404 and MARKER not in r.text
