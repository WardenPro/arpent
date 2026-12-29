"""`scripts/verify.py` is what CI runs: one step per required job of ci.yml.

The required checks are set on GitHub (the ruleset on `main`); `verify.STEPS`
names the jobs behind them, with their check names. Read against the real
ci.yml, the first tests keep the two in step. The others pin how the runner
behaves: in order, stopping at the first failure, never leaving a step out
unless told to, and failing (not passing) when a tool is missing.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import importlib.util
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import tomllib
import types
import venv
import zipfile
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from arpent.api import main as api_main, spa

ROOT = Path(__file__).resolve().parent.parent
FRONT = ROOT / "frontend"
NPM_SCRIPTS = json.loads((FRONT / "package.json").read_text(encoding="utf-8"))["scripts"]


def _load_verify():
    # Under the name mutmut gives the module of scripts/verify.py.
    spec = importlib.util.spec_from_file_location("scripts.verify", ROOT / "scripts" / "verify.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


verify = _load_verify()


# --- verify.py and ci.yml -------------------------------------------------------------------

def _ci_jobs() -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def _verify_runs(job: dict) -> list[str]:
    """Every `run:` of the job that mentions verify.py, as written."""
    return [step["run"].strip() for step in job.get("steps", []) if "verify.py" in step.get("run", "")]


def test_each_step_is_run_by_the_required_job_of_the_same_id():
    jobs = _ci_jobs()
    for name, step in verify.STEPS.items():
        assert name in jobs, f"ci.yml has no job `{name}`"
        # The job's name is the status check the ruleset on `main` requires.
        assert jobs[name]["name"] == step.check, name
        assert _verify_runs(jobs[name]) == [f"python scripts/verify.py {name}"], name


def test_ci_runs_verify_only_for_the_jobs_own_step():
    calls = {job_id: _verify_runs(job) for job_id, job in _ci_jobs().items()}
    for job_id, runs in calls.items():
        for run in runs:
            assert job_id in verify.STEPS, f"{job_id} runs verify.py but is no step of it"
            assert run == f"python scripts/verify.py {job_id}", (job_id, run)
    # Guards the scan itself: one that finds nothing passes the loop above.
    assert sum(map(len, calls.values())) == len(verify.STEPS)


@pytest.mark.parametrize(("job_id", "language"), [("mutation-diff", "python"), ("mutation-diff-front", "front")])
def test_the_mutation_shards_are_those_of_the_plan(job_id, language):
    jobs = _ci_jobs()
    plan, job = jobs["mutation-plan"], jobs[job_id]
    assert plan["if"] == "github.event_name == 'pull_request'"
    assert plan["outputs"][language] == f"${{{{ steps.{language}.outputs.shards }}}}"
    (planning,) = [step for step in plan["steps"] if step.get("id") == language]
    assert planning["run"].endswith('"$BASE_SHA" --plan')
    # Nothing to mutate, no machine; otherwise one for each shard, whatever the others say.
    shards = f"needs.mutation-plan.outputs.{language}"
    assert (job["needs"], job["if"]) == ("mutation-plan", f"{shards} != '[]'")
    assert job["strategy"] == {"fail-fast": False, "matrix": {"shard": f"${{{{ fromJSON({shards}) }}}}"}}
    # Each shard cuts the diff the plan measured, and tests its own part of it.
    (base,) = {step["run"] for step in [*plan["steps"], *job["steps"]] if step.get("name") == "Base of the diff"}
    assert "git rev-parse HEAD^1" in base
    assert "continue-on-error" not in job
    # A skipped job shows an expression as it is written; GitHub adds the shard itself.
    assert "${{" not in job["name"]
    mutation = job["steps"][-1]
    assert mutation["env"] == {"SHARD": "${{ matrix.shard }}"}
    assert '"$BASE_SHA" --shard "$SHARD"' in mutation["run"]
    # Its own limit comes before the job's, which would cancel it without a report.
    (limit,) = re.findall(r"--time-limit (\d+)|timeout --kill-after=1m (\d+)m", mutation["run"])
    assert int("".join(limit)) + 5 <= job["timeout-minutes"]


def test_the_visual_snapshots_workflow_renders_like_the_e2e_job():
    # visual-snapshots.yml commits the baselines the e2e job compares against:
    # same machine, same workers, or the files it writes fail that job.
    text = (ROOT / ".github" / "workflows" / "visual-snapshots.yml").read_text(encoding="utf-8")
    workflow = yaml.safe_load(text)
    (job,) = workflow["jobs"].values()
    e2e = _ci_jobs()["e2e"]

    def setup(steps: list[dict]) -> list[dict]:
        """How the machine is prepared: the actions and the installs, as written."""
        kept = []
        for step in steps:
            action = step.get("uses", "").split("@")[0]
            if action in {"actions/setup-python", "actions/setup-node"}:
                kept.append({"uses": step["uses"], "with": step["with"]})
            elif "pip install" in step.get("run", "") or step.get("run", "").startswith(("npm ci", "npx playwright install")):
                kept.append({"run": step["run"], "working-directory": step.get("working-directory")})
        return kept

    assert len(setup(e2e["steps"])) == 5
    assert setup(job["steps"]) == setup(e2e["steps"])
    assert job["runs-on"] == e2e["runs-on"]
    # The build the e2e job downloads (frontend-dist) is made here.
    assert {"name": "Build the front", "working-directory": "frontend", "run": "npm run build"} in job["steps"]
    (playwright,) = [step for step in job["steps"] if "playwright test" in step.get("run", "")]
    assert playwright["run"] == ("npx playwright test e2e/visual.spec.ts --update-snapshots=changed "
                                 f"--workers={verify.E2E_WORKERS}")
    assert (ROOT / "frontend" / "e2e" / "visual.spec.ts").is_file()
    assert playwright["env"] == {"ARPENT_E2E_PYTHON": "python"}
    # Started by hand only (`on` is YAML's True), and the one write permission
    # is the job's, to push the files.
    assert workflow[True] == {"workflow_dispatch": None}
    assert workflow["permissions"] == {"contents": "read"}
    assert job["permissions"] == {"contents": "write", "actions": "write"}
    # A push made with GITHUB_TOKEN starts no workflow: the job starts ci.yml
    # on the branch itself, only when it pushed, and ci.yml can be started so.
    (start,) = [step for step in job["steps"] if "dispatches" in step.get("run", "")]
    assert job["steps"][-1] is start
    assert 'gh api -X POST "repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/dispatches" -f "ref=$GITHUB_REF_NAME"' in start["run"]
    assert start["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert start["if"] == "steps.commit.outputs.pushed == 'true'"
    (commit,) = [step for step in job["steps"] if step.get("id") == "commit"]
    assert commit["run"].rstrip().endswith('echo "pushed=true" >> "$GITHUB_OUTPUT"')
    ci = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert "workflow_dispatch" in ci[True]
    # Outside a pull request, no job may read the pull request's payload.
    for job_id, ci_job in ci["jobs"].items():
        if "github.event.pull_request" in yaml.safe_dump(ci_job):
            assert ci_job.get("if") == "github.event_name == 'pull_request'", job_id
    # `main` is refused before anything is checked out.
    assert "Refuse main" == job["steps"][0]["name"]
    assert '[ "$GITHUB_REF_NAME" = main ]' in job["steps"][0]["run"]


def test_a_step_comes_after_the_steps_whose_output_it_uses():
    jobs, order = _ci_jobs(), list(verify.STEPS)
    needed = 0
    for name in order:
        needs = jobs[name].get("needs", [])
        for need in [needs] if isinstance(needs, str) else needs:
            assert need in order[: order.index(name)], f"{name} needs {need}, which runs after it"
            needed += 1
    assert needed, "no required job needs another: the check above saw nothing"


# --- Output into a pipe, as in CI ------------------------------------------------------------

# Loads verify.py (argv[1]) in a fresh interpreter, whose stdout is a pipe:
# block-buffered, as on a CI runner, while the children write to it directly.
PIPED = r'''
import importlib.util, os, subprocess, sys
spec = importlib.util.spec_from_file_location("scripts.verify", sys.argv[1])
verify = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = verify
spec.loader.exec_module(verify)
CHILD = [sys.executable, "-c", "print('from the ' + 'child')"]
'''


def _piped(cwd: Path, code: str, *args: str) -> str:
    done = subprocess.run([sys.executable, "-c", PIPED + code, str(ROOT / "scripts" / "verify.py"), *args],
                          cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
    assert done.returncode == 0, done.stdout
    return done.stdout


def _in_order(text: str, *markers: str) -> None:
    at = 0
    for marker in markers:
        found = text.find(marker, at)
        assert found >= 0, f"{marker!r} missing or out of order in:\n{text}"
        at = found + len(marker)


# --- The runner ------------------------------------------------------------------------------

def _fake_steps(monkeypatch, **outcomes):
    """Steps that pass (None) or fail with the given message; returns those run."""
    ran: list[str] = []

    def make(name, failure):
        def run():
            ran.append(name)
            if failure:
                raise verify.StepFailed(failure)
        return verify.Step(check=f"check {name}", needs=f"needs {name}", run=run)

    monkeypatch.setattr(verify, "STEPS", {name: make(name, f) for name, f in outcomes.items()})
    return ran


def test_runs_every_step_in_order(monkeypatch, capsys):
    ran = _fake_steps(monkeypatch, a=None, b=None, c=None)
    assert verify.main([]) == 0
    assert ran == ["a", "b", "c"]
    out = capsys.readouterr().out
    assert "\n==> b (check b)\n" in out
    # The time each step took, in seconds.
    assert re.search(r"^  ok +b +0 s$", out, re.M)
    assert out.rstrip().endswith("\nall passed")


def test_stops_at_the_first_failure_and_names_what_did_not_run(monkeypatch, capsys):
    ran = _fake_steps(monkeypatch, a=None, b="the floor is 90 %", c=None)
    assert verify.main([]) == 1
    assert ran == ["a", "b"]
    out = capsys.readouterr().out
    assert "\nFAILED: the floor is 90 %\n" in out
    assert "\nverify.py\n" in out
    assert re.search(r"^  FAILED +b +the floor is 90 %$", out, re.M)
    assert re.search(r"^  NOT RUN +c +stopped at the failure above$", out, re.M)
    assert out.rstrip().endswith("\nFAILED")


def test_each_step_is_announced_before_it_runs(monkeypatch, capsys, tmp_path):
    _fake_steps(monkeypatch, a=None)
    verify.main([])
    assert "==> a (check a)" in capsys.readouterr().out
    # Into a pipe, the header still comes before what the step's commands print.
    out = _piped(tmp_path, """
