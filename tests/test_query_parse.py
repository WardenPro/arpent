"""Search-box text → filters + chips (tools/query_parse.py)."""
from __future__ import annotations

import pytest
from hypothesis import given, settings, strategies as st

from arpent.tools.cache_search import CacheQuery
from arpent.tools.query_parse import parse
from tests.hypothesis_profiles import examples

COMMUNES = {"la ciotat": "La Ciotat", "paris": "Paris", "boulogne billancourt":
            "Boulogne-Billancourt", "nancy": "Nancy", "la": None}


def lookup(phrase):
    return COMMUNES.get(phrase)


def test_the_la_ciotat_capture():
    out = parse("Trouve moi des appartements vus mer à la Ciotat", lookup)
    assert out["filters"] == {"property_type": "apartment", "city": "La Ciotat", "q": "vue mer"}
    assert [c["label"] for c in out["chips"]] == ["Appartement", "La Ciotat", "Vue mer"]


def test_price_surface_rooms_and_rent():
    f = parse("location T3 plus de 60 m2 moins de 1 200 € Nancy", lookup)["filters"]
    assert f == {"kind": "for_rent", "property_type": "apartment", "rooms_min": 3,
                 "surface_min": 60.0, "price_max": 1200.0, "city": "Nancy"}


@pytest.mark.parametrize("text,price", [
    ("maison moins de 300k", 300_000), ("maison budget 1,2 M", 1_200_000),
    ("maison max 250 000 euros", 250_000), ("maison sous 180000€", 180_000),
])
def test_price_units(text, price):
    assert parse(text, lookup)["filters"]["price_max"] == price


def test_a_surface_is_never_read_as_a_price():
    f = parse("appartement moins de 50 m2", lookup)["filters"]
    assert f == {"property_type": "apartment", "surface_max": 50.0}


def test_codes_and_dpe():
    f = parse("maison 54000 dpe c", lookup)["filters"]
    assert f == {"property_type": "house", "zipcode": "54000", "dpe_max": "C"}
    assert parse("terrain departement 74", lookup)["filters"]["department"] == "74"


def test_hyphenated_city_and_paris():
    assert parse("studio Boulogne-Billancourt", lookup)["filters"]["city"] == "Boulogne-Billancourt"
    assert parse("appartement à Paris", lookup)["filters"]["city"] == "Paris"


def test_unknown_words_become_keywords_not_noise():
    f = parse("maison lumineuse avec piscine", lookup)["filters"]
    assert f["q"] == "piscine, lumineuse"


def test_a_stop_word_alone_is_not_a_town():
    # Even a match in the index cannot turn an isolated article into a town.
    assert "city" not in parse("appartement à la plage", {"la": "La"}.get)["filters"]


def test_empty_text():
    assert parse("", lookup) == {"filters": {}, "chips": []}


@given(st.text(max_size=400))
@settings(max_examples=examples(300), deadline=None)
def test_any_text_parses_into_a_valid_query(text):
    """Property: whatever is typed, the result is a CacheQuery the API accepts,
    and every filter has a chip to remove it with."""
    out = parse(text, lookup)
    CacheQuery(**out["filters"])
    chip_fields = {c["field"] for c in out["chips"]}
    assert set(out["filters"]) - {"kind"} <= chip_fields


# ====================================================================
# Régression : des phrases réellement tapées, filtre par filtre.
# ====================================================================

TOWNS = {
    "rennes": "Rennes", "saint etienne": "Saint-Étienne", "besancon": "Besançon",
    "la ciotat": "La Ciotat", "paris": "Paris", "nancy": "Nancy",
    "aix en provence": "Aix-en-Provence", "boulogne billancourt": "Boulogne-Billancourt",
}


def towns(phrase):
    return TOWNS.get(phrase)


def filters(text):
    return parse(text, towns)["filters"]


def labels(text):
    return [c["label"].replace("\u202f", " ") for c in parse(text, towns)["chips"]]


