"""Tests de régression du parcours annonces : `search_cache`, la fiche, les cartes.

Ils verrouillent le comportement *actuel* de `tools/cache_search.py` filtre par
filtre, tri par tri, sur le même monde DuckDB + SQLite que `test_cache_search`
(ventes DVF à ~2 000 €/m² autour de Nancy, voitures, terrains, garage) auquel
s'ajoutent quelques annonces écrites pour ces cas : une maison, des locations,
une annonce sans prix, sans surface, sans coordonnées, une retirée, une vue il y
a longtemps. Rien ne sort sur le réseau.

Chaque test dit ce qu'il garde : si l'un d'eux rougit, c'est qu'un filtre, un
tri ou un champ de carte a changé de sens pour l'explorateur ou l'assistant.
"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from arpent import duck, market, scoring, store
from arpent.tools import cache_search, query_parse
from arpent.tools.cache_search import CacheQuery
from arpent.web import data

from .test_cache_search import NOW, explorer, ids  # noqa: F401 — fixture re-export
from .test_web import LAT, LNG, _rentals, world  # noqa: F401 — fixture re-export

DAY = 86_400
# Les locations du monde de test_web, écrites en `for_rent` comme par l'indexeur.
WORLD_RENTS = {r[0] for r in _rentals()}


def _row(lid: str, **over) -> dict:
    """Une annonce de vente à Nancy, près du bloc DVF ; `over` remplace un champ."""
    base = {
        "id": lid, "site": "leboncoin", "kind": "for_sale", "property_type": "apartment",
        "surface": 55.0, "rooms": 3, "dpe": "D", "price": 100_000.0, "seller_kind": "private",
        "title": f"Annonce {lid}", "url": f"https://www.leboncoin.fr/ad/{lid}",
        "lat": LAT + 0.004, "lng": LNG + 0.004, "zipcode": "54000", "city": "Nancy",
        "department": "54", "insee_code": "54395",
        "first_seen_at": NOW - 20 * DAY, "last_seen_at": NOW - DAY, "description": "",
    }
    base.update(over)
    return base


EXTRA = [
    _row("house-big", property_type="house", surface=140.0, rooms=6, price=260_000.0,
         dpe="E", title="Maison familiale avec jardin"),
    _row("no-price", price=None, title="Prix sur demande"),
    _row("no-surface", surface=None, price=70_000.0, title="Surface inconnue"),
    _row("no-coords", lat=None, lng=None, price=80_000.0, title="Sans position"),
    _row("old-seen", last_seen_at=NOW - 40 * DAY, price=101_000.0, title="Vue il y a longtemps"),
    _row("gone", removed_at=NOW - DAY, price=102_000.0, title="Annonce retirée vue mer"),
    _row("vandoeuvre", city="Vandœuvre-lès-Nancy", zipcode="54500", price=103_000.0,
         title="Appartement à Vandœuvre"),
    _row("rent-small", kind="for_rent", price=650.0, surface=45.0, rooms=2,
         title="Location T2", description="Proche gare, piscine dans la résidence."),
    _row("rent-big", kind="for_rent", price=900.0, surface=70.0, rooms=3, title="Location T3"),
    _row("car-nocoords", kind="car", property_type=None, surface=None, rooms=None, dpe=None,
         price=7_000.0, lat=None, lng=None, title="Citroën C3 sans position"),
]


def _insert(path, rows: list[dict]) -> None:
    conn = sqlite3.connect(path)
    for r in rows:
        cols = list(r)
        conn.execute(
            f"INSERT INTO listings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [r[c] for c in cols],
        )
    store._read_sales(conn)  # as `upsert_listings` does: an unread sale is in no median
    conn.commit()
    conn.close()


@pytest.fixture
def reg(explorer):  # noqa: F811 — pytest fixture injection
    _insert(explorer / "listings.db", EXTRA)
    return explorer


def search(**kw) -> dict:
    return cache_search.search(CacheQuery(page_size=100, **kw))


def found(**kw) -> set[str]:
    return set(ids(search(**kw)))


# ------------------------------------------------------------ filtres prix/surface

def test_all_15225_properties_can_be_paged_in_price_order(reg):
    _insert(reg / "listings.db", [_row(f"deep-{n}", city="Test", price=100_000 + n)
                                 for n in range(15_225)])

    def page(number):
        return cache_search.search(CacheQuery(offset=(number - 1) * 20, city="Test", sort="price_asc"))

    assert ids(page(501)) == [f"deep-{i}" for i in range(10_000, 10_020)]
    last = page(762)
    assert last["total"] == 15_225 and last["page"] == 762
    assert ids(last) == [f"deep-{i}" for i in range(15_220, 15_225)]
    with patch.object(cache_search, "_rows", side_effect=AssertionError):
        assert not page(763)["listings"]
        assert not cache_search.search(CacheQuery(offset=2**31 - 1))["listings"]


def test_offset_wins_over_page_and_reports_the_page_of_the_first_result(reg):
    result = cache_search.search(CacheQuery(sort="price_asc", offset=3, page=8, page_size=2))
    assert result["page"] == 2
    assert ids(result) == ids(search(sort="price_asc"))[3:5]


def test_price_bounds_are_inclusive(reg):
    # 90 000 et 95 000 sont des prix exacts du jeu : une borne égale les garde.
    inside = found(price_min=90_000, price_max=95_000)
    assert inside == {"seaview", "commerce"}


def test_price_min_alone_and_price_max_alone(reg):
    assert all(l["price"] >= 200_000 for l in search(price_min=200_000)["listings"])
    assert found(price_min=200_000) == {"far-away", "house-big"}
    cheap = found(price_max=66_000)
    assert {"bargain", "viager", "plot-bargain", "plot-agricole", "parking-bargain"} <= cheap
    assert all(l["price"] <= 66_000 for l in search(price_max=66_000)["listings"])


def test_a_price_filter_drops_the_ads_without_a_price(reg):
    assert "no-price" in found()
    assert "no-price" not in found(price_max=10_000_000)
    assert "no-price" not in found(price_min=0)


def test_surface_bounds_are_inclusive_and_drop_unknown_surfaces(reg):
    assert found(surface_min=140, surface_max=140) == {"house-big"}
    assert "no-surface" not in found(surface_min=0)
    big = search(surface_min=600)["listings"]
    assert {l["id"] for l in big} == {"plot-bargain", "plot-agricole"}


def test_rooms_min_is_a_floor(reg):
    assert found(rooms_min=6) == {"house-big"}
    assert all((l["rooms"] or 0) >= 3 for l in search(rooms_min=3)["listings"])


# ------------------------------------------------------------- filtres de lieu

@pytest.mark.parametrize("city", ["Nancy", "nancy", "NANCY"])
def test_city_is_a_case_insensitive_commune(reg, city):
    got = found(city=city)
    assert {"seaview", "bargain"} <= got
    assert not {"far-away", "vandoeuvre"} & got
    assert not found(city="nan")


def test_city_folds_accents_both_ways(reg):
    assert "vandoeuvre" in found(city="vandoeuvre les nancy")
    assert "vandoeuvre" in found(city="Vandœuvre-LÈS-Nancy")
    assert found(city="Strasbourg") == {"far-away"}


def test_zipcode_is_exact(reg):
    assert found(zipcode="54500") == {"vandoeuvre"}
    assert found(zipcode="67000") == {"far-away"}
    assert found(zipcode="13600") == set()


def test_department_filter(reg):
    assert found(department="67") == {"far-away"}
    assert "far-away" not in found(department="54")


def test_department_2a_is_matched_case_insensitively(reg):
    _insert(reg / "listings.db", [_row("ajaccio", department="2A", city="Ajaccio",
                                       zipcode="20000", lat=41.92, lng=8.74)])
    assert found(department="2a") == {"ajaccio"}
    assert found(department="2A") == {"ajaccio"}


def test_near_circle_keeps_the_inside_and_drops_ads_without_coordinates(reg):
    near = found(near=f"{LAT},{LNG}", radius_km=2)
    assert {"seaview", "bargain", "house-big"} <= near
    assert "far-away" not in near
    assert "no-coords" not in near
    # Sans cercle, l'annonce sans coordonnées reste listée.
    assert "no-coords" in found()


def test_a_tiny_radius_excludes_ads_just_outside(reg):
    # `seaview` est à ~0,4 km du centre : un cercle de 100 m le laisse dehors.
    assert "seaview" not in found(near=f"{LAT},{LNG}", radius_km=0.1)
    assert "seaview" in found(near=f"{LAT},{LNG}", radius_km=1)


# ------------------------------------------------------------- autres filtres

def test_property_type_is_exact(reg):
    assert found(property_type="house") == {"house-big"}
    assert found(property_type="land") == {"plot-bargain", "plot-agricole"}
    assert found(property_type="parking") == {"parking-bargain"}
    assert "house-big" not in found(property_type="apartment")


@pytest.mark.parametrize("ceiling,allowed", [
    ("A", {"A"}), ("B", {"A", "B"}), ("C", {"A", "B", "C"}), ("G", set("ABCDEFG")),
])
def test_dpe_ceiling_keeps_only_the_better_letters(reg, ceiling, allowed):
    listings = search(dpe_max=ceiling)["listings"]
    assert listings
    assert {l["dpe"] for l in listings} <= allowed


def test_a_dpe_ceiling_drops_ads_whose_dpe_is_unknown(reg):
    # Verrouille le comportement actuel : sans DPE, l'annonce sort de la sélection
    # dès qu'un plafond est posé (les terrains n'ont pas de DPE).
    assert "plot-bargain" in found()
    assert "plot-bargain" not in found(dpe_max="G")


def test_seller_kind(reg):
    pro = search(seller_kind="pro")["listings"]
    assert [l["id"] for l in pro] == ["pro-flat"]
    assert all(l["seller_kind"] == "private" for l in search(seller_kind="private")["listings"])


def test_seen_days_drops_ads_not_seen_recently(reg):
    assert "old-seen" in found()
    assert "old-seen" not in found(seen_days=30)
    assert "old-seen" in found(seen_days=60)


def test_filters_combine_with_and(reg):
    got = found(city="Nancy", property_type="apartment", price_max=95_000, dpe_max="C")
    assert got == {"seaview"}


# ------------------------------------------------------------- mots-clés

def test_keywords_match_title_or_body_and_fold_accents(reg):
    assert "house-big" in found(q="JARDIN")                 # titre
    assert "seaview" in found(q="balcon")                   # description
    assert "commerce" in found(q="idéal")
    assert "commerce" in found(q="ideal")


def test_every_comma_term_must_match(reg):
    assert found(q="vue mer, balcon") == {"seaview"}
    assert found(q="vue mer, piscine") == set()


def test_a_keyword_is_a_whole_word_not_a_substring(reg):
    # « merce » est dans « commerce » et « commerces » : un mot entier seulement.
    assert found(q="merce") == set()
    assert "commerce" in found(q="commerce")


def test_blank_or_punctuation_only_keywords_filter_nothing(reg):
    total = search()["total"]
    assert search(q="   ")["total"] == total
    assert search(q=" , ; ! ")["total"] == total


def test_regex_metacharacters_in_keywords_are_inert(reg):
    # Une parenthèse ou un point ne passent jamais tels quels dans RE2.
    assert search(q="(.*)")["total"] == search()["total"]
    assert search(q="vue.mer")["total"] == 2   # lu comme « vue mer »


# ------------------------------------------------------------- annonces retirées

def test_removed_ads_are_hidden_from_the_list_and_the_count(reg):
    assert "gone" not in found()
    assert "gone" not in found(q="vue mer")
    total_without = search()["total"]
    conn = sqlite3.connect(reg / "listings.db")
    conn.execute("UPDATE listings SET removed_at = NULL WHERE id = 'gone'")
    conn.commit()
    conn.close()
    assert search()["total"] == total_without + 1


def test_a_removed_ad_keeps_its_detail_page_and_its_card(reg):
    # Verrouille le comportement actuel : un favori ou un message du chat qui
    # pointe vers une annonce retirée l'affiche encore.
    assert cache_search.detail("gone")["listing"]["id"] == "gone"
    [card] = cache_search.cards(["gone"])
    # … et dit quand elle a quitté le site ; une annonce en ligne n'en dit rien.
    assert card["id"] == "gone" and card["removed_at"] == cache_search.detail("gone")["listing"]["removed_at"]
    assert card["removed_at"] and "removed_at" not in cache_search.cards(["seaview"])[0]
    assert cache_search.existing_ids(["gone"]) == {"gone"}


# ------------------------------------------------------------- vente / location / voiture

@pytest.mark.usefixtures("cars_on")
def test_kind_separates_sales_rentals_and_cars(reg):
    sales = search()["listings"]
    assert {l["kind"] for l in sales} == {"for_sale"}
    assert found(kind="for_rent") == {"rent-small", "rent-big"} | WORLD_RENTS
    cars = search(kind="car")["listings"]
    assert cars and {l["kind"] for l in cars} == {"car"}


def test_rentals_are_never_scored_against_dvf(reg):
    for card in search(kind="for_rent")["listings"]:
        assert card["market"] is None
        assert card["price_per_sqm"] is not None   # le loyer au m² reste affiché


def test_rental_keyword_and_price_filters(reg):
    assert found(kind="for_rent", q="piscine") == {"rent-small"}
    # rent-0 et rent-lonely du monde de test sont à 700 € pile : la borne les garde.
    assert found(kind="for_rent", price_max=700) == {"rent-small", "rent-0", "rent-lonely"}
    assert found(kind="for_rent", price_max=699) == {"rent-small"}


@pytest.mark.usefixtures("cars_on")
def test_car_filters_fold_accents_and_bound_years_and_mileage(reg):
    c3 = search(kind="car", brand="citroen", model="c3")["listings"]
    assert c3 and all(l["brand"] == "Citroën" and "C3" in l["model"] for l in c3)
    assert "other-model" not in {l["id"] for l in c3}
    peugeot = search(kind="car", brand="PEUGEOT", year_min=2020, year_max=2021)["listings"]
    assert peugeot and all(2020 <= l["year"] <= 2021 for l in peugeot)
    low_km = search(kind="car", mileage_max=60_000)["listings"]
    assert low_km and all(l["mileage_km"] <= 60_000 for l in low_km)
    assert found(kind="car", fuel="diesel") == {"other-model"}
    assert found(kind="car", gearbox="automatique") == set()


@pytest.mark.usefixtures("cars_on")
def test_cars_are_scored_against_comparable_ads(reg):
    by_id = {l["id"]: l for l in search(kind="car")["listings"]}
    assert by_id["bargain-car"]["market"]["decote_pct"] > 0
    # Une voiture n'a pas de prix au m², et sans marque elle n'a pas de cohorte.
    assert by_id["car-nocoords"]["price_per_sqm"] is None
    assert by_id["car-nocoords"]["market"] is None
    # Le filtre marque écarte une voiture dont la marque est inconnue.
    assert "car-nocoords" not in found(kind="car", brand="citroen")


# ------------------------------------------------------------- tris

def _prices(**kw) -> list:
    return [l["price"] for l in search(**kw)["listings"]]


def test_price_sorts_put_unknown_prices_last(reg):
    asc = _prices(sort="price_asc")
    desc = _prices(sort="price_desc")
    assert asc[-1] is None and desc[-1] is None
    assert asc[:-1] == sorted(asc[:-1])
    assert desc[:-1] == sorted(desc[:-1], reverse=True)


def test_ppsqm_sorts_order_on_price_per_m2_with_unknowns_last(reg):
    for sort, reverse in (("ppsqm_asc", False), ("ppsqm_desc", True)):
        listings = search(sort=sort, property_type="apartment")["listings"]
        values = [l["price_per_sqm"] for l in listings]
        known = [v for v in values if v is not None]
        assert known == sorted(known, reverse=reverse)
        assert values[len(known):] == [None] * (len(values) - len(known))


def test_surface_sort_is_biggest_first(reg):
    surfaces = [l["surface"] for l in search(sort="surface_desc")["listings"]]
    known = [s for s in surfaces if s is not None]
    assert known == sorted(known, reverse=True)
    assert surfaces[len(known):] == [None] * (len(surfaces) - len(known))


def test_recent_sort_is_last_seen_first(reg):
    listings = search(sort="recent")["listings"]
    seen = [l["last_seen_at"] for l in listings]
    assert seen == sorted(seen, reverse=True)
    assert listings[-1]["id"] == "old-seen"


def test_ties_are_broken_by_id_so_pages_are_stable(reg):
    # bargain et viager ont le même prix : l'ordre suit l'identifiant.
    order = ids(search(sort="price_asc", price_min=65_000, price_max=65_000,
                       property_type="apartment"))
    assert order == ["bargain", "viager"]


def test_default_sort_is_recent():
    assert CacheQuery().sort == "recent"
    assert CacheQuery().kind == "for_sale"
    assert CacheQuery().page_size == 20


def test_discount_sort_ranks_within_a_bounded_pool(reg, monkeypatch):
    monkeypatch.setattr(cache_search, "RANK_POOL", 3)
    out = search(sort="discount")
    assert out["ranked_within"] == 3
    assert len(out["listings"]) == 3
    assert out["total"] > 3
    with patch.object(cache_search, "_by_key", side_effect=AssertionError), \
            patch.object(cache_search, "_rows", side_effect=AssertionError):
        assert not cache_search.search(CacheQuery(sort="discount", page=2, page_size=3))["listings"]
    # À la limite exacte, aucun résultat n'est écarté.
    monkeypatch.setattr(cache_search, "RANK_POOL", out["total"])
    assert search(sort="discount")["ranked_within"] is None


def test_sql_sorts_never_report_a_ranking_pool(reg):
    for sort in ("recent", "price_asc", "price_desc", "ppsqm_asc", "ppsqm_desc", "surface_desc"):
        assert search(sort=sort)["ranked_within"] is None


@pytest.mark.parametrize("sort", ["relevance", "discount"])
def test_keyword_pool_matches_once_and_keeps_totals_beyond_the_cutoff(reg, monkeypatch, sort):
    _insert(reg / "listings.db", [
        _row("a", title="Étage élevé", price=55_000),
        _row("b", description="Étage élevé en viager", price=1_000),
        _row("c", title="Étage élevé", price=165_000),
        _row("older", title="Étage élevé", price=110_000, last_seen_at=NOW - 3 * DAY),
        _row("filtered", title="Étage élevé", price=300_000, last_seen_at=NOW),
    ])
    monkeypatch.setattr(cache_search, "RANK_POOL", 2)
    with patch.object(cache_search, "query", wraps=cache_search.query) as sql:
        result = search(sort=sort, q="etage eleve", price_max=200_000)
    assert sum("strip_accents" in call.args[0] for call in sql.call_args_list) == 1
    assert result["total"] == 4 and result["ranked_within"] == 2
    assert (result["median_price"], result["median_ppsqm"]) == (110_000, 2_000)
    assert ids(result) == ["a", "b"]
    assert result["listings"][1]["price_warning"] == "Viager"
    assert ids(search(sort=sort, q="etage eleve", price_max=200_000, offset=1)) == ["b"]


def test_ranked_keyword_without_matches_has_empty_totals(reg):
    result = search(sort="relevance", q="introuvable")
    assert result["total"] == 0 and result["listings"] == []
    assert result["median_price"] is result["median_ppsqm"] is result["ranked_within"] is None


@pytest.mark.parametrize("params, window", [
    # A ranked sort asks for its pool, or nothing once the page starts past it.
    ({}, (cache_search.RANK_POOL, 0)),
    ({"kind": "for_rent", "offset": 40}, (cache_search.RANK_POOL, 0)),
    ({"offset": cache_search.RANK_POOL - 1}, (cache_search.RANK_POOL, 0)),
    ({"offset": cache_search.RANK_POOL}, (0, 0)),
    # A SQL sort asks for its page.
    ({"sort": "recent", "page_size": 7}, (7, 0)),
    ({"sort": "price_asc", "page": 3}, (20, 40)),
])
def test_the_ids_asked_with_the_totals_are_those_of_the_page_or_of_the_pool(params, window):
    cq = CacheQuery(**({"sort": "relevance", "q": "piscine"} | params))
    with patch.object(cache_search, "_summary", return_value=({"total": 0}, [])) as summary:
        assert cache_search.search(cq)["listings"] == []
    assert summary.call_args.args[3:] == window


def test_chat_excerpts_reach_late_keywords_without_changing_explorer_cards():
    ending = "Sans piscine."
    row = _row("d", lat=None, description="Maison avec jardin. " * 400 + ending)
    cq = CacheQuery(q="piscine")
    with patch.object(cache_search, "_summary", return_value=({"total": 1}, [{"id": "d"}])), \
            patch.object(cache_search, "_by_key", return_value=[row]):
        [card] = cache_search.search(cq)["listings"]
        [chat] = cache_search.search(cq, for_assistant=True)["listings"]
    assert len(card.pop("excerpt")) <= 281
    body = chat.pop("excerpt")
    assert 5000 < len(body) <= 6000 and body.endswith(ending)
    assert card == chat


def test_relevance_breaks_rounded_ties_by_recency_and_skips_lower_estimates():
    pool = [_row(key) for key in ("unscored", "lower", "new", "old")]
    estimates = {key: (None, SimpleNamespace(score=value))
                 for key, value in (("lower", 0.57), ("new", 0.65001), ("old", 0.65004))}
    with patch.object(cache_search.ranking, "property_estimates", return_value=estimates), \
            patch.object(cache_search.ranking, "score_one", autospec=True, return_value={"score": 0.65}) as finish:
        rows, _ = cache_search._relevant_properties(pool, None, slice(0, 1))
    assert rows == [pool[2]]
    finish.assert_called_once_with(pool[2], None, SimpleNamespace(score=0.65001))


def test_relevance_falls_back_to_the_deal_score_without_keywords(reg):
    listings = search(sort="relevance", property_type="apartment", city="Nancy")["listings"]
    scores = [(l["market"] or {}).get("score") for l in listings]
    known = [s for s in scores if s is not None]
    assert known == sorted(known, reverse=True)


@pytest.mark.parametrize("q, order, reads", [
    (None, ["body", "tie-a", "tie-b", "flat", "work", "zero", "annuity"], 1),
    ("jardin, terrasse", ["tie-a", "tie-b", "flat", "work", "zero", "annuity", "body"], 2),
])
def test_relevance_only_reads_contenders_but_matches_full_scores_on_every_page(reg, q, order, reads):
    common = {"city": "Test", "title": "Jardin terrasse"}
    _insert(reg / "listings.db", [
        _row("work", **common, description="Vendu loué, gros travaux", dpe="G"),
        _row("tie-a", **common, price=103_000.01),
        _row("tie-b", **common, price=103_000),
        _row("flat", **common, price=105_000),
        _row("zero", **common, price=250_000, description="Travaux à prévoir"),
        _row("annuity", **common, price=100, description="Viager"),
        _row("body", city="Test", title="Terrasse", description="Jardin", price=99_000),
    ])
    cards = {r["id"]: r for r in search(city="Test", q=q)["listings"]}
    assert [p["flag"] for p in cards["work"]["market"]["penalties"]] == [
        "occupe_loue", "travaux_lourds", "dpe_g",
    ]
    for offset, lid in enumerate(order):
        cq = CacheQuery(city="Test", q=q, sort="relevance", page_size=1, offset=offset)
        with patch.object(scoring, "text_penalties", wraps=scoring.text_penalties) as texts:
            assert cache_search.search(cq)["listings"] == [cards[lid]]
        if offset == 0:
            assert texts.call_count == reads
    if q:
        # A page may start among title matches and end among body-only matches.
        with patch.object(market, "local_markets_sync", wraps=market.local_markets_sync) as dvf:
            page = cache_search.search(CacheQuery(city="Test", q=q, sort="relevance", page_size=2))
            assert page["listings"] == [cards["tie-a"], cards["tie-b"]]
            assert dvf.call_args.kwargs["only_keys"] == set(order) - {"body"}
        crossing = cache_search.search(CacheQuery(city="Test", q=q, sort="relevance", offset=5, page_size=2))
        assert crossing["listings"] == [cards["annuity"], cards["body"]]


def test_discount_pagination_has_no_overlap(reg):
    total = search(sort="discount")["total"]
    seen: list[str] = []
    page = 1
    while len(seen) < total:
        got = ids(cache_search.search(CacheQuery(sort="discount", page=page, page_size=4)))
        assert got, f"page {page} vide alors que {total - len(seen)} annonces restent"
        seen += got
        page += 1
    assert len(seen) == len(set(seen)) == total


def test_a_viager_warning_overrides_a_previously_computed_score():
    card = cache_search.card(_row("special", title="Viager occupé"), {"score": 99, "decote_pct": 79})
    assert card["price_warning"] == "Viager" and card["market"] is None


def test_non_comparable_prices_are_identified_and_never_graded(reg):
    _insert(reg / "listings.db", [
        _row("wanted", title="Recherche appartement T2 ou T3 récent", price=1),
        _row("buyer", title="Je cherche une maison", price=130_000),
        _row("symbolic", title="Appartement 65 m²", price=1),
        _row("term", description="Vente à terme, bouquet et mensualités"),
        _row("bid", description="Vente sur licitation"),
        _row("regular", title="Appartement recherché", description="Aucune sollicitation d’agences"),
    ])
    cases = {"viager": "Viager", "wanted": "Demande", "buyer": "Demande",
             "symbolic": "Prix symbolique", "term": "Vente à terme", "bid": "Vente aux enchères"}
    for sort in ("price_asc", "discount", "relevance"):
        rows = search(sort=sort)["listings"]
        cards = {r["id"]: r for r in rows}
        assert cards["regular"]["market"] and not cards["regular"].get("price_warning")
        for lid, warning in cases.items():
            assert cards[lid]["price_warning"].startswith(warning)
            assert cards[lid]["market"] is None and cards[lid]["price_per_sqm"] is None
            if sort == "discount":
                assert rows.index(cards[lid]) > rows.index(cards["regular"])
    for card in cache_search.cards(list(cases)):
        detail = cache_search.detail(card["id"])
        assert card["price_warning"] == detail["listing"]["price_warning"]
        assert card["market"] is detail["listing"]["market"] is None
        assert not detail.get("trend") or detail["trend"]["listing_value"] is None
    symbol = search(price_max=1)
    assert symbol["total"] == 2 and symbol["median_price"] is symbol["median_ppsqm"] is None
    by_unit = search(sort="ppsqm_asc")["listings"]
    assert all(r["price_per_sqm"] is None for r in by_unit[-len(cases):])


def test_city_is_a_commune_not_a_substring(reg):
    _insert(reg / "listings.db", [
        _row("cluses", city="Nancy-sur-Cluses", zipcode="74300"),
        _row("st", city="Saint-Étienne"),
        _row("paris15", city="Paris 15e Arrondissement"),
        _row("haÿ", city="L'Haÿ-les-Roses"),
    ])
    assert found(city="Nancy").isdisjoint({"cluses", "vandoeuvre"})
    for town in ("Vandœuvre-lès-Nancy", "Vandoeuvre les Nancy"):
        assert query_parse.parse(f"appartement à {town}")["filters"] == {
            "property_type": "apartment", "city": "Vandœuvre-lès-Nancy"}
    assert "bargain" in found(city="nAnCy")
    assert found(city="Nancy-sur-Cluses") == {"cluses"}
    assert found(city="saint etienne") == {"st"}
    assert found(city="L’Haÿ les Roses") == {"haÿ"}
    assert found(city="Paris 15e Arrondissement") == {"paris15"}
    assert found(city="Paris") == {"paris15"}
    assert query_parse.parse("appartement à Paris")["filters"] == {
        "property_type": "apartment", "city": "Paris"}


def test_property_types_in_a_city_outside_dvf(reg):
    _insert(reg / "listings.db", [
        _row("flat68", title="Appartement dans un bel immeuble", city="Mulhouse"),
        _row("block68", title="Immeuble de rapport", city="Mulhouse", property_type="immeuble"),
        _row("other68", title="Immeuble proche Mulhouse", city="Cernay", property_type="immeuble"),
    ])
    for words, kind, expected in (("appartements", "apartment", "flat68"),
                                  ("immeuble", "immeuble", "block68"),
                                  ("immeubles", "immeuble", "block68")):
        parsed = query_parse.parse(f"{words} à Mulhouse")
        assert parsed["filters"] == {"property_type": kind, "city": "Mulhouse"}
        assert found(**parsed["filters"]) == {expected}


def test_discount_ties_keep_recency_across_pages(reg):
    # À 120 €/m², seul le terrain à 62 900 € affiche 25,1 % de décote.
    # Les trois autres affichent 25,0 % et restent classés par date.
    plot = {"property_type": "land", "city": "Test", "surface": 700}
    _insert(reg / "listings.db", [
        _row("z-newer", price=63_001, last_seen_at=NOW, **plot),
        _row("a-older", price=63_000, last_seen_at=NOW - 1, **plot),
        _row("less-recent", price=62_980, last_seen_at=NOW - 2, **plot),
        _row("best", price=62_900, last_seen_at=NOW - 3, **plot),
        _row("zero-price", price=0, **plot),
        _row("zero-surface", city="Test", surface=0),
        _row("negative-surface", city="Test", surface=-1),
    ])
    pages = [cache_search.search(CacheQuery(city="Test", sort="discount", page=i, page_size=1))
             for i in range(1, 8)]
    cards = [p["listings"][0] for p in pages]
    assert [c["id"] for c in cards] == [
        "best", "z-newer", "a-older", "less-recent", "negative-surface", "zero-price", "zero-surface",
    ]
    assert [c["market"]["decote_pct"] for c in cards[:4]] == [25.1, 25.0, 25.0, 25.0]
    assert all(c["market"] is None for c in cards[4:])


def test_discount_only_grades_the_page_from_one_dvf_lookup_per_type(reg):
    expected = search(sort="recent")["listings"]
    expected.sort(key=lambda c: -c["market"]["decote_pct"] if c["market"] else float("inf"))
    size = 4
    for offset in range(0, len(expected) + size, size):
        query = CacheQuery(sort="discount", page=offset // size + 1, page_size=size)
        with (
            patch.object(market, "local_markets_sync", wraps=market.local_markets_sync) as dvf,
            patch.object(scoring, "grade_property", wraps=scoring.grade_property) as grades,
            patch.object(scoring, "text_penalties", wraps=scoring.text_penalties) as texts,
        ):
            cards = cache_search.search(query)["listings"]
        assert cards == expected[offset:offset + size]
        assert grades.call_count == texts.call_count == sum(c["market"] is not None for c in cards)
        if not cards:
            dvf.assert_not_called()
            continue
        assert sorted(c.kwargs["property_type"] for c in dvf.call_args_list) == [
            "apartment", "house", "land", "parking",
        ]


def test_discount_keeps_recent_order_if_dvf_is_unavailable(reg):
    recent = ids(search(sort="recent", property_type="apartment"))
    with patch.object(market, "local_markets_sync", side_effect=OSError("DVF indisponible")) as dvf:
        result = search(sort="discount", property_type="apartment")
    dvf.assert_called_once()
    assert ids(result) == recent
    assert all(c["market"] is None for c in result["listings"])


def test_relevance_grades_the_pool_and_rental_discount_never_uses_dvf(reg):
    graded = sum(c["market"] is not None for c in search(sort="recent")["listings"])
    with patch.object(scoring, "grade_property", wraps=scoring.grade_property) as grades:
        cache_search.search(CacheQuery(sort="relevance", page_size=1))
    assert grades.call_count == graded > 1
    with patch.object(market, "local_markets_sync") as dvf:
        assert search(kind="for_rent", sort="discount") == search(kind="for_rent", sort="recent")
    dvf.assert_not_called()


# ------------------------------------------------------------- pagination

def test_a_page_past_the_end_is_empty_but_keeps_the_total(reg):
    total = search()["total"]
    out = cache_search.search(CacheQuery(page=50, page_size=20))
    assert out["listings"] == []
    assert out["total"] == total
    assert out["page"] == 50 and out["page_size"] == 20


def test_the_last_page_holds_the_remainder(reg):
    total = search()["total"]
    size = 4
    last = -(-total // size)
    out = cache_search.search(CacheQuery(page=last, page_size=size))
    assert len(out["listings"]) == total - (last - 1) * size


def test_the_summary_describes_the_whole_selection(reg):
    out = cache_search.search(CacheQuery(city="Strasbourg", page_size=1))
    assert (out["total"], out["median_price"], out["median_ppsqm"]) == (1, 200_000.0, 4000.0)
    empty = cache_search.search(CacheQuery(city="Nulle-Part"))
    assert empty["total"] == 0 and empty["listings"] == []
    assert empty["median_price"] is None and empty["median_ppsqm"] is None


# ------------------------------------------------------------- la fiche

def test_detail_of_a_flat_has_sales_cells_and_market(reg):
    d = cache_search.detail("bargain")
    assert d["listing"]["market"]["decote_pct"] > 0
    assert d["sales"] and all("ppsqm" in s and "dist_m" in s for s in d["sales"])
    dists = [s["dist_m"] for s in d["sales"]]
    assert dists == sorted(dists)
    assert d["cells"] and [c["res"] for c in d["cells"]] == sorted(c["res"] for c in d["cells"])
    assert "comparables" not in d


@pytest.mark.usefixtures("cars_on")
def test_detail_of_a_car_lists_comparables_not_sales(reg):
    d = cache_search.detail("bargain-car")
    assert d["comparables"]
    assert "sales" not in d and "cells" not in d
    assert d["listing"]["kind"] == "car"


def test_detail_without_coordinates_has_no_market_blocks(reg):
    d = cache_search.detail("no-coords")
    assert d["listing"]["id"] == "no-coords"
    assert "sales" not in d and "cells" not in d
    assert d["listing"]["market"] is None


def test_detail_of_a_rental_keeps_the_dvf_context_without_a_score(reg):
    d = cache_search.detail("rent-small")
    assert d["listing"]["market"] is None
    assert "sales" in d and "cells" in d


def test_detail_carries_the_whole_body_while_the_excerpt_is_cut(reg):
    long = "mot " * 200
    _insert(reg / "listings.db", [_row("long-body", description=long)])
    d = cache_search.detail("long-body")["listing"]
    assert d["description"] == long
    assert d["excerpt"].endswith("…") and len(d["excerpt"]) <= cache_search.EXCERPT_CHARS + 1


@pytest.mark.parametrize("missing", ["nope", "", "seaview' OR '1'='1"])
def test_unknown_detail_is_none(reg, missing):
    assert cache_search.detail(missing) is None


# ------------------------------------------------------------- les cartes du chat

def test_cards_keep_the_order_asked_and_skip_unknown_ids(reg):
    got = [c["id"] for c in cache_search.cards(["pro-flat", "nope", "seaview", "bargain"])]
    assert got == ["pro-flat", "seaview", "bargain"]


def test_cards_collapse_duplicates_keeping_the_first_position(reg):
    got = [c["id"] for c in cache_search.cards(["seaview", "bargain", "seaview"])]
    assert got == ["seaview", "bargain"]


def test_cards_are_capped(reg):
    asked = [f"x{i}" for i in range(cache_search.MAX_CARDS)] + ["seaview"]
    assert cache_search.cards(asked) == []      # « seaview » est au-delà du plafond
    assert cache_search.cards([]) == []


def test_cards_are_scored_like_the_explorer(reg):
    card = cache_search.cards(["seaview"])[0]
    listed = next(l for l in search()["listings"] if l["id"] == "seaview")
    assert card == listed


@pytest.mark.usefixtures("cars_on")
def test_existing_ids_keeps_only_known_ones(reg):
    assert cache_search.existing_ids(["seaview", "nope", "bargain-car"]) == {"seaview", "bargain-car"}
    assert cache_search.existing_ids([]) == set()


# ------------------------------------------------------------- la carte elle-même

def _card(row: dict, scored=None, now: float = 1_000_000.0, monkeypatch=None) -> dict:
    monkeypatch.setattr(cache_search, "time", SimpleNamespace(time=lambda: now))
    return cache_search.card(row, scored)


@pytest.mark.parametrize("age_days,new", [(0, True), (2.99, True), (3.0, False), (10, False)])
def test_new_badge_lasts_three_days(monkeypatch, age_days, new):
    now = 10_000_000.0
    card = _card({"id": "x", "first_seen_at": now - age_days * DAY}, now=now,
                 monkeypatch=monkeypatch)
    assert card["is_new"] is new


def test_no_first_seen_means_not_new(monkeypatch):
    assert _card({"id": "x"}, monkeypatch=monkeypatch)["is_new"] is False


@pytest.mark.parametrize("price,surface,ppsqm", [
    (100_000, 50, 2000.0), (100_000, 3, 33333.33), (None, 50, None),
    (100_000, None, None), (100_000, 0, None), (0, 50, None),
])
def test_price_per_m2_is_rounded_and_never_divides_by_nothing(monkeypatch, price, surface, ppsqm):
    card = _card({"id": "x", "price": price, "surface": surface}, monkeypatch=monkeypatch)
    assert card["price_per_sqm"] == ppsqm


def test_excerpt_flattens_whitespace_and_cuts_on_a_word(monkeypatch):
    short = _card({"id": "x", "description": "  Belle\n\nmaison\t lumineuse  "},
                  monkeypatch=monkeypatch)
    assert short["excerpt"] == "Belle maison lumineuse"
    body = ("abcdefghij " * 40).strip()
    cut = _card({"id": "x", "description": body}, monkeypatch=monkeypatch)["excerpt"]
    assert cut.endswith("…")
    assert not cut[:-1].endswith(" ")
    assert set(cut[:-1].split(" ")) == {"abcdefghij"}
    assert len(cut) <= cache_search.EXCERPT_CHARS + 1
    exact = "a" * cache_search.EXCERPT_CHARS
    assert _card({"id": "x", "description": exact}, monkeypatch=monkeypatch)["excerpt"] == exact
    assert _card({"id": "x", "description": None}, monkeypatch=monkeypatch)["excerpt"] == ""


def test_market_keeps_only_the_published_fields(monkeypatch):
    scored = {"score": 0.8, "decote_pct": 22.0, "robust_z": -1.5, "confidence": "high",
              "penalties": [], "market": {"n": 40}, "reference_model": "median",
              "expected_price": 120_000, "internal_debug": "secret", "cohort_rows": [1, 2]}
    market = _card({"id": "x"}, scored, monkeypatch=monkeypatch)["market"]
    assert set(market) == {"score", "decote_pct", "robust_z", "confidence", "penalties",
                           "market", "reference_model", "expected_price"}
    assert _card({"id": "x"}, {}, monkeypatch=monkeypatch)["market"] is None
    assert _card({"id": "x"}, None, monkeypatch=monkeypatch)["market"] is None
    partial = _card({"id": "x"}, {"decote_pct": 5.0}, monkeypatch=monkeypatch)["market"]
    assert partial == {"decote_pct": 5.0}


def test_card_payload_has_a_fixed_set_of_keys(monkeypatch):
    card = _card({"id": "x", "secret_column": 1}, monkeypatch=monkeypatch)
    assert "secret_column" not in card
    assert {"id", "kind", "price", "surface", "images", "excerpt", "price_per_sqm",
            "is_new", "market", "lat", "lng", "first_seen_at", "last_seen_at"} <= set(card)
    assert "description" not in card


@pytest.mark.parametrize("value,expected", [
    (None, None), (float("nan"), None), (float("inf"), None), (1.005, 1.0), (2.346, 2.35),
    (7, 7.0),
])
def test_round_helper(value, expected):
    assert cache_search._round(value) == expected


def test_images_keep_only_https_strings_in_order():
    raw = '["https://a/1.jpg", 42, "ftp://x", "https://a/2.jpg", {"u": 1}]'
    assert cache_search.parse_images(raw) == ["https://a/1.jpg", "https://a/2.jpg"]
    assert cache_search.parse_images(["https://a/3.jpg"]) == ["https://a/3.jpg"]
    assert cache_search.parse_images('{"a": "https://x"}') == []


# ------------------------------------------------------------- validation

@pytest.mark.parametrize("good", [
    {"department": "2A"}, {"department": "2b"}, {"department": "971"}, {"near": "-90,180"},
    {"near": "0,0"}, {"radius_km": 100}, {"page": 500}, {"page_size": 100},
    {"seen_days": 3650}, {"year_min": 1900, "year_max": 2100},
])
def test_accepts_the_edges_of_the_contract(good):
    CacheQuery(**good)


@pytest.mark.parametrize("bad", [
    {"radius_km": 100.5}, {"page": 501}, {"offset": -1}, {"offset": 2**31}, {"seen_days": 0}, {"seen_days": 3651},
    {"price_min": -1}, {"surface_max": -1}, {"rooms_min": 51}, {"year_min": 1899},
    {"property_type": "castle"}, {"seller_kind": "agency"}, {"sort": "random"},
    {"city": "x" * 81}, {"zipcode": "5400A"}, {"department": "2C"},
])
def test_rejects_just_outside_the_contract(bad):
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        CacheQuery(**bad)


def test_legacy_filters_forward_only_what_is_set():
    cq = CacheQuery(city="Nancy", price_max=1, q="vue", department="54", dpe_max="C")
    # q, department et dpe_max ont leur propre SQL ; le reste passe par data.filter_sql.
    assert cq.legacy_filters() == {"city": "Nancy", "price_max": 1}


# ------------------------------------------------------------- le bloc « annonces en cache » du dossier

def test_dossier_cache_block_reads_the_real_cache(reg):
    from arpent import dossier

    out = dossier._cached_listings(LAT, LNG, 1500, None, "for_sale", 100)
    got = {r["id"] for r in out["items"]}
    assert {"seaview", "bargain", "house-big", "plot-bargain"} <= got
    assert not got & {"far-away", "gone", "no-coords", "rent-small", "bargain-car"}
    assert out["n"] == len(out["items"])
    seen = [r["last_seen_at"] for r in out["items"]]
    assert seen == sorted(seen, reverse=True)
    prices = sorted(r["price"] for r in out["items"] if r["price"])
    assert out["median_price"] == round(prices[len(prices) // 2])


def test_dossier_cache_block_filters_type_kind_and_limit(reg):
    from arpent import dossier

    land = dossier._cached_listings(LAT, LNG, 1500, "land", "for_sale", 100)
    assert {r["id"] for r in land["items"]} == {"plot-bargain", "plot-agricole"}
    rents = dossier._cached_listings(LAT, LNG, 1500, None, "for_rent", 100)
    assert {r["id"] for r in rents["items"]} == {"rent-small", "rent-big"} | WORLD_RENTS
    every_kind = dossier._cached_listings(LAT, LNG, 1500, None, None, 3)
    assert every_kind["n"] == 3
    # Sales and rents mixed: no asking price is one market's.
    assert every_kind["asking_12m"] is None
    empty = dossier._cached_listings(10.0, 10.0, 500, None, "for_sale", 10)
    assert {k: empty[k] for k in ("n", "median_price", "items")} == \
        {"n": 0, "median_price": None, "items": []}
    assert (empty["asking_12m"]["n_active"], empty["asking_12m"]["n_removed"]) == (0, 0)
    assert empty["asking_12m"]["median_ppsqm"] is None


def test_a_removed_ad_leaves_the_dossier_items_but_stays_in_its_asking_prices(reg):
    """« gone », retirée hier : plus à vendre, mais toujours un prix demandé cette année."""
    from arpent import dossier

    block = dossier._cached_listings(LAT, LNG, 1500, "apartment", "for_sale", 100)
    assert "gone" not in {r["id"] for r in block["items"]}
    asking = block["asking_12m"]
    assert asking["n_removed"] == 1
    assert asking["n_active"] == len([r for r in block["items"] if r.get("price")])
    # Retirée hier, vue la première fois il y a vingt jours (pas de date de publication).
    assert asking["removed_median_days"] == 19.0


# ------------------------------------------------------------- location : la valeur de `kind`

def test_the_indexer_files_a_rental_under_for_rent():
    """Ce que le cache contient réellement pour une location : `for_rent`, la
    valeur que `search_cache`, l'explorateur et le champ de recherche utilisent."""
    from arpent import search_index
    from arpent.schemas import Listing

    ad = Listing(site="leboncoin", id="1", title="T2",
                 url="https://www.leboncoin.fr/ad/locations/1")
    assert search_index.typed_fields(ad, {})["kind"] == "for_rent"
    assert search_index.typed_fields(ad, {"kind": "for_rent"})["kind"] == "for_rent"


