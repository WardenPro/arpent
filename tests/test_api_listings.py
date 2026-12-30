"""`/api/v1/listings` and `/api/v1/img` through the FastAPI app."""
from __future__ import annotations

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from arpent import duck
from arpent.api import images, main
from arpent.tools import cache_search

from .test_cache_search import PHOTOS, explorer  # noqa: F401 — fixture re-export
from .test_market_trend import _older_sales
from .test_web import world  # noqa: F401 — explorer depends on it


@pytest.fixture
def api(explorer):  # noqa: F811
    with TestClient(main.create_app(require_auth=False)) as c:
        yield c


# ---------------------------------------------------------------- listings

def test_search_returns_the_contract(api):
    r = api.get("/api/v1/listings", params={"q": "vue mer", "sort": "relevance"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    assert body["listings"][0]["id"] == "pro-flat"
    assert {"images", "excerpt", "is_new", "market", "price_per_sqm"} <= set(body["listings"][0])


def test_housing_offset_and_existing_page_contract(api):
    for kind in ("for_sale", "for_rent"):
        first = api.get("/api/v1/listings", params={"kind": kind}).json()["listings"]
        page = api.get("/api/v1/listings", params={"kind": kind, "offset": 1, "page_size": 1})
        assert page.status_code == 200 and page.json()["page"] == 2
        assert page.json()["listings"] == first[1:2]
    deep = api.get("/api/v1/listings", params={"offset": 15_220})
    assert deep.status_code == 200 and deep.json()["page"] == 762
    assert deep.json()["listings"] == []
    assert api.get("/api/v1/listings", params={"kind": "car", "page": 501}).status_code == 422


def test_search_validates_query_params(api):
    for bad in ({"page_size": 1000}, {"kind": "boat"}, {"zipcode": "abc"}, {"near": "48"}):
        assert api.get("/api/v1/listings", params=bad).status_code == 422, bad


def test_unknown_params_are_ignored_not_injected(api):
    r = api.get("/api/v1/listings", params={"price_min; DROP TABLE listings": "1"})
    assert r.status_code == 200


def test_detail_and_404(api):
    r = api.get("/api/v1/listings/seaview")
    assert r.status_code == 200
    assert r.json()["listing"]["images"] == PHOTOS
    assert r.json()["sales"]
    assert api.get("/api/v1/listings/nope").status_code == 404
    assert api.get("/api/v1/listings/bad%20id").status_code == 422


def test_detail_carries_the_price_history(api, explorer):  # noqa: F811
    conn = sqlite3.connect(explorer / "listings.db")
    conn.executemany("INSERT INTO price_history VALUES ('seaview', ?, ?, ?)",
                     [(1_700_000_000, 99_000, 1_700_500_000), (1_701_000_000, 90_000, None)])
    conn.commit()
    conn.close()
    assert api.get("/api/v1/listings/seaview").json()["price_history"] == [
        {"observed_at": 1_700_000_000, "price": 99_000.0, "last_observed_at": 1_700_500_000},
        {"observed_at": 1_701_000_000, "price": 90_000.0, "last_observed_at": None},
    ]
    assert api.get("/api/v1/listings/commerce").json()["price_history"] == []


def test_detail_carries_what_only_the_page_shows(api):
    full = api.get("/api/v1/listings/seaview").json()["listing"]
    assert full["department"] == "54"
    assert full["removed_at"] is None
    assert {"region", "vehicle_type"} <= set(full)
    # Online since our first sighting (the world has no publication date), to now.
    assert full["posted_at"] is None
    assert isinstance(full["days_online"], float) and full["days_online"] >= 0


def test_detail_has_no_trend_on_a_single_year_of_sales(api):
    # No curve to draw, and the page is told so.
    assert api.get("/api/v1/listings/seaview").json()["trend"] is None


def test_detail_carries_the_neighbourhood_trend_when_dvf_has_one(api, explorer):  # noqa: F811
    _older_sales(explorer)
    trend = api.get("/api/v1/listings/seaview").json()["trend"]
    assert trend["radius_m"] == 1000 and trend["min_sales"] == 8
    assert trend["years"][0] == {"year": 2021, "n": 8, "median": 1700.0}
    assert trend["change_pct"] > 0 and trend["listing_value"] > 0


# ---------------------------------------------------------------- environs

@pytest.fixture
def environs_sources(monkeypatch):
    """Géorisques and Overpass stubbed: zero network, every call counted."""
    from arpent import dossier, geo
    from arpent.cache import TTLCache
    from arpent.tools import environs

    from .test_environs import PAYLOADS, poi

    monkeypatch.setattr(environs, "_cache", TTLCache(ttl_seconds=60, persist=False))
    calls: list[str] = []

    async def risk_query(kind, insee, lat, lng, radius_m, limit=20):
        calls.append(kind)
        return PAYLOADS[kind]

    async def pois_many(categories, lat, lng, limit=200, timeout_s=45.0):
        calls.append("places")
        return {cat: [poi("Gare de Nancy", 820.0)] if cat == "rail_station" else []
                for cat in categories}

    monkeypatch.setattr(dossier, "risk_query", risk_query)
    monkeypatch.setattr(geo, "pois_many", pois_many)
    # A DVF file without the reference tables: the places come from Overpass.
    monkeypatch.setattr(environs, "local_places", lambda categories, lat, lng: {})
    return calls


def test_environs_returns_every_block(api, environs_sources):
    r = api.get("/api/v1/listings/seaview/environs")
    assert r.status_code == 200
    body = r.json()
    assert body["listing_id"] == "seaview"
    assert body["location"]["insee_code"] == "54395" and body["location"]["blurred"] is True
    assert {line["kind"] for line in body["risks"]} == {"rga", "azi", "catnat", "sismicite",
                                                       "radon", "icpe"}
    gare = body["transports"][0]
    assert gare["key"] == "rail_station" and gare["nearest"] == [
        {"name": "Gare de Nancy", "distance_m": 820}]
    assert [c["label"] for c in body["schools"]][-1] == "Lycée"
    assert all(s["ok"] for s in body["sources"])
    assert body["notes"]


def test_environs_is_cached_between_visits(api, environs_sources):
    api.get("/api/v1/listings/seaview/environs")
    api.get("/api/v1/listings/seaview/environs")
    assert environs_sources.count("places") == 1
    assert environs_sources.count("radon") == 1


def test_environs_survives_a_source_down(api, environs_sources, monkeypatch):
    from arpent import geo

    async def down(*a, **kw):
        raise RuntimeError("all Overpass mirrors failed")

    monkeypatch.setattr(geo, "pois_many", down)
    r = api.get("/api/v1/listings/seaview/environs")
    assert r.status_code == 200
    body = r.json()
    assert body["transports"] == [] and len(body["risks"]) == 6
    places = next(s for s in body["sources"] if s["name"] == "places")
    assert places["ok"] is False and "Overpass" in places["error"]


def test_environs_without_coordinates_is_a_200_with_empty_blocks(api, environs_sources, explorer):  # noqa: F811
    import sqlite3

    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute("UPDATE listings SET lat = NULL, lng = NULL, insee_code = NULL WHERE id = 'commerce'")
    conn.commit()
    conn.close()
    from arpent import duck
    duck.close()

    r = api.get("/api/v1/listings/commerce/environs")
    assert r.status_code == 200
    body = r.json()
    assert body["risks"] == [] and body["schools"] == [] and body["location"]["lat"] is None
    assert not any(s["ok"] for s in body["sources"])
    assert environs_sources == []


def test_environs_unknown_or_invalid_id(api, environs_sources):
    assert api.get("/api/v1/listings/nope/environs").status_code == 404
    assert api.get("/api/v1/listings/bad%20id/environs").status_code == 422
    assert api.get(f"/api/v1/listings/{'x' * 65}/environs").status_code == 422
    assert environs_sources == []


def test_environs_missing_database_is_a_503(tmp_path, monkeypatch):
    from arpent import duck
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(tmp_path / "missing" / "dvf.duckdb"))
    monkeypatch.setattr(duck, "_con", None)
    with TestClient(main.create_app(require_auth=False), raise_server_exceptions=False) as c:
        r = c.get("/api/v1/listings/seaview/environs")
    duck.close()
    assert r.status_code == 503


# ------------------------------------------------------------------ budget

def _edit(explorer, sql):  # noqa: F811
    conn = sqlite3.connect(explorer / "listings.db")
    conn.execute(sql)
    conn.commit()
    conn.close()
    duck.close()


def test_budget_of_a_sale_is_the_borrowing_tools_arithmetic(api):
    from arpent.tools import borrowing

    r = api.get("/api/v1/listings/seaview/budget")
    assert r.status_code == 200
    body = r.json()
    assert body["listing_id"] == "seaview" and body["kind"] == "purchase"
    assert body["rent"] is None
    # 90 000 €, a tenth as down payment, 25 years at the indicative rate.
    assert body["purchase"] == borrowing.purchase_budget(90_000, None, borrowing.LoanTerms())
    assert body["purchase"]["down_payment"] == 9_000
    assert body["purchase"]["years"] == 25 and body["purchase"]["rate_indicative"] is True


def test_budget_follows_the_readers_settings(api):
    from arpent.tools import borrowing

    r = api.get("/api/v1/listings/seaview/budget",
                params={"down_payment": 0, "years": 15, "rate_pct": 2.9, "new_build": "true"})
    assert r.status_code == 200
    terms = borrowing.LoanTerms(15, 2.9, new_build=True)
    assert r.json()["purchase"] == borrowing.purchase_budget(90_000, 0, terms)
    assert r.json()["purchase"]["down_payment_assumed"] is False
    assert r.json()["purchase"]["notary_pct"] == 2.5


def test_budget_of_a_rental_is_the_income_it_asks_for(api, explorer):  # noqa: F811
    _edit(explorer, "UPDATE listings SET kind = 'for_rent', price = 850 WHERE id = 'commerce'")
    r = api.get("/api/v1/listings/commerce/budget", params={"years": 10})
    assert r.status_code == 200
    assert r.json() == {"listing_id": "commerce", "kind": "rent", "purchase": None,
                        "rent": {"rent": 850, "income_multiple": 3, "income_required": 2550}}


@pytest.mark.usefixtures("cars_on")
@pytest.mark.parametrize("sql", [
    "UPDATE listings SET kind = 'car' WHERE id = 'commerce'",
    "UPDATE listings SET price = NULL WHERE id = 'commerce'",
    "UPDATE listings SET price = 0 WHERE id = 'commerce'",
    "UPDATE listings SET price = 1 WHERE id = 'commerce'",
    "UPDATE listings SET title = 'Recherche appartement T2 ou T3' WHERE id = 'commerce'",
    "UPDATE listings SET description = 'Vente en viager' WHERE id = 'commerce'",
])
def test_no_budget_for_a_car_or_an_ad_without_a_price(api, explorer, sql):  # noqa: F811
    _edit(explorer, sql)
    r = api.get("/api/v1/listings/commerce/budget")
    assert r.status_code == 404
    assert r.json()["detail"] == "pas de budget pour cette annonce"


def test_budget_unknown_id_or_invalid_settings(api):
    r = api.get("/api/v1/listings/nope/budget")
    assert r.status_code == 404 and r.json()["detail"] == "annonce introuvable"
    assert api.get("/api/v1/listings/bad%20id/budget").status_code == 422
    for bad in ({"years": 4}, {"years": 31}, {"rate_pct": -0.1}, {"rate_pct": 15.1},
                {"down_payment": -1}, {"down_payment": 1e9 + 1}, {"down_payment": "nan"}):
        assert api.get("/api/v1/listings/seaview/budget", params=bad).status_code == 422, bad
    for edge in ({"years": 5}, {"years": 30}, {"rate_pct": 0}, {"rate_pct": 15},
                 {"down_payment": 1e9}):
        assert api.get("/api/v1/listings/seaview/budget", params=edge).status_code == 200, edge


def test_budget_missing_database_is_a_503(tmp_path, monkeypatch):
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(tmp_path / "missing" / "dvf.duckdb"))
    monkeypatch.setattr(duck, "_con", None)
    with TestClient(main.create_app(require_auth=False), raise_server_exceptions=False) as c:
        r = c.get("/api/v1/listings/seaview/budget")
    duck.close()
    assert r.status_code == 503


