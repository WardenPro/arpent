#!/usr/bin/env bash
# Runs once when the devcontainer is created: Python venv, front dependencies,
# Playwright's Chromium, and the data folders (in the workspace, or in the
# persistent folder ARPENT_PERSIST_DIR when it is mounted).
set -euo pipefail
cd "$(dirname "$0")/.."
WORKSPACE="$PWD"

# Data the code keeps under the home directory (~/.arpent: listings.db,
# app.db, documents, providers.yaml, BrightData vault; ~/arpent/.cache: DVF).
# Coder and Codespaces keep the workspace across rebuilds, not always the
# home directory: link both into the workspace's .cache/ (git-ignored).
mkdir -p .cache "$HOME/arpent/.cache"

# With a persistent folder mounted (ARPENT_PERSIST_DIR, /data on the Coder host),
# the data lives there instead: it outlives the workspace itself. Its layout:
#   .env               the settings, linked as ./.env
#   lbc-cache/         ~/.arpent (listings.db, app.db, img, documents…; the
#                      folder keeps its name from before the rename)
#   dvf/               dvf.duckdb
#   providers.yaml     the assistant's models (ARPENT_PROVIDERS in .env)
# What the workspace held before the folder existed is moved into it once;
# what the folder already holds always wins (copied aside, never deleted).
link_into() { # <path in the workspace> <path in the persistent folder>
  local here=$1 there=$2
  if [ -L "$here" ]; then
    ln -sfn "$there" "$here"
    return
  fi
  # An empty folder, on either side, holds nothing worth keeping.
  rmdir "$here" "$there" 2>/dev/null || true
  if [ -e "$here" ]; then
    if [ -e "$there" ]; then
      mv "$here" "$here.avant-$(date +%Y%m%d-%H%M%S)"
    else
      mv "$here" "$there"
    fi
  fi
  ln -sfn "$there" "$here"
}
PERSIST="${ARPENT_PERSIST_DIR:-}"
if [ -n "$PERSIST" ] && [ -d "$PERSIST" ] && [ -w "$PERSIST" ]; then
  echo "[devcontainer] données persistantes : $PERSIST"
  link_into .cache/lbc-cache "$PERSIST/lbc-cache"
  link_into .cache/dvf "$PERSIST/dvf"
  mkdir -p "$PERSIST/lbc-cache" "$PERSIST/dvf"
  [ -e .env ] || [ -e "$PERSIST/.env" ] || : > "$PERSIST/.env"
  link_into .env "$PERSIST/.env"
  chmod 600 "$PERSIST/.env"
else
  mkdir -p .cache/lbc-cache .cache/dvf
fi
ln -sfn "$WORKSPACE/.cache/lbc-cache" "$HOME/.arpent"
ln -sfn "$WORKSPACE/.cache/dvf" "$HOME/arpent/.cache/dvf"

echo "[devcontainer] Python: .venv + -e .[dev]"
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements-dev.lock
.venv/bin/python -m pip install --quiet --no-deps -e .

# DuckDB's h3 and sqlite extensions (the map's SQL): fetched now rather than
# at the first map request. Not fatal: the tests that need them skip.
.venv/bin/python -c "import duckdb; c = duckdb.connect(); c.sql('INSTALL h3 FROM community'); c.sql('INSTALL sqlite')" \
  || echo "[devcontainer] extensions DuckDB non installées (réseau ?) : la carte les téléchargera"

echo "[devcontainer] front: npm ci, build (the SPA arpent-api serves), Chromium for Playwright"
(cd frontend && npm ci --no-audit --no-fund && npm run build && npx playwright install --with-deps chromium)

# Terminals start with the venv on PATH.
if ! grep -q "arpent devcontainer" "$HOME/.bashrc" 2>/dev/null; then
  cat >> "$HOME/.bashrc" <<RC

# arpent devcontainer
export PATH="$WORKSPACE/.venv/bin:\$PATH"
export VIRTUAL_ENV="$WORKSPACE/.venv"
RC
fi

# `arpent-serve` keeps the site running for a port forward (serve.sh). In
# /usr/local/bin so `coder ssh <espace> -- arpent-serve demo` finds it from the
# home directory, without a login shell.
sudo ln -sfn "$WORKSPACE/.devcontainer/serve.sh" /usr/local/bin/arpent-serve

echo "[devcontainer] prêt — $(.venv/bin/python -V), node $(node --version)"
echo "  héberger la démo : arpent-serve demo  (port 8010, demo@arpent.test / demo password 2026)"
echo "  le site réel : arpent-serve site  (ports 8000 et 8003) ; arpent-serve status | logs | stop"
