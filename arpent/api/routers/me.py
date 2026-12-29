"""`/api/v1/me` — the signed-in user and their own data.

Every query filters on the session's user id, never on an id from the
request (threat T4): there is no route that takes a user id, so there is no
other user's row to ask for.
"""
from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ... import cars
from ...appdb import accounts, quota, saved
from ...appdb.db import get_db
from ...appdb.models import Favorite, RecentView, SavedSearch, User, now
from ...assistant import profile as user_profile
from ...tools.cache_search import prices_now
from .. import ratelimit
from ..auth import client_ip, current_user
from ..paywall import LOCKED, subscribers_only
from ..schemas import (
    LISTING_ID,
    AlertSettings,
    ApiError,
    FavoriteOut,
    FavoritePatch,
    Me,
    MonthOut,
    PasswordIn,
    ProfileIn,
    ProfileOut,
    SavedListing,
    SavedSearchIn,
    SavedSearchOut,
    SearchAlertsIn,
    SessionOut,
)
from .auth import me_out

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/me", tags=["me"], responses={401: {"model": ApiError}})

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]
ListingId = Annotated[str, Path(max_length=64, pattern=LISTING_ID)]
SearchId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]+$")]
SessionId = Annotated[str, Path(max_length=32, pattern=r"^[a-f0-9]{32}$")]

KEEP_RECENT = 50
SHOW_RECENT = 20


@router.get("", response_model=Me)
def me(request: Request, user: CurrentUser) -> Any:
    return me_out(user, request.state.session.csrf_token)


def month_out(db: Session, user: User) -> MonthOut:
    m = quota.month(db, user)
    return MonthOut(questions=m.questions, limit_questions=m.limit_questions, once=m.once,
                    spent_usd=round(m.spent_usd, 4), tokens=m.tokens, limit_usd=m.limit_usd,
                    limit_tokens=m.limit_tokens, percent=m.percent, resets_at=m.resets_at)


@router.get("/month", response_model=MonthOut)
def month(user: CurrentUser, db: DB) -> Any:
    """« Votre mois » : vos questions à l'assistant et leur coût, face au quota."""
    return month_out(db, user)


@router.get("/profile", response_model=ProfileOut)
def get_profile(user: CurrentUser, db: DB) -> Any:
    """« Mon profil » : ce que vous dites de vous à l'assistant (salaire, apport,
    crédits…), qu'il lit dans toutes vos conversations."""
    user = db.get(User, user.id) or user
    return ProfileOut(text=user.profile, updated_at=user.profile_updated_at)


@router.put("/profile", response_model=ProfileOut, responses={400: {"model": ApiError}})
def put_profile(body: ProfileIn, user: CurrentUser, db: DB) -> Any:
    """Remplace le profil ; un texte vide l'efface."""
    # The middleware's `user` belongs to its own database session, closed since.
    user = db.get(User, user.id) or user
    user_profile.save(user, body.text)
    db.commit()
    return ProfileOut(text=user.profile, updated_at=user.profile_updated_at)


def _refused(e: saved.SavedError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=str(e))


def _snapshots(rows: list[Any]) -> list[SavedListing]:
    out = []
    for row in rows:
        try:
            listing = SavedListing.model_validate_json(row.snapshot)
        except ValidationError:
            continue  # written by an older version with other fields
        if not cars.hidden(listing.kind):  # stored all the same: back with the cars
            out.append(listing)
    return out


def _refuse_car(body: SavedListing) -> None:
    """No car page opens while cars are switched off: a tab left open must not save one."""
    if cars.hidden(body.kind):
        raise HTTPException(status_code=409, detail=cars.REFUSED)


def _prices(ids: list[str]) -> dict[str, Any]:
    try:
        return prices_now(ids)
    except Exception as e:  # noqa: BLE001 — the list outlives the ads' base (locked, absent)
        log.warning("favorites: prices not read: %s", type(e).__name__)
        return {}


def favorite_out(row: Favorite, listing: SavedListing, read: dict[str, Any]) -> FavoriteOut:
    now_read = read.get(listing.id, {})
    return FavoriteOut(**listing.model_dump(), stage=row.stage,  # type: ignore[arg-type]
                       note=row.note, visit_at=row.visit_at, offer_amount=row.offer_amount,
                       price_now=now_read.get("price"), checked_at=now_read.get("last_seen_at"))


