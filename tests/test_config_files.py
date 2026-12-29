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

import pytest

from . import env_scan

ROOT = Path(__file__).resolve().parent.parent
# Not settings: set by the system, or only by the test harness.
INTERNAL = {"DISPLAY", "ARPENT_FAKE_LLM_SCRIPT"}
# Reads whose name is not written in the code but comes from data: the scan
# cannot follow them, so each is named here with where its names are checked.
# A new one fails `test_every_read_the_scan_cannot_name_is_accounted_for`.
DYNAMIC = {
    ("api/routers/brightdata.py", "current", "name"):
        "the fields of the admin form, i.e. brd_secrets.MANAGED (checked below)",
    ("settings.py", "load", "k"):
        "the names stored in the vault, i.e. brd_secrets.MANAGED (checked below)",
    ("assistant/config.py", "ProviderSpec.key", "self.env_var"):
        "whatever providers.yaml names with {env:…}: the operator's own choice",
    ("assistant/config.py", "parse", "spec.env_var"):
        "the same, when the file is checked",
    ("dotenv.py", "load", "key"):
        "the .env loader itself: every name of the file",
    ("bootstrap.py", "_env", "k"):
        "saves and restores what a builder is given, reads no setting",
}


def _scan() -> env_scan.Scan:
    return env_scan.scan_package(ROOT / "arpent")


def _listed() -> set[str]:
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    return set(re.findall(r"^#?\s*([A-Z][A-Z0-9_]+)=", example, re.M))


def test_env_example_lists_every_variable_the_code_reads():
    missing = sorted(_scan().names - _listed() - INTERNAL)
    assert not missing, f"absent de .env.example : {missing}"


def test_the_scan_sees_the_variables():
    # Guards the scan itself: an empty one would pass the test above.
    names = _scan().names
    assert {"ARPENT_API_HOST", "ARPENT_METRICS", "MCP_HTTP_PORT"} <= names
    assert len(names) > 90


def test_a_variable_named_by_a_constant_or_read_through_a_helper_is_seen():
    """What a search for `getenv("NAME")` in the text missed: ARPENT_REDIS_URL
    could have been left out of .env.example and nothing said so."""
    names = _scan().names
    assert "ARPENT_REDIS_URL" in names  # redis_store.py: ENV = "…", then os.getenv(ENV)
    assert {"ARPENT_DUCKDB_EXTENSION_REPO", "ARPENT_DUCKDB_EXTENSION_DIR"} <= names  # duckdb_ext.py
    assert {"BRD_TOKEN", "BRD_CUSTOMER"} <= names  # brd_secrets.get("…"), which calls os.getenv
    assert "BRD_MAX_USD_PER_SESSION" in names  # budget.py: for var in ("…", "…")
    assert "ARPENT_LIVENESS_BATCH" in names  # liveness.py: _env_float("…", 0.5)
    assert "BRD_DATACENTER_ZONE" in names  # settings.py: a pydantic field


def test_every_read_the_scan_cannot_name_is_accounted_for():
    assert _scan().dynamic == set(DYNAMIC)
    from arpent import brd_secrets

    assert set(brd_secrets.MANAGED) <= _listed()


def test_a_name_built_at_run_time_has_an_example_listed():
    """`f"BRD_{kind}_ZONE"`: .env.example cannot list every kind, it shows one."""
    patterns = _scan().patterns
    assert patterns == {"BRD_[A-Z0-9_]+_ZONE", "BRD_[A-Z0-9_]+_PASSWORD", "BRD_[A-Z0-9_]+_COUNTRY"}
    listed = _listed()
    assert all(any(re.fullmatch(p, name) for name in listed) for p in patterns)
    assert "BRD_<KIND>_ZONE, BRD_<KIND>_PASSWORD" in (ROOT / ".env.example").read_text(encoding="utf-8")


# --- The scan, on code written for it -------------------------------------------------------

def _names(source: str, **others: str) -> set[str]:
    return env_scan.scan({"mod.py": source, **{f"{k}.py": v for k, v in others.items()}}).names


@pytest.mark.parametrize("read", [
    'os.getenv("ARPENT_X")',
    'os.getenv("ARPENT_X", "default")',
    'getenv("ARPENT_X")',
    'os.environ.get("ARPENT_X")',
    'environ.get("ARPENT_X")',
    'os.environ["ARPENT_X"]',
    '"ARPENT_X" in os.environ',
    '"ARPENT_X" not in os.environ',
    'os.getenv(\n    "ARPENT_X",\n    "default")',
    'f(os.getenv("ARPENT_X") or os.getenv("OTHER"))',
])
def test_the_scan_sees_a_name_written_in_the_read(read):
    assert "ARPENT_X" in _names(f"import os\nvalue = {read}\n")


