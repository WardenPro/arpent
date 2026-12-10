"""Tiny `.env` loader shared by the entry points (no extra dependency).

The first of `./.env` and the `.env` at the root of the checkout that exists
is read; a variable already set (and not empty) in the environment wins, as
it does in docker compose and in `arpent-serve`. ARPENT_DOTENV=0 turns it off
(the test suite does, so a developer's `.env` never reaches it). A `.env`
from before the rename, with LBC_* names, is read as ARPENT_*.
"""
from __future__ import annotations

import os
from pathlib import Path

from .paths import adopt_legacy_env, choose, from_image

_ROOT_ENV = Path(__file__).resolve().parent.parent / ".env"


def load(candidates: tuple[Path, ...] | None = None) -> Path | None:
    """Load the first existing candidate into os.environ; return its path."""
    if os.getenv("ARPENT_DOTENV") == "0":
        return None
    for candidate in candidates or (Path.cwd() / ".env", _ROOT_ENV):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text().splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            key = k.strip().removeprefix("export ").strip()
            val = v.strip().strip('"').strip("'")
            # Force-set if missing OR empty (e.g. DISPLAY="" inherited from
            # parent), or if it only holds the Docker image's default.
            if not os.environ.get(key) or key in from_image():
                choose(key, val)
        adopt_legacy_env()
        return candidate
    return None