@router.get("/favorites", response_model=list[FavoriteOut])
def favorites(user: CurrentUser, db: DB) -> Any:
    """Vos favoris, le plus récent d'abord : leur suivi (étape, note, visite, offre), leur
    prix à l'ajout et le dernier relevé."""
    rows = {r.listing_id: r for r in db.scalars(
        select(Favorite).where(Favorite.user_id == user.id).order_by(Favorite.created_at.desc()))}
    kept = _snapshots(list(rows.values()))
    read = _prices([s.id for s in kept])
    return [favorite_out(rows[s.id], s, read) for s in kept]


@router.get("/alerts", response_model=AlertSettings)
def get_alert_settings(user: CurrentUser) -> Any:
    return AlertSettings(favorites_email=user.favorites_email)


@router.put("/alerts", response_model=AlertSettings, responses={400: {"model": ApiError}})
def put_alert_settings(body: AlertSettings, user: CurrentUser, db: DB) -> Any:
    """« Par e-mail » pour les favoris : leurs baisses de prix et leurs retraits."""
    # The middleware's `user` belongs to its own database session, closed since.
    user = db.get(User, user.id) or user
    user.favorites_email = body.favorites_email
    db.commit()
    return AlertSettings(favorites_email=user.favorites_email)


@router.put("/favorites/{listing_id}", status_code=204, responses={400: {"model": ApiError}, 409: {"model": ApiError}})
def add_favorite(listing_id: ListingId, body: SavedListing, user: CurrentUser, db: DB) -> None:
    if body.id != listing_id:
        raise HTTPException(status_code=400, detail="identifiant incohérent")
    _refuse_car(body)
    try:
        saved.add_favorite(db, user.id, listing_id, body.model_dump_json())
    except saved.SavedError as e:
        raise _refused(e) from e
    db.commit()


# 400 = a body that is not JSON at all, refused before validation.
@router.patch("/favorites/{listing_id}", response_model=FavoriteOut,
              responses={400: {"model": ApiError}, 404: {"model": ApiError}})
def track_favorite(listing_id: ListingId, body: FavoritePatch, user: CurrentUser, db: DB) -> Any:
    """Suit un favori : son étape, votre note, la date de visite, le montant de l'offre."""
    row = db.get(Favorite, (user.id, listing_id))
    kept = _snapshots([row]) if row else []
    if not row or not kept:  # a hidden car is not in the list either
        raise HTTPException(status_code=404, detail="ce bien n'est pas dans vos favoris")
    if body.stage is not None:
        row.stage = body.stage
    if body.note is not None:
        row.note = body.note.replace("\x00", "")  # Postgres refuses it in a text
    # Here `null` says something: no visit, no offer any more.
    if "visit_at" in body.model_fields_set:
        row.visit_at = body.visit_at
    if "offer_amount" in body.model_fields_set:
        row.offer_amount = body.offer_amount
    db.commit()
    return favorite_out(row, kept[0], _prices([kept[0].id]))


@router.delete("/favorites/{listing_id}", status_code=204)
def remove_favorite(listing_id: ListingId, user: CurrentUser, db: DB) -> None:
    saved.remove_favorite(db, user.id, listing_id)
    db.commit()


@router.get("/recent", response_model=list[SavedListing])
def recent(user: CurrentUser, db: DB) -> Any:
    rows = db.scalars(select(RecentView).where(RecentView.user_id == user.id)
                      .order_by(RecentView.viewed_at.desc()).limit(KEEP_RECENT)).all()
    # Cut after the hidden ones are left out, or they would shorten the list.
    return _snapshots(list(rows))[:SHOW_RECENT]


@router.put("/recent/{listing_id}", status_code=204, responses={400: {"model": ApiError}, 409: {"model": ApiError}})
def record_view(listing_id: ListingId, body: SavedListing, user: CurrentUser, db: DB) -> None:
    if body.id != listing_id:
        raise HTTPException(status_code=400, detail="identifiant incohérent")
    _refuse_car(body)
    found = db.get(RecentView, (user.id, listing_id))
    if found:
        found.snapshot, found.viewed_at = body.model_dump_json(), now()
    else:
        db.add(RecentView(user_id=user.id, listing_id=listing_id, snapshot=body.model_dump_json()))
    db.flush()
    # Keep the newest KEEP_RECENT: the table is a history, not an archive.
    stale = select(RecentView.listing_id).where(RecentView.user_id == user.id) \
        .order_by(RecentView.viewed_at.desc()).offset(KEEP_RECENT)
    db.execute(delete(RecentView).where(RecentView.user_id == user.id,
                                        RecentView.listing_id.in_(stale.scalar_subquery())))
    db.commit()


