"""`/api/v1/admin` — accounts, invitations, quotas and the site's health.

Every route requires an admin session (`require_admin`): a member gets 403.
An admin cannot disable, demote or delete their own account, so the site can
never be left without one by a slip of the mouse.
"""
from __future__ import annotations

import asyncio
import os
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ... import budget
from ...appdb import accounts, db as appdb, plan, spend
from ...appdb.db import get_db
from ...appdb.models import (
    Agent,
    AgentRun,
    AgentSchedule,
    Chat,
    Invite,
    PriceWatchDay,
    User,
    now,
)
from ...assistant import agents, config as cfg, runs
from ...assistant.providers.base import Message, ProviderError
from ...documents import store as doc_store
from ..auth import client_ip, require_admin
from ..schemas import (
    ApiError,
    InviteCreated,
    InviteIn,
    McpStatus,
    ModelRenameIn,
    PendingInvite,
    PriceWatchStatus,
    ProviderStatus,
    ProviderTestIn,
    ProviderTestOut,
    ResetCreated,
    RunSpend,
    ServiceStatus,
    SpendLine,
    SpendReport,
    UserOut,
    UserPatch,
)
from .chats import assistant
from .health import _checks
from .me import month_out

router = APIRouter(prefix="/api/v1/admin", tags=["admin"],
                   responses={401: {"model": ApiError}, 403: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
Admin = Annotated[User, Depends(require_admin)]
UserId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]
InviteId = Annotated[str, Path(max_length=64, pattern=r"^[a-f0-9]{64}$")]
_404: dict[int | str, dict[str, Any]] = {404: {"model": ApiError}}
_400: dict[int | str, dict[str, Any]] = {400: {"model": ApiError}}
MCP_TIMEOUT_S = 5
TEST_TIMEOUT_S = 30


def _public_url() -> str:
    return os.getenv("ARPENT_PUBLIC_URL", "http://127.0.0.1:8003").rstrip("/")


def invite_url(token: str) -> str:
    return f"{_public_url()}/invitation/{token}"


def reset_url(token: str) -> str:
    return f"{_public_url()}/reinitialiser/{token}"


def _user_out(db: Session, user: User) -> UserOut:
    out = UserOut.model_validate(user, from_attributes=True)
    out.month = month_out(db, user)
    return out


def _target(db: Session, user_id: str) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="compte introuvable")
    return user


@router.post("/invites", response_model=InviteCreated, status_code=201, responses=_400)
def create_invite(body: InviteIn, request: Request, admin: Admin, db: DB) -> Any:
    try:
        token, invite = accounts.create_invite(db, admin, body.email, body.days)
    except accounts.AccountError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    accounts.audit(db, "invite_created", user_id=admin.id, ip=client_ip(request), email=invite.email)
    db.commit()
    return InviteCreated(token=token, url=invite_url(token), expires_at=invite.expires_at)


@router.get("/invites", response_model=list[PendingInvite])
def pending_invites(admin: Admin, db: DB) -> Any:
    rows = db.scalars(select(Invite).where(Invite.used_at.is_(None), Invite.expires_at > now())
                      .order_by(Invite.created_at.desc())).all()
    return [PendingInvite.model_validate(i, from_attributes=True) for i in rows]


@router.delete("/invites/{invite_id}", status_code=204, responses=_404)
def revoke_invite(invite_id: InviteId, request: Request, admin: Admin, db: DB) -> None:
    invite = db.get(Invite, invite_id)
    if invite is None or invite.used_at is not None:
        raise HTTPException(status_code=404, detail="invitation introuvable")
    db.delete(invite)
    accounts.audit(db, "invite_revoked", user_id=admin.id, ip=client_ip(request))
    db.commit()


@router.get("/users", response_model=list[UserOut])
def users(admin: Admin, db: DB) -> Any:
    rows = db.scalars(select(User).order_by(User.created_at)).all()
    return [_user_out(db, u) for u in rows]


@router.patch("/users/{user_id}", response_model=UserOut, responses={**_400, **_404})
def edit_user(user_id: UserId, body: UserPatch, request: Request, admin: Admin, db: DB) -> Any:
    user = _target(db, user_id)
    changes = body.model_dump(exclude_unset=True)
    if user.id == admin.id and (changes.get("disabled") or changes.get("is_admin") is False):
        raise HTTPException(status_code=400, detail="vous ne pouvez pas retirer votre propre accès")
    had_all = plan.full(user)
    for field in ("disabled", "is_admin", "subscribed"):
        if changes.get(field) is not None:
            setattr(user, field, changes[field])
    if had_all and not plan.full(user):
        plan.close(db, user)
    # null is meaningful here (back to the default), hence model_fields_set.
    for field in ("quota_questions", "quota_usd", "quota_tokens"):
        if field in changes:
            setattr(user, field, changes[field])
    if changes.get("disabled"):
        accounts.end_sessions(db, user)
    accounts.audit(db, "user_edited", user_id=admin.id, ip=client_ip(request), target=user.id,
                   fields=sorted(changes))
    db.commit()
    return _user_out(db, user)


