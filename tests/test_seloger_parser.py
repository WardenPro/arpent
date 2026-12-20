"""SeLoger parsers (adapters/seloger.py), offline: no network, no browser.

Everything here reads pages and payloads SeLoger controls, so each parser has
example tests on synthetic fixtures (tests/seloger_fixtures.py) and Hypothesis
properties: on any input it returns a value of its declared type and never
raises; prices are never negative, NaN or infinite; the URLs it builds stay
https on www.seloger.com. The async functions that drive a browser or the
network are out of scope.
"""
from __future__ import annotations

import json
import logging
import math
import re
from html import escape
from urllib.parse import parse_qs, urlsplit

import pytest
from hypothesis import assume, example, given, settings, strategies as st

from arpent.adapters import seloger as sl
from arpent.adapters.seloger import (
    BASE,
    SelogerAdapter,
    _build_classified_search_url,
    _build_url,
    _clean_number_str,
    _extract_from_rendered_html,
    _extract_next_data,
    _find_detail_card,
    _find_total,
    _get_by_path,
    _json_size,
    _parse_attributes,
    _parse_category,
    _parse_detail_html,
    _parse_images,
    _parse_location,
    _parse_price,
    _parse_seller,
    _parse_serp_html,
    _parse_ufrn_detail,
    _parse_url,
    _serp_card_to_listing,
    _slugify,
    _walk,
    _walk_for_card_list,
    listing_from_card,
    parse_search_payload,
)
from arpent.filters import SearchFilters
from arpent.schemas import Listing
from tests.hypothesis_profiles import examples
from tests.seloger_fixtures import (
    CARD_ALT_NAMES,
    CARD_FULL,
    CARD_MINIMAL,
    NBSP,
    NEXT_DATA_DETAIL,
    NEXT_DATA_SEARCH,
    NNBSP,
    PAGE_PADDING,
    SERP_CARD_FULL,
    SERP_CARD_NO_LINK,
    SERP_CARD_TITLE_ONLY,
    SERP_HTML,
    UFRN_BLOB,
    UFRN_DETAILS_AS_LIST,
    next_data_html,
    padded,
    serp_html,
    ufrn_detail_html,
)
from tests.strategies import (
    a_wrong_type_somewhere,
    changed_anywhere,
    french_integers,
    json_values,
    node_paths,
    removed,
    replaced,
)

DETAIL_URL = "https://www.seloger.com/annonces/achat/appartement/annecy-74/501234567.htm"
SELOGER_KEYS = [
    "props", "pageProps", "cards", "list", "initialData", "searchResults", "listings",
    "classifieds", "ads", "pagination", "counts", "total", "totalCount", "nbResults",
    "count", "nbAnnonces", "id", "hashID", "estateId", "pricing", "price",
    "classifiedURL", "classified", "ad", "listing", "annonce",
]
SLUG = re.compile(r"(?:[a-z0-9]+(?:-[a-z0-9]+)*)?")


def deeply_nested(depth: int) -> list:
    node: list = []
    for _ in range(depth):
        node = [node]
    return node


def assert_valid_price(listing: Listing | None) -> None:
    if listing is not None and listing.price is not None:
        amount = listing.price.amount
        assert amount is not None and math.isfinite(amount) and amount >= 0, amount
        assert listing.price.currency == "EUR"


# ====================================================================== numbers

def test_clean_number_str_strips_french_spaces_and_reads_the_comma_as_a_point():
    assert _clean_number_str(f"1{NNBSP}130{NNBSP}000") == "1130000"
    assert _clean_number_str(f"2 148{NBSP}") == "2148"
    assert _clean_number_str("103,8") == "103.8"


@pytest.mark.parametrize("blank", ["", " ", f"{NBSP}{NNBSP}\t\n"])
def test_clean_number_str_of_blanks_is_none(blank):
    assert _clean_number_str(blank) is None


@given(french_integers())
def test_a_french_integer_reads_back_identically(case):
    n, written = case
    assert _clean_number_str(written) == str(n)


@given(french_integers(), st.integers(0, 99))
def test_a_french_decimal_reads_back_identically(case, cents):
    n, written = case
    assert _clean_number_str(f"{written},{cents:02d}") == f"{n}.{cents:02d}"


@given(st.text())
def test_clean_number_str_leaves_no_space_and_no_comma(s):
    out = _clean_number_str(s)
    if s.strip() == "":
        assert out is None
    else:
        assert out and "," not in out and not any(c.isspace() for c in out)


# ======================================================================== slugs

@pytest.mark.parametrize("text,slug", [
    ("Sévrier", "sevrier"), ("Saint-Étienne", "saint-etienne"),
    ("  L'Haÿ-les-Roses ", "l-hay-les-roses"), ("Paris 15e", "paris-15e"), ("!!!", ""),
])
def test_slugify(text, slug):
    assert _slugify(text) == slug


@given(st.text())
def test_a_slug_is_lowercase_ascii_words_and_slugifying_it_again_changes_nothing(text):
    slug = _slugify(text)
    assert SLUG.fullmatch(slug)
    assert _slugify(slug) == slug


# ================================================================ URL builders

def test_classified_search_url_defaults_to_houses_and_flats_for_sale():
    assert _build_classified_search_url("AD08FR37304", SearchFilters(), 1) == (
        "https://www.seloger.com/classified-search?distributionTypes=Buy"
        "&estateTypes=House%2CApartment&locations=AD08FR37304")


@pytest.mark.parametrize("kind,ptype,expected", [
    ("for_rent", "house", "distributionTypes=Rent&estateTypes=House"),
    ("for_sale", "apartment", "distributionTypes=Buy&estateTypes=Apartment"),
    ("for_sale", "land", "distributionTypes=Buy&estateTypes=Land"),
    ("for_rent", "parking", "distributionTypes=Rent&estateTypes=Parking"),
    ("car", "castle", "distributionTypes=Buy&estateTypes=House%2CApartment"),
])
def test_classified_search_url_maps_kind_and_type(kind, ptype, expected):
    url = _build_classified_search_url("X", SearchFilters(kind=kind, property_type=ptype), 3)
    assert url == f"{sl.SERP_BASE}?{expected}&locations=X&page=3"


SEARCH_KINDS = st.none() | st.sampled_from(["for_sale", "for_rent", "car"]) | st.text(max_size=8)
PROPERTY_TYPES = (st.none() | st.sampled_from(["apartment", "house", "land", "parking"])
                  | st.text(max_size=8))


@given(st.text(), SEARCH_KINDS, PROPERTY_TYPES, st.integers(-3, 10**6))
def test_classified_search_url_stays_on_seloger_and_round_trips(location_id, kind, ptype, page):
    url = _build_classified_search_url(
        location_id, SearchFilters(kind=kind, property_type=ptype), page)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "www.seloger.com", "/classified-search")
    assert parts.fragment == ""
    qs = parse_qs(parts.query, keep_blank_values=True)
    assert qs["locations"] == [location_id]
    assert qs["distributionTypes"] == (["Rent"] if kind == "for_rent" else ["Buy"])
    assert qs["estateTypes"][0] in {"Apartment", "House", "Land", "Parking", "House,Apartment"}
    assert qs.get("page") == ([str(page)] if page > 1 else None)


def test_seo_url_defaults_to_flats_for_sale_without_place():
    assert _build_url(None, SearchFilters(), 1) == "https://www.seloger.com/annonces/achat/appartement/"


def test_seo_url_carries_every_filter():
    f = SearchFilters(kind="for_rent", property_type="house", city="Saint-Étienne",
                      zipcode="42000", price_min=100000.7, price_max=300000, surface_min=50,
                      surface_max=120.9, rooms_min=2, rooms_max=4, bedrooms_min=1)
    assert _build_url("vue lac", f, 2) == (
        "https://www.seloger.com/annonces/location/maison/saint-etienne-42000/"
        "?prix_min=100000&prix_max=300000&surface_min=50&surface_max=120&nb_pieces_min=2"
        "&nb_pieces_max=4&nb_chambres_min=1&keywords=vue+lac&p=2")


@pytest.mark.parametrize("filters,place", [
    ({"city": "Annecy"}, "annecy"),
    ({"department": "74"}, "haute-savoie-74"),
    ({"department": "2a"}, "corse-du-sud-2a"),
    ({"department": "99"}, "99-99"),
    ({"zipcode": "74000"}, "haute-savoie-74"),
    ({"zipcode": "20000"}, "corse-du-sud-2a"),   # Ajaccio
    ({"zipcode": "20137"}, "corse-du-sud-2a"),   # Porto-Vecchio
    ({"zipcode": "20200"}, "haute-corse-2b"),    # Bastia
    ({"zipcode": "20250"}, "haute-corse-2b"),    # Corte
    ({"zipcode": "20600"}, "haute-corse-2b"),    # Furiani
    ({"zipcode": "201"}, "corse-du-sud-2a"),     # the third digit is enough
    ({"zipcode": "202"}, "haute-corse-2b"),
    ({"zipcode": "2b200"}, "haute-corse-2b"),    # the department code, in any case
    ({"zipcode": "20"}, "20-20"),
])
def test_seo_url_place(filters, place):
    assert _build_url(None, SearchFilters(**filters), 1) == (
        f"https://www.seloger.com/annonces/achat/appartement/{place}/")


