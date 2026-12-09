"""ScrapeAdapter abstract base + registry.

Each adapter implements search/get_detail and returns site-agnostic
Listing/SearchResult objects so the MCP tools are uniform across sites.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from ..schemas import Listing, SearchResult
from ..url_safety import marketplace_url


class ScrapeAdapter(ABC):
    """One adapter per marketplace."""

    #: short identifier used by the `site` tool parameter
    id: str = ""

    #: human-friendly description (returned by list_sites)
    description: str = ""

    #: canonical hostname(s) this adapter handles
    domains: tuple[str, ...] = ()

    @abstractmethod
    async def search(
        self,
        query: Optional[str] = None,
        filters: Optional[dict] = None,
        page: int = 1,
        limit: int = 20,
        backend: str = "auto",
    ) -> SearchResult:
        ...

    @abstractmethod
    async def get_detail(self, url: str, backend: str = "auto") -> Listing:
        ...

    def handles(self, url: str) -> bool:
        return marketplace_url(url, self.domains)


class _Registry:
    def __init__(self) -> None:
        self._by_id: dict[str, ScrapeAdapter] = {}

    def register(self, adapter: ScrapeAdapter) -> ScrapeAdapter:
        if not adapter.id:
            raise ValueError("adapter.id must be set")
        self._by_id[adapter.id] = adapter
        return adapter

    def get(self, site: str) -> ScrapeAdapter:
        try:
            return self._by_id[site]
        except KeyError as exc:
            raise ValueError(f"unknown site '{site}'. known: {list(self._by_id)}") from exc

    def resolve(self, url: str) -> ScrapeAdapter:
        for a in self._by_id.values():
            if a.handles(url):
                return a
        raise ValueError(f"no adapter handles url: {url}")

    def all(self) -> list[ScrapeAdapter]:
        return list(self._by_id.values())


registry = _Registry()
