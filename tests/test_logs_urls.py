"""What a URL may leave in the logs: the host, the path and the status of a
call, never its credentials, its parameters or a one-time link's token.

Every case goes through `logs.setup()`, in both formats, and reads what the
handler wrote on stderr: the httpx line, an exception's text and uvicorn's
access line are the real ones, not copies of their format.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
from urllib.parse import urlsplit

import httpx
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from arpent import dossier, geo, logs
from arpent.api import main
from arpent.api.routers import admin

PASSWORD = "FAKE-PASSWORD"
KEY = "FAKE-KEY-123"
ADDRESS = "12 rue des Lilas 75020 Paris"
# Word by word: the address must not come back under another encoding of its spaces.
ADDRESS_WORDS = ("Lilas", "75020")
SECRET_URL = f"https://robot:{PASSWORD}@api.example.test/v1/thing"

_REAL_ASYNC_CLIENT = httpx.AsyncClient


@pytest.fixture(params=["text", "json"])
def fmt(request, monkeypatch) -> str:
    """Both formats of `logs.setup()`, at the default level."""
    if request.param == "json":
        monkeypatch.setenv("ARPENT_LOG_FORMAT", "json")
    else:
        monkeypatch.delenv("ARPENT_LOG_FORMAT", raising=False)
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    return request.param


def written(capsys, fmt: str) -> str:
    """What the handler wrote, as `logger: message` and the traceback under it
    in both formats."""
    err = capsys.readouterr().err
    if fmt == "text":
        return err
    entries = [json.loads(line) for line in err.splitlines() if line.strip()]
    return "\n".join(f"{e['logger']}: {e['msg']}\n{e.get('exc', '')}" for e in entries)


def answering(status: int = 200, body: object = ()):
    return httpx.MockTransport(lambda request: httpx.Response(status, json=body))


# ---------- outgoing calls: the httpx line ----------

def test_a_secret_in_a_url_is_not_logged_and_the_call_still_is(fmt, capsys):
    logs.setup()
    with httpx.Client(transport=answering()) as c:
        c.get(SECRET_URL, params={"api_key": KEY})
    out = written(capsys, fmt)
    assert PASSWORD not in out and KEY not in out and "robot" not in out
    assert 'httpx: HTTP Request: GET https://api.example.test/v1/thing?... "HTTP/1.1 200 OK"' in out


async def test_a_geocoded_address_is_not_logged_and_the_call_still_is(fmt, capsys, monkeypatch):
    async def no_wait(*_a, **_kw):
        return None

    monkeypatch.setattr(geo, "_throttle", no_wait)
    monkeypatch.setattr(geo.httpx, "AsyncClient", lambda **kw: _REAL_ASYNC_CLIENT(
        transport=answering(body=[{"lat": "48.87", "lon": "2.40"}]), **kw))
    logs.setup()
    assert (await geo.geocode(ADDRESS)).lat == 48.87
    out = written(capsys, fmt)
    assert not [w for w in ADDRESS_WORDS if w in out]
    assert ('httpx: HTTP Request: GET https://nominatim.openstreetmap.org/search?... '
            '"HTTP/1.1 200 OK"') in out


# ---------- an exception that quotes its URL ----------

async def _refused() -> None:
    async with httpx.AsyncClient(transport=answering(503)) as c:
        r = await c.get(SECRET_URL, params={"latlon": "2.3991,48.8712", "api_key": KEY})
        r.raise_for_status()


async def test_a_failed_call_logged_with_its_error_keeps_the_secret_out(fmt, capsys):
    logs.setup()
    # dossier._guard logs the exception's text: httpx writes the whole URL in it.
    assert (await dossier._guard("georisques", _refused()))[1] is None
    out = written(capsys, fmt)
    assert PASSWORD not in out and KEY not in out and "48.8712" not in out
    assert ("arpent.dossier: dossier: georisques unavailable (HTTPStatusError: Server error "
            "'503 Service Unavailable' for url 'https://api.example.test/v1/thing?...") in out


async def test_a_traceback_keeps_the_secret_out(fmt, capsys):
    logs.setup()
    try:
        await _refused()
    except httpx.HTTPStatusError:
        logging.getLogger("arpent.test").exception("échec")
    out = written(capsys, fmt)
    assert PASSWORD not in out and KEY not in out and "48.8712" not in out
    assert "arpent.test: échec\n" in out
    assert "httpx.HTTPStatusError: Server error '503 Service Unavailable' for url " \
           "'https://api.example.test/v1/thing?..." in out


# ---------- incoming requests: uvicorn's access line ----------

def _visited(*targets: str) -> None:
    """GET each target on a real uvicorn: its access line is the one read (the
    client's own httpx line is logged too, and held to the same rule)."""
    async def ok(_request):
        return PlainTextResponse("ok")

    app = Starlette(routes=[Route("/{path:path}", ok)])
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_config=None))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        end = time.monotonic() + 5
        while not server.started and time.monotonic() < end:
            time.sleep(0.02)
        port = server.servers[0].sockets[0].getsockname()[1]
        with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10) as c:
            for target in targets:
                assert c.get(target).status_code == 200
    finally:
        server.should_exit = True
        thread.join(15)


