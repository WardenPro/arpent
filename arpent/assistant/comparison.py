"""« Compare ces deux appartements »: the comparison table of `/favoris/comparer`,
shown in an answer (`compare_listings`).

The block names the ads and nothing else: the page reads their figures again,
as the comparison page does, so a conversation reopened later shows today's.
The model gets those same figures, line by line, with the gaps already worked
out, and comments on them.

What it reads holds nothing the seller wrote (THREAT_MODEL T1): an ad is named
by its facts, never by its title or its description. What the person wrote on a
favourite (note, stage, visit, offer) is not in it either: the table shows that
to them, and the model is not told. Everything comes from the cache, DVF and
Géorisques: nothing here is paid for.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from itertools import combinations
from typing import Any, Optional

from .. import cars
from ..tools import cache_search, environs
from ..tools.query_parse import PROPERTY_LABELS
from .providers.base import ToolSpec

log = logging.getLogger(__name__)

# The same bounds as the page's (frontend/src/lib/comparison.ts).
MIN_COMPARED = 2
MAX_COMPARED = 4
KINDS = {"for_sale": "ventes", "for_rent": "locations"}
# Géorisques is a public API: past this the answer goes on without its lines,
# which the table goes on loading by itself.
ENVIRONS_TIMEOUT_S = 10.0

COMPARE_LISTINGS = ToolSpec(
    "compare_listings",
    "Affiche à l'utilisateur le tableau comparatif de 2 à 4 annonces, des ventes entre elles "
    "ou des locations entre elles : prix, prix au m², écart au marché, DPE, évolution du prix, "
    "gare, école, risques. Pour « compare », « lequel est le mieux ». `listing_ids` : les id "
    "des annonces, dans l'ordre des colonnes. Gratuit. Renvoie les mêmes chiffres et leurs "
    "écarts, à commenter.",
    {
        "type": "object",
        "properties": {
            "listing_ids": {"type": "array", "items": {"type": "string", "maxLength": 64},
                            "minItems": MIN_COMPARED, "maxItems": MAX_COMPARED},
        },
        "required": ["listing_ids"],
    },
)

# What the page works out from the settings kept in the person's browser would not
# be the figure the server would give the model: it is told so instead.
NOTE = ("tableau affiché sous ta réponse, ne le recopie pas ; null : non connu ; la mensualité (ou "
        "le revenu nécessaire) y est aussi, selon des réglages que tu n'as pas")

# id → the ad's page (`cache_search.detail`), None when the cache does not have it.
Detail = Callable[[str], Optional[dict[str, Any]]]
Answer = tuple[str, Optional[dict[str, Any]]]


async def compare(args: dict[str, Any], detail: Optional[Detail] = None) -> Answer:
    """(answer for the model, block for the front or None when refused)."""
    given = args.get("listing_ids")
    ids = list(dict.fromkeys(str(i) for i in given)) if isinstance(given, list) else []
    if len(ids) < MIN_COMPARED:
        return _error("il faut au moins 2 annonces différentes : demande à la personne lesquelles, "
                      "ou reprends les id de search_cache ou des cartes déjà affichées")
    if len(ids) > MAX_COMPARED:
        return _error(f"{MAX_COMPARED} annonces au plus : garde les plus proches de la demande, et "
                      "dis lesquelles tu laisses de côté")
    try:
        # Off the event loop, one after the other: DuckDB answers one query at a time.
        found = await asyncio.to_thread(lambda: [(detail or cache_search.detail)(i) for i in ids])
        # equivalent mutant: `found` has one answer per id, strict or not
        missing = [i for i, d in zip(ids, found, strict=True) if d is None]
        hidden = bool(missing) and not cars.enabled() and bool(
            await asyncio.to_thread(cache_search.car_ids, missing))
    except Exception:  # noqa: BLE001 — no cache here: say so, the answer goes on
        log.warning("comparison: the listings cache could not be read")
        return _error("les annonces ne peuvent pas être lues pour le moment : pas de comparatif")
    if hidden:
        return _error(cars.REFUSED)
    if missing:
        return _error(f"annonces inconnues : {', '.join(i[:64] for i in missing)} — reprends les id "
                      "renvoyés par search_cache")
    ads = [d for d in found if d is not None]
    by_kind: dict[Any, list[str]] = {}
    # equivalent mutant: none is missing here, one ad per id, strict or not
    for i, d in zip(ids, ads, strict=True):
        by_kind.setdefault(d["listing"].get("kind"), []).append(i)
    if any(k not in KINDS for k in by_kind):
        return _error("seuls des biens immobiliers à vendre ou à louer se comparent")
    if len(by_kind) > 1:
        sides = " ; ".join(f"{KINDS[k]} : {', '.join(v)}" for k, v in by_kind.items())
        return _error("une vente ne se compare pas à une location, leurs prix ne disent pas la même "
                      f"chose ({sides}). Dis-le, et propose de comparer celles de même nature")
    around = await asyncio.gather(*(_around(d["listing"]) for d in ads))
    kind = next(iter(by_kind))
    # equivalent mutant: json reads « ensure_ascii=None » as False
    return (json.dumps(_summary(kind, ads, around), ensure_ascii=False),
            {"type": "comparison", "kind": kind, "listing_ids": ids})


async def _around(listing: dict[str, Any]) -> dict[str, Any]:
    """The « Environs » of the ad's page, or nothing when they do not come in time."""
    try:
        return await asyncio.wait_for(environs.build(listing), ENVIRONS_TIMEOUT_S)
    except Exception as e:  # noqa: BLE001 — a source in trouble is a line left unknown
        log.info("comparison: no surroundings (%s)", type(e).__name__)
        return {}


