"""`/api/v1/listings` — the explorer's search and detail, over the local cache.

Nothing here scrapes: it reads what the indexer and the MCP server stored.
DuckDB is synchronous, hence `to_thread` (see web/app.py for the same rule).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Annotated, Any, Literal, Optional

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import StringConstraints

from ... import brd_secrets, cars, coverage
from ...appdb import db as appdb, plan
from ...appdb.models import User
from ...tools import borrowing, cache_search, environs, listing_budget, listing_offer, query_parse
from ...tools.cache_search import CacheQuery
from ...worker import prices
from ..auth import current_user
from ..paywall import LOCKED, subscribers_only
from ..schemas import (
    ApiError,
    Coverage,
    Environs,
    ListingBudget,
    ListingCard,
    ListingDetail,
    ListingOffer,
    ParsedQuery,
    SearchPage,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/listings", tags=["listings"])

_UNAVAILABLE: dict[int | str, dict[str, Any]] = {503: {"model": ApiError, "description": "Base DVF ou annonces indisponible"}}


async def _run(fn: Callable[..., Any], *args: Any) -> Any:
    try:
        return await asyncio.to_thread(fn, *args)
    except (OSError, RuntimeError, duckdb.IOException) as e:
        # A missing or locked database file: the page should say "data not
        # available", not a stack trace — and not a 500 that pages someone.
        log.warning("listings read failed: %s: %s", type(e).__name__, e)
        raise HTTPException(status_code=503, detail="données indisponibles") from e


@router.get("", response_model=SearchPage, responses={409: {"model": ApiError}, **_UNAVAILABLE})
async def search_listings(cq: Annotated[CacheQuery, Query()]) -> Any:
    """Recherche gratuite dans les annonces en cache, notées contre le marché local."""
    if cars.hidden(cq.kind):
        # Not an empty page: an old « voitures » link would read as « no such ad ».
        # 409, not 400: the request is well formed, the site is not open to it.
        raise HTTPException(status_code=409, detail=cars.REFUSED)
    return await _run(cache_search.search, cq)


@router.get("/parse", response_model=ParsedQuery, responses=_UNAVAILABLE)
async def parse_query(text: Annotated[str, Query(max_length=300)] = "") -> Any:
    """Texte libre de la barre de recherche → filtres + puces retirables."""
    return await _run(query_parse.parse, text)


@router.get("/cards", response_model=list[ListingCard], responses=_UNAVAILABLE)
async def listing_cards(
    ids: Annotated[list[Annotated[str, StringConstraints(max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]],
                   Query(min_length=1, max_length=cache_search.MAX_CARDS)],
) -> Any:
    """Les cartes de quelques annonces, dans l'ordre demandé (sélections de l'assistant)."""
    return await _run(cache_search.cards, ids)


def coverage_of(commune: coverage.Commune, kind: coverage.Kind) -> dict[str, Any]:
    """The proof, and whether an alert on the town would have it read every day
    (`worker/prices.py`): only with a paid backend and a ceiling to spend."""
    daily = bool(prices.ceiling_usd()) and prices.per_user() > 0 and brd_secrets.search_ready()
    return {**coverage.of(commune, kind), "daily_reading": daily}


@router.get("/coverage", response_model=Coverage, responses=_UNAVAILABLE)
async def city_coverage(
    city: Annotated[str, Query(min_length=1, max_length=100)],
    kind: Literal["for_sale", "for_rent"] = "for_sale",
) -> Any:
    """Suivi d'une ville, telle que le filtre `city` la lit."""
    return await _run(lambda: coverage_of(coverage.by_name(city), kind))


ListingId = Annotated[str, Path(max_length=64, pattern=r"^[A-Za-z0-9_.:-]+$")]


@router.get(
    "/{listing_id}",
    response_model=ListingDetail,
    responses={404: {"model": ApiError}, **_UNAVAILABLE},
)
async def get_listing(listing_id: ListingId) -> Any:
    """Une annonce, sa description complète et son marché : les ventes DVF qui
    fondent sa note, et les loyers alentour pour une location."""
    found = await _run(cache_search.detail, listing_id)
    if found is None:
        raise HTTPException(status_code=404, detail="annonce introuvable")
    return found


