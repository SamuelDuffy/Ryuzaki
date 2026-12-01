"""F7b + A4: file structure, mapping proposals (fake model), applying and saving a mapping.

All records are synthetic and generated here. MARKER is in every message so any leak of message
text into a response, the model's input, the audit trail or the logs is caught.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import json
import logging
import threading
import urllib.request
import uuid
from collections.abc import Callable
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from textstyle_api.audit import AuditLog
from textstyle_api.field_mapping import (
    alternatives,
    check_mapping,
    file_structure,
    heuristic_mapping,
    not_author_or_text,
    shape_of,
)
from textstyle_api.settings import Settings

from .conftest import FakeClock

MARKER = f"zqxmap{uuid.uuid4().hex[:12]}"
NAMES = ("Alpha Synth", "Beta Synth")
FILENAME_MARK = "secretfilename"


def _records(n_each: int = 24) -> list[dict[str, Any]]:
    out = []
    for i in range(n_each * 2):
        who = NAMES[i % 2]
        out.append(
            {
                "id": i,
                "from": {"name": who, "email": f"{who.split()[0].lower()}@example.org"},
                "body": f"the soup turned out great today and {MARKER} number {i}",
                "sent": f"2024-04-{1 + i % 28:02d}T10:{i % 60:02d}:00Z",
                "thread": f"t{i % 3}",
                "flags": ["x"] if i % 5 == 0 else [],
            }
        )
    return out


MAPPING = {
    "speaker": "from.name",
    "text": "body",
    "timestamp": "sent",
    "conversation_id": "thread",
}


def _json_bytes() -> bytes:
    return json.dumps(_records()).encode()


def _jsonl_bytes() -> bytes:
    return "\n".join(json.dumps(r) for r in _records()).encode()


def _csv_bytes(header: bool = True) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    if header:
        w.writerow(["Post ID", "Author", "Post body", "Posted at"])
    for r in _records():
        w.writerow([r["id"], r["from"]["name"], r["body"], r["sent"]])
    return buf.getvalue().encode()


CSV_MAPPING = {"speaker": "Author", "text": "Post body", "timestamp": "Posted at"}


def _file(data: bytes, name: str = f"{FILENAME_MARK}.json") -> dict[str, Any]:
    return {"file": (name, data, "application/octet-stream")}


def _no_leak(text: str) -> None:
    assert MARKER not in text
    assert "soup" not in text
    for n in NAMES:
        assert n not in text
    assert "example.org" not in text
    assert FILENAME_MARK not in text


# ---------------------------------------------------------------- structure


def test_structure_lists_paths_kinds_and_fill_without_values(client: TestClient) -> None:
    r = client.post("/v1/file-structure", files=_file(_json_bytes()))
    assert r.status_code == 200, r.text
    _no_leak(r.text)
    s = r.json()
    assert s["container"] == "json_array" and s["n_records"] == 48
    fields = {f["path"]: f for f in s["fields"]}
    assert set(fields) == {"id", "from.name", "from.email", "body", "sent", "thread", "flags"}
    assert fields["body"]["kind"] == "text" and fields["body"]["fill_rate"] == 1.0
    assert fields["body"]["median_words"] == 10
    assert fields["from.name"]["kind"] == "text"
    assert fields["from.name"]["distinct_rate"] == pytest.approx(2 / 48, abs=1e-4)
    assert fields["from.email"]["kind"] == "email"
    assert fields["sent"]["kind"] == "timestamp"
    assert fields["id"]["kind"] == "number"
    assert fields["flags"]["kind"] == "list"
    row = s["sample_rows"][0]
    assert row["body"] == {
        "kind": "text",
        "chars": len(_records()[0]["body"]),
        "words": 10,
        "items": None,
    }
    assert row["from.email"]["kind"] == "email" and row["from.email"]["chars"] is None
    assert row["flags"] == {"kind": "list", "chars": None, "words": None, "items": 1}
    assert len(s["sample_rows"]) == 3
    assert "No values from the file" in s["redaction"]


def test_structure_reads_jsonl_and_csv(client: TestClient) -> None:
    r = client.post("/v1/file-structure", files=_file(_jsonl_bytes(), "x.jsonl"))
    assert r.status_code == 200 and r.json()["container"] == "json_lines"
    r = client.post("/v1/file-structure", files=_file(_csv_bytes(), "x.csv"))
    assert r.status_code == 200, r.text
    _no_leak(r.text)
    s = r.json()
    assert s["container"] == "csv"
    assert [f["path"] for f in s["fields"]][:4] == ["Author", "Post ID", "Post body", "Posted at"]


def test_headerless_csv_is_refused_and_not_echoed(client: TestClient) -> None:
    r = client.post("/v1/file-structure", files=_file(_csv_bytes(header=False), "x.csv"))
    assert r.status_code == 422
    assert r.json()["code"] == "not_mappable"
    _no_leak(r.text)


def test_content_keys_and_rare_paths_are_hidden() -> None:
    rows = [
        {"user": NAMES[i % 2], "text": f"hello {MARKER} {i}", f"key with {MARKER}.x": 1}
        for i in range(40)
    ]
    rows[0]["rare"] = "one"  # present in 1 of 40 records (< 5%)
    for i, r in enumerate(rows):  # one key per record, named like a user: rare, so hidden
        r[f"user{i}"] = True
    s = file_structure(json.dumps(rows).encode(), max_bytes=10**6)
    assert {f.path for f in s.fields} == {"user", "text"}
    assert s.n_fields_hidden == 1 + 1 + 40
    assert MARKER not in s.model_dump_json()


def test_not_mappable_json_and_formats(client: TestClient) -> None:
    r = client.post("/v1/file-structure", files=_file(b'{"a": 1,\n "b": 2}', "x.json"))
    assert r.status_code == 422 and r.json()["code"] == "not_mappable"
    r = client.post("/v1/file-structure", files=_file(b"[1, 2]", "x.json"))
    assert r.status_code == 422 and r.json()["code"] == "not_mappable"
    r = client.post("/v1/file-structure", files=_file(b"x", "x.txt"))
    assert r.status_code == 422 and r.json()["code"] == "not_mappable"


def test_value_shapes() -> None:
    assert shape_of(None).kind == "empty"
    assert shape_of("  ").kind == "empty"
    assert shape_of(True).kind == "boolean"
    assert shape_of("12.5").kind == "number"
    assert shape_of("2024-04-01T10:00:00Z").kind == "timestamp"
    assert shape_of("4/1/2024 10:00").kind == "other_date"
    assert shape_of("a@b.org").kind == "email"
    assert shape_of("https://x.org/y").kind == "url"
    assert shape_of({"a": 1}).kind == "object"
    assert shape_of("two words").model_dump() == {
        "kind": "text",
        "chars": 9,
        "words": 2,
        "items": None,
    }


# ---------------------------------------------------------------- checks and heuristic


def test_check_mapping_codes() -> None:
    s = file_structure(_json_bytes(), max_bytes=10**6)
    assert check_mapping(s, MAPPING) == []
    assert check_mapping(s, {"speaker": "from.name"}) == ["missing_role"]
    assert check_mapping(s, {"speaker": "from.name", "text": "nope"}) == ["unknown_field"]
    assert check_mapping(s, {"speaker": "body", "text": "body"}) == [
        "same_field",
        "speaker_is_long_text",
    ]
    assert check_mapping(s, {"speaker": "from.name", "text": "id"}) == ["text_wrong_kind"]
    assert check_mapping(s, {"speaker": "from.name", "text": "body", "timestamp": "thread"}) == [
        "timestamp_wrong_kind"
    ]
    assert check_mapping(s, {"speaker": "flags", "text": "body"}) == ["speaker_wrong_kind"]
    assert check_mapping(s, {"speaker": "from.name", "text": "body", "author": "id"}) == [
        "unknown_role"
    ]


def test_heuristic_mapping_and_reasons() -> None:
    s = file_structure(_json_bytes(), max_bytes=10**6)
    mapping, reasons = heuristic_mapping(s)
    assert mapping == MAPPING
    assert set(reasons) == set(MAPPING)
    assert reasons["text"] == "Longest varied text: median 10 words, filled in 100% of records."
    csv_s = file_structure(_csv_bytes(), max_bytes=10**6)
    assert heuristic_mapping(csv_s)[0] == CSV_MAPPING
    only_numbers = file_structure(b'[{"a": 1, "b": 2}, {"a": 3, "b": 4}]', max_bytes=10**6)
    assert heuristic_mapping(only_numbers) == (None, {})


# ---------------------------------------------------------------- proposals


def _proposal_client(
    make_client: Callable[..., TestClient],
    answer: dict[str, Any] | Exception,
    seen: list[dict[str, Any]],
) -> TestClient:
    def fake(structure: dict[str, Any]) -> dict[str, Any]:
        seen.append(structure)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return make_client(mapper=fake)


GOOD_ANSWER = {
    "speaker": {"field": "from.email", "reason": "Short repeated addresses."},
    "text": {"field": "body", "reason": "Longest varied text field."},
    "timestamp": {"field": "sent", "reason": "ISO times."},
    "conversation_id": None,
}


def test_proposal_from_the_assistant_sees_structure_only(
    make_client: Callable[..., TestClient],
) -> None:
    seen: list[dict[str, Any]] = []
    c = _proposal_client(make_client, GOOD_ANSWER, seen)
    r = c.post("/v1/mapping-proposal", files=_file(_json_bytes()))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {
        "source": "assistant",
        "assistant": "used",
        "mapping": {
            "speaker": "from.email",
            "text": "body",
            "timestamp": "sent",
            "conversation_id": None,
        },
        "reasons": {
            "speaker": "Short repeated addresses.",
            "text": "Longest varied text field.",
            "timestamp": "ISO times.",
        },
        "rejected_because": [],
        # Added by deterministic code: the other field that could hold the author.
        "alternatives": {"speaker": ["from.name"]},
    }
    assert len(seen) == 1
    sent = json.dumps(seen[0])
    _no_leak(sent)
    assert set(seen[0]) == {
        "container",
        "n_records",
        "n_not_records",
        "fields",
        "n_fields_hidden",
        "sample_rows",
        "redaction",
    }


@pytest.mark.parametrize(
    ("answer", "codes"),
    [
        (
            {"speaker": {"field": "body"}, "text": {"field": "body"}},
            ["same_field", "speaker_is_long_text"],
        ),
        ({"speaker": {"field": "from.name"}, "text": {"field": "nope"}}, ["unknown_field"]),
        ({"speaker": {"field": "from.name"}, "text": {"field": "sent"}}, ["text_wrong_kind"]),
        ({"text": {"field": "body"}}, ["missing_role"]),
        ({}, ["missing_role"]),
    ],
)
def test_invalid_assistant_proposals_fall_back_to_the_rules(
    make_client: Callable[..., TestClient], answer: dict[str, Any], codes: list[str]
) -> None:
    c = _proposal_client(make_client, answer, [])
    body = c.post("/v1/mapping-proposal", files=_file(_json_bytes())).json()
    assert body["source"] == "heuristic" and body["assistant"] == "rejected"
    assert body["rejected_because"] == codes
    assert body["mapping"] == MAPPING


def test_bad_reasons_are_replaced(make_client: Callable[..., TestClient]) -> None:
    answer = {
        "speaker": {"field": "from.name", "reason": "Likely the same author in every row."},
        "text": {"field": "body", "reason": "x" * 200},
    }
    c = _proposal_client(make_client, answer, [])
    body = c.post("/v1/mapping-proposal", files=_file(_json_bytes())).json()
    assert body["source"] == "assistant"
    assert body["rejected_because"] == ["reason_replaced"]
    assert body["reasons"]["speaker"].startswith("Short repeated values")
    assert body["reasons"]["text"].startswith("Longest varied text")


def test_assistant_off_or_failing_gives_the_labelled_heuristic(
    client: TestClient, make_client: Callable[..., TestClient]
) -> None:
    body = client.post("/v1/mapping-proposal", files=_file(_json_bytes())).json()
    assert (body["source"], body["assistant"], body["mapping"]) == ("heuristic", "off", MAPPING)
    failing = _proposal_client(make_client, RuntimeError("down"), [])
    body = failing.post("/v1/mapping-proposal", files=_file(_json_bytes())).json()
    assert (body["source"], body["assistant"]) == ("heuristic", "unavailable")


# ---------------------------------------------------------------- applying


def test_unknown_records_need_a_mapping_then_preview_counts(client: TestClient) -> None:
    for data, name in (
        (_json_bytes(), "x.json"),
        (_csv_bytes(), "x.csv"),
        (_jsonl_bytes(), "x.jsonl"),
    ):
        r = client.post("/v1/parse-preview", files=_file(data, name))
        assert r.status_code == 422, name
        assert r.json()["code"] == "needs_mapping"
        _no_leak(r.text)
    r = client.post(
        "/v1/parse-preview", files=_file(_json_bytes()), data={"mapping": json.dumps(MAPPING)}
    )
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["format"] == "mapped"
    assert p["n_messages"] == 48
    assert {s["speaker"]: s["n_messages"] for s in p["speakers"]} == {NAMES[0]: 24, NAMES[1]: 24}
    assert p["speakers"][0]["first_message_utc"].startswith("2024-04-01")
    assert p["mapping"] == MAPPING
    r = client.post(
        "/v1/parse-preview",
        files=_file(_csv_bytes(), "x.csv"),
        data={"mapping": json.dumps(CSV_MAPPING)},
    )
    assert r.status_code == 200 and r.json()["n_messages"] == 48


def test_invalid_mappings_are_refused_without_echo(client: TestClient) -> None:
    bad = {"speaker": "from.name", "text": "sent"}
    r = client.post(
        "/v1/parse-preview", files=_file(_json_bytes()), data={"mapping": json.dumps(bad)}
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_mapping"
    assert "text_wrong_kind" in r.json()["message"] and "sent" not in r.json()["message"]
    r = client.post("/v1/parse-preview", files=_file(_json_bytes()), data={"mapping": "{nope"})
    assert r.status_code == 400 and r.json()["code"] == "invalid_mapping"
    r = client.post(
        "/v1/parse-preview",
        files=_file(b"[2024-01-01 10:00:00] A: hi\n", "x.txt"),
        data={"mapping": json.dumps(MAPPING)},
    )
    assert r.status_code == 422 and r.json()["code"] == "mapping_not_applicable"


def test_known_json_chat_still_parses_without_mapping(client: TestClient) -> None:
    rows = [{"speaker": "A", "content": "hello there"}]
    r = client.post("/v1/parse-preview", files=_file(json.dumps(rows).encode(), "x.json"))
    assert r.status_code == 200 and r.json()["format"] == "json"
    assert r.json()["mapping"] is None


def test_compare_and_account_sample_with_mappings(client: TestClient) -> None:
    m = json.dumps(MAPPING)
    r = client.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.json", _json_bytes(), "application/json"),
            "file_b": ("b.json", _json_bytes(), "application/json"),
        },
        data={"speaker_a": NAMES[0], "speaker_b": NAMES[1], "mapping_a": m, "mapping_b": m},
    )
    assert r.status_code == 201, r.text
    rep = client.get(f"/v1/comparisons/{r.json()['job_id']}/report").json()
    assert rep["evidence"]["file_a"]["format"] == "mapped"
    assert rep["evidence"]["file_a"]["mapping"] == MAPPING
    r = client.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.json", _json_bytes(), "application/json"),
            "file_b": ("b.json", _json_bytes(), "application/json"),
        },
        data={"speaker_a": NAMES[0], "speaker_b": NAMES[1]},
    )
    assert r.status_code == 422 and r.json()["code"] == "needs_mapping"
    r = client.post(
        "/v1/account-sample",
        files=_file(_json_bytes()),
        data={"speaker": NAMES[0], "n": "2", "mapping": m},
    )
    assert r.status_code == 200, r.text
    assert r.json()["n_messages"] == 24


# ---------------------------------------------------------------- saved with the case


@pytest.fixture
def audit(clock: FakeClock) -> AuditLog:
    return AuditLog(clock)


@pytest.fixture
def cc(make_client: Callable[..., TestClient], tmp_path: Path, audit: AuditLog) -> TestClient:
    return make_client(settings=Settings(cases_dir=tmp_path / "store"), audit=audit)


def test_case_keeps_the_mapping_and_audits_field_paths_only(
    cc: TestClient, audit: AuditLog, tmp_path: Path
) -> None:
    case_id = cc.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    r = cc.post(f"/v1/cases/{case_id}/files", files=_file(_json_bytes()))
    assert r.status_code == 422 and r.json()["code"] == "needs_mapping"
    r = cc.post(
        f"/v1/cases/{case_id}/files",
        files=_file(_json_bytes()),
        data={"mapping": json.dumps(MAPPING), "mapping_source": "assistant", "file_id": "E3"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["preview"]["mapping"] == MAPPING
    assert r.json()["mapping_source"] == "assistant"
    # Reopening: the case returns the mapping, and choices work on mapped accounts.
    case = cc.get(f"/v1/cases/{case_id}").json()
    assert case["files"][0]["preview"]["mapping"] == MAPPING
    r = cc.patch(f"/v1/cases/{case_id}", json={"known": {"file_id": "E3", "account": NAMES[0]}})
    assert r.status_code == 200, r.text
    # A stale stored preview is read again WITH the stored mapping.
    meta_path = tmp_path / "store" / case_id / "case.json"
    meta = json.loads(meta_path.read_text())
    meta["files"][0]["preview"] = {"format": "mapped"}
    meta_path.write_text(json.dumps(meta))
    again = cc.get(f"/v1/cases/{case_id}").json()["files"][0]
    assert again["preview"]["n_messages"] == 48 and again["preview"]["mapping"] == MAPPING
    added = [e for e in audit.entries() if e["event"] == "case_file_added"]
    assert added[0]["mapping"] == MAPPING and added[0]["mapping_source"] == "assistant"
    history = cc.get(f"/v1/cases/{case_id}/history").json()["events"]
    ev = next(e for e in history if e["event"] == "case_file_added")
    assert ev["mapping"] == MAPPING and ev["mapping_source"] == "assistant"
    _no_leak(json.dumps(audit.entries()))
    stored = meta_path.read_text()
    assert MARKER not in stored


def test_no_text_in_logs(
    make_client: Callable[..., TestClient], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    c = _proposal_client(make_client, GOOD_ANSWER, [])
    c.post("/v1/file-structure", files=_file(_json_bytes()))
    c.post("/v1/file-structure", files=_file(_csv_bytes(header=False), "x.csv"))
    c.post("/v1/mapping-proposal", files=_file(_json_bytes()))
    c.post("/v1/parse-preview", files=_file(_json_bytes()))
    c.post("/v1/parse-preview", files=_file(_json_bytes()), data={"mapping": json.dumps(MAPPING)})
    c.post(
        "/v1/parse-preview",
        files=_file(_json_bytes()),
        data={"mapping": json.dumps({"speaker": "body", "text": "body"})},
    )
    text = caplog.text + "".join(repr(r.__dict__) for r in caplog.records)
    assert "file-structure" in caplog.text  # the access log ran
    _no_leak(text)


def test_agent_server_map_route_with_a_fake_model() -> None:
    """agent/server.py's /map handler, without loading MLX (fake Extractor)."""
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("agent_server", root / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    seen: list[dict[str, Any]] = []

    class Fake:
        name = "fake@0"

        def map_fields(self, structure: dict[str, Any]) -> dict[str, Any]:
            seen.append(structure)
            return {"text": {"field": "body", "reason": "r"}}

    server = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(Fake()))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/map"
        structure = file_structure(_json_bytes(), max_bytes=10**6).model_dump(mode="json")
        req = urllib.request.Request(url, data=json.dumps({"structure": structure}).encode())
        with urllib.request.urlopen(req, timeout=5) as resp:
            out = json.loads(resp.read())
        assert out == {"proposal": {"text": {"field": "body", "reason": "r"}}, "model": "fake@0"}
        assert seen == [structure]
        bad = urllib.request.Request(url, data=b'{"nope": 1}')
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(bad, timeout=5)
        assert e.value.code == 400
    finally:
        server.shutdown()