def test_budget_build_ignores_what_is_not_a_price():
    from arpent.tools import borrowing, listing_budget

    terms = borrowing.LoanTerms()
    for price in (None, "90000", float("nan"), float("inf"), -5, 0):
        assert listing_budget.build({"id": "x", "kind": "for_sale", "price": price}, None, terms) is None
    assert listing_budget.build({"id": "x", "kind": "for_sale"}, None, terms) is None
    assert listing_budget.build({"id": "x", "kind": "car", "price": 9000}, None, terms) is None
    assert listing_budget.build({"id": "x", "price": 9000}, None, terms) is None
    sale = listing_budget.build({"id": "x", "kind": "for_sale", "price": 90_000}, 5_000, terms)
    assert sale == {"listing_id": "x", "kind": "purchase",
                    "purchase": borrowing.purchase_budget(90_000, 5_000, terms)}
    # One euro is a price: only nothing, or less, is not.
    assert listing_budget.build({"id": "y", "kind": "for_rent", "price": 1}, None, terms) == {
        "listing_id": "y", "kind": "rent", "rent": borrowing.rent_budget(1)}
    rent = listing_budget.build({"id": "y", "kind": "for_rent", "price": 700.0}, None, terms)
    assert rent == {"listing_id": "y", "kind": "rent", "rent": borrowing.rent_budget(700)}


