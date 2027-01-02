"""The taxe foncière a dwelling likely pays, from the commune's public figures.

`rental_cashflow` used to take one month of rent for it, whatever the town:
in Grenoble (65,8 % of communal rate) or Mulhouse (43 %) that is far from
Boulogne-Billancourt (15,1 %). A dwelling's own tax rests on its cadastral
rental value (VLC), which only MAJIC holds, and MAJIC is not open. What is
open is the REI of the DGFiP (built into the DVF file by
`docker/dvf/build_property_tax.py`), commune by commune:

* the **rates** voted for the year — commune, syndicates, intercommunality,
  taxes spéciales d'équipement, GEMAPI, Île-de-France's TASA, and the TEOM.
  Exact: the figures of the tax notice;
* the **mean VLC of a dwelling**: the taxe d'habitation still taxes second
  homes and vacant homes, dwelling by dwelling, on their gross VLC; their
  base over their number is the commune's VLC per dwelling. (The foncier
  bâti's own base per article cannot stand in: an article is an owner's
  account, a social landlord's holds hundreds of flats, and offices and
  plants are in it.)

The VLC is brought to the m² by the median surface of the dwellings sold in
the commune (DVF), then to the dwelling's surface; the taxe foncière's base
is half the VLC. The estimate is the base × the rates, with the State's
collection fees (3 % on the commune's, the intercommunality's and GEMAPI's
part, 8 % on the syndicates', TASA and TEOM, 9 % on the TSE), as on a notice.

What it is not, said with every answer (`caveats`): the dwelling's own VLC
(a renovated flat is worth more, a run-down one less), nor the next year's
notice (bases are revalued and rates voted every spring), nor any exemption.
Hence a range, not a figure: ±35 % when the commune's own figures carry it,
±50 % when the department's had to stand in.

Read-only and offline: two indexed lookups in the local DuckDB file.
"""
from __future__ import annotations

import logging
import math
from typing import Any, Optional

from .commune_names import usual
from .duck import commune_key, commune_sql, town_name
from .rents import ARRONDISSEMENTS
from .tools.borrowing import _eur

log = logging.getLogger(__name__)

SOURCE = "REI de la DGFiP (taux votés et bases de la fiscalité directe locale)"

# Below this many dwellings taxed at the taxe d'habitation (second homes,
# vacant homes), the commune's mean VLC is a handful of houses: the
# department's stands in.
MIN_DWELLINGS = 30
# Below this many sales, the commune's median surface is no median.
MIN_SALES = 30
# The surface of last resort, where no sales are known (Alsace-Moselle is not
# in DVF at all): an assumption, near the average flat (~63 m² per INSEE)
# rather than the average main home (~91 m²), as the second and vacant homes
# behind the VLC are mostly small. The range is widened when it is used.
NATIONAL_SURFACE = 65.0
# The share of the VLC the taxe foncière is levied on (CGI art. 1388).
BASE_SHARE = 0.5
# Collection fees the State adds on the notice (CGI art. 1641).
FEE_MAIN, FEE_OTHER, FEE_TSE, FEE_TEOM = 0.03, 0.08, 0.09, 0.08
# The range around the estimate, in %: the commune's own figures, or a
# department's or the national surface standing in.
SPREAD_PCT, SPREAD_WIDE_PCT = 35, 50

MAX_SURFACE = 5_000.0
MAX_UNITS = 50

# Paris, Lyon, Marseille: one commune in the REI, the arrondissement asked
# is answered with its city.
_CITY_OF = {prefix: city for city, prefix in ARRONDISSEMENTS.items()}
_CITY_NAMES = {"paris": "75056", "lyon": "69123", "marseille": "13055"}
# The REI says « VILLE DE PARIS »; a person says Paris.
_DISPLAY = {code: name.title() for name, code in _CITY_NAMES.items()}


def _connect() -> Any:
    from .opendata import _open_duckdb

    return _open_duckdb()


def _available(con: Any) -> bool:
    return bool(con.execute(
        # equivalent mutant: SQL keywords are case-insensitive
        "SELECT 1 FROM duckdb_tables() WHERE table_name = 'ref_property_tax'").fetchall())


def city_code(insee: str) -> str:
    """The REI's code for `insee`: an arrondissement's city, else itself."""
    insee = insee.strip().upper()
    for prefix, city in _CITY_OF.items():
        if insee.startswith(prefix) and insee != city:
            return city
    return insee


