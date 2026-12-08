"""The local extraction server's HTTP surface (agent/server.py), with a fake extractor (no model):
every route answers valid bodies with the extractor's output and malformed or oversized bodies
with 400, unknown paths with 404. Synthetic names only."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _server_module() -> Any:
    spec = importlib.util.spec_from_file_location("agent_server", ROOT / "agent" / "server.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeExtractor:
    name = "fake@0"

    def __call__(self, request: str, files: dict[str, list[str]]) -> dict[str, Any]:
        return {"intent": "compare", "n_request_chars": len(request), "files": sorted(files)}

    def describe(self, facts: dict[str, Any]) -> str:
        return f"{len(facts)} facts"

    def review(self, warnings: list[dict[str, Any]]) -> dict[str, Any]:
        return {"order": [w.get("id") for w in warnings]}

    def phrase_alternatives(self, side: str, options: list[dict[str, Any]]) -> dict[str, Any]:
        return {"side": side, "n": len(options)}

    def map_fields(self, structure: dict[str, Any]) -> dict[str, Any]:
        return {"n_keys": len(structure)}


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    mod = _server_module()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mod.make_handler(FakeExtractor()))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _post(url: str, body: bytes) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _json(x: Any) -> bytes:
    return json.dumps(x).encode()


VALID = [
    ("/extract", {"request": "compare ana and bo", "files": {"a.txt": ["ana"], "b.txt": ["bo"]}},
     {"extraction": {"intent": "compare", "n_request_chars": 18, "files": ["a.txt", "b.txt"]}}),
    ("/extract", {"request": "hi", "files": ["a.txt"]},  # older clients: file names only
     {"extraction": {"intent": "compare", "n_request_chars": 2, "files": ["a.txt"]}}),
    ("/describe", {"facts": {"n_messages": 3, "format": "txt"}}, {"sentence": "2 facts"}),
    ("/review", {"warnings": [{"id": "same_file"}, {"id": "time_gap"}]},
     {"review": {"order": ["same_file", "time_gap"]}}),
    ("/phrase-alternatives", {"side": "known", "options": [{"id": "a"}]},
     {"phrasing": {"side": "known", "n": 1}}),
    ("/map", {"structure": {"fields": [], "n_records": 2}}, {"proposal": {"n_keys": 2}}),
]  # fmt: skip


@pytest.mark.parametrize(("path", "body", "expected"), VALID)
def test_valid_bodies_reach_the_extractor(
    base_url: str, path: str, body: Any, expected: dict[str, Any]
) -> None:
    status, out = _post(base_url + path, _json(body))
    assert status == 200
    assert out == {**expected, "model": "fake@0"}


INVALID = [
    ("/extract", b"not json"),
    ("/extract", _json(["a list, not an object"])),
    ("/review", _json(["a list, not an object"])),
    ("/extract", _json({"files": {}})),
    ("/extract", _json({"request": 5})),
    ("/extract", _json({"request": "x" * 2001})),
    ("/extract", _json({"request": "x", "files": {"a": "not a list"}})),
    ("/describe", _json({"facts": [1]})),
    ("/describe", _json({"facts": {"x": "y" * 5000}})),
    ("/describe", _json({})),
    ("/review", _json({"warnings": {"id": "x"}})),
    ("/review", _json({"warnings": ["x"]})),
    ("/review", _json({"warnings": [{"t": "y" * 9000}]})),
    ("/phrase-alternatives", _json({"side": "other", "options": []})),
    ("/phrase-alternatives", _json({"side": "known", "options": "x"})),
    ("/phrase-alternatives", _json({"side": "known", "options": [{"t": "y" * 3000}]})),
    ("/map", _json({"structure": []})),
    ("/map", _json({"structure": {"x": "y" * 25_000}})),
]


@pytest.mark.parametrize(("path", "body"), INVALID)
def test_malformed_bodies_get_400(base_url: str, path: str, body: bytes) -> None:
    status, out = _post(base_url + path, body)
    assert status == 400
    assert set(out) == {"error"}


def test_unknown_path_is_404(base_url: str) -> None:
    assert _post(base_url + "/run", _json({})) == (404, {"error": "not found"})
