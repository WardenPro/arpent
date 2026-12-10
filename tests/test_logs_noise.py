"""`logs.ClosedSessionNoise`: the MCP SDK's false error at the end of a session."""
from __future__ import annotations

import json
import logging

import anyio
import pytest

from arpent import logs

SDK = "mcp.server.streamable_http"


def _log(exc: BaseException, name: str = SDK, msg: str = "Error in standalone SSE writer") -> None:
    try:
        raise exc
    except BaseException:
        logging.getLogger(name).exception(msg)


@pytest.fixture
def json_logs(monkeypatch):
    """`logs.setup` in JSON, the root logger put back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    monkeypatch.setenv("ARPENT_LOG_FORMAT", "json")
    yield logs.setup
    root.handlers[:] = handlers
    root.setLevel(level)


def _read(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().err.splitlines() if line.strip()]


def test_a_session_closed_under_its_sse_stream_is_not_an_error(json_logs, capsys):
    json_logs("INFO")
    _log(anyio.ClosedResourceError())
    assert _read(capsys) == []


def test_it_stays_visible_at_debug_without_its_traceback(json_logs, capsys):
    json_logs("DEBUG")
    _log(anyio.ClosedResourceError())
    entries = [e for e in _read(capsys) if e["logger"] == SDK]
    assert [(e["level"], e["msg"]) for e in entries] == [("debug", "Error in standalone SSE writer")]
    assert "exc" not in entries[0]


@pytest.mark.parametrize("exc, name", [
    (RuntimeError("real failure"), SDK),            # another error of that writer
    (anyio.ClosedResourceError(), "arpent.other"),  # the same exception elsewhere
])
def test_other_errors_stay_errors(json_logs, capsys, exc, name):
    json_logs("INFO")
    _log(exc, name=name)
    (entry,) = _read(capsys)
    assert entry["level"] == "error" and "exc" in entry
