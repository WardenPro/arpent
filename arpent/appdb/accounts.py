"""Accounts: passwords, sessions, invitations, reset links, and the audit trail.

Tokens (session cookie, invite and reset links) are random 256-bit strings
handed to the browser once; the database keeps only their SHA-256, so reading
`app.db` does not let anyone log in, register or reset a password.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any, Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .models import (
    AuditLog,
    Document,
    Invite,
    PasswordReset,
    ToolCallLog,
    Usage,
    User,
    UserSession,
    now,
)

SESSION_DAYS = 30
# A session nobody used for a week ends, whatever its 30 days say: a laptop
# left signed in somewhere does not stay a way in for a month.
IDLE_DAYS = 7
INVITE_DAYS = 7
# A reset link is handed over by hand (message, phone): a day is enough.
RESET_HOURS = 24
# Refresh `last_seen_at` at most this often: one write per page view would
# turn every read into a write on SQLite.
TOUCH_EVERY_S = 300
MIN_PASSWORD = 10
MAX_PASSWORD = 256

_hasher = PasswordHasher()
# Verified when the e-mail is unknown, so a wrong e-mail costs the same
# argon2 time as a wrong password and response timing does not reveal
# which accounts exist.
_DUMMY_HASH = _hasher.hash("dummy password, never matches")


class AccountError(ValueError):
    """A refusal to show the user as is (French, no internals).

    `status` is the HTTP answer: 400 only for a value the person typed wrong;
    an invitation that does not exist, belongs to another address or an
    address already taken are answers about state, not malformed requests
    (the fuzzer flagged a schema-valid body answered 400)."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def normalize_email(email: str) -> str:
    email = email.strip().lower()
    if "@" not in email or len(email) > 254 or email.startswith("@") or email.endswith("@"):
        raise AccountError("adresse e-mail invalide")
    return email


def check_password(password: str) -> None:
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise AccountError(f"le mot de passe doit faire entre {MIN_PASSWORD} et {MAX_PASSWORD} caractères")


def audit(db: Session, action: str, *, user_id: Optional[str] = None, ip: Optional[str] = None,
          **detail: Any) -> None:
    db.add(AuditLog(action=action, user_id=user_id, ip=ip,
                    detail=json.dumps(detail, ensure_ascii=False) if detail else None))


def create_user(db: Session, email: str, name: str, password: str, *, is_admin: bool = False,
                subscribed: bool = False) -> User:
    email = normalize_email(email)
    check_password(password)
    name = name.strip()[:80] or email.split("@")[0]
    if db.scalar(select(User).where(User.email == email)):
        raise AccountError("un compte existe déjà pour cette adresse", 409)
    user = User(email=email, name=name, password_hash=_hasher.hash(password), is_admin=is_admin,
                subscribed=subscribed)
    db.add(user)
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> Optional[User]:
    try:
        email = normalize_email(email)
    except AccountError:
        email = ""
    user = db.scalar(select(User).where(User.email == email)) if email else None
    try:
        _hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return None
    if user is None or user.disabled:
        return None
    if _hasher.check_needs_rehash(user.password_hash):
        user.password_hash = _hasher.hash(password)
    return user


@dataclass(frozen=True)
class NewSession:
    token: str
    csrf_token: str
    expires_at: int


def open_session(db: Session, user: User, user_agent: Optional[str] = None) -> NewSession:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    expires = now() + SESSION_DAYS * 86400
    db.add(UserSession(id=digest(token), user_id=user.id, csrf_token=csrf, expires_at=expires,
                       user_agent=(user_agent or "")[:200] or None))
    return NewSession(token, csrf, expires)


def resolve_session(db: Session, token: str) -> Optional[tuple[UserSession, User]]:
    """The live session and its user for a cookie value, or None."""
    if not token or len(token) > 100:
        return None
    found = db.get(UserSession, digest(token))
    if found is None:
        return None
    t = now()
    user = db.get(User, found.user_id)
    idle = t - found.last_seen_at > IDLE_DAYS * 86400
    if found.expires_at <= t or idle or user is None or user.disabled:
        db.delete(found)
        db.commit()
        return None
    if t - found.last_seen_at > TOUCH_EVERY_S:
        found.last_seen_at = t
        db.commit()
    return found, user


def csrf_ok(session: UserSession, header: Optional[str]) -> bool:
    return bool(header) and hmac.compare_digest(session.csrf_token, header or "")


def close_session(db: Session, token: str) -> None:
    db.execute(delete(UserSession).where(UserSession.id == digest(token)))