verify.STEPS = {"only": verify.Step("check only", "", lambda: subprocess.call(CHILD))}
verify.main([])
""")
    _in_order(out, "==> only (check only)", "from the child")


def test_named_steps_run_alone_and_in_ci_order(monkeypatch):
    ran = _fake_steps(monkeypatch, a=None, b=None, c=None)
    assert verify.main(["c", "a"]) == 0
    assert ran == ["a", "c"]


def test_a_skipped_step_is_reported_not_run(monkeypatch, capsys):
    ran = _fake_steps(monkeypatch, a=None, b=None, c=None)
    assert verify.main(["--skip", "b"]) == 0
    assert ran == ["a", "c"]
    out = capsys.readouterr().out
    assert re.search(r"NOT RUN +b +--skip", out)
    assert "all passed" not in out
    assert out.rstrip().endswith("NOT RUN: b")


def test_every_skip_counts(monkeypatch, capsys):
    ran = _fake_steps(monkeypatch, a=None, b=None, c=None)
    assert verify.main(["--skip", "b", "--skip", "c"]) == 0
    assert ran == ["a"]
    assert capsys.readouterr().out.rstrip().endswith("\npassed, but NOT RUN: b, c")


@pytest.mark.parametrize(("argv", "message"), [
    (["nope", "nada"], "unknown step: nope, nada (steps: a, b)"),
    (["--skip", "nope"], "unknown step: nope (steps: a, b)"),
    (["a", "--skip", "a"], "a step cannot be both asked for and skipped"),
])
def test_usage_errors_run_nothing(monkeypatch, capsys, argv, message):
    ran = _fake_steps(monkeypatch, a=None, b=None)
    with pytest.raises(SystemExit) as stop:
        verify.main(argv)
    assert stop.value.code == 2
    assert ran == []
    assert message in capsys.readouterr().err


def test_list_shows_each_step_with_its_check_and_needs(monkeypatch, capsys):
    ran = _fake_steps(monkeypatch, a=None, b=None)
    assert verify.main(["--list"]) == 0
    assert ran == []
    out = capsys.readouterr().out
    for name in ("a", "b"):
        # The needs line sits under the check, past the column of names.
        assert f"{name:<15} check {name}\n{' ' * 16}needs: needs {name}\n" in out


def test_run_starts_at_the_root_and_fails_on_a_non_zero_exit(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    verify.run([sys.executable, "-c", "import pathlib; assert pathlib.Path('pyproject.toml').is_file()"])
    with pytest.raises(verify.StepFailed, match="exited with code 3"):
        verify.run([sys.executable, "-c", "raise SystemExit(3)"])


def test_run_shows_the_command_before_its_output(capsys, tmp_path):
    verify.run([sys.executable, "-c", "pass"])
    assert capsys.readouterr().out == f"$ {Path(sys.executable).stem} -c pass\n"
    verify.run([sys.executable, "-c", "pass"], label="python -c <nothing>")
    assert capsys.readouterr().out == "$ python -c <nothing>\n"
    _in_order(_piped(tmp_path, "verify.run(CHILD)"), "$ ", "from the child")


def test_run_quiet_hides_the_output(capfd):
    verify.run([sys.executable, "-c", "print('no' + 'ise')"], quiet=True)
    assert "noise" not in capfd.readouterr().out
    verify.run([sys.executable, "-c", "print('no' + 'ise')"])
    assert "noise" in capfd.readouterr().out


def test_run_passes_the_environment_and_the_input(tmp_path):
    verify.run([sys.executable, "-c", "import os, sys; sys.exit(os.environ['VERIFY_PROBE'] != 'yes')"],
               env={**os.environ, "VERIFY_PROBE": "yes"})
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_bytes(b"FROM scratch\n")
    with open(dockerfile, "rb") as source:
        verify.run([sys.executable, "-c", "import sys; sys.exit(sys.stdin.read() != 'FROM scratch\\n')"],
                   stdin=source)


def test_summary_goes_to_the_run_page_in_ci(monkeypatch, tmp_path, capsys):
    page = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))
    verify.summary("one")
    verify.summary("two")
    assert page.read_text(encoding="utf-8") == "one\ntwo\n"
    monkeypatch.delenv("GITHUB_STEP_SUMMARY")
    verify.summary("three")
    assert "three" in capsys.readouterr().out
    assert "three" not in page.read_text(encoding="utf-8")
    # Into a pipe, the line is out before anything else writes there.
    _in_order(_piped(tmp_path, "verify.summary('### the line'); subprocess.call(CHILD)"),
              "### the line", "from the child")


def test_coverage_lines(tmp_path):
    xml = tmp_path / "coverage.xml"
    xml.write_text('<coverage line-rate="0.8123" branch-rate="0.705"/>', encoding="utf-8")
    # Titled with the interpreter's version: each Python of the matrix writes its own.
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    assert verify.python_coverage(xml) == f"### Couverture Python {version} : 81.2 % des lignes, 70.5 % des branches"
    summary = tmp_path / "coverage-summary.json"
    summary.write_text('{"total": {"lines": {"pct": 85.3}, "branches": {"pct": 71}}}', encoding="utf-8")
    assert verify.front_coverage(summary) == "### Couverture front : 85.3 % des lignes, 71 % des branches"


# --- A missing tool fails the step, before it starts -----------------------------------------

@pytest.fixture
def commands(monkeypatch):
    """Record the commands instead of running them: (argv, keyword arguments)."""
    ran: list[tuple[list[str], dict]] = []
    monkeypatch.setattr(verify, "run", lambda cmd, **kw: ran.append(([str(c) for c in cmd], kw)))
    return ran


@pytest.fixture
def tree(monkeypatch, tmp_path):
    """An empty checkout as verify's root, with every program on the PATH."""
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(verify.shutil, "which", lambda program: program)
    return tmp_path