def test_a_seloger_ad_indexed_without_a_kind_is_filed_from_its_url(tmp_path):
    """`search` sans filtre `kind` et `get_listing` indexent une annonce SeLoger
    d'après son adresse seule : sans type, `search_cache` ne la trouve jamais."""
    from arpent import search_index, store
    from arpent.schemas import Listing, SearchResult

    db = tmp_path / "listings.db"
    paths = {"sale": "achat/appartement/annecy-74/1.htm",
             "rent": "location/appartement/annecy-74/2.htm",
             "silent": "201234569.htm"}
    ads = [Listing(site="seloger", id=ident, title="T2",
                   url=f"https://www.seloger.com/annonces/{path}")
           for ident, path in paths.items()]
    result = SearchResult(site="seloger", query={}, listings=ads)
    store.upsert_listings(search_index.rows(result), path=db)
    conn = sqlite3.connect(db)
    written = dict(conn.execute("SELECT id, kind FROM listings").fetchall())
    conn.close()
    assert written == {"sale": "for_sale", "rent": "for_rent", "silent": None}


def test_the_rental_yield_counts_the_rentals_the_indexer_wrote(reg):
    """yields.py et web/data.py::cell_rent lisaient `kind = 'rental'`, une valeur
    que l'indexeur n'a jamais écrite : le rendement ne voyait aucune location."""
    from arpent import yields

    assert yields.commune_yield(insee="54395")["rents"]["n"] >= 6