def resolve(city: str, department: Optional[str] = None) -> list[dict]:
    """The communes of the REI named `city`, whatever its spelling
    (`duck.commune_key`), at most ten. Several means the name is ambiguous.
    A name typed as an ad's label (« Nancy 54000 ») is read as its town."""
    key = commune_key(town_name(city))
    if key in _CITY_NAMES:
        code = _CITY_NAMES[key]
        return [{"insee": code, "commune": _DISPLAY[code], "department": code[:2]}]
    con = _connect()
    try:
        if not _available(con):
            return []
        named = commune_sql("commune")  # equivalent mutant: DuckDB ignores identifier case
        # B608: `named` is a fixed fragment, every value is bound.
        rows = con.execute(
            f"""SELECT code_commune, commune, departement FROM ref_property_tax
                WHERE {named} = ?
                  AND (? IS NULL OR departement = ?)
                ORDER BY code_commune LIMIT 10""",  # nosec B608
            [key, department, department]).fetchall()
    finally:
        con.close()
    return [{"insee": c, "commune": _name(n), "department": d} for c, n, d in rows]


def _name(raw: Optional[str]) -> Optional[str]:
    """« SAINT ETIENNE » → « Saint Etienne »: the REI writes names in capitals."""
    return raw.title() if raw else raw


def _record(cur: Any) -> Optional[dict]:
    row = cur.fetchone()
    if row is None:
        return None
    # equivalent mutant: the row and its description come from one cursor, same length
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def _lookup(con: Any, code: str) -> tuple[Optional[dict], Optional[dict], Optional[str]]:
    """(the commune's row, its department's, the commune's usual name)."""
    commune = _record(con.execute(
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        "SELECT * FROM ref_property_tax WHERE code_commune = ? LIMIT 1", [code]))
    if commune is None:
        return None, None, None
    dept = _record(con.execute(
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        "SELECT * FROM ref_property_tax_dept WHERE departement = ? LIMIT 1",
        [commune["departement"]]))
    name = None  # equivalent mutant: "" and None are both falsy before the `or` below
    # The Carte des loyers writes « Saint-Étienne » where the REI has « SAINT ETIENNE ».
    has_rents = con.execute(
        # equivalent mutant: SQL keywords are case-insensitive
        "SELECT 1 FROM duckdb_tables() WHERE table_name = 'ref_rents'").fetchall()
    if has_rents:
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        # Its segments may write a commune two ways: the usual one.
        name = con.execute(
            # equivalent mutant: DuckDB identifiers are case-insensitive, and the value is read by position
            f"SELECT {usual('commune')} FROM ref_rents WHERE code_commune = ?",  # nosec B608
            [code]).fetchone()[0]
    return commune, dept, name or _DISPLAY.get(code) or _name(commune["commune"])


def _rates(row: dict) -> dict[str, float]:
    """The rates of the notice, in %, and the two that are paid (fees included)."""
    main = row["rate_commune"] + row["rate_epci"] + row["rate_gemapi"]
    other = row["rate_syndicates"] + row["rate_tasa"]
    tse = row["rate_tse"] + row["rate_tse_other"]
    return {
        "commune": row["rate_commune"], "epci": row["rate_epci"],
        "syndicates": row["rate_syndicates"], "tse": round(tse, 3),
        "gemapi": row["rate_gemapi"], "tasa": row["rate_tasa"],
        "property_tax": round(main + other + tse, 3),
        "teom": row["rate_teom"],
        "property_tax_with_fees": round(main * (1 + FEE_MAIN) + other * (1 + FEE_OTHER)
                                        + tse * (1 + FEE_TSE), 3),
        "teom_with_fees": round(row["rate_teom"] * (1 + FEE_TEOM), 3),
    }


def _vlc(commune: dict, dept: Optional[dict]) -> tuple[Optional[float], int, str]:
    """(mean VLC of a dwelling, dwellings behind it, "commune" | "departement")."""
    n = (commune["n_second_homes"] or 0) + (commune["n_vacant"] or 0)
    if n >= MIN_DWELLINGS:
        total = (commune["vlc_second_homes"] or 0.0) + (commune["vlc_vacant"] or 0.0)
        return total / n, n, "commune"
    # equivalent mutant: `or 1` for `or 0`, both below MIN_DWELLINGS
    if dept is not None and (dept["n_dwellings"] or 0) >= MIN_DWELLINGS:
        return dept["vlc_dwellings"], dept["n_dwellings"], "departement"
    return None, n, "commune"


