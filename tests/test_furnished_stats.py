"""Rents and yields split between furnished and unfurnished homes: the mesh,
its panel, the commune, the zones and the dossier are the same ads, so they
say the same figures."""
from __future__ import annotations

import logging
import sqlite3
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from arpent import dossier, duck, rents, search_index, yields
from arpent.adapters import registry
from arpent.api import main
from arpent.tools import cache_search, map_communes, map_zones
from arpent.tools.cache_search import CacheQuery
from arpent.web import data

from .sections_world import bordeaux  # noqa: F401 — pytest fixture
from .test_cache_search import explorer  # noqa: F401
from .test_dossier import stubs  # noqa: F401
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


ONLY = {True: ["loyers des seules locations annoncées meublées : une annonce qui ne le dit pas n'est pas comptée"],
        False: ["loyers des seules locations annoncées non meublées : une annonce qui ne le dit pas "
                "n'est pas comptée"]}
MIXED = ["loyer toutes locations confondues : 3 meublée(s), 3 non meublée(s), 1 sans indication ; "
         "un meublé se loue en général plus cher"]


def test_the_asking_rent_mesh_and_its_panel_say_the_side(town):
    def both(filters):
        mesh = data.listing_cells(BOX, 5, kind="for_rent", metric="median_ppsqm", filters=filters)
        [cell] = mesh["features"]
        return mesh, cell["properties"], data.listing_cell(5, cell["id"], kind="for_rent",
                                                           filters=filters)["cell"]

    mesh, cell, panel = both(None)
    assert (mesh["metric"], mesh["res"], mesh["furnished"]) == ("median_ppsqm", 5, None)
    assert mesh["caveats"] == [data.MESH_MIX_CAVEAT]
    # Here the holiday let counts: an asking mesh shows the ads as they are.
    assert _figures(cell["by_furnishing"]) == _figures(panel["by_furnishing"]) == {
        "furnished": (3, 12.33, 740), "unfurnished": (3, 11.83, 710)}
    assert panel["caveats"] == [MIXED[0].replace("1 sans", "2 sans")]
    mesh, cell, panel = both({"furnished": "true"})
    assert mesh["furnished"] is True and mesh["caveats"] == panel["caveats"] == ONLY[True]
    assert cell["n"] == panel["n"] == 3 and cell["by_furnishing"] is panel["by_furnishing"] is None


def test_a_mesh_of_sales_has_no_rental_side(town):
    mesh = data.listing_cells(BOX, 5, kind="for_sale")
    assert "furnished" not in mesh and "caveats" not in mesh
    panel = data.listing_cell(5, mesh["features"][0]["id"], kind="for_sale")["cell"]
    assert "by_furnishing" not in panel and "caveats" not in panel


def test_rentals_all_in_one_state_mix_nothing(town):
    sql(town, "UPDATE listings SET furnished = 1", "DELETE FROM listings WHERE id = 'rent-holiday'")
    feature, mesh = _cell()
    asked = data.listing_cells(BOX, 5, kind="for_rent")
    panel = data.listing_cell(5, asked["features"][0]["id"], kind="for_rent")["cell"]
    book = dossier._cached_listings(LAT, LNG, 5000, None, "for_rent", 10)["asking_12m"]
    for caveats in (mesh["caveats"], asked["caveats"], panel["caveats"], book["caveats"],
                    data.cell(5, feature["id"])["rent"]["caveats"],
                    map_communes.communes(BOX, "for_rent")["caveats"]):
        assert caveats == []


def test_the_yield_mesh_keeps_its_labels_and_its_limit(town, monkeypatch):
    sql(town, rows=[_rent(f"far-{i}", 700, 60.0, offset=0.012) for i in range(3)])
    mesh = data.yield_cells(BOX, 8, metric="rent_ppsqm")
    assert (mesh["res"], mesh["metric"]) == (8, "rent_ppsqm")
    assert len(mesh["features"]) == 2
    monkeypatch.setattr(data, "CELL_LIMIT", 1)
    assert len(data.yield_cells(BOX, 8)["features"]) == 1