# ------------------------------------------------------------------- offer

def test_offer_of_a_sale_is_the_assistants_own_answer(api):
    from arpent.tools import listing_offer

    r = api.get("/api/v1/listings/seaview/offer")
    assert r.status_code == 200
    body = r.json()
    assert body == listing_offer.find("seaview")
    assert body["listing_id"] == "seaview" and body["status"] == "advice"
    a = body["advice"]
    assert 0 < a["opening"] <= a["target"] <= a["ceiling"] <= a["price"] == 90_000
    assert sum(x["amount"] or 0 for x in a["lines"]) == a["target"]


def test_offer_counts_the_readers_works(api):
    plain = api.get("/api/v1/listings/seaview/offer").json()["advice"]
    body = api.get("/api/v1/listings/seaview/offer", params={"works": 40_000}).json()["advice"]
    assert plain["works"] == 0 and body["works"] == 40_000
    assert body["target"] < plain["target"]
    assert next(x for x in body["lines"] if x["key"] == "works")["amount"] == -40_000


def test_offer_reads_the_price_history(api, explorer):  # noqa: F811
    now = int(time.time())
    conn = sqlite3.connect(explorer / "listings.db")
    conn.executemany("INSERT INTO price_history VALUES ('seaview', ?, ?, NULL)",
                     [(now - 86400 * 90, 99_000), (now - 86400 * 30, 90_000)])
    conn.commit()
    conn.close()
    lines = {x["key"]: x for x in
             api.get("/api/v1/listings/seaview/offer").json()["advice"]["lines"]}
    assert lines["cuts"]["label"] == "1 baisse déjà faite"
    assert lines["time"]["detail"].startswith("30 jours au prix actuel")


