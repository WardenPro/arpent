"""Offline tests for the ranking model.

The anchor tests are the two listings that topped the live run before this
module existed: a 126 m² flat at 397 €/m² and a 400 000 km car at 300 €,
both reported as ~85% under market with `confidence: high`.
"""
from __future__ import annotations

import pytest

from arpent import scoring as S

# A plausible Nancy apartment cohort in €/m², median ~2500.
NANCY = [1900, 2050, 2200, 2300, 2400, 2450, 2500, 2550, 2600, 2700,
         2800, 2900, 3050, 3200, 3400]


# ---------------------------------------------------------------- statistics

def test_mad_of_constant_cohort_is_zero():
    assert S.mad([100.0] * 5) == 0.0


def test_mad_ignores_a_single_extreme_value():
    """The point of MAD over stdev: one outlier must not inflate the scale."""
    base = [100, 101, 102, 103, 104]
    assert S.mad(base) == S.mad(base + [100_000]) or \
        abs(S.mad(base) - S.mad(base + [100_000])) <= 1.0


def test_robust_z_is_positive_below_the_median():
    assert S.robust_z(2000, NANCY) > 0


def test_robust_z_is_negative_above_the_median():
    assert S.robust_z(3000, NANCY) < 0


def test_robust_z_is_zero_at_the_median():
    assert S.robust_z(S.median(NANCY), NANCY) == pytest.approx(0.0)


def test_robust_z_needs_a_real_cohort():
    assert S.robust_z(100, [200, 300]) is None
    assert S.robust_z(100, []) is None


def test_robust_z_survives_a_degenerate_cohort():
    """An all-identical cohort has MAD 0 — must not divide by zero."""
    z = S.robust_z(900, [1000.0] * 6)
    assert z is not None and 0 < z < 20


def test_robust_z_rejects_a_nonsense_median():
    assert S.robust_z(10, [0, 0, 0, 0]) is None


def test_dispersed_market_needs_a_bigger_gap_for_the_same_z():
    """The whole reason for MAD: the bar scales with local dispersion."""
    tight = [2400, 2450, 2500, 2550, 2600]
    loose = [1500, 2000, 2500, 3000, 3500]
    assert S.robust_z(2000, tight) > S.robust_z(2000, loose)


# --------------------------------------------------------------- implausible

def test_moderate_discount_is_not_damped():
    assert S.implausibility_damping(2.5) == 1.0


def test_absurd_discount_is_crushed():
    assert S.implausibility_damping(12.0) == S.IMPLAUSIBLE_FLOOR


def test_damping_is_monotonic():
    zs = [3.0, 4.0, 5.0, 6.0, 7.0, 9.0]
    damps = [S.implausibility_damping(z) for z in zs]
    assert damps == sorted(damps, reverse=True)


# ------------------------------------------------------------ immo penalties

@pytest.mark.parametrize("text,flag", [
    ("Appartement vendu en viager occupé", "viager"),
    ("Vente en nue-propriété, usufruit 15 ans", "nue_propriete"),
    ("Bien vendu par adjudication au tribunal", "adjudication"),
    ("Sortie d'indivision, urgent", "indivision"),
    ("Appartement loué, locataire en place", "occupe_loue"),
    ("Immeuble de rapport 6 lots", "immeuble_rapport"),
    ("Maison à réhabiliter, gros travaux", "travaux_lourds"),
    ("T3 lumineux, travaux à prévoir", "travaux"),
    ("Terrain constructible 600 m2", "terrain_seul"),
    ("Mobil-home 3 chambres sur camping 4 étoiles", "residence_loisirs"),
    ("Chalet de loisirs en résidence de tourisme", "residence_loisirs"),
    ("Local commercial 80 m2 avec bail commercial", "local_commercial"),
    ("Vente fonds de commerce restaurant", "local_commercial"),
])
def test_immo_flags_are_detected(text, flag):
    flags = {p.flag for p in S.text_penalties(text, S.IMMO_RULES)}
    assert flag in flags, flags


def test_ordinary_listing_trips_nothing():
    text = "Bel appartement T3 de 65 m2 avec balcon, proche tramway, cuisine équipée"
    assert S.text_penalties(text, S.IMMO_RULES) == []


@pytest.mark.parametrize("text, expected", [
    ("VIAGER libre", "Viager"),
    ("vente aux enchères puis vente en VIAGER", "Viager"),
    ("VİAGER", "Viager"),
    ("vıager", "Viager"),
    ("UſUFRUIT conservé", "Nue-propriété"),
    ("Vente À TERME", "Vente à terme"),
    ("Paiement ÉCHELONNÉ", "Vente à terme"),
    ("NUE-PROPRIÉTÉ", "Nue-propriété"),
    ("ENCHÈRES publiques", "Vente aux enchères"),
    ("licitation", "Vente aux enchères"),
    ("vente viagère, sollicitation", None),
    ("appartement avec terrasse", None),
])
def test_sale_warning_keeps_unicode_boundaries_and_rule_priority(text, expected):
    assert S.sale_warning({"kind": "for_sale", "title": "Lot", "description": text}) == expected


