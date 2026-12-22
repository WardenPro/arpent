"""Rents and yields split between furnished and unfurnished homes: the mesh,
its panel, the commune, the zones and the dossier are the same ads, so they
say the same figures."""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from arpent import dossier, duck, rents, yields
from arpent.api import main
from arpent.tools import cache_search, map_communes, map_zones
from arpent.tools.cache_search import CacheQuery
from arpent.web import data

from .sections_world import bordeaux  # noqa: F401 — pytest fixture
from .test_cache_search import explorer  # noqa: F401
from .test_map_zones import sources  # noqa: F401
from .test_web import BBOX, LAT, LNG, RENT_COLUMNS, _rent, client, world  # noqa: F401

BOX = tuple(float(v) for v in BBOX.split(","))
SIDES = ("furnished", "unfurnished")


def sql(directory, *statements, rows=()):
    conn = sqlite3.connect(directory / "listings.db")
    for s in statements:
        conn.execute(s)
    if rows:
        conn.executemany(f"INSERT INTO listings ({RENT_COLUMNS}) VALUES ({','.join('?' * 18)})", rows)
    conn.commit()
    conn.close()


@pytest.fixture
def town(explorer):  # noqa: F811
    """Nancy's six flats at 700–750 € for 60 m²: three unfurnished (700, 710,
    720), three furnished (730, 740, 750), and one more that does not say."""
    sql(explorer,
        "UPDATE listings SET furnished = 0 WHERE id IN ('rent-0', 'rent-1', 'rent-2')",
        "UPDATE listings SET furnished = 1 WHERE id IN ('rent-3', 'rent-4', 'rent-5')",
        # Alone in its cell: gone, so that one cell and the commune hold the same ads.
        "DELETE FROM listings WHERE id = 'rent-lonely'",
        rows=[_rent("rent-mute", 900, 60.0, offset=0.002)])
    map_zones._memo.clear()
    yield explorer
    map_zones._memo.clear()


def _cell(res=5, **filters):
    """The one mesh that holds every rental of the town, at its coarsest."""
    out = data.yield_cells(BOX, res, filters=filters)
    [feature] = [f for f in out["features"] if f["properties"]["n_rent"] >= 3]
    return feature, out


def _figures(split):
    return {side: (split[side]["n"], split[side]["rent_ppsqm"], split[side]["rent_median"])
            for side in SIDES}


async def test_every_reading_of_the_same_rentals_agrees(town, sources):  # noqa: F811
    expected = {"furnished": (3, 12.33, 740), "unfurnished": (3, 11.83, 710)}
    feature, mesh = _cell()
    cell = feature["properties"]
    panel = data.cell(5, feature["id"])["rent"]
    commune = yields.commune_yield(insee="54395")
    zone = await map_zones.zone("54395")
    asked = data.listing_cells(BOX, 5, kind="for_rent")
    page = map_communes.communes(BOX, "for_rent")
    book = dossier._cached_listings(LAT, LNG, 5000, None, "for_rent", 10, None)

    # Each says that it mixes them.
    words = "3 meublée(s), 3 non meublée(s), 1 sans indication"
    for split in (cell["by_furnishing"], panel["by_furnishing"], commune["by_furnishing"],
                  zone["rents"]["by_furnishing"], page["zone"]["by_furnishing"],
                  page["communes"][0]["by_furnishing"]):
        assert _figures(split) == expected
    # The main figure stays that of all rentals, the mute one included.
    assert cell["n_rent"] == panel["n"] == commune["rents"]["n"] == zone["rents"]["n"] == 7
    assert zone["yield"]["gross_yield_pct"] == commune["gross_yield_pct"]
    assert zone["yield"]["by_furnishing"] == commune["by_furnishing"]
    assert panel["yield_pct"] == pytest.approx(cell["yield_pct"], abs=0.01)
    for side in SIDES:
        assert cell["by_furnishing"][side]["yield_pct"] == panel["by_furnishing"][side]["yield_pct"]
    assert commune["by_furnishing"]["furnished"]["yield_pct"] > \
        commune["by_furnishing"]["unfurnished"]["yield_pct"] > 0

    # Neither does the dossier count the holiday let (150 €/m²).
    asking = book["asking_12m"]
    assert _figures(asking["by_furnishing"]) == expected
    assert asking["n_active"] + asking["n_removed"] == 7
    assert any(words in c for c in asking["caveats"])
    assert asked["features"]
    assert any(words in c for c in commune["caveats"])
    assert any(words in c for c in panel["caveats"])
    assert any(words in c for c in zone["rents"]["caveats"])
    assert any(words in c for c in page["caveats"])
    assert mesh["caveats"] == asked["caveats"] == [data.MESH_MIX_CAVEAT]


