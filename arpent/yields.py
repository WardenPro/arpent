"""Gross rental yield: what a zone rents for against what it sells for.

The one number a landlord actually decides on, and the only one of the
reference tool's missing columns we can compute from data we already hold —
DVF gives the sale price, our own `for_rent` ads give the rent. No external
dataset, no convention to sign.

    yield = median rent €/m² × 12 / median sale €/m²

Limits of the estimate:

* **Asking rents, notarial sales.** The numerator is what landlords ask, the
  denominator what buyers signed. Advertised rents run a few percent above
  agreed ones, so a yield here is a ceiling, not a promise.
* **Charges.** leboncoin's rent field is inconsistently charges-included.
  Nothing in the ad says which, so this cannot be corrected — only stated.
* **Coverage.** Our rentals only exist where a department was swept. Where
  fewer than `MIN_RENTS` are cached, the commune's rent comes from the
  « Carte des loyers » (`rents.py`, charges included, unfurnished) and
  `rent_source` says so.
* **Furnished mix.** A furnished home rents for more than the same one empty,
  and many ads do not say which they are. The headline figure is therefore that
  of every rental; `by_furnishing` gives each side its own, and a caveat says
  when the headline mixes them. An ad that does not say is counted in neither.
* **Surface mix.** Rentals skew small and small dwellings sell for more €/m²
  than large ones; comparing a rental median against an all-dwellings sale
  median would inflate the yield in a zone of studios. Mitigated by pricing
  against the DVF median of the *same* dwelling type as the rentals of the
  cell (`sale_basis`), which is the split dvf_h3 already carries.

Gross, never net: charges, taxe foncière, vacancy and management fees are what
turn gross into net, and this project holds none of them. A number labelled
"net" that ignored them would be worse than no number.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from functools import partial
from typing import Any, Optional

from .commune_names import reference_names, usual
from .duck import (
    commune_key,
    dvf_named,
    furnished_sql,
    query,
    town_key,
    town_match,
    town_name,
)
from .store import market_window_sql

log = logging.getLogger(__name__)

# Below these, a median is one landlord's opinion rather than a market. The
# rent side is the binding one: a cell holding two rentals can swing 40 %.
MIN_RENTS = 3
MIN_SALES = 5

# Rents outside this band per m² are data errors or not housing: a 3 €/m²
# "apartment" is a parking space, a 90 €/m² one is a nightly holiday let priced
# by the month. Measured against the cache: the band keeps 98 % of rentals.
RENT_PPSQM_MIN = 4.0
RENT_PPSQM_MAX = 60.0

# The scrapers store a rental ad under the search's kind, `for_rent`; `rental`
# is the name this module was first written against and is still accepted.
RENTAL_KINDS = "('for_rent', 'rental')"

# `rent_source`: the cached ads, or the commune's reference rent.
FROM_ADS, FROM_REFERENCE = "annonces en cache", "carte des loyers"

_SIDES = (("furnished", 1), ("unfurnished", 0))
# (€/m², the label of its population), or (None, label) without enough sales.
SaleSide = tuple[Optional[float], str]


# equivalent mutant: DuckDB ignores identifier case
def split_columns(rent_ppsqm: str = "price / surface", state: Optional[str] = None) -> str:
    """The aggregates `by_furnishing` reads, for a SELECT over rentals.

    Both arguments are SQL written here, never input. `state` names the 1/0/NULL
    column when the caller already selected it under its own name.
    """
    state = state or furnished_sql()
    return ", ".join(
        f"count({rent_ppsqm}) FILTER (WHERE {state} = {flag}) AS {side}_n, "
        f"median({rent_ppsqm}) FILTER (WHERE {state} = {flag}) AS {side}_ppsqm, "
        f"median(price) FILTER (WHERE {state} = {flag} AND ({rent_ppsqm}) IS NOT NULL) AS {side}_rent, "
        f"mode(property_type ORDER BY property_type) FILTER (WHERE {state} = {flag}) AS {side}_type"
        for side, flag in _SIDES)


def by_furnishing(row: dict, sale: Optional[Callable[[Optional[str]], SaleSide]] = None,
                  *, keep: bool = True) -> Optional[dict]:
    """The furnished and the unfurnished rents of one `split_columns` row, whose
    raw columns are taken out of it.

    The one place the split is decided, so that a cell, its panel, the commune,
    a zone and the dossier cannot disagree: a side under MIN_RENTS keeps its
    count and no figure. `sale` prices a side against the sales of its own
    dominant type, as the headline does. `keep=False` when the caller asked for
    one side only: the other would read as empty, which nobody measured.
    """
    out = {}
    for side, _ in _SIDES:
        n, ppsqm, rent, kind = (row.pop(f"{side}_{c}", None) for c in ("n", "ppsqm", "rent", "type"))
        n = int(n or 0)
        enough = n >= MIN_RENTS
        price, basis = sale(kind) if sale and enough else (None, None)
        out[side] = {
            "n": n,
            "rent_ppsqm": _round(ppsqm, 2) if enough else None,
            "rent_median": _round(rent) if enough else None,
            "yield_pct": round(ppsqm * 12 * 100.0 / price, 2) if price else None,
            "sale_basis": basis if price else None,
        }
    return out if keep else None


def furnishing_caveat(n: int, split: Optional[dict], furnished: Optional[bool] = None) -> Optional[str]:
    """What the headline rent over `n` ads mixes, or None when it mixes nothing."""
    if furnished is not None:
        return (f"loyers des seules locations annoncées {'meublées' if furnished else 'non meublées'} : "
                "une annonce qui ne le dit pas n'est pas comptée")
    if not n or not split:
        return None
    with_, without = split["furnished"]["n"], split["unfurnished"]["n"]
    if n in (with_, without):
        return None
    return (f"loyer toutes locations confondues : {with_} meublée(s), {without} non meublée(s), "
            f"{n - with_ - without} sans indication ; un meublé se loue en général plus cher")


def cell_sale(row: dict, rent_type: Optional[str]) -> SaleSide:
    """The €/m² of a dvf_h3 cell a rent of `rent_type` is compared with."""
    column, basis = {"apartment": ("median_ppsqm_appart", "appartements"),
                     # equivalent mutant: any unknown type or column falls back to all dwellings, label unread
                     "house": ("median_ppsqm_maison", "maisons")}.get(rent_type or "", ("", ""))
    if column and row.get(column):
        return row[column], basis
    return row.get("median_ppsqm"), "tous logements"


def _no_sale(rent_type: Optional[str]) -> SaleSide:
    """A cell with too few sales to compare a rent with."""
    # equivalent mutant: by_furnishing drops the label of a side without a price
    return None, ""


_RENTS_CTE = f"""
    SELECT h3_latlng_to_cell(lat, lng, {{res}}) AS cell,
           count(*)                              AS n_rent,
           median(price / surface)               AS rent_ppsqm,
           median(price)                         AS rent_median,
           median(surface)                       AS rent_surface,
           mode(property_type ORDER BY property_type) AS rent_type,
           {{split}}
    FROM lbc.listings
    WHERE kind IN {RENTAL_KINDS} AND {{window}}
      AND price > 0 AND surface > 0
      AND price / surface BETWEEN {RENT_PPSQM_MIN} AND {RENT_PPSQM_MAX}
      AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
      {{extra}}
    GROUP BY cell