def test_common_sale_skips_the_full_regexes_but_case_exceptions_still_reach_them(monkeypatch):
    from unittest.mock import Mock

    pattern, label = S.SPECIAL_SALES[0]
    guard = Mock(wraps=pattern)
    monkeypatch.setattr(S, "SPECIAL_SALES", [(guard, label)])
    row = {"kind": "for_sale", "title": "Appartement T3, EXCLUSIVITÉ"}
    assert S.sale_warning(row) is None
    guard.search.assert_not_called()
    assert S.sale_warning({**row, "description": "VİAGER occupé ı ſ"}) == "Viager"
    guard.search.assert_called_once()


def test_symbolic_sale_price_has_a_one_euro_threshold():
    assert S.sale_warning({"kind": "for_sale", "price": 1}) == "Prix symbolique"
    assert S.sale_warning({"kind": "for_sale", "price": 2}) is None
    assert S.sale_warning({"kind": "for_rent", "price": 1}) is None


def test_viager_is_punished_far_harder_than_travaux():
    """User's rule: travaux is an actionable discount, viager never is."""
    viager = S.combine_penalties(S.text_penalties("vendu en viager", S.IMMO_RULES))
    travaux = S.combine_penalties(S.text_penalties("travaux à prévoir", S.IMMO_RULES))
    assert viager < 0.05
    assert travaux > 0.85
    assert travaux / viager > 20


def test_penalties_compound():
    both = S.text_penalties("viager occupé, travaux à prévoir", S.IMMO_RULES)
    assert {p.flag for p in both} == {"viager", "occupe_loue", "travaux"}
    assert S.combine_penalties(both) < 0.03


def test_penalty_reason_quotes_the_matched_text():
    p = S.text_penalties("Superbe bien en nue-propriété", S.IMMO_RULES)[0]
    assert "nue-propriété" in p.reason.lower()


def test_flagged_listing_is_demoted_not_removed():
    """Penalties never zero a score — the listing must stay rankable."""
    assert S.combine_penalties(S.text_penalties("viager", S.IMMO_RULES)) > 0


def test_apartment_with_a_parking_is_not_flagged_as_a_parking():
    text = "Appartement T4 avec parking et cave en sous-sol"
    flags = {p.flag for p in S.text_penalties(text, S.IMMO_RULES)}
    assert "parking_cave" not in flags


def test_a_parking_listing_is_flagged():
    flags = {p.flag for p in S.text_penalties("Parking à vendre centre-ville", S.IMMO_RULES)}
    assert "parking_cave" in flags


# ------------------------------------------------------------- car penalties

@pytest.mark.parametrize("text,flag", [
    ("Vends 206 pour pièces, moteur HS", "epave_pieces"),
    ("Véhicule accidenté, carte grise barrée", "accidente"),
    ("Clio sans contrôle technique", "sans_ct"),
    ("Golf pour export uniquement", "export"),
    ("308 distribution à faire, voyant moteur", "moteur_travaux"),
])
def test_car_flags_are_detected(text, flag):
    assert flag in {p.flag for p in S.text_penalties(text, S.CAR_RULES)}


def test_clean_car_listing_trips_nothing():
    text = "Peugeot 308 1.6 HDI, entretien suivi, CT OK, 2 clés, non fumeur"
    assert S.text_penalties(text, S.CAR_RULES) == []


def test_scrap_car_is_crushed():
    assert S.combine_penalties(S.text_penalties("épave pour pièces", S.CAR_RULES)) < 0.05


# --------------------------------------------------------- denied mentions

_TABLES = {"immo": S.IMMO_RULES, "land": S.LAND_RULES, "parking": S.PARKING_RULES, "car": S.CAR_RULES}


def _flags(table, text):
    return {p.flag for p in S.text_penalties(text, _TABLES[table])}