@pytest.mark.parametrize("furnished,side", [(True, "furnished"), (False, "unfurnished")])
async def test_one_side_asked_for_is_that_side_of_the_split(town, sources, furnished, side):  # noqa: F811
    split = yields.commune_yield(insee="54395")["by_furnishing"][side]
    feature, mesh = _cell(furnished=str(furnished).lower())
    cell_split = _cell()[0]["properties"]["by_furnishing"][side]
    assert feature["properties"]["n_rent"] == 3 and mesh["furnished"] is furnished
    only = [f"loyers des seules locations annoncées {'meublées' if furnished else 'non meublées'} : "
            "une annonce qui ne le dit pas n'est pas comptée"]
    assert feature["properties"]["by_furnishing"] is None and mesh["caveats"] == only
    assert feature["properties"]["yield_pct"] == pytest.approx(cell_split["yield_pct"], abs=0.01)
    panel = data.cell(5, feature["id"], furnished=furnished)["rent"]
    assert (panel["n"], panel["furnished"], panel["by_furnishing"]) == (3, furnished, None)
    assert panel["yield_pct"] == cell_split["yield_pct"] and panel["caveats"] == only
    commune = yields.commune_yield(insee="54395", furnished=furnished)
    assert commune["gross_yield_pct"] == split["yield_pct"]
    assert commune["rents"]["median_ppsqm"] == split["rent_ppsqm"]
    assert commune["furnished"] is furnished and commune["by_furnishing"] is None
    zone = await map_zones.zone("54395", furnished=furnished)
    assert zone["yield"]["gross_yield_pct"] == split["yield_pct"]
    page = map_communes.communes(BOX, "for_rent", furnished)
    assert page["zone"]["rents"] == 3 and page["furnished"] is furnished
    assert page["zone"]["median_ppsqm"] == split["rent_ppsqm"]


def test_a_side_of_two_ads_has_a_count_and_no_figure(town):
    sql(town, "UPDATE listings SET furnished = NULL WHERE id = 'rent-5'")
    for split in (yields.commune_yield(insee="54395")["by_furnishing"],
                  _cell()[0]["properties"]["by_furnishing"]):
        thin = split["furnished"]
        assert thin["n"] == 2
        assert thin["rent_ppsqm"] is thin["rent_median"] is thin["yield_pct"] is None
        assert split["unfurnished"]["n"] == 3 and split["unfurnished"]["yield_pct"] > 0


def test_a_file_without_the_column_answers_as_before(town):
    """The site opens listings.db read-only: it may run before the migration."""
    duck.close()
    sql(town, "ALTER TABLE listings DROP COLUMN furnished")
    y = yields.commune_yield(insee="54395")
    assert y["gross_yield_pct"] > 0
    assert y["by_furnishing"]["furnished"]["n"] == y["by_furnishing"]["unfurnished"]["n"] == 0
    assert cache_search.search(CacheQuery(kind="for_rent"))["listings"][0]["furnished"] is None
    assert cache_search.search(CacheQuery(kind="for_rent", furnished=False))["total"] == 0


async def test_a_zone_priced_on_the_reference_says_so(town, sources, monkeypatch):  # noqa: F811
    """No ad of its own: the yield rests on the reference, not on « the furnished ads »."""
    sql(town, "UPDATE listings SET furnished = NULL")
    reference = {"rent_ppsqm": 11.0, "segment_label": "appartements", "furnished": True,
                 "premium": rents.national_premium()}
    monkeypatch.setattr(yields, "_reference", lambda *a: reference)
    zone = await map_zones.zone("54395", furnished=True)
    assert zone["rents"]["n"] == 0 and zone["yield"]["rent_source"] == yields.FROM_REFERENCE
    assert zone["yield"]["caveats"] == [
        "loyer pris dans la Carte des loyers (location vide majorée de 10 % pour le meublé) : "
        "seulement 0 location(s) en cache"]


@pytest.mark.parametrize("price,counted", [
    (239, 7), (240, 8), (3600, 8), (3601, 7)])  # 60 m²: 4 and 60 €/m², both kept
def test_the_dossier_keeps_the_band_of_the_yields(town, price, counted):
    sql(town, rows=[_rent("rent-edge", price, 60.0)])
    asking = dossier._cached_listings(LAT, LNG, 5000, None, "for_rent", 10)["asking_12m"]
    assert asking["n_active"] == counted == yields.commune_yield(insee="54395")["rents"]["n"]


def test_the_band_is_about_homes_not_garages_nor_sales(town):
    sql(town, rows=[_rent("rent-box", 30, 15.0, ptype="parking")])  # 2 €/m²
    boxes = dossier._cached_listings(LAT, LNG, 5000, "parking", "for_rent", 10)["asking_12m"]
    assert (boxes["n_active"], boxes["median_price"]) == (1, 30)
    sales = dossier._cached_listings(LAT, LNG, 5000, None, "for_sale", 10)["asking_12m"]
    assert sales["n_active"] > 0 and sales["median_ppsqm"] > yields.RENT_PPSQM_MAX


# ------------------------------------------------------------------ filters