@router.get(
    "/{listing_id}/environs",
    response_model=Environs,
    responses={404: {"model": ApiError}, **_UNAVAILABLE},
)
async def get_environs(listing_id: ListingId) -> Any:
    """Autour de l'annonce : risques Géorisques, transports, écoles, santé, commerces.

    Chargé à part de la fiche : une source lente ou en panne ne retient ni ne
    casse rien, `sources` dit laquelle a répondu.
    """
    row = await _run(environs.locate, listing_id)
    if row is None:
        raise HTTPException(status_code=404, detail="annonce introuvable")
    return await environs.build(row)


@router.get(
    "/{listing_id}/budget",
    response_model=ListingBudget,
    responses={404: {"model": ApiError}, **_UNAVAILABLE},
)
async def get_budget(
    listing_id: ListingId,
    down_payment: Annotated[Optional[float], Query(ge=0, le=1e9)] = None,
    years: Annotated[int, Query(ge=5, le=30)] = 25,
    rate_pct: Annotated[Optional[float], Query(ge=0, le=15)] = None,
    new_build: bool = False,
) -> Any:
    """Ce que l'annonce coûte à financer : la mensualité d'un prêt pour une
    vente, le revenu qu'il faut pour une location.

    Le calcul est celui des outils `borrowing_capacity` et `rent_capacity` de
    l'assistant, dans l'autre sens. Sans `down_payment`, 10 % du prix ; sans
    `rate_pct`, le taux indicatif de la durée.
    """
    row = await _run(listing_budget.locate, listing_id)
    if row is None:
        raise HTTPException(status_code=404, detail="annonce introuvable")
    terms = borrowing.LoanTerms(years, rate_pct, new_build=new_build)
    found = listing_budget.build(row, down_payment, terms)
    if found is None:
        raise HTTPException(status_code=404, detail="pas de budget pour cette annonce")
    return found


@router.get(
    "/{listing_id}/offer",
    response_model=ListingOffer,
    responses={**LOCKED, 404: {"model": ApiError}, **_UNAVAILABLE},
)
async def get_offer(
    listing_id: ListingId,
    request: Request,
    works: Annotated[Optional[float], Query(
        ge=0, le=1e9, description="Travaux à prévoir, en euros")] = None,
) -> Any:
    """Combien proposer pour une annonce en vente : première offre, offre visée
    et plafond, chaque ajustement avec sa source.

    Le calcul est celui de l'outil `offer_advice` de l'assistant. Sans assez de
    ventes comparables, `status` vaut `refused` et `reason` dit pourquoi.
    Un compte gratuit ne lit que celui du bien de son essai (`POST`).
    """
    user: Optional[User] = request.state.user  # None: only when the site runs without accounts
    if user is not None and not plan.may_see_offer(user, listing_id):
        subscribers_only(user, "offer")
    return await _offer(listing_id, works)


async def _offer(listing_id: str, works: Optional[float]) -> dict[str, Any]:
    found: Optional[dict[str, Any]] = await _run(listing_offer.find, listing_id, works)
    if found is None:
        raise HTTPException(status_code=404, detail="annonce introuvable")
    return found


def _take_offer(user_id: str, listing_id: str) -> bool:
    with appdb.session() as db:
        taken = plan.take_offer(db, user_id, listing_id)
        db.commit()
        return taken


@router.post(
    "/{listing_id}/offer",
    response_model=ListingOffer,
    responses={401: {"model": ApiError}, **LOCKED, 404: {"model": ApiError}, **_UNAVAILABLE},
)
async def try_offer(listing_id: ListingId, user: Annotated[User, Depends(current_user)]) -> Any:
    """L'essai d'un compte gratuit : le prix d'offre conseillé d'un seul bien, au
    choix, qu'il peut ensuite relire. Sans prix à conseiller, l'essai n'est pas pris."""
    may = plan.may_see_offer(user, listing_id)
    if not may and user.offer_listing_id is not None:
        subscribers_only(user, "offer")
    found = await _offer(listing_id, None)
    if found.get("advice") and not may:
        if not await asyncio.to_thread(_take_offer, user.id, listing_id):
            subscribers_only(user, "offer")  # another page took it meanwhile
    return found