@router.delete("/recent", status_code=204)
def clear_recent(user: CurrentUser, db: DB) -> None:
    db.execute(delete(RecentView).where(RecentView.user_id == user.id))
    db.commit()


def search_out(r: SavedSearch) -> SavedSearchOut:
    return SavedSearchOut(id=r.id, name=r.name, query=r.query, created_at=r.created_at,
                          alert_new=r.alert_new, alert_price_drop=r.alert_price_drop,
                          alert_email=r.alert_email, watch=r.watch,
                          watch_every_h=r.watch_every_h,  # type: ignore[arg-type]
                          watched_at=r.watched_at)


@router.get("/searches", response_model=list[SavedSearchOut])
def searches(user: CurrentUser, db: DB) -> Any:
    return [search_out(r) for r in saved.searches(db, user.id)]


@router.post("/searches", response_model=SavedSearchOut, status_code=201,
             responses={400: {"model": ApiError}, **LOCKED, 409: {"model": ApiError}})
def save_search(body: SavedSearchIn, user: CurrentUser, db: DB) -> Any:
    if body.watch:
        subscribers_only(user, "watch")
    try:
        row = saved.save_search(db, user.id, **body.model_dump())
    except saved.SavedError as e:
        raise _refused(e) from e
    db.commit()
    return search_out(row)


# 400 = a body that is not JSON at all, refused before validation.
@router.patch("/searches/{search_id}", response_model=SavedSearchOut,
              responses={400: {"model": ApiError}, **LOCKED, 404: {"model": ApiError}})
def set_alerts(search_id: SearchId, body: SearchAlertsIn, user: CurrentUser, db: DB) -> Any:
    """Active ou coupe les alertes d'une recherche (nouvelles annonces, baisses de prix,
    e-mail) et sa veille IA (recherche en direct toutes les `watch_every_h` heures)."""
    if body.watch:
        subscribers_only(user, "watch")
    try:
        row = saved.find_search(db, user.id, search_id)
    except saved.SavedError as e:
        raise _refused(e) from e
    saved.set_alerts(row, body.model_dump(exclude_none=True))
    db.commit()
    return search_out(row)


@router.delete("/searches/{search_id}", status_code=204)
def delete_search(search_id: SearchId, user: CurrentUser, db: DB) -> None:
    db.execute(delete(SavedSearch).where(SavedSearch.user_id == user.id, SavedSearch.id == search_id))
    db.commit()




@router.post("/password", status_code=204, responses={
    400: {"model": ApiError}, 403: {"model": ApiError}, 429: {"model": ApiError}})
def change_password(body: PasswordIn, request: Request, user: CurrentUser, db: DB) -> None:
    # The current password is a second factor for this one route: a session
    # left open must not be enough to lock its owner out. Guessed at the
    # same pace as a login, and counted before it is verified as a login is.
    keys = (f"ip:{client_ip(request)}", f"email:{user.email}")
    attempt = ratelimit.LOGIN.take(*keys)
    if attempt is None:
        raise HTTPException(status_code=429, detail="trop de tentatives, réessayez dans quelques minutes")
    try:
        accounts.change_password(db, user, body.current_password, body.new_password, request.state.session)
    except accounts.AccountError as e:
        db.rollback()
        if e.status == 403:  # a wrong guess: its attempt stays counted
            accounts.audit(db, "password_change_failed", user_id=user.id, ip=client_ip(request))
            db.commit()
        else:  # the current password was right, the new one is refused: not a guess
            ratelimit.LOGIN.give_back(attempt, *keys)
        raise HTTPException(status_code=e.status, detail=str(e)) from e
    ratelimit.LOGIN.give_back(attempt, *keys)
    accounts.audit(db, "password_changed", user_id=user.id, ip=client_ip(request))
    db.commit()


@router.get("/sessions", response_model=list[SessionOut])
def sessions(request: Request, user: CurrentUser, db: DB) -> Any:
    mine = request.state.session
    return [SessionOut(id=accounts.public_id(s), created_at=s.created_at, last_seen_at=s.last_seen_at,
                       user_agent=s.user_agent, current=mine is not None and s.id == mine.id)
            for s in accounts.own_sessions(db, user)]


@router.delete("/sessions/{session_id}", status_code=204, responses={404: {"model": ApiError}})
def revoke_session(session_id: SessionId, request: Request, user: CurrentUser, db: DB) -> None:
    if not accounts.revoke_session(db, user, session_id):
        raise HTTPException(status_code=404, detail="session introuvable")
    accounts.audit(db, "session_revoked", user_id=user.id, ip=client_ip(request))
    db.commit()