@router.post("/users/{user_id}/reset-link", response_model=ResetCreated, status_code=201,
             responses={**_400, **_404})
def reset_link(user_id: UserId, request: Request, admin: Admin, db: DB) -> Any:
    """A single-use link to set a new password, handed over by hand: the
    site needs no SMTP for a person locked out of their account."""
    target = _target(db, user_id)
    if target.disabled:
        raise HTTPException(status_code=400, detail="compte désactivé : réactivez-le d'abord")
    token, found = accounts.create_reset(db, admin, target)
    accounts.audit(db, "reset_link_created", user_id=admin.id, ip=client_ip(request), target=target.id)
    db.commit()
    return ResetCreated(url=reset_url(token), expires_at=found.expires_at)


@router.delete("/users/{user_id}", status_code=204, responses={**_400, **_404})
def delete_user(user_id: UserId, request: Request, admin: Admin, db: DB) -> None:
    user = _target(db, user_id)
    if user.id == admin.id:
        raise HTTPException(status_code=400, detail="vous ne pouvez pas supprimer votre propre compte")
    docs = accounts.delete_user(db, user)
    accounts.audit(db, "user_deleted", user_id=admin.id, ip=client_ip(request), target=user_id)
    db.commit()
    # Files after the commit: a failed deletion must not leave rows pointing
    # at removed files; a leftover file is only disk, in a folder no route serves.
    for doc_id in docs:
        doc_store.remove(user_id, doc_id)
    doc_store.remove_folder(user_id)


async def _mcp(request: Request) -> McpStatus:
    try:
        async with asyncio.timeout(MCP_TIMEOUT_S):
            async with assistant(request).tools(agents.policy(None)) as box:
                return McpStatus(ok=box is not None, tools=len(await box.tools()) if box else 0)
    except Exception:  # noqa: BLE001 — any failure reads as « down »
        return McpStatus(ok=False)


def _brightdata() -> tuple[float, float | None]:
    try:
        return round(budget.spent_usd(), 4), budget.max_usd()
    except budget.BudgetExceeded:  # a malformed ceiling: shown as none
        return round(budget.spent_usd(), 4), None


def _price_watch() -> PriceWatchStatus | None:
    """The last pass of the re-reading, and today's figures: a new day starts
    at zero before its first pass, and under its ceilings."""
    with appdb.session() as db:
        # equivalent mutant: `scalar` keeps the first row, the limit only spares reading the others
        row = db.scalar(select(PriceWatchDay).order_by(PriceWatchDay.day.desc()).limit(1))
        if row is None:
            return None
        today = row.day == budget.utc_day(now())
        return PriceWatchStatus.model_validate({
            "last_pass_at": row.last_pass_at,
            "favorites": row.favorites if today else 0,
            "areas": row.areas if today else 0,
            "spent_usd": round(row.usd, 4) if today else 0.0,
            "ceiling_usd": row.ceiling_usd,
            "stopped": None if not today and row.stopped in ("ceiling", "global_ceiling")
            else row.stopped,
            "paused_until": row.paused_until})


@router.get("/status", response_model=ServiceStatus)
async def status(request: Request, admin: Admin) -> Any:
    config = assistant(request).config
    providers = [ProviderStatus(name=name, type=spec.type, models=[f"{name}/{m}" for m in spec.models],
                                labels=[ms.label or m for m, ms in spec.models.items()],
                                vision=[ms.vision for ms in spec.models.values()],
                                key_set=spec.env_var is None or spec.key() is not None)
                 for name, spec in config.providers.items()]
    spent, ceiling = _brightdata()
    return ServiceStatus(release=os.getenv("ARPENT_RELEASE") or None,
                         providers=providers, problems=config.problems,
                         default_model=config.default_model, mcp=await _mcp(request),
                         databases=_checks(), brightdata_today_usd=spent,
                         brightdata_max_usd=ceiling, price_watch=_price_watch())