@pytest.mark.parametrize("sql, said", [
    ("UPDATE listings SET kind = 'for_rent' WHERE id = 'seaview'", "Location"),
    ("UPDATE listings SET property_type = 'immeuble' WHERE id = 'seaview'", "Immeuble entier"),
    ("UPDATE listings SET surface = NULL WHERE id = 'seaview'", "Surface absente"),
    ("UPDATE listings SET lat = 43.0, lng = 5.0 WHERE id = 'seaview'", "Moins de 8 ventes"),
])
def test_offer_says_why_there_is_none(api, explorer, sql, said):  # noqa: F811
    _edit(explorer, sql)
    r = api.get("/api/v1/listings/seaview/offer")
    assert r.status_code == 200
    assert r.json()["status"] == "refused" and r.json()["advice"] is None
    assert said in r.json()["reason"]


def test_offer_unknown_id_or_invalid_works(api):
    r = api.get("/api/v1/listings/nope/offer")
    assert r.status_code == 404 and r.json()["detail"] == "annonce introuvable"
    assert api.get("/api/v1/listings/bad%20id/offer").status_code == 422
    for bad in (-1, 1e9 + 1, "nan", "inf"):
        assert api.get("/api/v1/listings/seaview/offer",
                       params={"works": bad}).status_code == 422, bad
    for edge in (0, 1e9):
        assert api.get("/api/v1/listings/seaview/offer",
                       params={"works": edge}).status_code == 200, edge