@pytest.mark.parametrize("ptype,slug", [("land", "terrain"), ("parking", "parking"),
                                        ("castle", "appartement")])
def test_seo_url_property_type(ptype, slug):
    assert _build_url(None, SearchFilters(property_type=ptype), 1).endswith(f"/achat/{slug}/")


def test_a_zipcode_with_url_syntax_cannot_swallow_the_filters():
    url = _build_url(None, SearchFilters(city="Paris", zipcode="75015#x", price_max=1000), 1)
    parts = urlsplit(url)
    assert parts.fragment == ""
    assert parse_qs(parts.query) == {"prix_max": ["1000"]}


def test_an_infinite_price_bound_does_not_crash_the_url_builder():
    # "inf" is no bound at all: the URL is the one without it.
    url = _build_url(None, SearchFilters(price_min="inf", price_max=300000), 1)
    assert url == _build_url(None, SearchFilters(price_max=300000), 1)
    assert parse_qs(urlsplit(url).query) == {"prix_max": ["300000"]}


bound = st.none() | st.floats()  # NaN and the infinities included: no bound at all
counts = st.none() | st.integers(0, 50)


@given(
    query=st.none() | st.text(max_size=30),
    kind=SEARCH_KINDS, ptype=PROPERTY_TYPES,
    city=st.none() | st.text(max_size=30), zipcode=st.none() | st.text(max_size=8),
    department=st.none() | st.sampled_from(sorted(sl._DEPT_SLUG)) | st.text(max_size=4),
    price_min=bound, price_max=bound, surface_min=bound, surface_max=bound,
    rooms_min=counts, rooms_max=counts, bedrooms_min=counts, page=st.integers(-3, 1000),
)
# Always tried: the keywords go out as typed, spaces included.
@example(query=" vue  lac ", kind=None, ptype=None, city=None, zipcode=None, department=None,
         price_min=None, price_max=None, surface_min=None, surface_max=None, rooms_min=None,
         rooms_max=None, bedrooms_min=None, page=1)
def test_seo_url_stays_on_seloger_with_slug_segments_and_round_trips(
        query, kind, ptype, city, zipcode, department, price_min, price_max,
        surface_min, surface_max, rooms_min, rooms_max, bedrooms_min, page):
    f = SearchFilters(kind=kind, property_type=ptype, city=city, zipcode=zipcode,
                      department=department, price_min=price_min, price_max=price_max,
                      surface_min=surface_min, surface_max=surface_max, rooms_min=rooms_min,
                      rooms_max=rooms_max, bedrooms_min=bedrooms_min)
    parts = urlsplit(_build_url(query, f, page))
    assert (parts.scheme, parts.netloc, parts.fragment) == ("https", "www.seloger.com", "")
    assert parts.path.endswith("/")
    segments = parts.path.strip("/").split("/")
    assert segments[:2] in (["annonces", "achat"], ["annonces", "location"])
    assert segments[2] in {"appartement", "maison", "terrain", "parking"}
    assert len(segments) <= 4 and all(s and SLUG.fullmatch(s) for s in segments)
    qs = parse_qs(parts.query, keep_blank_values=True)
    assert qs.get("keywords") == ([query] if query else None)
    assert qs.get("p") == ([str(page)] if page > 1 else None)
    for key, value in (("prix_min", price_min), ("prix_max", price_max),
                       ("surface_min", surface_min), ("surface_max", surface_max)):
        assert qs.get(key) == ([str(int(value))] if value and math.isfinite(value) else None)


# ============================================================ search page (SSR)

def test_serp_card_reads_every_visible_field():
    c = SERP_CARD_FULL
    l = _serp_card_to_listing(c["id"], c["href"], c["title"], "\n".join(c["lines"]))
    assert l.site == "seloger" and l.id == "201234567"
    assert l.url == c["href"] and l.title == c["title"]
    assert l.price.amount == 1_130_000 and l.price.currency == "EUR"
    assert l.category == "Appartement à vendre"
    assert (l.location.city, l.location.zipcode) == ("Annecy", "74000")
    assert l.attributes == {"Prix/m²": "10886 €/m²", "Pièces": "3", "Chambres": "2",
                            "Surface": "103.8 m²", "Classe énergie": "C"}


def test_serp_card_falls_back_on_the_title_attribute():
    c = SERP_CARD_TITLE_ONLY
    l = _serp_card_to_listing(c["id"], c["href"], c["title"], "\n".join(c["lines"]))
    assert l.url == "https://www.seloger.com/annonces/achat/maison/sevrier-74/201234568.htm"
    assert l.price.amount == 895_000
    assert l.location.city == "Sévrier" and l.location.zipcode is None
    assert l.category == "Maison à vendre"
    assert l.attributes == {"Pièces": "5", "Chambres": "4", "Surface": "160 m²"}


def test_serp_card_without_link_gets_an_url_from_its_id():
    l = _serp_card_to_listing("201234569", "", "", "\n".join(SERP_CARD_NO_LINK["lines"]))
    assert l.url == "https://www.seloger.com/annonces/201234569.htm"
    assert l.title == "201234569" and l.category is None and l.location is None
    assert l.price.amount == 249_000 and l.attributes == {"Pièces": "2"}


def test_serp_card_city_from_a_two_part_title():
    l = _serp_card_to_listing("1", "", "Maison à vendre - Sévrier", "")
    assert l.location.city == "Sévrier" and l.category == "Maison à vendre"


@pytest.mark.parametrize("href,url", [
    ("annonces/1.htm", "https://www.seloger.com/annonces/1.htm"),
    ("//annonces/1.htm", "https://www.seloger.com/annonces/1.htm"),
    ("/XL-loft/1.htm", "https://www.seloger.com/XL-loft/1.htm"),
])
def test_serp_card_relative_url_gets_one_slash_after_the_host(href, url):
    assert _serp_card_to_listing("1", href, "", "").url == url


def test_serp_card_price_per_m2_is_not_the_price():
    l = _serp_card_to_listing("1", "", "", f"10{NNBSP}886{NBSP}€/m²")
    assert l.price is None and l.attributes == {"Prix/m²": "10886 €/m²"}


def test_serp_card_without_id_is_dropped():
    assert _serp_card_to_listing("", "https://x", "a - b", "100 000 €") is None


def test_serp_price_rejects_a_malformed_decimal_amount():
    amount = re.fullmatch(r"([\d, ]+) €", "1 500,00,00 €")
    assert amount and sl._serp_price(amount) is None


def test_serp_card_price_beyond_float_range_is_no_price():
    assert _serp_card_to_listing("1", "", "", "9" * 400 + " €").price is None
    assert _serp_card_to_listing("1", "", "Maison - X - " + "9" * 400 + " €", "").price is None


@pytest.mark.parametrize("visible,expected", [("000", 0), ("123", 123), ("   ", 999), ("9" * 400, 999)])
def test_serp_card_uses_the_title_price_only_when_the_visible_price_is_invalid(visible, expected):
    listing = _serp_card_to_listing("1", "", "Maison - X - 999 €", f"{visible} €")
    assert listing.price.amount == expected


def test_serp_html_reads_cards_in_order_and_the_total():
    listings, total = _parse_serp_html(SERP_HTML)
    assert total == 2148
    assert [l.id for l in listings] == ["201234567", "201234568", "201234569"]
    assert [l.price.amount for l in listings] == [1_130_000, 895_000, 249_000]
    assert listings[0].attributes["Classe énergie"] == "C"
    assert [l.url for l in listings] == [
        SERP_CARD_FULL["href"], BASE + SERP_CARD_TITLE_ONLY["href"],
        "https://www.seloger.com/annonces/201234569.htm"]
    assert [l.title for l in listings] == [
        SERP_CARD_FULL["title"], SERP_CARD_TITLE_ONLY["title"], "201234569"]


def test_serp_html_reads_the_covering_link_wherever_it_sits_in_the_card():
    link = '<a data-testid="card-mfe-covering-link-testid"'
    html = serp_html([]).replace("<section></section>", (
        '<section><div id="classified-card-7"><div class="photo"><img src="7.jpg"></div>'
        f'{link} href="/annonces/achat/7.htm"></a><span>100 000 €</span></div>'
        f'<div id="classified-card-8">{link} title="Maison à vendre - Sévrier"></a></div>'
        "</section>"))
    seven, eight = _parse_serp_html(html)[0]
    # No title attribute: the id stands for the title.
    assert (seven.url, seven.title) == ("https://www.seloger.com/annonces/achat/7.htm", "7")
    # No href: the URL is rebuilt from the id.
    assert (eight.url, eight.title) == ("https://www.seloger.com/annonces/8.htm",
                                        "Maison à vendre - Sévrier")


@pytest.mark.parametrize("h1", [None, "Aucune annonce", "0 annonce à vendre", "9" * 400 + " annonces"])
def test_serp_html_without_a_usable_total(h1):
    listings, total = _parse_serp_html(serp_html([SERP_CARD_FULL], h1=h1))
    assert total is None and [l.id for l in listings] == ["201234567"]


def test_serp_html_total_comes_from_the_h1_only():
    saved = "<header><p>3 annonces sauvegardées</p></header>"
    assert _parse_serp_html(saved + serp_html([], h1=None))[1] is None
    assert _parse_serp_html(saved + serp_html([]))[1] == 2148