def _summary(kind: str, ads: list[dict[str, Any]], around: list[dict[str, Any]]) -> dict[str, Any]:
    cards = [d["listing"] for d in ads]
    rent = kind == "for_rent"
    # label → a value per ad, and which end is better for anyone (None: neither).
    # The table's own lines and choices (frontend/src/features/favorites/rows.tsx).
    lines: dict[str, tuple[list[Any], Optional[str]]] = {
        "loyer (€/mois)" if rent else "prix (€)":
            ([None if c.get("price_warning") else _whole(c.get("price")) for c in cards], "bas"),
        "loyer au m² (€)" if rent else "prix au m² (€)":
            ([_per_sqm(c, rent) for c in cards], "bas"),
        "% sous le marché (négatif : au-dessus)":
            ([_gap(d, rent) for d in ads], "haut"),
        "surface (m²)": ([_whole(c.get("surface")) for c in cards], None),
        "pièces": ([c.get("rooms") for c in cards], None),
        "DPE": ([_dpe(c) for c in cards], None),
        "jours en ligne": ([_whole(c.get("days_online")) for c in cards], None),
        "évolution du prix (%)": ([_moved(d) for d in ads], None),
        "gare (m)": ([_distance(c, e, "station_m", "transports", ("rail_station",))
                      # equivalent mutant: `around` has one answer per ad, strict or not
                      for c, e in zip(cards, around, strict=True)], "bas"),
        "école (m)": ([_distance(c, e, "ecole_m", "schools", ("nursery_school", "primary_school"))
                       # equivalent mutant: `around` has one answer per ad, strict or not
                       for c, e in zip(cards, around, strict=True)], "bas"),
    }
    # Written by risk rather than by ad: most are shared, and what differs shows.
    high: dict[str, list[int]] = {}
    silent = []
    for n, e in enumerate(around, 1):
        risks = e.get("risks") or []
        for r in risks:
            if r["status"] == "high":
                high.setdefault(r["label"], []).append(n)
        if all(r["status"] in ("unknown", "error") for r in risks):
            silent.append(n)
    warned = [f"{n} : {c['price_warning']}, prix {_whole(c.get('price'))} € non comparable"
              for n, c in enumerate(cards, 1) if c.get("price_warning")]
    return {
        "annonces": [_name(n, c) for n, c in enumerate(cards, 1)],
        "lignes": {label: values for label, (values, _) in lines.items()},
        "écarts": [gap for label, (values, better) in lines.items()
                   if better and (gap := _apart(label, values, better))],
        "risques à regarder (numéros des annonces)": high,
        **({"risques non connus": silent} if silent else {}),
        **({"attention": warned} if warned else {}),
        "note": NOTE,
    }


