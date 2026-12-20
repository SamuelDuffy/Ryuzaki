"""A deterministic fake of a local OpenAI-compatible model runtime, for tests only.

It serves `POST /v1/chat/completions` on 127.0.0.1 (an ephemeral port) and answers each
request with the next step of a script. A step is a function of the request payload (so it can
cite what earlier tool results returned) that gives the assistant message: tool calls or text.
Every received payload is kept in memory for assertions. No real model runs anywhere.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

Payload = dict[str, Any]
Step = Callable[[Payload], Payload]


def calls(*items: tuple[str, dict[str, Any]]) -> Step:
    """A step proposing these tool calls."""
    return lambda _p: tool_calls(*items)


def tool_calls(*items: tuple[str, dict[str, Any]]) -> Payload:
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": f"c{i}",
                "type": "function",
                "function": {"name": name, "arguments": json.dumps(args)},
            }
            for i, (name, args) in enumerate(items)
        ],
    }


def say(text: str) -> Step:
    return lambda _p: {"role": "assistant", "content": text}


def tool_results(payload: Payload) -> list[dict[str, Any]]:
    """The tool results in a request, parsed, in order."""
    return [json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"]


class FakeModelServer:
    def __init__(self, script: list[Step]) -> None:
        self.script = list(script)
        self.requests: list[Payload] = []
        self._lock = threading.Lock()
        server = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                if self.path != "/v1/chat/completions":
                    self.send_error(404)
                    return
                n = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(n))
                with server._lock:
                    server.requests.append(payload)
                    step = server.script.pop(0) if server.script else say("")
                msg = step(payload)
                body = json.dumps(
                    {
                        "id": "fake",
                        "object": "chat.completion",
                        "model": payload.get("model"),
                        "choices": [
                            {
                                "index": 0,
                                "message": msg,
                                "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 10},
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:  # keep test output clean
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    @contextmanager
    def running(self) -> Iterator[FakeModelServer]:
        t = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        t.start()
        try:
            yield self
        finally:
            self._httpd.shutdown()
            self._httpd.server_close()