def test_serp_html_total_word_in_any_case():
    assert _parse_serp_html(serp_html([], h1="2 148 Maisons et appartements à vendre"))[1] == 2148


def test_serp_html_without_cards():
    assert _parse_serp_html("<html><body><p>Pas de résultat</p></body></html>") == ([], None)


def test_serp_html_without_beautifulsoup(monkeypatch):
    import builtins
    real_import = builtins.__import__

    def no_bs4(name, *args, **kwargs):
        if name == "bs4":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_bs4)
    assert _parse_serp_html(SERP_HTML) == ([], None)


@given(st.text(), st.text(), st.text(), st.text())
def test_serp_card_never_raises_and_keeps_its_id(card_id, url, title, text):
    l = _serp_card_to_listing(card_id, url, title, text)
    if not card_id:
        assert l is None
        return
    assert isinstance(l, Listing) and l.id == card_id and l.title == (title or card_id)
    assert l.url == url if url.startswith("http") else l.url.startswith(BASE + "/")
    assert_valid_price(l)


LETTERS = st.text(st.characters(categories=["L"]), min_size=1, max_size=12)


@given(french_integers().filter(lambda c: c[0] >= 10), LETTERS, LETTERS)
def test_a_french_price_in_the_card_text_is_read_exactly(case, before, after):
    """Below 10 € SeLoger has no price to show, and the regex wants 3 characters."""
    n, written = case
    l = _serp_card_to_listing("1", "", "", f"{before}\n{written}{NBSP}€\n{after}")
    assert l.price.amount == n


@given(french_integers(), LETTERS)
def test_a_french_price_in_the_title_is_read_exactly(case, city):
    n, written = case
    l = _serp_card_to_listing("1", "", f"Maison à vendre - {city} - {written} € - 4 pièces", city)
    assert l.price.amount == n
    assert l.location.city == city


@st.composite
def serp_pages(draw):
    ids = draw(st.lists(st.from_regex(r"[1-9][0-9]{5,9}", fullmatch=True), unique=True, max_size=8))
    prices = [draw(french_integers().filter(lambda c: c[0] >= 10)) for _ in ids]
    total = draw(french_integers(max_value=10**9).filter(lambda c: c[0] >= 1))
    cards = [{"id": cid, "href": f"/annonces/{cid}.htm", "title": "", "lines": [f"{w}{NBSP}€"]}
             for cid, (_, w) in zip(ids, prices, strict=True)]
    return ids, [n for n, _ in prices], total, serp_html(cards, h1=f"{total[1]} annonces à vendre")


@given(serp_pages())
# No deadline: the first page parsed imports bs4, which takes seconds on a busy machine.
@settings(max_examples=examples(50), deadline=None)
def test_serp_html_returns_each_card_once_in_page_order(page):
    ids, prices, (total, _), html = page
    listings, read_total = _parse_serp_html(html)
    assert [l.id for l in listings] == ids
    assert [l.price.amount for l in listings] == prices
    assert read_total == total


counts_h1 = st.text(st.sampled_from("0123456789   "), max_size=400).map(
    lambda n: f"{n} annonces")


@st.composite
def serp_cards_markup(draw) -> str:
    """Card markup the parser reads, every piece optional or free text."""
    cards = []
    for _ in range(draw(st.integers(0, 4))):
        attrs = draw(st.fixed_dictionaries({}, optional={"href": st.text(max_size=30),
                                                         "title": st.text(max_size=60)}))
        link = ""
        if draw(st.booleans()):
            link = "<a data-testid=\"card-mfe-covering-link-testid\"" + "".join(
                f' {k}="{escape(v)}"' for k, v in attrs.items()) + "></a>"
        lines = "".join(f"<span>{escape(t)}</span>"
                        for t in draw(st.lists(st.text(max_size=30), max_size=4)))
        cards.append(f'<div id="classified-card-{escape(draw(st.text(max_size=12)))}">'
                     f"{link}{lines}</div>")
    return serp_html([], h1=draw(st.none() | st.text(max_size=60) | counts_h1)).replace(
        "<section></section>", f"<section>{''.join(cards)}</section>")


@given(st.text(max_size=3000) | serp_cards_markup()
       | st.builds(serp_html, st.just([]), st.text(max_size=200) | counts_h1))
@settings(max_examples=examples(50), deadline=None)  # bs4 import, as above
def test_serp_html_never_raises_on_any_page(html):
    listings, total = _parse_serp_html(html)
    assert all(isinstance(l, Listing) and l.id for l in listings)
    assert total is None or (isinstance(total, int) and total > 0)


# ========================================================= JSON in the page

def test_extract_next_data():
    assert _extract_next_data(next_data_html(NEXT_DATA_SEARCH)) == NEXT_DATA_SEARCH
    assert _extract_next_data("<html></html>") is None
    assert _extract_next_data(
        '<script id="__NEXT_DATA__" type="application/json">{not json</script>') is None


@pytest.mark.parametrize("blob", ["[" * 100_000 + "]" * 100_000, "1" * 5000])
def test_extract_next_data_json_python_cannot_decode_is_none(blob):
    assert _extract_next_data(
        f'<script id="__NEXT_DATA__" type="application/json">{blob}</script>') is None


def test_walk_reaches_every_dict_and_list_depth_first():
    tree = {"a": [{"b": {"c": 1}}, 2], "d": {"e": []}}
    expected = [tree, tree["a"], tree["a"][0], tree["a"][0]["b"], tree["d"], tree["d"]["e"]]
    assert [id(n) for n in _walk(tree)] == [id(n) for n in expected]
    assert list(_walk("text")) == [] and list(_walk(3)) == []


def test_walk_survives_nesting_deeper_than_the_recursion_limit():
    assert len(list(_walk(deeply_nested(5000)))) == 5001


def test_get_by_path():
    data = {"a": {"b": [1], "c": {"d": 0}}}
    assert _get_by_path(data, "a", "c", "d") == 0
    assert _get_by_path(data, "a", "b") == [1]
    assert _get_by_path(data, "a", "x", "d") is None
    assert _get_by_path(data, "a", "b", "0") is None
    assert _get_by_path(data) is data


def test_walk_for_card_list_finds_the_largest_card_list_at_any_depth():
    small = [{"id": 1, "price": 1}]
    large = [{"hashID": "a", "classifiedURL": "u"}, {"hashID": "b"}]
    data = {"x": {"y": small}, "z": [{"w": large}], "other": [{"id": 3}], "nums": [1, 2, 3]}
    assert _walk_for_card_list(data) is large
    assert _walk_for_card_list({"a": [{"estateId": 1, "pricing": {}}]}) == [
        {"estateId": 1, "pricing": {}}]


@pytest.mark.parametrize("data", [
    {}, [], {"a": []}, {"a": [1, {"id": 1, "price": 2}]}, {"a": [{"id": 1}]}, {"a": [{"price": 1}]},
])
def test_walk_for_card_list_ignores_what_is_not_a_card_list(data):
    assert _walk_for_card_list(data) == []


def test_find_total_takes_the_first_positive_count_depth_first():
    assert _find_total({"a": [{"b": {"total": 1}}], "c": {"total": 2}}) == 1
    assert _find_total({"total": 0, "a": {"count": -1, "nbAnnonces": "12"}, "b": {"nbResults": 7}}) == 7
    assert _find_total({"a": {"x": {"totalCount": 3}}, "count": 9}) == 9
    assert _find_total([{"nbAnnonces": 4}]) == 4
    assert _find_total({"total": None}) is None


def test_parse_search_payload_next_data():
    cards, total = parse_search_payload(NEXT_DATA_SEARCH)
    assert cards == [CARD_FULL, CARD_ALT_NAMES] and total == 1234


# Where SeLoger's payloads hold the cards and the total, written out here and
# not read from the adapter: a path the adapter forgets must fail its case.
LISTING_PATHS = [
    ("props", "pageProps", "cards", "list"),
    ("props", "pageProps", "initialData", "cards", "list"),
    ("props", "pageProps", "searchResults", "listings"),
    ("props", "pageProps", "classifieds"),
    ("props", "pageProps", "ads"),
]
TOTAL_PATHS = [
    ("props", "pageProps", "cards", "pagination", "total"),
    ("props", "pageProps", "cards", "counts", "total"),
    ("props", "pageProps", "pagination", "total"),
    ("props", "pageProps", "totalCount"),
    ("props", "pageProps", "searchResults", "totalCount"),
]


@pytest.mark.parametrize("path", LISTING_PATHS)
def test_parse_search_payload_reads_every_known_listing_path(path):
    data: dict = {}
    node = data
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = [CARD_MINIMAL]
    assert parse_search_payload(data) == ([CARD_MINIMAL], None)


@pytest.mark.parametrize("path", TOTAL_PATHS)
def test_parse_search_payload_reads_every_known_total_path(path):
    # A known path wins over a stray count met first by the depth-first walk.
    data: dict = {"facets": {"total": 5}, "props": {"pageProps": {"ads": [CARD_MINIMAL]}}}
    node = data
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = 77
    assert parse_search_payload(data) == ([CARD_MINIMAL], 77)


