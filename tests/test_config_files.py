"""Configuration that drifts silently: the variables the code reads, and the
file people copy to set them.

A variable added in code but missing from `.env.example` is a setting nobody
knows exists — or, worse, one a deployment copies without its warning.
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READ = re.compile(r"""(?:getenv|environ\.get|environ\[)\(?\s*["']([A-Z][A-Z0-9_]{2,})["']""")
# Not settings: set by the system, or only by the test harness.
INTERNAL = {"DISPLAY", "ARPENT_FAKE_LLM_SCRIPT"}


def _read_by_code() -> set[str]:
    found: set[str] = set()
    for path in (ROOT / "arpent").rglob("*.py"):
        found.update(READ.findall(path.read_text(encoding="utf-8")))
    return found


def test_env_example_lists_every_variable_the_code_reads():
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    listed = set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", example, re.M))
    missing = sorted(_read_by_code() - listed - INTERNAL)
    assert not missing, f"absent de .env.example : {missing}"


def test_the_scan_sees_the_variables():
    # Guards the regex itself: an empty scan would pass the test above.
    assert {"ARPENT_API_HOST", "ARPENT_METRICS", "MCP_HTTP_PORT"} <= _read_by_code()


# --- Supply chain: what CI and the deployment run is pinned, not followed.
# A tag (an action's `@v4`, an image's `:2`) can be moved under us; a SHA or a
# digest cannot. Dependabot moves the pins, by PR.
USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.M)
# name:tag where name has a registry/namespace or is an official image we
# use; not preceded by a path or URL character (a port, a mount, a URL).
TAGGED = re.compile(r"(?<![\w/.:$-])((?:[a-z0-9.-]+/)+[a-z0-9._-]+|python|node|caddy|postgres):[A-Za-z0-9][\w.-]*")
PINNED = re.compile(r"@sha256:[0-9a-f]{64}")


def _workflows() -> list[Path]:
    return sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_every_action_is_pinned_by_sha():
    loose = []
    for path in _workflows():
        for ref in USES.findall(path.read_text(encoding="utf-8")):
            if ref.startswith("./"):
                continue   # a workflow of this repository
            if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", ref):
                loose.append(f"{path.name}: {ref}")
    assert not loose, f"actions non épinglées par SHA : {loose}"


def _image_refs(text: str) -> list[tuple[str, bool]]:
    """Every tagged image reference in a file, with whether a digest follows."""
    text = re.sub(r"-v\s+\S+", "", text)   # mounts look like name:tag
    return [(m.group(0), bool(PINNED.match(text, m.end()))) for m in TAGGED.finditer(text)]


def test_every_image_is_pinned_by_digest():
    # scripts/verify.py: the images the required CI jobs run (gitleaks, actionlint, hadolint).
    files = [ROOT / "deploy" / "Dockerfile", ROOT / "deploy" / "compose.yml",
             ROOT / ".devcontainer" / "Dockerfile", ROOT / ".devcontainer" / "coder" / "Dockerfile",
             ROOT / "scripts" / "verify.py", *_workflows()]
    loose = [f"{f.name}: {ref}" for f in files for ref, pinned in _image_refs(f.read_text()) if not pinned]
    assert not loose, f"images non épinglées par digest : {loose}"
    # Images named without any tag are just as loose.
    bare = [line.strip() for f in files for line in f.read_text().splitlines()
            if re.match(r"\s*(FROM|image:)\s+[a-z]", line) and not PINNED.search(line)]
    assert not bare, f"images sans digest : {bare}"


def test_the_pin_check_sees_loose_images():
    # Guards the regexes: a scan that sees nothing would pass the test above.
    assert _image_refs("FROM python:3.12-slim") == [("python:3.12-slim", False)]
    assert _image_refs('docker run --rm -v "$PWD:/w" grafana/k6:1.8.3 run') == [("grafana/k6:1.8.3", False)]
    assert _image_refs(f"image: caddy:2@sha256:{'a' * 64}") == [("caddy:2", True)]
    assert _image_refs("-t http://127.0.0.1:8010 -v ./Caddyfile:/etc/caddy/Caddyfile:ro") == []


# --- The optional Redis of deploy/compose.yml ------------------------------------------------

def _compose() -> dict:
    import yaml

    return yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))["services"]


def test_redis_is_optional_and_reached_from_the_compose_network_only():
    services = _compose()
    redis = services["redis"]
    assert redis["profiles"] == ["redis"]
    assert "ports" not in redis
    # Only Caddy listens on the host.
    assert [name for name, s in services.items() if "ports" in s] == ["caddy"]
    # The API waits for it when the profile is on, and starts without it otherwise.
    assert services["api"]["depends_on"]["redis"] == {"condition": "service_healthy", "required": False}


def test_redis_never_drops_a_limit_and_keeps_nothing_on_disk():
    redis = _compose()["redis"]
    script = redis["command"][-1]
    # An evicted key could be a window of failed logins: the limit would loosen unseen.
    assert "--maxmemory-policy noeviction" in script
    assert re.search(r'--maxmemory "\$\{ARPENT_REDIS_MAXMEMORY:-256mb\}"', script)
    assert '--save ""' in script and "--appendonly no" in script
    assert "volumes" not in redis and redis["read_only"] is True
    assert redis["cap_drop"] == ["ALL"] and redis["user"] == "10001:10001"
    # The container's ceiling is above what Redis may store.
    assert redis["deploy"]["resources"]["limits"]["memory"] == "${ARPENT_REDIS_MEMORY:-384m}"
    assert redis["deploy"]["resources"]["limits"]["pids"] == 64


def test_redis_asks_for_a_password_that_no_command_line_shows():
    redis = _compose()["redis"]
    script = redis["command"][-1]
    assert script.startswith('[ -n "$$REDIS_PASSWORD" ] || {')
    assert "exit 1" in script.splitlines()[0]
    assert "requirepass" not in script.split("<<EOF")[0]  # on standard input, not in the arguments
    assert 'requirepass "$$REDIS_PASSWORD"' in script.split("<<EOF")[1]
    assert redis["healthcheck"]["test"] == [
        "CMD-SHELL", 'REDISCLI_AUTH="$$REDIS_PASSWORD" redis-cli ping | grep -q PONG']
