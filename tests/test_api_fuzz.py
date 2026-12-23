"""Fuzzing the HTTP API from its own OpenAPI schema (schemathesis).

Generates requests — valid and deliberately malformed — for every documented
operation and checks each answer: no 5xx, the status code is one the schema
declares, the body matches the declared model, headers are sane. A route that
crashes on an odd query string, or returns a field the contract does not
announce, fails here before a browser ever sees it.

PR runs keep the example count low; the nightly run raises it with
`ARPENT_FUZZ_EXAMPLES`.
"""
from __future__ import annotations

import os

import pytest
import schemathesis
from hypothesis import HealthCheck, settings

from arpent.api import main

from .living_world import add_living
from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_web import world  # noqa: F401 — explorer depends on it

EXAMPLES = int(os.getenv("ARPENT_FUZZ_EXAMPLES", "25"))


@pytest.fixture
def api_schema(explorer, tmp_path, monkeypatch):  # noqa: F811
    # The living conditions are tables of their own: without them the route
    # answers 503, which it documents but a fuzz run takes for a crash.
    add_living(explorer / "dvf.duckdb", tmp_path)
    # The map panels' open-data sources (zones comparables, fiche bâtiment)
    # answer "down" at once: no network, and the degraded answers must honour
    # the schema too. Their real readings are covered in test_map_*.py.
    from arpent import buildings, geo, opendata, parcel

    async def offline(*a, **kw):
        raise RuntimeError("offline")

    for module, name in ((opendata, "dpe_distribution"), (opendata, "dpe_at_address"),
                         (geo, "pois"), (parcel, "parcel_at"), (parcel, "zoning_at"),
                         (buildings, "rnb_closest"), (buildings, "bdnb_building")):
        monkeypatch.setattr(module, name, offline)
    return schemathesis.openapi.from_asgi("/api/openapi.json", main.create_app(require_auth=False))


# The photo proxy reaches the network by design; its refusals are covered
# deterministically in test_api_listings.py.
schema = schemathesis.pytest.from_fixture("api_schema").exclude(path="/api/v1/img")


@schema.parametrize()
@settings(max_examples=EXAMPLES, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow,
                                 HealthCheck.filter_too_much])
def test_api_honours_its_schema(case):
    case.call_and_validate()