"""


def cell_yields(
    bbox: tuple[float, float, float, float],
    res: int,
    *,
    filters_sql: str = "",
    filters_params: Optional[list] = None,
    furnished: Optional[bool] = None,
    limit: int = 4000,
) -> list[dict]:
    """One row per H3 cell that has both rents and sales, richest first.

    Inner join on purpose: a cell with no rental has no yield, and shipping it
    as a grey polygon would suggest the answer is "low" rather than "unknown".

    `sale_basis` is resolved per cell from the dominant rental type — a cell of
    flats is priced against DVF flats. Cells where that column is empty (a
    village with rentals but no recorded flat sale) fall back to all dwellings
    and say so.

    `furnished` keeps one side of the rentals; without it each cell carries
    `by_furnishing`.
    """
    w, s, e, n = bbox
    filters_sql += furnished_where(furnished)
    sql = f"""
        WITH rents AS ({_RENTS_CTE.format(res=int(res), extra=filters_sql, window=market_window_sql(), split=split_columns())}),
        sales AS (
            SELECT cell, n, median_ppsqm, median_ppsqm_appart, median_ppsqm_maison,
                   lat, lng, commune, code_commune
            FROM dvf_h3
            WHERE res = ? AND lat BETWEEN ? AND ? AND lng BETWEEN ? AND ?
        ),
        joined AS (
            SELECT s.cell::VARCHAR AS cell, h3_cell_to_boundary_wkt(s.cell) AS wkt,
                   s.lat, s.lng, s.commune, s.code_commune,
                   r.n_rent, r.rent_ppsqm, r.rent_median, r.rent_surface,
                   r.rent_type, r.furnished_n, r.furnished_ppsqm, r.furnished_rent,
                   r.furnished_type, r.unfurnished_n, r.unfurnished_ppsqm,
                   r.unfurnished_rent, r.unfurnished_type, s.n AS n_sales, s.median_ppsqm,
                   s.median_ppsqm_appart, s.median_ppsqm_maison,
                   -- The €/m² the yield is computed against, and which
                   -- population it came from: the same cell yields two
                   -- different numbers on the two bases, so the basis ships
                   -- with the number rather than being implied.
                   CASE WHEN r.rent_type = 'apartment' AND s.median_ppsqm_appart > 0
                             THEN s.median_ppsqm_appart
                        WHEN r.rent_type = 'house' AND s.median_ppsqm_maison > 0
                             THEN s.median_ppsqm_maison
                        ELSE s.median_ppsqm END AS sale_ppsqm,
                   CASE WHEN r.rent_type = 'apartment' AND s.median_ppsqm_appart > 0
                             THEN 'appartements'
                        WHEN r.rent_type = 'house' AND s.median_ppsqm_maison > 0
                             THEN 'maisons'
                        ELSE 'tous logements' END AS sale_basis
            FROM sales s JOIN rents r ON r.cell = s.cell
        )
        SELECT *,
               CASE WHEN n_rent >= {MIN_RENTS} AND n_sales >= {MIN_SALES}
                         AND sale_ppsqm > 0
                    THEN rent_ppsqm * 12 * 100.0 / sale_ppsqm END AS yield_pct
        FROM joined
        ORDER BY n_rent DESC, n_sales DESC, cell
        LIMIT {int(limit)}
    """
    params = [s, n, w, e, *(filters_params or []), int(res), s, n, w, e]
    rows = query(sql, tuple(params))
    for r in rows:
        sale = partial(cell_sale, r) if r["n_sales"] >= MIN_SALES else _no_sale
        r["by_furnishing"] = by_furnishing(r, sale, keep=furnished is None)
    return rows


def furnished_where(furnished: Optional[bool]) -> str:
    """One side of the rentals. An ad that does not say is in neither."""
    return "" if furnished is None else f" AND {furnished_sql()} = {int(furnished)}"


def commune_rentals(insee: Optional[str], city: Optional[str],
                    property_type: Optional[str] = None) -> tuple[str, list[Any]]:
    """WHERE body and params: a commune's rentals over the market window."""
    # A rental let since last spring is still what the commune asks: removed
    # ads count for a year (store.MARKET_WINDOW_DAYS), as they do in the CTE.
    # equivalent mutant: SQL keywords and column names are case-insensitive
    where = [f"kind IN {RENTAL_KINDS}", market_window_sql(), "price > 0", "surface > 0",
             f"price / surface BETWEEN {RENT_PPSQM_MIN} AND {RENT_PPSQM_MAX}"]
    params: list[Any] = []
    # An ad's town is the label of its site (« Nantes 44000 Centre ») against a
    # name: both under duck.town_key.
    name = _commune_name(insee) if insee else None
    if insee and name:
        # L'indexeur n'écrit pas `insee_code` : une location indexée ne porte
        # que sa ville et son département. Sans ce repli, le rendement d'une
        # commune demandé par son code (le dossier) ne voyait aucune location.
        named, labels = town_match(name)
        where.append(
            "(insee_code = ? OR (insee_code IS NULL AND department = ?"
            f" AND {named}))")
        params = [insee, _department_of(insee), *labels]
    elif insee:
        where.append("insee_code = ?")
        params = [insee]
    else:
        named, labels = town_match(city)
        where.append(named)
        params = list(labels)
    if property_type:
        where.append("property_type = ?")
        params.append(property_type)
    # equivalent mutant: SQL keywords and column names are case-insensitive
    return " AND ".join(where), params


