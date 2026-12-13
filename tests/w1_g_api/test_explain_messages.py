"""I3: POST /v1/explain/messages. Leave-one-message-out contributions for one comparison, as
reader positions, never text. Synthetic bundle (test_scoring_wiring) and a stand-in document
encoder with the LuarEncoder interface; no model downloads, all text synthetic.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.explain_messages import leave_one_out
from textstyle_api.scoring import ModelProfile
from textstyle_api.scoring_wiring import LuarPipeline
from textstyle_api.settings import Settings
from textstyle_core.schemas import Message, Window
from textstyle_core.scoring import EmbeddingCosineScorer
from textstyle_core.windows import WindowConfig, build_windows

from .conftest import FakeClock, make_chat
from .test_scoring_wiring import _bundle

MARKER = f"zqxexplain{uuid.uuid4().hex[:12]}"
WORDS = f"Honestly I think point {MARKER} is overrated, but the thread makes a fair case"
KNOWN = make_chat({"Other Synth": 3, "Alpha Synth": 24}, words=WORDS)
# Different wording on the questioned side: identical sides are not comparable (T07/T03).
QUESTIONED = make_chat(
    {"Beta Synth": 22}, words=f"Frankly the {MARKER} argument looks weaker than people say, fair"
)


class _DocEncoder:
    """LuarEncoder's interface: document vector = character histogram, set = normalised mean."""

    name = "fake-doc"
    revision = "0"

    @staticmethod
    def _doc(text: str) -> np.ndarray:
        v = np.zeros(16, dtype=np.float32)
        for c in text:
            v[ord(c) % 16] += 1.0
        return v / max(float(np.linalg.norm(v)), 1e-12)

    def set_embeddings(self, documents: np.ndarray, sets: Sequence[Sequence[int]]) -> np.ndarray:
        out = np.stack([documents[list(s)].mean(axis=0) for s in sets]).astype(np.float32)
        normed: np.ndarray = out / np.linalg.norm(out, axis=1, keepdims=True)
        return normed

    def encode_with_documents(
        self, windows: Sequence[Window], messages: Mapping[str, Message]
    ) -> tuple[np.ndarray, list[np.ndarray]]:
        docs = [np.stack([self._doc(messages[m].text) for m in w.message_ids]) for w in windows]
        if not docs:
            return np.zeros((0, 16), dtype=np.float32), []
        emb = np.concatenate([self.set_embeddings(d, [range(len(d))]) for d in docs])
        return emb, docs

    def encode(self, windows: Sequence[Window], messages: Mapping[str, Message]) -> np.ndarray:
        return self.encode_with_documents(windows, messages)[0]