# ---------------------------------------------------------------- blind review fixes
# A recipient or quoted field must never win the author / text role, and when another field
# could also hold it the proposal names it so the examiner checks which one is right.


def _dm_records() -> list[dict[str, Any]]:
    """Direct messages: the sender is in an unhinted field, the recipient's name in a field the
    old rules liked ("name")."""
    return [
        {
            "who": NAMES[i % 2],
            "recipient": {"name": NAMES[(i + 1) % 2]},
            "body": f"see you at the market later {MARKER} {i}",
            "sent": f"2024-05-{1 + i % 28:02d}T09:00:00Z",
        }
        for i in range(48)
    ]


def _reply_records() -> list[dict[str, Any]]:
    """Replies quoting a longer earlier message: the quote has more words than the reply."""
    return [
        {
            "author": NAMES[i % 2],
            "body": f"yes agreed {MARKER} {i}",
            "quoted_text": f"we should move the meeting to thursday because the room is busy {i}",
            "in_reply_to": {"author": NAMES[(i + 1) % 2]},
        }
        for i in range(48)
    ]


def test_reply_text_is_the_writers_own_reply() -> None:
    """Found in the real-model trial: `reply_text` beside `quoted_text` is the writer's reply."""
    rows = [
        {
            "sender": NAMES[i % 2],
            "reply_text": f"fine by me {MARKER} {i}",
            "quoted_text": f"we should move the meeting to thursday because the room is busy {i}",
        }
        for i in range(48)
    ]
    mapping, _ = heuristic_mapping(_structure(rows))
    assert mapping is not None
    assert mapping["speaker"] == "sender" and mapping["text"] == "reply_text"
    assert not not_author_or_text("reply_text")
    assert not_author_or_text("in_reply_to.author") and not_author_or_text("replied_to.body")