def test_parse_search_payload_skips_empty_and_non_card_paths():
    data = {"props": {"pageProps": {"cards": {"list": []}, "classifieds": ["x"],
                                    "ads": [CARD_MINIMAL], "totalCount": 0,
                                    "pagination": {"total": -4}},
                      "deep": {"meta": {"totalCount": 0}, "facet": {"nbResults": 5},
                               "later": {"total": 6}}}}
    assert parse_search_payload(data) == ([CARD_MINIMAL], 5)


def test_parse_search_payload_falls_back_on_any_card_list():
    data = {"state": {"search": {"results": [CARD_ALT_NAMES, CARD_FULL]}, "total": 2}}
    assert parse_search_payload(data) == ([CARD_ALT_NAMES, CARD_FULL], 2)


def test_parse_search_payload_fallback_skips_zero_and_keeps_a_single_result():
    data = {"facet": {"nbResults": 0}, "other": {"totalCount": 1}}
    assert parse_search_payload(data) == ([], 1)


@pytest.mark.parametrize("data", [None, [], "x", 3])
def test_parse_search_payload_of_a_non_object(data):
    assert parse_search_payload(data) == ([], None)


def test_parse_search_payload_nested_deeper_than_the_recursion_limit():
    assert parse_search_payload({"a": deeply_nested(5000)}) == ([], None)


def window_state(name: str, payload: object) -> str:
    return f"<script>window.__{name}__ = {json.dumps(payload)};</script>"


def test_rendered_html_reads_a_window_state():
    state = {"props": {"pageProps": {"classifieds": [CARD_FULL], "totalCount": 57}}}
    html = window_state("REDUX_STATE", {"broken": "{"}) + window_state("INITIAL_STATE", state)
    assert _extract_from_rendered_html(html) == ([CARD_FULL], 57)


def test_rendered_html_skips_invalid_json_in_a_window_state():
    html = ("<script>window.__APP_STATE__ = {nope};</script>"
            + window_state("INITIAL_DATA", {"props": {"pageProps": {"ads": [CARD_MINIMAL]}}}))
    assert _extract_from_rendered_html(html) == ([CARD_MINIMAL], None)


def test_rendered_html_reads_an_inline_listings_object():
    html = f'<script>{json.dumps({"search": {"listings": [CARD_ALT_NAMES], "nbResults": 3}})}</script>'
    assert _extract_from_rendered_html(html) == ([CARD_ALT_NAMES], 3)


def test_rendered_html_prefers_window_state_then_inline_listings_before_json_scripts():
    script = f'<script type="application/json">{json.dumps(NEXT_DATA_SEARCH, indent=2)}</script>'
    inline = f'<script>{json.dumps({"search": {"listings": [CARD_ALT_NAMES]}})}</script>'
    state = window_state("APP_STATE", {"props": {"pageProps": {"ads": [CARD_MINIMAL]}}})
    assert _extract_from_rendered_html(script + inline) == ([CARD_ALT_NAMES], None)
    assert _extract_from_rendered_html(script + inline + state) == ([CARD_MINIMAL], None)


def test_rendered_html_reads_an_application_json_script():
    html = ('<script type="application/json" id="a">[1, 2]</script>'
            '<script type="application/json" id="b">{"x": "no cards"}</script>'
            '<script type="application/json" id="c">{bad</script>'
            '<script type="application/json" id="d">'  # pretty-printed: spread over lines
            f'{json.dumps({"props": {"pageProps": {"ads": [CARD_MINIMAL]}}}, indent=2)}</script>')
    assert _extract_from_rendered_html(html) == ([CARD_MINIMAL], None)


def test_rendered_html_skips_a_non_card_inline_object_and_bad_json():
    html = ('<script>{"search": {"listings": "none"}}</script>'
            '<script>{"bad": "listings": }</script>')
    assert _extract_from_rendered_html(html) == ([], None)


DEEP_JSON = "[" * 50_000 + "]" * 50_000
HUGE_INT = "1" * 5000  # json.loads raises ValueError past 4 300 digits


@pytest.mark.parametrize("html", [
    "<script>window.__STATE__ = {\"a\": " + DEEP_JSON + "};</script>",
    "<script>window.__STATE__ = {\"a\": " + HUGE_INT + "};</script>",
    '<script>{"search": {"listings": ' + DEEP_JSON + "}}</script>",
    '<script type="application/json">' + DEEP_JSON + "</script>",
])
def test_rendered_html_with_json_too_deep_to_decode(html):
    assert _extract_from_rendered_html(html) == ([], None)


def test_rendered_html_without_state():
    assert _extract_from_rendered_html("<html><body>rien</body></html>") == ([], None)


def test_json_size():
    assert _json_size({"a": 1}) == len('{"a": 1}')
    assert _json_size({"a": object()}) == 0


def nd_wrapped(body: str) -> str:
    return f'<script id="__NEXT_DATA__" type="application/json">{body}</script>'


@given(st.text() | st.text().map(nd_wrapped))
def test_extract_next_data_never_raises_on_any_text(html):
    _extract_next_data(html)


@given(json_values(SELOGER_KEYS, allow_nan=False).filter(lambda v: "</script>" not in json.dumps(v)))
def test_next_data_round_trips_any_json(data):
    assert _extract_next_data(next_data_html(data)) == data


@given(json_values(SELOGER_KEYS))
def test_search_payload_never_raises_and_returns_cards_and_a_positive_total(data):
    cards, total = parse_search_payload(data)
    assert isinstance(cards, list) and (not cards or isinstance(cards[0], dict))
    assert total is None or (isinstance(total, int) and total > 0)
    found = _walk_for_card_list(data)
    assert isinstance(found, list)
    if found:
        assert {"id", "hashID", "estateId"} & set(found[0])
        assert {"pricing", "classifiedURL", "price"} & set(found[0])
    t = _find_total(data)
    assert t is None or (isinstance(t, int) and t > 0)


@st.composite
def trees_with_a_card_list(draw):
    """A JSON object with a list of cards planted under a random chain of keys."""
    cards = draw(st.lists(st.fixed_dictionaries({"id": st.integers(1), "price": st.integers(0)}),
                          min_size=1, max_size=4))
    data = draw(st.dictionaries(st.text(max_size=8), json_values(SELOGER_KEYS), max_size=4))
    node = data
    for key in draw(st.lists(st.text(max_size=8), min_size=1, max_size=4)):
        child = node.get(key)
        node[key] = child if isinstance(child, dict) else {}
        node = node[key]
    node[draw(st.text(max_size=8))] = cards
    return data


@given(trees_with_a_card_list())
def test_a_card_list_anywhere_in_the_payload_is_found(data):
    cards, _ = parse_search_payload(data)
    assert cards


@given(st.text(max_size=2000)
       | st.builds(lambda p: window_state("INITIAL_STATE", p), json_values(SELOGER_KEYS)))
def test_rendered_html_never_raises_on_any_page(html):
    cards, total = _extract_from_rendered_html(html)
    assert isinstance(cards, list)
    assert total is None or isinstance(total, int)


# ===================================================== legacy BFF cards (JSON)

def test_parse_price():
    assert _parse_price(CARD_FULL).amount == 425_000
    assert _parse_price(CARD_ALT_NAMES).amount == 1450
    assert _parse_price({"pricing": [1, 2], "price": 3}).amount == 3
    assert _parse_price({"pricing": {"price": 0}}).amount == 0
    assert _parse_price({"pricing": {}}) is None and _parse_price({}) is None


@pytest.mark.parametrize("price", ["abc", {"v": 1}, [1], -1, -0.5, "nan", float("nan"),
                                   float("inf"), "-inf", "1e400", 10**400])
def test_parse_price_refuses_what_no_ad_costs(price):
    assert _parse_price({"price": price}) is None
    assert _parse_price({"pricing": {"price": price}}) is None


def test_parse_location_both_naming_schemes():
    loc = _parse_location(CARD_FULL)
    assert (loc.city, loc.zipcode, loc.region, loc.lat, loc.lng) == (
        "Annecy", "74000", "Haute-Savoie", 45.9, 6.12)
    loc = _parse_location(CARD_ALT_NAMES)
    assert (loc.city, loc.zipcode, loc.region, loc.lat, loc.lng) == (
        "Sévrier", "74320", "Auvergne-Rhône-Alpes", 45.86, 6.14)


@pytest.mark.parametrize("card", [{}, {"localisation": {}}, {"localisation": ["Annecy"]},
                                  {"location": "Annecy"}])
def test_parse_location_without_a_location_object(card):
    assert _parse_location(card) is None


def test_parse_images_keeps_string_urls_only():
    assert _parse_images(CARD_FULL) == [
        f"https://v.seloger.com/s/width/800/visuels/0/a/{i}.jpg" for i in (1, 2, 3, 4)]
    assert _parse_images({}) == [] and _parse_images({"photos": None}) == []


@pytest.mark.parametrize("profile,kind", [
    ("AGENCY", "pro"), ("developer", "pro"), ("pro", "pro"), ("professionnel", "pro"),
    ("private", "private"), ("Particulier", "private"), ("autre", None), (None, None),
])
def test_parse_seller_kind(profile, kind):
    seller = _parse_seller({"contact": {"profileType": profile, "name": "Nom Exemple"}})
    assert seller.kind == kind and seller.name == "Nom Exemple"