def test_the_access_line_keeps_the_path_and_drops_the_parameters(fmt, capsys):
    logs.setup()
    _visited("/api/v1/listings?q=12+rue+des+Lilas&zipcode=75020", "/healthz")
    out = written(capsys, fmt)
    assert not [w for w in ADDRESS_WORDS if w in out]
    assert '- "GET /api/v1/listings?... HTTP/1.1" 200' in out
    assert '- "GET /healthz HTTP/1.1" 200' in out


def test_the_access_line_hides_the_token_of_a_link(fmt, capsys):
    logs.setup()
    _visited("/api/v1/auth/reset/FAKE-RESET-TOKEN", "/reinitialiser/FAKE-RESET-TOKEN",
             "/api/v1/auth/invite/FAKE-INVITE-TOKEN", "/invitation/FAKE-INVITE-TOKEN")
    out = written(capsys, fmt)
    assert "FAKE-RESET-TOKEN" not in out and "FAKE-INVITE-TOKEN" not in out
    for path in ("/api/v1/auth/reset/...", "/reinitialiser/...",
                 "/api/v1/auth/invite/...", "/invitation/..."):
        assert f'- "GET {path} HTTP/1.1" 200' in out


def test_every_route_and_link_that_carries_a_token_is_hidden():
    """A new `{token}` route, or a link moved to another page, must come with
    its entry in `logs.TOKEN_PATHS`."""
    token = "FAKE-LINK-TOKEN"
    paths = [p.replace("{token}", token) for p in main.create_app().openapi()["paths"]
             if "{token}" in p]
    assert len(paths) >= 2  # the invitation and the reset, at least
    paths += [urlsplit(admin.invite_url(token)).path, urlsplit(admin.reset_url(token)).path]
    for path in paths:
        assert token not in logs.scrub(f'1.2.3.4:5 - "GET {path} HTTP/1.1" 200'), path
        assert token not in logs.scrub(f"https://arpent.test{path}"), path


# ---------- scrub, case by case ----------