def _profile(encoder: Any) -> dict[str, ModelProfile]:
    cfg = WindowConfig(target_tokens=1_000_000, min_window_fraction=0.0)
    scorer = EmbeddingCosineScorer(
        encoder,
        lambda c: build_windows(c.messages, corpus_id=c.corpus_id, config=cfg).windows,
        pooling="mean",
    )
    pipe = LuarPipeline(_bundle(), scorer, "test-profile")
    return {
        "luar": ModelProfile(
            model_profile="luar",
            model_version="test-profile",
            is_mock=False,
            description="synthetic",
            scorer=scorer,
            pipeline=pipe,
        )
    }


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def ec(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(
        settings=Settings(cases_dir=tmp_path / "store"),
        audit=audit,
        profiles=_profile(_DocEncoder()),
    )


def _post(c: TestClient, known: str = KNOWN, questioned: str = QUESTIONED, **data: str) -> Any:
    files = {
        "file_a": ("a.txt", known.encode(), "text/plain"),
        "file_b": ("b.txt", questioned.encode(), "text/plain"),
    }
    form = {"speaker_a": "Alpha Synth", "speaker_b": "Beta Synth", "writing_register": "forum"}
    return c.post("/v1/explain/messages", files=files, data={**form, **data})


def test_contributions_are_reader_positions_and_match_the_comparison(ec: TestClient) -> None:
    r = _post(ec)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert MARKER not in r.text and "Alpha Synth" not in r.text
    body = r.json()
    assert body["status"] == "available"
    assert body["method"] == "leave_one_out_luar_v1"
    assert body["units"] == "log10_lr_at_case_sizes"
    assert body["calibration_population"] == "synthetic forum population"
    # Known: Alpha's 24 messages follow Other's 3 in the file -> reader indices 4..27.
    assert [m["index"] for m in body["known"]] == list(range(4, 28))
    assert [m["index"] for m in body["questioned"]] == list(range(1, 23))
    assert all(isinstance(m["contribution"], float) for m in body["known"])
    assert 0 < body["top3_share"] <= 1
    assert isinstance(body["rests_on_two"], bool)
    # The explanation reports the comparison's own likelihood ratio.
    files = {
        "file_a": ("a.txt", KNOWN.encode(), "text/plain"),
        "file_b": ("b.txt", QUESTIONED.encode(), "text/plain"),
    }
    cmp = ec.post(
        "/v1/comparisons",
        files=files,
        data={
            "speaker_a": "Alpha Synth",
            "speaker_b": "Beta Synth",
            "model_profile": "luar",
            "writing_register": "forum",
        },
    )
    job = cmp.json()["job_id"]
    report = ec.get(f"/v1/comparisons/{job}/report").json()["report"]
    assert body["log10_likelihood_ratio"] == report["log10_likelihood_ratio"]
    assert body["decision"] == report["decision"]


def test_oversized_side_is_explained_on_the_scored_subsample(ec: TestClient) -> None:
    known = make_chat({"Alpha Synth": 40}, words=WORDS)
    body = _post(ec, known=known).json()
    idx = [m["index"] for m in body["known"]]
    assert len(idx) == 25 and idx == sorted(idx) and set(idx) <= set(range(1, 41))


def test_no_likelihood_ratio_means_no_explanation(ec: TestClient) -> None:
    few = make_chat({"Alpha Synth": 4}, words=WORDS)
    body = _post(ec, known=few).json()
    assert body["status"] == "unavailable"
    assert body["reason"] == "insufficient_input"
    assert body["known"] == [] and body["rests_on_two"] is None


def test_mock_profile_and_bad_case_fields_are_refused(client: TestClient, ec: TestClient) -> None:
    r = _post(client, model_profile="mock")
    assert r.status_code == 422 and r.json()["code"] == "explanation_unavailable"
    r = _post(ec, case_id="0" * 32)
    assert r.status_code == 400


def test_leave_one_out_flags_a_support_resting_on_two_messages() -> None:
    e1, e2 = np.eye(16, dtype=np.float32)[0], np.eye(16, dtype=np.float32)[1]
    docs_k = np.stack([e1, e1] + [e2] * 8)
    docs_q = np.stack([e1] * 5)

    def llr(c: float) -> float:
        return 10.0 * (c - 0.2)

    ck, cq, share, rests = leave_one_out(_DocEncoder(), docs_k, docs_q, llr, 0.3, True)
    assert set(np.argsort(-ck)[:2]) == {0, 1} and ck[0] > 0 > ck[5]
    assert np.allclose(cq, 0.0) and share is not None
    assert rests is True
    # Not SUPPORTS: never flagged.
    assert leave_one_out(_DocEncoder(), docs_k, docs_q, llr, 0.3, False)[3] is False


def _case(c: TestClient) -> str:
    case_id: str = c.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    for fid, text in (("E1", KNOWN), ("E2", QUESTIONED)):
        r = c.post(
            f"/v1/cases/{case_id}/files",
            files={"file": (f"{fid}.txt", text.encode(), "text/plain")},
            data={"file_id": fid},
        )
        assert r.status_code == 201, r.text
    return case_id


def test_case_viewing_is_recorded_without_text_and_nothing_logged(
    ec: TestClient, audit: AuditLog, caplog: pytest.LogCaptureFixture
) -> None:
    case_id = _case(ec)
    with caplog.at_level(logging.DEBUG):
        r = _post(ec, case_id=case_id, known_file_id="E1", questioned_file_id="E2")
    assert r.status_code == 200, r.text
    views = [e for e in audit.entries() if e["event"] == "content_viewed"]
    assert [(v["kind"], v["file_id"], v["n_shown"]) for v in views] == [
        ("message_contributions", "E1", 24),
        ("message_contributions", "E2", 22),
    ]
    assert MARKER not in str(audit.entries())
    assert "Alpha Synth" not in str(audit.entries())
    assert MARKER not in caplog.text and "Alpha Synth" not in caplog.text
    history = ec.get(f"/v1/cases/{case_id}/history").json()["events"]
    assert sum(h.get("kind") == "message_contributions" for h in history) == 2
    # Unknown exhibit: 404 before any scoring, nothing recorded.
    r = _post(ec, case_id=case_id, known_file_id="E1", questioned_file_id="E9")
    assert r.status_code == 404
    assert len([e for e in audit.entries() if e["event"] == "content_viewed"]) == 2


def test_without_a_case_nothing_is_kept(
    ec: TestClient, audit: AuditLog, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.DEBUG):
        assert _post(ec).status_code == 200
    assert MARKER not in caplog.text
    assert audit.entries() == []
    store = tmp_path / "store"
    assert not store.exists() or not any(store.rglob("*"))
