"""No message text reaches logs (CLAUDE.md rule 4). Synthetic text with a unique marker."""

from __future__ import annotations

import logging
import sys
import uuid
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.log_redaction import REDACTED, RedactionFilter, SafeStr
from textstyle_api.scoring import ModelProfile
from textstyle_core.schemas import ComponentScore, Corpus

MARKER = f"zqxmarker{uuid.uuid4().hex}"


class _LeakyScorer:
    """Fails with the message text in its exception, as careless code might."""

    def score(self, corpus_a: Corpus, corpus_b: Corpus) -> ComponentScore:
        raise ValueError(f"could not score: {corpus_a.messages[0].text}")


def _all_log_output(caplog: pytest.LogCaptureFixture) -> str:
    parts = [caplog.text]
    for rec in caplog.records:
        parts.append(rec.getMessage())
        parts.append(rec.exc_text or "")
        parts.append(repr(rec.__dict__))
    return "\n".join(parts)


def test_no_message_text_in_logs(
    make_client: Callable[..., TestClient],
    make_chat: Callable[..., str],
    comparison_files: Callable[..., Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)  # everything, every logger
    chat = make_chat(
        {"Alpha Synth": 48, f"Speaker {MARKER}": 48}, words=f"some text {MARKER} here and there"
    )
    json_chat = f'[{{"speaker": "Alpha Synth", "content": "{MARKER}"}}]'
    c = make_client()

    # Happy paths: preview and comparison with the marker in text and speaker names.
    r = c.post("/v1/parse-preview", files={"file": (f"{MARKER}.txt", chat, "text/plain")})
    assert r.status_code == 200
    r = c.post(
        "/v1/comparisons",
        files=comparison_files(chat, json_chat, name_b="b.json"),
        data={"speaker_a": f"Speaker {MARKER}", "speaker_b": "Alpha Synth"},
    )
    assert r.status_code == 201
    job_id = r.json()["job_id"]
    assert c.get(f"/v1/comparisons/{job_id}/report").status_code == 200
    assert c.delete(f"/v1/comparisons/{job_id}").status_code == 204

    # Error paths: unknown speaker, malformed request, unusable content.
    r = c.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": MARKER, "speaker_b": MARKER},
    )
    assert r.status_code == 422 and MARKER not in r.text
    r = c.post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": MARKER, "speaker_b": "x" * 500},
    )
    assert r.status_code == 400 and MARKER not in r.text
    r = c.post("/v1/parse-preview", files={"file": ("a.json", f"{{{MARKER}", "text/plain")})
    assert r.status_code == 422 and MARKER not in r.text

    # A scorer that puts message text in its exception.
    leaky = {
        "mock": ModelProfile(
            model_profile="mock",
            model_version="mock-leaky",
            is_mock=True,
            description="test",
            scorer=_LeakyScorer(),
        )
    }
    r = make_client(profiles=leaky).post(
        "/v1/comparisons",
        files=comparison_files(chat, chat),
        data={"speaker_a": f"Speaker {MARKER}", "speaker_b": "Alpha Synth"},
    )
    assert r.status_code == 500 and MARKER not in r.text

    # The app did log (so the check below is meaningful) ...
    assert any(rec.name.startswith("textstyle_api") for rec in caplog.records)
    # ... and nothing it or any library logged contains the marker.
    assert MARKER not in _all_log_output(caplog)


def test_filter_redacts_app_string_args_and_exception_messages() -> None:
    f = RedactionFilter()
    rec = logging.LogRecord(
        "textstyle_api.x",
        logging.INFO,
        __file__,
        1,
        "a=%s b=%s n=%d",
        ("secret", SafeStr("id"), 3),
        None,
    )
    f.filter(rec)
    assert rec.getMessage() == f"a={REDACTED} b=id n=3"

    secret = "-".join(["secret", "text"])  # built at runtime so the source line lacks it
    try:
        raise ValueError(secret)
    except ValueError:
        exc_info = sys.exc_info()
    rec = logging.LogRecord("some.library", logging.ERROR, __file__, 1, "boom", (), exc_info)
    f.filter(rec)
    assert rec.exc_info is None
    assert rec.exc_text is not None
    assert secret not in rec.exc_text and "ValueError" in rec.exc_text
