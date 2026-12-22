"""Whether Arpent handles used cars at all: `ARPENT_CARS`, off by default.

The product is about real estate. The car code, the stored ads and what people
saved about them all stay in place, and `ARPENT_CARS=1` brings everything back:
nothing here deletes or migrates anything.

This module is the only reader of the setting, and says what it hides. The
places that ask it are few on purpose:

- reads of listings.db: `sql` (in `web.data.filter_sql`, which every filtered
  read goes through, and in the reads by id);
- paid collection: `check`, in the leboncoin adapter, which every live search
  goes through, and before it in the callers that can say so sooner;
- the MCP server and the assistant: `offers` for the tool, `text` for what the
  model reads.

The setting is read at each call, like the others (see settings.py).
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import Any, Optional
from urllib.parse import parse_qsl

KIND = "car"
TOOLS = frozenset({"detect_underpriced_cars"})
# Slug of the provided agent, and playbook sheet it follows.
AGENT = "expert-auto"
SHEET = "voiture"
# Filters that only mean something for a car: a search carrying one is a car
# search whose `kind` was forgotten, not a real-estate one.
FILTERS = ("brand", "model", "year_min", "year_max", "mileage_min", "mileage_max",
           "fuel", "gearbox", "vehicle_type")
REFUSED = "la recherche de voitures est désactivée : Arpent ne couvre que l'immobilier"


class CarsOff(ValueError):
    """A car search while cars are switched off."""

    def __init__(self) -> None:
        super().__init__(REFUSED)


def enabled() -> bool:
    # equivalent mutant: any default that is not one of the « yes » below leaves them off
    return os.getenv("ARPENT_CARS", "0").strip().lower() in {"1", "true", "yes", "on"}


def asked(filters: Mapping[str, Any]) -> bool:
    """Do these search filters ask for cars?"""
    # equivalent mutant: any default that names no kind reads as none asked for
    kind = str(filters.get("kind") or "").strip().lower()
    return kind in {KIND, SHEET} or any(filters.get(k) is not None for k in FILTERS)


def check(filters: Mapping[str, Any]) -> None:
    """Refuse a car search before anything is fetched, or paid."""
    if not enabled() and asked(filters):
        raise CarsOff


def hidden(kind: Optional[str]) -> bool:
    """Is a listing of this kind out of sight?"""
    return kind == KIND and not enabled()


def hidden_url(url: Optional[str]) -> bool:
    """Is this ad's page one of leboncoin's car ads, while they are off?"""
    # equivalent mutant: any default without « /voitures/ » is the page of no car
    return "/voitures/" in (url or "").lower() and not enabled()


def hidden_search(query: str) -> bool:
    """Is this saved explorer URL (« kind=car&brand=… ») a car search, while they are off?"""
    return hidden(dict(parse_qsl(query)).get("kind"))


def sql(kind: Optional[str] = None) -> str:
    """The condition to add after a WHERE on `listings`, whose rows are of `kind`
    (any when None): nothing while cars are on, or when `kind` leaves them out.
    Written so that both DuckDB and SQLite read it."""
    if enabled() or kind not in (None, KIND):
        return ""
    # equivalent mutant: SQL keywords are case-insensitive
    return " AND coalesce(kind, '') <> 'car'"


def offers(tool: str) -> bool:
    """May this MCP tool be offered, and called?"""
    return tool not in TOOLS or enabled()


_ON = re.compile(r"<cars>(.*?)</cars>", re.DOTALL)
_OFF = re.compile(r"<no-cars>(.*?)</no-cars>", re.DOTALL)


def text(written: str) -> str:
    """A text written for a model, fitted to the setting: `<cars>…</cars>` is kept
    only when cars are on, `<no-cars>…</no-cars>` only when they are off."""
    keep, drop = (_ON, _OFF) if enabled() else (_OFF, _ON)
    return keep.sub(r"\1", drop.sub("", written))