# ------------------------------------------------------------- rendement : de l'indexeur au dossier et à la carte

@pytest.fixture
def indexed_rentals(world):  # noqa: F811 — pytest fixture injection
    """Remplace les locations écrites à la main du monde de test par six
    annonces leboncoin passées par l'indexeur réel (`search_index.rows` puis
    `store.upsert_listings`) : `kind` vient de l'URL, les colonnes typées des
    attributs, et `insee_code` du code postal et de la ville (arpent/insee.py)."""
    from arpent import search_index, store
    from arpent.schemas import Listing, Location, Money, SearchResult

    db = world / "listings.db"
    conn = sqlite3.connect(db)
    conn.execute("DELETE FROM listings WHERE kind = 'for_rent'")
    conn.commit()
    conn.close()
    ads = [
        Listing(
            site="leboncoin", id=f"loc-{i}", title="Appartement T3 60 m²",
            url=f"https://www.leboncoin.fr/ad/locations/{3_000 + i}",
            price=Money(amount=700 + i * 10),
            location=Location(city="Nancy", zipcode="54000",
                              lat=LAT + 0.002 + i * 0.0002, lng=LNG + 0.002 + i * 0.0002),
            attributes={"Type de bien": "Appartement", "Surface": "60 m²",
                        "Nombre de pièces": "3"},
        )
        for i in range(6)
    ]
    result = SearchResult(site="leboncoin", query={}, listings=ads)
    store.upsert_listings(search_index.rows(result), path=db)
    conn = sqlite3.connect(db)
    written = conn.execute(
        "SELECT DISTINCT kind, property_type, insee_code FROM listings WHERE id LIKE 'loc-%'",
    ).fetchall()
    conn.close()
    assert written == [("for_rent", "apartment", "54395")]
    return world