def test_the_filter_reaches_every_list_of_ads(town, sources, client):  # noqa: F811
    mine = {True: {"rent-3", "rent-4", "rent-5"}, False: {"rent-0", "rent-1", "rent-2"}}
    with TestClient(main.create_app(require_auth=False)) as api:
        for state, ids in mine.items():
            q = str(state).lower()
            found = api.get("/api/v1/listings", params={"kind": "for_rent", "furnished": q}).json()["listings"]
            assert {l["id"] for l in found} == ids and all(l["furnished"] is state for l in found)
            pins = api.get("/api/v1/map/listings", params={
                "bbox": BBOX, "kind": "for_rent", "furnished": q}).json()["listings"]
            assert {p["id"] for p in pins} == ids and all(p["furnished"] is state for p in pins)
            legacy = client.get(f"/api/listings?bbox={BBOX}&kind=for_rent&furnished={q}").json()
            assert {l["id"] for l in legacy["listings"]} == ids
            page = api.get("/api/v1/map/communes", params={
                "bbox": BBOX, "kind": "for_rent", "furnished": q}).json()
            assert page["furnished"] is state and page["zone"]["rents"] == 3
        both = api.get("/api/v1/listings", params={"kind": "for_rent", "page_size": 50}).json()
        assert {l["furnished"] for l in both["listings"]} == {True, False, None}
        assert api.get("/api/v1/listings", params={"furnished": "peut-être"}).status_code == 422
        saved = api.get("/api/v1/map/zones/compare", params={"codes": "54395", "furnished": "true"})
        assert saved.json()["zones"][0]["rents"]["n"] == 3 and saved.json()["furnished"] is True
    assert client.get(f"/api/listings?bbox={BBOX}&furnished=oui").status_code == 400


def test_the_legacy_mesh_and_its_panel_take_the_filter(town, client):  # noqa: F811
    mesh = client.get(f"/api/cells?bbox={BBOX}&res=5&source=yield&furnished=true").json()
    [cell] = [f for f in mesh["features"] if f["properties"]["n_rent"] >= 3]
    panel = client.get(f"/api/cell/5/{cell['id']}?furnished=true").json()["rent"]
    assert panel["n"] == cell["properties"]["n_rent"] == 3 and panel["furnished"] is True
    assert client.get(f"/api/cell/5/{cell['id']}?furnished=oui").status_code == 400
    asked = client.get(f"/api/cells?bbox={BBOX}&res=5&source=listings&kind=for_rent").json()
    [ads] = [f for f in asked["features"] if f["properties"]["by_furnishing"]["furnished"]["n"]]
    one = client.get(f"/api/cell/5/{ads['id']}?source=listings&kind=for_rent").json()
    assert one["cell"]["by_furnishing"] == ads["properties"]["by_furnishing"]


# ------------------------------------------------------- the furnished premium


def _lets(prefix, furnished, ppsqm, n=12):
    return [(f"{prefix}-{i}", furnished, ppsqm * s, float(s))
            for i, s in enumerate([28, 32, 36, 44, 48, 52, 56, 62, 68, 74, 80, 86][:n])]


@pytest.fixture
def lets(explorer):  # noqa: F811
    def fill(furnished_ppsqm, unfurnished_ppsqm, n=12):
        rows = _lets("y", 1, furnished_ppsqm, n) + _lets("n", 0, unfurnished_ppsqm, n)
        sql(explorer, "DELETE FROM listings WHERE kind = 'for_rent'",
            rows=[_rent(lid, price, surface) for lid, _, price, surface in rows])
        sql(explorer, *(f"UPDATE listings SET furnished = {f} WHERE id = '{lid}'"
                        for lid, f, _, _ in rows))
        duck.close()
        return rents.premium("54395", "apartment")
    return fill


def test_the_premium_is_measured_here_when_both_sides_are_many(lets):
    gap = lets(12.0, 10.0)
    assert (gap["pct"], gap["origin"], gap["n_furnished"], gap["n_unfurnished"]) == (
        20.0, "local", 12, 12)
    assert "12 meublées contre 12 non meublées" in gap["source"] and gap["note"] is None


@pytest.mark.parametrize("furnished,unfurnished,n,said", [
    (12.0, 10.0, 9, "trop peu d'annonces"),
    (9.0, 10.0, 12, "moins cher que le vide"), (10.0, 10.0, 12, "ou au même prix"),
    (16.0, 10.0, 12, "dépasse ce que des meubles expliquent"),
])
def test_a_measure_that_cannot_be_the_furniture_is_refused(lets, furnished, unfurnished, n, said):
    gap = lets(furnished, unfurnished, n)
    assert (gap["pct"], gap["origin"]) == (rents.NATIONAL_PREMIUM_PCT, "national")
    assert said in gap["note"] and "ANIL" in gap["source"]


def test_big_furnished_flats_are_not_compared_with_small_empty_ones(explorer):  # noqa: F811
    """No size in common, no premium: the €/m² gap would be the surface's."""
    small = [(f"s-{i}", 1, 600, 24.0) for i in range(12)]
    big = [(f"b-{i}", 0, 1000, 95.0) for i in range(12)]
    sql(explorer, rows=[_rent(lid, p, s) for lid, _, p, s in small + big])
    sql(explorer, *(f"UPDATE listings SET furnished = {f} WHERE id = '{lid}'"
                    for lid, f, _, _ in small + big))
    assert rents.premium("54395")["origin"] == "national"


def test_a_house_says_the_national_figure_is_that_of_flats(explorer):  # noqa: F811
    assert "appartements" in rents.premium("54395", "house")["note"]