def test_a_house_with_three_bedrooms_and_a_garden_in_rennes():
    # Verrouille le comportement actuel : « chambres » n'est pas un nombre de
    # pièces, il reste un mot-clé ; « jardin » est une caractéristique connue.
    assert filters("maison 3 chambres avec jardin à Rennes") == {
        "property_type": "house", "city": "Rennes", "q": "jardin, chambres",
    }
    assert labels("maison 3 chambres avec jardin à Rennes") == [
        "Maison", "Rennes", "Jardin", "Chambres"]


@pytest.mark.parametrize("text,price", [
    ("moins de 300 000 €", 300_000), ("moins de 300 000 euros", 300_000),
    ("moins de 300.000 eur", 300_000), ("max 250k", 250_000), ("maximum 250 k€", 250_000),
    ("budget 1,2 M", 1_200_000), ("budget 1.5 m", 1_500_000), ("sous 180000€", 180_000),
    ("jusqu'à 400 000 €", 400_000), ("Moins De 90K", 90_000), ("max 700", 700),
])
def test_price_ceilings(text, price):
    assert filters(f"appartement {text}") == {"property_type": "apartment", "price_max": price}


@pytest.mark.parametrize("text,price", [
    ("plus de 200 000 €", 200_000), ("à partir de 150k", 150_000), ("min 90 000", 90_000),
    ("minimum 1 M", 1_000_000),
])
def test_price_floors(text, price):
    assert filters(f"maison {text}") == {"property_type": "house", "price_min": price}


def test_a_price_range_sets_both_bounds():
    f = filters("maison min 200k max 400k")
    assert f == {"property_type": "house", "price_min": 200_000, "price_max": 400_000}
    assert labels("maison min 200k max 400k") == ["≤ 400 000 €", "≥ 200 000 €", "Maison"]


def test_a_price_followed_by_a_room_count_keeps_both_when_the_unit_is_written():
    assert filters("maison moins de 300 000 € 3 pièces") == {
        "property_type": "house", "price_max": 300_000, "rooms_min": 3}
    assert filters("maison moins de 300k 3 pièces") == {
        "property_type": "house", "price_max": 300_000, "rooms_min": 3}
    assert filters("appartement 3 pièces moins de 200 000") == {
        "property_type": "apartment", "price_max": 200_000, "rooms_min": 3}


@pytest.mark.parametrize("text,field,value", [
    ("plus de 100 m²", "surface_min", 100.0), ("au moins 120 m2", "surface_min", 120.0),
    ("minimum 70 m2", "surface_min", 70.0), ("moins de 50 m2", "surface_max", 50.0),
    ("max 80 m²", "surface_max", 80.0), ("1000 m2", "surface_min", 1000.0),
    ("60 metres carres", "surface_min", 60.0), ("45 m²", "surface_min", 45.0),
])
def test_surfaces(text, field, value):
    assert filters(f"terrain {text}") == {"property_type": "land", field: value}


def test_a_surface_and_a_price_in_the_same_sentence():
    f = filters("maison plus de 100 m² moins de 400 000 €")
    assert f == {"property_type": "house", "surface_min": 100.0, "price_max": 400_000}


@pytest.mark.parametrize("text,city", [
    ("maison à Saint-Étienne", "Saint-Étienne"), ("Maison SAINT-ETIENNE", "Saint-Étienne"),
    ("maison saint etienne", "Saint-Étienne"), ("T2 Besançon", "Besançon"),
    ("t2 besancon", "Besançon"), ("appartement Aix-en-Provence", "Aix-en-Provence"),
    ("studio à la Ciotat", "La Ciotat"),
])
def test_accented_and_hyphenated_communes_keep_their_own_spelling(text, city):
    assert filters(text)["city"] == city


def test_the_longest_commune_name_wins():
    # « boulogne billancourt » avant un hypothétique « boulogne » seul.
    def lookup(p):
        return {"boulogne": "Boulogne-sur-Mer",
                "boulogne billancourt": "Boulogne-Billancourt"}.get(p)
    assert parse("appartement boulogne billancourt", lookup)["filters"]["city"] == \
        "Boulogne-Billancourt"


def test_without_a_known_commune_the_words_become_keywords():
    assert filters("maison à Tombouctou") == {"property_type": "house", "q": "tombouctou"}