def test_the_panel_prices_each_side_on_enough_sales_of_its_type(town):
    cell_id = _cell()[0]["id"]
    stats = {"n": 5, "median_ppsqm": 2000.0, "median_ppsqm_appart": 2400.0, "median_ppsqm_maison": 1500.0}

    def rent(**changes):
        return data.cell_rent(5, cell_id, {**stats, **changes})

    # 11,83 €/m² × 12 / 2 400 and 12,33 × 12 / 2 400: flats against flats.
    out = rent()
    assert out["yield_pct"] == 6.08 and out["caveats"] == MIXED
    assert [out["by_furnishing"][s]["yield_pct"] for s in SIDES] == [6.17, 5.92]
    assert out["by_furnishing"]["furnished"]["sale_basis"] == out["sale_basis"] == "appartements"
    for few in (4, None):
        out = rent(n=few)
        assert out["yield_pct"] is None
        assert [out["by_furnishing"][s]["yield_pct"] for s in SIDES] == [None, None]
    # Enough sales, two rents.
    sql(town, "DELETE FROM listings WHERE id IN ('rent-0', 'rent-1', 'rent-2', 'rent-3', 'rent-4')")
    assert rent()["n"] == 2 and rent()["yield_pct"] is None


def test_a_rent_is_compared_with_the_sales_of_its_type():
    cell = {"median_ppsqm": 2000, "median_ppsqm_appart": 2400, "median_ppsqm_maison": 1500}
    assert yields.cell_sale(cell, "apartment") == (2400, "appartements")
    assert yields.cell_sale(cell, "house") == (1500, "maisons")
    assert yields.cell_sale(cell, "parking") == yields.cell_sale(cell, None) == (2000, "tous logements")
    # A village with a house let and no house sold.
    assert yields.cell_sale({**cell, "median_ppsqm_maison": None}, "house") == (2000, "tous logements")


def test_the_departments_have_their_two_sides(town):
    france = (-5.0, 42.0, 9.0, 51.0)
    out = map_communes.communes(france, "for_rent")
    of = {d["code"]: d for d in out["departments"]}
    assert _figures(of["54"]["by_furnishing"]) == _figures(out["zone"]["by_furnishing"]) == {
        "furnished": (3, 12.33, 740), "unfurnished": (3, 11.83, 710)}
    assert of["75"]["by_furnishing"] is None  # no rental there
    assert out["furnished"] is None and out["caveats"] == MIXED
    one = map_communes.communes(france, "for_rent", True)
    assert one["furnished"] is True and one["caveats"] == ONLY[True] and one["zone"]["rents"] == 3
    assert one["zone"]["by_furnishing"] is None


def test_the_commune_cells_have_their_two_sides(town):
    out = map_communes.communes(BOX, "for_rent")
    [cell] = [f["properties"] for f in out["features"]]
    assert cell["cell_rents"] == 7
    assert _figures(cell["by_furnishing"]) == {"furnished": (3, 12.33, 740), "unfurnished": (3, 11.83, 710)}
    out = map_communes.communes(BOX, "for_rent", False)
    [cell] = [f["properties"] for f in out["features"]]
    assert (cell["cell_rents"], cell["by_furnishing"]) == (3, None) and out["caveats"] == ONLY[False]
    assert out["zone"]["by_furnishing"] is None


@pytest.mark.parametrize("box", [BOX, (-5.0, 42.0, 9.0, 51.0)])
def test_sale_prices_ignore_the_state(town, box):
    out = map_communes.communes(box, "for_sale", True)
    assert out["furnished"] is None and out["caveats"] == []
    assert out["communes"] == map_communes.communes(box, "for_sale")["communes"]


def test_a_box_without_rentals_mixes_nothing(town):
    out = map_communes.communes((0.0, 44.0, 0.1, 44.1), "for_rent")
    assert out["zone"]["rents"] == 0 and out["caveats"] == []


async def test_a_zone_gives_its_rents_and_its_yield(town, sources):  # noqa: F811
    zone = await map_zones.zone("54395")
    commune = yields.commune_yield(insee="54395", with_cells=False)
    split = commune["by_furnishing"]
    assert zone["rents"] == {
        "scope": "commune", "n": 7, "median_ppsqm": 12.17, "median_rent": 730,
        "dominant_type": "apartment", "by_furnishing": split, "caveats": MIXED}
    n_sales = commune["sales"]["n_sales"]
    assert n_sales >= yields.MIN_SALES
    assert zone["yield"] == {
        "scope": "commune", "gross_yield_pct": commune["gross_yield_pct"],
        "sale_ppsqm": commune["sales"]["sale_ppsqm"], "sale_basis": commune["sales"]["basis"],
        "n_rents": 7, "n_sales": n_sales, "rent_source": yields.FROM_ADS,
        "by_furnishing": split, "caveats": MIXED}
    one = await map_zones.zone("54395", furnished=True)
    assert one["rents"]["caveats"] == one["yield"]["caveats"] == ONLY[True]
    # Asked about houses, the flats' rents say nothing.
    assert (await map_zones.zone("54395", "house"))["rents"]["n"] == 0
    _, gross = map_zones._rents("99999", "all")
    assert gross["n_sales"] == 0