@pytest.mark.parametrize("table, text", [
    ("car", "Clio 4 non accidentée"),
    ("car", "Clio 4 non-accidentée"),
    ("car", "Clio 4 jamais accidentée"),
    ("car", "Elle n'a jamais été accidentée, ni sinistrée"),
    ("car", "Aucun sinistre, pas de procédure VGE"),
    ("car", "Véhicule accidenté : non"),
    ("car", "Accidenté(e) : Non\nCT OK"),
    ("car", "208, clim HS"),
    ("car", "208, clim auto HS"),
    ("car", "Clio 4, la clim est HS"),
    ("car", "Golf 5, vitre avant droite HS, autoradio (HS)"),
    ("car", "Compresseur de clim HS et capteur moteur HS"),
    ("car", "MG HS 1.5 T-GDI Luxury"),
    ("car", "Ce n'est pas une épave"),
    ("car", "Aucun voyant moteur, pas de distribution à prévoir"),
    ("car", "Joint de culasse refait, boîte à gants réfrigérée"),
    ("immo", "T3, proche commerces et bureaux"),
    ("immo", "T3 proche des écoles, commerces, bureaux et du tram"),
    ("immo", "T3 à 5 min de la gare et des bureaux"),
    ("immo", "Commerces et bureaux à proximité."),
    ("immo", "Maison de 4 chambres, 2 bureaux"),
    ("immo", "Maison à côté d'un camping"),
    ("immo", "T2 neuf, jamais loué"),
    ("immo", "T2 non loué"),
    ("immo", "T2 qui n'a jamais été loué ni occupé"),
    ("immo", "T2 qui n'est plus loué"),
    ("immo", "T2, pas de locataire en place, sans bail en cours"),
    ("immo", "T2, peut être loué 600 €"),
    ("immo", "T3, aucun travaux à prévoir"),
    ("immo", "T3, sans travaux à prévoir"),
    ("immo", "T3, pas de gros travaux à prévoir"),
    ("immo", "T3, rien à rénover"),
    ("immo", "T3, gros travaux déjà effectués"),
    ("immo", "Ni viager, ni indivision, ni usufruit"),
    ("immo", "Vente classique, pas de vente à terme, pas de paiement échelonné"),
    ("immo", "Pas une vente aux enchères"),
    ("immo", "Viager : non"),
    ("parking", "Box non loué, hors indivision"),
    ("land", "Parcelle hors zone inondable"),
    ("land", "Parcelle non inondable"),
    ("land", "Parcelle non située en zone inondable, hors PPRI"),
    ("land", "Parcelle pas de servitude"),
    ("land", "Parcelle sans servitude ni droit de passage"),
    ("land", "Parcelle libre de toute servitude"),
    ("land", "Servitude : aucune"),
    ("land", "Parcelle hors zone agricole, en lisière de bois"),
    ("land", "Aucun assainissement à prévoir"),
    ("land", "Sans assainissement à prévoir"),
    ("immo", "T3 occupé par le vendeur, libre à la vente"),
    ("immo", "T3 actuellement occupé par le vendeur, vendu libre"),
    ("immo", "T3 libre à l'acte (actuellement occupé par le vendeur)"),
    ("immo", "T3 occupé par le propriétaire mais libre sous 3 mois"),
    ("land", "Parcelle avec abri en bois"),
    ("land", "Parcelle avec abri de jardin en bois"),
    ("land", "Parcelle avec chalet bois"),
    ("land", "Parcelle pour maison ossature bois"),
    ("land", "Parcelle en zone a urbaniser"),
    ("land", "Parcelle en ZONE A BATIR"),
    ("car", "308, pièces détachées neuves"),
    ("car", "308, facture des pièces détachées"),
    ("car", "308, factures de toutes les pièces détachées"),
])
def test_a_denied_or_neighbouring_mention_costs_nothing(table, text):
    assert S.text_penalties(text, _TABLES[table]) == []


