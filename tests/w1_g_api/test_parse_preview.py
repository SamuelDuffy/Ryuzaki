"""POST /v1/parse-preview, incl. 400/413/415/422. Synthetic text only."""

from __future__ import annotations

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
    # No message text in the preview: only names and counts.
    assert set(body["speakers"][0]) == {"speaker", "n_messages", "n_tokens"}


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