def test_offer_missing_database_is_a_503(tmp_path, monkeypatch):
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(tmp_path / "missing" / "dvf.duckdb"))
    monkeypatch.setattr(duck, "_con", None)
    with TestClient(main.create_app(require_auth=False), raise_server_exceptions=False) as c:
        r = c.get("/api/v1/listings/seaview/offer")
    duck.close()
    assert r.status_code == 503


@pytest.mark.asyncio
async def test_offer_advice_tool(explorer):  # noqa: F811
    from arpent.server import offer_advice
    from arpent.tools import listing_offer

    assert await offer_advice("seaview", works=5_000) == listing_offer.find("seaview", 5_000)
    assert "annonce inconnue" in (await offer_advice("nope"))["error"]
    for bad in (-1.0, float("nan"), float("inf")):
        assert "montant positif" in (await offer_advice("seaview", works=bad))["error"]


def test_cards_keep_the_requested_order_and_skip_unknown_ids(api):
    r = api.get("/api/v1/listings/cards", params=[("ids", "seaview"), ("ids", "nope"), ("ids", "pro-flat"),
                                                  ("ids", "seaview")])
    assert r.status_code == 200
    assert [c["id"] for c in r.json()] == ["seaview", "pro-flat"]
    assert r.json()[0]["images"] == PHOTOS
    assert api.get("/api/v1/listings/cards").status_code == 422
    assert api.get("/api/v1/listings/cards", params={"ids": "bad id"}).status_code == 422
    from arpent.tools.cache_search import MAX_CARDS

    many = [("ids", str(i)) for i in range(MAX_CARDS + 1)]
    assert api.get("/api/v1/listings/cards", params=many).status_code == 422
    # The assistant's whole deck loads in one request (`ui_tools.MAX_IDS`).
    assert api.get("/api/v1/listings/cards", params=many[:MAX_CARDS]).status_code == 200


def test_existing_ids(explorer):  # noqa: F811
    from arpent.tools import cache_search

    assert cache_search.existing_ids(["seaview", "nope"]) == {"seaview"}
    assert cache_search.existing_ids([]) == set() and cache_search.cards([]) == []


def test_missing_database_is_a_503_not_a_500(tmp_path, monkeypatch):
    from arpent import duck
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(tmp_path / "missing" / "dvf.duckdb"))
    monkeypatch.setattr(duck, "_con", None)
    with TestClient(main.create_app(require_auth=False), raise_server_exceptions=False) as c:
        r = c.get("/api/v1/listings")
    duck.close()
    assert r.status_code == 503


def test_meta_announces_listings(api):
    assert api.get("/api/v1/meta").json()["features"]["listings"] is True


def test_openapi_documents_the_listing_models(api):
    schema = api.get("/api/openapi.json").json()
    assert "/api/v1/listings" in schema["paths"]
    assert "/api/v1/listings/{listing_id}" in schema["paths"]
    assert {"SearchPage", "ListingCard", "ListingDetail"} <= set(schema["components"]["schemas"])