def _structure(rows: list[dict[str, Any]]) -> Any:
    return file_structure(json.dumps(rows).encode(), max_bytes=10**6)


def test_recipient_never_wins_the_author() -> None:
    s = _structure(_dm_records())
    mapping, _ = heuristic_mapping(s)
    assert mapping is not None
    assert mapping["speaker"] == "who" and mapping["text"] == "body"
    assert alternatives(s, mapping) == {"speaker": ["recipient.name"]}
    assert not_author_or_text("recipient.name") and not_author_or_text("reply_to.author")
    assert not not_author_or_text("from.name") and not not_author_or_text("photo_url")


def test_quoted_text_never_wins_the_message_text() -> None:
    s = _structure(_reply_records())
    mapping, _ = heuristic_mapping(s)
    assert mapping is not None
    assert mapping["text"] == "body" and mapping["speaker"] == "author"
    assert alternatives(s, mapping) == {
        "speaker": ["in_reply_to.author"],
        "text": ["quoted_text"],
    }


def test_alternatives_are_returned_for_rules_and_assistant(
    client: TestClient, make_client: Callable[..., TestClient]
) -> None:
    data = json.dumps(_reply_records()).encode()
    body = client.post("/v1/mapping-proposal", files=_file(data)).json()
    assert body["source"] == "heuristic"
    assert body["alternatives"] == {"speaker": ["in_reply_to.author"], "text": ["quoted_text"]}
    _no_leak(json.dumps(body))
    # The assistant picks the quote and the replied-to author: refused by deterministic code.
    answer = {"speaker": {"field": "in_reply_to.author"}, "text": {"field": "quoted_text"}}
    c = _proposal_client(make_client, answer, [])
    body = c.post("/v1/mapping-proposal", files=_file(data)).json()
    assert (body["source"], body["assistant"]) == ("heuristic", "rejected")
    assert body["rejected_because"] == [
        "speaker_named_like_someone_else",
        "text_named_like_someone_else",
    ]
    assert body["mapping"]["text"] == "body"
    # A valid assistant proposal also gets the alternatives from code, not from the model.
    answer = {"speaker": {"field": "author"}, "text": {"field": "body"}}
    c = _proposal_client(make_client, answer, [])
    body = c.post("/v1/mapping-proposal", files=_file(data)).json()
    assert body["source"] == "assistant"
    assert body["alternatives"] == {"speaker": ["in_reply_to.author"], "text": ["quoted_text"]}