def _front_ready(root: Path) -> None:
    (root / "frontend" / "node_modules").mkdir(parents=True)
    static = root / "arpent" / "api" / "static"
    static.mkdir(parents=True)
    (static / "index.html").write_text("<div id=\"root\"></div>", encoding="utf-8")


def _program(directory: Path, name: str, source: str) -> Path:
    """An executable `name` that runs `source` with this interpreter."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        script = directory / f"{name}.py"
        script.write_text(source, encoding="utf-8")
        launcher = directory / f"{name}.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
        return launcher
    launcher = directory / name
    launcher.write_text(f"#!{sys.executable}\n{source}", encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


# `docker info` as the CLI runs it: a report on stdout, exit 1 when no daemon answers.
FAKE_DOCKER = """
import os, sys
if sys.argv[1:] != ["info"]:
    sys.exit(64)
print("Server Version: fake")
sys.exit(1 if os.environ.get("FAKE_DOCKER_DOWN") else 0)
"""


@pytest.fixture
def fake_docker(monkeypatch, tmp_path):
    docker = str(_program(tmp_path / "bin", "docker", FAKE_DOCKER))
    monkeypatch.setattr(verify.shutil, "which", lambda program: docker if program == "docker" else program)
    return docker


@pytest.mark.parametrize("name", ["security", "lint-workflows"])
def test_no_docker_fails_the_step_before_it_starts(monkeypatch, commands, name):
    monkeypatch.setattr(verify.shutil, "which", lambda program: None if program == "docker" else program)
    with pytest.raises(verify.StepFailed, match=r"docker not found: .*install Docker \(Docker Desktop"):
        verify.STEPS[name].run()
    assert commands == []


def test_docker_is_ready_once_its_daemon_answers(fake_docker, capfd):
    assert verify.docker() == fake_docker
    # Its report stays out of the log.
    assert "Server Version" not in capfd.readouterr().out


def test_docker_without_its_daemon_fails_the_step(monkeypatch, fake_docker, commands):
    monkeypatch.setenv("FAKE_DOCKER_DOWN", "1")
    with pytest.raises(verify.StepFailed, match=r"the Docker daemon does not answer .*start it"):
        verify.STEPS["lint-workflows"].run()
    assert commands == []


def test_gitleaks_refuses_a_worktree(monkeypatch, tree, commands):
    # In a git worktree, .git is a file naming a directory the container cannot see.
    (tree / ".git").write_text("gitdir: /elsewhere/.git/worktrees/x\n", encoding="utf-8")
    monkeypatch.setattr(verify, "docker", lambda: "docker")
    with pytest.raises(verify.StepFailed, match="worktree.*run this step from a full clone"):
        verify.STEPS["security"].run()
    assert commands == []


def test_a_missing_python_tool_fails_the_step(monkeypatch, commands):
    real = importlib.util.find_spec
    monkeypatch.setattr(verify.importlib.util, "find_spec",
                        lambda name, *a: None if name in ("ruff", "mypy") else real(name, *a))
    with pytest.raises(verify.StepFailed,
                       match=r"not installed .*: ruff, mypy \(pip install -r requirements-dev\.lock\)"):
        verify.STEPS["lint-py"].run()
    assert commands == []


def test_the_front_needs_its_node_modules(tree, commands):
    with pytest.raises(verify.StepFailed, match="frontend/node_modules is missing: run `npm ci`"):
        verify.STEPS["test-front"].run()
    assert commands == []


@pytest.mark.parametrize("name", ["build", "e2e"])
def test_wheel_and_browser_tests_need_the_built_front(tree, commands, name):
    (tree / "frontend" / "node_modules").mkdir(parents=True)
    with pytest.raises(verify.StepFailed, match="run the test-front step first .*the frontend-dist artifact"):
        verify.STEPS[name].run()
    assert commands == []


def test_browser_tests_need_the_chromium_named(monkeypatch, tree, commands):
    _front_ready(tree)
    monkeypatch.setenv("PW_CHROMIUM_PATH", str(tree / "no-chromium"))
    with pytest.raises(verify.StepFailed, match="PW_CHROMIUM_PATH"):
        verify.STEPS["e2e"].run()
    assert commands == []


# node -e <script>, for the one script verify runs: @playwright/test resolves
# from frontend/ only, and its Chromium is FAKE_CHROMIUM; FAKE_NODE_EXIT ends it badly.
FAKE_NODE = """
import os, sys
from pathlib import Path
if sys.argv[1] != "-e" or "require('@playwright/test').chromium.executablePath()" not in sys.argv[2]:
    sys.exit(9)
