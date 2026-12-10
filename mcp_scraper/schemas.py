"""Site-agnostic data models. Adapters map their parsed output into these."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class Money(BaseModel):
    amount: Optional[float] = None
    currency: str = "EUR"


class Location(BaseModel):
    city: Optional[str] = None
    zipcode: Optional[str] = None
    region: Optional[str] = None
    country: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None


class Seller(BaseModel):
    name: Optional[str] = None
    kind: Optional[str] = None  # "private" | "pro" | unknown
    rating: Optional[float] = None
    url: Optional[str] = None


class Listing(BaseModel):
    """Neutral listing across marketplaces."""
    site: str = Field(..., description="adapter id, e.g. 'leboncoin'")
    id: str
    url: str
    title: str
    price: Optional[Money] = None
    description: Optional[str] = None
    category: Optional[str] = None
    images: list[str] = Field(default_factory=list)
    location: Optional[Location] = None
    seller: Optional[Seller] = None
    posted_at: Optional[str] = None  # ISO 8601
    attributes: dict[str, str] = Field(default_factory=dict)  # site-specific extras

    model_config = {"extra": "ignore"}


class SearchResult(BaseModel):
    site: str
    query: dict
    total: Optional[int] = None
    # Distinct ads read upstream, before post-fetch filtering. With `total`, it
    # says whether a search saw its whole area (scanned >= total) or stopped at
    # `limit` / `max_pages`: only the former may stand in for a later search
    # with other filters (see freshness.py). None when the adapter can't tell.
    scanned: Optional[int] = None
    page: int = 1
    listings: list[Listing] = Field(default_factory=list)
