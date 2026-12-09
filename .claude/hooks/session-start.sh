#!/bin/bash
# Bootstrap the project so tests and the linter run in a fresh clone.
#
# Why a venv rather than `pip install -e .` into the system interpreter: the
# images used by Claude Code on the web ship a Debian-managed Python, and the
# editable install dies on "Cannot uninstall PyJWT, RECORD file not found"
# because apt owns that package. A venv sidesteps it and costs nothing.
set -euo pipefail

# Local machines have their own setup; only bootstrap the remote ones.
if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}"

VENV=".venv"
if [ ! -x "$VENV/bin/python" ]; then
  echo "[bootstrap] creating $VENV"
  python3 -m venv "$VENV"
fi

# Idempotent: pip no-ops when the pinned set is already satisfied, and the
# container image is cached after the hook, so this is a one-time cost.
echo "[bootstrap] installing the project + dev tooling"
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -e ".[dev]"

# So `pytest`, `ruff` and `datasette` resolve without a .venv/bin prefix.
if [ -n "${CLAUDE_ENV_FILE:-}" ]; then
  {
    echo "export PATH=\"$PWD/$VENV/bin:\$PATH\""
    echo "export VIRTUAL_ENV=\"$PWD/$VENV\""
  } >> "$CLAUDE_ENV_FILE"
fi

echo "[bootstrap] done — $("$VENV/bin/python" -V)"
