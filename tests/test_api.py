"""The FastAPI site shell (Lot 0): probes, meta, SPA fallback, legacy map, headers."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from arpent import duck
from arpent.api import main, spa


@pytest.fixture
def client() -> TestClient:
    return TestClient(main.create_app(require_auth=False))


@pytest.fixture
def built_spa(tmp_path, monkeypatch):
    """A fake Vite build, so the SPA routes are exercised without Node."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><div id=root></div>")
    (tmp_path / "assets" / "app.js").write_text("console.log('ok')")
    (tmp_path / "robots.txt").write_text("User-agent: *")
    monkeypatch.setattr(spa, "DIST", tmp_path)
    return tmp_path


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["version"]


def test_readyz_reports_each_missing_dependency(client, tmp_path, monkeypatch):
    monkeypatch.setattr(duck, "LISTINGS_DB", tmp_path / "absent.db")
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(tmp_path / "absent.duckdb"))
    r = client.get("/readyz")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "not_ready"
    assert body["checks"]["listings_db"] is False
    assert body["checks"]["dvf_db"] is False


def test_readyz_ready_when_databases_exist(client, tmp_path, monkeypatch):
    db = tmp_path / "listings.db"
    sqlite3.connect(db).close()
    dvf = tmp_path / "dvf.duckdb"
    dvf.write_bytes(b"")
    monkeypatch.setattr(duck, "LISTINGS_DB", db)
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    r = client.get("/readyz")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"


def test_meta_lists_features(client):
    body = client.get("/api/v1/meta").json()
    assert set(body["features"]) >= {"listings", "accounts", "assistant"}
    assert body["legacy_map"] == "/legacy"


def test_openapi_schema_is_served(client):
    schema = client.get("/api/openapi.json").json()
    assert "/healthz" in schema["paths"]
    assert "/api/v1/meta" in schema["paths"]
    # The SPA catch-all must not leak into the contract.
    assert not any("{path}" in p for p in schema["paths"])


def test_spa_not_built_explains_how_to_build(client, tmp_path, monkeypatch):
    monkeypatch.setattr(spa, "DIST", tmp_path / "missing")
    r = client.get("/annonces")
    assert r.status_code == 503
    assert "npm run build" in r.text


def test_spa_serves_index_for_client_routes(built_spa):
    client = TestClient(main.create_app(require_auth=False))
    for path in ("/", "/annonces", "/carte", "/chat/abc"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert 'id=root' in r.text


def test_spa_serves_public_files_and_assets(built_spa):
    client = TestClient(main.create_app(require_auth=False))
    assert client.get("/robots.txt").text == "User-agent: *"
    assert "console.log" in client.get("/assets/app.js").text


def test_spa_does_not_escape_its_directory(built_spa):
    (built_spa.parent / "secret.txt").write_text("nope")
    client = TestClient(main.create_app(require_auth=False))
    r = client.get("/..%2Fsecret.txt")
    assert "nope" not in r.text


@pytest.mark.parametrize("path", ["/api/v1/nope", "/api/nope", "/assets/missing.js"])
def test_unknown_api_paths_are_json_404_not_the_spa(built_spa, path):
    client = TestClient(main.create_app(require_auth=False))
    r = client.get(path)
    assert r.status_code == 404
    assert "id=root" not in r.text


def test_legacy_map_and_its_assets_stay_reachable(client):
    r = client.get("/legacy")
    assert r.status_code == 200
    assert "/static/map.js" in r.text
    assert client.get("/static/map.js").status_code == 200


def test_security_headers_on_every_response(client):
    for path in ("/healthz", "/legacy", "/api/v1/meta"):
        h = client.get(path).headers
        assert "form-action 'self'" in h["content-security-policy"], path
        assert "frame-ancestors 'none'" in h["content-security-policy"], path
        # MapLibre 6 loads its worker from our own origin: without 'self' here
        # no GeoJSON layer or vector tile is ever drawn.
        assert "worker-src 'self' blob:" in h["content-security-policy"], path
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