@pytest.mark.parametrize("not_a_read", [
    'os.environ["ARPENT_X"] = "1"',  # a write
    'del os.environ["ARPENT_X"]',
    'settings.get("ARPENT_X")',  # another mapping
    'print("ARPENT_X")',
    'os.getenv("lower_case")',  # not the name of a setting
    'os.getenv("AB")',
    '"ARPENT_X" in names',
    '"ARPENT_X" < os.environ < other',
])
def test_the_scan_does_not_take_anything_else_for_a_read(not_a_read):
    got = env_scan.scan({"mod.py": f"import os\n{not_a_read}\n"})
    assert (got.names, got.patterns, got.dynamic) == (set(), set(), set())


def test_the_scan_follows_a_constant_of_the_module_or_of_another_one():
    assert _names('ENV = "ARPENT_X"\nimport os\ndef url():\n    return os.getenv(ENV, "")\n') == {"ARPENT_X"}
    assert _names('ENV: str = "ARPENT_X"\nimport os\nurl = os.environ.get(ENV)\n') == {"ARPENT_X"}
    assert _names("import os\nfrom . import store\non = os.environ.get(store.ENV)\n",
                  store='ENV = "ARPENT_STORE"\nOTHER = "ARPENT_UNREAD"\n') == {"ARPENT_STORE"}
    assert _names("import os\nfrom . import store as kept\non = kept.ENV in os.environ\n",
                  store='ENV = "ARPENT_STORE"\n') == {"ARPENT_STORE"}
    # A constant that is never read is not a variable.
    assert _names('ENV = "ARPENT_X"\n') == set()


def test_the_scan_follows_a_loop_over_written_names():
    loop = 'import os\nfor var in ("ARPENT_A", "ARPENT_B"):\n    raw = os.getenv(var)\n'
    assert _names(loop) == {"ARPENT_A", "ARPENT_B"}
    assert _names('import os\nNAMES = frozenset({"ARPENT_A", "ARPENT_B"})\n'
                  "found = [os.getenv(n) for n in NAMES]\n") == {"ARPENT_A", "ARPENT_B"}
    assert _names('import os\nNAMES = ["ARPENT_A"]\nfound = {n: os.environ[n] for n in NAMES}\n') == {"ARPENT_A"}
    mixed = env_scan.scan({"mod.py": 'import os\nfor var in ("ARPENT_A", other):\n    os.getenv(var)\n'})
    assert (mixed.names, mixed.dynamic) == (set(), {("mod.py", "<module>", "var")})
    # Once the loop is over, its variable names nothing.
    after = env_scan.scan({"mod.py": 'import os\nfor var in ("ARPENT_A",):\n    pass\nos.getenv(var)\n'})
    assert (after.names, after.dynamic) == (set(), {("mod.py", "<module>", "var")})


HELPER = "import os\ndef get(name, default=None):\n    return os.getenv(name, '') or default\n"


def test_the_scan_follows_a_helper_that_passes_its_argument_on():
    assert _names(HELPER + 'token = get("ARPENT_TOKEN")\n') == {"ARPENT_TOKEN"}
    # Called before it is defined, by another module, under another name, by keyword.
    assert _names('zone = get("ARPENT_ZONE")\n' + HELPER) == {"ARPENT_ZONE"}
    assert _names('from . import vault\ntoken = vault.get("ARPENT_TOKEN")\n', vault=HELPER) == {"ARPENT_TOKEN"}
    assert _names('from . import vault as v\ntoken = v.get(name="ARPENT_TOKEN")\n', vault=HELPER) == {"ARPENT_TOKEN"}
    assert _names('from .vault import get as secret\ntoken = secret("ARPENT_TOKEN")\n',
                  vault=HELPER) == {"ARPENT_TOKEN"}
    # A helper of a helper, and the second parameter.
    assert _names(HELPER + 'def number(default, name):\n    return float(get(name) or default)\n'
                  'rate = number(0.5, "ARPENT_RATE")\n') == {"ARPENT_RATE"}
    # Another function of the same name is not that helper.
    assert _names('from . import other\nx = other.get("ARPENT_NOT_READ")\n', vault=HELPER,
                  other="def get(name):\n    return name\n") == set()


def test_the_scan_follows_a_method_without_its_self():
    source = ("import os\nclass Config:\n    def read(self, name):\n        return os.getenv(name)\n"
              '    def port(self):\n        return self.read("ARPENT_PORT")\n')
    assert _names(source) == {"ARPENT_PORT"}