@pytest.fixture
def legacy_rentals(indexed_rentals):
    """Les mêmes locations, indexées avant que l'indexeur ne déduise l'INSEE."""
    conn = sqlite3.connect(indexed_rentals / "listings.db")
    conn.execute("UPDATE listings SET insee_code = NULL WHERE id LIKE 'loc-%'")
    conn.commit()
    conn.close()
    return indexed_rentals


def test_the_commune_yield_finds_indexed_rentals_by_insee(indexed_rentals):
    from arpent import yields

    y = yields.commune_yield(insee="54395")
    assert y["rents"]["n"] == 6
    assert y["commune"] == "Nancy"
    assert 6.0 < y["gross_yield_pct"] < 8.0


def test_the_commune_yield_finds_rentals_indexed_without_insee(legacy_rentals):
    """Des locations d'avant le rattrapage, sans code INSEE : le repli sur la
    ville et le département les retrouve quand même."""
    from arpent import yields

    y = yields.commune_yield(insee="54395")
    assert y["rents"]["n"] == 6
    assert y["commune"] == "Nancy"
    assert 6.0 < y["gross_yield_pct"] < 8.0


def test_the_insee_fallback_stays_inside_the_department(legacy_rentals):
    """Une location de « Nancy » classée dans un autre département n'est pas
    une location de Nancy (54) : le repli exige le département du code."""
    from arpent import yields

    conn = sqlite3.connect(legacy_rentals / "listings.db")
    conn.execute("UPDATE listings SET department = '13' WHERE id LIKE 'loc-%'")
    conn.commit()
    conn.close()
    assert yields.commune_yield(insee="54395")["rents"]["n"] == 0