@router.put("/providers/model", response_model=ServiceStatus, responses=_400)
async def rename_model(body: ModelRenameIn, request: Request, admin: Admin, db: DB) -> Any:
    """Give a configured model its provider's new slug, e.g. when a free variant
    is withdrawn, and/or the name the picker shows (`label`), and/or whether it
    reads images (`vision`: a pasted image is then sent to it). `providers.yaml` is
    rewritten on those lines (and the default or specialists' model if they named
    it), then read again; the conversations, agents, runs and schedules that used
    the old name move to the new one."""
    helper = assistant(request)
    provider, _, old = body.model.partition("/")
    if provider not in helper.config.providers or old not in helper.config.providers[provider].models:
        raise HTTPException(status_code=400, detail="modèle inconnu")
    new = body.name.strip()
    label = body.label.strip() if body.label is not None else None
    if label == helper.config.providers[provider].models[old].label:
        label = None  # unchanged
    vision = body.vision
    if vision == helper.config.providers[provider].models[old].vision:
        vision = None  # unchanged
    if new == old and label is None and vision is None:
        return await status(request, admin)
    path = cfg.config_path()
    try:
        text = path.read_text(encoding="utf-8")
        if new != old:
            text = cfg.rename_model(text, provider, old, new)
        if label is not None:
            text = cfg.set_label(text, provider, new, label)
        if vision is not None:
            text = cfg.set_vision(text, provider, new, vision)
        path.write_text(text, encoding="utf-8")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except OSError as e:
        raise HTTPException(status_code=400,
                            detail=f"{path.name} n'a pas pu être réécrit ({type(e).__name__})") from e
    helper.config = cfg.load(path)
    before, after = body.model, f"{provider}/{new}"
    if new != old:
        for table in (Chat, Agent, AgentRun, AgentSchedule):
            db.execute(update(table).where(table.model == before).values(model=after))
        db.execute(update(Chat).where(Chat.council_model == before).values(council_model=after))
        accounts.audit(db, "model_renamed", user_id=admin.id, ip=client_ip(request),
                       before=before, after=after)
    if label is not None:
        accounts.audit(db, "model_relabeled", user_id=admin.id, ip=client_ip(request),
                       model=after, label=label)
    if vision is not None:
        accounts.audit(db, "model_vision_set", user_id=admin.id, ip=client_ip(request),
                       model=after, vision=vision)
    db.commit()
    return await status(request, admin)


@router.post("/providers/test", response_model=ProviderTestOut, responses=_400)
async def test_provider(body: ProviderTestIn, request: Request, admin: Admin) -> Any:
    """One tiny real call to the model: a few tokens, never tools. Its cost
    is not counted against anybody's month (no chat, no usage row)."""
    helper = assistant(request)
    try:
        _, provider, _ = helper.provider(body.model)
    except (KeyError, StopIteration):
        raise HTTPException(status_code=400, detail="modèle inconnu") from None
    started = time.monotonic()
    try:
        async with asyncio.timeout(TEST_TIMEOUT_S):
            async for _ in provider.stream([Message("user", "Réponds juste : OK.")], [], 16):
                pass
    except ProviderError as e:  # its message is safe to show (no key, no URL)
        return ProviderTestOut(ok=False, duration_ms=_ms(started), error=str(e)[:300])
    except TimeoutError:
        return ProviderTestOut(ok=False, duration_ms=_ms(started), error="pas de réponse en 30 s")
    except Exception as e:  # noqa: BLE001 — anything else: its type only, never its text
        return ProviderTestOut(ok=False, duration_ms=_ms(started), error=type(e).__name__)
    return ProviderTestOut(ok=True, duration_ms=_ms(started))


DAY = 86_400


_NO_CALL = runs.Spend(0, 0, 0, 0, 0, 0.0)  # a run that made no call


@router.get("/usage", response_model=SpendReport)
def usage(admin: Admin, db: DB, days: int = Query(30, ge=1, le=366)) -> Any:
    """What the assistant spent over the last `days`: in total, per agent, and per
    recent run. The cache rate is the share of input tokens read back from the prompt
    cache. No question and no person is named: only agents, runs and their cost. A
    run's figures are those of `runs.spend`, the same as its own cost."""
    report = spend.report(db, now() - days * DAY)
    per_run = runs.spend(db, [run for run, _ in report.runs])
    return SpendReport(
        days=days, total=SpendLine(**_fields(report.total.label, report.total)),
        agents=[SpendLine(**_fields(s.label, s)) for s in report.agents],
        runs=[RunSpend(**_fields(label, per_run.get(run.id, _NO_CALL)), id=run.id,
                       status=run.status, created_at=run.created_at)
              for run, label in report.runs])


def _fields(label: str, s: spend.Line | runs.Spend) -> dict[str, Any]:
    tokens_in = s.input_tokens
    return {"label": label, "calls": s.calls, "input_tokens": tokens_in,
            "cache_read_tokens": s.cache_read_tokens, "cache_write_tokens": s.cache_write_tokens,
            "output_tokens": s.output_tokens,
            "cache_rate": s.cache_read_tokens / tokens_in if tokens_in else 0.0,
            "cost_usd": s.cost_usd}


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
