"""W1-A edge-case fixtures through the API (core W1-B parser). Synthetic text only."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.settings import Settings
from textstyle_core.ingest import PARSER_VERSION

EDGE = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only" / "edge_cases"


def _preview(client: TestClient, name: str) -> Any:
    media = "application/json" if name.endswith(".json") else "text/plain"
    r = client.post("/v1/parse-preview", files={"file": (name, (EDGE / name).read_bytes(), media)})
    return r


def _speakers(body: Any) -> list[tuple[str, int]]:
    return [(s["speaker"], s["n_messages"]) for s in body["speakers"]]


@pytest.mark.parametrize(
    ("name", "n_messages", "excluded", "speakers"),
    [
        ("emoji_only.txt", 3, {}, [("Kavo Lenri", 2), ("Sami Tirpa", 1)]),
        (
            "quotes_forwards.txt",
            2,
            {"quote": 1, "forward": 1},
            [("Kavo Lenri", 1), ("Sami Tirpa", 1)],
        ),
        # SYSTEM line and deletion notice -> system; [bot] -> bot; <Media omitted> -> media.
        ("bot_and_system.txt", 1, {"system": 2, "bot": 1, "media": 1}, [("Kavo Lenri", 1)]),
        ("mixed_language.txt", 4, {}, [("Kavo Lenri", 3), ("Sami Tirpa", 1)]),
        ("bom_crlf.txt", 2, {}, [("Kavo Lenri", 1), ("Sami Tirpa", 1)]),
        ("multiline_and_colons.json", 2, {"empty": 1}, [("Kavo Lenri", 1), ("Sami Tirpa", 1)]),
        (
            "near_identical_names.txt",
            4,
            {},
            [("Rina Vell", 2), ("Rina VeIl", 1), ("Rina  Vell", 1)],
        ),
    ],
)
def test_edge_case_preview(
    client: TestClient,
    name: str,
    n_messages: int,
    excluded: dict[str, int],
    speakers: list[tuple[str, int]],
) -> None:
    r = _preview(client, name)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["parser_version"] == PARSER_VERSION
    assert body["n_messages"] == n_messages
    assert body["excluded_reason_counts"] == excluded
    assert _speakers(body) == speakers
    assert body["n_unparsed_lines"] == 0
    assert not any("emporary" in w for w in body["warnings"])


@pytest.mark.parametrize("name", ["empty.txt", "empty.json"])
def test_edge_case_empty_is_422(client: TestClient, name: str) -> None:
    r = _preview(client, name)
    assert r.status_code == 422
    assert r.json()["code"] == "unusable_content"


def _compare(client: TestClient, name: str, speaker_a: str, speaker_b: str) -> Any:
    data = (EDGE / name).read_bytes()
    return client.post(
        "/v1/comparisons",
        files={"file_a": (name, data, "text/plain"), "file_b": (name, data, "text/plain")},
        data={"speaker_a": speaker_a, "speaker_b": speaker_b},
    )


def test_near_identical_names_never_merged_in_comparison(client: TestClient) -> None:
    r = _compare(client, "near_identical_names.txt", "Rina Vell", "Rina VeIl")
    assert r.status_code == 201, r.text
    report = client.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["report"]
    # Exactly the named speaker's messages: 2 for "Rina Vell", 1 for "Rina VeIl".
    assert report["quality_a"]["eligible_messages"] == 2
    assert report["quality_a"]["n_total_messages"] == 2
    assert report["quality_b"]["eligible_messages"] == 1
    assert report["decision"] == "INCONCLUSIVE"
    assert report["abstention_reason"] == "insufficient_input"


def test_name_variant_not_present_is_speaker_not_found(client: TestClient) -> None:
    r = _compare(client, "near_identical_names.txt", "Rina Vell", "rina vell")
    assert r.status_code == 422
    assert r.json()["code"] == "speaker_not_found"


def test_report_quality_stats_and_versions(client: TestClient) -> None:
    r = _compare(client, "bot_and_system.txt", "Kavo Lenri", "Kavo Lenri")
    assert r.status_code == 201, r.text
    report = client.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["report"]
    q = report["quality_a"]
    assert q["eligible_messages"] == 1
    assert q["excluded_reason_counts"] == {"media": 1}
    assert q["n_total_messages"] == 2
    assert q["unique_words"] == 4  # "ok see u there"
    assert q["n_conversations"] == 1
    assert q["time_span_seconds"] is None  # one eligible message
    assert q["sufficient"] is False
    assert "very_few_messages" in q["warnings"]
    assert report["model_versions"]["parser"] == PARSER_VERSION
    assert not any("emporary parser" in lim for lim in report["limitations"])


def test_all_speaker_messages_excluded_is_inconclusive(client: TestClient) -> None:
    # Speaker present but every message is excluded: a report, not an error.
    r = _compare(client, "bot_and_system.txt", "Kavo Lenri", "ReminderBot")
    assert r.status_code == 201, r.text
    report = client.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()["report"]
    assert report["quality_b"]["eligible_messages"] == 0
    assert report["quality_b"]["excluded_reason_counts"] == {"bot": 1}
    assert report["abstention_reason"] == "insufficient_input"


def test_cors_default_origin_with_credentials(client: TestClient) -> None:
    r = client.options(
        "/v1/parse-preview",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert r.headers["access-control-allow-credentials"] == "true"
    r = client.get("/v1/health/live", headers={"Origin": "http://localhost:3000"})
    assert r.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "X-Request-ID" in r.headers["access-control-expose-headers"]


def test_cors_rejects_other_origins(make_client: Callable[..., TestClient]) -> None:
    c = make_client(settings=Settings(cors_origins=("https://app.example",)))
    r = c.get("/v1/health/live", headers={"Origin": "http://localhost:3000"})
    assert "access-control-allow-origin" not in r.headers
    r = c.get("/v1/health/live", headers={"Origin": "https://app.example"})
    assert r.headers["access-control-allow-origin"] == "https://app.example"
