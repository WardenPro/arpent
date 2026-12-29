"""The demo holds no real credential: its admin password is public, so a
token from the workspace's `.env` or environment would be anyone's (e2e/demo_env)."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("demo_env", ROOT / "e2e" / "demo_env.py")
assert _spec and _spec.loader
demo_env = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo_env)

# What a real workspace holds: BrightData, model keys, the MCP token, mail.
SECRETS = {
    "BRD_TOKEN": "brd-real",
    "BRD_ZONE": "zone-real",
    "BRD_PROXY_PASSWORD": "proxy-real",
    "PROXY_SERVER": "http://proxy.real:22225",
    "OPENROUTER_API_KEY": "or-real",
    "ANTHROPIC_API_KEY": "ant-real",
    "ARPENT_SECRET_KEY": "master-real",
    "ARPENT_MCP_TOKEN": "mcp-real",
    "ARPENT_MCP_URL": "http://127.0.0.1:8000/mcp",
    "ARPENT_PROVIDERS": "/data/providers.yaml",
    "ARPENT_REDIS_URL": "redis://:redis-real@redis.real:6379/0",
    "REDIS_PASSWORD": "redis-real",
    "ARPENT_SMTP_HOST": "smtp.real",
    "ARPENT_SMTP_PASSWORD": "smtp-real",
    "POSTGRES_PASSWORD": "pg-real",
}
# Settings that are not credentials and must survive.
KEPT = {
    "PATH": "/usr/bin",
    "HOME": "/home/dev",
    "ARPENT_QUOTA_TOKENS": "100000",
    "ARPENT_COOKIE_SECURE": "0",
    "ARPENT_DUCKDB_EXTENSION_REPO": "http://mirror",
}


def test_isolate_drops_credentials_and_keeps_the_rest() -> None:
    env = {**SECRETS, **KEPT}
    dropped = demo_env.isolate(env)
    assert sorted(dropped) == sorted(SECRETS)
    assert env == {**KEPT, "ARPENT_DOTENV": "0"}


@pytest.mark.parametrize("name", ["MISTRAL_KEY", "GROQ_API_KEY", "MY_APIKEY", "DB_PASS", "X_SECRET"])
def test_any_credential_name_is_dropped(name: str) -> None:
    assert demo_env.is_real(name)


@pytest.mark.parametrize("name", ["ARPENT_QUOTA_TOKENS", "KEEP", "ARPENT_API_PORT", "BYPASS", "MONKEY"])
def test_ordinary_names_are_kept(name: str) -> None:
    assert not demo_env.is_real(name)


def test_demo_server_never_sees_the_workspace_secrets(tmp_path: Path) -> None:
    """The real sequence: a `.env` full of secrets in the working directory
    and in the environment, the demo module loaded, then the MCP server
    imported (it reads `.env` at import, as the demo's assistant does)."""
    (tmp_path / ".env").write_text("".join(f"{k}={v}\n" for k, v in SECRETS.items()))
    env = {k: v for k, v in os.environ.items() if k != "ARPENT_DOTENV"}
    env.update({"BRD_TOKEN": "brd-from-shell", "OPENROUTER_API_KEY": "or-from-shell"})
    probe = (
        "import importlib.util, json, os, sys\n"
        f"spec = importlib.util.spec_from_file_location('demo_server', {str(ROOT / 'e2e' / 'server.py')!r})\n"
        "mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)\n"
        "from arpent import server  # noqa: F401 — loads .env unless turned off\n"
        f"print(json.dumps({{k: os.environ.get(k) for k in {sorted(SECRETS)!r}}}))\n"
    )
    out = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, env=env,  # noqa: S603
                         capture_output=True, text=True, timeout=120, check=True)
    seen = json.loads(out.stdout.strip().splitlines()[-1])
    assert seen == dict.fromkeys(SECRETS)