def test_a_zipcode_next_to_a_commune_keeps_both():
    assert filters("Maison Rennes 35000 moins de 250 000 euros") == {
        "property_type": "house", "city": "Rennes", "zipcode": "35000", "price_max": 250_000}


def test_only_the_first_zipcode_is_read():
    assert filters("appartement 75015 75016") == {"property_type": "apartment", "zipcode": "75015"}


@pytest.mark.parametrize("text", [
    "location T2 Rennes", "T2 à louer Rennes", "T2 Rennes loyer max 700", "locations T2 Rennes",
])
def test_rent_words_switch_to_rentals(text):
    f = filters(text)
    assert f["kind"] == "for_rent"
    assert f["property_type"] == "apartment" and f["city"] == "Rennes"
    # Le mode n'a pas de puce : il se change par le bouton Vente | Location.
    assert "kind" not in {c["field"] for c in parse(text, towns)["chips"]}


def test_a_rent_ceiling_is_read_as_a_monthly_price():
    assert filters("T2 à louer Besançon loyer max 700")["price_max"] == 700


@pytest.mark.parametrize("text", ["appartement à vendre", "achat appartement", "vente appartement"])
def test_sale_words_leave_the_default_mode_and_add_no_keyword(text):
    assert filters(text) == {"property_type": "apartment"}


@pytest.mark.parametrize("word,ptype", [
    ("appart", "apartment"), ("duplex", "apartment"), ("loft", "apartment"),
    ("villa", "house"), ("pavillon", "house"), ("parcelle", "land"), ("box", "parking"),
    ("garage", "parking"),
])
def test_property_synonyms(word, ptype):
    assert filters(f"{word} Nancy") == {"property_type": ptype, "city": "Nancy"}


@pytest.mark.parametrize("word,rooms", [("t1", 1), ("T3", 3), ("F4", 4), ("t5", 5)])
def test_t_and_f_codes_mean_a_flat_and_its_rooms(word, rooms):
    assert filters(word) == {"property_type": "apartment", "rooms_min": rooms}
    assert labels(word) == ["Appartement", f"{rooms} pièces et +"]


def test_an_explicit_room_count_wins_over_the_t_code():
    assert filters("T3 4 pièces") == {"property_type": "apartment", "rooms_min": 4}


def test_the_first_property_word_wins_and_the_others_are_not_keywords():
    assert filters("maison ou appartement") == {"property_type": "house"}


@pytest.mark.parametrize("text,feature", [
    ("vue sur la mer", "vue mer"), ("vue sur mer", "vue mer"), ("vue montagne", "vue montagne"),
    ("pieds dans l'eau", "bord de mer"), ("front de mer", "bord de mer"),
    ("à rénover", "travaux"), ("neuf", "neuf"), ("avec garage", "garage"),
    ("terrasse", "terrasse"), ("ascenseur", "ascenseur"),
])
def test_features_are_normalised_keywords(text, feature):
    assert filters(f"appartement {text}") == {"property_type": "apartment", "q": feature}


def test_avec_garage_is_a_feature_not_a_parking():
    assert filters("maison avec garage") == {"property_type": "house", "q": "garage"}


def test_dpe_and_department_codes():
    assert filters("maison dpe max b") == {"property_type": "house", "dpe_max": "B"}
    assert filters("maison dpe a") == {"property_type": "house", "dpe_max": "A"}
    assert filters("maison dept 2a") == {"property_type": "house", "department": "2A"}
    assert filters("maison dpt 974") == {"property_type": "house", "department": "974"}
    assert labels("maison dept 2a dpe c") == ["Dépt. 2A", "DPE C ou mieux", "Maison"]


def test_noise_words_digits_and_short_words_are_dropped():
    assert filters("je cherche une maison pas cher svp 12") == {"property_type": "house", "q": "svp"}
    assert filters("maison de ok") == {"property_type": "house"}


