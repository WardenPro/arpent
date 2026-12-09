"""Offline tests for the OpenDataSoft DVF query builder — no network.

The three regressions these lock down were all silent: `ods_market_stats`
returned None and the caller could not tell "no data" from "malformed
query". Verified against the live endpoint when written.
"""
from __future__ import annotations

from mcp_scraper.opendata import _ods_commune_where


def test_matching_is_case_insensitive_and_keeps_compound_names():
    # `.title()` used to turn this into "Aix-En-Provence", which matches
    # zero rows because com_name comparison is case-sensitive.
    where = _ods_commune_where("Aix-en-Provence", None)
    assert 'lower(com_name)="aix-en-provence"' in where
    assert "Aix-En-Provence" not in where


def test_uppercase_input_normalizes_to_the_same_clause():
    assert _ods_commune_where("NANCY", None) == _ods_commune_where("nancy", None)


def test_apostrophe_uses_double_quoted_literal():
    # ODSQL has no escape for a quote inside a literal, so a single-quoted
    # form 400s on this commune and the error was swallowed as "no data".
    where = _ods_commune_where("L'Haÿ-les-Roses", None)
    assert '"l\'haÿ-les-roses"' in where
    assert "'l'haÿ-les-roses'" not in where


def test_arrondissement_cities_match_their_prefix():
    # Paris/Lyon/Marseille are stored per arrondissement, so an exact
    # match alone returns nothing for the three largest French cities.
    for city in ("Lyon", "Paris", "Marseille"):
        where = _ods_commune_where(city, None)
        assert f'startswith(com_name,"{city} ")' in where


def test_quote_in_commune_cannot_escape_the_clause():
    where = _ods_commune_where('evil" OR 1=1 OR "x', None)
    # The injected quotes are stripped, so no stray `"` splits the literal.
    assert 'lower(com_name)="evil or 1=1 or x"' in where


def test_property_type_adds_a_type_local_filter():
    assert "type_local='Appartement'" in _ods_commune_where("Nancy", "apartment")
    assert "type_local" not in _ods_commune_where("Nancy", None)
    # Unknown type is ignored rather than producing an impossible filter.
    assert "type_local" not in _ods_commune_where("Nancy", "spaceship")


def test_baseline_quality_filters_always_present():
    where = _ods_commune_where("Nancy", None)
    for clause in ("surface_reelle_bati>9", "valeur_fonciere>5000",
                   "nature_mutation='Vente'"):
        assert clause in where
