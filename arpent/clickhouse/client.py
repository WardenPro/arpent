"""The ClickHouse side of the seam: where it is, how to ask it, when to give up.

`ARPENT_CLICKHOUSE_URL` selects it, the way `ARPENT_APP_DB_URL` selects
Postgres for the app database:

    ARPENT_CLICKHOUSE_URL=http://arpent_reader@clickhouse:8123/arpent
    ARPENT_CLICKHOUSE_PASSWORD=…        # or inside the URL, percent-encoded

Unset, nothing here opens a socket and every read stays on DuckDB. Set, the
queries that have a ClickHouse version (`read`) are asked there first, and
answered by DuckDB when ClickHouse does not answer: both hold the same data,
the map must not go blank because an optional engine is restarting.

Plain HTTP interface, through `httpx`: no driver to install, and the query
parameters (`{name:Type}`) are bound by the server, never spliced into SQL.

The URL and the password never reach a log, an exception or a `repr`: errors
carry ClickHouse's own code and message, or the class of the transport error.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, TypeVar
from urllib.parse import unquote, urlsplit

import httpx

log = logging.getLogger(__name__)

URL_ENV = "ARPENT_CLICKHOUSE_URL"
# The name of the variable, not a password.
PASSWORD_ENV = "ARPENT_CLICKHOUSE_PASSWORD"  # nosec B105

# How long a failed query keeps its readers on DuckDB before ClickHouse is
# asked again: long enough not to pay a connect timeout per request while it
# is down, short enough to come back by itself.
RETRY_S = 30.0
CONNECT_TIMEOUT_S = 2.0
# A map read answers in milliseconds; the server is told to stop at the same
# bound, so a query the client gave up on does not keep running there.
READ_TIMEOUT_S = 10.0
# The loader's statements: inserting a table, swapping it.
WRITE_TIMEOUT_S = 600.0
# One connection per request thread of the API (anyio's pool: 40).
MAX_CONNECTIONS = 40

# The column types JSON may have written without a decimal point.
_FLOAT_TYPES = frozenset({"Float32", "Float64", "Nullable(Float32)", "Nullable(Float64)"})

T = TypeVar("T")


class ClickHouseError(RuntimeError):
    """ClickHouse refused or failed a statement: its code, its first line."""

    def __init__(self, message: str, *, code: int | None = None) -> None:
        self.code = code
        super().__init__(message)


class Unreachable(ClickHouseError):
    """No answer at all: refused, timed out, not HTTP."""


class Misconfigured(Unreachable):
    """`ARPENT_CLICKHOUSE_URL` cannot be read as a place to connect to."""


@dataclass(frozen=True)
class Target:
    """Where ClickHouse is. Only the database shows in a `repr`."""

    endpoint: str = field(repr=False)
    database: str
    user: str = field(repr=False)
    password: str = field(repr=False)


def enabled() -> bool:
    """Whether a ClickHouse was named at all: unset or blank means DuckDB only."""
    return bool(os.getenv(URL_ENV, "").strip())


def target(raw: str | None = None) -> Target:
    """`http(s)://user[:password]@host[:port]/database`, as a `Target`."""
    text = (os.getenv(URL_ENV, "") if raw is None else raw).strip()
    shape = f"{URL_ENV} must look like http://user@host:8123/database"
    try:
        parts = urlsplit(text)
        port = parts.port
    except ValueError:
        # `from None`: the original message quotes the URL, password included.
        raise Misconfigured(shape) from None
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise Misconfigured(shape)
    if ":" in host:  # an IPv6 literal lost its brackets in `hostname`
        host = f"[{host}]"
    where = host if port is None else f"{host}:{port}"
    return Target(
        endpoint=f"{parts.scheme}://{where}/",
        database=unquote(parts.path.strip("/")) or "default",
        user=unquote(parts.username or "") or "default",
        password=os.getenv(PASSWORD_ENV) or unquote(parts.password or ""),
    )


def _text(value: object) -> str:
    """A bound parameter as ClickHouse reads it from the query string."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise TypeError(f"unsupported ClickHouse parameter: {type(value).__name__}")
    if isinstance(value, str):
        # Parameter values are read as tab-separated text: its three escapes.
        return value.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")
    # repr, not str: the shortest text that reads back as the same float.
    return repr(value)


def _first_line(body: bytes) -> str:
    lines = body.decode("utf-8", "replace").strip().splitlines()
    return lines[0][:300] if lines else ""


def _floats(column: list[Any]) -> list[Any]:
    """JSON writes 2000.0 as `2000`: back to the float DuckDB would return."""
    return [None if value is None else float(value) for value in column]