def _surface(commune: dict, dept: Optional[dict]) -> tuple[float, str]:
    """(median surface of a dwelling sold, "commune" | "departement" | "national")."""
    # equivalent mutant: `or 1` for `or 0`, both below MIN_SALES
    if (commune["surface_n"] or 0) >= MIN_SALES:
        return commune["surface_median"], "commune"
    # equivalent mutant: `or 1` for `or 0`, both below MIN_SALES
    if dept is not None and (dept["surface_n"] or 0) >= MIN_SALES:
        return dept["surface_median"], "departement"
    return NATIONAL_SURFACE, "national"


def _check(surface: Optional[float], units: Optional[float]) -> Optional[str]:
    if surface is not None and (not math.isfinite(surface) or not 0 < surface <= MAX_SURFACE):
        return f"surface : des m² habitables, entre 0 et {MAX_SURFACE:g}"
    if units is not None and (units != int(units) or not 1 <= units <= MAX_UNITS):
        return f"units : nombre de logements, entier entre 1 et {MAX_UNITS}"
    return None


def reference(insee: str, surface: Optional[float] = None,
              units: Optional[float] = None) -> Optional[dict]:
    """The estimate for `insee`; None when the REI is not built in this file,
    or does not know the commune, or has no VLC for it nor its department."""
    code = city_code(insee)
    con = _connect()
    try:
        if not _available(con):
            return None
        commune, dept, name = _lookup(con, code)
    finally:
        con.close()
    if commune is None:
        return None
    return _shape(commune, dept, name, insee.strip().upper(), surface, units)


def _shape(commune: dict, dept: Optional[dict], name: Optional[str], asked: str,
           surface: Optional[float], units: Optional[float]) -> Optional[dict]:
    vlc, sampled, vlc_scope = _vlc(commune, dept)
    if vlc is None:
        return None
    rates = _rates(commune)
    n_units = int(units or 1)
    ref_surface, surface_scope = _surface(commune, dept)
    base_ppsqm = vlc * BASE_SHARE / ref_surface
    if surface is not None:
        base = base_ppsqm * surface
    else:
        # No surface: so many dwellings of the commune's mean.
        base = vlc * BASE_SHARE * n_units
        surface_scope = "non utilisée"
    wide = vlc_scope != "commune" or surface_scope in ("departement", "national")
    spread_pct = SPREAD_WIDE_PCT if wide else SPREAD_PCT
    spread = spread_pct / 100
    tax = base * rates["property_tax_with_fees"] / 100
    teom = base * rates["teom_with_fees"] / 100
    total = tax + teom
    year = commune["year"]
    estimate: dict[str, Any] = {
        "surface": None if surface is None else round(float(surface), 1),
        "units": n_units,
        "base": round(base),
        "property_tax": round(tax),
        "teom": round(teom),
        "total": round(total),
        "property_tax_low": round(tax * (1 - spread)),
        "property_tax_high": round(tax * (1 + spread)),
        "low": round(total * (1 - spread)),
        "high": round(total * (1 + spread)),
        "spread_pct": spread_pct,
    }
    if n_units > 1:
        estimate["total_per_unit"] = round(total / n_units)
    out: dict[str, Any] = {
        "source": SOURCE,
        "year": year,
        "insee": commune["code_commune"],
        "commune": name,
        "epci": commune["epci"],
        "rates_pct": rates,
        "basis": {
            "vlc_per_dwelling": round(vlc),
            "dwellings_sampled": sampled,
            "vlc_scope": vlc_scope,
            "surface_reference": round(ref_surface, 1),
            "surface_scope": surface_scope,
            "base_ppsqm": round(base_ppsqm, 2),
        },
        "estimate": estimate,
        "caveats": _caveats(commune, asked, vlc_scope, surface_scope, year),
    }
    teom_text = (f", dont TEOM {_eur(teom)}" if commune["teom_levier"] != "0" else "")
    out["summary"] = (
        f"Taxe foncière estimée {_eur(total)} par an{teom_text}, fourchette "
        f"{_eur(estimate['low'])} – {_eur(estimate['high'])} : taux {name} {year} "
        f"({_pct(rates['property_tax'])} de foncier bâti"
        f"{' + ' + _pct(rates['teom']) + ' de TEOM' if rates['teom'] else ''}) appliqués "
        f"à la valeur locative moyenne d'un logement de la commune.")
    return out