if not Path("node_modules", "@playwright", "test").is_dir():
    sys.exit("Cannot find module '@playwright/test'")
sys.stdout.write(os.environ["FAKE_CHROMIUM"])
sys.exit(int(os.environ.get("FAKE_NODE_EXIT", "0")))
"""


@pytest.fixture
def playwright(monkeypatch, tree):
    """Playwright installed in the fake checkout; returns its Chromium."""
    (tree / "frontend" / "node_modules" / "@playwright" / "test").mkdir(parents=True)
    node = str(_program(tree / "bin", "node", FAKE_NODE))
    monkeypatch.setattr(verify.shutil, "which", lambda program: node if program == "node" else program)
    monkeypatch.delenv("PW_CHROMIUM_PATH", raising=False)
    chromium = tree / "chrome"
    chromium.write_bytes(b"")
    monkeypatch.setenv("FAKE_CHROMIUM", str(chromium))
    return chromium


def test_the_chromium_playwright_downloaded_will_do(playwright):
    verify.need_chromium()


@pytest.mark.parametrize("change", ["no file there", "empty answer", "node fails"])
def test_browser_tests_need_a_chromium_playwright_finds(monkeypatch, playwright, change):
    if change == "no file there":
        playwright.unlink()
    elif change == "empty answer":
        monkeypatch.setenv("FAKE_CHROMIUM", "")
    else:
        monkeypatch.setenv("FAKE_NODE_EXIT", "1")  # its answer names a real file all the same
    with pytest.raises(verify.StepFailed) as failure:
        verify.need_chromium()
    for hint in ("no Chromium for Playwright", "`npx playwright install --with-deps chromium`",
                 "PW_CHROMIUM_PATH"):
        assert hint in str(failure.value)


def _playwright_expects(root: Path, version: str) -> None:
    """The browsers.json of an installed playwright-core, Chromium at `version`."""
    core = root / "frontend" / "node_modules" / "playwright-core"
    core.mkdir(parents=True, exist_ok=True)
    (core / "browsers.json").write_text(json.dumps({"browsers": [
        {"name": "chromium-headless-shell", "browserVersion": "1.0.0.0"},
        {"name": "chromium", "revision": "1259", "browserVersion": version},
    ]}), encoding="utf-8")


@pytest.fixture
def chromium_named(monkeypatch, tree):
    """PW_CHROMIUM_PATH as a program whose `--version` prints FAKE_CHROMIUM_SAYS."""
    chromium = _program(tree / "bin", "chrome", "import os, sys\n"
                        "assert sys.argv[1:] == ['--version']\n"
                        "print(os.environ['FAKE_CHROMIUM_SAYS'])\n")
    monkeypatch.setenv("PW_CHROMIUM_PATH", str(chromium))
    monkeypatch.setenv("FAKE_CHROMIUM_SAYS", "Google Chrome for Testing 158.0.8127.88 ")
    return chromium


def test_a_chromium_playwright_does_not_expect_is_named_up_front(tree, chromium_named, capsys):
    # Older Chromium draws fonts otherwise: the visual tests fail on pixels,
    # and only this says why. A warning, not a failure.
    _playwright_expects(tree, "160.0.8195.19")
    verify.need_chromium()
    said = capsys.readouterr().out
    assert said.startswith("warning: PW_CHROMIUM_PATH is Chromium 158.0.8127.88, ")
    assert "this Playwright expects 160.0.8195.19 " in said
    assert "the visual screenshots will probably differ" in said
    assert "`npx playwright install chromium`" in said


@pytest.mark.parametrize("change", [
    "same version", "no browsers.json", "not JSON", "no chromium entry", "no version said",
    "not a program"])
def test_no_warning_when_the_versions_match_or_one_is_unknown(
        monkeypatch, tree, chromium_named, capsys, change):
    _playwright_expects(tree, "160.0.8195.19")
    browsers = tree / "frontend" / "node_modules" / "playwright-core" / "browsers.json"
    if change == "same version":
        monkeypatch.setenv("FAKE_CHROMIUM_SAYS", "Google Chrome for Testing 160.0.8195.19")
    elif change == "no browsers.json":
        browsers.unlink()
    elif change == "not JSON":
        browsers.write_text("{", encoding="utf-8")
    elif change == "no chromium entry":
        browsers.write_text(json.dumps({"browsers": [{"name": "firefox", "browserVersion": "1"}]}),
                            encoding="utf-8")
    elif change == "no version said":
        monkeypatch.setenv("FAKE_CHROMIUM_SAYS", "Chromium, version unknown 160.0")
    else:
        empty = tree / "empty-chrome"
        empty.write_bytes(b"")
        monkeypatch.setenv("PW_CHROMIUM_PATH", str(empty))
    verify.need_chromium()
    assert capsys.readouterr().out == ""


def test_browser_tests_need_node(monkeypatch, tree):
    monkeypatch.delenv("PW_CHROMIUM_PATH", raising=False)
    monkeypatch.setattr(verify.shutil, "which", lambda program: None if program == "node" else program)
    with pytest.raises(verify.StepFailed, match="node not found: install Node 22"):
        verify.need_chromium()


def test_browser_tests_run_the_demo_server_with_this_interpreter(monkeypatch, tree, commands):
    _front_ready(tree)
    chromium = tree / "chromium"
    chromium.write_bytes(b"")
    monkeypatch.setenv("PW_CHROMIUM_PATH", str(chromium))
    monkeypatch.delenv("ARPENT_E2E_PYTHON", raising=False)
    verify.STEPS["e2e"].run()
    assert commands[-1][1]["env"]["ARPENT_E2E_PYTHON"] == sys.executable
    monkeypatch.setenv("ARPENT_E2E_PYTHON", "/opt/python")
    verify.STEPS["e2e"].run()
    assert commands[-1][1]["env"]["ARPENT_E2E_PYTHON"] == "/opt/python"


def test_browser_tests_get_a_demo_server_of_their_own(monkeypatch, tree, commands):
    # Outside CI, Playwright reuses whatever answers on its port: another
    # checkout's demo server on 8010 would be tested instead of this one.
    _front_ready(tree)
    chromium = tree / "chromium"
    chromium.write_bytes(b"")
    monkeypatch.setenv("PW_CHROMIUM_PATH", str(chromium))
    monkeypatch.delenv("E2E_PORT", raising=False)
    monkeypatch.setattr(verify, "free_port", lambda: 54321)
    verify.STEPS["e2e"].run()
    assert commands[-1][1]["env"]["E2E_PORT"] == "54321"
    monkeypatch.setenv("E2E_PORT", "8011")
    verify.STEPS["e2e"].run()
    assert commands[-1][1]["env"]["E2E_PORT"] == "8011"


def test_free_port_is_free():
    port = verify.free_port()
    assert port >= 1024  # one the system hands out, not a privileged one
    with socket.create_server(("127.0.0.1", port)):
        pass


def test_integration_needs_its_database(monkeypatch, commands):
    monkeypatch.delenv("ARPENT_TEST_POSTGRES_URL", raising=False)
    monkeypatch.setenv("ARPENT_TEST_REDIS_URL", "redis://test")
    with pytest.raises(verify.StepFailed, match="ARPENT_TEST_POSTGRES_URL is not set: .*docs/TESTING.md"):
        verify.STEPS["integration"].run()
    assert commands == []


def test_integration_needs_its_redis(monkeypatch, commands):
    monkeypatch.setenv("ARPENT_TEST_POSTGRES_URL", "postgresql+psycopg://test")
    monkeypatch.delenv("ARPENT_TEST_REDIS_URL", raising=False)
    with pytest.raises(verify.StepFailed, match="ARPENT_TEST_REDIS_URL is not set: .*docs/TESTING.md"):
        verify.STEPS["integration"].run()
    monkeypatch.setenv("ARPENT_TEST_REDIS_URL", "")
    with pytest.raises(verify.StepFailed, match="ARPENT_TEST_REDIS_URL is not set"):
        verify.STEPS["integration"].run()
    assert commands == []  # nothing ran on Postgres either: the step is whole or not run


def test_integration_runs_the_shared_store_tests_on_the_real_redis(monkeypatch, commands):
    monkeypatch.setenv("ARPENT_TEST_POSTGRES_URL", "postgresql+psycopg://test")
    monkeypatch.setenv("ARPENT_TEST_REDIS_URL", "redis://test")
    needed: list[str] = []
    monkeypatch.setattr(verify, "need_modules", lambda *names: needed.extend(names))
    verify.STEPS["integration"].run()
    assert needed == ["pytest", "psycopg", "alembic", "redis"]  # told before anything runs
    pytests = [argv[1:] for argv, kw in commands if argv[1:3] == ["-m", "pytest"]]
    assert pytests == [["-m", "pytest", "-q", "tests/test_appdb.py", "-k", "postgres", "-rs"],
                       ["-m", "pytest", "-q", "tests", "-k", "realredis", "-rs"]]


def test_the_integration_job_gives_the_step_its_two_services():
    job = _ci_jobs()["integration"]
    assert sorted(job["services"]) == ["postgres", "redis"]
    (step,) = [s for s in job["steps"] if "verify.py integration" in str(s.get("run"))]
    port = job["services"]["redis"]["ports"][0].split(":")[0]
    assert step["env"]["ARPENT_TEST_REDIS_URL"].startswith(f"redis://127.0.0.1:{port}/")
    assert "ARPENT_TEST_POSTGRES_URL" in step["env"]


def test_the_migration_check_never_reaches_the_developers_database(monkeypatch, commands):
    monkeypatch.setenv("ARPENT_TEST_POSTGRES_URL", "postgresql+psycopg://test")
    monkeypatch.setenv("ARPENT_TEST_REDIS_URL", "redis://test")
    monkeypatch.setenv("ARPENT_APP_DB_URL", "postgresql+psycopg://real")
    verify.STEPS["integration"].run()
    migrations = [kw.get("env") for argv, kw in commands if "-c" in argv]
    assert len(migrations) == 2
    assert all(env["ARPENT_APP_DB_URL"] == "postgresql+psycopg://test" for env in migrations)


# --- What each step runs ---------------------------------------------------------------------

def _pip_wheel(argv: list[str], shipped: list[str] | None = None) -> None:
    """What `pip wheel -w DIR .` leaves in DIR: the project's wheel, and its
    dependencies' too unless --no-deps."""
    out = Path(argv[argv.index("-w") + 1])
    out.mkdir(parents=True, exist_ok=True)
    if shipped is None:
        shipped = [*verify.WHEEL_MUST_SHIP, "arpent/api/static/assets/index-1a2b.js"]
    with zipfile.ZipFile(out / "arpent-0-py3-none-any.whl", "w") as archive:
        for name in shipped:
            archive.writestr(name, "")
    if "--no-deps" not in argv:
        (out / "fastapi-0-py3-none-any.whl").write_bytes(b"")


