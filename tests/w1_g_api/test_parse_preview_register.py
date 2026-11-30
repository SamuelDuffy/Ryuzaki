"""POST /v1/parse-preview register verdicts (F4): from the deployed profile's register gate,
never guessed. Synthetic text and a synthetic gate only (no model downloads)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from textstyle_api.scoring import MockScorer, ModelProfile
from textstyle_api.scoring_wiring import LuarPipeline

from .test_scoring_wiring import _bundle, _forum, _irc, _StubScorer

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"


def _pipe() -> LuarPipeline:
    return LuarPipeline(_bundle(), _StubScorer(0.5), "test-profile")


def _gate_client(make_client: Callable[..., TestClient]) -> TestClient:
    real = ModelProfile("real", "test-profile", False, "synthetic", MockScorer(), pipeline=_pipe())
    return make_client(profiles={"real": real})


def _chat(lines: dict[str, list[str]]) -> bytes:
    out, k = [], 0
    for speaker, texts in lines.items():
        for t in texts:
            out.append(f"[2026-01-01 10:{k // 60:02d}:{k % 60:02d}] {speaker}: {t}")
            k += 1
    return ("\n".join(out) + "\n").encode()


def _post(c: TestClient, data: bytes) -> Any:
    r = c.post("/v1/parse-preview", files={"file": ("c.txt", data, "text/plain")})
    assert r.status_code == 200, r.text
    body: Any = r.json()
    return body


def test_register_unavailable_without_a_gate(client: TestClient) -> None:
    body = _post(client, (FIXTURES / "chats" / "conv_pets_01.txt").read_bytes())
    speakers = body["speakers"]
    assert isinstance(speakers, list)
    checks = [body["register_check"]] + [s["register_check"] for s in speakers]
    for c in checks:
        assert c["status"] == "unavailable"
        assert c["reason"] == "no_register_gate"
        assert c["writing_register"] is None and c["supported"] is None and c["gate_score"] is None
        assert c["model_profile"] is None
    assert body["register_check"]["n_messages"] == 24


def test_register_from_the_profile_gate(make_client: Callable[..., TestClient]) -> None:
    data = _chat(
        {
            "Forum Synth": [_forum(i) for i in range(12)],
            "Chat Synth": [_irc(i) for i in range(8)],
            "Brief Synth": [_forum(i + 50) for i in range(3)],
        }
    )
    c = _gate_client(make_client)
    r = c.post("/v1/parse-preview", files={"file": ("c.txt", data, "text/plain")})
    assert r.status_code == 200, r.text
    body = r.json()
    by = {s["speaker"]: s["register_check"] for s in body["speakers"]}
    forum, chat, brief = by["Forum Synth"], by["Chat Synth"], by["Brief Synth"]
    assert forum["status"] == "detected" and forum["writing_register"] == "forum"
    assert forum["supported"] is True  # the synthetic bundle calibrates forum only
    assert chat["status"] == "detected" and chat["writing_register"] == "irc"
    assert chat["supported"] is False
    for v in (forum, chat):
        assert v["reason"] is None
        assert v["gate_score_semantics"] == "uncalibrated_classifier_output"
        assert 0.0 <= v["gate_score"] <= 1.0
        assert v["model_profile"] == "real" and v["gate_version"]
    # Too few messages: unknown, not a guess.
    assert brief["status"] == "unknown" and brief["reason"] == "too_few_messages"
    assert brief["writing_register"] is None and brief["gate_score"] is None
    assert brief["n_messages"] == 3 and brief["min_messages"] == 5
    # The whole file is read too (every speaker's eligible messages).
    assert body["register_check"]["status"] == "detected"
    assert body["register_check"]["n_messages"] == 23
    # No message text anywhere in the response.
    assert "overrated" not in r.text and "brb" not in r.text


def test_preview_reads_a_speaker_as_the_comparison_does(
    make_client: Callable[..., TestClient],
) -> None:
    texts = [_forum(i) if i % 3 else _irc(i) for i in range(15)]
    body = _post(_gate_client(make_client), _chat({"Mixed Synth": texts}))
    speakers = body["speakers"]
    assert isinstance(speakers, list)
    check = speakers[0]["register_check"]
    [(register, score)] = _pipe().detect_registers([texts])
    assert check["writing_register"] == register
    assert check["gate_score"] == score