def test_every_chip_names_the_filter_it_removes():
    out = parse("location T3 Rennes moins de 900 € avec balcon dpe c dept 35", towns)
    fields = [c["field"] for c in out["chips"]]
    assert set(out["filters"]) - {"kind"} == set(fields)
    keyword_chips = [c for c in out["chips"] if c["field"] == "q"]
    assert keyword_chips == [{"field": "q", "value": "balcon", "label": "Balcon"}]


def test_only_the_first_300_characters_are_read():
    assert "property_type" not in filters("a " * 160 + "maison")


def test_a_paris_arrondissement_maps_to_paris_with_its_zipcode():
    assert filters("appartement Paris 75015") == {
        "property_type": "apartment", "city": "Paris", "zipcode": "75015"}


# -------------------------------------------------- dvf_commune_lookup

def test_lookup_strips_the_arrondissement_suffix(monkeypatch):
    from arpent import duck
    from arpent.tools.query_parse import dvf_commune_lookup

    answers = {
        "paris": "Paris 15e Arrondissement", "marseille": "Marseille 1er Arrondissement",
        "lyon": "Lyon 3eme arrondissement", "nancy": "Nancy",
        "saint etienne": "Saint-Étienne",
    }
    seen = []

    def fake(sql, params):
        seen.append(params)
        return [{"commune": answers[key], "name": key} for key in params[0] if key in answers]

    monkeypatch.setattr(duck, "query", fake)
    assert dvf_commune_lookup("paris") == "Paris"
    assert dvf_commune_lookup("marseille") == "Marseille"
    assert dvf_commune_lookup("lyon") == "Lyon"
    assert dvf_commune_lookup("nancy") == "Nancy"
    assert dvf_commune_lookup("saint etienne") == "Saint-Étienne"
    assert dvf_commune_lookup("tombouctou") is None
    seen.clear()
    result = parse("Maison au calme avec jardin à Saint-Étienne")
    assert result["filters"]["city"] == "Saint-Étienne"
    assert len(seen) == 1 and "saint etienne" in seen[0][0]
    assert all(len(phrase.split()) <= 4 for phrase in seen[0][0])


# -------------------------------------------------- bugs corrigés : nombres, mots vides, voitures

@pytest.mark.parametrize("text", [
    "maison plus de 3 pièces", "maison au moins 3 pièces", "maison minimum 3 pièces",
    "maison à partir de 3 pièces", "maison 3 pièces", "maison 3p",
])
def test_a_bounded_room_count_is_a_room_count_not_a_price(text):
    # « plus de 3 pièces » était lu comme un prix minimum de 3 € ; « au moins »
    # laissait « moins » en mot-clé.
    assert filters(text) == {"property_type": "house", "rooms_min": 3}


@pytest.mark.parametrize("text,price", [
    ("appartement moins de 200 000 3 pièces", 200_000),
    ("appartement moins de 200.000 3 pièces", 200_000),
    ("appartement max 1 500 000 3 pièces", 1_500_000),
    ("appartement moins de 900 3 pièces", 900),
])
def test_a_bare_price_followed_by_a_room_count_keeps_both(text, price):
    # _NUM avalait les espaces et le nombre suivant : 2 000 003 €.
    assert filters(text) == {"property_type": "apartment", "price_max": price, "rooms_min": 3}


def test_a_price_and_a_postcode_stay_apart():
    assert filters("maison moins de 300 000 54000") == {
        "property_type": "house", "price_max": 300_000, "zipcode": "54000"}


def test_a_price_floor_followed_by_a_room_count_keeps_both():
    assert filters("maison plus de 200 000 4 pièces") == {
        "property_type": "house", "price_min": 200_000, "rooms_min": 4}


def test_moins_de_n_pieces_is_not_a_price_either():
    # Pas de borne max de pièces dans CacheQuery : on garde le nombre, sans
    # inventer un prix plafond de 3 €.
    f = filters("appartement moins de 3 pièces")
    assert "price_max" not in f and "q" not in f