def _name(n: int, c: dict[str, Any]) -> str:
    """« 2 (demo004) : appartement à La Ciotat »: facts of the ad, not its words."""
    # equivalent mutant: any letter case of « Bien », put in lower case here
    what = PROPERTY_LABELS.get(str(c.get("property_type")), "Bien").lower()
    where = f" à {str(c['city'])[:60]}" if c.get("city") else ""
    gone = ", annonce retirée du site" if c.get("removed_at") else ""
    return f"{n} ({c['id']}) : {what}{where}{gone}"


def _apart(label: str, values: list[Any], better: str) -> Optional[str]:
    """« prix (€) : le 2 le plus bas, écart de 25000 »; None unless two are known and differ.
    Amounts that are not all one gap apart have the gap of each pair too (« 1-2 : 30 »): the
    answer tells ads apart two by two, a sum the model must not do itself (`figures.py`)."""
    known = [v for v in values if v is not None]
    if len(known) < MIN_COMPARED or min(known) == max(known):
        return None
    best = min(known) if better == "bas" else max(known)
    which = " et ".join(f"le {n}" for n, v in enumerate(values, 1) if v == best)
    # equivalent mutant: the values have two decimals at most, their gap as well
    gap = round(max(known) - min(known), 2)
    pairs = {f"{a}-{b}": f"{abs(v - w):.10g}"
             for (a, v), (b, w) in combinations(enumerate(values, 1), 2)
             if v is not None and w is not None and v != w} if "€" in label else {}
    each = (f" ({', '.join(f'{k} : {v}' for k, v in pairs.items())})"
            if len(set(pairs.values())) > 1 else "")
    return f"{label} : {which} le plus {better}, écart de {gap:.10g}{each}"


def _whole(v: Any) -> Optional[int]:
    return None if v is None else round(v)


def _per_sqm(c: dict[str, Any], rent: bool) -> Optional[float]:
    # A plot is priced on its land, a parking space as a whole: neither compares with a home.
    v = c.get("price_per_sqm")
    if v is None or c.get("property_type") in ("land", "parking"):
        return None
    return round(float(v), 2) if rent else round(float(v))


def _gap(d: dict[str, Any], rent: bool) -> Optional[int]:
    """How far under its market: the DVF sales around, or for a rental the rents
    asked around, at the closest scale with enough ads for a median."""
    if not rent:
        return _whole((d["listing"].get("market") or {}).get("decote_pct"))
    summaries = (d.get("rents") or {}).get("summaries") or []
    median = next((s["median"] for s in summaries if s.get("median") is not None), None)
    price = d["listing"].get("price")
    return None if not median or price is None else round((1 - price / median) * 100)


def _dpe(c: dict[str, Any]) -> Optional[str]:
    # equivalent mutant: any default that is not a letter from A to G
    letter = str(c.get("dpe") or "").upper()
    return letter if letter in set("ABCDEFG") else None


def _moved(d: dict[str, Any]) -> Optional[float]:
    levels = d.get("price_history") or []
    if not levels or not levels[0]["price"]:
        return None
    return float(round((levels[-1]["price"] / levels[0]["price"] - 1) * 100, 1))


def _distance(c: dict[str, Any], around: dict[str, Any], stored: str, group: str,
              keys: tuple[str, ...]) -> Optional[int]:
    """The distance stored with the ad, else to the nearest place found around."""
    metres = (c.get("proximity") or {}).get(stored)
    if metres is None:
        metres = min((p["distance_m"] for cat in around.get(group) or [] if cat["key"] in keys
                      for p in cat["nearest"]), default=None)
    return _whole(metres)


def _error(why: str) -> Answer:
    # equivalent mutant: json reads « ensure_ascii=None » as False
    return json.dumps({"error": why}, ensure_ascii=False), None