@pytest.mark.parametrize("table, text, flag", [
    ("car", "Clio 4 VGE réparable", "accidente"),
    ("car", "Clio 4 en procédure VGE", "accidente"),
    ("car", "Clio 4 accidentée", "accidente"),
    ("car", "Clio 4 non roulante, accidentée", "accidente"),
    ("car", "Moteur jamais accidenté. Vendu accidenté à l'arrière", "accidente"),
    ("car", "Non fumeur, accidentée", "accidente"),
    ("car", "Ascenseur : non\nAccidentée", "accidente"),
    ("car", "Golf 2.0 accidentée", "accidente"),
    ("car", "Moteur HS", "epave_pieces"),
    ("car", "Véhicule HS", "epave_pieces"),
    ("car", "206 HDI HS", "epave_pieces"),
    ("car", "Renault Espace HS", "epave_pieces"),
    ("car", "Clim HS, moteur HS", "epave_pieces"),
    ("car", "Clim et moteur HS", "epave_pieces"),
    ("car", "Autoradio HS, vendue pour pièces", "epave_pieces"),
    ("car", "Boîte de vitesses HS", "epave_pieces"),
    ("car", "Pas de clé, ne démarre pas", "epave_pieces"),
    ("car", "Ne roule plus", "epave_pieces"),
    ("car", "Non accidentée mais non roulant", "sans_ct"),
    ("car", "Vendue sans CT", "sans_ct"),
    ("car", "CT non fait", "sans_ct"),
    ("car", "Turbo HS", "moteur_travaux"),
    ("car", "Boîte à refaire", "moteur_travaux"),
    ("car", "Joint de culasse à changer", "moteur_travaux"),
    ("immo", "Loué, bail en cours", "occupe_loue"),
    ("immo", "Bien non meublé, loué", "occupe_loue"),
    ("immo", "Ascenseur : non\nLoué 600 €", "occupe_loue"),
    ("immo", "Parking non loué, appartement loué", "occupe_loue"),
    ("immo", "Bureaux 80 m², proche commerces", "local_commercial"),
    ("immo", "Proche gare, plateau de bureaux", "local_commercial"),
    ("immo", "Proche commerces, bureaux de 120 m²", "local_commercial"),
    ("immo", "Proche gare et local commercial au rez-de-chaussée", "local_commercial"),
    ("immo", "Bureaux à proximité de la gare", "local_commercial"),
    ("immo", "À rénover entièrement", "travaux_lourds"),
    ("immo", "Gros travaux à prévoir", "travaux_lourds"),
    ("immo", "Pas mal de travaux à prévoir", "travaux"),
    ("immo", "Sans vis-à-vis, travaux à prévoir", "travaux"),
    ("immo", "Pas de charges. Viager occupé", "viager"),
    ("immo", "Mobil-home proche plage", "residence_loisirs"),
    ("land", "Terrain non constructible", "non_constructible"),
    ("land", "Proche de Nancy, parcelle de bois", "non_constructible"),
    ("land", "Terrain non viabilisé", "non_viabilise"),
    ("land", "Sans assainissement", "non_viabilise"),
    ("land", "Hors réseaux", "non_viabilise"),
    ("land", "Non constructible, zone inondable", "zone_inondable"),
    ("land", "Sans vis-à-vis, servitude de passage", "servitude"),
    ("immo", "Viager occupé", "viager"),
    ("immo", "Viager libre à la vente", "viager"),
    ("immo", "Viager, vendu occupé par le vendeur, libre à la vente", "viager"),
    ("immo", "Vendu occupé par le vendeur", "viager"),
    ("immo", "Occupé par le vendeur, libre au décès", "viager"),
    ("immo", "Occupé par le vendeur, non libre à la vente", "viager"),
    ("immo", "Bouquet et rente", "viager"),
    ("immo", "Studio 1 occupé par le vendeur, libre à la vente. Studio 2 loué", "occupe_loue"),
    ("land", "Bois de 2 ha", "non_constructible"),
    ("land", "Parcelle de bois", "non_constructible"),
    ("land", "Cabane sur parcelle en bois", "non_constructible"),
    ("land", "Chalet et bois", "non_constructible"),
    ("land", "Abri en bois, parcelle de bois", "non_constructible"),
    ("land", "Parcelle en zone A", "non_constructible"),
    ("land", "Parcelle en zone N", "non_constructible"),
    ("land", "Parcelle en zone agricole", "non_constructible"),
    ("land", "Terrain non-constructible", "non_constructible"),
    ("land", "Terrain non-viabilisé", "non_viabilise"),
    ("car", "Véhicule non-roulant", "sans_ct"),
    ("car", "Vendu pour pièces", "epave_pieces"),
    ("car", "Vendu pour pièces détachées", "epave_pieces"),
    ("car", "Vendu en pièces détachées", "epave_pieces"),
    ("car", "Pièces détachées neuves, vendu pour pièces", "epave_pieces"),
])
def test_a_real_mention_keeps_its_penalty(table, text, flag):
    assert flag in _flags(table, text)


def test_a_rule_may_open_with_a_negation_of_its_own():
    assert _flags("car", "Clio non accidentée, sans CT, ne démarre pas") == {"epave_pieces", "sans_ct"}
    assert _flags("land", "Non viabilisé non constructible") == {"non_constructible", "non_viabilise"}


def test_the_reason_quotes_the_real_mention_not_the_denied_one():
    p, = S.text_penalties("Pas de locataire en place… bail en cours", S.PARKING_RULES)
    assert "bail en cours" in p.reason


def test_no_rule_pattern_holds_a_look_alike_letter():
    """A Cyrillic « е » in « vge » once let every wrecked « VGE » car through."""
    import unicodedata

    rules = [r for rules in _TABLES.values() for r in rules]
    patterns = [p.pattern for r in rules for p in (r.pattern, r.unless) if p]
    for pattern in [*patterns, S.BUYER_TITLE.pattern, S.NEGATION, S.ANSWERED_NO, S.OWNER_LEAVES]:
        foreign = {ch for ch in pattern if ch.isalpha() and "LATIN" not in unicodedata.name(ch)}
        assert not foreign, pattern