@pytest.mark.parametrize("text,price", [
    ("maison 250k Rennes", 250_000), ("maison 250 k€ Rennes", 250_000),
    ("maison 250 keur Rennes", 250_000), ("maison 250 000 € Rennes", 250_000),
    ("maison 250000 euros Rennes", 250_000), ("maison 1,2 M€ Rennes", 1_200_000),
    ("maison 1,5 millions Rennes", 1_500_000),
])
def test_a_bare_budget_is_a_price_ceiling(text, price):
    # « 250k » devenait un mot-clé, qui ne trouvait aucune annonce.
    assert filters(text) == {"property_type": "house", "city": "Rennes", "price_max": price}


@pytest.mark.parametrize("text", [
    "maison 35000 Rennes",      # un code postal, pas un budget
    "maison 3 m Rennes",        # des mètres, pas des millions
    "maison 1990 Rennes",       # une année
])
def test_a_number_without_a_money_unit_is_not_a_budget(text):
    assert "price_max" not in filters(text)


def test_a_bare_budget_does_not_override_an_explicit_bound():
    assert filters("maison min 200k 300k")["price_min"] == 200_000
    assert "price_max" not in filters("maison min 200k 300k")


@pytest.mark.parametrize("text,price", [
    ("appartement budget 1,5 millions", 1_500_000),
    ("appartement budget 2 millions", 2_000_000),
    ("appartement moins de 1,5 million", 1_500_000),
    ("appartement budget 1,5 millions d'euros", 1_500_000),
    ("appartement max 1,2 M€", 1_200_000),
])
def test_millions_leave_no_keyword_behind(text, price):
    # « m » passait avant « millions » : il restait le mot-clé « illions ».
    assert filters(text) == {"property_type": "apartment", "price_max": price}


@pytest.mark.parametrize("text", ["appartement programme neuf", "appartement neuf"])
def test_programme_neuf_is_one_feature(text):
    assert filters(text) == {"property_type": "apartment", "q": "neuf"}


@pytest.mark.usefixtures("cars_on")
@pytest.mark.parametrize("text", [
    "voiture diesel moins de 10000 €", "voitures diesel", "une auto pas chère",
    "véhicule utilitaire", "Peugeot 208 moins de 10000 €", "vw golf",
])
def test_a_car_query_switches_to_the_car_mode(text):
    f = filters(text)
    assert f["kind"] == "car"
    assert "property_type" not in f
    assert not {"voiture", "voitures", "auto", "vehicule"} & set((f.get("q") or "").split(", "))


@pytest.mark.usefixtures("cars_on")
def test_a_car_brand_stays_a_keyword():
    f = filters("peugeot 208 moins de 10000 €")
    assert f == {"kind": "car", "price_max": 10_000, "q": "peugeot"}


def test_a_word_that_merely_contains_auto_is_not_a_car():
    assert "kind" not in filters("maison chauffage automatique")


def test_a_long_sentence_still_yields_a_valid_query():
    # Plus de 200 caractères de mots inconnus : q n'était pas plafonné, 422.
    words = " ".join(f"mot{i:03d}" for i in range(45))   # 269 caractères
    out = parse(words, towns)
    CacheQuery(**out["filters"])
    q = out["filters"]["q"]
    assert len(q) <= 200 and q.startswith("mot000, mot001")
    # Des termes entiers seulement, et une puce par terme gardé.
    assert all(t.startswith("mot") and len(t) == 6 for t in q.split(", "))
    assert len([c for c in out["chips"] if c["field"] == "q"]) == len(q.split(", "))


def test_a_long_sentence_keeps_its_features_first():
    text = "appartement vue mer " + " ".join(f"mot{i:03d}" for i in range(45))
    assert filters(text)["q"].startswith("vue mer, mot000")


# ====================================================================
# Proximité : une gare, une école, à une distance dite ou « proche ».
# ====================================================================

TOWNS["annecy"] = "Annecy"