@pytest.fixture
def every_step_can_run(monkeypatch):
    """The real checkout, each step's prerequisites taken as met, its commands
    recorded instead of run: [(argv, keyword arguments)]."""
    ran: list[tuple[list[str], dict]] = []

    def record(cmd, **kw):
        argv = [str(part) for part in cmd]
        ran.append((argv, kw))
        if argv[1:4] == ["-m", "pip", "wheel"]:
            _pip_wheel(argv)

    monkeypatch.setattr(verify, "run", record)
    monkeypatch.setattr(verify.shutil, "which", lambda program: program)
    for name in ("need_node_modules", "need_front_build", "need_chromium", "need_full_clone"):
        monkeypatch.setattr(verify, name, lambda: None)
    monkeypatch.setattr(verify, "docker", lambda: "docker")
    monkeypatch.setattr(verify, "summary", lambda line: None)
    monkeypatch.setattr(verify, "python_coverage", lambda path: "")
    monkeypatch.setattr(verify, "front_coverage", lambda path: "")
    monkeypatch.setattr(verify, "smoke", lambda wheel, work: None)
    monkeypatch.setenv("ARPENT_TEST_POSTGRES_URL", "postgresql+psycopg://test")
    monkeypatch.setenv("ARPENT_TEST_REDIS_URL", "redis://test")
    return ran


def _command_problems(argv: list[str], kw: dict) -> list[str]:
    """What would make the command fail to start, or check another tree."""
    cwd = Path(kw.get("cwd") or verify.ROOT)
    program, args = argv[0], argv[1:]
    problems = []
    if program == verify.PYTHON:
        if args[0] == "-m":
            if importlib.util.find_spec(args[1]) is None:
                problems.append(f"python -m {args[1]}: no such module")
        elif args[0] == "-c":
            try:
                compile(args[1], "<python -c>", "exec")
            except SyntaxError:
                problems.append(f"python -c does not parse: {args[1]!r}")
            args = args[2:]
        else:
            problems.append(f"python {args[0]}: neither -m nor -c")
    elif program in ("npm", "npx", "git"):
        if cwd != verify.ROOT / "frontend":
            problems.append(f"{program} runs in {cwd}, not in frontend/")
        if program == "npm" and not (args[0] == "audit" or (args[0] == "run" and args[1] in NPM_SCRIPTS)):
            problems.append(f"npm {' '.join(args[:2])}: no such script in package.json")
        if program == "npx" and not any(" ".join(args[:2]) in script for script in NPM_SCRIPTS.values()):
            problems.append(f"npx {' '.join(args[:2])}: no package.json script runs it")
    elif program == "docker":
        if args[0] != "run" or "--rm" not in args or not any("@sha256:" in a for a in args):
            problems.append(f"not a throwaway container of a pinned image: {argv}")
        for flag, value in zip(args, args[1:], strict=False):
            if flag == "-v":
                source, _, target = value.rpartition(":")
                if source != str(verify.ROOT):
                    problems.append(f"mounts {source}, not the checkout")
                if target not in args:
                    problems.append(f"mounts the checkout on {target}, where the tool does not look")
        if kw.get("stdin") is not None and ("-i" not in args or args[-1] != "-"):
            problems.append("feeds a file on stdin to a container that does not read it")
        if args[-1] == "-" and kw.get("stdin") is None:
            problems.append("the tool reads stdin (-), but no file is fed to it")
        args = []
    else:
        problems.append(f"{program}: not a program the steps use")
    if "\n" in (kw.get("label") or " ".join(argv)):
        problems.append(f"its log line spans lines; give it a label: {argv}")
    for before, arg in zip(["", *args], args, strict=False):
        names_a_file = (before in ("-r", "-c") or arg == "." or "/" in arg
                        or arg.endswith((".py", ".toml", ".lock", ".ts")))
        made_by_the_step = Path(arg).is_absolute()  # its temporary directory
        if names_a_file and not arg.startswith("-") and not made_by_the_step and not (cwd / arg).exists():
            problems.append(f"{arg}: not in {cwd}")
    return problems


