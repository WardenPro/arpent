"""`/api/v1/listings` and `/api/v1/img` through the FastAPI app."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from mcp_scraper.api import images, main

from .test_cache_search import PHOTOS, explorer  # noqa: F401 — fixture re-export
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


def test_cards_keep_the_requested_order_and_skip_unknown_ids(api):
    r = api.get("/api/v1/listings/cards", params=[("ids", "seaview"), ("ids", "nope"), ("ids", "pro-flat"),
                                                  ("ids", "seaview")])
    assert r.status_code == 200
    assert [c["id"] for c in r.json()] == ["seaview", "pro-flat"]
    assert r.json()[0]["images"] == PHOTOS
    assert api.get("/api/v1/listings/cards").status_code == 422
    assert api.get("/api/v1/listings/cards", params={"ids": "bad id"}).status_code == 422
    assert api.get("/api/v1/listings/cards", params=[("ids", str(i)) for i in range(21)]).status_code == 422


def test_existing_ids(explorer):  # noqa: F811
    from mcp_scraper.tools import cache_search

    assert cache_search.existing_ids(["seaview", "nope"]) == {"seaview"}
    assert cache_search.existing_ids([]) == set() and cache_search.cards([]) == []


def test_missing_database_is_a_503_not_a_500(tmp_path, monkeypatch):
    from mcp_scraper import duck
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
    monkeypatch.setenv("LBC_IMAGE_CACHE", str(tmp_path / "img"))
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
        assert "max-age" in r.headers["cache-control"]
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
    monkeypatch.setenv("LBC_IMAGE_HOSTS", "cdn.example.org")
    r = plain_api.get("/api/v1/img", params={"u": "https://cdn.example.org/a.jpg"})
    assert r.status_code == 200


def test_cache_is_bounded(monkeypatch, tmp_path):
    monkeypatch.setenv("LBC_IMAGE_CACHE", str(tmp_path))
    monkeypatch.setattr(images, "MAX_ENTRIES", 10)
    for i in range(15):
        images._write_cache(f"https://img.leboncoin.fr/{i}.jpg", images.Image(b"x", "image/jpeg"))
    assert len(list(tmp_path.glob("*.bin"))) <= 11


def test_parse_endpoint_resolves_communes_from_dvf(api):
    r = api.get("/api/v1/listings/parse", params={"text": "appartement vue mer à Nancy"})
    assert r.status_code == 200
    body = r.json()
    assert body["filters"] == {"property_type": "apartment", "city": "Nancy", "q": "vue mer"}
    assert {"field": "city", "label": "Nancy", "value": None} in body["chips"]
    # And the filters it returns are accepted as they are by the search.
    assert api.get("/api/v1/listings", params=body["filters"]).status_code == 200
