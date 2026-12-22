"""The estimated rents on the map (tools/map_reference.py): « Carte des loyers »
in the map tests' world, whose rentals and sales are all in Nancy (54395)."""
from __future__ import annotations

import duckdb
import h3
import pytest
from fastapi.testclient import TestClient

from arpent import departements, duck, rents
from arpent.api import main
from arpent.tools import map_communes, map_reference
from arpent.web import data

from .test_cache_search import explorer  # noqa: F401 — fixture re-export
from .test_map_communes import BOX, FRANCE, LONELY, _add_ads, _map_ad
from .test_rents import build_rents
from .test_web import LAT, LNG, world  # noqa: F401 — fixture re-export

FAR = (48.60, 6.05)  # in BOX, away from Nancy's sales and ads


def _ref(code, rent, n_obs=100, *, name="Quelque part", segment="apartment", year=2025):
    return (code, name, code[:2], segment, rent, None, None, "commune", n_obs, n_obs, 0.7, year)


def _write(directory, *rows, statements=()):
    duck.close()
    con = duckdb.connect(str(directory / "dvf.duckdb"))
    con.execute(build_rents.DDL)
    if rows:
        con.executemany(f"INSERT INTO ref_rents VALUES ({','.join('?' * 12)})", rows)
    for s in statements:
        con.execute(s)
    con.close()


def _sold(code, lat, lng, n=10, name="Vendue"):
    """A res-8 sales cell of `code` holding this point."""
    cell = h3.latlng_to_cell(lat, lng, 8)
    at = h3.cell_to_latlng(cell)
    return (f"INSERT INTO dvf_h3 (res, cell, lat, lng, n, median_ppsqm, commune, code_commune) VALUES "
            f"(8, {h3.str_to_int(cell)}, {at[0]}, {at[1]}, {n}, 2000, '{name}', '{code}')")


def _rents(box=BOX, furnished=None):
    return map_communes.communes(box, "for_rent", furnished)


def _by_code(out):
    return {c["code_commune"]: c for c in out["communes"]}


def _props(out, code):
    return [f["properties"] for f in out["features"] if f["properties"].get("code_commune") == code]


def test_a_commune_without_an_ad_has_its_estimated_rent(explorer):  # noqa: F811
    _write(explorer, _ref("54395", 13.4, name="Nancy"), _ref("54999", 9.05, 300, name="Village"),
           # Only the segment of all flats is read.
           _ref("54395", 99.0, segment="house"), _ref("54395", 88.0, segment="apartment_12"),
           statements=[_sold("54999", *FAR, n=3), _sold("54999", FAR[0] + 0.03, FAR[1], n=1),
                       # Sold there, but unknown to the reference: nothing to say of it.
                       _sold("54998", FAR[0] - 0.03, FAR[1])])
    out = _rents()
    found = _by_code(out)
    assert set(found) == {"54395", "54999"}
    near, far = (h3.cell_to_latlng(h3.latlng_to_cell(lat, FAR[1], 8)) for lat in (FAR[0], FAR[0] + 0.03))
    village = found["54999"]
    assert village == {
        "code_commune": "54999", "commune": "Village", "ads": 0, "rents": 0, "sales": 0,
        "median_ppsqm": None, "by_furnishing": None, "reference_ppsqm": 9.05,
        "lat": pytest.approx((3 * near[0] + far[0]) / 4), "lng": pytest.approx((3 * near[1] + far[1]) / 4)}
    cells = _props(out, "54999")
    assert len(cells) == 2 and all(p == {
        "code_commune": "54999", "commune": "Village", "value": 9.05, "value_source": "reference",
        "cell_value": 9.05, "cell_sales": 0, "cell_rents": 0, "by_furnishing": None} for p in cells)
    # Nancy keeps the figures of its own ads beside the estimate.
    nancy = found["54395"]
    assert (nancy["median_ppsqm"], nancy["reference_ppsqm"], nancy["rents"]) == (12, 13.4, 7)
    drawn = _props(out, "54395")
    assert {(p["value"], p["value_source"]) for p in drawn} == {(13.4, "reference")}
    assert all(p["cell_value"] == 13.4 and p["by_furnishing"] is None
               for p in drawn if not p["cell_rents"])
    with_ads = [p for p in drawn if p["cell_rents"]]
    assert sum(p["cell_rents"] for p in with_ads) == 7
    assert all(p["cell_value"] == 13.4 and p["by_furnishing"] for p in with_ads)
    # The sales cells and the ads' cells, once each.
    ids = [f["id"] for f in out["features"]]
    assert len(ids) == len(set(ids))
    assert {f["id"] for f in data.cells(BOX, 8)["features"]
            if f["properties"]["code_commune"] == "54395"} < set(ids)
    assert out["breaks"] == data.quantile_breaks([13.4, 9.05])
    assert out["zone"]["communes"] == 2 and out["zone"]["reference_ppsqm"] == 10.14
    assert out["zone"]["median_ppsqm"] == 12 and out["zone"]["rents"] == 7
    assert out["value_kind"] == "reference_rent" and not out["truncated"]