@pytest.mark.parametrize("text, expected", [
    ("Pas de viager", None),
    ("Vente classique, ni viager ni nue-propriété", None),
    ("Viager : non.", None),
    ("Aucun usufruit, libre de tout démembrement", None),
    ("Vendu hors vente aux enchères", None),
    ("Ce n'est plus un viager", None),
    ("Pas de viager. Vente à terme", "Vente à terme"),
    ("Pas de viager sur le lot 1, lot 2 en viager", "Viager"),
    ("Ascenseur : non\nViager occupé", "Viager"),
    ("Sans ascenseur, viager", "Viager"),
    ("T3 occupé par le vendeur, libre à la vente", None),
    ("T3 libre à l'acte, actuellement occupé par le vendeur", None),
    ("Viager, occupé par le vendeur, libre à la vente", "Viager"),
    ("Vendu occupé par le vendeur", "Viager"),
    ("Occupé par le vendeur, libre au décès", "Viager"),
    ("Occupé par le vendeur, libre à la vente. Bouquet et rente", "Viager"),
    ("Viager occupé", "Viager"),
])
def test_a_denied_special_sale_is_an_ordinary_sale_in_python_and_in_sql(text, expected, monkeypatch):
    """The SQL medians and the card must agree on which prices compare, whether the
    store has read the words, has not, or read them with other rules."""
    import duckdb

    from arpent.web import data

    row = {"kind": "for_sale", "price": 90_000, "title": "Lot", "description": text}
    assert S.sale_warning(row) == expected
    mark = S.sale_mark("Lot", text)
    assert mark == f"{S.SALE_RULES}:{0 if expected is None else 1}"

    def ask(sql, sale_read):
        return duckdb.execute(
            f"SELECT {sql} FROM (SELECT 'for_sale' AS kind, 90000 AS price, 'Lot' AS title, "
            "? AS description, ?::VARCHAR AS sale_read)", [text, sale_read]).fetchone()[0]

    ordinary = expected is None
    assert ask(data.STORED_COMPARABLE, mark) is ordinary
    for migrated in (True, False):
        monkeypatch.setattr(data, "has_listing_column", lambda name, there=migrated: there)
        for sale_read in (mark, None, "00000000:0", "00000000:1"):
            assert ask(data.comparable_sql(), sale_read) is ordinary, (migrated, sale_read)
    assert [ask(data.UNREAD_SALE, r) for r in (mark, None, "00000000:1")] == [False, True, True]


def test_an_ad_repeating_a_denied_mention_stays_linear():
    """Counted, not timed: each mention reads a bounded context, once."""
    from unittest.mock import Mock

    guard = Mock(wraps=S.SPECIAL_SALES[0][0])
    assert S._mention(guard, "pas de viager, " * 500) is None
    assert guard.search.call_count == 501


# ------------------------------------------------------------ comparability

def test_typical_value_fits_the_cohort():
    surfaces = [55, 60, 62, 65, 68, 70, 75]
    assert S.dimension_fit(64, surfaces, min_tolerance=5) > 0.8


def test_outlying_value_does_not_fit():
    surfaces = [55, 60, 62, 65, 68, 70, 75]
    assert S.dimension_fit(200, surfaces, min_tolerance=5) < 0.05


def test_unknown_value_is_neutral():
    assert S.dimension_fit(None, [1, 2, 3, 4, 5], min_tolerance=1) == 0.5


def test_fit_needs_a_cohort():
    assert S.dimension_fit(10, [1], min_tolerance=1) == 0.5


def test_comparability_is_dragged_down_by_its_worst_dimension():
    """Geometric mean: one incomparable dimension is not averaged away."""
    assert S.comparability([1.0, 1.0, 0.01]) < 0.25


def test_comparability_of_a_good_match_stays_high():
    assert S.comparability([0.9, 0.85, 0.95]) > 0.85


# --------------------------------------------------------------- confidence

def test_large_tight_comparable_cohort_is_high_confidence():
    raw, label = S.confidence(
        cohort_size=40, cohort_values=[2400, 2450, 2500, 2550, 2600] * 8,
        comparability_score=0.9,
    )
    assert label == "high" and raw > 0.55


def test_tiny_cohort_is_never_high_confidence():
    _, label = S.confidence(
        cohort_size=4, cohort_values=[2400, 2500, 2600, 2500],
        comparability_score=1.0,
    )
    assert label != "high"


def test_wildly_dispersed_cohort_is_not_high_confidence():
    raw, label = S.confidence(
        cohort_size=60, cohort_values=[500, 1500, 2500, 4000, 8000] * 12,
        comparability_score=1.0,
    )
    assert label != "high", raw


def test_incomparable_candidate_is_not_high_confidence():
    """THE regression: a big cohort used to be enough for `high` on its own."""
    raw, label = S.confidence(
        cohort_size=200, cohort_values=[2400, 2450, 2500, 2550, 2600] * 40,
        comparability_score=0.05,
    )
    assert label == "low", raw


# ------------------------------------------------------------- final ranking

def test_score_is_zero_at_or_above_the_median():
    assert S.final_score(z=0.0, confidence_raw=1.0, penalty_factor=1.0) == 0.0
    assert S.final_score(z=-2.0, confidence_raw=1.0, penalty_factor=1.0) == 0.0
    assert S.final_score(z=None, confidence_raw=1.0, penalty_factor=1.0) == 0.0


def test_score_rises_with_the_discount():
    a = S.final_score(z=1.0, confidence_raw=0.8, penalty_factor=1.0)
    b = S.final_score(z=2.5, confidence_raw=0.8, penalty_factor=1.0)
    assert b > a


