"""The bridge over real streamable HTTP, against a server that dies or restarts.

A `get_listing` caught by a restart of `arpent-mcp` used to wait its whole
180 s (the SDK drops the error of a broken SSE response), and every later
call of the turn then failed on the dead session."""
from __future__ import annotations

import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from arpent.assistant import mcp_bridge

SERVER = '''
import asyncio, sys
from mcp.server.fastmcp import Context, FastMCP

mcp = FastMCP("flaky", port=int(sys.argv[1]))

@mcp.tool()
async def slow(seconds: float) -> str:
    await asyncio.sleep(seconds)
    return "late"

@mcp.tool()
async def quick() -> str:
    return "ok"

@mcp.tool()
async def authorization(ctx: Context) -> str:
    return ctx.request_context.request.headers.get("authorization", "none")

mcp.run(transport="streamable-http")
'''


class Server:
    def __init__(self, script: Path):
        self.script = script
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.proc: subprocess.Popen[bytes] | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> None:
        self.proc = subprocess.Popen([sys.executable, str(self.script), str(self.port)],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("test MCP server did not start")

    def kill(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    script = tmp_path / "flaky_server.py"
    script.write_text(SERVER)
    srv = Server(script)
    srv.start()
    yield srv
    srv.kill()


async def _connected(server: Server):
    return mcp_bridge.connect(mcp_bridge.ToolPolicy(), server.url)


def _fast(box: mcp_bridge.ToolBox) -> mcp_bridge.ToolBox:
    box.ping_every = box.ping_timeout = 0.2
    return box


async def _restart_during(server: Server, seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)
    await asyncio.to_thread(server.kill)
    await asyncio.to_thread(server.start)


async def test_a_restart_mid_call_fails_fast_and_the_next_call_works(server: Server):
    import asyncio

    async with await _connected(server) as box:
        _fast(box)
        restart = asyncio.create_task(_restart_during(server, 0.5))
        started = time.monotonic()
        text, failed = await box.call("slow", {"seconds": 60})
        await restart
        # Seen down or seen restarted, depending on when the ping fell.
        assert failed and ("redémarré pendant l'appel" in text or "ne répond plus" in text)
        assert time.monotonic() - started < 15  # not the call's 60 s
        assert box.lost_calls == 1  # it may have run: whoever pays must know
        # A new session, not « Session terminated » for the rest of the turn.
        assert await box.call("quick", {}) == ('"ok"', False)


async def test_a_lost_call_stays_counted_through_a_call_that_never_ran(server: Server):
    async with await _connected(server) as box:
        box.lost_calls = 1
        server.kill()
        server.start()
        assert await box.call("quick", {}) == ('"ok"', False)
        assert box.lost_calls == 1


async def test_a_restart_between_calls_is_invisible(server: Server):
    async with await _connected(server) as box:
        assert await box.call("quick", {}) == ('"ok"', False)
        server.kill()
        server.start()
        # The old session id is refused by the new server: the call never ran,
        # so it is sent again on a new session.
        assert await box.call("quick", {}) == ('"ok"', False)
        assert box.lost_calls == 0


async def test_a_dead_server_fails_the_call_fast(server: Server):
    import asyncio

    async def kill_soon() -> None:
        await asyncio.sleep(0.5)
        await asyncio.to_thread(server.kill)

    async with await _connected(server) as box:
        _fast(box)
        killer = asyncio.create_task(kill_soon())
        started = time.monotonic()
        text, failed = await box.call("slow", {"seconds": 60})
        await killer
        assert failed and "ne répond plus" in text
        assert time.monotonic() - started < 15
        text, failed = await box.call("quick", {})
        assert failed and "ne répond plus" in text


async def test_a_busy_server_is_not_taken_for_a_dead_one(server: Server):
    async with await _connected(server) as box:
        _fast(box)  # several pings go out while the call runs
        assert await box.call("slow", {"seconds": 1}) == ('"late"', False)


async def test_the_token_goes_with_every_request(server: Server, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("ARPENT_MCP_TOKEN", "s3cret")
    async with await _connected(server) as box:
        assert await box.call("authorization", {}) == ('"Bearer s3cret"', False)
