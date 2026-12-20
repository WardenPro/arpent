"""`scripts/release_scope.py` decides whether a green merge on main becomes a release.

A version is made only when something it ships changed: the image, or the files a
deploy runs from. The last tests keep that list in step with what deploy/Dockerfile
really copies, and release.yml with the script.
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "release_scope.py"


def _load():
    spec = importlib.util.spec_from_file_location("scripts.release_scope", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scope = _load()


@pytest.mark.parametrize("path", [
    "arpent/api/app.py",
    "arpent/api/static/index.html",
    "pyproject.toml",
    "frontend/src/App.tsx",
    "frontend/src/features/map/liveMove.ts",
    "frontend/package.json",
    "frontend/package-lock.json",
    "frontend/vite.config.ts",
    "frontend/tsconfig.json",
    "frontend/index.html",
    "frontend/public/sw.js",
    "deploy/Dockerfile",
    "deploy/requirements.lock",
    "deploy/compose.yml",
    "deploy/Caddyfile",
    "docker/dvf/build_rents.py",
    "docker/dvf/build_property_tax.py",
    "docker/dvf/build_dvf.py",
])
def test_what_a_release_ships(path: str) -> None:
    assert scope.ships(path)


@pytest.mark.parametrize("path", [
    "README.md",
    "docs/EXPLOITATION.md",
    "tests/test_api.py",
    "scripts/verify.py",
    ".github/workflows/ci.yml",
    ".claude/skills/maj-prod/update.sh",
    "deploy/smoke.sh",
    "deploy/chaos.sh",
    "frontend/src/App.test.tsx",
    "frontend/src/components/Sidebar.test.tsx",
    "frontend/src/test/setup.ts",
    "frontend/e2e/map.spec.ts",
    "frontend/scripts/mutate-diff.mjs",
    "frontend/eslint.config.js",
    "frontend/.prettierrc.json",
    "frontend/playwright.config.ts",
    "frontend/stryker.config.mjs",
    # A prefix is a folder, not the start of a name.
    "arpentx/thing.py",
    "deploy/Dockerfile.dev",
    "docker/dvf/Dockerfile",
    "docker/dvf/docker-compose.yml",
    "docker/dvf/sub/build_x.py",
])
def test_what_a_release_does_not_ship(path: str) -> None:
    assert not scope.ships(path)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                           "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, encoding="utf-8").stdout.strip()


def _commit(repo: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD")


def _run(repo: Path, since: str, commit: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), since, commit], cwd=repo,
                          capture_output=True, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q", "-b", "main")
    return tmp_path


def test_a_merge_of_docs_and_tests_makes_no_release(repo: Path) -> None:
    last = _commit(repo, {"arpent/a.py": "a\n", "docs/x.md": "x\n"})
    head = _commit(repo, {"docs/x.md": "y\n", "tests/test_a.py": "t\n", "frontend/src/A.test.tsx": "t\n"})
    done = _run(repo, last, head)
    assert done.returncode == 1, done.stderr
    assert "pas de nouvelle version" in done.stdout


def test_a_change_of_the_site_makes_a_release_and_names_it(repo: Path) -> None:
    last = _commit(repo, {"arpent/a.py": "a\n", "docs/x.md": "x\n"})
    mid = _commit(repo, {"docs/x.md": "y\n"})
    head = _commit(repo, {"arpent/a.py": "b\n"})
    assert _run(repo, last, mid).returncode == 1
    done = _run(repo, last, head)
    assert done.returncode == 0, done.stderr
    assert "arpent/a.py" in done.stdout
    assert "docs/x.md" not in done.stdout


def test_a_removed_or_moved_file_counts(repo: Path) -> None:
    last = _commit(repo, {"arpent/a.py": "a\n" * 20})
    (repo / "tests").mkdir()
    _git(repo, "mv", "arpent/a.py", "tests/a.py")
    _git(repo, "commit", "-q", "-m", "move")
    done = _run(repo, last, "HEAD")
    assert done.returncode == 0
    assert "arpent/a.py" in done.stdout


def test_a_git_error_is_not_taken_for_no_change(repo: Path) -> None:
    _commit(repo, {"arpent/a.py": "a\n"})
    done = _run(repo, "v9.9.9", "HEAD")
    assert done.returncode == 2


def _dockerignore_allowed() -> set[str]:
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    return {line[1:].strip().rstrip("/") for line in lines if line.startswith("!")}


def _dockerfile_sources() -> set[str]:
    text = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    sources = set()
    for match in re.finditer(r"^COPY (?!--from)(.+)$", text, re.M):
        *srcs, _dest = match.group(1).split()
        sources.update(s.rstrip("/") for s in srcs)
    return sources


# In the image, but not what the site does: the wheel's long description.
SHIPPED_BUT_INERT = {"README.md"}


@pytest.mark.parametrize("source", sorted(_dockerignore_allowed() | _dockerfile_sources()))
def test_every_input_of_the_image_is_shipped(source: str) -> None:
    # A new COPY, or a new path let through .dockerignore, must reach SHIPPED
    # (or be named inert here): otherwise its changes would make no release.
    assert source in SHIPPED_BUT_INERT or scope.ships(source) or scope.ships(source + "/x"), source


def test_the_dockerfile_itself_is_shipped() -> None:
    assert scope.ships("deploy/Dockerfile")


def test_release_yml_asks_the_script_and_skips_the_image_without_a_tag() -> None:
    text = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    assert 'python3 scripts/release_scope.py "$last" "$sha"' in text
    image = text.split("\n  image:\n", 1)[1].split("\n  staging:\n", 1)[0]
    assert "if: needs.version.outputs.tag != ''" in image
    # Both the image tested before publication and the one pushed carry the same tag.
    assert image.count('--build-arg "ARPENT_RELEASE=$TAG"') == 2
    recipe = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
    assert 'ARPENT_DEFAULT_RELEASE=$ARPENT_RELEASE' in recipe