@pytest.mark.asyncio
async def test_the_dossier_yield_block_is_filled_by_indexed_rentals(indexed_rentals, monkeypatch):
    from arpent import dossier

    async def empty(*a, **kw):
        return {}

    async def none_found(*a, **kw):
        return []

    monkeypatch.setattr(dossier, "od_georisques", empty)
    monkeypatch.setattr(dossier, "geo_pois", none_found)
    monkeypatch.setattr(dossier, "dpe_search", none_found)
    monkeypatch.setattr(dossier, "ods_market_stats", empty)
    out = await dossier.build(lat=LAT, lng=LNG, insee="54395", property_type="apartment")
    assert out["sources"]["yield"] == {"ok": True}
    assert out["yield"]["rents"]["n"] == 6
    assert 6.0 < out["yield"]["gross_yield_pct"] < 8.0


def test_the_map_yield_mesh_and_cell_panel_see_indexed_rentals(indexed_rentals):
    from fastapi.testclient import TestClient

    from arpent.web import app as web_app

    from .test_web import BBOX

    with TestClient(web_app.create_app()) as client:
        fc = client.get(f"/api/cells?bbox={BBOX}&zoom=13&source=yield").json()
        feat = max(fc["features"], key=lambda f: f["properties"]["n_rent"])
        assert feat["properties"]["n_rent"] == 6
        assert 6.0 < feat["properties"]["yield_pct"] < 8.0
        rent = client.get(f"/api/cell/8/{feat['id']}").json()["rent"]
        assert rent["n"] == 6 and rent["yield_pct"] is not None


