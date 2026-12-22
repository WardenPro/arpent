"""Contract tests: the MCP tool surface and the HTTP API schema are versioned.

A client (Claude Desktop, opencode, the web assistant, the generated TS
client) breaks silently when a tool is renamed or a parameter changes type.
These snapshots turn that into a red CI run that names the diff. When the
change is intended, regenerate and commit:

    UPDATE_SNAPSHOTS=1 .venv/bin/python -m pytest tests/test_contracts.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

HERE = Path(__file__).parent / "contracts"


def _check(name: str, current: dict) -> None:
    path = HERE / name
    rendered = json.dumps(current, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if os.getenv("UPDATE_SNAPSHOTS") or not path.exists():
        path.write_text(rendered)
        if not os.getenv("UPDATE_SNAPSHOTS"):
            pytest.fail(f"{name} did not exist; written — commit it")
        return
    assert json.loads(rendered) == json.loads(path.read_text()), (
        f"{name} changed. If intended: UPDATE_SNAPSHOTS=1 pytest tests/test_contracts.py"
    )


async def test_mcp_tool_surface_is_stable():
    from arpent import server
    tools = await server.mcp.list_tools()
    _check("mcp_tools.json", {
        t.name: {"input": t.inputSchema, "description_head": (t.description or "").split("\n")[0]}
        for t in tools
    })


def test_http_api_schema_is_stable():
    from arpent.api import main
    schema = TestClient(main.create_app()).get("/api/openapi.json").json()
    schema["info"].pop("version", None)
    _check("openapi.json", schema)


def test_provided_agents_are_stable():
    """A provided agent's role and tools are a contract with its users: a
    reworded playbook sheet or a dropped tool shows up as a reviewed diff."""
    from arpent.assistant import agents
    _check("agents.json", {
        s.slug: {"name": s.name, "tools": sorted(s.tools), "instructions": agents.instructions(s)}
        for s in agents.PROVIDED
    })


def test_the_api_serves_one_documentation_page():
    from arpent.api.main import create_app
    app = create_app()
    page = TestClient(app).get("/api/docs")
    assert page.status_code == 200 and "Arpent" in page.text
    assert (app.docs_url, app.redoc_url) == ("/api/docs", None)
