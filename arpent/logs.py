"""Logging for the long-running processes (arpent-api, arpent-mcp, arpent-worker).

`ARPENT_LOG_FORMAT=json` (the container default) writes one JSON object per line,
for a log collector; anything else keeps the readable text lines. Always on
stderr: for arpent-mcp in stdio mode, stdout is the protocol itself.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone

TEXT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False)


class ClosedSessionNoise(logging.Filter):
    """The MCP SDK logs a traceback at ERROR each time a client ends its
    session (DELETE /mcp) while the session's background SSE stream (GET /mcp)
    is still open: closing the session closes that stream's queue under the
    task that reads it (`ClosedResourceError`). The site's assistant ends a
    session after every chat turn, so the log filled with false errors.
    That one case goes down to DEBUG; any other error of that writer stays."""

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        if (record.name == "mcp.server.streamable_http"
                and record.msg == "Error in standalone SSE writer"
                and type(exc).__name__ == "ClosedResourceError"
                and type(exc).__module__.startswith("anyio")):
            record.levelno, record.levelname = logging.DEBUG, "DEBUG"
            record.exc_info = record.exc_text = None
            return logging.getLogger().isEnabledFor(logging.DEBUG)
        return True


def setup(level: str | None = None) -> None:
    """Replace the root handlers with one on stderr, in the chosen format."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if os.getenv("ARPENT_LOG_FORMAT") == "json"
                         else logging.Formatter(TEXT))
    handler.addFilter(ClosedSessionNoise())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel((level or os.getenv("LOG_LEVEL") or "INFO").upper())