@pytest.mark.parametrize("text, expected", [
    # Nothing to hide: the line is written as it is.
    ("arpent-mcp starting — 12 outils", "arpent-mcp starting — 12 outils"),
    ("Uvicorn running on http://0.0.0.0:8003 (Press CTRL+C to quit)",
     "Uvicorn running on http://0.0.0.0:8003 (Press CTRL+C to quit)"),
    ("see https://example.test/a/b.html.", "see https://example.test/a/b.html."),
    ("sqlite:////data/app.db", "sqlite:////data/app.db"),
    # Credentials, whatever the scheme: the clients other than httpx too.
    ("redis://default:s3cret@redis:6379/0 down", "redis://redis:6379/0 down"),
    ("redis://:s3cret@redis:6379/0", "redis://redis:6379/0"),
    ("clickhouse+native://app:s3cret@ch:9440/arpent?secure=1", "clickhouse+native://ch:9440/arpent?..."),
    ("postgresql+psycopg://u:p%40ss@db/arpent", "postgresql+psycopg://db/arpent"),
    ("http://token@host", "http://host"),
    ("http://u:p@ss@[::1]:8080/x", "http://[::1]:8080/x"),
    # A password with a `/`, a `?` or a `#` left as it is, as base64 gives them:
    # no client reads that URL, and its error quotes it.
    ("redis://:pa/ss@redis:6379/0", "redis://redis:6379/0"),
    ("Error connecting to redis://default:pa/ss+w==@redis:6379/0.", "Error connecting to redis://redis:6379/0."),
    ("redis://:pa?ss@redis/0", "redis://redis/0"),
    ("redis://:pa#ss@redis/0", "redis://redis/0"),
    ("redis://u:p@ss/w@redis/0", "redis://redis/0"),
    ("postgresql://u:12/34@db/arpent", "postgresql://db/arpent"),
    ("xhttps://tok/en@host/p", "xhttps://host/p"),
    ("https://user:pa/ss@proxy.test:8080/x", "https://proxy.test:8080/x"),
    ("https://:pa/ss@proxy.test", "https://proxy.test"),
    ("http://user:pa?ss@proxy.test/x", "http://proxy.test/x"),
    # In an http(s) URL that starts with a host, an @ further on is not a password.
    ("https://cdn.test/photo@2x.jpg", "https://cdn.test/photo@2x.jpg"),
    ("https://cdn.test/chemin/@nom", "https://cdn.test/chemin/@nom"),
    ("http://cdn.test:8443/chemin/@nom", "http://cdn.test:8443/chemin/@nom"),
    ("http://[::1]:8080/a@b", "http://[::1]:8080/a@b"),
    ("HTTPS://cdn.test:/photo@2x.jpg?x=1", "HTTPS://cdn.test:/photo@2x.jpg?..."),
    ("https://a.test?mail=bob@example.com", "https://a.test?..."),
    ("https://a.test#bob@example.com", "https://a.test#..."),
    ("see (http://127.0.0.1:8003) or bob@example.com", "see (http://127.0.0.1:8003) or bob@example.com"),
    # Known limit: a password of digits before its `/` reads as a port.
    ("https://user:12/34@proxy.test", "https://user:12/34@proxy.test"),
    # Parameters and fragment, to the end of the URL.
    ("GET https://a.test/p?k=v&l=w next", "GET https://a.test/p?... next"),
    ("https://a.test/p#access_token=abc next", "https://a.test/p#... next"),
    ("https://a.test/p?k=v#frag", "https://a.test/p?..."),
    ("https://a.test/p#frag?k=v", "https://a.test/p#..."),
    ("https://a.test?k=v", "https://a.test?..."),
    ("for url 'https://a.test/p?q=l'eglise'", "for url 'https://a.test/p?..."),
    # A URL inside JSON ends at its quote: the line stays JSON.
    ('{"url":"https://a.test/p?k=v","n":1}', '{"url":"https://a.test/p?...","n":1}'),
    ("<https://a.test/p?k=v>", "<https://a.test/p?...>"),
    # Each URL of the line.
    ("a://u:p@h/1?x b://u:p@h/2?y", "a://h/1?... b://h/2?..."),
    # Request lines: uvicorn's, and urllib3's at DEBUG (web push).
    ('1.2.3.4:5 - "GET /a/b HTTP/1.1" 200', '1.2.3.4:5 - "GET /a/b HTTP/1.1" 200'),
    ('1.2.3.4:5 - "GET /a/b?q=x&r=y HTTP/1.1" 200', '1.2.3.4:5 - "GET /a/b?... HTTP/1.1" 200'),
    ('1.2.3.4:5 - "GET /?q=x HTTP/2" 200', '1.2.3.4:5 - "GET /?... HTTP/2" 200'),
    ('https://push.test:443 "POST /send/abc?k=v HTTP/1.1" 201 0',
     'https://push.test:443 "POST /send/abc?... HTTP/1.1" 201 0'),
    ('"GET /invitation/tok HTTP/1.1"', '"GET /invitation/... HTTP/1.1"'),
    ('"GET /reinitialiser/tok?x=1 HTTP/1.1"', '"GET /reinitialiser/...?... HTTP/1.1"'),
    ('"GET /api/v1/auth/invite/tok HTTP/1.1"', '"GET /api/v1/auth/invite/... HTTP/1.1"'),
    ('"GET /api/v1/auth/reset/tok/more HTTP/1.1"', '"GET /api/v1/auth/reset/... HTTP/1.1"'),
    # The same token in a whole URL: the link itself, or a call to the route.
    ("lien : https://arpent.test/invitation/tok", "lien : https://arpent.test/invitation/..."),
    ("http://127.0.0.1:8003/api/v1/auth/reset/tok?x=1", "http://127.0.0.1:8003/api/v1/auth/reset/...?..."),
    # Only under those prefixes, and only at the start of the path.
    ('"GET /invitations HTTP/1.1"', '"GET /invitations HTTP/1.1"'),
    ('"GET /x/invitation/tok HTTP/1.1"', '"GET /x/invitation/tok HTTP/1.1"'),
    ("https://arpent.test/invitations", "https://arpent.test/invitations"),
    ("https://arpent.test/x/invitation/tok", "https://arpent.test/x/invitation/tok"),
    # Not a request line: a path in a sentence is left alone.
    ("read /a/b?c then HTTP/1.1", "read /a/b?c then HTTP/1.1"),
])
def test_scrub(text, expected):
    assert logs.scrub(text) == expected