def score_of(*, ppsqm, cohort, text, surface=None, cohort_surfaces=()):
    """Helper mirroring what the detector does per listing."""
    z = S.robust_z(ppsqm, cohort)
    pens = S.text_penalties(text, S.IMMO_RULES)
    comp = S.comparability([
        S.dimension_fit(surface, list(cohort_surfaces), min_tolerance=10),
    ])
    conf, _ = S.confidence(
        cohort_size=len(cohort), cohort_values=cohort, comparability_score=comp,
    )
    return S.final_score(z=z, confidence_raw=conf,
                         penalty_factor=S.combine_penalties(pens))


# The cohort a Nancy 2-3 room flat is actually priced against.
COHORT_SURFACES = [45, 50, 55, 58, 60, 62, 65, 68, 70, 72, 75, 78, 80, 85, 90]


def test_regression_the_397_eur_per_sqm_flat_loses_to_an_honest_bargain():
    """Live output before this module:
        81.71% décote — 50 000 EUR, 126 m², 397 EUR/m², confidence: HIGH
    ranked FIRST. It must now lose to a plain 15%-under-market flat."""
    junk = score_of(
        ppsqm=397, cohort=NANCY, surface=126, cohort_surfaces=COHORT_SURFACES,
        text="Appartement 126 m2 vendu en viager occupé",
    )
    honest = score_of(
        ppsqm=2100, cohort=NANCY, surface=63, cohort_surfaces=COHORT_SURFACES,
        text="T3 de 63 m2, travaux à prévoir dans la cuisine",
    )
    assert honest > junk, f"junk={junk:.4f} honest={honest:.4f}"


def test_regression_incomparable_surface_alone_is_enough_to_demote():
    """Even with no keyword to catch it, a 126 m² flat priced off a cohort of
    60 m² flats must not outrank a comparable one."""
    weird = score_of(
        ppsqm=397, cohort=NANCY, surface=126, cohort_surfaces=COHORT_SURFACES,
        text="Appartement lumineux",
    )
    honest = score_of(
        ppsqm=2100, cohort=NANCY, surface=63, cohort_surfaces=COHORT_SURFACES,
        text="T3 de 63 m2",
    )
    assert honest > weird, f"weird={weird:.4f} honest={honest:.4f}"


def test_regression_the_300_eur_wreck_loses_to_a_real_car_deal():
    """Live output before this module:
        88.46% décote — 300 EUR, Peugeot 2009, 400 000 km, diesel
    ranked FIRST."""
    cohort_prices = [4500, 5000, 5200, 5500, 5800, 6000, 6200, 6500, 7000, 7500]
    cohort_km = [90_000, 110_000, 120_000, 130_000, 140_000,
                 150_000, 160_000, 170_000, 180_000, 190_000]

    def car(price, km, text):
        z = S.robust_z(price, cohort_prices)
        comp = S.comparability([
            S.dimension_fit(km, cohort_km, min_tolerance=20_000),
        ])
        conf, _ = S.confidence(cohort_size=len(cohort_prices),
                               cohort_values=cohort_prices,
                               comparability_score=comp)
        return S.final_score(
            z=z, confidence_raw=conf,
            penalty_factor=S.combine_penalties(S.text_penalties(text, S.CAR_RULES)),
        )

    wreck = car(300, 400_000, "Peugeot 307 400000 km moteur HS pour pièces")
    deal = car(4200, 140_000, "Peugeot 308 HDI, CT OK, entretien suivi")
    assert deal > wreck, f"wreck={wreck:.4f} deal={deal:.4f}"


def test_travaux_listing_still_beats_an_identical_clean_one_priced_higher():
    """Sanity in the other direction: the model must not over-punish travaux,
    or it stops finding the discounts the user actually wants."""
    with_travaux = score_of(
        ppsqm=1900, cohort=NANCY, surface=62, cohort_surfaces=COHORT_SURFACES,
        text="T3 62 m2, travaux à prévoir",
    )
    clean_pricier = score_of(
        ppsqm=2350, cohort=NANCY, surface=62, cohort_surfaces=COHORT_SURFACES,
        text="T3 62 m2 refait à neuf",
    )
    assert with_travaux > clean_pricier


def test_explain_is_serialisable():
    out = S.explain(S.text_penalties("viager occupé", S.IMMO_RULES))
    assert out and all({"flag", "factor", "reason"} == set(d) for d in out)
    import json
    json.dumps(out)


def test_vente_a_terme_is_penalised_like_a_viager():
    """The displayed price is the bouquet, so €/m² compares nothing.

    Real ad 3202448152: shown at 52 990 € (bouquet 45 000 + 7 990 of fees)
    against a stated market value of 160 000 €. Before this rule it read as a
    69 % bargain. The viager rule missed it because "bouquet et rente" needs the
    words adjacent, while a vente à terme says "bouquet" then "mensualités".
    """
    body = ("RARE VENTE A TERME Loué partiellement Bouquet 45 000 euros net "
            "vendeur Mensualités 1000 euros x 115 Valeur vénale 160 000 euros")
    flags = {p.flag for p in S.text_penalties(body, S.IMMO_RULES)}
    assert "vente_a_terme" in flags