def test_parse_seller_names_and_absence():
    assert _parse_seller(CARD_FULL).name == "Agence Exemple Immobilier"
    alt = _parse_seller(CARD_ALT_NAMES)
    assert (alt.name, alt.kind) == ("Particulier Exemple", "private")
    assert _parse_seller({}) is None and _parse_seller({"contact": ["x"]}) is None


def test_parse_attributes_from_fields_and_tags():
    assert _parse_attributes(CARD_FULL) == {
        "Pièces": "3", "Chambres": "2", "Surface": "68 m²", "Prix/m²": "6250 €/m²",
        "Classe énergie": "C", "GES": "B", "terrasse": "oui", "ascenseur": "oui",
        "cave": "oui", "parking": "Garage"}


def test_parse_attributes_from_tags_only():
    assert _parse_attributes(CARD_ALT_NAMES) == {
        "Classe énergie": "Non communiqué", "GES": "E", "jardin": "oui", "piscine": "oui",
        "balcon": "oui", "parking": "Parking privé", "Pièces": "4", "Chambres": "3",
        "Surface": "92,5 m²"}


def test_parse_attributes_of_an_empty_card():
    assert _parse_attributes({}) == {}
    assert _parse_attributes({"rooms": 0, "energy": "", "dpe": "x", "pricing": [1]}) == {
        "Pièces": "0", "Classe énergie": "x"}


@pytest.mark.parametrize("card,category", [
    ({"nature": 1}, "Appartement"), ({"nature": 2}, "Maison"), ({"nature": 3}, "Parking"),
    ({"nature": 4}, "Terrain"), ({"nature": 5}, "Programme neuf"), ({"nature": 99}, None),
    ({"nature": "Loft"}, "Loft"), ({"nature": "", "type": "Studio"}, "Studio"),
    ({"type": "classified"}, None), ({"cardType": "card"}, None), ({"cardType": "Villa"}, "Villa"),
    ({"type": 3}, None), ({}, None),
])
def test_parse_category(card, category):
    assert _parse_category(card) == category


@pytest.mark.parametrize("card,url", [
    (CARD_FULL, CARD_FULL["classifiedURL"]),
    (CARD_ALT_NAMES, CARD_ALT_NAMES["url"]),
    ({"id": 7, "classifiedURL": ""}, f"{BASE}/annonces/7.htm"),
    ({"hashID": "h1", "url": 5}, f"{BASE}/annonces/h1.htm"),
    ({"estateId": 9}, f"{BASE}/annonces/9.htm"),
    ({}, BASE),
])
def test_parse_url(card, url):
    assert _parse_url(card) == url


def test_listing_from_a_full_card():
    l = listing_from_card(CARD_FULL)
    assert (l.site, l.id, l.url, l.title) == (
        "seloger", "301234567", CARD_FULL["classifiedURL"], "Appartement 3 pièces 68 m²")
    assert l.price.amount == 425_000 and l.description == CARD_FULL["description"]
    assert l.category == "Appartement" and len(l.images) == 4
    assert l.location.city == "Annecy" and l.seller.kind == "pro"
    assert l.posted_at == "2026-05-28T10:00:00Z" and l.attributes["Surface"] == "68 m²"


def test_listing_from_a_card_with_the_other_names():
    l = listing_from_card(CARD_ALT_NAMES)
    assert (l.id, l.url, l.title, l.category) == ("h-9f8e7d", CARD_ALT_NAMES["url"], "", "Maison de ville")
    assert l.price.amount == 1450 and l.posted_at == "2026-06-02T08:30:00Z"


def test_listing_from_a_minimal_card():
    l = listing_from_card(CARD_MINIMAL)
    assert (l.id, l.url, l.title) == ("401234567", f"{BASE}/annonces/401234567.htm", "")
    assert l.price is None and l.location is None and l.seller is None
    assert l.images == [] and l.attributes == {} and l.category is None


@pytest.mark.parametrize("card", [None, "x", 3, [CARD_FULL], {}, {"title": "no id"}, {"id": None}])
def test_listing_from_a_card_without_id(card):
    assert listing_from_card(card) is None


@pytest.mark.parametrize("card", [
    {"id": 1, "photos": 5}, {"id": 1, "tags": 5}, {"id": 1, "contact": {"profileType": 3}},
    {"id": 1, "localisation": {"latitude": "n/a"}}, {"id": 1, "title": 5},
    {"id": 1, "localisation": {"city": 74000}},
])
def test_listing_from_card_ignores_fields_of_the_wrong_type(card):
    # The field of the wrong type reads as if it were absent...
    assert listing_from_card(card) == listing_from_card({"id": 1})
    # ...and the rest of a full card is still read.
    full = {**CARD_FULL, **card}
    l = listing_from_card(full)
    assert l == listing_from_card({k: v for k, v in full.items() if k == "id" or k not in card})
    assert l.price.amount == 425_000 and l.description == CARD_FULL["description"]


# More of the same, found by the properties below: each card reads as the card without its
# field of the wrong type, and an object where nothing is read leaves its place to the next one.
@pytest.mark.parametrize("card,absent", [
    ({"id": 1, "description": 5, "publicationDate": ["x"], "creationDate": "2026-05-28"},
     {"id": 1, "creationDate": "2026-05-28"}),
    ({"id": 1, "classifiedURL": 5, "url": "https://www.seloger.com/a.htm"},
     {"id": 1, "url": "https://www.seloger.com/a.htm"}),
    ({"id": 1, "pricing": {"price": True}, "price": 3}, {"id": 1, "price": 3}),
    ({"id": 1, "pricing": {"price": [1]}, "price": 3}, {"id": 1, "price": 3}),
    ({"id": 1, "price": False}, {"id": 1}),
    ({"id": 1, "nature": True, "type": "Studio"}, {"id": 1, "type": "Studio"}),
    ({"id": 1, "type": 3, "cardType": "Villa"}, {"id": 1, "cardType": "Villa"}),
    ({"id": 1, "localisation": "Annecy", "location": {"city": "Sévrier"}},
     {"id": 1, "location": {"city": "Sévrier"}}),
    ({"id": 1, "localisation": {"city": 74000}, "location": {"city": "Sévrier"}},
     {"id": 1, "location": {"city": "Sévrier"}}),
    ({"id": 1, "localisation": {"city": "Annecy", "latitude": True, "lat": 10**400,
                                "longitude": float("inf"), "lng": "6.1"}},
     {"id": 1, "localisation": {"city": "Annecy"}}),
    ({"id": 1, "contact": ["x"], "seller": {"name": "Nom Exemple"}},
     {"id": 1, "seller": {"name": "Nom Exemple"}}),
    ({"id": 1, "contact": {"name": 5}, "seller": {"type": "pro"}}, {"id": 1, "seller": {"type": "pro"}}),
    ({"id": 1, "photos": [{"url": 5, "src": "https://v/1.jpg"}, 7, None, ["https://v/2.jpg"]]},
     {"id": 1, "photos": [{"src": "https://v/1.jpg"}]}),
    ({"id": 1, "photos": "https://v/1.jpg"}, {"id": 1}),
    ({"id": 1, "photos": {"https://v/1.jpg": 1}}, {"id": 1}),
    ({"id": 1, "tags": {"Terrasse": 1}}, {"id": 1}),
])
def test_more_card_fields_of_the_wrong_type_read_as_absent(card, absent):
    assert listing_from_card(card) == listing_from_card(absent)


async def test_a_card_of_the_wrong_shape_does_not_cost_the_rest_of_the_page(monkeypatch):
    async def page(self, url):
        return [{"id": 1, "photos": 5, "tags": 5, "title": 5}, CARD_FULL], 2

    monkeypatch.setattr(SelogerAdapter, "_fetch_page_browser_json", page)
    result = await SelogerAdapter()._search_with(None, SearchFilters(), 1, limit=2, max_pages=1)
    assert [l.id for l in result.listings] == ["1", "301234567"]


def test_find_detail_card():
    assert _find_detail_card(NEXT_DATA_DETAIL) is CARD_FULL
    assert _find_detail_card(NEXT_DATA_SEARCH) is CARD_FULL
    assert _find_detail_card({"props": {"pageProps": {"ad": {"title": "no id"}}}}) is None


@pytest.mark.parametrize("path", [  # written out, as LISTING_PATHS above
    ("props", "pageProps", "classified"), ("props", "pageProps", "ad"),
    ("props", "pageProps", "listing"), ("props", "pageProps", "annonce"),
])
def test_find_detail_card_known_paths(path):
    card = {"hashID": "h"}
    assert _find_detail_card({path[0]: {path[1]: {path[2]: card}}}) is card


def test_find_detail_card_prefers_the_richest_candidate():
    poor = {"id": 1, "pricing": {}}
    rich = {"id": 2, "pricing": {}, "title": "t", "classifiedURL": "u"}
    assert _find_detail_card({"a": poor, "b": [rich], "c": {"id": 3}}) is rich
    assert _find_detail_card({"a": rich, "b": poor}) is rich


