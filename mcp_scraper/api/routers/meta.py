"""`/api/v1/meta` — what this server offers, so the SPA can hide what isn't there."""
from __future__ import annotations

from fastapi import APIRouter

from .health import _version

router = APIRouter(prefix="/api/v1", tags=["meta"])


@router.get("/meta")
def meta() -> dict:
    # Features flip to True as their lot lands (docs/PLAN-WEB.md). The SPA
    # renders a disabled entry rather than a page that 404s.
    return {
        "version": _version(),
        "features": {
            "listings": True,
            "accounts": True,
            "assistant": False,
            "documents": False,
            "notifications": False,
        },
        "legacy_map": "/legacy",
    }
