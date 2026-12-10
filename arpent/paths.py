"""Where Arpent keeps its files by default, and the names it had before.

The project was called lbc until the rename to Arpent. An install from
before the rename keeps working without touching anything:

* its `LBC_*` variables are read as the `ARPENT_*` of the same name, unless
  that one is set too (`adopt_legacy_env`, run when the package is imported
  and again after a `.env` is loaded). The Docker image's own defaults come
  last: it sets `ARPENT_DEFAULT_X`, never `ARPENT_X`, so the order is
  `ARPENT_X` > `LBC_X` > `ARPENT_DEFAULT_X`, whoever set the first two;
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
# deploy/Dockerfile sets its defaults under this prefix, not as ARPENT_X: a
# value the image chose must never look like one the operator chose.
DEFAULT_PREFIX = "ARPENT_DEFAULT_"
# The ARPENT_X that hold an image default, so a later `.env` or LBC_X still
# replaces them (space-separated names).
FROM_IMAGE = "ARPENT_FROM_IMAGE"


def from_image(environ: MutableMapping[str, str] | None = None) -> set[str]:
    """The ARPENT_X names that hold the image's default, not a choice."""
    env = os.environ if environ is None else environ
    return set(env.get(FROM_IMAGE, "").split())


def choose(name: str, value: str, environ: MutableMapping[str, str] | None = None) -> None:
    """Set `name` as a choice: it no longer counts as the image's default."""
    env = os.environ if environ is None else environ
    env[name] = value
    _remember(env, from_image(env) - {name})


def _remember(env: MutableMapping[str, str], names: set[str]) -> None:
    if names:
        env[FROM_IMAGE] = " ".join(sorted(names))
    else:
        env.pop(FROM_IMAGE, None)


def adopt_legacy_env(environ: MutableMapping[str, str] | None = None) -> None:
    """Fill each ARPENT_X, in this order: its own value, else `LBC_X` (an env
    file from before the rename), else `ARPENT_DEFAULT_X` (the image).

    An image default set as ARPENT_X could not be told apart from an
    operator's choice of the same value: with LBC_APP_DB_URL=postgresql… in
    an env file, the image's SQLite won; with ARPENT_API_HOST=0.0.0.0 in the
    Unraid template and LBC_API_HOST=127.0.0.1 in the shared env file, the
    site answered only to itself. Keeping the image's values under their own
    prefix leaves nothing to guess.
    """
    env = os.environ if environ is None else environ
    image = from_image(env)
    for name, value in list(env.items()):
        if name.startswith(LEGACY_PREFIX):
            new = PREFIX + name[len(LEGACY_PREFIX):]
            if not env.get(new) or new in image:
                env[new] = value
                image.discard(new)
    for name, value in list(env.items()):
        if name.startswith(DEFAULT_PREFIX):
            new = PREFIX + name[len(DEFAULT_PREFIX):]
            if not env.get(new):
                env[new] = value
                image.add(new)
    _remember(env, image)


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
