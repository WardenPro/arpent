"""Loading DuckDB extensions without assuming outbound network access.

`INSTALL h3 FROM community` reaches community-extensions.duckdb.org every time
it runs, and it fails closed in two situations this project actually hits:

1. A box with restricted egress — CI, a container, a cloud sandbox. The map
   endpoints and the H3 builder then die at connect time with a bare
   `HTTPException: HTTP 403`, which says nothing about how to fix it.
2. A cold start where the extension is *already* on disk. The round trip is
   pure latency; `LOAD` alone would have worked.

So the order is: `LOAD` first (installed → no network at all), then `LOAD`
from a read-only directory of installed extensions if the operator names one,
then a local repository if the operator points at one, then the upstream
repository. When
all of them fail we raise `ExtensionUnavailable` naming every attempt, so a
caller can skip the H3-dependent path instead of reporting a network error as
a data error.

To pre-seed an offline machine, drop the `.duckdb_extension` files in a
directory laid out the way DuckDB expects (`<repo>/v<version>/<platform>/`)
and export:

    ARPENT_DUCKDB_EXTENSION_REPO=/opt/duckdb-extensions

A repository only serves `INSTALL`, which re-checks signatures and refuses a
community extension copied from another machine's install. The image instead
names its own install, readable by any uid, so a container run as another
user (whose $HOME has no extensions) loads them in place:

    ARPENT_DUCKDB_EXTENSION_DIR=/home/arpent/.duckdb/extensions
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

log = logging.getLogger(__name__)

#: Local (or mirrored) extension repository, used before the upstream one.
EXTENSION_REPO_ENV = "ARPENT_DUCKDB_EXTENSION_REPO"
#: Directory of already installed extensions (DuckDB's extension_directory),
#: loaded in place when $HOME has none.
EXTENSION_DIR_ENV = "ARPENT_DUCKDB_EXTENSION_DIR"

# Extension names are interpolated into SQL — DuckDB has no parameter slot for
# them — so they are constrained to what an extension name can actually be.
_NAME_RE = re.compile(r"\A[a-z0-9_]+\Z")


class ExtensionUnavailable(RuntimeError):
    """A DuckDB extension could be neither loaded nor installed."""

    def __init__(self, name: str, attempts: list[str]) -> None:
        self.name = name
        self.attempts = attempts
        super().__init__(
            f"DuckDB extension {name!r} is unavailable. Tried:\n  "
            + "\n  ".join(attempts)
            + f"\nIf this machine has no access to the extension repository, "
            f"install {name} once on a machine that does and either copy "
            f"~/.duckdb/extensions across or point {EXTENSION_REPO_ENV} at a "
            f"local mirror."
        )


def load_extension(con: Any, name: str, *, community: bool = False) -> None:
    """Make `name` available on `con`, trying the cheapest source first.

    `community=True` for extensions published in the community repository
    (h3); the default targets the core repository (sqlite, httpfs).

    Raises `ExtensionUnavailable` if every source fails.
    """
    if not _NAME_RE.match(name):
        raise ValueError(f"not a DuckDB extension name: {name!r}")

    attempts: list[str] = []

    # Already installed in ~/.duckdb/extensions — the common case, and the only
    # one that touches no network.
    try:
        con.execute(f"LOAD {name}")
        return
    except Exception as e:
        attempts.append(f"LOAD {name} → {type(e).__name__}: {e}")

    # Installed somewhere else, readable but not ours: the image's own install
    # seen from a container run as another uid. Undone when it does not hold
    # the extension, so an INSTALL below writes where it normally would.
    ext_dir = os.getenv(EXTENSION_DIR_ENV, "").strip()
    if ext_dir:
        if "'" in ext_dir:
            raise ValueError(f"{EXTENSION_DIR_ENV} may not contain a quote: {ext_dir!r}")
        try:
            con.execute(f"SET extension_directory = '{ext_dir}'")
            con.execute(f"LOAD {name}")
            return
        except Exception as e:
            attempts.append(f"LOAD {name} from {ext_dir} → {type(e).__name__}: {e}")
            con.execute("RESET extension_directory")

    sources = []
    repo = os.getenv(EXTENSION_REPO_ENV, "").strip()
    if repo:
        if "'" in repo:
            raise ValueError(f"{EXTENSION_REPO_ENV} may not contain a quote: {repo!r}")
        sources.append(f"INSTALL {name} FROM '{repo}'")
    sources.append(f"INSTALL {name} FROM community" if community else f"INSTALL {name}")

    for sql in sources:
        try:
            con.execute(sql)
            con.execute(f"LOAD {name}")
            log.debug("duckdb: %s", sql)
            return
        except Exception as e:
            attempts.append(f"{sql} → {type(e).__name__}: {e}")

    raise ExtensionUnavailable(name, attempts)
