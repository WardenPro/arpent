"""Offline tests for SearchFilters + post-fetch matching helpers."""
from __future__ import annotations

from typing import Optional

import pytest

from arpent.filters import (
    FEATURE_HINTS,
    NearFilter,
    SearchFilters,
    listing_bedrooms,
    listing_dpe,
    listing_fuel,
    listing_gearbox,
    listing_has_feature,
    listing_mileage,
    listing_rooms,
    listing_surface,
    listing_year,
    matches,
)
from arpent.schemas import Listing, Location, Money


def make(
    *,
    price: float | None = None,
    attrs: dict[str, str] | None = None,
    lat: float | None = None,
    lng: float | None = None,
    desc: str | None = None,
    seller_kind: str | None = None,
) -> Listing:
    from arpent.schemas import Seller

    return Listing(
        site="test",
        id="1",
        url="https://x/1",
        title="t",
        price=Money(amount=price) if price is not None else None,
        description=desc,
        attributes=attrs or {},
        location=Location(lat=lat, lng=lng) if lat is not None else None,
        seller=Seller(kind=seller_kind) if seller_kind else None,
    )


def test_extract_surface():
    l = make(attrs={"Surface habitable": "53 m²"})
    assert listing_surface(l) == 53.0


def test_extract_rooms():
    l = make(attrs={"Nombre de pièces": "4"})
    assert listing_rooms(l) == 4


def test_extract_bedrooms():
    l = make(attrs={"Nombre de chambres": "3"})
    assert listing_bedrooms(l) == 3


def test_extract_dpe():
    l = make(attrs={"Classe énergie": "B"})
    assert listing_dpe(l) == "B"


# ---------- French thousands separators ----------
# leboncoin renders numeric attributes as "120 000 km" (with a plain space,
# an NBSP or a narrow NBSP depending on the field). Reading that as 120
# silently poisons the car cohort and the mileage filters.

@pytest.mark.parametrize(
    "sep",
    [" ", "\u00a0", "\u202f"],
    ids=["space", "nbsp", "narrow-nbsp"],
)
def test_mileage_with_thousands_separator(sep):
    l = make(attrs={"Kilométrage": f"120{sep}000 km"})
    assert listing_mileage(l) == 120000


def test_mileage_without_separator():
    assert listing_mileage(make(attrs={"Kilométrage": "950 km"})) == 950
    assert listing_mileage(make(attrs={"Kilométrage": "120000 km"})) == 120000


def test_mileage_ordering_is_preserved():
    """A nearly-new car must not outrank a high-mileage one."""
    fresh = listing_mileage(make(attrs={"Kilométrage": "950 km"}))
    used = listing_mileage(make(attrs={"Kilométrage": "120 000 km"}))
    assert fresh < used


def test_surface_decimal_comma_and_large_plot():
    assert listing_surface(make(attrs={"Surface habitable": "103,8 m²"})) == 103.8
    assert listing_surface(make(attrs={"Surface terrain": "1 200 m²"})) == 1200


def test_rooms_not_glued_to_following_number():
    # "4 pièces 2 salles" must read 4, not 42 — the separator strip only
    # applies in front of a full 3-digit group.
    assert listing_rooms(make(attrs={"Nombre de pièces": "4 pièces 2 salles"})) == 4


def test_year_unaffected():
    assert listing_year(make(attrs={"Année modèle": "2015"})) == 2015


# ---------- vehicle attribute labels as leboncoin actually emits them ----------

def test_fuel_reads_leboncoin_energie_label():
    # LBC's key_label is "Énergie"; matching only "carburant"/"fuel" left
    # every cached car with fuel NULL.
    assert listing_fuel(make(attrs={"Énergie": "Diesel"})) == "diesel"
    assert listing_fuel(make(attrs={"Energie": "Électrique"})) == "électrique"
    assert listing_fuel(make(attrs={"Carburant": "Essence"})) == "essence"
    assert listing_fuel(make(attrs={})) is None


def test_gearbox_reads_leboncoin_label():
    assert listing_gearbox(make(attrs={"Boîte de vitesse": "Manuelle"})) == "manuelle"


def test_match_fuel_filter_on_real_label():
    l = make(price=8000, attrs={"Énergie": "Diesel"})
    assert matches(l, SearchFilters(fuel="diesel"))
    assert not matches(l, SearchFilters(fuel="essence"))


def test_match_mileage_max_uses_real_kilometers():
    l = make(price=8000, attrs={"Kilométrage": "120 000 km"})
    assert matches(l, SearchFilters(mileage_max=150000))
    assert not matches(l, SearchFilters(mileage_max=100000))
    assert matches(l, SearchFilters(mileage_min=100000))