# ------------------------------------------------------------------ images

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


@pytest.fixture
def upstream(monkeypatch, tmp_path):
    """Fake CDN: records every request; answers per path."""
    monkeypatch.setenv("ARPENT_IMAGE_CACHE", str(tmp_path / "img"))
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        path = request.url.path
        if path.endswith("/redirect.jpg"):
            return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
        if path.endswith("/page.html"):
            return httpx.Response(200, content=b"<script>", headers={"content-type": "text/html"})
        if path.endswith("/logo.svg"):
            return httpx.Response(200, content=b"<svg/>", headers={"content-type": "image/svg+xml"})
        if path.endswith("/huge.jpg"):
            return httpx.Response(200, content=b"x" * (images.MAX_BYTES + 1),
                                  headers={"content-type": "image/jpeg"})
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg"})

    real = httpx.AsyncClient
    monkeypatch.setattr(images.httpx, "AsyncClient",
                        lambda **kw: real(transport=httpx.MockTransport(handler), **kw))
    return calls


@pytest.fixture
def plain_api():
    return TestClient(main.create_app(require_auth=False))


def test_image_is_relayed_and_cached(plain_api, upstream):
    url = "https://img.leboncoin.fr/api/v1/lbcpb1/images/a.jpg"
    for _ in range(2):
        r = plain_api.get("/api/v1/img", params={"u": url})
        assert r.status_code == 200
        assert r.content == JPEG
        assert r.headers["content-type"] == "image/jpeg"
        assert r.headers["cache-control"] == "private, max-age=604800, immutable"
    assert upstream == [url]      # second hit served from disk


@pytest.mark.parametrize("url", [
    "http://img.leboncoin.fr/a.jpg",                 # not https
    "https://evil.example.com/a.jpg",                # not allow-listed
    "https://img.leboncoin.fr.evil.com/a.jpg",       # suffix trick
    "https://127.0.0.1/a.jpg",
    "https://user:pw@img.leboncoin.fr/a.jpg",        # credentials
    "file:///etc/passwd",
    "https://img.leboncoin.fr\n.evil.com/a.jpg",     # control character
])
def test_ssrf_attempts_are_refused_before_any_request(plain_api, upstream, url):
    assert plain_api.get("/api/v1/img", params={"u": url}).status_code == 400
    assert upstream == []


@pytest.mark.parametrize("name", ["redirect.jpg", "page.html", "logo.svg", "huge.jpg"])
def test_upstream_answers_we_will_not_relay(plain_api, upstream, name):
    url = f"https://img.leboncoin.fr/x/{name}"
    r = plain_api.get("/api/v1/img", params={"u": url})
    assert r.status_code == 502
    assert len(upstream) == 1     # the redirect was not followed


def test_extra_hosts_from_the_environment(plain_api, upstream, monkeypatch):
    monkeypatch.setenv("ARPENT_IMAGE_HOSTS", "cdn.example.org")
    r = plain_api.get("/api/v1/img", params={"u": "https://cdn.example.org/a.jpg"})
    assert r.status_code == 200


def test_cache_is_bounded(monkeypatch, tmp_path):
    monkeypatch.setenv("ARPENT_IMAGE_CACHE", str(tmp_path))
    monkeypatch.setattr(images, "MAX_ENTRIES", 10)
    for i in range(15):
        images._write_cache(f"https://img.leboncoin.fr/{i}.jpg", images.Image(b"x", "image/jpeg"))
    assert len(list(tmp_path.glob("*.bin"))) <= 11


