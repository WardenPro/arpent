"""Refuse an oversized upload before it is parsed (THREAT_MODEL T11).

FastAPI reads a multipart body completely — spooling it to disk — before the
route sees it, so a size check in the route comes after the cost. This sits
in front: a declared `Content-Length` over the limit is answered 413 at once,
and a body without one (chunked) is counted as it arrives and cut off.
"""
from __future__ import annotations

import json
from typing import Any

from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Room for the multipart envelope around a file at the documents' maximum.
SLACK = 64 * 1024


class UploadLimit:
    def __init__(self, app: ASGIApp, path: str, max_bytes: int) -> None:
        self.app, self.path, self.max = app, path, max_bytes + SLACK

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] != self.path:
            await self.app(scope, receive, send)
            return
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > self.max:
            await _too_large(send)
            return
        seen = 0

        async def counted() -> Message:
            nonlocal seen
            msg = await receive()
            seen += len(msg.get("body", b""))
            if seen > self.max:
                # Raised inside the app's own body parsing: FastAPI answers it.
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return msg

        await self.app(scope, counted, send)


TOO_LARGE = "fichier trop gros (10 Mo au plus)"


async def _too_large(send: Send) -> None:
    body = json.dumps({"detail": TOO_LARGE}, ensure_ascii=False).encode()
    headers: list[Any] = [(b"content-type", b"application/json"),
                          (b"content-length", str(len(body)).encode()),
                          (b"connection", b"close")]
    await send({"type": "http.response.start", "status": 413, "headers": headers})
    await send({"type": "http.response.body", "body": body})