@pytest.mark.parametrize("furnished", [None, False, True])
@pytest.mark.parametrize("box", [BOX, FRANCE])
def test_only_the_furnished_side_is_raised(explorer, furnished, box):  # noqa: F811
    _write(explorer, _ref("54395", 13.45, year=2024), _ref("54999", 10.0, year=2025),
           statements=[_sold("54999", *FAR)])
    out = _rents(box, furnished)
    area = (_by_code(out)["54395"] if box == BOX
            else next(d for d in out["departments"] if d["code"] == "54"))
    base = 13.45 if box == BOX else (13.45 + 10) / 2
    assert area["reference_ppsqm"] == round(base * 1.1 if furnished else base, 2)
    assert out["zone"]["reference_ppsqm"] == round(11.725 * 1.1 if furnished else 11.725, 2)
    assert out["reference"] == {
        "source": rents.SOURCE, "year": 2025, "surface": 52.0, "furnished": furnished is True,
        "premium_pct": 10.0 if furnished else None}
    assert out["reference"]["furnished"] is (furnished is True)
    model, state, gap, ads = out["caveats"]
    assert model == ("loyers estimés par un modèle (Carte des loyers 2025), charges comprises, pour un "
                     "appartement type de 52 m²")
    assert state == ("loyers estimés pour un logement meublé : le loyer non meublé augmenté de 10 %, un écart "
                     "moyen en France, pas mesuré dans chaque commune" if furnished
                     else "loyers estimés pour un logement non meublé")
    assert gap == ("le loyer médian de nos annonces peut s'en écarter : autres surfaces, autres types de "
                   "biens, charges parfois à part")
    assert ads.startswith("nos annonces : loyer")


def test_an_edition_without_a_year(explorer):  # noqa: F811
    _write(explorer, _ref("54395", 13.0, year=None))
    out = _rents()
    assert out["reference"]["year"] is None
    assert out["caveats"][0].startswith("loyers estimés par un modèle (Carte des loyers), ")


def test_nothing_from_the_reference_on_screen_says_so(explorer):  # noqa: F811
    before, wide = _rents(), _rents(FRANCE)
    assert before["reference"] is None and before["value_kind"] == "median_asking_rent"
    assert {p["value_source"] for p in _props(before, "54395")} == {"ads"}
    assert before["zone"]["reference_ppsqm"] is None and before["communes"][0]["reference_ppsqm"] is None
    assert before["zone"]["communes"] == wide["zone"]["departments"] == 1
    assert not any("Carte des loyers" in c or "nos annonces" in c for c in before["caveats"])
    sources = {f["id"]: f["properties"]["value_source"] for f in wide["features"]}
    assert sources["54"] == "ads" and sources["75"] is None and wide["reference"] is None
    # An empty table, or one that knows other places: the same map to the letter.
    _write(explorer)
    assert (_rents(), _rents(FRANCE)) == (before, wide)
    _write(explorer, _ref("97411", 14.0), _ref("54395", None))
    assert (_rents(), _rents(FRANCE)) == (before, wide)


def test_a_file_without_the_grid_still_reads_the_ads_communes(explorer):  # noqa: F811
    _write(explorer, _ref("54395", 13.4), _ref("54999", 9.0), statements=["DROP TABLE dvf_h3"])
    out = _rents()
    assert [(c["code_commune"], c["reference_ppsqm"]) for c in out["communes"]] == [("54395", 13.4)]
    assert out["features"] and all(p["cell_rents"] for p in _props(out, "54395"))


def test_sales_ignore_the_estimated_rents(explorer):  # noqa: F811
    before = [map_communes.communes(box) for box in (BOX, FRANCE)]
    _write(explorer, _ref("54395", 13.4))
    assert [map_communes.communes(box) for box in (BOX, FRANCE)] == before
    for out in before:
        assert "reference" not in out and "reference_ppsqm" not in out["zone"]
        assert all("value_source" not in f["properties"] for f in out["features"])