def test_the_scan_reads_the_fields_of_pydantic_settings():
    source = ("from pydantic_settings import BaseSettings\nclass Settings(BaseSettings):\n"
              "    model_config = SettingsConfigDict(extra='ignore')\n"
              "    brd_token: str | None = None\n    cache_ttl_seconds: int = 600\n"
              "    def describe(self): ...\n"
              "class Plain:\n    not_a_setting: int = 1\n")
    assert _names(source) == {"BRD_TOKEN", "CACHE_TTL_SECONDS"}
    assert _names("import pydantic_settings as ps\nclass S(ps.BaseSettings):\n    arpent_x: int = 1\n") == {"ARPENT_X"}


def test_the_scan_keeps_a_built_name_as_a_pattern_and_lists_what_it_cannot_name():
    got = env_scan.scan({"pkg/mod.py": (
        "import os\n"
        "def zone(kind, mapping):\n"
        '    K = kind.upper()\n'
        '    first = os.getenv(f"BRD_{K}_ZONE")\n'
        "    for key in mapping:\n"
        "        os.environ.get(key)\n"
        "class Spec:\n"
        "    def key(self):\n"
        "        return os.environ[self.env_var]\n")})
    assert got.names == set()
    assert got.patterns == {"BRD_[A-Z0-9_]+_ZONE"}
    assert got.dynamic == {("pkg/mod.py", "zone", "key"), ("pkg/mod.py", "Spec.key", "self.env_var")}


# A module as mutmut 3 leaves it (scripts/mutate_diff.py tests a copy of the
# package): each function it mutates, then its original under another name and
# every variant of it.
AS_WRITTEN = '''import os

def get(name):
    return os.getenv(name)

class Cache:
    def __init__(self):
        self.ttl = os.getenv("ARPENT_TTL")

def zone(kind):
    return get("ARPENT_URL"), os.getenv(f"BRD_{kind}_ZONE")
'''
AS_MUTATED = '''import os

@_mutmut_mutated(mutants_x_get__mutmut)
def get(name):
    return os.getenv(name)

def x_get__mutmut_orig(name):
    return os.getenv(name)

def x_get__mutmut_1(name):
    return os.getenv(None)

class Cache:
    @_mutmut_mutated(mutants_xǁCacheǁ__init____mutmut)
    def __init__(self):
        self.ttl = os.getenv("ARPENT_TTL")

    def xǁCacheǁ__init____mutmut_orig(self):
        self.ttl = os.getenv("ARPENT_TTL")

    def xǁCacheǁ__init____mutmut_1(self):
        self.ttl = os.getenv(None)

    def xǁCacheǁ__init____mutmut_2(self):
        self.ttl = os.getenv("XXARPENT_TTLXX")

@_mutmut_mutated(mutants_x_zone__mutmut)
def zone(kind):
    return get("ARPENT_URL"), os.getenv(f"BRD_{kind}_ZONE")

def x_zone__mutmut_orig(kind):
    return get("ARPENT_URL"), os.getenv(f"BRD_{kind}_ZONE")

def x_zone__mutmut_1(kind):
    return get(None), os.getenv(f"XXBRD_{kind}_ZONE")

def x_zone__mutmut_2(kind):
    return get("arpent_url"), os.getenv(kind)
'''


def test_the_scan_says_the_same_of_a_module_as_mutmut_rewrites_it():
    written = env_scan.scan({"mod.py": AS_WRITTEN})
    assert written.names == {"ARPENT_TTL", "ARPENT_URL"}
    assert written.patterns == {"BRD_[A-Z0-9_]+_ZONE"}
    assert written.dynamic == set()
    assert env_scan.scan({"mod.py": AS_MUTATED}) == written


def test_the_scan_reads_the_original_mutmut_keeps_aside_under_its_own_name():
    """Where the function itself no longer holds its body, only the copy does."""
    got = env_scan.scan({"mod.py": (
        "import os\n"
        "def x_get__mutmut_orig(name):\n"
        "    return os.getenv(name)\n"
        "value = get('ARPENT_X')\n"
        "class Spec:\n"
        "    def xǁSpecǁkey__mutmut_orig(self):\n"
        "        return os.environ[self.env_var]\n")})
    assert got.names == {"ARPENT_X"}
    assert got.dynamic == {("mod.py", "Spec.key", "self.env_var")}


def test_the_scan_says_the_same_of_what_the_installed_mutmut_writes():
    """AS_MUTATED above is written by hand: this one follows mutmut's own format."""
    from mutmut.mutation.file_mutation import mutate_file_contents

    mutated = mutate_file_contents("mod.py", AS_WRITTEN).code
    assert "__mutmut_1" in mutated
    assert env_scan.scan({"mod.py": mutated}) == env_scan.scan({"mod.py": AS_WRITTEN})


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
