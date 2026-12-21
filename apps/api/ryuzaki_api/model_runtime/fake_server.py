"""A deterministic fake of a local OpenAI-compatible runtime, for tests and e2e only.

It speaks enough of llama.cpp (`/health`, `/props`, `/v1/models`) or Ollama (`/api/version`,
`/api/show`) and `/v1/chat/completions` for the adapter's detection, pin check and chat. It runs
no model: each chat request pops the next scripted reply (`FakeReply`), or answers an empty
`stop` when the script is exhausted. CI never touches a real model.

    with FakeRuntime(kind="llama_cpp", served_name=..., model_path=...) as fake:
        client = LoopbackChatClient(fake.url, entry, models_dir)

    uv run python -m ryuzaki_api.model_runtime.fake_server --port 16xx --kind llama_cpp \
        --served-name NAME --model-path PATH      # for a live-API e2e
"""

from __future__ import annotations

import argparse
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import TracebackType
from typing import Any, Literal


@dataclass
class FakeReply:
    content: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    """OpenAI wire shape: {"id", "type": "function", "function": {"name", "arguments": str}}."""
    finish_reason: str = "stop"


@dataclass
class FakeRuntime:
    kind: Literal["llama_cpp", "ollama"]
    served_name: str
    model_path: str = ""
    """llama.cpp: the path `/props` reports as loaded."""
    weights_sha256: str = ""
    """Ollama: the blob digest `/api/show` reports."""
    version: str = "fake-1"
    healthy: bool = True
    answer_as: str | None = None
    """Report this model name in chat replies instead of the requested one."""
    script: list[FakeReply] = field(default_factory=list)
    respond: Callable[[dict[str, Any]], FakeReply] | None = None
    """When set, each chat request is answered by `respond(body)` instead of the script (a
    deterministic function of the request, e.g. a fixture glossary for translation tests)."""
    requests: list[dict[str, Any]] = field(default_factory=list)
    """Every chat request received: its JSON body and the X-Ryuzaki-* headers."""
    port: int = 0
    _server: ThreadingHTTPServer | None = None

    @property
    def url(self) -> str:
        assert self._server is not None
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def start(self) -> FakeRuntime:
        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), _handler(self))
        threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()
        return self

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def __enter__(self) -> FakeRuntime:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()

    # -- routes ---------------------------------------------------------------------------------

    def get(self, path: str) -> tuple[int, Any]:
        if self.kind == "ollama":
            if path == "/api/version":
                return 200, {"version": self.version}
            return 404, {"error": "not found"}
        routes: dict[str, tuple[int, Any]] = {
            "/health": (200, {"status": "ok"})
            if self.healthy
            else (503, {"error": {"message": "Loading model"}}),
            "/props": (200, {"build_info": self.version, "model_path": self.model_path}),
            "/v1/models": (200, {"object": "list", "data": [{"id": self.served_name}]}),
        }
        return routes.get(path, (404, {"error": "not found"}))

    def post(self, path: str, body: dict[str, Any], headers: dict[str, str]) -> tuple[int, Any]:
        if path == "/api/show" and self.kind == "ollama":
            if body.get("model") not in (self.served_name, f"{self.served_name}:latest"):
                return 404, {"error": "model not found"}
            blob = f"/fake/blobs/sha256-{self.weights_sha256}"
            return 200, {"modelfile": f"# fake\nFROM {blob}\nPARAMETER temperature 0\n"}
        if path != "/v1/chat/completions":
            return 404, {"error": "not found"}
        self.requests.append({"body": body, "headers": headers})
        if self.respond is not None:
            reply = self.respond(body)
        else:
            reply = self.script.pop(0) if self.script else FakeReply()
        message: dict[str, Any] = {"role": "assistant", "content": reply.content}
        if reply.tool_calls:
            message["tool_calls"] = reply.tool_calls
        return 200, {
            "id": f"fake-{len(self.requests)}",
            "object": "chat.completion",
            "model": self.answer_as or body.get("model"),
            "choices": [{"index": 0, "message": message, "finish_reason": reply.finish_reason}],
            "usage": {"prompt_tokens": 10 * len(body.get("messages", [])), "completion_tokens": 5},
        }


def _handler(fake: FakeRuntime) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: Any) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            self._send(*fake.get(self.path))

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                self._send(400, {"error": "bad json"})
                return
            hdrs = {k: v for k, v in self.headers.items() if k.lower().startswith("x-ryuzaki-")}
            self._send(*fake.post(self.path, body, hdrs))

        def log_message(self, *_args: Any) -> None:
            return  # silent: a test server never logs request content

    return Handler


def main() -> None:  # pragma: no cover - e2e harness entry point
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--kind", choices=["llama_cpp", "ollama"], default="llama_cpp")
    ap.add_argument("--served-name", required=True)
    ap.add_argument("--model-path", default="")
    ap.add_argument("--weights-sha256", default="")
    a = ap.parse_args()
    fake = FakeRuntime(
        kind=a.kind,
        served_name=a.served_name,
        model_path=a.model_path,
        weights_sha256=a.weights_sha256,
        port=a.port,
    ).start()
    print(f"fake runtime on {fake.url}", flush=True)
    threading.Event().wait()


if __name__ == "__main__":  # pragma: no cover
    main()
