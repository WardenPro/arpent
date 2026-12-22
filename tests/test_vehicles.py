"""Offline end-to-end cover for the vehicle (kind="car") path.

The car path crosses five modules — `_build_url` / `_build_api_body` in the
leboncoin adapter, `matches` in filters, `_extra` in the indexer, and
`query_cohort_cars` in the store — and each of them can drop every car
silently: a wrong category returns real-estate ads, an unfolded accent
filters out the ads the URL just asked for, a missing typed field keeps the
row out of every cohort. Nothing here touches the network.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from arpent import store
from arpent.adapters.leboncoin import _build_api_body, _build_url
from arpent.filters import SearchFilters, matches
from arpent.indexer.area import _extra
from arpent.schemas import Listing, Location, Money
from arpent.text import fold
from tests.fixtures import AD_FULL


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "listings.db"
    store._initialized.discard(str(path))
    yield path
    store._initialized.discard(str(path))


def car(
    *,
    listing_id: str = "1",
    price: float | None = 9000.0,
    brand: str = "Toyota",
    model: str = "Auris",
    year: str = "2013",
    km: str = "150 000 km",
    fuel: str = "Diesel",
    gearbox: str = "Manuelle",
    vehicle_type: str | None = None,
    zipcode: str | None = "57000",
) -> Listing:
    attrs = {
        "Marque": brand,
        "Modèle": model,
        "Année modèle": year,
        "Kilométrage": km,
        "Énergie": fuel,
        "Boîte de vitesse": gearbox,
    }
    if vehicle_type:
        attrs["Type de véhicule"] = vehicle_type
    return Listing(
        site="leboncoin",
        id=listing_id,
        url=f"https://www.leboncoin.fr/voitures/{listing_id}.htm",
        title=f"{brand} {model}",
        price=Money(amount=price) if price is not None else None,
        attributes=attrs,
        location=Location(city="Metz", zipcode=zipcode) if zipcode else None,
    )


# --------------------------------------------------------------- URL building

def _params(url: str) -> dict[str, str]:
    from urllib.parse import parse_qs, urlparse

    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


def test_car_search_targets_the_voitures_category():
    """kind="car" must land on category 2, not on real estate."""
    p = _params(_build_url(None, SearchFilters(kind="car"), 1))
    assert p["category"] == "2"


def test_car_url_carries_brand_model_and_price_cap():
    """The Toyota Auris under 11 000 € case, spelled out."""
    p = _params(_build_url(
        None,
        SearchFilters(kind="car", brand="Toyota", model="Auris", price_max=11000),
        1,
    ))
    assert p["category"] == "2"
    assert p["u_car_brand"] == "TOYOTA"
    # leboncoin prefixes the model with its brand and keeps the label's own
    # casing: TOYOTA_Auris. Upper-casing it (which this asserted until
    # 10/08/2026) returns 0 ads — measured live on department 74.
    assert p["u_car_model"] == "TOYOTA_Auris"
    assert p["price"] == "min-11000"


def test_car_url_maps_mileage_year_fuel_and_gearbox():
    p = _params(_build_url(None, SearchFilters(
        kind="car", brand="Renault", mileage_max=150000,
        year_min=2012, year_max=2018, fuel="diesel", gearbox="automatique",
    ), 1))
    assert p["mileage"] == "min-150000"
    assert p["regdate"] == "2012-2018"
    assert p["fuel"] == "2"
    assert p["gearbox"] == "2"


def test_unaccented_fuel_still_maps_to_its_url_code():
    """"electrique" and "électrique" are the same request."""
    assert _params(_build_url(None, SearchFilters(
        kind="car", fuel="electrique"), 1))["fuel"] == "4"
    assert _params(_build_url(None, SearchFilters(
        kind="car", fuel="électrique"), 1))["fuel"] == "4"


def test_hybrid_maps_to_leboncoin_hybride_not_autre():
    """5 is "Autre" on leboncoin: sending it returned 17 non-hybrid ads that
    the client-side fuel check then dropped, so every hybrid search was empty."""
    for fuel in ("hybride", "Hybride", "hybrid"):
        assert _params(_build_url(None, SearchFilters(
            kind="car", fuel=fuel), 1))["fuel"] == "6"
        body = json.loads(_build_api_body(None, SearchFilters(
            kind="car", fuel=fuel, city="Metz", zipcode="57000"), 0))
        assert body["filters"]["enums"]["fuel"] == ["6"]
    assert _params(_build_url(None, SearchFilters(
        kind="car", fuel="hybride rechargeable"), 1))["fuel"] == "8"


def test_vehicle_params_stay_off_a_real_estate_search():
    """A stray brand on a for_sale search must not leak car params."""
    p = _params(_build_url(None, SearchFilters(
        kind="for_sale", brand="Toyota", price_max=200000), 1))
    assert "u_car_brand" not in p
    assert p["category"] == "9"


def test_car_page_two_is_requested_as_page_two():
    p = _params(_build_url(None, SearchFilters(kind="car", brand="Toyota"), 2))
    assert p["page"] == "2"


# ------------------------------------------------------- finder API body

@pytest.mark.parametrize("radius,a,b", [(1, 1, 1), (2500, 1250, 1250), (2501, 1251, 1250)])
def test_url_and_api_use_the_same_two_positive_radii(radius, a, b):
    filters = SearchFilters(near={"lat": 49.1, "lng": 6.2, "radius_m": radius})
    assert _params(_build_url(None, filters, 1))["locations"] == f"France__49.1_6.2_{a}_{b}"
    body = json.loads(_build_api_body(None, filters, 0))
    assert body["filters"]["location"]["area"] == {
        "lat": 49.1, "lng": 6.2, "default_radius": a, "radius": b,
    }


def test_url_and_api_use_the_same_vehicle_codes():
    filters = SearchFilters(kind="car", city="Metz", zipcode="57000",
                            fuel="Diesel", gearbox="auto", vehicle_type="SUV")
    params = _params(_build_url(None, filters, 1))
    enums = json.loads(_build_api_body(None, filters, 0))["filters"]["enums"]
    for key, code in {"fuel": "2", "gearbox": "2", "vehicle_type": "suv"}.items():
        assert params[key] == code
        assert enums[key] == [code]


def test_api_body_for_cars_uses_category_2_and_car_enums():
    raw = _build_api_body(
        None,
        SearchFilters(kind="car", brand="Toyota", model="Auris", price_max=11000,
                      city="Metz", zipcode="57000"),
        0,
    )
    assert raw is not None
    body = json.loads(raw)
    assert body["filters"]["category"]["id"] == "2"
    assert body["filters"]["enums"]["u_car_brand"] == ["TOYOTA"]
    assert body["filters"]["enums"]["u_car_model"] == ["TOYOTA_Auris"]
    assert body["filters"]["ranges"]["price"] == {"max": 11000}


def test_api_body_is_none_without_a_mappable_location():
    """No geo the API accepts → caller must fall back to the HTML path."""
    assert _build_api_body(
        None, SearchFilters(kind="car", brand="Toyota"), 0) is None


# ------------------------------------------------------------- post-fetch match

def test_a_matching_car_passes_every_vehicle_check():
    l = car()
    f = SearchFilters(kind="car", brand="Toyota", model="Auris",
                      price_max=11000, year_min=2010, mileage_max=200000,
                      fuel="diesel", gearbox="manuelle")
    assert matches(l, f)


def test_price_cap_rejects_a_dearer_car():
    assert not matches(car(price=12500.0),
                       SearchFilters(kind="car", price_max=11000))


def test_brand_matches_without_its_accents():
    """LBC writes "Citroën"; a caller types "Citroen". Same car.

    Unfolded, this comparison failed and the search returned an empty list
    even though the URL had asked leboncoin for exactly those cars.
    """
    l = car(brand="Citroën", model="C3")
    assert matches(l, SearchFilters(kind="car", brand="Citroen"))
    assert matches(l, SearchFilters(kind="car", brand="Citroën"))


def test_fuel_matches_without_its_accents():
    l = car(fuel="Électrique")
    assert matches(l, SearchFilters(kind="car", fuel="electrique"))
    assert matches(l, SearchFilters(kind="car", fuel="électrique"))


def test_wrong_fuel_is_still_rejected():
    assert not matches(car(fuel="Diesel"),
                       SearchFilters(kind="car", fuel="electrique"))


def test_gearbox_prefix_match_survives_folding():
    assert matches(car(gearbox="Automatique"),
                   SearchFilters(kind="car", gearbox="automatique"))
    assert not matches(car(gearbox="Manuelle"),
                       SearchFilters(kind="car", gearbox="automatique"))


def test_vehicle_type_matches_without_its_accents():
    l = car(vehicle_type="Berline")
    assert matches(l, SearchFilters(kind="car", vehicle_type="berline"))


def test_a_car_missing_its_mileage_is_dropped_by_a_mileage_filter():
    l = car()
    l.attributes.pop("Kilométrage")
    assert not matches(l, SearchFilters(kind="car", mileage_max=200000))


def test_a_real_lbc_payload_matches_its_own_filters():
    """Guards the attribute *labels*: the fixture mirrors a live ad, so a
    renamed key_label breaks here rather than in production."""
    from arpent.adapters.leboncoin import listing_from_ad

    l = listing_from_ad(AD_FULL)
    assert matches(l, SearchFilters(
        kind="car", brand="Renault", model="Clio", fuel="diesel",
        gearbox="manuelle", year_min=2014, mileage_max=130000, price_max=8000,
    ))


# ------------------------------------------------------------- indexer extras

def test_a_car_sweep_records_the_fields_a_cohort_needs():
    """`query_cohort_cars` requires year AND mileage_km; a sweep that omits
    them indexes rows no cohort can ever see."""
    extra = _extra(car(), "car", "57")
    assert extra["kind"] == "car"
    assert extra["brand"] == "TOYOTA"
    assert extra["year"] == 2013
    assert extra["mileage_km"] == 150000
    assert extra["fuel"] == "diesel"
    assert extra["gearbox"] == "manuelle"


@pytest.mark.parametrize("kind", ["for_sale", "for_rent", "other", ""])
def test_non_car_sweep_preserves_its_scope_and_records_real_estate_fields(kind):
    l = Listing(site="leboncoin", id="9", url="u", title="Maison",
                price=Money(amount=200000),
                attributes={"Surface habitable": "120 m²",
                            "Nombre de pièces": "5", "Classe énergie": "D"})
    extra = _extra(l, kind, "57")
    assert extra["kind"] == kind
    assert extra["department"] == "57"
    assert extra["surface"] == 120.0
    assert extra["rooms"] == 5
    assert extra["dpe"] == "D"
    assert "mileage_km" not in extra


# --------------------------------------------------------------- cohort query

CAR_EXTRA = {
    "kind": "car", "brand": "TOYOTA", "model": "AURIS", "year": 2013,
    "mileage_km": 150000, "fuel": "diesel", "gearbox": "manuelle",
}


def test_cohort_finds_a_car_indexed_by_the_sweep(db):
    store.upsert_listings([(car(), _extra(car(), "car", "57"))], path=db)
    rows = store.query_cohort_cars(brand="Toyota", model="Auris", path=db)
    assert len(rows) == 1
    assert rows[0]["year"] == 2013 and rows[0]["mileage_km"] == 150000


def test_cohort_brand_lookup_ignores_accents(db):
    l = car(listing_id="7", brand="Citroën", model="C3")
    store.upsert_listings([(l, _extra(l, "car", "57"))], path=db)
    assert store.query_cohort_cars(brand="Citroen", path=db)
    assert store.query_cohort_cars(brand="Citroën", path=db)


def test_cohort_fuel_lookup_ignores_accents(db):
    l = car(listing_id="8", fuel="Électrique")
    store.upsert_listings([(l, _extra(l, "car", "57"))], path=db)
    assert store.query_cohort_cars(brand="Toyota", fuel="electrique", path=db)
    assert not store.query_cohort_cars(brand="Toyota", fuel="diesel", path=db)


def test_cohort_still_honours_year_and_mileage_bounds(db):
    store.upsert_listings([(car(), CAR_EXTRA)], path=db)
    assert not store.query_cohort_cars(brand="Toyota", year_min=2015, path=db)
    assert not store.query_cohort_cars(brand="Toyota", mileage_max=100000, path=db)
    assert store.query_cohort_cars(brand="Toyota", year_min=2012,
                                   mileage_max=200000, path=db)


def test_fold_is_idempotent_and_case_folding():
    assert fold("Citroën") == fold("CITROEN") == "citroen"
    assert fold(fold("Électrique")) == "electrique"
    assert fold(None) == ""


# ---------------------------------------------------------------- area sweep


def _planned_bands(kind: str, totals) -> list[str]:
    """Run `Sweeper.plan` with the network stubbed out, return the band keys."""
    import asyncio

    from arpent.indexer.area import Sweeper

    sw = Sweeper(department="57", kind=kind, checkpoint=Path(tempfile.mkdtemp()) / "cp.json")
    seen: list[str] = []
    _stub_probes(sw, totals, seen)
    asyncio.run(sw.plan())
    return seen


def _stub_probes(sw, totals, seen=None):
    """Answer each page-1 probe the way a real one does: its ads, and the count.

    A count with no ads is an unusable probe now, so the stub has to return
    ads whenever the band is not empty. The ads themselves are never stored."""
    async def fake_page(band, page, **_kw):
        if seen is not None:
            seen.append(band.key)
        total = totals(band)
        return [object()] * min(total, 40), total, "unlocker"

    sw._page = fake_page
    sw._store = lambda listings: None


def test_car_sweep_cuts_on_car_prices_not_property_prices():
    # Every car is under 50 k€: with the property edges the sweep probes one
    # useful band and ten empty ones above it.
    seen = _planned_bands("car", lambda b: 0)
    assert seen[0] == "0-1000"
    assert "0-50000" not in seen, "car sweep used the property seed edges"
    assert seen[-1] == "50000-", "top band must stay open-ended"


def test_property_sweep_keeps_its_own_edges():
    seen = _planned_bands("for_sale", lambda b: 0)
    assert seen[0] == "0-50000"


def test_dense_car_band_is_split_rather_than_truncated():
    # 2 657 ads in 20-30k (measured on dept 57) must not come back truncated:
    # halving it stays inside DEPTH_CAP long before MAX_SPLIT_DEPTH.
    from arpent.indexer.area import DEPTH_CAP

    def totals(band):
        lo, hi = band.lo or 0, band.hi
        if hi is None or lo < 20_000 or hi > 30_000:
            return 0
        # 2 657 ads spread evenly across the seed band.
        return round(2657 * (hi - lo) / 10_000)

    import asyncio

    from arpent.indexer.area import Sweeper

    sw = Sweeper(department="57", kind="car",
                 checkpoint=Path(tempfile.mkdtemp()) / "cp.json")

    _stub_probes(sw, totals)
    bands = asyncio.run(sw.plan())
    assert not sw.truncated
    assert all((b.total or 0) <= DEPTH_CAP for b in bands)


def _run_cli(argv, reports, monkeypatch, capsys):
    """Drive the indexer CLI with `sweep` stubbed. Returns (exit_code, swept, payload)."""
    import arpent.indexer.__main__ as cli

    swept: list[str] = []
    queue = list(reports)

    async def fake_sweep(dept, **kw):
        swept.append(dept)
        return {"department": dept, **queue.pop(0)}

    monkeypatch.setattr(cli, "sweep", fake_sweep)
    monkeypatch.setattr("sys.argv", ["arpent.indexer", *argv])
    code = cli.main()
    return code, swept, json.loads(capsys.readouterr().out)


@pytest.mark.usefixtures("cars_on")
def test_cli_sweeps_every_department_of_a_region(monkeypatch, capsys):
    ok = {"complete": True, "stopped": None}
    code, swept, payload = _run_cli(
        ["--department", "54,55,57,88", "--kind", "car"], [ok] * 4, monkeypatch, capsys,
    )
    assert swept == ["54", "55", "57", "88"]
    assert isinstance(payload, list) and len(payload) == 4
    assert code == 0


def test_cli_stops_the_region_at_the_spend_ceiling_and_reports_failure(monkeypatch, capsys):
    # The ceiling is global: carrying on would only re-report the same wall,
    # and the run must NOT exit 0 while two departments were never started.
    walled = {"complete": False, "stopped": "plafond de dépense atteint"}
    code, swept, _ = _run_cli(
        ["--department", "54,55,57,88"],
        [{"complete": True, "stopped": None}, walled], monkeypatch, capsys,
    )
    assert swept == ["54", "55"]
    assert code == 1


def test_cli_single_department_still_prints_one_object(monkeypatch, capsys):
    code, swept, payload = _run_cli(
        ["--department", "57"], [{"complete": True, "stopped": None}], monkeypatch, capsys,
    )
    assert swept == ["57"]
    assert isinstance(payload, dict) and payload["department"] == "57"
    assert code == 0


# ------------------------------------------------- u_car_model spelling


def test_model_token_keeps_leboncoin_spelling():
    """Live tokens: TOYOTA_Auris, TOYOTA_RAV4, TOYOTA_C-HR, TOYOTA_Yaris Cross.

    Upper-casing or underscore-joining any of these returns 0 ads.
    """
    from arpent.adapters.leboncoin import _car_model_token

    def tok(brand, model):
        return _car_model_token(SearchFilters(kind="car", brand=brand, model=model))

    assert tok("Toyota", "Auris") == "TOYOTA_Auris"
    assert tok("Toyota", "RAV4") == "TOYOTA_RAV4"
    assert tok("Toyota", "C-HR") == "TOYOTA_C-HR"
    # Spaces survive — "TOYOTA_Yaris_Cross" matches nothing on leboncoin.
    assert tok("Toyota", "Yaris Cross") == "TOYOTA_Yaris Cross"
    assert tok("Toyota", "PROACE CITY Verso") == "TOYOTA_PROACE CITY Verso"


def test_model_url_param_is_not_upper_cased():
    p = _params(_build_url(None, SearchFilters(
        kind="car", brand="Toyota", model="Yaris Cross"), 1))
    assert p["u_car_model"] == "TOYOTA_Yaris Cross"


def _search_pages(monkeypatch, pages, **filter_kw):
    """Drive `_search_with` over canned pages. Returns (kept, urls_requested)."""
    import asyncio

    from arpent.adapters.leboncoin import LeboncoinAdapter

    a = LeboncoinAdapter()
    urls: list[str] = []
    queue = list(pages)

    async def fake_fetch_page(url, backend="auto", **_chain_kwargs):
        urls.append(url)
        # Past the end: no ads and no total, so an exhausted queue cannot
        # overwrite the total the real pages reported.
        return (queue.pop(0) if queue else ([], None))

    monkeypatch.setattr(a, "_fetch_page", fake_fetch_page)
    res = asyncio.run(a._search_with(
        query=None, filters=SearchFilters(**filter_kw), start_page=1, limit=20,
        backend="browser", max_pages=3,
    ))
    return res, urls


@pytest.mark.usefixtures("cars_on")
def test_an_unknown_model_spelling_retries_without_the_param(monkeypatch):
    """A caller typing "AURIS" must still get Auris ads, not an empty list."""
    auris = {"list_id": 1, "subject": "Toyota Auris",
             "attributes": [{"key_label": "Marque", "value_label": "Toyota"},
                            {"key_label": "Modèle", "value_label": "Auris"}],
             "url": "https://www.leboncoin.fr/ad/voitures/1"}
    yaris = {"list_id": 2, "subject": "Toyota Yaris",
             "attributes": [{"key_label": "Marque", "value_label": "Toyota"},
                            {"key_label": "Modèle", "value_label": "Yaris"}],
             "url": "https://www.leboncoin.fr/ad/voitures/2"}
    res, urls = _search_pages(
        monkeypatch,
        [([], 0),                  # u_car_model=TOYOTA_AURIS matches nothing
         ([auris, yaris], 2)],     # retry without it
        kind="car", brand="Toyota", model="AURIS",
    )
    assert "u_car_model" in urls[0]
    assert "u_car_model" not in urls[1], "retry must drop the model param"
    # The other model is fetched but never kept: post-fetch matching stands.
    assert [l.id for l in res.listings] == ["1"]
    assert res.total == 2, "the empty attempt's 0 must not stand as the total"


@pytest.mark.usefixtures("cars_on")
def test_a_genuinely_empty_search_stays_empty(monkeypatch):
    res, urls = _search_pages(
        monkeypatch, [([], 0), ([], 0)],
        kind="car", brand="Toyota", model="Auris",
    )
    assert res.listings == []
    assert len(urls) == 2, "retry happens once, then the search gives up"
