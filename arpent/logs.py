"""Logging for the long-running processes (arpent-api, arpent-mcp, arpent-worker).

`ARPENT_LOG_FORMAT=json` (the container default) writes one JSON object per line,
for a log collector; anything else keeps the readable text lines. Always on
stderr: for arpent-mcp in stdio mode, stdout is the protocol itself.

Both formats pass every line through `scrub`: a URL keeps its host and its
path, and loses what must not reach a log (credentials, parameters, the token
of a one-time link).
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone

TEXT = "%(asctime)s %(levelname)s %(name)s: %(message)s"

# A URL as a log line shows it: `scheme://[user[:password]@]host[:port][/path]`,
# then `?query` or `#fragment`. Any scheme: http(s), and the redis://,
# clickhouse:// or postgresql:// of a client's connection string.
#   1. the scheme;
#   -  the credentials, to the last `@` before the first `/`, `?` or `#`
#      (a password holding one of those three is percent-encoded in a URL);
#   2. the host and the path;
#   3. `?` or `#`, with what follows it to the end of the URL.
# A URL ends at a space, `"`, `<` or `>`, which no URL holds unencoded. Not at
# `'`: httpx leaves the apostrophe of « rue de l'Église » as it is in a query.
_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]*://)(?:[^\s/?#]*@)?([^\s?#\"<>]*)(?:([?#])[^\s\"<>]*)?")

# The target of a request line, `"GET /path?query HTTP/1.1"`: uvicorn's access
# line for each request received, urllib3's DEBUG line for each one sent (web
# push). 1. the path; 2. the query.
_TARGET = re.compile(r"(?<=[A-Z] )(/[^\s?#]*)(\?\S*)?(?= HTTP/\d)")

# Paths that end with the token of a one-time link (an invitation, a password
# reset): the page the link opens and the API route that page reads, in a
# request line as in a whole URL. Whoever reads the token in a log before its
# owner has used it can use it first.
# tests/test_logs_urls.py fails when a `{token}` route is missing here.
TOKEN_PATHS = ("/invitation/", "/reinitialiser/", "/api/v1/auth/invite/", "/api/v1/auth/reset/")

HIDDEN = "..."


def _path(path: str) -> str:
    for prefix in TOKEN_PATHS:
        if path.startswith(prefix):
            return prefix + HIDDEN
    return path


def _address(url: re.Match[str]) -> str:
    host, slash, path = url[2].partition("/")
    return url[1] + host + _path(slash + path) + (url[3] + HIDDEN if url[3] else "")


def _target(target: re.Match[str]) -> str:
    return _path(target[1]) + ("?" + HIDDEN if target[2] else "")


def scrub(text: str) -> str:
    """`text` as it may be logged. A URL keeps its scheme, host and path (which
    call, to whom) and loses its credentials, query and fragment: an API key, a
    geocoded address, the coordinates of an ad, the words of a search. A
    request line loses its query. Both lose the token of a one-time link.

    Applied to whole lines, whoever wrote them: httpx logs each call with its
    full URL at INFO and quotes it in its errors, uvicorn logs each request
    with its parameters, and a library added later will do the same.
    """
    return _TARGET.sub(_target, _URL.sub(_address, text))


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__(TEXT)

    def format(self, record: logging.LogRecord) -> str:
        return scrub(super().format(record))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": scrub(record.getMessage()),
        }
        if record.exc_info:
            entry["exc"] = scrub(self.formatException(record.exc_info))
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
                         else TextFormatter())
    handler.addFilter(ClosedSessionNoise())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel((level or os.getenv("LOG_LEVEL") or "INFO").upper())
