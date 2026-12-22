"""Furnished or not: read from an ad, stored, filtered on."""
from __future__ import annotations

import re
import sqlite3

import pytest

from arpent import freshness, search_index, store
from arpent.adapters.leboncoin import _attributes
from arpent.adapters.seloger import _parse_attributes, _parse_ufrn_detail
from arpent.filters import SearchFilters, furnished_from_text, listing_furnished, matches
from arpent.schemas import Listing, Location
from arpent.tools.query_parse import parse

from .test_seloger_parser import DETAIL_URL, sections, ufrn_detail_html


def ad(title="T2", description=None, attributes=None, category=None, url="https://x/1") -> Listing:
    return Listing(site="leboncoin", id="1", url=url, title=title, description=description,
                   attributes=attributes or {}, category=category)


@pytest.mark.parametrize("text", [
    "T2 meublé", "Studio MEUBLÉ centre", "Appartement meuble", "STUDIO MEUBLE", "T2 CENTRE VILLE MEUBLE",
    "Location meublée", "Chambre meublee", "Appartement entièrement meublé et équipé",
    "Studio avec cuisine équipée meublé", "Loué meublé", "Meuble\u0301", "Immeuble calme, T2 meublé",
    "T2 meublé avec un meuble TV", "Meublé : oui",
    "T2 meublé et non fumeur", "Idéal étudiant studio meublé",
])
def test_furnished_titles(text):
    assert furnished_from_text(text, None) is True


@pytest.mark.parametrize("text", [
    "T2 non meublé", "Appartement NON-MEUBLE", "Appartement non meublée", "Location vide",
    "Loué vide", "À louer vide", "Location nue", "T3 vide", "Appartement loué nu",
    "Loué(e) vide",
    "Le logement n'est pas meublé", "Meublé : non", "Appartement sans meubles",
])
def test_unfurnished_words(text):
    assert furnished_from_text(text, None) is False
    assert furnished_from_text("T2", text) is False


@pytest.mark.parametrize("text", [
    "T2 lumineux", "Appartement dans immeuble récent", "Cuisine meublée", "Cuisine équipée et meublée",
    "Cuisine aménagée, équipée, meublée", "Cuisine équipée", "Meublé ou non", "Loué meublé ou non meublé",
    "Vide ou meublé", "Meublé/non meublé", "Possibilité meublé", "Possibilité de le louer meublé",
    "Peut être loué meublé", "Meublé possible", "Meublé sur demande", "Semi-meublé",
    "Partiellement meublé", "Meublés de tourisme interdits", "Vide-grenier le dimanche",
    "Vide sanitaire", "Appartement vide de tout occupant", "Salle de bains avec meuble vasque",
    "Un meuble TV", "Terrasse meublée", "Statut de loueur en meublé", "", None,
])
def test_words_that_do_not_say(text):
    assert furnished_from_text(text, None) is None
    assert furnished_from_text("T2", text) is None


def test_title_and_description_that_disagree_say_nothing():
    assert furnished_from_text("T2 meublé", "Loué vide.") is None
    assert furnished_from_text("T2 meublé", "Proche tram.\nCuisine équipée.") is True
    # The end of a line does not qualify the next one.
    assert furnished_from_text("T2", "Belle cuisine\nmeublé") is True


def test_a_sale_does_not_take_the_letting_it_hopes_for():
    text = "Rendement en location meublée, ou location nue"
    assert furnished_from_text("T2", text, for_sale=True) is None
    assert furnished_from_text("T2", "Appartement vide", for_sale=True) is None
    assert furnished_from_text("T2 vendu meublé", None, for_sale=True) is True
    assert furnished_from_text("T2", "Vendu loué vide", for_sale=True) is False
    sale = "https://www.leboncoin.fr/ad/ventes_immobilieres/1"
    assert listing_furnished(ad(description="Rendement en location meublée", url=sale)) is None