text = st.text(max_size=20)
opt_text = st.none() | text
scalar = st.none() | st.booleans() | st.integers() | st.floats() | text
coordinate = st.none() | st.floats() | st.integers(-1000, 1000)
place = st.fixed_dictionaries({}, optional={
    "city": opt_text, "cityLabel": opt_text, "postalCode": opt_text, "zipCode": opt_text,
    "regionLabel": opt_text, "departmentLabel": opt_text, "latitude": coordinate,
    "lat": coordinate, "longitude": coordinate, "lng": coordinate})
contact = st.fixed_dictionaries({}, optional={
    "agencyName": opt_text, "name": opt_text, "profileType": opt_text, "type": opt_text})
money_like = st.none() | st.integers() | st.floats() | text | st.lists(scalar, max_size=2)

# Cards as SeLoger sends them: each field with the type the parser expects, any value.
cards = st.fixed_dictionaries({}, optional={
    "id": st.integers() | text, "hashID": text, "estateId": st.integers(),
    "title": opt_text, "description": opt_text,
    "pricing": st.none() | st.lists(scalar, max_size=2) | st.fixed_dictionaries(
        {}, optional={"price": money_like, "pricePerMeter": scalar}),
    "price": money_like,
    "localisation": st.none() | place | st.lists(scalar, max_size=2), "location": st.none() | place,
    "photos": st.none() | st.lists(text | st.integers() | st.none() | st.fixed_dictionaries(
        {}, optional={"url": scalar, "src": scalar, "href": scalar}), max_size=4),
    "contact": st.none() | contact | st.lists(scalar, max_size=2), "seller": st.none() | contact,
    "rooms": scalar, "bedrooms": scalar, "surface": scalar,
    "energy": scalar, "energyRate": scalar, "dpe": scalar, "ges": scalar, "gesRate": scalar,
    "tags": st.none() | st.lists(scalar, max_size=6),
    "nature": scalar, "type": scalar, "cardType": scalar,
    "classifiedURL": scalar, "url": scalar,
    "publicationDate": opt_text, "creationDate": opt_text,
})


@given(cards)
def test_any_well_typed_card_gives_a_valid_listing(card):
    l = listing_from_card(card)
    ids = {str(card[k]) for k in ("id", "hashID", "estateId") if k in card}
    if any(card.get(k) for k in ("id", "hashID", "estateId")):
        assert isinstance(l, Listing)
    if l is not None:
        assert l.id in ids and l.url
        assert_valid_price(l)


# Any JSON alone almost never puts a number where the parser reads the price:
# draw the price itself half of the time, numbers written as text included
# ("-1", "nan", "inf", "1e+300" are what float() accepts).
price_value = (money_like | st.integers().map(str) | st.floats().map(str)
               | json_values(SELOGER_KEYS))


@given(st.fixed_dictionaries({}, optional={"price": price_value}) | json_values(SELOGER_KEYS),
       price_value)
def test_any_json_price_is_none_or_a_finite_non_negative_amount(pricing, price):
    money = _parse_price({"pricing": pricing, "price": price})
    assert money is None or (math.isfinite(money.amount) and money.amount >= 0)


def place_named(city: str, zipcode: str, lat: float) -> dict:
    return {"city": city, "cityLabel": f"{city} centre", "postalCode": zipcode,
            "zipCode": zipcode[:3] + "99", "regionLabel": "Auvergne-Rhône-Alpes",
            "departmentLabel": "Haute-Savoie", "latitude": lat, "lat": lat + 0.01,
            "longitude": 6.12, "lng": 6.13}


# Every field `listing_from_card` reads, each with a value of the type it reads.
EVERY_CARD_FIELD = {
    "id": 301234567, "hashID": "h-9f8e7d", "estateId": 401234567,
    "title": "Appartement 3 pièces 68 m²", "description": "Proche du lac.",
    "pricing": {"price": 425000, "pricePerMeter": 6250}, "price": 430000,
    "localisation": place_named("Annecy", "74000", 45.9),
    "location": place_named("Sévrier", "74320", 45.86),
    "photos": ["https://v.seloger.com/1.jpg", {"url": "https://v.seloger.com/2.jpg",
               "src": "https://v.seloger.com/2s.jpg", "href": "https://v.seloger.com/2h.jpg"}],
    "contact": {"agencyName": "Agence Exemple", "name": "Nom Exemple",
                "profileType": "AGENCY", "type": "particulier"},
    "seller": {"agencyName": "Autre Agence", "name": "Autre Nom", "profileType": "private",
               "type": "pro"},
    "rooms": 3, "bedrooms": 2, "surface": 68, "energy": "c", "energyRate": "D", "dpe": "E",
    "ges": "B", "gesRate": "A",
    "tags": ["Terrasse", "Garage", "Cave", "3 pièces", "2 chambres", "68 m²"],
    "nature": 1, "type": "Studio", "cardType": "Villa",
    "classifiedURL": "https://www.seloger.com/annonces/achat/301234567.htm",
    "url": "https://www.seloger.com/annonces/achat/h-9f8e7d.htm",
    "publicationDate": "2026-05-28T10:00:00Z", "creationDate": "2026-05-01T08:30:00Z",
}
CARD_KEYS = sorted({k for path in node_paths(EVERY_CARD_FIELD) for k in path if isinstance(k, str)})


@given(changed_anywhere(EVERY_CARD_FIELD, CARD_KEYS))
def test_any_json_in_any_field_of_a_card_gives_a_valid_listing(card):
    l = listing_from_card(card)
    assert l is None or isinstance(l, Listing)
    if isinstance(card, dict) and (card.get("id") or card.get("hashID")
                                   or card.get("estateId")) is not None:
        assert isinstance(l, Listing)
    if l is not None:
        assert l.url and all(isinstance(u, str) for u in l.images)
        assert_valid_price(l)


@given(a_wrong_type_somewhere(
    EVERY_CARD_FIELD, keys=CARD_KEYS,
    # Read through str(), whatever they hold.
    skip=[("id",), ("hashID",), ("estateId",), ("rooms",), ("bedrooms",), ("surface",),
          ("energy",), ("energyRate",), ("dpe",), ("ges",), ("gesRate",),
          ("pricing", "pricePerMeter")],
    accept={("pricing", "price"): {"number", "string"}, ("price",): {"number", "string"},
            ("photos", "*"): {"string", "object"}, ("nature",): {"number", "string"}}))
@settings(max_examples=examples(200))
def test_a_card_field_of_the_wrong_type_reads_as_if_it_were_absent(change):
    path, value = change
    assert listing_from_card(replaced(EVERY_CARD_FIELD, path, value)) == listing_from_card(
        removed(EVERY_CARD_FIELD, path))


# ================================================================ detail page

def test_ufrn_detail_reads_the_whole_classified():
    l = _parse_detail_html(ufrn_detail_html(UFRN_BLOB), DETAIL_URL)
    assert (l.site, l.id, l.url, l.title) == (
        "seloger", "501234567", DETAIL_URL, "Appartement 3 pièces avec vue")
    assert l.price.amount == 425_000 and l.category == "Appartement"
    assert l.description == "Séjour lumineux, balcon filant et piscine dans la résidence."
    assert (l.location.city, l.location.zipcode) == ("Annecy", "74000")
    assert l.images == ["https://v.seloger.com/s/width/1200/visuels/1.jpg",
                        "https://v.seloger.com/s/width/1200/visuels/2.jpg"]
    assert l.attributes == {
        "Pièces": "3", "Chambres": "2", "Surface": "68 m²", "Terrain": "120 m²",
        "terrasse": "oui", "ascenseur": "oui", "jardin": "oui", "parking": "oui",
        "balcon": "oui (desc)", "piscine": "oui (desc)", "Classe énergie": "C", "GES": "B"}


def classified(**changes) -> dict:
    blob = json.loads(json.dumps(UFRN_BLOB))
    blob["app_cldp"]["data"]["classified"].update(changes)
    return blob


def sections(**changes) -> dict:
    blob = json.loads(json.dumps(UFRN_BLOB))
    blob["app_cldp"]["data"]["classified"]["sections"].update(changes)
    return blob


def test_ufrn_detail_older_details_layout():
    blob = sections(features={"preview": [], "details": UFRN_DETAILS_AS_LIST})
    l = _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL)
    assert {k: v for k, v in l.attributes.items() if v == "oui"} == {"cave": "oui", "digicode": "oui"}


def test_ufrn_detail_without_legacy_id_headline_price_or_address():
    blob = classified(metadata={}, rawData={})
    blob = json.loads(json.dumps(blob))
    s = blob["app_cldp"]["data"]["classified"]["sections"]
    s["description"] = {"description": ""}
    s["price"] = {"base": {}}
    s["location"] = {}
    s["hardFacts"]["facts"] = [{"type": "livingSpace", "value": "68 m²"}]
    l = _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL)
    assert (l.id, l.title, l.price, l.description, l.location, l.category) == (
        "cldp-7a6b5c", "SeLoger #cldp-7a6b5c", None, None, None, None)
    assert l.attributes["Surface"] == "68 m²"


def test_ufrn_price_beyond_float_range_is_no_price():
    blob = sections(price={"base": {"main": {"value": {"main": {"ariaLabel": "9" * 400 + " €"}}}}})
    assert _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL).price is None


def ufrn_attributes(blob: dict) -> dict[str, str]:
    return _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL).attributes


