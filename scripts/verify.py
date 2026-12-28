"""The checks CI requires on `main`, in one command: `python scripts/verify.py`.

Each step is one required job of `.github/workflows/ci.yml`, under the job's
id. The job prepares its machine (checkout, Python, Node, installs, services,
artifacts), then runs `python scripts/verify.py <its id>`: the checks are
written once, here, and run the same in CI, in Coder and on a laptop.

    python scripts/verify.py                    every step, in order; stops at the first failure
    python scripts/verify.py lint-py test-py    only these, still in that order
    python scripts/verify.py --skip e2e         all but these, reported NOT RUN
    python scripts/verify.py --list             the steps and what each one needs

Installs stay in CI's YAML. Run this with the interpreter that has
`pip install -r requirements-dev.lock && pip install -e . --no-deps`
(`.venv/bin/python scripts/verify.py`), after `npm ci` in frontend/ for the
front steps. A tool a step needs and does not find fails the step, with the
reason: a step is left out only when `--skip` says so.

The required checks themselves are set on GitHub, in the ruleset on `main`
(`gh api repos/WardenPro/arpent/rules/branches/main`). STEPS names the jobs
behind them and their check names; tests/test_verify.py holds STEPS and
ci.yml together. A check added to, removed from or renamed in the ruleset
changes STEPS and ci.yml in the same PR.

Standard library only: the `security` and `lint-workflows` jobs run it
without installing the project.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import IO

ROOT = Path(__file__).resolve().parent.parent
PYTHON = sys.executable

# Strictly typed (pyproject's [tool.mypy] overrides) and analysed by bandit.
WEB_PACKAGES = (
    "arpent/api", "arpent/tools", "arpent/appdb", "arpent/assistant", "arpent/documents",
    "arpent/worker", "arpent/backup.py", "arpent/mcp_auth.py", "arpent/logs.py",
    "arpent/brd_secrets.py", "arpent/freshness.py", "arpent/buildings.py", "arpent/proximity.py",
    "arpent/liveness.py", "arpent/clickhouse",
)
# Held to 90 % of lines covered; the whole of arpent to 60 % (pyproject's fail_under).
STRICT_COVERAGE = ("arpent/api/*,arpent/tools/*,arpent/appdb/*,arpent/assistant/*,"
                   "arpent/documents/*,arpent/worker/*")

# What the wheel must carry: the legacy map's files and the React build.
WHEEL_MUST_SHIP = (
    *(f"arpent/web/static/{name}" for name in (
        "index.html", "app.css", "map.js", "panels.js", "dossier.js", "interactions.js")),
    "arpent/api/static/index.html",
)

# The installed wheel without a session: probes and the SPA (client-side
# routing included) answer, the legacy map and every API route refuse.
# (path, status, text the body must contain)
SMOKE_PROBES: tuple[tuple[str, int, str | None], ...] = (
    ("/healthz", 200, '"ok"'),
    ("/annonces", 200, 'id="root"'),
    ("/legacy", 401, None),
    ("/api/openapi.json", 200, "/api/v1/meta"),
    ("/api/v1/listings", 401, None),
    ("/api/v1/nope", 401, None),
)

# Browsers at once against the one demo server: what Playwright picks on a
# GitHub runner (half of its 4 cores). Left to choose on a 56-core Coder
# space it starts 28, and the server's app-database pool (5 + 10
# connections) times out under them.
E2E_WORKERS = 2

# Alembic check: no model change without a migration.
ALEMBIC_CHECK = """\
from alembic import command
from arpent.appdb import db
command.check(db.alembic_config(db.database_url()))
"""

# What needs a real ClickHouse server (ARPENT_TEST_CLICKHOUSE_URL).
CLICKHOUSE_TESTS = ("tests/test_clickhouse_load.py", "tests/test_clickhouse_cells.py")

# Pinned by digest, as every image CI runs; one line each, so that
# tests/test_config_files.py sees the digest after the tag.
GITLEAKS = "ghcr.io/gitleaks/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f"
ACTIONLINT = "rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667"
HADOLINT = "hadolint/hadolint:v2.16.1@sha256:e34c5043282e5d76212d5aff8e0cf002fb9348d6ccf19bd487b4a4675a16ff6d"
DOCKERFILES = ("deploy/Dockerfile", ".devcontainer/Dockerfile", ".devcontainer/coder/Dockerfile")

NODE_HINT = "install Node 22 (the version CI uses)"


class StepFailed(Exception):
    """A check failed, or could not run: the message says which and why."""


@dataclass(frozen=True)
class Step:
    check: str  # the job's `name:` in ci.yml, i.e. the status check `main` requires
    needs: str  # what the step needs beyond the Python dev dependencies
    run: Callable[[], None]


# --- Running commands ------------------------------------------------------------------------

def run(cmd: Sequence[object], *, cwd: Path | None = None, env: Mapping[str, str] | None = None,
        stdin: IO[bytes] | None = None, quiet: bool = False, label: str | None = None) -> None:
    """Run a command from the root of the checkout; a non-zero exit fails the step."""
    args = [str(part) for part in cmd]
    shown = label or " ".join([Path(args[0]).stem, *args[1:]])
    print(f"$ {shown}", flush=True)
    code = subprocess.call(args, cwd=cwd or ROOT, env=env, stdin=stdin,
                           stdout=subprocess.DEVNULL if quiet else None)
    if code != 0:
        raise StepFailed(f"`{shown}` exited with code {code}")


def tool(name: str, hint: str) -> str:
    """The path of a program the step needs."""
    path = shutil.which(name)
    if path is None:
        raise StepFailed(f"{name} not found: {hint}")
    return path


def need_modules(*names: str) -> None:
    """Fail unless this interpreter can import each module."""
    missing = [name for name in names if importlib.util.find_spec(name) is None]
    if missing:
        raise StepFailed(f"not installed for {PYTHON}: {', '.join(missing)} "
                         "(pip install -r requirements-dev.lock)")


def docker() -> str:
    """The docker CLI, once its daemon answers."""
    exe = tool("docker", "this step runs pinned images; install Docker (Docker Desktop on Windows)")
    if subprocess.run([exe, "info"], capture_output=True).returncode != 0:
        raise StepFailed("the Docker daemon does not answer (`docker info` failed): start it")
    return exe


def need_node_modules() -> None:
    if not (ROOT / "frontend" / "node_modules").is_dir():
        raise StepFailed("frontend/node_modules is missing: run `npm ci` in frontend/ first")


def need_front_build() -> None:
    if not (ROOT / "arpent" / "api" / "static" / "index.html").is_file():
        raise StepFailed("arpent/api/static holds no build of the front: run the test-front step "
                         "first (in CI its build reaches this job as the frontend-dist artifact)")


def need_chromium() -> None:
    """The browser Playwright launches: PW_CHROMIUM_PATH, or its own download."""
    custom = os.environ.get("PW_CHROMIUM_PATH")
    if custom:
        if not Path(custom).is_file():
            raise StepFailed(f"PW_CHROMIUM_PATH={custom} is not a file")
        warn_chromium_version(custom)
        return
    node = tool("node", NODE_HINT)
    found = subprocess.run(
        [node, "-e", "process.stdout.write(require('@playwright/test').chromium.executablePath())"],
        cwd=ROOT / "frontend", capture_output=True, text=True)
    path = found.stdout.strip()
    if found.returncode != 0 or not path or not Path(path).is_file():
        raise StepFailed("no Chromium for Playwright: run `npx playwright install --with-deps "
                         "chromium` in frontend/, or set PW_CHROMIUM_PATH")


def expected_chromium() -> str | None:
    """The Chromium version the installed Playwright was built for (and CI installs)."""
    browsers = ROOT / "frontend" / "node_modules" / "playwright-core" / "browsers.json"
    try:
        entries = json.loads(browsers.read_text(encoding="utf-8"))["browsers"]
        return next(entry["browserVersion"] for entry in entries if entry["name"] == "chromium")
    except (OSError, ValueError, LookupError, TypeError, StopIteration):
        return None


def chromium_version(path: str) -> str | None:
    """What `<path> --version` says, e.g. 158.0.8127.88 for `Google Chrome for Testing 158.0.8127.88`."""
    try:
        said = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"\b\d+\.\d+\.\d+\.\d+\b", said)
    return found.group() if found else None


def warn_chromium_version(path: str) -> None:
    """Say so when PW_CHROMIUM_PATH is not the Chromium Playwright expects: the
    visual baselines are taken with that one, and another version draws fonts
    differently. A warning only; nothing when either version is unknown."""
    expected = expected_chromium()
    actual = chromium_version(path) if expected else None
    if actual and actual != expected:
        print(f"warning: PW_CHROMIUM_PATH is Chromium {actual}, but this Playwright expects "
              f"{expected} (the one CI installs): the visual screenshots will probably differ "
              "from their baselines. `npx playwright install chromium` in frontend/ fetches "
              "the expected one; unset PW_CHROMIUM_PATH to use it.", flush=True)


def need_full_clone() -> None:
    """gitleaks reads the history through .git, inside a container."""
    if (ROOT / ".git").is_file():
        raise StepFailed("this checkout is a git worktree: its .git names a directory the "
                         "gitleaks container cannot see; run this step from a full clone")


def summary(line: str) -> None:
    """Print a result, and add it to the run's summary page in CI."""
    print(line, flush=True)
    page = os.environ.get("GITHUB_STEP_SUMMARY")
    if page:
        with open(page, "a", encoding="utf-8") as out:
            out.write(line + "\n")