def test_the_cap_keeps_the_ads_then_every_commune(explorer, monkeypatch):  # noqa: F811
    _write(explorer, _ref("54395", 13.4), _ref("54998", 8.0), _ref("54999", 9.0), statements=[
        *(_sold("54998", FAR[0] + k * 0.02, FAR[1], n=1000 - k) for k in range(3)),
        _sold("54999", FAR[0], FAR[1] + 0.05, n=1)])
    ads = sum(1 for p in _props(_rents(), "54395") if p["cell_rents"])
    monkeypatch.setattr(map_communes, "CELL_LIMIT", ads + 2)
    out = _rents()
    assert out["truncated"] and len(out["features"]) == ads + 2
    assert sum(p["cell_rents"] for p in _props(out, "54395")) == 7
    # One cell of each commune, its busiest, before the second of the big one.
    assert len(_props(out, "54998")) == len(_props(out, "54999")) == 1
    assert next(f["id"] for f in out["features"] if f["properties"]["code_commune"] == "54998") == str(
        h3.str_to_int(h3.latlng_to_cell(*FAR, 8)))
    # Every commune of the area stays in the list.
    assert set(_by_code(out)) == {"54395", "54998", "54999"}


@pytest.mark.parametrize("city, name", [("75056", "Paris"), ("69123", "Lyon"), ("13055", "Marseille")])
def test_cities_published_by_arrondissement(explorer, city, name):  # noqa: F811
    first, second = {"75056": ("75115", "75101"), "69123": ("69383", "69381"),
                     "13055": ("13208", "13201")}[city]
    _write(explorer, _ref(first, 30.0, 300, name=f"{name} A"), _ref(second, 36.0, 100, name=f"{name} B"),
           statements=[_sold(first, *FAR)])
    _add_ads(explorer, [
        _map_ad("in-cell", *FAR, kind="for_rent", insee=city, city=name, price=1500),
        _map_ad("elsewhere", *LONELY, kind="for_rent", insee=city, city=name, price=1400)])
    out = _rents()
    found = _by_code(out)
    # The city's code has the mean rent_estimate gives, the sales' code its own.
    assert found[city]["reference_ppsqm"] == 33.0 and found[first]["reference_ppsqm"] == 30.0
    assert found[city]["ads"] == 2 and found[first]["ads"] == 0 and second not in found
    # The ad's cell is the arrondissement's, where its sales name it.
    [here], [there] = _props(out, first), _props(out, city)
    assert (here["value"], here["cell_value"], here["cell_rents"]) == (30.0, 30.0, 1)
    assert (there["value"], there["cell_value"], there["cell_rents"]) == (33.0, 33.0, 1)
    # The city does not count beside its own arrondissement.
    assert out["zone"]["reference_ppsqm"] == 30.0
    alone = _rents((LONELY[1] - 0.005, LONELY[0] - 0.005, LONELY[1] + 0.005, LONELY[0] + 0.005))
    assert alone["zone"]["reference_ppsqm"] == 33.0
    dep = next(d for d in _rents(FRANCE)["departments"] if d["code"] == city[:2])
    assert dep["reference_ppsqm"] == round((30 * 300 + 36 * 100) / 400, 2) and dep["ads"] == 2


def test_an_ad_beside_another_communes_sales_keeps_its_own(explorer):  # noqa: F811
    _write(explorer, _ref("54998", 8.0), _ref("54999", 9.0), statements=[_sold("54999", *FAR)])
    _add_ads(explorer, [_map_ad("next-door", *FAR, kind="for_rent", insee="54998", city="Voisine", price=500)])
    [cell] = _props(_rents(), "54998")
    assert (cell["value"], cell["cell_value"]) == (8.0, 8.0)
    assert not _props(_rents(), "54999")


def test_without_an_estimate_each_cell_keeps_the_rent_of_its_own_ads(explorer):  # noqa: F811
    _write(explorer, _ref("54999", 9.0))
    _add_ads(explorer, [
        _map_ad("cheap", *FAR, kind="for_rent", insee="54998", city="Voisine", price=500),
        _map_ad("dear", FAR[0] + 0.03, FAR[1], kind="for_rent", insee="54998", city="Voisine", price=700)])
    drawn = _props(_rents(), "54998")
    assert {(p["value"], p["value_source"]) for p in drawn} == {(12.0, "ads")}
    assert sorted(p["cell_value"] for p in drawn) == [10.0, 14.0]