def commune_yield(
    *,
    insee: Optional[str] = None,
    city: Optional[str] = None,
    property_type: Optional[str] = None,
    res: int = 8,
    with_cells: bool = True,
    furnished: Optional[bool] = None,
) -> dict:
    """Gross yield for one commune, both sides shown, plus its cells.

    `with_cells=False` skips the per-cell breakdown (and the H3 grid it reads):
    the map's comparison panel only needs the commune's own figure.

    Deliberately returns the ingredients and not just the ratio: a yield of
    7,4 % computed on four rentals is a different statement from the same
    figure on ninety, and only the caller can decide whether to act on it.

    `furnished` keeps one side of the rentals. Without it the figure is that of
    all of them, with `by_furnishing` beside it.
    """
    if not insee and not city:
        raise ValueError("insee or city is required")

    where, params = commune_rentals(insee, city, property_type)
    where += furnished_where(furnished)

    # equivalent mutant: DuckDB identifiers are case-insensitive, and the alias names the column
    town, insee_code = usual("city"), usual("insee_code")
    rent = query(
        f"""SELECT count(*) AS n_rent, median(price / surface) AS rent_ppsqm,
                   median(price) AS rent_median, median(surface) AS rent_surface,
                   mode(property_type ORDER BY property_type) AS rent_type,
                   {town} AS city, {insee_code} AS insee,
                   {split_columns()}
            FROM lbc.listings WHERE {where}""",
        tuple(params),
    )[0]

    # The typed name may carry what a site writes after a town (« Nancy 54000 »).
    # city is set whenever insee is not: the first line of the function says so.
    # equivalent mutant: `if city` only narrows the type for mypy, since `city`
    # is always set when the code gets this far
    code = insee or rent.get("insee") or (_insee_of(town_name(city)) if city else None)
    # An ad's `city` is the label of its site: its town alone names the commune.
    # « St-Louis » is a shorthand DVF does not write: the asked name serves then.
    commune: Optional[str] = town_name(rent.get("city"))
    if not commune or (city and commune_key(commune) != town_key(commune)):
        commune = city
    n_rent = int(rent["n_rent"] or 0)
    # Too few rentals of ours: the « Carte des loyers » gives the commune's
    # rent instead, for flats unless told otherwise — and the sale side is
    # then priced on the same type, not on all dwellings.
    kind = property_type or rent.get("rent_type") or (
        "apartment" if n_rent < MIN_RENTS else None)
    sale = _commune_sales(code, commune, kind)
    # equivalent mutant: rents.reference(None) raises, which _reference turns into None
    reference = _reference(code, kind, furnished) if code else None

    def side_sale(side_kind: Optional[str]) -> SaleSide:
        priced = sale if (property_type or side_kind) == kind else _commune_sales(
            code, commune, property_type or side_kind)
        enough = priced["n_sales"] >= MIN_SALES
        return (priced["sale_ppsqm"] if enough else None), priced["basis"]

    split = by_furnishing(rent, side_sale, keep=furnished is None)

    n_sales = int(sale["n_sales"] or 0)
    gross = None
    rent_source = None
    # A DVF median sits within market.PPSQM_MIN..MAX: positive whenever there is one.
    if n_sales >= MIN_SALES and sale["sale_ppsqm"]:
        if n_rent >= MIN_RENTS:
            gross = round(rent["rent_ppsqm"] * 12 * 100.0 / sale["sale_ppsqm"], 2)
            rent_source = FROM_ADS
        elif reference:
            gross = round(reference["rent_ppsqm"] * 12 * 100.0 / sale["sale_ppsqm"], 2)
            rent_source = FROM_REFERENCE

    caveats = ["loyers demandés (annonces) contre prix signés (DVF) : "
               "le rendement est un plafond, pas une promesse",
               "charges parfois comprises dans le loyer affiché, l'annonce ne le dit pas",
               "rendement BRUT : hors charges, taxe foncière, vacance et gestion"]
    if n_rent >= MIN_RENTS or furnished is not None:
        mixed = furnishing_caveat(n_rent, split, furnished)
        if mixed:
            caveats.append(mixed)
    if n_rent < MIN_RENTS:
        caveats.append(f"seulement {n_rent} location(s) en cache : "
                       f"médiane non significative (minimum {MIN_RENTS})")
        if reference:
            caveats.append(
                f"loyer pris dans la Carte des loyers ({reference['segment_label']}, "
                f"{reference['rent_ppsqm']} €/m² charges comprises, "
                f"{state_of(reference)}) : voir `reference`")
    if n_sales < MIN_SALES:
        caveats.append(f"seulement {n_sales} vente(s) DVF retenue(s) "
                       f"(minimum {MIN_SALES})")

    return {
        "commune": commune,
        "insee": code,
        "gross_yield_pct": gross,
        "rents": {
            "n": n_rent,
            "median_ppsqm": _round(rent["rent_ppsqm"], 2),
            "median_rent": _round(rent["rent_median"]),
            "median_surface": _round(rent["rent_surface"], 1),
            "dominant_type": rent.get("rent_type"),
        },
        "furnished": furnished,
        "by_furnishing": split,
        "sales": sale,
        "rent_source": rent_source,
        "reference": reference,
        "cells": _commune_cells(code, res, furnished) if code and with_cells else [],
        "caveats": caveats,
    }