def python_coverage(xml_report: Path) -> str:
    root = ET.parse(xml_report).getroot()
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return (f"### Couverture Python {version} : "
            f"{float(root.attrib['line-rate']) * 100:.1f} % des lignes, "
            f"{float(root.attrib['branch-rate']) * 100:.1f} % des branches")


def front_coverage(json_summary: Path) -> str:
    total = json.loads(json_summary.read_text(encoding="utf-8"))["total"]
    return (f"### Couverture front : {total['lines']['pct']} % des lignes, "
            f"{total['branches']['pct']} % des branches")


# --- The wheel and its smoke test ------------------------------------------------------------

def wheel_problems(names: Iterable[str]) -> list[str]:
    """What the wheel lacks among the files both UIs need."""
    shipped = set(names)
    problems = [f"missing {name}" for name in WHEEL_MUST_SHIP if name not in shipped]
    if not any(n.startswith("arpent/api/static/assets/") and n.endswith(".js") for n in shipped):
        problems.append("no JS bundle in arpent/api/static/assets/")
    return problems


def venv_program(venv: Path, name: str) -> Path:
    if os.name == "nt":
        return venv / "Scripts" / f"{name}.exe"
    return venv / "bin" / name


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def smoke_env(environ: Mapping[str, str], home: Path, port: int) -> dict[str, str]:
    """The smoke server's environment: a home of its own and none of the
    ARPENT_/LBC_ settings around, so it never opens a real app database."""
    env = {k: v for k, v in environ.items() if not k.startswith(("ARPENT_", "LBC_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), ARPENT_API_PORT=str(port))
    return env


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Answers as they come, as curl without -L: a redirect is no 200."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


def fetch(url: str, timeout: float = 5.0) -> tuple[int, str]:
    """Status and body of a GET, straight to the server (no proxy)."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(url, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def probe_problems(get: Callable[[str], tuple[int, str]]) -> list[str]:
    """The probes whose answer is not the expected one."""
    problems = []
    for path, status, text in SMOKE_PROBES:
        got, body = get(path)
        if got != status:
            problems.append(f"GET {path}: HTTP {got}, expected {status}")
        elif text is not None and text not in body:
            problems.append(f"GET {path}: {text} not in the response")
    return problems


def wait_until_up(server: subprocess.Popen[bytes], url: str, tries: int = 30,
                  pause: float = 1.0) -> None:
    for _ in range(tries):
        if server.poll() is not None:
            raise StepFailed(f"the server exited with code {server.returncode} before answering")
        try:
            if fetch(url, timeout=2)[0] == 200:
                return
        except OSError:
            pass  # not listening yet
        time.sleep(pause)
    raise StepFailed(f"no 200 from {url} after {tries} tries")


def stop(server: subprocess.Popen[bytes], grace: float = 10.0) -> None:
    """Ask the server to stop; kill it if it is still there after `grace` seconds."""
    if server.poll() is None:
        if os.name == "nt":
            # The console-script launcher runs Python as a child: end the tree.
            subprocess.call(["taskkill", "/F", "/T", "/PID", str(server.pid)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            server.terminate()
    try:
        server.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()


def serve_and_probe(cmd: Sequence[object], *, cwd: Path, env: Mapping[str, str],
                    base: str) -> list[str]:
    """Start a server, wait for its /healthz, probe it, stop it."""
    args = [str(part) for part in cmd]
    print(f"$ {' '.join(args)}  (on {base})", flush=True)
    server = subprocess.Popen(args, cwd=cwd, env=env)
    try:
        wait_until_up(server, base + "/healthz")
        return probe_problems(lambda path: fetch(base + path))
    finally:
        stop(server)


def smoke(wheel: Path, work: Path) -> None:
    """The installed wheel, not the source tree, boots and serves the probes
    and the SPA, and refuses data without a session."""
    venv = work / "smoke"
    run([PYTHON, "-m", "venv", venv])
    run([venv_program(venv, "python"), "-m", "pip", "install", "-q", wheel])
    home = work / "home"
    home.mkdir()
    port = free_port()
    problems = serve_and_probe([venv_program(venv, "arpent-api")], cwd=work,
                               env=smoke_env(os.environ, home, port),
                               base=f"http://127.0.0.1:{port}")
    if problems:
        raise StepFailed("smoke test of the installed wheel: " + "; ".join(problems))


# --- The steps, one per required job ---------------------------------------------------------

def step_lint_py() -> None:
    need_modules("ruff", "mypy", "bandit")
    # `ruff format` is deliberately not enforced: the lint config is a
    # bug-catcher, and a repo-wide reformat would drown real findings.
    run([PYTHON, "-m", "ruff", "check", "."])
    run([PYTHON, "-m", "mypy", *WEB_PACKAGES])
    run([PYTHON, "-m", "bandit", "-q", "-c", "pyproject.toml", "-r", *WEB_PACKAGES])


def step_test_py() -> None:
    need_modules("pytest", "pytest_cov", "pytest_benchmark", "coverage")
    # Includes the schemathesis fuzz pass (25 examples per operation) and the
    # contract snapshots; benchmarks run once as plain tests here and for
    # real in the `benchmark` job.
    run([PYTHON, "-m", "pytest", "-q", "--cov", "--cov-report=term", "--cov-report=xml",
         "--benchmark-disable"])
    run([PYTHON, "-m", "coverage", "report", "--fail-under=60"], quiet=True)
    run([PYTHON, "-m", "coverage", "report", f"--include={STRICT_COVERAGE}", "--fail-under=90"])
    summary(python_coverage(ROOT / "coverage.xml"))


def step_test_front() -> None:
    npm = tool("npm", NODE_HINT)
    git = tool("git", "the contract check compares the generated client with git's copy")
    need_node_modules()
    front = ROOT / "frontend"
    # Contract: the TS client is generated from the OpenAPI snapshot the
    # backend tests pin (tests/contracts/openapi.json). A diff here means
    # one side changed without the other.
    run([npm, "run", "gen:api"], cwd=front)
    run([git, "diff", "--exit-code", "--", "src/api/schema.d.ts"], cwd=front)
    run([npm, "run", "format:check"], cwd=front)
    run([npm, "run", "lint"], cwd=front)
    run([npm, "run", "typecheck"], cwd=front)
    run([npm, "run", "coverage"], cwd=front)
    summary(front_coverage(front / "coverage" / "coverage-summary.json"))
    run([npm, "run", "build"], cwd=front)


def step_build() -> None:
    need_front_build()
    with tempfile.TemporaryDirectory(prefix="arpent-verify-") as tmp:
        work = Path(tmp)
        run([PYTHON, "-m", "pip", "wheel", "--no-deps", "-w", work / "dist", "."])
        (wheel,) = (work / "dist").glob("*.whl")
        with zipfile.ZipFile(wheel) as archive:
            problems = wheel_problems(archive.namelist())
        if problems:
            raise StepFailed("the wheel does not ship both UIs: " + "; ".join(problems))
        print(f"{wheel.name} ships both UIs", flush=True)
        smoke(wheel, work)


def step_integration() -> None:
    url = os.environ.get("ARPENT_TEST_POSTGRES_URL")
    if not url:
        raise StepFailed("ARPENT_TEST_POSTGRES_URL is not set: point it at an empty, throwaway "
                         "Postgres 16 database (docs/TESTING.md starts one in Docker)")
    if not os.environ.get("ARPENT_TEST_CLICKHOUSE_URL"):
        raise StepFailed("ARPENT_TEST_CLICKHOUSE_URL is not set: point it at a throwaway "
                         "ClickHouse 25.8 server (docs/TESTING.md starts one in Docker)")
    need_modules("pytest", "psycopg", "alembic")
    run([PYTHON, "-m", "pytest", "-q", "tests/test_appdb.py", "-k", "postgres", "-rs"])
    # Migrated to head, then compared with the models: on the test database,
    # whatever ARPENT_APP_DB_URL says around.
    env = {**os.environ, "ARPENT_APP_DB_URL": url}
    run([PYTHON, "-c", "from arpent.appdb import db; db.upgrade(db.database_url())"], env=env)
    run([PYTHON, "-c", ALEMBIC_CHECK], env=env, label="python -c <alembic check>")
    # The queries ported to ClickHouse, against a real server: what they load
    # and the rows they return, compared with DuckDB's. Without the variable
    # these tests are skipped; here it is set, and -rs would name any that is.
    run([PYTHON, "-m", "pytest", "-q", *CLICKHOUSE_TESTS, "-rs"])


def step_e2e() -> None:
    npx = tool("npx", NODE_HINT)
    need_node_modules()
    need_front_build()
    need_chromium()
    # The server is e2e/server.py over the generated demo world, run by this
    # interpreter: real API, real SQL, photos generated locally, nothing
    # leaves the machine. `--update-snapshots=none`: a missing visual
    # baseline fails the run instead of being written quietly.
    env = dict(os.environ)
    env.setdefault("ARPENT_E2E_PYTHON", PYTHON)
    # A port of its own: outside CI, Playwright reuses whatever answers on
    # its port (8010), another checkout's demo server included.
    env.setdefault("E2E_PORT", str(free_port()))
    run([npx, "playwright", "test", "--update-snapshots=none", f"--workers={E2E_WORKERS}"],
        cwd=ROOT / "frontend", env=env)


def step_security() -> None:
    exe = docker()
    npm = tool("npm", NODE_HINT)
    need_modules("pip_audit")
    need_full_clone()
    run([PYTHON, "-m", "pip_audit", "-r", "requirements-dev.lock", "--progress-spinner", "off"])
    run([PYTHON, "-m", "pip_audit", "-r", "deploy/requirements.lock", "--progress-spinner", "off"])
    # Every front dependency, dev tools included: they run on the developer's
    # machine and in CI.
    run([npm, "audit", "--audit-level=high"], cwd=ROOT / "frontend")
    # Secrets in the whole history (CI checks out with fetch-depth: 0).
    run([exe, "run", "--rm", "-v", f"{ROOT}:/repo", GITLEAKS,
         "detect", "--source", "/repo", "--redact", "--no-banner", "--verbose"])


def step_lint_workflows() -> None:
    exe = docker()
    run([exe, "run", "--rm", "-v", f"{ROOT}:/repo", "-w", "/repo", ACTIONLINT, "-color"])
    for dockerfile in DOCKERFILES:
        with open(ROOT / dockerfile, "rb") as source:
            run([exe, "run", "--rm", "-i", HADOLINT, "hadolint", "-"], stdin=source,
                label=f"docker run --rm -i {HADOLINT} hadolint - < {dockerfile}")


STEPS: dict[str, Step] = {
    "lint-py": Step("Lint & static analysis (Python)",
                    "the Python dev dependencies", step_lint_py),
    "test-py": Step("Tests (Python ${{ matrix.python-version }})",
                    "the Python dev dependencies; CI runs it on 3.11, 3.12 and 3.13", step_test_py),
    "test-front": Step("Front (lint, types, tests, build)",
                       "Node 22, `npm ci` in frontend/, git", step_test_front),
    "build": Step("Wheel + smoke",
                  "the front built by test-front, network for pip", step_build),
    "integration": Step("Integration (Postgres)",
                        "ARPENT_TEST_POSTGRES_URL: an empty Postgres 16 database; "
                        "ARPENT_TEST_CLICKHOUSE_URL: a throwaway ClickHouse 25.8 server", step_integration),
    "e2e": Step("E2E (Playwright, axe, visuel)",
                "the front built by test-front, `npm ci`, Chromium", step_e2e),
    "security": Step("Security audits",
                     "Docker, network, a full clone (not a git worktree)", step_security),
    "lint-workflows": Step("Lint workflows", "Docker", step_lint_workflows),
}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify.py", description="Run the checks CI requires on main.")
    parser.add_argument("steps", nargs="*", metavar="step",
                        help=f"steps to run (default: all): {', '.join(STEPS)}")
    parser.add_argument("--skip", action="append", default=[], metavar="step",
                        help="leave this step out, reported NOT RUN (repeatable)")
    parser.add_argument("--list", action="store_true", help="list the steps and what each needs")
    args = parser.parse_intermixed_args(argv)
    unknown = [name for name in [*args.steps, *args.skip] if name not in STEPS]
    if unknown:
        parser.error(f"unknown step: {', '.join(unknown)} (steps: {', '.join(STEPS)})")
    if set(args.steps) & set(args.skip):
        parser.error("a step cannot be both asked for and skipped")
    if args.list:
        for name, step in STEPS.items():
            print(f"{name:<15} {step.check}\n{'':<15} needs: {step.needs}")
        return 0

    results: list[tuple[str, str, str]] = []
    failed = False
    for name, step in STEPS.items():
        if args.steps and name not in args.steps:
            continue
        if name in args.skip:
            results.append((name, "NOT RUN", "--skip"))
        elif failed:
            results.append((name, "NOT RUN", "stopped at the failure above"))
        else:
            print(f"\n==> {name} ({step.check})", flush=True)
            started = time.monotonic()
            try:
                step.run()
            except StepFailed as error:
                print(f"FAILED: {error}", flush=True)
                failed = True
                results.append((name, "FAILED", str(error)))
            else:
                results.append((name, "ok", f"{time.monotonic() - started:.0f} s"))

    print("\nverify.py")
    for name, status, note in results:
        print(f"  {status:<8} {name:<15} {note}")
    not_run = [name for name, status, _ in results if status == "NOT RUN"]
    if failed:
        print("FAILED")
    elif not_run:
        print(f"passed, but NOT RUN: {', '.join(not_run)}")
    else:
        print("all passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