@pytest.mark.parametrize("sep", [NNBSP, NBSP, " "])
def test_ufrn_price_with_any_french_thousands_separator(sep):
    aria = f"Prix : 1{sep}250{sep}000{NBSP}€"
    blob = sections(price={"base": {"main": {"value": {"main": {"ariaLabel": aria}}}}})
    assert _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL).price.amount == 1_250_000


@pytest.mark.parametrize("value,attr", [
    ("Piscine", "piscine"), ("Pool house", "piscine"), ("Swimming-spa", "piscine"),
    ("Garage double", "parking"), ("Parking", "parking"), ("Box de 12 m²", "parking"),
    ("Gardien", "gardien"), ("Terrasse", "terrasse"), ("Balcon", "balcon"),
    ("Jardin", "jardin"), ("Cave", "cave"), ("Ascenseur", "ascenseur"), ("Digicode", "digicode"),
])
def test_ufrn_feature_keywords(value, attr):
    # No description: only the feature itself can set the attribute.
    attrs = ufrn_attributes(sections(features={"preview": [{"value": value}]},
                                     description={"headline": "h"}))
    assert {k: v for k, v in attrs.items() if v.startswith("oui")} == {attr: "oui"}


def energy_features(*features: dict) -> dict:
    return sections(energy={"certificates": [{"features": list(features)}]})


@pytest.mark.parametrize("features,classes", [
    # A value longer than its letter: the letter is kept.
    ([{"type": "energyClassification", "value": "D (230 kWh/m².an)"},
      {"type": "greenhouseGasClassification", "value": "E (52 kg CO2/m².an)"}],
     {"Classe énergie": "D", "GES": "E"}),
    # Not a class letter (A to G).
    ([{"type": "energyClassification", "value": "X"},
      {"type": "greenhouseGasClassification", "value": "X"}], {}),
    ([{"type": "energyClassification", "value": "Non communiqué"},
      {"type": "greenhouseGasClassification", "value": "nc"}], {}),
    # A letter under another rating, or no value at all.
    ([{"type": "otherRating", "value": "A"},
      {"type": "greenhouseGasClassification", "value": ""}], {}),
])
def test_ufrn_energy_classes(features, classes):
    attrs = ufrn_attributes(energy_features(*features))
    assert {k: attrs[k] for k in ("Classe énergie", "GES") if k in attrs} == classes


def test_ufrn_hard_facts_keep_the_value_given_and_invent_none():
    attrs = ufrn_attributes(sections(hardFacts={"facts": [
        {"type": "numberOfRooms"}, {"type": "plotSpace", "splitValue": "450"}]}))
    assert attrs.get("Pièces", "") == "" and attrs["Terrain"] == "450"


def test_ufrn_a_null_plot_value_falls_back_to_the_split_value():
    attrs = ufrn_attributes(sections(hardFacts={"facts": [
        {"type": "plotSpace", "value": None, "splitValue": "450"}]}))
    assert attrs["Terrain"] == "450"


def test_ufrn_legacy_id_stands_for_a_missing_id():
    assert _parse_detail_html(ufrn_detail_html(classified(id="")), DETAIL_URL).id == "501234567"


@pytest.mark.parametrize("blob", [{}, {"app_cldp": {"data": {}}}, classified(id="", metadata={})])
def test_ufrn_without_a_classified_id_yields_nothing(blob):
    assert _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL) is None


def test_detail_of_a_page_under_5000_characters_is_a_block_page():
    small = {"app_cldp": {"data": {"classified": {"id": "cldp-1"}}}}
    assert _parse_detail_html(ufrn_detail_html(small), DETAIL_URL).id == "cldp-1"
    short = ufrn_detail_html(small).replace(PAGE_PADDING, "")
    assert len(short) < 5000 and _parse_detail_html(short, DETAIL_URL) is None


def nd_script(data: object) -> str:
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'


def test_detail_falls_back_on_next_data_when_the_ufrn_blob_is_empty():
    html = ufrn_detail_html({"app_cldp": {}}).replace("</body>", nd_script(NEXT_DATA_DETAIL) + "</body>")
    assert _parse_detail_html(html, DETAIL_URL).id == "301234567"


def test_detail_skips_an_undecodable_ufrn_blob():
    html = padded('<script>window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse("{oops");</script>'
                  + nd_script(NEXT_DATA_DETAIL))
    assert _parse_detail_html(html, DETAIL_URL).id == "301234567"


def test_detail_from_next_data_then_inline_state():
    assert _parse_detail_html(padded(nd_script(NEXT_DATA_DETAIL)), DETAIL_URL).id == "301234567"
    state = window_state("APP_STATE", {"props": {"pageProps": {"classifieds": [CARD_ALT_NAMES]}}})
    assert _parse_detail_html(padded(state), DETAIL_URL).id == "h-9f8e7d"
    # __NEXT_DATA__ without a usable card: the inline state still answers.
    assert _parse_detail_html(padded(nd_script({"props": {}}) + state), DETAIL_URL).id == "h-9f8e7d"
    no_id = window_state("APP_STATE", {"props": {"pageProps": {"ads": [{"title": "x"}]}}})
    assert _parse_detail_html(padded(no_id), DETAIL_URL) is None


@pytest.mark.parametrize("html", [
    "", "<html>court</html>", padded("<div>GeeTest</div>"), padded("<div>Captcha</div>"),
    padded("<p>rien</p>"),
    padded('<script id="__NEXT_DATA__" type="application/json">' + DEEP_JSON + "</script>"),
])
def test_detail_of_a_block_or_empty_page_is_none(html):
    assert _parse_detail_html(html, DETAIL_URL) is None


# A page that holds the listing is read, whatever else it names: an anti-bot script
# loaded on every page, a contact form behind a captcha, a description.
NAMING_A_CAPTCHA = [
    '<script src="https://static.geetest.com/v4/gt4.js"></script>',
    '<form><div class="g-recaptcha" data-sitekey="k"></div></form>',
    "<p>Visites sur rendez-vous, formulaire protégé par un Captcha.</p>",
]
DETAIL_PAGES = {  # each format the parser reads, and the id it reads there
    "ufrn": (ufrn_detail_html(UFRN_BLOB), "501234567"),
    "next_data": (padded(nd_script(NEXT_DATA_DETAIL)), "301234567"),
    "inline_state": (padded(window_state(
        "APP_STATE", {"props": {"pageProps": {"classifieds": [CARD_ALT_NAMES]}}})), "h-9f8e7d"),
}


@pytest.mark.parametrize("extra", NAMING_A_CAPTCHA)
@pytest.mark.parametrize("page", DETAIL_PAGES)
def test_detail_holding_the_listing_is_read_even_where_it_names_a_captcha(page, extra):
    html, listing_id = DETAIL_PAGES[page]
    l = _parse_detail_html(html.replace("</body>", extra + "</body>"), DETAIL_URL)
    assert l is not None and l.id == listing_id
    assert l == _parse_detail_html(html, DETAIL_URL)


@pytest.mark.parametrize("block", ["<div>GeeTest</div>", "<div>Captcha</div>"])
def test_detail_without_data_says_when_the_page_was_a_captcha(block, caplog):
    caplog.set_level(logging.DEBUG, logger="arpent.adapters.seloger")
    assert _parse_detail_html(padded(block), DETAIL_URL, source="proxy") is None
    assert f"seloger detail: proxy returned captcha page for {DETAIL_URL}" in caplog.messages
    caplog.clear()
    assert _parse_detail_html(padded("<p>rien</p>"), DETAIL_URL, source="proxy") is None
    assert "captcha" not in caplog.text
    assert f"seloger detail: proxy returned no listing data for {DETAIL_URL}" in caplog.messages


@pytest.mark.parametrize("blob", [
    1, "texte", [1], {"app_cldp": []}, classified(sections=[]),
    sections(hardFacts={"facts": ["3 pièces"]}),
    sections(energy={"certificates": [{"features": [{"type": "energyClassification", "value": 5}]}]}),
    sections(features={"details": [{"items": ["Cave"]}]}),
    sections(location={"address": {"city": 74000}}),
])
def test_ufrn_detail_ignores_sections_of_the_wrong_type(blob):
    l = _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL)
    if not isinstance(blob, dict) or not isinstance(blob.get("app_cldp"), dict):
        assert l is None  # no classified to read: no listing, the contract of _parse_detail_html
        return
    # Each case holds nothing usable where it differs from UFRN_BLOB: the same listing as
    # UFRN_BLOB without the sections that differ.
    found = blob["app_cldp"]["data"]["classified"]
    reference = json.loads(json.dumps(UFRN_BLOB))
    kept = reference["app_cldp"]["data"]["classified"]
    if not isinstance(found["sections"], dict):
        del kept["sections"]
    else:
        kept["sections"] = {k: v for k, v in kept["sections"].items() if found["sections"][k] == v}
    assert l == _parse_detail_html(ufrn_detail_html(reference), DETAIL_URL)
    assert (l.id, l.category) == ("501234567", "Appartement")
    if isinstance(found["sections"], dict):  # the other sections are still read
        assert l.price.amount == 425_000 and l.title == "Appartement 3 pièces avec vue"