async def test_every_type_is_what_a_zone_is_about_by_default(town, sources, monkeypatch):  # noqa: F811
    built = []

    async def build(*asked):
        built.append(asked)
        return {}

    monkeypatch.setattr(map_zones, "_build_zone", build)
    await map_zones.zone("54395")
    await map_zones.zone("54395", "all")
    assert built == [("54395", "all", None)]


def test_the_facts_of_an_ad_say_its_state(town):
    assert [repr(cache_search.facts(i)["listing"]["furnished"])
            for i in ("rent-0", "rent-3", "rent-mute")] == ["False", "True", "None"]


# ----------------------------------------------------------------- the dossier


def _book(kind="for_rent", furnished=None, ptype=None):
    return dossier._cached_listings(LAT, LNG, 5000, ptype, kind, 50, furnished)


def test_the_dossier_lists_the_side_asked_for(town):
    states = {i["id"]: i["furnished"] for i in _book()["items"]}
    # By `repr`: the 1 and 0 of the file are equal to true and false, and are not them.
    assert {i: repr(s) for i, s in states.items()} == {
        "rent-0": "False", "rent-1": "False", "rent-2": "False", "rent-3": "True", "rent-4": "True",
        "rent-5": "True", "rent-mute": "None", "rent-holiday": "None"}
    one = _book(furnished=True)
    assert {i["id"] for i in one["items"]} == {"rent-3", "rent-4", "rent-5"}
    asking = one["asking_12m"]
    assert (asking["n_active"], asking["by_furnishing"], asking["caveats"]) == (3, None, ONLY[True])
    # A sale has no such side.
    assert _book("for_sale", True) == _book("for_sale")
    assert "by_furnishing" not in _book("for_sale")["asking_12m"]


def test_the_dossier_counts_the_ads_gone_in_what_it_mixes(town):
    sql(town, f"UPDATE listings SET removed_at = {int(time.time()) - 86400} WHERE id = 'rent-mute'")
    asking = _book()["asking_12m"]
    assert (asking["n_active"], asking["n_removed"]) == (6, 1) and asking["caveats"] == MIXED


def test_a_plot_to_let_is_not_held_to_the_rents_of_homes(town):
    sql(town, rows=[_rent("rent-plot", 100, 1000.0, ptype="land")])  # 0,1 €/m²
    assert _book(ptype="land")["asking_12m"]["n_active"] == 1
    # Nobody saying otherwise, it is homes that are asked about.
    assert dossier._asking_12m(["id = 'rent-plot'"], [], kind="for_rent")["n_active"] == 0


@pytest.mark.parametrize("kind,live", [("for_rent", True), ("for_sale", None)])
async def test_the_dossier_hands_the_state_to_what_is_about_rents(stubs, monkeypatch, kind, live):  # noqa: F811
    seen = {}

    async def scraped(where, property_type, kind, limit, furnished=None):
        seen["live"] = furnished
        return {"n": 0, "items": []}

    monkeypatch.setattr(dossier, "_live_search", scraped)
    monkeypatch.setattr(dossier, "_cached_listings", lambda *a: seen.update(cached=a[-1]) or {"n": 0})
    monkeypatch.setattr(dossier.yields, "commune_yield",
                        lambda insee, furnished: seen.update(gross=furnished) or {})
    await dossier.build(place="Fessy", insee="74128", kind=kind, scrape=True, furnished=True)
    assert seen == {"live": live, "cached": True, "gross": True}


@pytest.mark.parametrize("furnished,sent", [(True, {"furnished": True}), (False, {"furnished": False}),
                                            (None, {})])
async def test_the_live_page_is_filtered_on_the_state(monkeypatch, furnished, sent):
    asked = []

    async def search(filters, limit):
        asked.append(filters)
        return SimpleNamespace(listings=[])

    async def index(sr, filters):
        asked.append(filters)

    monkeypatch.setattr(registry, "get", lambda _site: SimpleNamespace(search=search))
    monkeypatch.setattr(search_index, "index", index)
    await dossier._live_search({"postal_code": "54000"}, "apartment", "for_rent", 10, furnished)
    assert asked == [{"kind": "for_rent", "property_type": "apartment", "zipcode": "54000", **sent}] * 2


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