def state_of(reference: dict) -> str:
    """What the reference rent stands for: it is measured on unfurnished lets."""
    if not reference.get("furnished"):
        return "location vide"
    return f"location vide majorée de {reference['premium']['pct']:g} % pour le meublé"


def _reference(insee: str, property_type: Optional[str],
               furnished: Optional[bool] = None) -> Optional[dict]:
    """The commune's rent in the « Carte des loyers », or None — a DVF file
    built before build_rents.py has no reference, and that is no error."""
    from . import rents

    try:
        return rents.reference(insee, property_type, furnished=furnished)
    except Exception:  # noqa: BLE001 — an optional reference, never a crash
        return None


def _insee_of(city: str) -> Optional[str]:
    """The commune's code when the name is unambiguous in the reference."""
    from . import rents

    try:
        found = rents.resolve(city)
    except Exception:  # noqa: BLE001 — same as _reference
        return None
    return found[0]["insee"] if len(found) == 1 else None


def _department_of(insee: str) -> str:
    """Le département d'un code INSEE : « 974 » outre-mer, « 2A » en Corse."""
    return insee[:3] if insee.startswith("97") else insee[:2]


def _commune_name(insee: str) -> Optional[str]:
    """Le nom DVF de la commune `insee`, ou None si DVF ne la connaît pas."""
    return reference_names([insee], read=query).get(insee)