# More of the same, found by the properties below: each blob reads as the blob without its
# section or element of the wrong type.
@pytest.mark.parametrize("blob,absent", [
    (classified(metadata=["501234567"]), classified(metadata={})),
    (classified(rawData="Appartement"), classified(rawData={})),
    (classified(rawData={"propertyTypeLabel": 5}), classified(rawData={})),
    (sections(description={"headline": 5, "description": ["x"]}), sections(description={})),
    (sections(location="Annecy"), sections(location={})),
    (sections(location={"address": "Annecy"}), sections(location={})),
    (sections(hardFacts=[{"type": "numberOfRooms", "value": "3"}]), sections(hardFacts={})),
    (sections(features={"preview": "Piscine"}), sections(features={})),
    (sections(features={"preview": 3}), sections(features={})),
    (sections(features={"preview": [{"value": "Terrasse"}, "Cave", 3]}),
     sections(features={"preview": [{"value": "Terrasse"}]})),
    (sections(features={"details": {"categories": {"Extérieur": [{"value": "Jardin"}]}}}),
     sections(features={})),
    (sections(features={"details": {"categories": ["Extérieur", {"elements": "Jardin"},
                                                   {"elements": [{"value": "Cave"}]}]}}),
     sections(features={"details": {"categories": [{"elements": [{"value": "Cave"}]}]}})),
    (sections(energy={"certificates": ["C", {"features": {"type": "energyClassification"}}]}),
     sections(energy={})),
    (sections(energy={"certificates": [{"features": [
        "C", {"type": "energyClassification", "value": ["A"]},
        {"type": "greenhouseGasClassification", "value": "B"}]}]}),
     sections(energy={"certificates": [{"features": [
         {"type": "greenhouseGasClassification", "value": "B"}]}]})),
    (sections(gallery={"images": [{"url": 5, "src": "https://v/2.jpg"}, "https://v/3.jpg"]}),
     sections(gallery={"images": [{"src": "https://v/2.jpg"}]})),
])
def test_more_ufrn_fields_of_the_wrong_type_read_as_absent(blob, absent):
    l = _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL)
    assert l is not None and l == _parse_detail_html(ufrn_detail_html(absent), DETAIL_URL)


aria = text | st.builds(lambda c: f"Prix : {c[1]}{NBSP}€", french_integers())
elements = st.lists(st.fixed_dictionaries({}, optional={"value": scalar, "icon": scalar}), max_size=3)
# The id is empty half of the time: then the legacy id must stand for it.
ufrn_classified = st.fixed_dictionaries({"id": st.just("") | text}, optional={
    "metadata": st.fixed_dictionaries({}, optional={"legacyId": st.none() | st.integers() | text}),
    "rawData": st.fixed_dictionaries({}, optional={"propertyTypeLabel": opt_text}),
    "sections": st.fixed_dictionaries({}, optional={
        "price": st.fixed_dictionaries({"base": st.fixed_dictionaries({"main": st.fixed_dictionaries(
            {"value": st.fixed_dictionaries({"main": st.fixed_dictionaries({}, optional={
                "ariaLabel": aria})})})})}),
        "description": st.fixed_dictionaries({}, optional={"description": opt_text,
                                                          "headline": opt_text}),
        "location": st.fixed_dictionaries({}, optional={"address": st.fixed_dictionaries(
            {}, optional={"city": opt_text, "zipCode": opt_text})}),
        "hardFacts": st.fixed_dictionaries({}, optional={"facts": st.lists(st.fixed_dictionaries(
            {"type": st.sampled_from(["numberOfRooms", "numberOfBedrooms", "livingSpace",
                                      "plotSpace"]) | text},
            optional={"value": opt_text | st.integers(), "splitValue": opt_text}), max_size=5)}),
        "features": st.fixed_dictionaries({}, optional={
            "preview": elements,
            "details": st.fixed_dictionaries({}, optional={"categories": st.lists(
                st.fixed_dictionaries({}, optional={"elements": st.lists(
                    st.fixed_dictionaries({}, optional={"value": scalar}) | scalar, max_size=3)}),
                max_size=3)})
            | st.lists(st.fixed_dictionaries({}, optional={"items": elements | scalar,
                                                           "value": scalar}) | scalar, max_size=3),
        }),
        "energy": st.fixed_dictionaries({}, optional={"certificates": st.lists(
            st.fixed_dictionaries({}, optional={"features": st.lists(st.fixed_dictionaries(
                {}, optional={"type": st.sampled_from(["energyClassification",
                                                       "greenhouseGasClassification"]) | text,
                              "value": text}), max_size=3)}), max_size=2)}),
        "gallery": st.fixed_dictionaries({}, optional={"images": st.lists(st.fixed_dictionaries(
            {}, optional={"url": opt_text, "src": opt_text}), max_size=3)}),
    }),
})


@given(ufrn_classified)
@settings(max_examples=examples(50))
def test_any_well_typed_ufrn_blob_gives_a_valid_listing(found):
    blob = {"app_cldp": {"data": {"classified": found}}}
    html = ufrn_detail_html(blob)
    l = _parse_detail_html(html, DETAIL_URL)
    page = html.lower()
    readable = "captcha" not in page and "geetest" not in page and '");</script>' not in json.dumps(
        json.dumps(blob))[1:-1]
    if readable and (found["id"] or found.get("metadata", {}).get("legacyId")):
        assert isinstance(l, Listing)
    if l is not None:
        assert l.id and l.url == DETAIL_URL
        assert_valid_price(l)


# Every field `_parse_ufrn_detail` reads, each with a value of the type it reads: UFRN_BLOB
# without its element that is not an object, and the same with `details` in its older layout.
UFRN_EVERY_FIELD = classified()
UFRN_EVERY_FIELD["app_cldp"]["data"]["classified"]["sections"]["features"]["details"][
    "categories"][0]["elements"] = [{"value": "Jardin"}, {"value": "Piscine", "icon": "pool"}]
UFRN_OLDER_DETAILS = sections(features={"preview": [{"value": "Terrasse"}], "details": [
    {"title": "Intérieur", "items": [{"value": "Cave"}, {"icon": "digicode"}]},
    {"value": "Ascenseur"}]})
UFRN_DOCS = [UFRN_EVERY_FIELD, UFRN_OLDER_DETAILS]
UFRN_KEYS = sorted({k for doc in UFRN_DOCS for path in node_paths(doc) for k in path
                    if isinstance(k, str)})
CLASSIFIED = ("app_cldp", "data", "classified")
FEATURES = (*CLASSIFIED, "sections", "features")


def fits_in_the_page(blob: object) -> bool:
    """`ufrn_detail_html` writes the blob as a JS string, which the parser reads up to the
    first `");</script>`."""
    return '");</script>' not in json.dumps(json.dumps(blob))[1:-1]


@given(st.sampled_from(UFRN_DOCS).flatmap(lambda doc: changed_anywhere(doc, UFRN_KEYS))
       | json_values(UFRN_KEYS))
@settings(max_examples=examples(100))
def test_any_json_in_any_field_of_an_ufrn_blob_gives_a_valid_listing(blob):
    l = _parse_detail_html(ufrn_detail_html(blob), DETAIL_URL)
    assert l is None or isinstance(l, Listing)
    if l is not None:
        assert l.id and l.url == DETAIL_URL and all(isinstance(u, str) for u in l.images)
        assert_valid_price(l)


# Read through str(), whatever they hold.
UFRN_AS_TEXT = [
    (*CLASSIFIED, "id"), (*CLASSIFIED, "metadata", "legacyId"),
    *((*CLASSIFIED, "sections", "hardFacts", "facts", "*", k) for k in ("value", "splitValue")),
    *((*FEATURES, "preview", "*", k) for k in ("value", "icon")),
    *((*FEATURES, "details", "categories", "*", "elements", "*", k) for k in ("value", "icon")),
    *((*FEATURES, "details", "*", k) for k in ("value", "icon")),
    *((*FEATURES, "details", "*", "items", "*", k) for k in ("value", "icon")),
]
ufrn_wrong_types = st.sampled_from(UFRN_DOCS).flatmap(lambda doc: st.tuples(
    st.just(doc), a_wrong_type_somewhere(doc, keys=UFRN_KEYS, skip=UFRN_AS_TEXT,
                                         accept={(*FEATURES, "details"): {"object", "array"}})))


@given(ufrn_wrong_types)
@settings(max_examples=examples(200))
def test_an_ufrn_field_of_the_wrong_type_reads_as_if_it_were_absent(change):
    doc, (path, value) = change
    with_it = replaced(doc, path, value)
    assume(fits_in_the_page(with_it))
    assert _parse_ufrn_detail(ufrn_detail_html(with_it), DETAIL_URL) == _parse_ufrn_detail(
        ufrn_detail_html(removed(doc, path)), DETAIL_URL)


@given(st.text(max_size=3000) | st.text().map(nd_wrapped))
@settings(max_examples=examples(50))
def test_detail_never_raises_on_any_page(body):
    l = _parse_detail_html(padded(body), DETAIL_URL)
    assert l is None or isinstance(l, Listing)


# ==================================================================== backend

def test_seloger_refuses_the_web_unlocker_backend():
    with pytest.raises(ValueError, match="unlocker"):
        SelogerAdapter._normalize_backend("web_unlocker")
    assert SelogerAdapter._normalize_backend("residential") == "proxy"
    assert SelogerAdapter._normalize_backend(None) == "auto"