def test_extract_dpe_missing():
    l = make(attrs={})
    assert listing_dpe(l) is None


def test_feature_garden_in_attrs():
    l = make(attrs={"Caractéristiques": "jardin, cuisine équipée"})
    assert listing_has_feature(l, "garden")


def test_feature_elevator_in_description():
    l = make(desc="Beau T3 avec ascenseur récent")
    assert listing_has_feature(l, "elevator")


def test_feature_balcony_missing():
    l = make(attrs={"Caractéristiques": "jardin"})
    assert not listing_has_feature(l, "balcony")


def test_match_price_range():
    l = make(price=300000)
    assert matches(l, SearchFilters(price_min=200000, price_max=400000))
    assert not matches(l, SearchFilters(price_min=400000))
    assert not matches(l, SearchFilters(price_max=200000))


def test_match_surface_range():
    l = make(price=300000, attrs={"Surface habitable": "60 m²"})
    assert matches(l, SearchFilters(surface_min=50, surface_max=80))
    assert not matches(l, SearchFilters(surface_min=70))


@pytest.mark.parametrize("field,value", [
    ("price", 300_000), ("surface", 60.5), ("rooms", 3), ("bedrooms", 2),
    ("mileage", 0), ("year", 2024),
])
def test_ranges_include_their_endpoints_and_require_a_value(field, value):
    ad = make(price=300_000, attrs={"Surface": "60,5 m²", "Pièces": "3", "Chambres": "2",
                                    "Kilométrage": "0 km", "Année": "2024"})
    lower, upper = f"{field}_min", f"{field}_max"
    assert matches(ad, SearchFilters(**{lower: value, upper: value}))
    assert not matches(ad, SearchFilters(**{lower: value + 1}))
    assert not matches(ad, SearchFilters(**{upper: value - 1}))
    assert not matches(make(), SearchFilters(**{lower: 0}))
    assert not matches(make(), SearchFilters(**{upper: value}))


# ---------- bounds that are not finite numbers ----------
# pydantic reads "inf", "nan" and "1e400" as floats. Such a bound is no bound at all, not an
# OverflowError in a URL builder or a filter that nothing passes.

FLOAT_BOUNDS = [name for name, field in SearchFilters.model_fields.items()
                if field.annotation == Optional[float]]
NOT_FINITE = [float("inf"), float("-inf"), float("nan"), "inf", "-inf", "nan", "Infinity", "1e400"]


def test_the_float_bounds_are_the_price_and_surface_ranges():
    assert FLOAT_BOUNDS == ["price_min", "price_max", "surface_min", "surface_max"]


@pytest.mark.parametrize("field", FLOAT_BOUNDS)
@pytest.mark.parametrize("value", NOT_FINITE)
def test_a_bound_that_is_not_a_finite_number_is_no_bound(field, value):
    f = SearchFilters(**{field: value})
    assert f == SearchFilters() and getattr(f, field) is None
    assert matches(make(), f)


@pytest.mark.parametrize("value,kept", [(0, 0.0), (-1, -1.0), ("250000", 250000.0),
                                        (1e308, 1e308)])
def test_a_finite_bound_is_kept(value, kept):
    for field in FLOAT_BOUNDS:
        assert getattr(SearchFilters(**{field: value}), field) == kept


def test_url_builders_leave_out_a_bound_that_is_not_a_finite_number():
    from arpent.adapters import leboncoin, seloger

    place = {"city": "Metz", "zipcode": "57000", "price_max": 300000}
    odd = SearchFilters(**place, price_min="nan", surface_min=float("-inf"), surface_max="inf")
    plain = SearchFilters(**place)
    assert leboncoin._build_url(None, odd, 1) == leboncoin._build_url(None, plain, 1)
    assert leboncoin._build_api_body(None, odd, 0) == leboncoin._build_api_body(None, plain, 0)
    assert seloger._build_url(None, odd, 1) == seloger._build_url(None, plain, 1)


def test_match_dpe_set():
    l = make(attrs={"Classe énergie": "B"})
    assert matches(l, SearchFilters(dpe=["A", "B"]))
    assert not matches(l, SearchFilters(dpe=["A"]))


def test_match_features_all_required():
    l = make(attrs={"Caractéristiques": "balcon, ascenseur"})
    assert matches(l, SearchFilters(features=["balcony", "elevator"]))
    assert not matches(l, SearchFilters(features=["balcony", "garden"]))


def test_match_near_within_radius():
    # Metz: 49.1193, 6.1757 ; Reims ~190km, Nancy ~50km
    near_metz = NearFilter(lat=49.1193, lng=6.1757, radius_m=80000)
    nancy = make(lat=48.6921, lng=6.1844)
    reims = make(lat=49.2583, lng=4.0317)
    assert matches(nancy, SearchFilters(near=near_metz))
    assert not matches(reims, SearchFilters(near=near_metz))