# ------------------------------------------------------------- code INSEE : de l'indexeur aux lecteurs

def _nancy_rent_bubble() -> int:
    from arpent.tools import map_communes

    from .test_map_communes import BOX

    found = map_communes.communes(BOX, "for_rent")["communes"]
    return next((c["ads"] for c in found if c["code_commune"] == "54395"), 0)


def test_an_indexed_ad_gets_its_commune_bubble(indexed_rentals):
    """map_communes compte les annonces par `insee_code` : celles que l'indexeur
    vient d'écrire y apparaissent, sans rien changer à map_communes."""
    assert _nancy_rent_bubble() == 6


def test_the_backfill_brings_back_the_bubbles_of_older_ads(legacy_rentals):
    from arpent import duck, insee

    assert _nancy_rent_bubble() == 0       # sans code, la bulle ignore les annonces
    duck.close()                           # le rattrapage écrit dans listings.db
    report = insee.backfill(legacy_rentals / "listings.db")
    assert report["filled"] >= 6
    assert _nancy_rent_bubble() == 6
    assert insee.backfill(legacy_rentals / "listings.db")["filled"] == 0


@pytest.mark.asyncio
async def test_environs_reads_the_commune_tables_of_an_indexed_ad(indexed_rentals, monkeypatch):
    from arpent import dossier, geo
    from arpent.cache import TTLCache
    from arpent.tools import environs

    sent = {}

    async def georisques(kind, **kw):
        sent[kind] = kw
        return {"data": []}

    async def no_pois(categories, lat, lng, **kw):
        return {}

    monkeypatch.setattr(environs, "_cache", TTLCache(ttl_seconds=60, persist=False))
    monkeypatch.setattr(dossier, "od_georisques", georisques)
    monkeypatch.setattr(geo, "pois_many", no_pois)
    row = environs.locate("loc-0")
    assert row["insee_code"] == "54395"
    out = await environs.build(row)
    assert out["location"]["insee_code"] == "54395"
    commune_tables = set(dossier.RISK_KINDS) - dossier.RISK_BY_POINT
    assert all(sent[k]["code_insee"] == "54395" for k in commune_tables)
    assert all(s["ok"] for s in out["sources"] if s["name"] in commune_tables)