@pytest.mark.parametrize("body", [
    "Immeuble payé par terme, 710 m²",
    "Bouquet de 30 000 € puis mensualités sur 10 ans",
    "Mensualités de 900 € après un bouquet de 25 000 €",
    "Paiement échelonné sur 12 ans",
])
def test_installment_wording_variants_are_caught(body):
    flags = {p.flag for p in S.text_penalties(body, S.IMMO_RULES)}
    assert "vente_a_terme" in flags


@pytest.mark.parametrize("body", [
    # "à terme" also ends the DPE-F sentence this module writes itself.
    "Appartement 3 pièces, DPE F: location interdite à terme",
    "Immeuble de rapport entièrement loué, 5 lots, 9 % brut",
    "Bouquet final du feu d\'artifice visible du balcon",
])
def test_an_ordinary_sale_is_not_flagged_as_an_installment(body):
    flags = {p.flag for p in S.text_penalties(body, S.IMMO_RULES)}
    assert "vente_a_terme" not in flags


# --------------------------------------------------- the shared property grade
#
# `grade_property` exists because `detect_underpriced` and the map's `score_one`
# each assembled the model themselves, under a comment in both files promising
# they could not disagree. They did, on exactly the two bases below. These tests
# are the mechanism that comment was not.

def _cohort(n=8, base=2000.0):
    return [base + i * 60 for i in range(n)]


def test_a_plot_tolerance_scales_with_the_parcel():
    """±10 m² is the whole story on a studio and nothing on 800 m² of field.

    The old inline copy in the MCP tool used a flat 10 m² floor for every basis,
    which scored this plot at 0.20 comparability where the map scored it 0.99.
    """
    surfaces = [780.0, 800.0, 810.0, 795.0, 805.0]
    land = S.grade_property(
        price=60_000.0, surface=820.0, basis="land",
        cohort_values=_cohort(), cohort_surfaces=surfaces, radius_m=400.0,
    )
    built = S.grade_property(
        price=60_000.0, surface=820.0, basis="built",
        cohort_values=_cohort(), cohort_surfaces=surfaces, radius_m=400.0,
    )
    # Same numbers, different basis: only the tolerance differs, and the plot is
    # the one that must not be punished for being large.
    assert land.comparability > built.comparability
    assert land.comparability > 0.8


def test_a_parking_is_not_graded_on_a_surface_it_is_not_priced_by():
    """A box is priced whole, so habitable surface is not part of its
    comparability — and most are listed without one, which used to cost every
    single parking ~20 % of comparability for a missing value."""
    with_surface = S.grade_property(
        price=14_000.0, surface=12.0, basis="unit",
        cohort_values=_cohort(base=13_000.0),
        cohort_surfaces=[12.0, 13.0, 12.5, 14.0, 11.0], radius_m=400.0,
    )
    without = S.grade_property(
        price=14_000.0, surface=None, basis="unit",
        cohort_values=_cohort(base=13_000.0),
        cohort_surfaces=[12.0, 13.0, 12.5, 14.0, 11.0], radius_m=400.0,
    )
    assert with_surface.comparability == without.comparability
    # And the whole price is the compared value, not a price per m².
    assert without.value == 14_000.0


def test_a_dwelling_is_priced_per_square_metre():
    g = S.grade_property(
        price=200_000.0, surface=50.0, basis="built",
        cohort_values=_cohort(), cohort_surfaces=[48.0, 52.0, 50.0, 55.0],
        radius_m=300.0,
    )
    assert g.value == 4000.0


def test_a_surface_under_one_square_metre_is_still_divided_by():
    """Positive is the only requirement: 0,5 m² is a surface, not a missing one."""
    g = S.grade_property(price=1_000.0, surface=0.5, basis="built",
                         cohort_values=_cohort())
    assert g.value == 2_000.0


def test_a_zero_reference_price_gives_no_discount():
    assert S.property_discount_pct(2_000.0, 0.0) == 0.0


def test_a_missing_surface_on_a_dwelling_is_a_caller_bug_not_a_guess():
    """It used to divide by a stand-in of 1.0, turning the whole asking price
    into a €/m². Callers already filter these out; saying so keeps it that way."""
    with pytest.raises(ValueError, match="positive surface"):
        S.grade_property(price=200_000.0, surface=None, basis="built",
                         cohort_values=_cohort())
    with pytest.raises(ValueError, match="positive surface"):
        S.grade_property(price=200_000.0, surface=0.0, basis="built",
                         cohort_values=_cohort())


def test_only_built_property_carries_a_dpe_penalty():
    """A letter on a plot or a box came from a mislabelled ad, not a diagnosis."""
    kw = {"price": 60_000.0, "cohort_values": _cohort(), "radius_m": 400.0,
          "cohort_surfaces": [780.0, 800.0, 810.0, 795.0], "dpe": "G"}
    assert any(p.flag == "dpe_g"
               for p in S.grade_property(surface=50.0, basis="built", **kw).penalties)
    assert not any(p.flag == "dpe_g"
                   for p in S.grade_property(surface=800.0, basis="land",
                                             **kw).penalties)