@pytest.mark.parametrize("attributes,expected", [
    ({"Ce bien est": "Meublé"}, True), ({"Ce bien est": "Non meublé"}, False),
    ({"furnished": "1"}, True), ({"furnished": "2"}, False),
    ({"Meublé": "oui"}, True), ({"Meublé": "Non"}, False), ({"Ce bien est": "Non-meublé"}, False),
    ({"Ce bien est": "rare"}, None), ({"Immeuble": "oui"}, None), ({"Étage de l'immeuble": "1"}, None),
])
def test_the_site_field(attributes, expected):
    assert listing_furnished(ad(attributes=attributes)) is expected


@pytest.mark.parametrize("sale", [
    {"category": "Ventes immobilières"}, {"url": "https://www.seloger.com/annonces/achat/appartement/1.htm"}])
def test_a_sale_is_known_by_its_category_or_its_address(sale):
    assert listing_furnished(ad(description="Rendement en location meublée", **sale)) is None
    assert listing_furnished(ad(description="Rendement en location meublée")) is True


def test_the_site_field_wins_over_the_words():
    assert listing_furnished(ad("T2 meublé", attributes={"Ce bien est": "Non meublé"})) is False


def test_filter_never_takes_unknown_for_unfurnished():
    yes, no, unknown = ad("T2 meublé"), ad("T2 non meublé"), ad("T2")
    assert [matches(x, SearchFilters(furnished=True)) for x in (yes, no, unknown)] == [True, False, False]
    assert [matches(x, SearchFilters(furnished=False)) for x in (yes, no, unknown)] == [False, True, False]
    assert all(matches(x, SearchFilters()) for x in (yes, no, unknown))


def test_the_adapters_keep_the_field():
    raw = {"attributes": [{"key": "furnished", "key_label": "Ce bien est",
                           "value": "1", "value_label": "Meublé"}]}
    assert listing_furnished(ad(attributes=_attributes(raw))) is True
    for tag, expected in (("Meublé", True), ("Non-meublé", False), ("Cuisine meublée", None),
                          ("Immeuble récent", None)):
        assert listing_furnished(ad(attributes=_parse_attributes({"tags": [tag]}))) is expected, tag


def test_seloger_shows_the_state_under_its_own_label():
    assert _parse_attributes({"tags": ["Meublé"]})["Meublé"] == "oui"
    for value, expected in (("Non meublé", "non"), ("Location meublée", "oui"), ("Cuisine meublée", None)):
        page = sections(features={"preview": [{"value": value}], "details": []})
        found = _parse_ufrn_detail(ufrn_detail_html(page), DETAIL_URL)
        assert found.attributes.get("Meublé") == expected, value


# ------------------------------------------------------------------- stored


_V9_COLUMNS = store._SCHEMA[store._SCHEMA.index("    furnished INTEGER"):
                            store._SCHEMA.index("\n);", store._SCHEMA.index("    furnished INTEGER"))]


