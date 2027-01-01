"""Site-agnostic data models. Adapters map their parsed output into these."""
from __future__ import annotations

import re
from typing import Any, Optional

from pydantic import BaseModel, Field, field_validator

# Half of a character above U+FFFF (an emoji), alone: a site's JavaScript cut a
# text between the two, and `json.loads` kept the half. UTF-8 cannot write it: a
# response fails to serialize, and `store.upsert_listings` loses its whole batch.
_HALF = re.compile(r"[\ud800-\udfff]")


def _whole_characters(value: Any) -> Any:
    """`value` without its lone halves: a text, or the texts of a list or a dict."""
    if isinstance(value, str):
        try:
            value.encode()  # nearly every text: far cheaper than a search for halves
        except UnicodeEncodeError:
            return _HALF.sub("", value)
        return value
    if isinstance(value, list):
        return [_whole_characters(v) for v in value]
    if isinstance(value, dict):
        return {_whole_characters(k): _whole_characters(v) for k, v in value.items()}
    return value


class _SiteModel(BaseModel):
    """What an adapter read on a site: every text of it can be written."""

    @field_validator("*")
    @classmethod
    def _writable(cls, value: Any) -> Any:
        return _whole_characters(value)


class Money(_SiteModel):
    amount: Optional[float] = None
    currency: str = "EUR"


class Location(_SiteModel):
    city: Optional[str] = None
    zipcode: Optional[str] = None
    region: Optional[str] = None
    country: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None


class Seller(_SiteModel):
    name: Optional[str] = None
    kind: Optional[str] = None  # "private" | "pro" | unknown
    rating: Optional[float] = None
    url: Optional[str] = None


class Listing(_SiteModel):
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
    # Ads read on the pages this search paid for but not returned: the ones
    # the post-fetch filters rejected and the ones past `limit`. They are kept
    # for the store — another user's search may want exactly them — and left
    # out of every response (`exclude`), so a caller sees only what it asked.
    also_read: list[Listing] = Field(default_factory=list, exclude=True)

    def everything_read(self) -> list[Listing]:
        """Every ad this search read: the ones returned, then the rest."""
        return [*self.listings, *self.also_read]