def _commune_sales(
    insee: Optional[str], city: Optional[str], property_type: Optional[str],
) -> dict:
    """Median sale €/m² of a commune, from the same population the map draws.

    Filtered on the rentals' dominant type when there is one: a commune median
    over houses and flats together is not the denominator of a flat's yield.
    """
    from . import market

    type_local = _SALE_BASIS_LOCAL.get(property_type or "")
    where = [
        f"price_per_sqm BETWEEN {market.PPSQM_MIN} AND {market.PPSQM_MAX}",
        "surface_reelle_bati > 0",
        "type_local IN ('Appartement', 'Maison')",
    ]
    params: list[Any] = []
    if insee:
        where.append("code_commune = ?")
        params.append(insee)
    else:
        named, codes = dvf_named(town_name(city))
        where.append(named)
        params.extend(codes)
    if type_local:
        where.append("type_local = ?")
        params.append(type_local)
    rows = query(
        f"""WITH clean AS (
                SELECT price_per_sqm, valeur_fonciere, surface_reelle_bati,
                       count(*) OVER (PARTITION BY {market._MUTATION_KEY}) AS lots
                FROM dvf WHERE {' AND '.join(where)}
            )
            SELECT count(*) AS n_sales, median(price_per_sqm) AS sale_ppsqm,
                   quantile_cont(price_per_sqm, 0.25) AS p25_ppsqm,
                   quantile_cont(price_per_sqm, 0.75) AS p75_ppsqm,
                   median(surface_reelle_bati) AS median_surface
            FROM clean WHERE lots = 1""",
        tuple(params),
    )
    out = rows[0] if rows else {"n_sales": 0, "sale_ppsqm": None}
    out["basis"] = type_local or "tous logements"
    for k in ("sale_ppsqm", "p25_ppsqm", "p75_ppsqm", "median_surface"):
        out[k] = _round(out.get(k), 2)
    out["n_sales"] = int(out.get("n_sales") or 0)
    return out


# DVF's own labels, keyed by our neutral property_type — the same mapping
# market.py uses, restricted to the two types that have a rental market.
_SALE_BASIS_LOCAL = {"apartment": "Appartement", "house": "Maison"}


def _commune_cells(insee: str, res: int, furnished: Optional[bool] = None) -> list[dict]:
    """The commune's cells that have both sides, best yield first."""
    box = query(
        """SELECT min(lat) AS s, max(lat) AS n, min(lng) AS w, max(lng) AS e
           FROM dvf_h3 WHERE res = ? AND code_commune = ?""",
        (res, insee),
    )
    if not box or box[0]["s"] is None:
        return []
    b = box[0]
    # A cell's box is wider than the commune's, so filter back to the commune
    # after the join rather than trusting the bbox.
    rows = [
        r for r in cell_yields((b["w"], b["s"], b["e"], b["n"]), res, furnished=furnished)
        if r.get("code_commune") == insee
    ]
    for r in rows:
        r.pop("wkt", None)
    return sorted(
        rows, key=lambda r: (r["yield_pct"] is None, -(r["yield_pct"] or 0)),
    )[:20]


def _round(v: Any, digits: int = 0) -> Any:
    if v is None:
        return None
    return round(float(v), digits) if digits else round(float(v))