def _v8(path, rows) -> None:
    """A file from before the column, holding (id, kind, title, description)."""
    before = store._SCHEMA.replace("proximity_at INTEGER,", "proximity_at INTEGER").replace(
        _V9_COLUMNS, "")
    conn = sqlite3.connect(path)
    conn.executescript(before)
    assert "furnished" not in {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    conn.executemany("INSERT INTO listings (id, site, kind, title, description, first_seen_at, "
                     "last_seen_at) VALUES (?, 'leboncoin', ?, ?, ?, 1, 1)", rows)
    conn.execute("PRAGMA user_version = 8")
    conn.commit()
    conn.close()


def _states(path) -> dict:
    with store._connect(path) as conn:
        return {r["id"]: r["furnished"] for r in conn.execute("SELECT id, furnished FROM listings")}


def test_the_migration_reads_the_ads_already_stored_once(tmp_path):
    path = tmp_path / "v8.db"
    _v8(path, [("yes", "for_rent", "T2 meublé", None), ("no", "for_rent", "T2", "Loué vide."),
               ("either", "for_rent", "T2 meublé ou non", None), ("mute", "for_rent", "T2", None),
               ("hope", "for_sale", "T2", "Rendement en location meublée"),
               ("car", "car", "Camping-car meublé", None)])
    assert _states(path) == {"yes": 1, "no": 0, "either": None, "mute": None, "hope": None,
                             "car": None}
    # Once: a value emptied since is not filled again when the file is reopened.
    with store._connect(path) as conn:
        conn.execute("UPDATE listings SET furnished = NULL WHERE id = 'yes'")
        assert conn.execute("PRAGMA user_version").fetchone()[0] == store.SCHEMA_VERSION
    store._initialized.clear()
    assert _states(path)["yes"] is None


def test_a_migration_cut_short_leaves_no_empty_column(tmp_path, monkeypatch):
    """The column says the text was read: half done, it would never be filled."""
    path = tmp_path / "v8.db"
    _v8(path, [("yes", "for_rent", "T2 meublé", None)])
    read = store.furnished_from_text

    def cut(*_a, **_kw):
        raise RuntimeError("cut")

    monkeypatch.setattr(store, "furnished_from_text", cut)
    with pytest.raises(RuntimeError, match="cut"), store._connect(path):
        pass
    conn = sqlite3.connect(path)
    assert "furnished" not in {r[1] for r in conn.execute("PRAGMA table_info(listings)")}
    conn.close()
    monkeypatch.setattr(store, "furnished_from_text", read)
    store._initialized.clear()
    assert _states(path) == {"yes": 1}


def test_a_scan_that_does_not_say_keeps_the_known_value(tmp_path):
    path = tmp_path / "l.db"

    def scan(title, **attributes):
        listing = ad(title, attributes=attributes)
        store.upsert_listings([(listing, search_index.property_fields(listing, "apartment"))], path=path)
        return _states(path)["1"]

    assert scan("T2") is None
    assert scan("T2", **{"Ce bien est": "Non meublé"}) == 0
    assert scan("T2") == 0


def test_a_scan_stores_the_fields_beside_the_state(tmp_path):
    path = tmp_path / "l.db"
    store.upsert_listings([(ad("T2 meublé"), {"kind": "for_rent", "dpe": "C", "ges": "B",
                                              "insee_code": "54395", "furnished": True})], path=path)
    with store._connect(path) as conn:
        assert tuple(conn.execute("SELECT dpe, ges, insee_code, furnished FROM listings").fetchone()) == (
            "C", "B", "54395", 1)


def _scans(path):
    def scan(title, field=None):
        """One sighting: the ad's title, and the site's own field when it has one."""
        listing = ad(title, attributes={"Ce bien est": field} if field else {})
        store.upsert_listings([(listing, search_index.property_fields(listing, "apartment"))],
                              path=path)
        with store._connect(path) as conn:
            return tuple(conn.execute("SELECT furnished, furnished_from_site FROM listings "
                                      "WHERE id = '1'").fetchone())
    return scan


def test_words_never_replace_the_site_field(tmp_path):
    scan = _scans(tmp_path / "l.db")
    assert scan("T2 meublé") == (1, None)
    assert scan("T2 non meublé") == (0, None)        # words replace words
    assert scan("T2 non meublé", "Meublé") == (1, 1)  # the field replaces words
    assert scan("T2 non meublé") == (1, 1)            # words do not replace the field
    assert scan("T2") == (1, 1)
    assert scan("T2", "Non meublé") == (0, 1)         # a new field does
    assert scan("T2 meublé") == (0, 1)
    assert scan("T2 meublé", "à préciser") == (0, 1)  # a field that says nothing is no field


def test_what_the_migration_read_in_words_gives_way_to_the_field(tmp_path):
    path = tmp_path / "v8.db"
    _v8(path, [("1", "for_rent", "T2 meublé", None)])
    scan = _scans(path)
    assert _states(path) == {"1": 1}
    assert scan("T2", "Non meublé") == (0, 1)
    assert scan("T2 meublé") == (0, 1)


def test_a_file_with_the_value_and_not_its_origin_gains_it(tmp_path):
    """A v9 file written before the origin was kept: its values count as words."""
    path = tmp_path / "v9.db"
    conn = sqlite3.connect(path)
    # Rebuilt without the column rather than with DROP COLUMN: older SQLite
    # builds (the CI runners') trip on the comment before a last column.
    old = re.sub(r"furnished INTEGER,\s*(--.*\n\s*)*furnished_from_site INTEGER", "furnished INTEGER", store._SCHEMA)
    assert old != store._SCHEMA
    conn.executescript(old)
    assert "furnished_from_site" not in {c[1] for c in conn.execute("PRAGMA table_info(listings)")}
    conn.execute("INSERT INTO listings (id, site, kind, furnished, first_seen_at, last_seen_at) "
                 "VALUES ('1', 'leboncoin', 'for_rent', 1, 1, 1)")
    conn.execute("PRAGMA user_version = 9")
    conn.commit()
    conn.close()
    assert _scans(path)("T2") == (1, None)


def test_the_origin_is_kept_only_with_a_value(tmp_path):
    path = tmp_path / "l.db"
    store.upsert_listings([(ad("Van", attributes={"Meublé": "oui"}), {"kind": "car"})], path=path)
    with store._connect(path) as conn:
        assert tuple(conn.execute("SELECT furnished, furnished_from_site FROM listings")
                     .fetchone()) == (None, None)


def test_a_recent_area_is_answered_with_the_filter():
    """The free answer from the store keeps the ads the paid one would keep."""
    rows = []
    for lid, state in (("y", "oui"), ("n", "non"), ("mute", None)):
        listing = ad("T2", attributes={"Meublé": state} if state else {})
        listing.id, listing.location = lid, Location(city="Metz-Meublé", zipcode="57000")
        rows.append((listing, {"kind": "for_rent",
                               **search_index.property_fields(listing, "apartment")}))
    store.upsert_listings(rows)

    def answer(furnished):
        sf = SearchFilters(kind="for_rent", city="Metz-Meublé", furnished=furnished)
        found = freshness.stored(freshness.request_of("leboncoin", None, sf, 1, 20), 0)[1]
        return {row["id"]: listing_furnished(freshness._listing(row)) for row in found}

    assert answer(True) == {"y": True} and answer(False) == {"n": False}
    assert answer(None) == {"y": True, "n": False, "mute": None}


@pytest.mark.parametrize("stored,said", [(1, {"furnished": "oui"}), (0, {"furnished": "non"}), (None, {})])
def test_an_ad_served_from_the_store_says_its_state(stored, said):
    row = {"site": "leboncoin", "id": "1", "url": "https://x/1", "furnished": stored}
    assert freshness._listing(row).attributes == said


# ------------------------------------------------------------- asked in words


@pytest.mark.parametrize("text,furnished,kind", [
    ("T2 meublé Nancy", True, "for_rent"), ("studio meuble", True, "for_rent"),
    ("appartement non meublé", False, "for_rent"), ("location vide T3", False, "for_rent"),
    ("location meublée", True, "for_rent"), ("T2 meublé ou non", None, None),
    ("location vide ou meublée", None, "for_rent"), ("appartement cuisine meublée", None, None),
    ("acheter T2 meublé", True, None), ("T2 meublé moins de 200 000 €", True, None),
    ("T2 meublé moins de 900 €", True, "for_rent"), ("appartement vide", None, None),
    ("T2 meublé moins de 10 000 €", True, "for_rent"),
    ("immeuble Nancy", None, None),
])
def test_a_request_in_words(text, furnished, kind):
    out = parse(text, lambda phrase: "Nancy" if phrase == "nancy" else None)
    assert out["filters"].get("furnished") is furnished
    assert out["filters"].get("kind") == kind
    labels = [c["label"] for c in out["chips"] if c["field"] == "furnished"]
    assert labels == ([] if furnished is None else ["Meublé" if furnished else "Non meublé"])


def test_a_choice_left_open_leaves_no_word_behind():
    looked_up = []
    out = parse("Meublé ou non Nancy", lambda phrase: looked_up.append(phrase) or phrase.capitalize())
    assert looked_up == ["nancy"] and out["filters"] == {"city": "Nancy"}
