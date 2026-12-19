"""Reject request bodies over a byte limit with 413 (outline 12.6).

A declared Content-Length over the limit is refused before the body is read.
Bodies without one (chunked) are counted as they stream and refused once over.
A route may have its own limit (RP02: one intake upload may be up to `max_artifact_bytes`):
`routes` pairs a method and a path pattern with that route's limit.
"""

from __future__ import annotations

import re

from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import error_response


class BodySizeLimitMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int,
        routes: tuple[tuple[str, re.Pattern[str], int], ...] = (),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.routes = routes

    def _limit(self, scope: Scope) -> int:
        for method, pattern, limit in self.routes:
            if scope["method"] == method and pattern.fullmatch(scope["path"]):
                return limit
        return self.max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = self._limit(scope)
        declared = dict(scope["headers"]).get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > max_bytes:
            response = error_response(413, "payload_too_large", "Request body is too large.")
            await response(scope, receive, send)
            return

        seen = 0

        async def counting_receive() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > max_bytes:
                    # HTTPException passes through FastAPI's body parsing unchanged.
                    raise HTTPException(status_code=413)
            return message

        await self.app(scope, counting_receive, send)