def test_text_can_only_reduce_a_property_score_and_keeps_dpe_last():
    assert all(0 <= rule.factor <= 1 for rules in S.RULES_BY_BASIS.values() for rule in rules)
    kw = {"price": 90_000.0, "surface": 50.0, "basis": "built", "cohort_values": _cohort(), "dpe": "F"}
    base = S.grade_property(**kw)
    body = "Vendu loué, travaux à prévoir"
    final = S.with_property_text(base, "built", body)
    assert final == S.grade_property(text=body, **kw)
    assert [p.flag for p in base.penalties] == ["dpe_f"]
    assert [p.flag for p in final.penalties] == ["occupe_loue", "travaux", "dpe_f"]
    assert final.penalty_factor == 0.35 * 0.90 * 0.94
    assert 0 < final.score < base.score


def test_listing_scoring_reuses_dvf_median_and_reads_both_text_fields(monkeypatch):
    from unittest.mock import Mock

    from arpent import market
    from arpent.web import ranking

    lm = market.LocalMarket(n=len(NANCY), median_ppsqm=2550, p25_ppsqm=2300, p75_ppsqm=2900,
                            radius_m=400, sample=NANCY, surfaces=[45.0] * len(NANCY))
    grade = Mock(wraps=S.grade_property)
    finish = Mock(wraps=S.with_property_text)
    monkeypatch.setattr(S, "grade_property", grade)
    monkeypatch.setattr(S, "with_property_text", finish)
    row = {"price": 70_000, "surface": 45, "title": "Appartement vendu loué",
           "description": "Gros travaux", "dpe": "F"}
    result = ranking.score_one(row, lm)
    assert grade.call_args.kwargs["cohort_median"] == lm.median_ppsqm
    assert result["price_per_sqm"] == 1555.56
    assert [p["flag"] for p in result["penalties"]] == ["occupe_loue", "travaux_lourds", "dpe_f"]
    ranking.score_one({"price": 70_000, "surface": 45}, lm)
    assert finish.call_args.args[-1] == " "


def test_the_map_and_the_detector_grade_the_same_listing_identically():
    """The one assertion the old prose promise was standing in for.

    `web.data.score_one` and `detect.immo` both go through `grade_property`, so
    a plot cannot score 0.99 on the map and 0.20 in the tool again.
    """
    from arpent import market
    from arpent.web import data

    lm = market.LocalMarket(
        n=8, median_ppsqm=S.median(_cohort()),
        p25_ppsqm=2000.0, p75_ppsqm=2400.0, radius_m=400.0,
        sample=_cohort(), surfaces=[780.0, 800.0, 810.0, 795.0, 805.0],
        basis=market.LAND,
    )
    row = {"id": "x", "price": 60_000.0, "surface": 820.0,
           "title": "Terrain", "description": "", "dpe": None}
    from_map = data.score_one(row, lm)
    direct = S.grade_property(
        price=row["price"], surface=row["surface"], basis=lm.basis,
        cohort_values=lm.sample, cohort_surfaces=lm.surfaces,
        radius_m=lm.radius_m, cohort_median=lm.median_ppsqm,
        text="Terrain ", dpe=None,
    )
    assert from_map["comparability"] == round(direct.comparability, 3)
    assert from_map["score"] == round(direct.score, 4)
    assert from_map["confidence"] == direct.confidence


# ------------------------------------------------------------ building a rule

def test_a_rule_reads_any_case_and_keeps_what_it_was_given():
    """The tables are built when the module loads, so this is the only test
    that runs `_rule` itself."""
    r = S._rule("clim", 0.5, r"clim\s+hs", "clim en panne", unless=r"sans\s+clim\s+hs|voisin hs")
    assert (r.flag, r.factor, r.note) == ("clim", 0.5, "clim en panne")
    assert r.pattern.search("La CLIM HS")
    assert not r.pattern.search("clim neuve")
    assert r.unless and r.unless.search("vendue SANS clim HS")
    # Both sides of the « | » must end with the mention.
    assert not r.unless.search("sans clim hs, moteur neuf")
    assert not r.unless.search("voisin hs, moteur neuf")
    assert S._rule("clim", 0.5, "clim", "note").unless is None


def test_the_context_of_a_mention_is_bounded():
    """An ad is read around each mention only, so a long one stays quick to read."""
    near, far = "occupé par le vendeur," + " " * 40, "occupé par le vendeur," + " " * 120
    rules = [r for r in S.IMMO_RULES if r.flag == "occupe_loue"]
    assert not S.text_penalties(near + "libre à la vente", rules)
    assert S.text_penalties(far + "libre à la vente", rules)


def test_a_cohort_larger_than_full_counts_as_full():
    full, more = (S.confidence(cohort_size=n, cohort_values=[100.0] * 5, comparability_score=0.5)
                  for n in (S.FULL_COHORT, 10 * S.FULL_COHORT))
    assert full == more == (0.5, "medium")