def test_the_veille_ranks_an_indexed_ad_on_its_commune(indexed_rentals, monkeypatch):
    import asyncio

    from arpent import dossier
    from arpent.worker import watch

    card = watch.listing_cards(["loc-0"])["loc-0"]
    assert card["insee_code"] == "54395"
    assert 6.0 < watch.commune_yield(card["insee_code"], card["property_type"]) < 8.0
    asked = []

    async def risks(insee, lat, lng, radius_m):
        asked.append(insee)
        return {}

    monkeypatch.setattr(dossier, "risks", risks)
    asyncio.run(watch.risks_near(card))
    assert asked == ["54395"]


@pytest.mark.parametrize("sort", [None, *data.SORTS])
def test_ads_the_sort_cannot_tell_apart_come_by_id(reg, sort):
    """Alike in every column a sort reads, and written in the reverse order of their
    ids: without a last key, the file's own order says which of them the limit cuts."""
    there = {"lat": LAT + 1.0, "lng": LNG + 1.0, "year": 2000, "mileage_km": 1}
    _insert(reg / "listings.db", [_row(f"tie-{n}", **there) for n in (3, 1, 2, 0)])
    duck.close()
    box = (LNG + 0.9, LAT + 0.9, LNG + 1.1, LAT + 1.1)
    found = data.listings(box, sort=sort, scored=False, limit=3)["listings"]
    assert [x["id"] for x in found] == ["tie-0", "tie-1", "tie-2"]