def test_departements_weigh_their_communes_by_the_ads_of_the_model(explorer):  # noqa: F811
    _write(explorer,
           # Alsace-Moselle has no sales in DVF: coloured all the same.
           _ref("67482", 14.0, 990), _ref("67001", 4.0, 10), _ref("57463", 11.0, None),
           _ref("57001", 9.0, 0), _ref("2A004", 13.0, 1000), _ref("2B033", 12.0, 1),
           _ref("97411", 15.0, 7), _ref("97611", 16.0, 5))
    out = _rents(FRANCE)
    of = {d["code"]: d for d in out["departments"]}
    got = {code: d["reference_ppsqm"] for code, d in of.items() if d["reference_ppsqm"] is not None}
    assert got == {"67": 13.9, "57": 10.0, "2A": 13.0, "2B": 12.0}
    assert (of["67"]["ads"], of["67"]["rents"], of["67"]["median_ppsqm"]) == (0, 0, None)
    props = {f["id"]: f["properties"] for f in out["features"]}
    assert props["67"] == {"departement": "67", "nom": "Bas-Rhin", "ads": 0,
                           "value": 13.9, "value_source": "reference"}
    # Meurthe-et-Moselle: unknown to this reference, its ads speak for it.
    assert (props["54"]["value"], props["54"]["value_source"]) == (12, "ads")
    assert out["zone"]["reference_ppsqm"] == round((13900 + 20 + 13000 + 12) / 2003, 2)
    assert out["zone"]["departments"] == 5 and out["zone"]["communes"] == 0
    assert out["breaks"] == data.quantile_breaks([13.9, 10.0, 13.0, 12.0, 12])
    # Overseas départements have three characters; Mayotte is one like another.
    globe = {d["code"]: d["reference_ppsqm"] for d in _rents((-180, -60, 180, 60))["departments"]}
    assert (globe["974"], globe["976"]) == (15.0, 16.0)
    assert len(globe) == len(departements.outlines())


def test_close_up_alsace_moselle_shows_the_cells_of_its_ads(explorer):  # noqa: F811
    _write(explorer, _ref("67482", 14.0), _ref("67001", 9.0))
    _add_ads(explorer, [_map_ad("stras", 48.58, 7.75, kind="for_rent", insee="67482",
                                city="Strasbourg", price=800)])
    out = _rents((7.6, 48.5, 7.9, 48.7))
    [cell] = [f["properties"] for f in out["features"]]
    assert (cell["value"], cell["cell_value"], cell["value_source"]) == (14.0, 14.0, "reference")
    assert set(_by_code(out)) == {"67482"}


def test_one_answer_per_map_not_per_commune(explorer, monkeypatch):  # noqa: F811
    _write(explorer, *(_ref(f"54{k:03d}", 9.0) for k in range(100, 160)), statements=[
        _sold(f"54{k:03d}", LAT - 0.15 + (k - 100) * 0.005, LNG - 0.15) for k in range(100, 160)])
    asked = []
    real = duck.query
    for module in (map_communes, map_reference):
        monkeypatch.setattr(module, "query", lambda sql, params=(): asked.append(sql) or real(sql, params))
    assert len(_rents()["communes"]) > 40
    assert len(asked) <= 6


def test_through_the_route(explorer):  # noqa: F811
    _write(explorer, _ref("54395", 13.4))
    with TestClient(main.create_app(require_auth=False)) as api:
        for box in (BOX, FRANCE):
            params = {"bbox": ",".join(map(str, box))}
            body = api.get("/api/v1/map/communes", params={**params, "kind": "for_rent"}).json()
            area = next(a for a in body["departments"] or body["communes"] if a["ads"])
            assert area["reference_ppsqm"] == body["zone"]["reference_ppsqm"] == 13.4
            assert body["reference"]["surface"] == 52 and body["reference"]["premium_pct"] is None
            sale = api.get("/api/v1/map/communes", params=params).json()
            assert sale["reference"] is None and sale["zone"]["reference_ppsqm"] is None


def test_the_demo_colours_france_and_a_town_without_ads(tmp_path, monkeypatch):
    from e2e import demo_world

    dvf, listings = demo_world.build(tmp_path)
    duck.close()
    monkeypatch.setattr(duck, "DVF_DB_PATH", str(dvf))
    monkeypatch.setattr(duck, "LISTINGS_DB", listings)
    try:
        france = _rents(FRANCE)
        assert all(d["reference_ppsqm"] for d in france["departments"]) and len(france["breaks"]) >= 5
        bordeaux = _rents((-0.75, 44.75, -0.5, 44.9))
        assert len(bordeaux["communes"]) == 4 and bordeaux["features"] and not bordeaux["zone"]["ads"]
        assert all(c["commune"].endswith("(démo)") for c in bordeaux["communes"])
    finally:
        duck.close()
