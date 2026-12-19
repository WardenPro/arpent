#!/usr/bin/env python3
"""Whether a green merge on main changes what a release ships.

    python scripts/release_scope.py <since> <commit>

A release is the image (what deploy/Dockerfile builds) and the files a deploy
runs from (deploy/compose.yml, deploy/Caddyfile). release.yml asks this script
before tagging: a merge of docs, tests, CI or skills alone makes no version, so
a new tag always means a site that changed.

Exit codes: 0 something shipped changed since <since> (the files are listed),
1 nothing did, 2 git error (never taken for "nothing changed").
"""
from __future__ import annotations

import re
import subprocess
import sys

# A folder ends with "/"; anything else is one file.
SHIPPED = (
    "arpent/",
    "pyproject.toml",
    "frontend/",
    "deploy/Dockerfile",
    "deploy/requirements.lock",
    "deploy/compose.yml",
    "deploy/Caddyfile",
)
# Under frontend/, but never built into the site: tests and the tools around them.
FRONT_TOOLS = (
    "frontend/e2e/",
    "frontend/scripts/",
    "frontend/src/test/",
    "frontend/.prettierignore",
    "frontend/.prettierrc.json",
    "frontend/eslint.config.js",
    "frontend/playwright.config.ts",
    "frontend/playwright.screenshots.config.ts",
    "frontend/stryker.config.mjs",
)
FRONT_TEST = re.compile(r"\.(test|spec)\.[cm]?[jt]sx?$")
# The reference builders the image runs at launch (`arpent-init`); not the
# rest of docker/dvf/, which is the standalone builder image.
BUILDERS = re.compile(r"^docker/dvf/build_[^/]*\.py$")


def _under(path: str, entries: tuple[str, ...]) -> bool:
    return any(path.startswith(e) if e.endswith("/") else path == e for e in entries)


def ships(path: str) -> bool:
    """Whether a change to this file changes a release."""
    if _under(path, FRONT_TOOLS) or (path.startswith("frontend/") and FRONT_TEST.search(path)):
        return False
    return _under(path, SHIPPED) or bool(BUILDERS.match(path))


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    since, commit = argv
    try:
        # --no-renames: a file moved out of the site counts as removed from it.
        out = subprocess.run(["git", "diff", "--name-only", "--no-renames", since, commit],
                             check=True, capture_output=True, encoding="utf-8").stdout
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"git diff {since} {commit} a échoué : {getattr(e, 'stderr', e)}", file=sys.stderr)
        return 2
    shipped = [path for path in out.splitlines() if ships(path)]
    if not shipped:
        print(f"Rien de ce que publie une version n'a changé depuis {since} : pas de nouvelle version.")
        return 1
    print(f"Changé depuis {since}, publié dans la version :")
    print("\n".join(f"  {path}" for path in shipped))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
