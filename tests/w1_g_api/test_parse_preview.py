"""POST /v1/parse-preview, incl. 400/413/415/422. Synthetic text only."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterator
from pathlib import Path

from fastapi.testclient import TestClient
from textstyle_api.settings import Settings

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_only"


def test_preview_txt_fixture(client: TestClient) -> None:
    data = (FIXTURES / "chats" / "conv_pets_01.txt").read_bytes()
    r = client.post("/v1/parse-preview", files={"file": ("c.txt", data, "text/plain")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "txt"
    assert body["n_messages"] == 24
    assert len(body["speakers"]) == 4
    assert all(s["n_messages"] == 6 for s in body["speakers"])
    # No message text in the preview: only names, counts and the time span.
    assert set(body["speakers"][0]) == {
        "speaker",
        "n_messages",
        "n_tokens",
        "first_message_utc",
        "last_message_utc",
        "register_check",
        "identity_basis",
    }
    assert body["sha256"] == hashlib.sha256(data).hexdigest()
    assert body["n_bytes"] == len(data)


def test_preview_json_fixture(client: TestClient) -> None:
    data = (FIXTURES / "chats" / "conv_pets_01.json").read_bytes()
    r = client.post("/v1/parse-preview", files={"file": ("c.json", data, "application/json")})
    assert r.status_code == 200, r.text
    assert r.json()["format"] == "json"
    assert r.json()["n_messages"] == 24


def test_preview_bom_crlf(client: TestClient) -> None:
    data = (FIXTURES / "edge_cases" / "bom_crlf.txt").read_bytes()
    r = client.post("/v1/parse-preview", files={"file": ("c.txt", data, "text/plain")})
    assert r.status_code == 200
    assert "Kavo Lenri" in {s["speaker"] for s in r.json()["speakers"]}


def test_preview_415_extension(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", files={"file": ("c.pdf", b"x", "text/plain")})
    assert r.status_code == 415
    assert r.json()["code"] == "unsupported_media_type"


def test_preview_415_media_type(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", files={"file": ("c.txt", b"x", "image/png")})
    assert r.status_code == 415


def test_preview_413_file_over_limit(
    make_client: Callable[..., TestClient], small_settings: Settings
) -> None:
    c = make_client(settings=small_settings)
    r = c.post("/v1/parse-preview", files={"file": ("c.txt", b"a" * 1001, "text/plain")})
    assert r.status_code == 413
    assert r.json()["code"] == "payload_too_large"


def test_preview_413_declared_body_over_limit(
    make_client: Callable[..., TestClient], small_settings: Settings
) -> None:
    c = make_client(settings=small_settings)
    body = b"a" * (small_settings.max_request_bytes + 1)
    r = c.post("/v1/parse-preview", content=body, headers={"Content-Type": "text/plain"})
    assert r.status_code == 413
    assert r.json()["request_id"] == r.headers["X-Request-ID"]


def test_preview_413_chunked_body_over_limit(
    make_client: Callable[..., TestClient], small_settings: Settings
) -> None:
    c = make_client(settings=small_settings)
    boundary = "bnd"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="c.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
    ).encode()

    def stream() -> Iterator[bytes]:  # no Content-Length -> chunked
        yield head
        for _ in range(200):
            yield b"a" * 1000
        yield f"\r\n--{boundary}--\r\n".encode()

    r = c.post(
        "/v1/parse-preview",
        content=stream(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert r.status_code == 413


def test_preview_422_empty(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", files={"file": ("c.txt", b"", "text/plain")})
    assert r.status_code == 422
    assert r.json()["code"] == "unusable_content"


def test_preview_422_invalid_json(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", files={"file": ("c.json", b"{not json", "text/plain")})
    assert r.status_code == 422
    assert "invalid_json" in r.json()["message"]


def test_preview_422_json_not_array(client: TestClient) -> None:
    data = json.dumps({"speaker": "a", "content": "b"}).encode()
    r = client.post("/v1/parse-preview", files={"file": ("c.json", data, "application/json")})
    assert r.status_code == 422


def test_preview_422_not_utf8(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", files={"file": ("c.txt", b"\xff\xfe\xfa", "text/plain")})
    assert r.status_code == 422
    assert "not_utf8" in r.json()["message"]


def test_preview_400_missing_file(client: TestClient) -> None:
    r = client.post("/v1/parse-preview", data={"other": "x"})
    assert r.status_code == 400
    body = r.json()
    assert body["code"] == "malformed_request"
    assert body["details"] == [{"loc": ["body", "file"], "type": "missing"}]


def _texts_absent(body: object, texts: list[str]) -> bool:
    dumped = json.dumps(body)
    return not any(t in dumped for t in texts)


def test_preview_whatsapp_txt_is_detected(client: TestClient) -> None:
    data = (
        b"31/12/20, 21:41 - Messages and calls are end-to-end encrypted.\n"
        b"31/12/20, 21:41 - Ana Vale: are we still on for the ferry\n"
        b"01/01/21, 9:05 - Ben Ruiz: yes see u at the pier at 8\n"
        b"02/01/21, 10:15 - Ana Vale: running a bit late, save me a seat\n"
    )
    r = client.post("/v1/parse-preview", files={"file": ("chat.txt", data, "text/plain")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "whatsapp"
    ana = next(s for s in body["speakers"] if s["speaker"] == "Ana Vale")
    assert ana["n_messages"] == 2
    assert ana["first_message_utc"].startswith("2020-12-31")
    assert ana["last_message_utc"].startswith("2021-01-02")
    assert _texts_absent(body, ["ferry", "pier", "save me a seat"])


def test_preview_mbox_email(client: TestClient) -> None:
    msgs = [
        (
            "Gil Park <gil@example.test>",
            "Mon, 04 Jan 2021 10:00:00 +0000",
            "the harbour draft is ready",
        ),
        (
            "Hana Ito <hana@example.test>",
            "Tue, 05 Jan 2021 11:30:00 +0000",
            "thanks, reading it tonight",
        ),
    ]
    data = "".join(
        f"From x {d}\nFrom: {a}\nDate: {d}\nContent-Type: text/plain\n\n{t}\n\n" for a, d, t in msgs
    ).encode()
    r = client.post("/v1/parse-preview", files={"file": ("sent.mbox", data, "application/mbox")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "email"
    assert {s["speaker"] for s in body["speakers"]} == {"gil@example.test", "hana@example.test"}
    assert _texts_absent(body, ["harbour draft", "reading it tonight"])


def test_preview_discord_json_is_detected(client: TestClient) -> None:
    export = {
        "guild": {"name": "Harbor"},
        "channel": {"name": "general"},
        "messages": [
            {
                "id": "1",
                "timestamp": "2024-03-02T10:00:00+00:00",
                "content": "morning all",
                "author": {"name": "wren", "isBot": False},
            },
            {
                "id": "2",
                "timestamp": "2024-03-02T10:01:00+00:00",
                "content": "deploy done",
                "author": {"name": "ci-bot", "isBot": True},
            },
        ],
    }
    data = json.dumps(export).encode()
    r = client.post("/v1/parse-preview", files={"file": ("server.json", data, "application/json")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "discord"
    assert [s["speaker"] for s in body["speakers"]] == ["wren"]  # bots are skipped