def test_case_records_the_proposal_shown_even_when_edited(cc: TestClient, audit: AuditLog) -> None:
    case_id = cc.post("/v1/cases", json={"name": "Synthetic"}).json()["case_id"]
    shown: dict[str, Any] = {
        "source": "assistant",
        "mapping": {"speaker": "from.email", "text": "body", "timestamp": "sent"},
        "rejected_because": ["reason_replaced"],
    }
    url = f"/v1/cases/{case_id}/files"
    not_listed = json.dumps({**shown, "mapping": {"speaker": "soup x", "text": "body"}})
    for bad in ("{nope", not_listed):
        r = cc.post(
            url,
            files=_file(_json_bytes()),
            data={
                "mapping": json.dumps(MAPPING),
                "mapping_source": "examiner",
                "mapping_proposal": bad,
            },
        )
        assert r.status_code == 400 and r.json()["code"] == "invalid_mapping_proposal"
        assert "soup" not in r.text
    r = cc.post(
        url,
        files=_file(_json_bytes()),
        data={
            "mapping": json.dumps(MAPPING),
            "mapping_source": "examiner",
            "mapping_proposal": json.dumps(shown),
        },
    )
    assert r.status_code == 201, r.text
    added = [e for e in audit.entries() if e["event"] == "case_file_added"]
    assert len(added) == 1
    assert added[0]["mapping"] == MAPPING and added[0]["mapping_source"] == "examiner"
    assert added[0]["mapping_proposal"] == {
        "source": "assistant",
        "mapping": {**shown["mapping"], "conversation_id": None},
        "rejected_because": ["reason_replaced"],
    }
    ev = next(
        e
        for e in cc.get(f"/v1/cases/{case_id}/history").json()["events"]
        if e["event"] == "case_file_added"
    )
    assert ev["mapping_proposal"]["source"] == "assistant"
    assert ev["mapping_proposal"]["mapping"]["speaker"] == "from.email"
    _no_leak(json.dumps(audit.entries()))


