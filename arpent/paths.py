"""Where Arpent keeps its files by default, and the names it had before.

The project was called lbc until the rename to Arpent. An install from
before the rename keeps working without touching anything:

* its `LBC_*` variables are read as the `ARPENT_*` of the same name, unless
  that one was chosen too (`adopt_legacy_env`, run when the package is
  imported and again after a `.env` is loaded). A default the Docker image
  sets is not a choice: an `LBC_*` from an env file replaces it;
* its `~/.lbc-cache` (listings, app database, documents…) and `~/lbc/.cache`
  (DVF) stay in use as long as the new `~/.arpent` and `~/arpent/.cache` do
  not exist (`data_home`, `dvf_home`).
"""
from __future__ import annotations

import os
from collections.abc import MutableMapping
from pathlib import Path

PREFIX = "ARPENT_"
LEGACY_PREFIX = "LBC_"
# Set by deploy/Dockerfile: the `ARPENT_X=value` pairs of its own `ENV`.
IMAGE_DEFAULTS = "ARPENT_IMAGE_DEFAULTS"


def image_defaults(environ: MutableMapping[str, str]) -> dict[str, str]:
    """The values the Docker image set, by name (empty outside the image)."""
    pairs = (item.partition("=") for item in environ.get(IMAGE_DEFAULTS, "").split())
    return {name: value for name, sep, value in pairs if sep}


def adopt_legacy_env(environ: MutableMapping[str, str] | None = None) -> None:
    """Copy each `LBC_X` into `ARPENT_X` when `ARPENT_X` is unset or empty, or
    still holds the image's default.

    The image sets `ARPENT_CACHE_DB=/data/listings.db`; a container started
    with an env file from before the rename says `LBC_CACHE_DB=…` and means
    it. Without the second rule the image's default won and the worker ran on
    an empty SQLite database instead of the Postgres the env file names.
    """
    env = os.environ if environ is None else environ
    defaults = image_defaults(env)
    for name, value in list(env.items()):
        if name.startswith(LEGACY_PREFIX):
            new = PREFIX + name[len(LEGACY_PREFIX):]
            current = env.get(new)
            if not current or defaults.get(new) == current:
                env[new] = value


def prefer(new: Path, legacy: Path) -> Path:
    """`new`, unless only the pre-rename `legacy` exists."""
    return legacy if not new.exists() and legacy.exists() else new


def data_home() -> Path:
    """The listings, app database, documents and images: `~/.arpent`."""
    home = Path.home()
    return prefer(home / ".arpent", home / ".lbc-cache")


def dvf_home() -> Path:
    """The DVF database the builder writes: `~/arpent/.cache/dvf`."""
    home = Path.home()
    return prefer(home / "arpent" / ".cache" / "dvf", home / "lbc" / ".cache" / "dvf")