@pytest.mark.parametrize("name", list(verify.STEPS))
def test_each_step_runs_tools_that_exist_on_files_that_exist(every_step_can_run, name):
    verify.STEPS[name].run()
    assert every_step_can_run, name
    assert [p for argv, kw in every_step_can_run for p in _command_problems(argv, kw)] == []


def test_the_command_check_catches_a_typo(every_step_can_run):
    # Guards the check above: each of these is a command that cannot work.
    front = {"cwd": verify.ROOT / "frontend"}
    for argv, kw in [([verify.PYTHON, "-m", "rufff", "check", "."], {}),
                     ([verify.PYTHON, "-m", "bandit", "-c", "pyproject.tom"], {}),
                     ([verify.PYTHON, "-c", "from arpent import"], {}),
                     (["npm", "run", "format:chek"], front),
                     (["npm", "run", "lint"], {}),
                     (["npx", "playwright", "tset"], front),
                     (["git", "diff", "--", "src/api/schema.ts"], front),
                     (["docker", "run", "--rm", "-v", f"{verify.ROOT}:/repo", verify.GITLEAKS,
                       "detect", "--source", "/src"], {})]:
        assert _command_problems(argv, kw), argv


def _python_modules(argv: list[str]) -> list[str]:
    """The modules a Python command runs (-m) or imports (-c)."""
    if argv[0] != verify.PYTHON:
        return []
    if argv[1] == "-m":
        return [argv[2]]
    return re.findall(r"^\s*(?:from|import) (\w+)", argv[2], re.M)


def test_a_step_checks_the_python_tools_it_runs_before_it_starts(monkeypatch, every_step_can_run):
    real = importlib.util.find_spec
    checked = 0
    for name, step in verify.STEPS.items():
        every_step_can_run.clear()
        step.run()
        # arpent is the project the job installs; pip comes with every interpreter.
        tools = {m for argv, kw in every_step_can_run for m in _python_modules(argv)} - {"arpent", "pip"}
        for module in sorted(tools):
            every_step_can_run.clear()
            monkeypatch.setattr(verify.importlib.util, "find_spec",
                                lambda n, *a, gone=module: None if n == gone else real(n, *a))
            with pytest.raises(verify.StepFailed, match=f"not installed .*{module}"):
                step.run()
            assert every_step_can_run == [], (name, module)
            monkeypatch.setattr(verify.importlib.util, "find_spec", real)
            checked += 1
    assert checked >= 6, "the steps run fewer Python tools than this test expects"


@pytest.mark.parametrize(("name", "program", "hint"), [
    ("test-front", "npm", "install Node 22"),
    ("test-front", "git", "the contract check compares the generated client"),
    ("e2e", "npx", "install Node 22"),
    ("security", "npm", "install Node 22"),
])
def test_a_missing_program_says_what_to_install(monkeypatch, every_step_can_run, name, program, hint):
    monkeypatch.setattr(verify.shutil, "which", lambda p: None if p == program else p)
    with pytest.raises(verify.StepFailed, match=f"{program} not found: {hint}"):
        verify.STEPS[name].run()
    assert every_step_can_run == []


def test_each_dockerfile_linted_is_named_in_the_log(every_step_can_run):
    verify.STEPS["lint-workflows"].run()
    labels = [kw.get("label") or "" for argv, kw in every_step_can_run if kw.get("stdin") is not None]
    assert [label.rsplit(" < ", 1)[-1] for label in labels] == list(verify.DOCKERFILES)


def test_every_tracked_dockerfile_is_linted():
    tracked = subprocess.run(["git", "ls-files", "*Dockerfile*"], cwd=ROOT, check=True,
                             capture_output=True, text=True).stdout.split()
    assert sorted(verify.DOCKERFILES) == sorted(tracked)


def test_the_coverage_lines_reach_the_summary(monkeypatch, every_step_can_run):
    lines: list[str] = []
    monkeypatch.setattr(verify, "summary", lines.append)
    monkeypatch.setattr(verify, "python_coverage", lambda path: f"python {path.relative_to(verify.ROOT)}")
    monkeypatch.setattr(verify, "front_coverage", lambda path: f"front {path.relative_to(verify.ROOT)}")
    verify.STEPS["test-py"].run()
    verify.STEPS["test-front"].run()
    # Where the tools write them: coverage.py's XML report (pyproject names no
    # other file), and the json-summary reporter in vitest's coverage/ directory.
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "xml" not in pyproject["tool"]["coverage"]
    assert lines == ["python coverage.xml", f"front {Path('frontend', 'coverage', 'coverage-summary.json')}"]


def _only_command(ran, marker: str) -> list[str]:
    (argv,) = [argv for argv, kw in ran if marker in argv]
    return argv


def test_bandit_looks_inside_the_packages(every_step_can_run):
    verify.STEPS["lint-py"].run()
    bandit = _only_command(every_step_can_run, "bandit")
    assert [a for a in bandit if (verify.ROOT / a).is_dir()], bandit
    # Without -r, bandit skips each directory with a warning, and exits 0.
    assert "-r" in bandit


def test_gitleaks_never_prints_a_secret_it_finds(every_step_can_run):
    verify.STEPS["security"].run()
    # CI logs are public.
    assert "--redact" in _only_command(every_step_can_run, verify.GITLEAKS)


def test_a_missing_visual_baseline_fails_the_browser_tests(every_step_can_run):
    verify.STEPS["e2e"].run()
    assert "--update-snapshots=none" in _only_command(every_step_can_run, "playwright")


def test_the_global_coverage_floor_is_pyprojects(every_step_can_run):
    verify.STEPS["test-py"].run()
    floors = [arg for argv, kw in every_step_can_run if "coverage" in argv
              and not any(a.startswith("--include=") for a in argv)
              for arg in argv if arg.startswith("--fail-under=")]
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert floors == [f"--fail-under={pyproject['tool']['coverage']['report']['fail_under']}"]


# --- The wheel and its smoke test ------------------------------------------------------------