def written_in_both_orders(path, rows: list[dict], read) -> tuple:
    """What `read` answers when the same ads were written one way, then the other."""
    answers = []
    for ordered in (rows, rows[::-1]):
        conn = sqlite3.connect(path)
        conn.execute("DELETE FROM listings WHERE id LIKE 'tie-%'")
        conn.commit()
        conn.close()
        _insert(path, ordered)
        duck.close()
        answers.append(read())
    return tuple(answers)


def test_the_cap_of_the_mesh_keeps_the_same_cells_however_the_ads_were_written(reg, monkeypatch):
    """Thirty cells of one ad each, two of them kept: the cell says which."""
    rows = [_row(f"tie-{n:02}", lat=LAT + 1.0 + n / 20, lng=LNG + 1.0) for n in range(30)]
    box = (LNG + 0.9, LAT + 0.9, LNG + 1.1, LAT + 2.6)

    def cells() -> list[str]:
        return [f["id"] for f in data.listing_cells(box, 8, kind="for_sale")["features"]]

    _insert(reg / "listings.db", rows)
    duck.close()
    known = sorted(cells())
    assert len(known) == 30
    monkeypatch.setattr(data, "CELL_LIMIT", 2)
    one, other = written_in_both_orders(reg / "listings.db", rows, cells)
    assert one == other
    assert one == known[:2]


def test_the_dossier_lists_the_same_ads_however_they_were_written(reg):
    """Seen in the same second, the list cut at two: their ids say which, and so
    what the median of the list is read from."""
    rows = [_row(f"tie-{n}", lat=LAT + 1.0, lng=LNG + 1.0, price=100_000.0 + n * 10_000)
            for n in range(6)]

    from arpent import dossier

    def held() -> tuple:
        out = dossier._cached_listings(LAT + 1.0, LNG + 1.0, 500, None, "for_sale", 2)
        return [item["id"] for item in out["items"]], out["median_price"]

    one, other = written_in_both_orders(reg / "listings.db", rows, held)
    assert one == other
    assert one == (["tie-0", "tie-1"], 110_000)
