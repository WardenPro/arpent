"""Logging for the long-running processes (arpent-api, arpent-mcp, arpent-worker).

`ARPENT_LOG_FORMAT=json` (the container default) writes one JSON object per line,
for a log collector; anything else keeps the readable text lines. Always on
stderr: for arpent-mcp in stdio mode, stdout is the protocol itself.

Both formats pass every line through `scrub`: a URL keeps its host and its
path, and loses what must not reach a log (credentials, parameters, the token
of a one-time link). A line out of all proportion is cut (`bounded`).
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
#   -  `://` after a scheme character. The scheme itself is never read: it is
#      written as it is, wherever it starts, and a pattern that walked it
#      (`[a-z][a-z0-9+.-]*://`) took a time in N² on `a.a.a.a…`;
#   1. empty when that scheme is http or https, absent for any other;
#   -  the credentials, to the last `@` before the first `/`, `?` or `#`;
#   2. the rest of the URL: host, path, query and fragment (`_address` looks
#      there for the credentials a `/` cut short).
# A URL ends at a space, `"`, `<` or `>`, which no URL holds unencoded. Not at
# `'`: httpx leaves the apostrophe of « rue de l'Église » as it is in a query.
#
# Linear in the length of the line, which a visitor chooses (the path of a
# request is logged). The search is for the literal `://`. The loop of the
# credentials stops at the first `/` or space, and the next URL starts after
# a `/`: no character is read for two URLs. The loop of the rest ends where
# the match does, and `_address` reads that rest a fixed number of times.
_URL = re.compile(r"""
    ://(?<=[A-Za-z0-9+.-]://)
    ((?<=(?<![A-Za-z0-9+.-])https://)|(?<=(?<![A-Za-z0-9+.-])http://))?
    (?:[^\s/?#]*@)?
    ([^\s"<>]*)
""", re.VERBOSE | re.IGNORECASE)

# `host[:port]`, then the path, the query, the fragment or the end: what a URL
# without credentials starts with. `user:pa`, the start of `user:pa/ss@host`,
# is not one: nothing but digits follows the `:` of a host.
_HOST = re.compile(r"(?:\[[^\]]*\]|[^:/?#]*)(?::\d*)?(?:[/?#]|\Z)")

# The target of a request line, `"GET /path?query HTTP/1.1"`: uvicorn's access
# line for each request received, urllib3's DEBUG line for each one sent (web
# push). 1. the path, without its first `/`; 2. the query. Linear too: the
# search is for the literal ` /`, and a target ends at the next space.
_TARGET = re.compile(r" /(?<=[A-Z] /)([^\s?#]*)(\?\S*)?(?= HTTP/\d)")

# Paths that end with the token of a one-time link (an invitation, a password
# reset): the page the link opens and the API route that page reads, in a
# request line as in a whole URL. Whoever reads the token in a log before its
# owner has used it can use it first.
# tests/test_logs_urls.py fails when a `{token}` route is missing here.
TOKEN_PATHS = ("/invitation/", "/reinitialiser/", "/api/v1/auth/invite/", "/api/v1/auth/reset/")

HIDDEN = "..."

# A line, or in JSON its message or its traceback, is whole up to 2 × EDGE
# characters; beyond, it keeps its start and its end (the status of a request,
# the error under a traceback). A request line of 60 000 characters, or an
# error that quotes a megabyte, then costs what 16 000 characters cost, and
# does not push the rest out of the capped log files. Docker cuts a line of
# more than 16 KiB into pieces anyway.
EDGE = 8_000


def _path(path: str) -> str:
    for prefix in TOKEN_PATHS:
        if path.startswith(prefix):
            return prefix + HIDDEN
    return path


def _address(url: re.Match[str]) -> str:
    rest = url[2]
    # A password with a `/`, a `?` or a `#` left as it is (one in base64 often
    # has a `/`) makes a URL no client reads, which is the very line an error
    # of configuration quotes: `redis://:pa/ss@host` reads as the host `:pa`.
    # The credentials then reach the last `@` of the URL. For http(s), where a
    # path may hold an `@` (`/photo@2x.jpg`), only when the URL does not start
    # with a host: `https://user:12/34@host`, a password of digits before its
    # `/`, is still read as a host and a port, and written whole.
    if url[1] is None or not _HOST.match(rest):
        rest = rest.rpartition("@")[2]
    # The first of `?` and `#`, with all that follows it.
    before, query, _ = rest.partition("?")
    kept, fragment, _ = before.partition("#")
    host, slash, path = kept.partition("/")
    mark = fragment or query
    return "://" + host + _path(slash + path) + (mark + HIDDEN if mark else "")


def _target(target: re.Match[str]) -> str:
    return " " + _path("/" + target[1]) + ("?" + HIDDEN if target[2] else "")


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


def bounded(text: str) -> str:
    """`scrub(text)`, at a cost its length does not set: of a line beyond
    2 × EDGE characters only the two ends are read, and written.

    Each end is scrubbed before the words at the cut are dropped. The cut word:
    a URL without the `@` that follows its password, or without the `?` that
    opens its query, is not seen as one. And the word before it: a request
    target is known by the ` HTTP/1.1` after it, which the cut may hold.
    """
    if len(text) <= 2 * EDGE:
        return scrub(text)
    head = scrub(text[:EDGE]).rsplit(None, 2)
    tail = scrub(text[-EDGE:]).split(None, 1)
    start = head[0] if len(head) == 3 else ""
    end = tail[1] if len(tail) == 2 else ""
    return f"{start} [... {len(text)} characters, cut ...] {end}"


class TextFormatter(logging.Formatter):
    def __init__(self) -> None:
        super().__init__(TEXT)

    def format(self, record: logging.LogRecord) -> str:
        return bounded(super().format(record))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": bounded(record.getMessage()),
        }
        if record.exc_info:
            entry["exc"] = bounded(self.formatException(record.exc_info))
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