def _caveats(commune: dict, asked: str, vlc_scope: str, surface_scope: str,
             year: Any) -> list[str]:
    caveats = [
        "ESTIMATION : la valeur locative cadastrale du bien n'est pas publique ; c'est celle "
        "d'un logement moyen de la commune (résidences secondaires et logements vacants "
        "taxés), ramenée au m² — l'avis de taxe foncière du vendeur donne le vrai montant",
        "un logement neuf, rénové ou de standing a souvent une valeur locative plus haute, "
        "un logement ancien non rénové une plus basse",
        f"taux et valeurs locatives {year} : l'année suivante, les bases sont revalorisées et "
        "les taux peuvent être revotés",
        "exonérations non comptées (construction neuve les 2 premières années, logement "
        "social, propriétaires âgés ou modestes)",
    ]
    if commune["teom_levier"] == "0":
        caveats.append("pas de TEOM dans la commune : une redevance d'ordures ménagères "
                       "est facturée à part, non comptée ici")
    else:
        caveats.append("TEOM au taux plein de la commune (certaines zones ont un taux "
                       "réduit) ; elle se récupère sur le locataire avec les charges")
    if asked != commune["code_commune"]:
        caveats.append("le REI ne détaille pas les arrondissements : taux et valeur "
                       "locative de la ville entière")
    if vlc_scope == "departement":
        own = (commune["n_second_homes"] or 0) + (commune["n_vacant"] or 0)
        caveats.append(f"seulement {own} logement(s) taxé(s) à la taxe d'habitation dans "
                       "la commune : valeur locative moyenne du département")
    if surface_scope == "departement":
        caveats.append("trop peu de ventes dans la commune : surface médiane des logements "
                       "vendus dans le département")
    elif surface_scope == "national":
        caveats.append(f"ventes DVF absentes : surface de référence nationale "
                       f"({NATIONAL_SURFACE:g} m²)")
    return caveats


def _pct(v: float) -> str:
    # equivalent mutant: rstrip("XX0XX") / ("XX.XX") strip the same, a number has no X
    return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " %"


def _commune(insee: Optional[str], city: Optional[str],
             department: Optional[str]) -> str | dict:
    """The INSEE code, or the error to answer."""
    if insee:
        return insee
    if not city:
        return {"error": "city or insee is required"}
    found = resolve(city, department)
    if not found:
        return {"error": f"commune inconnue du REI : {city}",
                "hint": "passe le code INSEE (geocode le donne), ou construis la "
                        "référence : arpent-init --refresh"}
    if len(found) > 1:
        return {"error": f"{len(found)} communes s'appellent {city} : précise insee "
                         f"ou department", "candidates": found}
    return str(found[0]["insee"])


def for_cashflow(insee: str, surface: Optional[float] = None,
                 units: Optional[float] = None) -> dict:
    """What `rental_cashflow` and the cash-flow card pass on: the estimate, or
    {"error": why} — a reference file missing is no failure of the cash-flow."""
    try:
        return estimate(insee=insee, surface=surface, units=units)
    except Exception as e:  # noqa: BLE001 — no reference file: the month of rent stands
        return {"error": f"{type(e).__name__}: {e}"}


def estimate(*, insee: Optional[str] = None, city: Optional[str] = None,
             department: Optional[str] = None, surface: Optional[float] = None,
             units: Optional[float] = None) -> dict:
    """`property_tax_estimate`: resolve the commune, then estimate."""
    problem = _check(surface, units)
    if problem:
        return {"error": problem}
    code = _commune(insee, city, department)
    if isinstance(code, dict):
        return code
    ref = reference(code, surface, units)
    if ref is None:
        return {"error": f"pas de taxe foncière de référence pour la commune {code}",
                "hint": "le REI n'est peut-être pas encore construit dans ce fichier DVF "
                        "(arpent-init --status le dit)"}
    return ref