def test_a_cached_photo_is_whole_or_not_there(monkeypatch, tmp_path):
    """Another API process may read the file while this one writes it."""
    monkeypatch.setenv("ARPENT_IMAGE_CACHE", str(tmp_path))
    url = "https://img.leboncoin.fr/a.jpg"
    images._write_cache(url, images.Image(b"old", "image/jpeg"))
    seen = []
    real = images.os.replace

    def replacing(src, dst):
        # What a reader finds at that instant: the previous photo, whole.
        seen.append((images._read_cache(url), Path(src).read_bytes(), Path(src).name))
        real(src, dst)

    monkeypatch.setattr(images.os, "replace", replacing)
    images._write_cache(url, images.Image(b"new photo", "image/png"))
    assert seen[0] == (images.Image(b"old", "image/jpeg"), b"new photo",
                       f"{images._key(url)}.bin.{os.getpid()}.tmp")
    assert seen[1][1] == b"image/png"
    assert images._read_cache(url) == images.Image(b"new photo", "image/png")
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".bin", ".type"]  # nothing left over


def test_a_photo_that_could_not_be_written_leaves_the_previous_one(monkeypatch, tmp_path):
    monkeypatch.setenv("ARPENT_IMAGE_CACHE", str(tmp_path))
    url = "https://img.leboncoin.fr/a.jpg"
    images._write_cache(url, images.Image(b"old", "image/jpeg"))

    def disk_full(src, dst):
        raise OSError("No space left on device")

    monkeypatch.setattr(images.os, "replace", disk_full)
    with pytest.raises(OSError, match="No space left"):
        images._write_cache(url, images.Image(b"new photo", "image/png"))
    assert images._read_cache(url) == images.Image(b"old", "image/jpeg")
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".bin", ".type"]


def test_parse_endpoint_resolves_communes_from_dvf(api):
    r = api.get("/api/v1/listings/parse", params={"text": "appartement vue mer à Nancy"})
    assert r.status_code == 200
    body = r.json()
    assert body["filters"] == {"property_type": "apartment", "city": "Nancy", "q": "vue mer"}
    assert {"field": "city", "label": "Nancy", "value": None} in body["chips"]
    # And the filters it returns are accepted as they are by the search.
    assert api.get("/api/v1/listings", params=body["filters"]).status_code == 200


def test_detail_counts_from_the_publication_to_the_removal(explorer):  # noqa: F811
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute("UPDATE listings SET first_seen_at=?, posted_at=?, removed_at=?, "
                     "department='54', region='Grand Est' WHERE id='seaview'",
                     (1_000_000, 1_000_000 - 5 * 86400, 1_000_000 + 30 * 86400))
    duck.close()
    full = cache_search.detail("seaview")["listing"]
    assert (full["department"], full["region"]) == ("54", "Grand Est")
    assert (full["posted_at"], full["removed_at"]) == (1_000_000 - 5 * 86400,
                                                       1_000_000 + 30 * 86400)
    assert full["days_online"] == 35.0


def test_detail_of_an_ad_taken_off_for_want_of_a_photo(explorer):  # noqa: F811
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute("UPDATE listings SET removed_at=last_seen_at, check_status='no_photo' "
                     "WHERE id='seaview'")
    duck.close()
    full = cache_search.detail("seaview")["listing"]
    assert full["removed_at"] == full["last_seen_at"]
    assert full["days_online"] is None  # nobody knows when it left


def test_detail_on_a_file_without_the_photo_check(explorer):  # noqa: F811
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute("ALTER TABLE listings DROP COLUMN check_status")
        conn.execute("UPDATE listings SET posted_at=?, removed_at=? WHERE id='seaview'",
                     (1_000_000, 1_000_000 + 3 * 86400))
    duck.close()
    duck._columns_seen.clear()
    assert cache_search.detail("seaview")["listing"]["days_online"] == 3.0


def test_detail_on_a_file_without_the_publication_date(explorer):  # noqa: F811
    with closing(sqlite3.connect(explorer / "listings.db")) as conn, conn:
        conn.execute("ALTER TABLE listings DROP COLUMN posted_at")
        conn.execute("UPDATE listings SET first_seen_at=?, removed_at=? WHERE id='seaview'",
                     (1_000_000, 1_000_000 + 2 * 86400))
    duck.close()
    duck._columns_seen.clear()
    full = cache_search.detail("seaview")["listing"]
    assert full["posted_at"] is None
    assert full["days_online"] == 2.0
