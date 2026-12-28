"""The ClickHouse seam without a ClickHouse: what is sent, what is read back,
what is never written down, and when a read goes back to DuckDB.

The requests are caught by `httpx.MockTransport`; `test_clickhouse_cells.py`
and `test_clickhouse_load.py` talk to a real server when one is given.
"""
from __future__ import annotations

import json
import logging
import traceback

import httpx
import pytest

from arpent import clickhouse
from arpent.clickhouse import client as ch

SECRET = "s3cr3t-p4ss"
URL = f"http://reader:{SECRET}@ch.internal:8123/arpent"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.delenv(ch.URL_ENV, raising=False)
    monkeypatch.delenv(ch.PASSWORD_ENV, raising=False)
    ch.reset()
    yield
    ch.reset()


def _answer(meta: list[tuple[str, str]], data: dict[str, list]) -> bytes:
    return json.dumps({"meta": [{"name": n, "type": t} for n, t in meta], "data": data,
                       "rows": len(next(iter(data.values()), []))}).encode()


def _client(handler) -> tuple[ch.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        request.read()
        seen.append(request)
        return handler(request)

    return ch.Client(ch.target(URL), transport=httpx.MockTransport(record)), seen


def _printed(error: BaseException) -> str:
    """The error as a log or a terminal would show it, chained exceptions included."""
    return "".join(traceback.format_exception(error))


def _ok(body: bytes = b"") -> httpx.Response:
    return httpx.Response(200, content=body)


# --- Where it is ------------------------------------------------------------------------------

def test_no_url_means_duckdb_only(monkeypatch):
    assert clickhouse.enabled() is False
    monkeypatch.setenv(ch.URL_ENV, "   ")
    assert clickhouse.enabled() is False
    monkeypatch.setenv(ch.URL_ENV, URL)
    assert clickhouse.enabled() is True


def test_the_url_names_the_server_the_user_and_the_database():
    assert ch.target(URL) == ch.Target(
        endpoint="http://ch.internal:8123/", database="arpent", user="reader", password=SECRET)
    assert ch.target(" https://ch.example/ ") == ch.Target(
        endpoint="https://ch.example/", database="default", user="default", password="")
    assert ch.target("http://a%40b:p%2Fw%3A@[::1]:9/my%20db/") == ch.Target(
        endpoint="http://[::1]:9/", database="my db", user="a@b", password="p/w:")


def test_the_url_is_read_from_the_environment(monkeypatch):
    monkeypatch.setenv(ch.URL_ENV, URL)
    assert ch.target().endpoint == "http://ch.internal:8123/"


def test_a_password_of_its_own_wins_over_the_url(monkeypatch):
    monkeypatch.setenv(ch.PASSWORD_ENV, "from-the-env")
    assert ch.target(URL).password == "from-the-env"
    assert ch.target("http://reader@ch:8123/arpent").password == "from-the-env"
    monkeypatch.setenv(ch.PASSWORD_ENV, "")
    assert ch.target(URL).password == SECRET


@pytest.mark.parametrize("raw", [
    "", "clickhouse", f"tcp://reader:{SECRET}@ch:9000/arpent", f"http://reader:{SECRET}@/arpent",
    f"http://reader:{SECRET}@ch:port/arpent", f"http://reader:{SECRET}@[::1/arpent",
])
def test_an_unreadable_url_is_refused_without_being_quoted(raw):
    with pytest.raises(ch.Misconfigured) as caught:
        ch.target(raw)
    assert str(caught.value) == "ARPENT_CLICKHOUSE_URL must look like http://user@host:8123/database"
    # Neither the message nor the traceback carries what was typed.
    assert SECRET not in _printed(caught.value) and "another exception" not in _printed(caught.value)


def test_a_target_does_not_print_where_it_is_or_its_password():
    shown = repr(ch.target(URL))
    assert shown == "Target(database='arpent')"


# --- What is sent -----------------------------------------------------------------------------

def test_a_query_is_posted_with_its_parameters_bound_by_the_server():
    client, seen = _client(lambda r: _ok(_answer([("n", "Int64")], {"n": [1]})))
    client.query("SELECT {a:Int64} AS n", {"a": 7, "low": -1.5, "name": "x"})
    request, = seen
    assert request.method == "POST" and request.url.path == "/"
    assert request.url.host == "ch.internal" and request.url.port == 8123
    assert dict(request.url.params) == {
        "database": "arpent",
        "wait_end_of_query": "1",
        "default_format": "JSONColumnsWithMetadata",
        "output_format_json_quote_64bit_integers": "0",
        "max_execution_time": "10",
        "param_a": "7", "param_low": "-1.5", "param_name": "x",
    }
    assert request.content == b"SELECT {a:Int64} AS n"
    assert request.headers["X-ClickHouse-User"] == "reader"
    assert request.headers["X-ClickHouse-Key"] == SECRET
    # The credentials travel in those two headers only.
    assert "authorization" not in request.headers
    assert SECRET not in str(request.url) and "reader" not in str(request.url)
    assert request.extensions["timeout"] == {"connect": 2.0, "read": 10.0, "write": 10.0, "pool": 10.0}


def test_a_query_without_parameters_binds_none():
    client, seen = _client(lambda r: _ok(_answer([("n", "Int64")], {"n": [1]})))
    assert client.query("SELECT 1 AS n") == [{"n": 1}]
    assert not [name for name in seen[0].url.params if name.startswith("param_")]


def test_no_row_is_an_empty_list():
    """What ClickHouse 25.8 really answers then: the columns are named in
    `meta` and absent from `data`."""
    body = b'{"meta": [{"name": "cell", "type": "String"}, {"name": "lat", "type": "Float64"}],' \
           b' "data": {}, "rows": 0, "statistics": {"elapsed": 0.001, "rows_read": 0}}'
    client, _ = _client(lambda r: _ok(body))
    assert client.query("SELECT … WHERE 0") == []


def test_a_command_waits_as_long_as_a_load_takes_and_asks_for_no_format():
    client, seen = _client(lambda r: _ok())
    assert client.command("DROP TABLE t", {"name": "a"}) is None
    request, = seen
    assert dict(request.url.params) == {"database": "arpent", "wait_end_of_query": "1",
                                        "param_name": "a"}
    assert request.content == b"DROP TABLE t"
    assert request.extensions["timeout"] == {"connect": 2.0, "read": 600.0, "write": 600.0,
                                             "pool": 600.0}
    client.command("DROP TABLE u")
    assert dict(seen[1].url.params) == {"database": "arpent", "wait_end_of_query": "1"}


def test_an_insert_names_its_statement_in_the_url_and_streams_its_rows():
    client, seen = _client(lambda r: _ok())
    client.insert("INSERT INTO t FORMAT Parquet", iter([b"PAR1", b"...", b"PAR1"]))
    request, = seen
    assert dict(request.url.params) == {"database": "arpent", "wait_end_of_query": "1",
                                        "query": "INSERT INTO t FORMAT Parquet"}
    assert request.content == b"PAR1...PAR1"
    assert request.extensions["timeout"]["read"] == 600.0
    assert request.extensions["timeout"]["connect"] == 2.0


@pytest.mark.parametrize("value, text", [
    (7, "7"), (-3, "-3"), (2**64 - 1, "18446744073709551615"),
    (0.1, "0.1"), (6.180000000000001, "6.180000000000001"), (1e-7, "1e-07"), (48.0, "48.0"),
    (float("inf"), "inf"), (float("-inf"), "-inf"), (float("nan"), "nan"),
    ("Megève", "Megève"), ("a\\b", "a\\\\b"), ("a\tb", "a\\tb"), ("a\nb", "a\\nb"),
    ("\\t", "\\\\t"), ("it's", "it's"),
])
def test_a_parameter_is_written_the_way_clickhouse_reads_it(value, text):
    assert ch._text(value) == text


@pytest.mark.parametrize("value", [True, False, None, b"x", [1], (1.0,)])
def test_a_parameter_of_another_kind_is_refused(value):
    with pytest.raises(TypeError, match=f"unsupported ClickHouse parameter: {type(value).__name__}$"):
        ch._text(value)


def test_the_client_bounds_its_connections_and_closes_them():
    client = ch.Client(ch.target(URL))
    pool = client._transport._pool
    assert pool._max_connections == 40 and pool._max_keepalive_connections == 40
    assert client.database == "arpent" and client.closed is False
    closed = []
    client._transport.close = lambda: closed.append(True)
    client.close()
    assert closed == [True] and client.closed is True


def test_no_proxy_of_the_environment_stands_between_the_client_and_clickhouse(monkeypatch):
    """A proxy would be handed the password: the request goes straight to the
    address, whatever HTTP_PROXY says."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 — http.server's name
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = _answer([("n", "Int64")], {"n": [1]})
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            monkeypatch.setenv(name, "http://127.0.0.1:1")
        for name in ("NO_PROXY", "no_proxy"):
            monkeypatch.delenv(name, raising=False)
        client = ch.Client(ch.target(f"http://u:p@127.0.0.1:{server.server_port}/db"))
        assert client.query("SELECT 1 AS n") == [{"n": 1}]
        client.close()
    finally:
        server.shutdown()
        server.server_close()


# --- What is read back ------------------------------------------------------------------------

def test_rows_come_back_as_duckdb_would_return_them():
    body = _answer(
        [("cell", "String"), ("n", "Int64"), ("lat", "Float64"),
         ("median", "Nullable(Float64)"), ("small", "Float32"), ("maybe", "Nullable(Float32)"),
         ("big", "UInt64"), ("year", "Nullable(Int32)"), ("commune", "Nullable(String)")],
        {"cell": ["613047304015839231", "2"], "n": [12, 3], "lat": [48, 48.5],
         "median": [2000, None], "small": [1, 2], "maybe": [None, 3],
         "big": [18446744073709551615, 0], "year": [2024, None], "commune": ["Nancy", None]})
    client, _ = _client(lambda r: _ok(body))
    rows = client.query("SELECT …")
    assert rows == [
        {"cell": "613047304015839231", "n": 12, "lat": 48.0, "median": 2000.0, "small": 1.0,
         "maybe": None, "big": 18446744073709551615, "year": 2024, "commune": "Nancy"},
        {"cell": "2", "n": 3, "lat": 48.5, "median": None, "small": 2.0, "maybe": 3.0,
         "big": 0, "year": None, "commune": None},
    ]
    assert list(rows[0]) == ["cell", "n", "lat", "median", "small", "maybe", "big", "year",
                             "commune"]
    # JSON wrote 48 and 2000: floats again, integers still integers.
    assert [type(rows[0][k]) for k in ("lat", "median", "small", "n", "big", "year")] == [
        float, float, float, int, int, int]
    assert type(rows[1]["maybe"]) is float


def test_only_float_columns_are_converted():
    body = _answer([("ring", "Array(Float64)"), ("label", "LowCardinality(String)")],
                   {"ring": [[1, 2]], "label": ["Float64"]})
    client, _ = _client(lambda r: _ok(body))
    assert client.query("SELECT …") == [{"ring": [1, 2], "label": "Float64"}]


@pytest.mark.parametrize("body", [
    b"", b"<html>", b"[]", b'{"meta": [{"name": "n", "type": "Int64"}], "data": {"n": [1]}}',
    b'{"meta": [{"name": "n", "type": "Int64"}], "data": {}, "rows": 1}',
    b'{"meta": [{"name": "n"}], "data": {"n": [1]}, "rows": 1}', b'{"data": {"n": [1]}, "rows": 1}',
    b'{"meta": [{"name": "x", "type": "Float64"}], "data": {"x": ["abc"]}, "rows": 1}',
    b'{"meta": [{"name": "a", "type": "Int64"}, {"name": "b", "type": "Int64"}],'
    b' "data": {"a": [1, 2], "b": [1]}, "rows": 2}',
])
def test_an_answer_that_is_not_the_expected_json_is_an_error(body):
    client, _ = _client(lambda r: _ok(body))
    with pytest.raises(ch.ClickHouseError) as caught:
        client.query("SELECT 1")
    assert str(caught.value) == "unreadable answer to a query"
    assert caught.value.code is None and not isinstance(caught.value, ch.Unreachable)
    assert "another exception" not in _printed(caught.value)


# --- What goes wrong --------------------------------------------------------------------------

def test_a_refused_statement_carries_clickhouse_s_code_and_first_line():
    long = "x" * 400
    client, _ = _client(lambda r: httpx.Response(
        404, headers={"X-ClickHouse-Exception-Code": "60"},
        content=f"\nCode: 60. DB::Exception: Unknown table {long}\nstack line\n".encode()))
    for call in (lambda: client.query("SELECT 1"), lambda: client.command("DROP TABLE t"),
                 lambda: client.insert("INSERT …", iter([b""]))):
        with pytest.raises(ch.ClickHouseError) as caught:
            call()
        assert caught.value.code == 60
        assert str(caught.value) == f"Code: 60. DB::Exception: Unknown table {long}"[:300]
        assert len(str(caught.value)) == 300
        assert not isinstance(caught.value, ch.Unreachable)


def test_a_failure_announced_in_a_200_is_still_a_failure():
    client, _ = _client(lambda r: httpx.Response(
        200, headers={"X-ClickHouse-Exception-Code": "241"}, content=b"Code: 241. Memory limit"))
    with pytest.raises(ch.ClickHouseError) as caught:
        client.query("SELECT 1")
    assert caught.value.code == 241 and str(caught.value) == "Code: 241. Memory limit"


@pytest.mark.parametrize("headers, body, message, code", [
    ({}, b"", "HTTP 503", None),
    ({}, b"  \n ", "HTTP 503", None),
    ({"X-ClickHouse-Exception-Code": "abc"}, b"odd", "odd", None),
    ({"X-ClickHouse-Exception-Code": ""}, b"empty code", "empty code", None),
    ({}, b"caf\xc3\xa9 \xff", "café \ufffd", None),
])
def test_an_error_without_a_usable_code_or_text_still_says_something(headers, body, message, code):
    client, _ = _client(lambda r: httpx.Response(503, headers=headers, content=body))
    with pytest.raises(ch.ClickHouseError) as caught:
        client.command("SELECT 1")
    assert (str(caught.value), caught.value.code) == (message, code)


@pytest.mark.parametrize("error", [
    httpx.ConnectError(f"cannot reach {URL}"), httpx.ReadTimeout("slow"),
    httpx.RemoteProtocolError("not http"),
])
def test_no_answer_at_all_is_unreachable_and_names_only_the_kind_of_failure(error):
    def boom(request):
        raise error

    client, _ = _client(boom)
    with pytest.raises(ch.Unreachable) as caught:
        client.query("SELECT 1")
    assert str(caught.value) == type(error).__name__
    assert caught.value.code is None
    # The transport's own message (it can name the address) is not shown with it.
    assert "ch.internal" not in _printed(caught.value) and SECRET not in _printed(caught.value)


def test_a_bug_in_the_transport_is_not_dressed_up_as_clickhouse_being_down():
    def boom(request):
        raise ZeroDivisionError

    client, _ = _client(boom)
    with pytest.raises(ZeroDivisionError):
        client.query("SELECT 1")


def test_misconfigured_is_a_kind_of_unreachable():
    assert issubclass(ch.Misconfigured, ch.Unreachable)
    assert issubclass(ch.Unreachable, ch.ClickHouseError)
    assert ch.ClickHouseError("x").code is None


# --- The shared client ------------------------------------------------------------------------

def test_one_client_per_process_until_the_environment_names_another_server(monkeypatch):
    monkeypatch.setenv(ch.URL_ENV, URL)
    first = clickhouse.connect()
    assert clickhouse.connect() is first and not first.closed
    assert first._endpoint == "http://ch.internal:8123/"

    monkeypatch.setenv(ch.PASSWORD_ENV, "rotated")
    second = clickhouse.connect()
    assert second is not first and first.closed
    assert second._headers["X-ClickHouse-Key"] == "rotated"

    monkeypatch.setenv(ch.URL_ENV, "http://other:8123/db2")
    third = clickhouse.connect()
    assert third.database == "db2" and second.closed

    # A URL that cannot be read replaces nothing: the client in place stays open.
    monkeypatch.setenv(ch.URL_ENV, "nonsense")
    with pytest.raises(ch.Misconfigured):
        clickhouse.connect()
    assert not third.closed
    monkeypatch.setenv(ch.URL_ENV, "http://other:8123/db2")
    assert clickhouse.connect() is third

    clickhouse.reset()
    assert third.closed
    assert clickhouse.connect() is not third
    clickhouse.reset()
    clickhouse.reset()  # nothing to close: not an error


# --- read(): ClickHouse first, DuckDB when it fails ------------------------------------------

class _Clock:
    def __init__(self, monkeypatch, start: float = 1000.0) -> None:
        self.now = start
        monkeypatch.setattr(ch.time, "monotonic", lambda: self.now)


def _never(*args):
    raise AssertionError("must not be called")


def test_without_a_url_a_read_is_duckdb_s_and_builds_no_client(monkeypatch):
    monkeypatch.setattr(ch, "connect", _never)
    assert clickhouse.read("q", _never, lambda: "duck") == "duck"


def test_with_a_url_a_read_is_clickhouse_s(monkeypatch):
    monkeypatch.setenv(ch.URL_ENV, URL)
    got = clickhouse.read("q", lambda client: ("clickhouse", client), _never)
    assert got == ("clickhouse", clickhouse.connect())


def test_a_failed_query_is_read_from_duckdb_for_a_while_and_the_others_go_on(monkeypatch, caplog):
    monkeypatch.setenv(ch.URL_ENV, URL)
    clock = _Clock(monkeypatch)
    calls = []

    def refused(client):
        calls.append("refused")
        raise ch.ClickHouseError("Code: 60. Unknown table dvf_h3", code=60)

    with caplog.at_level(logging.WARNING, logger="arpent.clickhouse.client"):
        assert clickhouse.read("cells", refused, lambda: "duck") == "duck"
    record, = caplog.records
    assert record.levelno == logging.WARNING
    assert record.getMessage() == ("clickhouse: cells failed (ClickHouseError: Code: 60. Unknown "
                                   "table dvf_h3), it is read from DuckDB for 30 s")

    # Not asked again inside the window, and not logged again either.
    caplog.clear()
    clock.now += 29.999
    assert clickhouse.read("cells", refused, lambda: "duck") == "duck"
    assert calls == ["refused"] and not caplog.records
    # Another query is not held back by this one's failure.
    assert clickhouse.read("other", lambda client: "clickhouse", _never) == "clickhouse"

    # At the end of the window it is asked again, and answers.
    clock.now = 1030.0
    assert clickhouse.read("cells", lambda client: "clickhouse", _never) == "clickhouse"


def test_an_unreachable_server_sends_every_query_to_duckdb(monkeypatch, caplog):
    monkeypatch.setenv(ch.URL_ENV, URL)
    clock = _Clock(monkeypatch)

    def down(client):
        raise ch.Unreachable("ConnectError")

    with caplog.at_level(logging.WARNING, logger="arpent.clickhouse.client"):
        assert clickhouse.read("cells", down, lambda: "duck") == "duck"
    assert caplog.records[0].getMessage() == ("clickhouse: cells failed (Unreachable: ConnectError), "
                                              "every query is read from DuckDB for 30 s")
    assert clickhouse.read("other", _never, lambda: "duck") == "duck"
    assert clickhouse.read("cells", _never, lambda: "duck") == "duck"
    clock.now += 30.0
    assert clickhouse.read("other", lambda client: "clickhouse", _never) == "clickhouse"


def test_a_url_that_cannot_be_read_falls_back_without_being_logged(monkeypatch, caplog):
    monkeypatch.setenv(ch.URL_ENV, f"tcp://reader:{SECRET}@ch.internal:9000/arpent")
    _Clock(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        assert clickhouse.read("cells", _never, lambda: "duck") == "duck"
        # Every query waits out the window: the URL will not fix itself.
        assert clickhouse.read("other", _never, lambda: "duck") == "duck"
    assert len(caplog.records) == 1
    assert "Misconfigured: ARPENT_CLICKHOUSE_URL must look like" in caplog.text
    assert SECRET not in caplog.text and "ch.internal" not in caplog.text


def test_nothing_of_a_real_failure_names_the_server_or_the_password(monkeypatch, caplog):
    monkeypatch.setenv(ch.URL_ENV, f"http://reader:{SECRET}@127.0.0.1:1/arpent")
    with caplog.at_level(logging.INFO):
        got = clickhouse.read("cells", lambda client: client.query("SELECT 1"), lambda: "duck")
    assert got == "duck"
    assert "Unreachable: ConnectError" in caplog.text
    for hidden in (SECRET, "reader", "127.0.0.1"):
        assert hidden not in caplog.text


def test_a_query_that_succeeds_logs_nothing(caplog):
    """httpx's own client would log the address and the parameters of every
    request at INFO: one line per map tile."""
    client, _ = _client(lambda r: _ok(_answer([("n", "Int64")], {"n": [1]})))
    with caplog.at_level(logging.INFO):
        client.query("SELECT 1 AS n")
    assert caplog.records == []


def test_a_bug_in_a_ported_query_is_not_hidden_behind_duckdb(monkeypatch):
    monkeypatch.setenv(ch.URL_ENV, URL)

    def bug(client):
        raise KeyError("oops")

    with pytest.raises(KeyError):
        clickhouse.read("cells", bug, _never)
    # And it did not take the query off ClickHouse.
    assert clickhouse.read("cells", lambda client: "clickhouse", _never) == "clickhouse"


def test_reset_forgets_the_failures(monkeypatch):
    monkeypatch.setenv(ch.URL_ENV, URL)
    _Clock(monkeypatch)

    def down(client):
        raise ch.Unreachable("ConnectError")

    assert clickhouse.read("cells", down, lambda: "duck") == "duck"
    clickhouse.reset()
    assert clickhouse.read("cells", lambda client: "clickhouse", _never) == "clickhouse"


def test_both_variables_are_in_the_file_people_copy():
    """tests/test_config_files.py only sees a name written next to `getenv`."""
    from pathlib import Path

    example = (Path(__file__).resolve().parent.parent / ".env.example").read_text(encoding="utf-8")
    assert f"\n# {ch.URL_ENV}=" in example and f"\n# {ch.PASSWORD_ENV}=\n" in example
