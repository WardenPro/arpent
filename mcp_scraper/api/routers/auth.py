"""`/api/v1/auth` — login, logout, registration through an invite link, and a
password reset through a link an admin made."""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from sqlalchemy.orm import Session

from ...appdb import accounts
from ...appdb.db import get_db
from ...appdb.models import User
from .. import auth, ratelimit
from ..schemas import ApiError, InviteInfo, LoginIn, Me, RegisterIn, ResetIn, ResetInfo

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

DB = Annotated[Session, Depends(get_db)]
_429: dict[int | str, dict[str, Any]] = {429: {"model": ApiError, "description": "Trop de tentatives"}}


def _me(user: User, csrf: str) -> Me:
    return Me(id=user.id, email=user.email, name=user.name, is_admin=user.is_admin, csrf_token=csrf)


def _start_session(db: Session, request: Request, response: Response, user: User) -> Me:
    new = accounts.open_session(db, user, request.headers.get("user-agent"))
    auth.set_session_cookie(response, new.token, accounts.SESSION_DAYS * 86400)
    return _me(user, new.csrf_token)


@router.post("/login", response_model=Me, responses={400: {"model": ApiError}, 401: {"model": ApiError}, **_429})
def login(body: LoginIn, request: Request, response: Response, db: DB) -> Any:
    ip = auth.client_ip(request)
    keys = (f"ip:{ip}", f"email:{body.email.strip().lower()}")
    if ratelimit.LOGIN.blocked(*keys):
        accounts.audit(db, "login_throttled", ip=ip)
        db.commit()
        raise HTTPException(status_code=429, detail="trop de tentatives, réessayez dans quelques minutes")
    user = accounts.authenticate(db, body.email, body.password)
    if user is None:
        ratelimit.LOGIN.hit(*keys)
        accounts.audit(db, "login_failed", ip=ip)
        db.commit()
        # Same message for an unknown e-mail and a wrong password.
        raise HTTPException(status_code=401, detail="e-mail ou mot de passe incorrect")
    ratelimit.LOGIN.reset(*keys)
    me = _start_session(db, request, response, user)
    accounts.audit(db, "login", user_id=user.id, ip=ip)
    db.commit()
    return me


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, db: DB) -> None:
    token = request.cookies.get(auth.COOKIE)
    if token:
        accounts.close_session(db, token)
        user = request.state.user
        accounts.audit(db, "logout", user_id=user.id if user else None, ip=auth.client_ip(request))
        db.commit()
    auth.clear_session_cookie(response)


@router.get("/invite/{token}", response_model=InviteInfo, responses={404: {"model": ApiError}, **_429})
def invite(token: Annotated[str, Path(max_length=100)], request: Request, db: DB) -> Any:
    ip = f"ip:{auth.client_ip(request)}"
    if ratelimit.REGISTER.blocked(ip):
        raise HTTPException(status_code=429, detail="trop de tentatives")
    ratelimit.REGISTER.hit(ip)
    found = accounts.pending_invite(db, token)
    if found is None:
        raise HTTPException(status_code=404, detail="invitation invalide ou expirée")
    return InviteInfo(email=found.email, expires_at=found.expires_at)


@router.post("/register", response_model=Me, responses={
    400: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError},
    409: {"model": ApiError}, **_429})
def register(body: RegisterIn, request: Request, response: Response, db: DB) -> Any:
    ip = auth.client_ip(request)
    if ratelimit.REGISTER.blocked(f"ip:{ip}"):
        raise HTTPException(status_code=429, detail="trop de tentatives")
    ratelimit.REGISTER.hit(f"ip:{ip}")
    try:
        user = accounts.accept_invite(db, body.token, body.email, body.name, body.password)
    except accounts.AccountError as e:
        db.rollback()
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    me = _start_session(db, request, response, user)
    accounts.audit(db, "register", user_id=user.id, ip=ip)
    db.commit()
    return me


@router.get("/reset/{token}", response_model=ResetInfo, responses={404: {"model": ApiError}, **_429})
def reset_info(token: Annotated[str, Path(max_length=100)], request: Request, db: DB) -> Any:
    ip = f"ip:{auth.client_ip(request)}"
    if ratelimit.REGISTER.blocked(ip):
        raise HTTPException(status_code=429, detail="trop de tentatives")
    ratelimit.REGISTER.hit(ip)
    found = accounts.pending_reset(db, token)
    if found is None:
        raise HTTPException(status_code=404, detail="lien invalide ou expiré")
    reset, user = found
    return ResetInfo(email=user.email, expires_at=reset.expires_at)


@router.post("/reset", response_model=Me, responses={
    400: {"model": ApiError}, 404: {"model": ApiError}, **_429})
def reset(body: ResetIn, request: Request, response: Response, db: DB) -> Any:
    ip = auth.client_ip(request)
    if ratelimit.REGISTER.blocked(f"ip:{ip}"):
        raise HTTPException(status_code=429, detail="trop de tentatives")
    ratelimit.REGISTER.hit(f"ip:{ip}")
    try:
        user = accounts.use_reset(db, body.token, body.password)
    except accounts.AccountError as e:
        db.rollback()
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    # Signed in with the new password: the link was the proof of identity.
    me = _start_session(db, request, response, user)
    ratelimit.LOGIN.reset(f"email:{user.email}")
    accounts.audit(db, "password_reset", user_id=user.id, ip=ip)
    db.commit()
    return me