def test_match_near_keeps_a_listing_right_on_the_circle(monkeypatch):
    """The radius is inclusive: an ad at exactly `radius_m` is inside."""
    import arpent.filters as filters_module

    monkeypatch.setattr(filters_module, "haversine_m", lambda *_: 1000.0)
    on_the_circle = make(lat=48.69, lng=6.18)
    assert matches(on_the_circle, SearchFilters(near=NearFilter(lat=48.7, lng=6.2, radius_m=1000)))
    assert not matches(on_the_circle, SearchFilters(near=NearFilter(lat=48.7, lng=6.2, radius_m=999)))


@pytest.mark.parametrize("radius_m,a,b", [(30001, 15001, 15000), (1, 1, 1)])
def test_leboncoin_splits_the_radius_over_both_fields_of_its_token(radius_m, a, b):
    """leboncoin's circle is the SUM of the token's last two numbers, and a 0 in
    either turns the radius off: each field gets half, never less than 1 m."""
    from urllib.parse import parse_qs, urlparse

    from arpent.adapters import leboncoin

    near = NearFilter(lat=49.1193, lng=6.1757, radius_m=radius_m, label="Metz")
    url = leboncoin._build_url(None, SearchFilters(near=near), 1)
    assert parse_qs(urlparse(url).query)["locations"] == [f"Metz__49.1193_6.1757_{a}_{b}"]


def test_match_brand_rejects_another_make_and_an_ad_without_one():
    toyota = SearchFilters(brand="Toyota")
    assert matches(make(attrs={"Marque": "TOYOTA"}), toyota)
    assert not matches(make(attrs={"Marque": "Renault"}), toyota)
    assert not matches(make(), toyota)


def test_match_near_skipped_when_no_coords():
    l = make(price=1000)
    # No location on listing -> the `near` filter is silently ignored.
    # (Acceptable trade-off: many LBC ads have zipcode only.)
    assert matches(l, SearchFilters(near=NearFilter(lat=0, lng=0, radius_m=1)))


def test_match_seller_kind():
    pro = make(seller_kind="pro")
    private = make(seller_kind="private")
    assert matches(pro, SearchFilters(seller_kind="pro"))
    assert not matches(pro, SearchFilters(seller_kind="private"))
    assert matches(private, SearchFilters(seller_kind="private"))


def test_feature_hints_cover_all_documented_features():
    documented = {"garden", "balcony", "terrace", "elevator", "parking", "pool", "cellar"}
    assert documented == set(FEATURE_HINTS.keys())


# --- immeuble: recognised from the title, since leboncoin has no such type ---
# Every string below is a real for-sale title from the cache. The pairs matter
# more than the count: three of them carry both "immeuble" and another kind of
# property, and only word order tells which one is being sold.
@pytest.mark.parametrize("title, expected", [
    ("Immeuble de rapport rue de solférino NIORT", "immeuble"),
    ("Immeuble 45 pièces 1698 m²", "immeuble"),
    ("Vente | Immeuble | 9p | 162 m² | Cran Gevrier", "immeuble"),
    # "appartements" comes after: still a building, sold whole.
    ("Annecy – Immeuble de rapport rénové – 3 appartements – Garages, caves", "immeuble"),
    ("Immeuble de Rapport loué avec Local Professionnel + Maison Mayet", "immeuble"),
    # …and the other way round: the house is the object, the building is where
    # it sits. Presence of the word is not enough, position decides.
    ("Maison 163 m² + commerce 70 m² dans immeuble de ville", "house"),
    # "de rapports" would match a naive /de rapport/, but studios lead.
    ("4 studios étudiants avec 11% de rapports annuel", "apartment"),
    # Word order is not enough here: "T1 Bis" is not a word this knows, so
    # nothing precedes "immeuble" to outrank it. "dans" is what gives it away.
    ("T1 Bis rénové dans immeuble sécurisé rénové", "apartment"),
    ("Appartement 3 pièces 68 m²", "apartment"),
])
def test_immeuble_is_read_from_the_title_by_word_order(title, expected):
    from arpent.filters import listing_property_type
    from arpent.schemas import Listing

    kind = {"house": "Maison", "apartment": "Appartement"}.get(expected)
    l = Listing(site="test", id="1", url="https://x/1", title=title,
                # The site files buildings under "Autre"; the two control rows
                # carry the attribute their real ads carry.
                attributes={"Type de bien": kind or "Autre"})
    assert listing_property_type(l) == expected
