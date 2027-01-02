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
from ..paywall import plan_out
from ..schemas import ApiError, InviteInfo, LoginIn, Me, RegisterIn, ResetIn, ResetInfo

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

DB = Annotated[Session, Depends(get_db)]
_429: dict[int | str, dict[str, Any]] = {429: {"model": ApiError, "description": "Trop de tentatives"}}


def me_out(user: User, csrf: str) -> Me:
    return Me(id=user.id, email=user.email, name=user.name, is_admin=user.is_admin,
              plan=plan_out(user), csrf_token=csrf)


def _start_session(db: Session, request: Request, response: Response, user: User) -> Me:
    new = accounts.open_session(db, user, request.headers.get("user-agent"))
    auth.set_session_cookie(response, new.token, accounts.SESSION_DAYS * 86400)
    return me_out(user, new.csrf_token)


@router.post("/login", response_model=Me, responses={400: {"model": ApiError}, 401: {"model": ApiError}, **_429})
def login(body: LoginIn, request: Request, response: Response, db: DB) -> Any:
    ip = auth.client_ip(request)
    keys = (f"ip:{ip}", f"email:{body.email.strip().lower()}")
    # Counted before the password is verified, not after it failed: of the
    # guesses that arrive at the same instant, only `limit` get verified. A
    # failure leaves its attempt counted; a success clears the windows.
    if not ratelimit.LOGIN.take(*keys):
        accounts.audit(db, "login_throttled", ip=ip)
        db.commit()
        raise HTTPException(status_code=429, detail="trop de tentatives, réessayez dans quelques minutes")
    user = accounts.authenticate(db, body.email, body.password)
    if user is None:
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


def _check_link_rate(request: Request) -> str:
    ip = auth.client_ip(request)
    key = f"ip:{ip}"
    if not ratelimit.REGISTER.take(key):
        raise HTTPException(status_code=429, detail="trop de tentatives")
    return ip


@router.get("/invite/{token}", response_model=InviteInfo, responses={404: {"model": ApiError}, **_429})
def invite(token: Annotated[str, Path(max_length=100)], request: Request, db: DB) -> Any:
    _check_link_rate(request)
    found = accounts.pending_invite(db, token)
    if found is None:
        raise HTTPException(status_code=404, detail="invitation invalide ou expirée")
    return InviteInfo(email=found.email, expires_at=found.expires_at)


@router.post("/register", response_model=Me, responses={
    400: {"model": ApiError}, 403: {"model": ApiError}, 404: {"model": ApiError},
    409: {"model": ApiError}, **_429})
def register(body: RegisterIn, request: Request, response: Response, db: DB) -> Any:
    ip = _check_link_rate(request)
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
    _check_link_rate(request)
    found = accounts.pending_reset(db, token)
    if found is None:
        raise HTTPException(status_code=404, detail="lien invalide ou expiré")
    reset, user = found
    return ResetInfo(email=user.email, expires_at=reset.expires_at)


@router.post("/reset", response_model=Me, responses={
    400: {"model": ApiError}, 404: {"model": ApiError}, **_429})
def reset(body: ResetIn, request: Request, response: Response, db: DB) -> Any:
    ip = _check_link_rate(request)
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
