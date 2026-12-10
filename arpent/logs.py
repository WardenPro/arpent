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


def setup(level: str | None = None) -> None:
    """Replace the root handlers with one on stderr, in the chosen format."""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if os.getenv("ARPENT_LOG_FORMAT") == "json"
                         else logging.Formatter(TEXT))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel((level or os.getenv("LOG_LEVEL") or "INFO").upper())