# ------------------------------------------------------------------ the yield


def _sales_of(monkeypatch, n_sales):
    """`_commune_sales` answered by type; returns what it was asked."""
    asked = []

    def sales(code, commune, kind):
        asked.append((code, commune, kind))
        return {"n_sales": n_sales[kind], "sale_ppsqm": {"apartment": 2400.0, "house": 1200.0}[kind],
                "basis": kind}

    monkeypatch.setattr(yields, "_commune_sales", sales)
    return asked


@pytest.mark.parametrize("n_sales,priced", [(5, True), (4, False)])
def test_each_side_is_priced_on_the_sales_of_its_own_type(town, monkeypatch, n_sales, priced):
    sql(town, "UPDATE listings SET property_type = 'house' WHERE furnished = 1")
    asked = _sales_of(monkeypatch, {"apartment": 40, "house": n_sales})
    split = yields.commune_yield(insee="54395", with_cells=False)["by_furnishing"]
    assert asked == [("54395", "Nancy", "apartment"), ("54395", "Nancy", "house")]
    # 11,83 €/m² × 12 / 2 400, 12,33 × 12 / 1 200.
    assert (split["unfurnished"]["yield_pct"], split["unfurnished"]["sale_basis"]) == (5.92, "apartment")
    assert (split["furnished"]["yield_pct"], split["furnished"]["sale_basis"]) == (
        (12.33, "house") if priced else (None, None))


def test_a_type_asked_for_prices_both_sides(town, monkeypatch):
    asked = _sales_of(monkeypatch, {"apartment": 40, "house": 40})
    sql(town, "UPDATE listings SET property_type = 'house' WHERE id = 'rent-mute'")
    out = yields.commune_yield(insee="54395", property_type="apartment", with_cells=False)
    assert out["rents"]["n"] == 6 and asked == [("54395", "Nancy", "apartment")]
    assert out["by_furnishing"]["furnished"]["yield_pct"] == 6.17


def test_the_reference_rent_is_asked_for_the_same_side(town, monkeypatch):
    asked = []
    monkeypatch.setattr(rents, "reference", lambda *a, **kw: asked.append((a, kw)))
    for furnished in (True, None):
        yields.commune_yield(insee="54395", furnished=furnished, with_cells=False)
    assert asked == [(("54395", "apartment"), {"furnished": True}),
                     (("54395", "apartment"), {"furnished": None})]


def test_the_cells_of_a_commune_are_kept_to_the_side(town):
    out = yields.commune_yield(insee="54395")
    assert out["cells"] and out["cells"] == yields.commune_yield(insee="54395", res=8)["cells"]
    assert out["cells"] != yields.commune_yield(insee="54395", res=9)["cells"]
    assert sum(c["n_rent"] for c in out["cells"]) == 7
    assert sum(c["n_rent"] for c in yields.commune_yield(insee="54395", furnished=True)["cells"]) == 3


@pytest.mark.parametrize("furnished,said", [(None, []), (True, ONLY[True])])
def test_two_rentals_mix_nothing_worth_saying(town, furnished, said):
    sql(town, "DELETE FROM listings WHERE id IN ('rent-1', 'rent-2', 'rent-3', 'rent-4', 'rent-mute')")
    out = yields.commune_yield(insee="54395", furnished=furnished, with_cells=False)
    assert out["rents"]["n"] < yields.MIN_RENTS
    assert [c for c in out["caveats"] if c.startswith(("loyer toutes", "loyers des seules"))] == said


def test_a_side_asked_for_is_said_beside_the_commune_figure(town):
    assert ONLY[False][0] in yields.commune_yield(insee="54395", furnished=False)["caveats"]


def test_a_row_without_a_split_counts_nobody():
    nobody = {"n": 0, "rent_ppsqm": None, "rent_median": None, "yield_pct": None, "sale_basis": None}
    assert yields.by_furnishing({}) == {"furnished": nobody, "unfurnished": nobody}


def test_no_rental_or_no_split_is_no_mix():
    split = {"furnished": {"n": 1}, "unfurnished": {"n": 2}}
    assert yields.furnishing_caveat(0, split) is None and yields.furnishing_caveat(5, None) is None


def test_a_commune_must_be_named():
    with pytest.raises(ValueError, match="^insee or city is required$"):
        yields.commune_yield()