def test_wheel_problems_name_what_is_missing():
    complete = {*verify.WHEEL_MUST_SHIP, "arpent/api/static/assets/index-1a2b.js"}
    assert verify.wheel_problems(complete) == []
    for name in verify.WHEEL_MUST_SHIP:
        assert verify.wheel_problems(complete - {name}) == [f"missing {name}"]
    no_bundle = {*verify.WHEEL_MUST_SHIP, "arpent/api/static/assets/index.css", "arpent/api/static/app.js"}
    assert verify.wheel_problems(no_bundle) == ["no JS bundle in arpent/api/static/assets/"]


def test_the_wheel_check_names_real_files():
    # The legacy map comes from the source tree; arpent/api/static is test-front's build.
    legacy = [n for n in verify.WHEEL_MUST_SHIP if not n.startswith("arpent/api/static/")]
    assert legacy
    for name in legacy:
        assert (ROOT / name).is_file(), name


@pytest.fixture
def wheel_built(monkeypatch, tree):
    """The build step on a built front; pip writes the wheel `shipped` lists.
    Returns (shipped, the smoke tests run: [(wheel, work, wheel still there)])."""
    _front_ready(tree)
    shipped = [*verify.WHEEL_MUST_SHIP, "arpent/api/static/assets/index-1a2b.js"]
    smoked: list[tuple[Path, Path, bool]] = []
    monkeypatch.setattr(verify, "run", lambda cmd, **kw: _pip_wheel([str(c) for c in cmd], shipped))
    monkeypatch.setattr(verify, "smoke", lambda wheel, work: smoked.append((wheel, work, wheel.is_file())))
    return shipped, smoked


def test_the_build_smokes_the_wheel_it_built(wheel_built, capsys):
    _, smoked = wheel_built
    verify.STEPS["build"].run()
    [(wheel, work, there)] = smoked
    assert there and wheel.parent == work / "dist" and wheel.name == "arpent-0-py3-none-any.whl"
    assert "arpent-0-py3-none-any.whl ships both UIs" in capsys.readouterr().out
    assert not work.exists()  # a temporary directory, gone afterwards


def test_the_build_refuses_a_wheel_without_both_uis(wheel_built):
    shipped, smoked = wheel_built
    shipped.remove("arpent/web/static/map.js")
    with pytest.raises(verify.StepFailed,
                       match="the wheel does not ship both UIs: missing arpent/web/static/map.js"):
        verify.STEPS["build"].run()
    assert smoked == []


def test_the_smoke_server_never_sees_the_developers_settings(tmp_path):
    env = verify.smoke_env({"PATH": "/bin", "HOME": "/home/me", "ARPENT_APP_DB_URL": "postgresql://real",
                            "LBC_APP_DB_URL": "postgresql://old"}, tmp_path, 8123)
    assert env == {"PATH": "/bin", "HOME": str(tmp_path), "USERPROFILE": str(tmp_path),
                   "ARPENT_API_PORT": "8123"}


@pytest.fixture
def built_front(tmp_path, monkeypatch):
    """The SPA's own index.html as the build: the probes look for its root element."""
    shutil.copy(ROOT / "frontend" / "index.html", tmp_path / "index.html")
    monkeypatch.setattr(spa, "DIST", tmp_path)
    return tmp_path


def _get(client: TestClient):
    def get(path: str) -> tuple[int, str]:
        response = client.get(path, follow_redirects=False)
        return response.status_code, response.text
    return get


def test_the_smoke_probes_hold_on_the_app(built_front):
    assert verify.probe_problems(_get(TestClient(api_main.create_app()))) == []


def test_the_smoke_probes_catch_an_open_site(built_front):
    problems = verify.probe_problems(_get(TestClient(api_main.create_app(require_auth=False))))
    assert {p.split()[1].rstrip(":") for p in problems} == {"/legacy", "/api/v1/listings", "/api/v1/nope"}
    assert "GET /legacy: HTTP 200, expected 401" in problems


def test_the_smoke_probes_catch_a_page_without_the_app(built_front):
    (built_front / "index.html").write_text("<!doctype html><p>maintenance</p>", encoding="utf-8")
    problems = verify.probe_problems(_get(TestClient(api_main.create_app())))
    assert problems == ["GET /annonces: id=\"root\" not in the response"]


@pytest.fixture
def local_site():
    """A server answering 200 with the path, 401 on /closed, a redirect on
    /moved, and bytes that are not UTF-8 on /latin1 and /closed-latin1."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/moved":
                self.send_response(302)
                self.send_header("Location", "/closed")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = b"caf\xe9" if self.path.endswith("latin1") else f"path={self.path}".encode()
            self.send_response(401 if self.path.startswith("/closed") else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
def silent_site():
    """A server that takes the connection and never answers."""
    listener = socket.create_server(("127.0.0.1", 0))
    yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    listener.close()


def _within(seconds: float, call) -> BaseException | None:
    """The exception `call` ends with, asserting it ends within `seconds`."""
    outcome: list[BaseException | None] = []

    def target():
        try:
            call()
            outcome.append(None)
        except BaseException as error:  # handed back to the test
            outcome.append(error)

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    assert outcome, f"still waiting after {seconds} s"
    return outcome[0]


def test_fetch_returns_status_and_body_like_curl(local_site):
    assert verify.fetch(local_site + "/healthz") == (200, "path=/healthz")
    assert verify.fetch(local_site + "/closed") == (401, "path=/closed")
    # Not followed, as curl without -L: a redirect is no 200.
    assert verify.fetch(local_site + "/moved")[0] == 302


def test_fetch_reads_any_bytes(local_site):
    assert verify.fetch(local_site + "/latin1") == (200, "caf�")
    assert verify.fetch(local_site + "/closed-latin1") == (401, "caf�")


def test_fetch_gives_up_on_a_server_that_never_answers(silent_site):
    error = _within(10, lambda: verify.fetch(silent_site + "/healthz", timeout=0.5))
    assert isinstance(error, OSError)


def test_fetch_goes_straight_to_the_server(monkeypatch, local_site):
    dead = f"http://127.0.0.1:{verify.free_port()}"
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.setenv(name, dead)
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    assert verify.fetch(local_site + "/x") == (200, "path=/x")


def _sleeper() -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])


def test_wait_until_up_returns_once_the_probe_answers(local_site):
    server = _sleeper()
    try:
        verify.wait_until_up(server, local_site + "/healthz", tries=1, pause=0)
    finally:
        verify.stop(server)
    assert server.returncode is not None


def test_wait_until_up_fails_when_the_server_exits():
    dead = subprocess.Popen([sys.executable, "-c", "raise SystemExit(4)"])
    dead.wait()
    with pytest.raises(verify.StepFailed, match="exited with code 4"):
        verify.wait_until_up(dead, f"http://127.0.0.1:{verify.free_port()}/healthz")


def test_wait_until_up_gives_up(local_site):
    server = _sleeper()
    try:
        with pytest.raises(verify.StepFailed, match="after 2 tries"):
            verify.wait_until_up(server, f"http://127.0.0.1:{verify.free_port()}/healthz", tries=2, pause=0)
        # A server that answers, but not 200, is not up either.
        with pytest.raises(verify.StepFailed, match="after 1 tries"):
            verify.wait_until_up(server, local_site + "/closed", tries=1, pause=0)
    finally:
        verify.stop(server)


def test_each_try_of_wait_until_up_is_short(silent_site):
    # A server that takes connections and hangs costs two seconds a try, not forever.
    server = _sleeper()
    try:
        error = _within(4.5, lambda: verify.wait_until_up(server, silent_site + "/healthz", tries=1, pause=0))
    finally:
        verify.stop(server)
    assert "after 1 tries" in str(error)


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals; on Windows stop() ends the tree with taskkill")
def test_stop_asks_the_server_to_end():
    server = _sleeper()
    verify.stop(server, grace=5)
    assert server.returncode == -signal.SIGTERM


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals; on Windows stop() ends the tree with taskkill")
def test_stop_kills_a_server_that_does_not_end():
    server = subprocess.Popen([sys.executable, "-c", "import signal, time; "
                               "signal.signal(signal.SIGTERM, signal.SIG_IGN); print('ready', flush=True); "
                               "time.sleep(60)"], stdout=subprocess.PIPE)
    try:
        server.stdout.readline()
        assert _within(10, lambda: verify.stop(server, grace=0.5)) is None
        assert server.returncode == -signal.SIGKILL
    finally:
        server.kill()
        server.stdout.close()


# The installed app as the smoke test meets it: started in its working
# directory (it wants `cwd-marker` there), in a home of its own, without the
# developer's ARPENT_ settings, as a site without sessions; FAKE_OPEN=1 opens
# every route.
FAKE_SERVER = """
import http.server, os, sys
from pathlib import Path

