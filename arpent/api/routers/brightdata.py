"""`/api/v1/admin/brightdata` — the BrightData credentials, typed on the site.

Admins only, CSRF-checked like every write. The values go to the encrypted
vault (`brd_secrets`) and are never sent back: the page sees whether each one
is set, where it comes from, and the last 4 characters of a secret. The audit
log records which fields changed, never what they were changed to (T25).
"""
from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ... import brd_secrets, budget
from ...appdb import accounts
from ...appdb.db import get_db
from ...appdb.models import User
from .. import ratelimit
from ..auth import client_ip, require_admin
from ..schemas import (
    ApiError,
    BrightDataBackends,
    BrightDataField,
    BrightDataIn,
    BrightDataStatus,
    BrightDataTestIn,
    BrightDataTestOut,
)

router = APIRouter(prefix="/api/v1/admin/brightdata", tags=["admin"],
                   responses={401: {"model": ApiError}, 403: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]
TEST_TIMEOUT_S = 40


def env_name(key: str) -> str:
    return f"BRD_{key.upper()}"


def current() -> BrightDataStatus:
    site, readable = brd_secrets.stored()
    fields = []
    for key in BrightDataIn.model_fields:
        name = env_name(key)
        value = brd_secrets.get(name)
        fields.append(BrightDataField(
            key=key, secret=name in brd_secrets.SECRETS, set=bool(value),
            source=brd_secrets.source(name),
            hint=brd_secrets.hint(name, value) if value else None))
    return BrightDataStatus(encryption_ready=brd_secrets.ready(), readable=readable,
                            fields=fields, backends=BrightDataBackends(**brd_secrets.backends()))


@router.get("", response_model=BrightDataStatus)
def status(admin: Admin) -> Any:
    return current()


@router.put("", response_model=BrightDataStatus, responses={400: {"model": ApiError}})
def save(body: BrightDataIn, request: Request, admin: Admin, db: DB) -> Any:
    changes = {env_name(k): v.strip() for k, v in body.model_dump(exclude_unset=True).items()
               if v is not None}
    try:
        changed = brd_secrets.update(changes)
    except brd_secrets.VaultError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if changed:
        accounts.audit(db, "brightdata_updated", user_id=admin.id, ip=client_ip(request),
                       fields=[n.removeprefix("BRD_").lower() for n in changed])
        db.commit()
    return current()


@router.post("/test", response_model=BrightDataTestOut,
             responses={400: {"model": ApiError}, 429: {"model": ApiError}})
async def test(body: BrightDataTestIn, admin: Admin) -> Any:
    """One real request through the chosen backend (billed: a fraction of a cent)."""
    # In a thread: with ARPENT_REDIS_URL the count is a network call, and this
    # handler runs on the event loop.
    if await run_in_threadpool(ratelimit.BRD_TEST.blocked, admin.id):
        raise HTTPException(status_code=429, detail="trop de tests, réessayez dans quelques minutes")
    await run_in_threadpool(ratelimit.BRD_TEST.hit, admin.id)
    started = time.monotonic()
    try:
        async with asyncio.timeout(TEST_TIMEOUT_S):
            ok, detail = await _run(body.kind)
    except TimeoutError:
        ok, detail = False, f"pas de réponse en {TEST_TIMEOUT_S} s"
    except budget.BudgetExceeded:
        ok, detail = False, "plafond journalier atteint : aucun appel envoyé"
    except Exception as e:  # noqa: BLE001 — its type only: a message may quote a URL with a password
        ok, detail = False, type(e).__name__
    return BrightDataTestOut(ok=ok, duration_ms=int((time.monotonic() - started) * 1000),
                             detail=scrub(detail))


async def _run(kind: str) -> tuple[bool, str]:
    if not brd_secrets.backends()[kind]:
        return False, "identifiants incomplets pour ce mode"
    if kind == "unlocker":
        from ... import brd

        return await brd.probe()
    from ...proxy_client import ProxyConfig, probe

    out = await probe(ProxyConfig.from_env(kind))
    if out.get("ok"):
        return True, f"zone {out.get('zone')} : sortie en {out.get('country') or '?'}"
    return False, str(out.get("error") or "échec")[:200]


def scrub(text: str) -> str:
    """Remove any configured secret from a message before it leaves the server."""
    for name in brd_secrets.SECRETS:
        value = brd_secrets.get(name)
        if value and len(value) >= 4:
            text = text.replace(value, "***")
    return text[:300]