@pytest.mark.parametrize("n_sales,expected", [(5, 6.0), (4, None)])
def test_a_side_of_a_cell_needs_enough_sales(monkeypatch, n_sales, expected):
    row = {"n_sales": n_sales, "median_ppsqm": 2400.0,
           "furnished_n": 3, "furnished_ppsqm": 12.0, "furnished_rent": 720.0, "furnished_type": None,
           "unfurnished_n": 0, "unfurnished_ppsqm": None, "unfurnished_rent": None, "unfurnished_type": None}
    monkeypatch.setattr(yields, "furnished_sql", lambda: "furnished")
    monkeypatch.setattr(yields, "query", lambda *_a: [dict(row)])
    [cell] = yields.cell_yields(BOX, 8)
    assert cell["by_furnishing"]["furnished"]["yield_pct"] == expected


def test_the_listings_of_the_map_say_their_state(town):
    found = data.listings(BOX, kind="for_rent")["listings"]
    assert {r["id"]: repr(r["furnished"]) for r in found if r["id"] in ("rent-0", "rent-3", "rent-mute")} == {
        "rent-0": "False", "rent-3": "True", "rent-mute": "None"}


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


def test_the_filter_reads_what_a_query_string_says():
    said = {"true": True, " TRUE ": True, "1": True, True: True, "false": False, "0": False,
            False: False, "": None, None: None}
    for raw, value in said.items():
        assert data.furnished_filter(raw) is value, raw
    with pytest.raises(ValueError, match="^furnished must be true or false$"):
        data.furnished_filter("oui")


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


def test_the_premium_needs_ten_ads_a_side_and_is_rounded_to_a_tenth(lets):
    gap = lets(11.234, 10.0, 10)
    assert gap == {"pct": 12.3, "origin": "local", "source_url": None, "note": None,
                   "n_furnished": 10, "n_unfurnished": 10,
                   "source": "annonces en cache de la commune, à type et surface comparables : "
                             "10 meublées contre 10 non meublées, sur un an"}


@pytest.mark.parametrize("furnished,pct", [(10.05, 0.5), (15.0, 50.0)])
def test_a_small_or_a_large_premium_is_still_one(lets, furnished, pct):
    gap = lets(furnished, 10.0)
    assert (gap["pct"], gap["origin"]) == (pct, "local")


def test_the_premium_of_flats_is_measured_on_flats(lets, explorer):  # noqa: F811
    lets(12.0, 10.0)
    houses = [(f"h-{i}", 30 * s, float(s)) for i, s in enumerate([30, 32, 34, 45, 50, 55, 65, 70, 75, 80])]
    sql(explorer, rows=[_rent(lid, price, s, ptype="house") for lid, price, s in houses])
    sql(explorer, "UPDATE listings SET furnished = 1 WHERE id LIKE 'h-%'")
    flats = rents.premium("54395", "apartment")
    assert (flats["pct"], flats["n_furnished"]) == (20.0, 12)


def test_a_refused_measure_is_told_in_full(lets, explorer):  # noqa: F811
    lets(9.0, 10.0)
    sql(explorer, "UPDATE listings SET property_type = 'house' WHERE kind = 'for_rent'",
        "DELETE FROM listings WHERE id = 'y-0'", rows=[_rent("y-more", 270, 30.0, ptype="house"),
                                                       _rent("y-last", 270, 30.0, ptype="house")])
    sql(explorer, "UPDATE listings SET furnished = 1 WHERE id IN ('y-more', 'y-last')")
    gap = rents.premium("54395", "house")
    assert gap["note"] == (
        "mesure locale écartée (-10 %) : elle donnerait le meublé moins cher que le vide ou au même "
        "prix, un effet de mélange entre les annonces comparées ; "
        "mesurée sur des appartements, appliquée à une maison par approximation")
    assert (gap["n_furnished"], gap["n_unfurnished"]) == (13, 12)


def test_a_measure_too_high_is_told_in_full(lets):
    assert lets(16.0, 10.0)["note"] == (
        "mesure locale écartée (+60 %) : elle dépasse ce que des meubles expliquent, un effet de "
        "mélange entre les annonces comparées")


def test_without_a_cache_the_premium_is_the_national_one(monkeypatch, caplog):
    def broken(*_a):
        raise OSError("no file")

    monkeypatch.setattr(rents, "_premium_bands", broken)
    with caplog.at_level(logging.INFO, "arpent.rents"):
        assert rents.premium("54395")["origin"] == "national"
    assert [r.getMessage() for r in caplog.records] == ["no local furnished premium: OSError"]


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
