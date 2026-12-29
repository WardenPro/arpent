"""Configuration that drifts silently: the variables the code reads, and the
file people copy to set them.

A variable added in code but missing from `.env.example` is a setting nobody
knows exists — or, worse, one a deployment copies without its warning.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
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
             ROOT / "docker" / "dvf" / "Dockerfile",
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


# --- The standalone DVF builder image (docker/dvf): its build context is not a
# package, so a script it does not COPY is only reported as « missing — skipping »
# at run time, and the sales are built without that reference.
def _copied_into(dockerfile: Path, image_dir: Path) -> None:
    """Lay out in `image_dir` what the Dockerfile copies, and nothing else."""
    for line in dockerfile.read_text(encoding="utf-8").splitlines():
        if not line.startswith("COPY "):
            continue
        *sources, target = line.split()[1:]
        for pattern in sources:
            found = sorted(dockerfile.parent.glob(pattern))
            assert found, f"COPY sans fichier : {pattern}"
            for source in found:
                name = source.name if target.endswith("/") else Path(target).name
                shutil.copy(source, image_dir / name)


def test_the_dvf_image_holds_every_script_its_entrypoint_runs(tmp_path, monkeypatch, capsys):
    dockerfile = ROOT / "docker" / "dvf" / "Dockerfile"
    _copied_into(dockerfile, tmp_path)
    command = re.search(r"^ENTRYPOINT (\[.*\])$", dockerfile.read_text(encoding="utf-8"), re.M)
    script = tmp_path / Path(json.loads(command.group(1))[-1]).name
    assert script.exists(), f"ENTRYPOINT non copié : {script.name}"

    loaded: list[str] = []
    spec_from_file = importlib.util.spec_from_file_location

    def spec_without_network(name, path, *args, **kwargs):
        spec = spec_from_file(name, path, *args, **kwargs)
        execute = spec.loader.exec_module

        def exec_module(module):
            execute(module)
            module.build = lambda *a, **kw: loaded.append(name)

        spec.loader.exec_module = exec_module
        return spec

    entry_spec = spec_from_file("dvf_image_entrypoint", script)
    entry = importlib.util.module_from_spec(entry_spec)
    entry_spec.loader.exec_module(entry)
    monkeypatch.setattr(importlib.util, "spec_from_file_location", spec_without_network)
    monkeypatch.setattr(entry, "fetch_published_files", lambda: {2025: "unused"})
    monkeypatch.setattr(entry, "_download", lambda *args: False)
    for name in [n for n in os.environ if n.startswith("DVF_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("DVF_DB_PATH", str(tmp_path / "dvf.duckdb"))
    monkeypatch.setenv("DVF_TMP_DIR", str(tmp_path))

    entry.main()

    out = capsys.readouterr().out
    # The entrypoint only reports a script it cannot find, or cannot import.
    skipped = [line for line in out.splitlines()
               if "missing — skipping" in line or " failed (" in line]
    assert not skipped, f"étapes que l'image ne sait pas faire : {skipped}"
    # Guards the stub itself: a run that loads nothing would pass the check above.
    assert loaded, out


def test_the_dvf_image_writes_the_database_with_the_deployed_duckdb():
    # The image and the deployment share dvf.duckdb, and an older DuckDB cannot
    # open a file a newer one created (1.1.3 rejects what 2.0.0 writes).
    pin = re.compile(r"\bduckdb==([\w.]+)")
    image = pin.findall((ROOT / "docker" / "dvf" / "Dockerfile").read_text(encoding="utf-8"))
    deployed = pin.findall((ROOT / "deploy" / "requirements.lock").read_text(encoding="utf-8"))
    assert len(deployed) == 1
    assert image == deployed