@pytest.mark.parametrize("text,expected", [
    # Minutes à pied : 80 m par minute.
    ("à moins de 10 min à pied d'une gare", {"station_max_m": 800}),
    ("à 10 minutes de la gare à pied", {"station_max_m": 800}),
    ("gare à 10 min", {"station_max_m": 800}),
    ("à 15 minutes en vélo de la gare", {"station_max_m": 3750}),
    ("à 5 min en voiture de la gare", {"station_max_m": 2500}),
    # Mètres, kilomètres.
    ("à 500 m d'une école", {"school_max_m": 500}),
    ("à 500 mètres de l'école", {"school_max_m": 500}),
    ("à 1,5 km du lycée", {"school_max_m": 1500, "school_level": "lycee"}),
    ("moins de 2 km de la gare SNCF", {"station_max_m": 2000}),
    # « Proche », « près » : 1 km ; « à deux pas » : 500 m.
    ("proche gare", {"station_max_m": 1000}),
    ("près de la gare", {"station_max_m": 1000}),
    ("à proximité d'un collège", {"school_max_m": 1000, "school_level": "college"}),
    ("près d'un lycée", {"school_max_m": 1000, "school_level": "lycee"}),
    ("près d'une école maternelle", {"school_max_m": 1000, "school_level": "maternelle"}),
    ("proche école primaire", {"school_max_m": 1000, "school_level": "elementaire"}),
    ("pas loin d'une école élémentaire", {"school_max_m": 1000, "school_level": "elementaire"}),
    ("près du groupe scolaire", {"school_max_m": 1000}),
    ("à deux pas de l'école", {"school_max_m": 500}),
    # Deux lieux, une distance.
    ("proche des écoles et de la gare", {"school_max_m": 1000, "station_max_m": 1000}),
    ("près de la gare, d'un collège",
     {"station_max_m": 1000, "school_max_m": 1000, "school_level": "college"}),
    # Bornes de la recherche.
    ("à 100 km de la gare", {"station_max_m": 25000}),
    ("à 10 m de la gare", {"station_max_m": 50}),
])
def test_distances_to_a_station_or_a_school(text, expected):
    assert filters(text) == expected


def test_a_house_near_the_station_keeps_its_town():
    assert filters("maison près de la gare à Annecy") == {
        "property_type": "house", "city": "Annecy", "station_max_m": 1000}
    assert labels("maison près de la gare à Annecy") == ["Maison", "Annecy", "Gare ≤ 1 km"]


def test_a_distance_is_never_a_price():
    """« moins de 500 m » was a 500 M€ ceiling, « 10 min » a 10 € price."""
    f = filters("T3 à moins de 500 m de la gare moins de 300k Nancy")
    assert f == {"property_type": "apartment", "rooms_min": 3, "station_max_m": 500,
                 "price_max": 300_000, "city": "Nancy"}
    assert "price_max" not in filters("maison à 10 min à pied d'une école")


def test_the_chips_say_the_place_and_the_distance():
    assert labels("à 10 min à pied d'un collège") == ["Collège ≤ 800 m"]
    assert labels("à 15 minutes en vélo de la gare") == ["Gare ≤ 3,8 km"]
    assert labels("près d'une école maternelle") == ["École maternelle ≤ 1 km"]
    assert labels("près d'une école") == ["École ≤ 1 km"]


@pytest.mark.parametrize("text,expected", [
    # A garage is a parking space, never a station.
    ("maison avec garage à Nancy", {"property_type": "house", "city": "Nancy", "q": "garage"}),
    ("garage proche gare", {"property_type": "parking", "station_max_m": 1000}),
    ("garages", {"property_type": "parking"}),
    # A street named after the school, with no distance and no « près »: a keyword.
    ("appartement rue de l'École Nancy",
     {"property_type": "apartment", "city": "Nancy", "q": "rue, ecole"}),
    ("place de la gare", {"q": "place, gare"}),
    # A surface stays a surface next to a station.
    ("moins de 50 m2 proche gare", {"surface_max": 50.0, "station_max_m": 1000}),
    # « Station » alone is a ski or seaside resort, not a train station.
    ("appartement station de ski", {"property_type": "apartment", "q": "station, ski"}),
    # The first distance to the same kind of place wins.
    ("près de la gare à 300 m de la gare", {"station_max_m": 300}),
])
def test_proximity_false_positives(text, expected):
    assert filters(text) == expected


def test_proximity_filters_are_accepted_by_the_api():
    CacheQuery(**filters("à 1,5 km du lycée près de la gare"))