class Client:
    """One ClickHouse database over HTTP, safe to share between threads."""

    def __init__(self, where: Target, *, transport: httpx.BaseTransport | None = None) -> None:
        self.database = where.database
        self._endpoint = where.endpoint
        self._headers = {"X-ClickHouse-User": where.user, "X-ClickHouse-Key": where.password}
        # The transport itself rather than an `httpx.Client` on top of it: no
        # proxy is taken from the environment (the credentials go to ClickHouse
        # and nowhere else), and httpx does not log the address of every query.
        self._transport = transport or httpx.HTTPTransport(limits=httpx.Limits(
            max_connections=MAX_CONNECTIONS, max_keepalive_connections=MAX_CONNECTIONS))
        self.closed = False

    def close(self) -> None:
        self._transport.close()
        self.closed = True

    def _post(self, args: dict[str, str], body: bytes | Iterator[bytes],
              params: Mapping[str, object], timeout_s: float) -> bytes:
        query = {
            "database": self.database,
            # Buffered there until the query ends: a failure is then an HTTP
            # status, not a 200 whose body stops in the middle.
            "wait_end_of_query": "1",
            **args,
            **{f"param_{name}": _text(value) for name, value in params.items()},
        }
        request = httpx.Request(
            "POST", self._endpoint, params=query, headers=self._headers, content=body,
            extensions={"timeout": httpx.Timeout(timeout_s, connect=CONNECT_TIMEOUT_S).as_dict()})
        try:
            response = self._transport.handle_request(request)
            try:
                answer = response.read()
            finally:
                response.close()
        except httpx.HTTPError as error:
            # Its class only: the message of some transport errors names the URL.
            raise Unreachable(type(error).__name__) from None
        code = response.headers.get("X-ClickHouse-Exception-Code")
        if response.status_code != 200 or code is not None:
            raise ClickHouseError(
                _first_line(answer) or f"HTTP {response.status_code}",
                code=int(code) if code and code.isdigit() else None)
        return answer

    def query(self, sql: str, params: Mapping[str, object] | None = None) -> list[dict[str, Any]]:
        """Rows of a SELECT as dicts, in order, floats as floats and NULL as None."""
        answer = self._post({
            "default_format": "JSONColumnsWithMetadata",
            # A 64-bit integer as a JSON number: Python reads them whole.
            "output_format_json_quote_64bit_integers": "0",
            "max_execution_time": str(int(READ_TIMEOUT_S)),
        }, sql.encode(), params or {}, READ_TIMEOUT_S)
        try:
            payload = json.loads(answer)
            if payload["rows"] == 0:
                # ClickHouse then writes `"data": {}`, without the columns.
                return []
            names = [meta["name"] for meta in payload["meta"]]
            columns = [
                _floats(payload["data"][meta["name"]]) if meta["type"] in _FLOAT_TYPES
                else payload["data"][meta["name"]]
                for meta in payload["meta"]]
            return [dict(zip(names, row, strict=True)) for row in zip(*columns, strict=True)]
        except (ValueError, KeyError, TypeError):
            raise ClickHouseError("unreadable answer to a query") from None

    def command(self, sql: str, params: Mapping[str, object] | None = None) -> None:
        """A statement that returns nothing: DDL, a swap, a journal line."""
        self._post({}, sql.encode(), params or {}, WRITE_TIMEOUT_S)

    def insert(self, sql: str, data: Iterator[bytes]) -> None:
        """`INSERT INTO … FORMAT …`, its rows streamed as the request body."""
        self._post({"query": sql}, data, {}, WRITE_TIMEOUT_S)


_lock = threading.Lock()
# The client of this process, with the settings it was built from.
_shared: tuple[tuple[str, str | None], Client] | None = None
# Query name → time.monotonic() until which it is read from DuckDB. "" is
# every query: ClickHouse itself did not answer.
_down: dict[str, float] = {}


def connect() -> Client:
    """The shared client, rebuilt when the environment names another server."""
    global _shared
    key = (os.getenv(URL_ENV, ""), os.getenv(PASSWORD_ENV))
    with _lock:
        if _shared is None or _shared[0] != key:
            fresh = Client(target(key[0]))
            if _shared is not None:
                _shared[1].close()
            _shared = (key, fresh)
        return _shared[1]


def reset() -> None:
    """Forget the client and every failure — for a test, or a new configuration."""
    global _shared
    with _lock:
        if _shared is not None:
            _shared[1].close()
        _shared = None
        _down.clear()


def read(name: str, ported: Callable[[Client], T], fallback: Callable[[], T]) -> T:
    """`ported` on ClickHouse when it is selected and answering, else `fallback`.

    A failure sends `name` to DuckDB for `RETRY_S`, and every query when the
    server could not be reached at all; it is logged once per such window.
    """
    if not enabled():
        return fallback()
    now = time.monotonic()
    if now < _down.get("", 0.0) or now < _down.get(name, 0.0):
        return fallback()
    try:
        return ported(connect())
    except ClickHouseError as error:
        scope = "" if isinstance(error, Unreachable) else name
        _down[scope] = now + RETRY_S
        log.warning("clickhouse: %s failed (%s: %s), %s read from DuckDB for %d s",
                    name, type(error).__name__, error,
                    "every query is" if scope == "" else "it is", RETRY_S)
        return fallback()