def create_invite(db: Session, created_by: Optional[User], email: Optional[str] = None,
                  days: int = INVITE_DAYS) -> tuple[str, Invite]:
    token = secrets.token_urlsafe(32)
    invite = Invite(id=digest(token), email=normalize_email(email) if email else None,
                    created_by=created_by.id if created_by else None,
                    expires_at=now() + days * 86400)
    db.add(invite)
    return token, invite


def pending_invite(db: Session, token: str) -> Optional[Invite]:
    if not token or len(token) > 100:
        return None
    invite = db.get(Invite, digest(token))
    if invite is None or invite.used_at is not None or invite.expires_at <= now():
        return None
    return invite


def accept_invite(db: Session, token: str, email: str, name: str, password: str) -> User:
    invite = pending_invite(db, token)
    if invite is None:
        raise AccountError("invitation invalide ou expirée", 404)
    # An invite issued for an address can only open that address's account.
    if invite.email and normalize_email(email) != invite.email:
        raise AccountError("cette invitation est réservée à une autre adresse", 403)
    user = create_user(db, email, name, password)
    invite.used_at = now()
    invite.used_by = user.id
    return user


def delete_user(db: Session, user: User) -> list[str]:
    """Delete an account and everything it owns; returns the ids of its
    documents, whose files the caller removes once the deletion is committed.

    The database cascades from `users` (sessions, favourites, searches,
    chats, agents, documents, notifications). Usage and tool-call rows carry
    no foreign key (they outlive a chat), so they go explicitly. The audit
    log stays: it is the trace of who did what (T14)."""
    docs = list(db.scalars(select(Document.id).where(Document.user_id == user.id)))
    db.execute(delete(Usage).where(Usage.user_id == user.id))
    db.execute(delete(ToolCallLog).where(ToolCallLog.user_id == user.id))
    db.delete(user)
    return docs


def end_sessions(db: Session, user: User) -> None:
    """Sign a person out everywhere (account disabled or deleted)."""
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))


def public_id(session: UserSession) -> str:
    """How a session is named to its owner: a hash of the stored hash. The
    stored id is the cookie's SHA-256; showing it would hand out the very
    key a stolen database row is looked up by."""
    return digest(session.id)[:32]


def own_sessions(db: Session, user: User) -> list[UserSession]:
    t = now()
    rows = db.scalars(select(UserSession).where(UserSession.user_id == user.id)
                      .order_by(UserSession.last_seen_at.desc()))
    return [r for r in rows if r.expires_at > t and t - r.last_seen_at <= IDLE_DAYS * 86400]


def revoke_session(db: Session, user: User, sid: str) -> bool:
    """Ends one of the user's own sessions; False if they have none by that id."""
    for found in own_sessions(db, user):
        if hmac.compare_digest(public_id(found), sid):
            db.delete(found)
            return True
    return False


def change_password(db: Session, user: User, current: str, new: str, keep: UserSession) -> None:
    """The person's own change: the current password is required (a session
    left open is not enough), and every other session ends — whoever else
    held one loses it with the old password."""
    # The caller's `user` comes from the session middleware's own database
    # session, closed since: changes to it would not be saved.
    user = db.get(User, user.id) or user
    try:
        _hasher.verify(user.password_hash, current)
    except (VerificationError, InvalidHashError) as e:
        raise AccountError("mot de passe actuel incorrect", 403) from e
    check_password(new)
    user.password_hash = _hasher.hash(new)
    db.execute(delete(UserSession).where(UserSession.user_id == user.id, UserSession.id != keep.id))


def create_reset(db: Session, created_by: Optional[User], user: User) -> tuple[str, PasswordReset]:
    """A new link for `user`; any older unused one stops working."""
    db.execute(delete(PasswordReset).where(PasswordReset.user_id == user.id,
                                           PasswordReset.used_at.is_(None)))
    token = secrets.token_urlsafe(32)
    reset = PasswordReset(id=digest(token), user_id=user.id,
                          created_by=created_by.id if created_by else None,
                          expires_at=now() + RESET_HOURS * 3600)
    db.add(reset)
    return token, reset


def pending_reset(db: Session, token: str) -> Optional[tuple[PasswordReset, User]]:
    if not token or len(token) > 100:
        return None
    reset = db.get(PasswordReset, digest(token))
    if reset is None or reset.used_at is not None or reset.expires_at <= now():
        return None
    user = db.get(User, reset.user_id)
    if user is None or user.disabled:
        return None
    return reset, user


def use_reset(db: Session, token: str, password: str) -> User:
    """Sets the new password and signs the account out everywhere: if the
    reset answers a stolen password, the thief's sessions end here."""
    found = pending_reset(db, token)
    if found is None:
        raise AccountError("lien invalide ou expiré", 404)
    reset, user = found
    check_password(password)
    user.password_hash = _hasher.hash(password)
    reset.used_at = now()
    end_sessions(db, user)
    return user