# ---------- the cost of a line a visitor chose ----------
#
# The path of a request is logged, and uvicorn accepts one of 60 000 characters
# from anyone: a pattern that reads the line again from each of its characters
# (N² steps) holds the event loop for seconds, under the handler's lock.

def cost(text: str, of=logs.scrub) -> float:
    """Seconds of processor for one call, the best of a few. Not seconds on the
    clock: with the whole suite on every CPU, a call of some milliseconds is
    set aside for longer than it runs, a call of some microseconds is not, and
    the ratio of the two then says nothing of the code."""
    runs = []
    for _ in range(7):
        start = time.thread_time()
        of(text)
        runs.append(time.thread_time() - start)
    return min(runs)


# One shape per loop of the two patterns and of what rewrites their matches.
HOSTILE = {
    "scheme characters, a word boundary at each": lambda n: "a." * (n // 2),
    "scheme characters and hyphens": lambda n: "a-" * (n // 2),
    "scheme characters and plus signs": lambda n: "a+" * (n // 2),
    "schemes with no URL after them": lambda n: "a.b://" * (n // 6),
    "separators with no scheme before them": lambda n: "://" * (n // 3),
    "one URL with no @": lambda n: "x://" + "y" * n,
    "one URL of @ only": lambda n: "x://" + "@" * n,
    "one URL with an @ at each step": lambda n: "x://" + "a@" * (n // 2),
    "one URL of quotes, which credentials may hold": lambda n: 'x://' + '"' * n,
    "URLs apart by a space": lambda n: "x://y " * (n // 6),
    "URLs apart by a quote": lambda n: 'x://y"' * (n // 6),
    "URLs apart by a quote, an @ at the far end": lambda n: 'x://y"' * (n // 6) + "@",
    "one URL of slashes": lambda n: "x://" + "/" * n,
    "one URL of slashes and @": lambda n: "https://u:p/" + "a@" * (n // 2),
    "one URL of colons": lambda n: "https://" + ":" * n,
    "one URL of brackets": lambda n: "https://" + "[" * n,
    "one URL with an endless port": lambda n: "https://h:" + "1" * n + "x@",
    "URLs with a password cut by a slash": lambda n: "redis://:pa/ss@h/0 " * (n // 19),
    "one URL of question marks": lambda n: "x://h/" + "?" * n,
    "one URL of hash signs": lambda n: "x://h/" + "#" * n,
    "one URL of both": lambda n: "x://h/" + "?#" * (n // 2),
    "request lines with no end": lambda n: "A /" * (n // 3),
    "one long target": lambda n: 'GET /' + "a." * (n // 2) + ' HTTP/1.1',
    "one long target with no end": lambda n: 'GET /' + "a." * (n // 2),
    "a target of question marks": lambda n: "GET /a" + "?" * n,
    "a target of hash signs": lambda n: "GET /a" + "#" * n + " HTTP/1.1",
    "spaces": lambda n: " " * n,
    "new lines": lambda n: "\n" * n,
    "a bit of each": lambda n: 'a.b-c+://u@h/p?#"<> A /x?y HTTP/1 ' * (n // 34),
}


@pytest.mark.parametrize("shape", HOSTILE.values(), ids=HOSTILE.keys())
def test_scrub_takes_a_time_in_proportion_to_the_line(shape):
    # 8 times the line: 8 times the time when linear, 64 when quadratic. The
    # limit sits between the two, far enough from 8 for a machine under load.
    assert cost(shape(32_000)) < 24 * cost(shape(4_000))


# ---------- a line out of all proportion is cut ----------

def test_a_line_is_whole_up_to_twice_the_edge_and_cut_beyond(monkeypatch):
    monkeypatch.setattr(logs, "EDGE", 16)
    whole = "aaa bbb ccc ddd eee fff ggg hhh "
    assert len(whole) == 32 and logs.bounded(whole) == whole
    # Its start and its end, without the words at the cut: one cut word and
    # its neighbour at the start (`ccc ddd`), one cut word at the end (`hhh`).
    assert (logs.bounded("aaa bbb ccc ddd eee fff ggg hhh iii jjj kkk")
            == "aaa bbb [... 43 characters, cut ...] iii jjj kkk")
    assert logs.bounded(whole + "i") == "aaa bbb [... 33 characters, cut ...] fff ggg hhh i"


def test_a_line_within_the_limit_is_still_scrubbed():
    assert logs.bounded(f"GET {SECRET_URL}?k={KEY}") == "GET https://api.example.test/v1/thing?..."


def test_a_cut_line_with_no_whole_word_at_an_end_keeps_none_of_it(monkeypatch):
    monkeypatch.setattr(logs, "EDGE", 16)
    assert logs.bounded("x" * 40) == " [... 40 characters, cut ...] "
    assert logs.bounded("aaa " + "x" * 40 + " bbb") == " [... 48 characters, cut ...] bbb"


SECRETS = ("PASSWORD", "KEY", "TOKEN", "QUERY")


@pytest.mark.parametrize("secret", [
    "https://robot:PASSWORD@api.example.test/v1/thing?api_key=KEY",
    "redis://:PASSWORD@redis:6379/0",
    '"GET /reinitialiser/TOKEN?q=QUERY HTTP/1.1"',
    'see "GET /api/v1/listings?q=QUERY HTTP/1.1" 200',
])
@pytest.mark.parametrize("filler", ["w ", "x", "line\n", "a.", '"', " "])
def test_no_cut_shows_a_part_of_a_secret(monkeypatch, secret, filler):
    """The secret at every place of a line three times too long: whole in one
    end, across either cut, or in the part that is not read."""
    monkeypatch.setattr(logs, "EDGE", 64)
    room = filler * (200 // len(filler))
    for at in range(len(room) + 1):
        out = logs.bounded(f"{room[:at]} {secret} {room[at:]}")
        assert not [s for s in SECRETS if s in out], (at, out)
        out = logs.bounded(f"{room[:at]}{secret}{room[at:]}")  # no space around it
        assert not [s for s in SECRETS if s in out], (at, out)


def access_record(target: str) -> logging.LogRecord:
    """uvicorn's access record, as its HTTP protocol classes build it."""
    return logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                             ("203.0.113.7:5", "GET", target, "1.1", 404), None)


@pytest.mark.parametrize("formatter", [logs.TextFormatter(), logs.JsonFormatter()],
                         ids=["text", "json"])
def test_an_access_line_of_60_000_characters_is_cut_and_costs_little(formatter):
    record = access_record("/" + "a." * 30_000)
    out = formatter.format(record)
    line = json.loads(out)["msg"] if isinstance(formatter, logs.JsonFormatter) else out
    assert len(out) < 300
    # Who asked and what was answered; the method goes with the path it named.
    assert "203.0.113.7:5 - [... 6" in line and line.endswith(' characters, cut ...] HTTP/1.1" 404')
    # 2 s per line before `scrub` was linear, well under a millisecond now.
    assert cost(record, of=formatter.format) < 0.05


def test_a_cut_traceback_keeps_its_error(monkeypatch):
    monkeypatch.setattr(logs, "EDGE", 200)
    try:
        raise ValueError("boom " + "x " * 400 + "the end")
    except ValueError:
        record = logging.LogRecord("arpent.test", logging.ERROR, "", 0, "échec", (), sys.exc_info())
    entry = json.loads(logs.JsonFormatter().format(record))
    assert entry["msg"] == "échec"
    assert entry["exc"].startswith("Traceback (most recent call last):")
    assert " characters, cut ...] " in entry["exc"] and entry["exc"].endswith("x the end")
    text = logs.TextFormatter().format(record)
    assert " ERROR arpent.test: échec\nTraceback" in text and text.endswith("x the end")


@pytest.mark.parametrize("shape", HOSTILE.values(), ids=HOSTILE.keys())
def test_a_line_of_a_million_characters_costs_no_more_than_one_at_the_limit(shape):
    at_limit = shape(2 * logs.EDGE)[:2 * logs.EDGE]
    assert logs.bounded(at_limit) == logs.scrub(at_limit)  # not cut: read from end to end
    assert cost(shape(1_000_000), of=logs.bounded) < 8 * cost(at_limit, of=logs.bounded)