def test_report_document_shows_the_fields_used(client: TestClient) -> None:
    m = json.dumps(MAPPING)
    r = client.post(
        "/v1/comparisons",
        files={
            "file_a": ("a.json", _json_bytes(), "application/json"),
            "file_b": ("b.json", _json_bytes(), "application/json"),
        },
        data={
            "speaker_a": NAMES[0],
            "speaker_b": NAMES[1],
            "mapping_a": m,
            "mapping_b": m,
            "mapping_source_a": "heuristic",
        },
    )
    assert r.status_code == 201, r.text
    job = r.json()["job_id"]
    ev = client.get(f"/v1/comparisons/{job}/report").json()["evidence"]
    assert ev["file_a"]["mapping_source"] == "heuristic"
    assert ev["file_b"]["mapping_source"] is None
    doc = client.get(f"/v1/comparisons/{job}/report/document").text
    assert "Fields used" in doc and "Field mapping source" in doc
    assert "Author (who wrote each message): <code>from.name</code>" in doc
    assert "Message text: <code>body</code>" in doc
    assert "suggested by fixed rules, checked and approved by the examiner" in doc
    assert "not recorded" in doc
    assert MARKER not in doc and "soup" not in doc


def test_report_document_without_mapping_has_no_field_rows(
    client: TestClient, create_job: Callable[[TestClient], str]
) -> None:
    doc = client.get(f"/v1/comparisons/{create_job(client)}/report/document").text
    assert "Fields used" not in doc