if not Path("cwd-marker").is_file():
    sys.exit(3)
if not Path(os.environ["HOME"]).is_dir() or [
        k for k in os.environ if k.startswith("ARPENT_") and k != "ARPENT_API_PORT"]:
    sys.exit(4)
ANSWERS = {
    "/healthz": (200, '{"status": "ok"}'),
    "/annonces": (200, '<div id="root"></div>'),
    "/api/openapi.json": (200, '{"paths": {"/api/v1/meta": {}}}'),
}

class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        status, body = ANSWERS.get(self.path, (401, "no session"))
        data = body.encode()
        self.send_response(200 if os.environ.get("FAKE_OPEN") else status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass

server = http.server.HTTPServer(("127.0.0.1", int(os.environ["ARPENT_API_PORT"])), Handler)
print("fake " + "server up", flush=True)
server.serve_forever()
"""


def _serve_fake(work: Path) -> tuple[list[str], str]:
    (work / "cwd-marker").write_text("", encoding="utf-8")
    port = verify.free_port()
    base = f"http://127.0.0.1:{port}"
    return verify.serve_and_probe([sys.executable, "-c", FAKE_SERVER], cwd=work,
                                  env=verify.smoke_env(os.environ, work, port), base=base), base


def test_serve_and_probe_passes_a_closed_site_and_stops_it(tmp_path, capsys):
    problems, base = _serve_fake(tmp_path)
    assert problems == []
    out = capsys.readouterr().out
    assert f"$ {sys.executable} -c " in out and f"  (on {base})\n" in out
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", int(base.rsplit(":", 1)[1])), timeout=2).close()
    # Into a pipe, the command line comes before what the server prints.
    out = _piped(tmp_path, """
port = verify.free_port()
verify.serve_and_probe([sys.executable, "-c", sys.argv[2]], cwd=sys.argv[3],
                       env=verify.smoke_env(os.environ, sys.argv[3], port), base=f"http://127.0.0.1:{port}")
""", FAKE_SERVER, str(tmp_path))
    _in_order(out, "  (on http://127.0.0.1:", "fake server up")


def test_serve_and_probe_reports_an_open_site(monkeypatch, tmp_path):
    monkeypatch.setenv("FAKE_OPEN", "1")
    problems, _ = _serve_fake(tmp_path)
    assert "GET /legacy: HTTP 200, expected 401" in problems
    assert not [p for p in problems if "/healthz" in p]


def test_serve_and_probe_starts_the_server_where_told(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    port = verify.free_port()
    (tmp_path / "cwd-marker").write_text("", encoding="utf-8")
    with pytest.raises(verify.StepFailed, match="exited with code 3"):
        verify.serve_and_probe([sys.executable, "-c", FAKE_SERVER], cwd=elsewhere,
                               env=verify.smoke_env(os.environ, tmp_path, port),
                               base=f"http://127.0.0.1:{port}")


def _wheel(directory: Path, modules: dict[str, str]) -> Path:
    """A pure-Python wheel whose console script `arpent-api` runs arpent_fake_api:main."""
    info = "arpent_fake-0.dist-info"
    files = {**modules,
             f"{info}/METADATA": "Metadata-Version: 2.1\nName: arpent-fake\nVersion: 0\n",
             f"{info}/WHEEL": "Wheel-Version: 1.0\nGenerator: tests\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
             f"{info}/entry_points.txt": "[console_scripts]\narpent-api = arpent_fake_api:main\n"}
    record = []
    for path, text in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).rstrip(b"=").decode()
        record.append(f"{path},sha256={digest},{len(text.encode())}")
    record.append(f"{info}/RECORD,,")
    wheel = directory / "arpent_fake-0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
        archive.writestr(f"{info}/RECORD", "\n".join(record) + "\n")
    return wheel


def test_smoke_boots_the_installed_wheel(monkeypatch, tmp_path):
    monkeypatch.setenv("PIP_NO_INDEX", "1")
    monkeypatch.setenv("PIP_DISABLE_PIP_VERSION_CHECK", "1")
    monkeypatch.setenv("ARPENT_APP_DB_URL", "postgresql://real")  # the server must not see it
    api = f"SOURCE = {FAKE_SERVER!r}\n\ndef main():\n    exec(compile(SOURCE, 'fake_api', 'exec'), {{}})\n"
    wheel = _wheel(tmp_path, {"arpent_fake_api.py": api})
    work = tmp_path / "work"
    work.mkdir()
    (work / "cwd-marker").write_text("", encoding="utf-8")
    verify.smoke(wheel, work)


def test_smoke_fails_on_the_probes_that_do_not_hold(monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "run", lambda cmd, **kw: None)
    monkeypatch.setattr(verify, "serve_and_probe", lambda cmd, **kw: ["GET /legacy: HTTP 200, expected 401",
                                                                      "GET /api/v1/nope: HTTP 200, expected 401"])
    with pytest.raises(verify.StepFailed, match="smoke test of the installed wheel: GET /legacy: HTTP 200, "
                                                "expected 401; GET /api/v1/nope"):
        verify.smoke(tmp_path / "arpent-0-py3-none-any.whl", tmp_path)


def test_venv_program_finds_the_interpreter_of_a_venv(tmp_path):
    venv.create(tmp_path / "v", with_pip=False)
    assert verify.venv_program(tmp_path / "v", "python").is_file()


def test_venv_program_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "os", types.SimpleNamespace(name="nt"))
    assert verify.venv_program(tmp_path, "arpent-api") == tmp_path / "Scripts" / "arpent-api.exe"
