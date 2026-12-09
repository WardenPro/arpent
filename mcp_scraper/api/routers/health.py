"""Liveness and readiness probes for compose healthchecks and the smoke tests.

`/healthz` answers as long as the process serves requests — a restart is the
only fix when it doesn't. `/readyz` says whether the data the pages read is
present: a missing DVF file is not a reason to restart the container, but it is
a reason for a deploy script to stop before sending traffic.
"""
from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from fastapi import APIRouter, Response

from .. import spa

router = APIRouter(tags=["health"])


def _version() -> str:
    try:
        return version("lbc-mcp")
    except PackageNotFoundError:  # running from a source tree without install
        return "0+unknown"


def _checks() -> dict[str, bool]:
    # The files the pages actually read: `duck`'s read model (DVF plus the
    # listings SQLite it attaches), looked up at call time so a test or an
    # operator pointing those at another file is what gets checked.
    from ... import duck

    return {
        "listings_db": Path(duck.LISTINGS_DB).exists(),
        "dvf_db": Path(duck.DVF_DB_PATH).exists(),
        "frontend": spa.is_built(),
    }


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "version": _version()}


@router.get("/readyz", responses={503: {"description": "Une base requise est absente"}})
def readyz(response: Response) -> dict:
    checks = _checks()
    # The SPA is optional (an API-only deploy is legitimate); the databases
    # are what every page reads.
    ready = checks["listings_db"] and checks["dvf_db"]
    if not ready:
        response.status_code = 503
    return {"status": "ready" if ready else "not_ready", "checks": checks}
