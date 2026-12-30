"""The rent a commune asks, when no rental of ours was cached there.

The listings cache only holds rentals for the departments actually swept: in
Mulhouse, Saint-Étienne or Bourg-en-Bresse it holds none, so `rental_yield`
answered n = 0 and no cash-flow could be computed for an ad that gave no rent.
The « Carte des loyers » of ANIL and the housing ministry (built into the DVF
file by `docker/dvf/build_rents.py`) predicts an asking rent in €/m² for every
commune of France, flats and houses apart, from the ads of leboncoin and
SeLoger. This module reads it.

What the figure is, said with every answer (`caveats`):

* an **asking** rent, **charges included**, for an **unfurnished** let — not
  a signed lease, not the « hors charges » rent `rental_cashflow` expects, and
  not what the same flat would fetch furnished. A furnished rent is that one
  raised by a premium (`premium`), and its answer says where the premium comes
  from; the model's interval does not cover it;
* a **model**: the €/m² of a dwelling of reference (52 m² flat, 37 m² T1-T2,
  72 m² T3+, 92 m² house), with a 95 % prediction interval. A studio rents
  for more per m², a large house for less;
* predicted for the commune itself (`scope = "commune"`) or, where it had too
  few ads, for a group of neighbouring communes (`"maille"`) or for its
  intercommunality (`"epci"`).

Read-only and offline: indexed lookups in the local DuckDB file, and our own
cached rentals for the local premium.
"""
from __future__ import annotations

import logging
from contextlib import closing
from typing import Any, Optional

from .duck import commune_key, commune_sql, town_name

log = logging.getLogger(__name__)

SOURCE = ("Carte des loyers (ANIL / ministère du Logement), "
          "loyers d'annonce leboncoin et SeLoger")

SEGMENT_LABELS = {
    "apartment": "appartements",
    "apartment_12": "appartements T1-T2",
    "apartment_3": "appartements T3 et plus",
    "house": "maisons",
}

# Below this adjusted R², the model explains less than half of what rents do
# in the commune's area: the figure is an order of magnitude.
WEAK_R2 = 0.5
# Fewer ads than this behind a commune-level prediction: thin.
THIN_OBS = 30

# The dwelling of reference of each segment, per the dataset's methodology
# note: its €/m² is what the model predicts. Scaled linearly, a far smaller or
# larger dwelling drifts from what it would really ask.
TYPICAL_SURFACE = {"apartment": 52.0, "apartment_12": 37.0, "apartment_3": 72.0,
                   "house": 92.0}

# What a furnished flat asks over the same one empty, when it cannot be measured
# here: ANIL's study of leboncoin and SeLoger ads (2026) finds +10 % on average
# at the same surface and number of rooms, over 15 % in the tightest markets.
# An average over France, main residences, flats.
# TO CHECK: these figures come from web search extracts. The study's page could
# not be opened from the machine this was written on (host blocked): read it
# before relying on them further. PREMIUM_SOURCE is shown on screen: this note
# stays here and in docs/MCP.md.
NATIONAL_PREMIUM_PCT = 10.0
PREMIUM_SOURCE = ("ANIL, étude 2026 sur la location meublée de longue durée (annonces leboncoin "
                  "et SeLoger) : +10 % en moyenne à surface et nombre de pièces comparables, "
                  "plus de 15 % dans les zones les plus tendues ; ordre de grandeur national, "
                  "à vérifier localement")
PREMIUM_URL = ("https://www.anil.org/actualites-evenements/details/"
               "location-meublee-des-loyers-en-moyenne-10-plus-eleves-que-dans-la-location-nue/")
# The local measure compares ads of one type within the same surface band: small
# homes ask more per m² and are more often let furnished, so a plain ratio of
# medians would call their size a premium. A band counts with BAND_ADS ads on
# each side, the measure with PREMIUM_ADS on each side over those bands.
SURFACE_BANDS = (25, 40, 60, 90)
BAND_ADS = 3
PREMIUM_ADS = 10
# Beyond this the two groups differ by more than their furniture (a holiday let
# by the month, a serviced residence).
PREMIUM_MAX_PCT = 50.0

# Paris, Lyon and Marseille are published by arrondissement: the commune's own
# code (what a geocoder gives) is answered with the mean of its arrondissements.
ARRONDISSEMENTS = {"75056": "751", "69123": "6938", "13055": "132"}
_CITY_NAMES = {"75056": "Paris", "69123": "Lyon", "13055": "Marseille"}


def segment_for(property_type: Optional[str], rooms: Optional[int] = None) -> str:
    """The segment a dwelling is priced against: a house is a house; a flat is
    a T1-T2 or a T3+ when its rooms are known, any flat otherwise."""
    if property_type == "house":
        return "house"
    if rooms is not None and rooms > 0:
        return "apartment_12" if rooms <= 2 else "apartment_3"
    return "apartment"


def _available(con: Any) -> bool:
    return bool(con.execute(
        # equivalent mutant: SQL keywords are case-insensitive
        "SELECT 1 FROM duckdb_tables() WHERE table_name = 'ref_rents'").fetchall())


def _connect() -> Any:
    from .opendata import _open_duckdb

    return _open_duckdb()


def resolve(city: str, department: Optional[str] = None) -> list[dict]:
    """The communes of the reference named `city`, whatever its spelling
    (`duck.commune_key`), at most ten. Several means the name is ambiguous.
    A name typed as an ad's label (« Nancy 54000 ») is read as its town."""
    key = commune_key(town_name(city))
    for code, name in _CITY_NAMES.items():
        if key == commune_key(name):
            return [{"insee": code, "commune": name, "department": code[:2]}]
    with closing(_connect()) as con:
        if not _available(con):
            return []
        named = commune_sql("commune")  # equivalent mutant: DuckDB ignores identifier case
        # B608: `named` is a fixed fragment, every value is bound.
        rows = con.execute(
            f"""SELECT DISTINCT code_commune, commune, departement FROM ref_rents
                WHERE {named} = ?
                  AND (? IS NULL OR departement = ?)
                ORDER BY code_commune LIMIT 10""",  # nosec B608
            [key, department, department]).fetchall()
    return [{"insee": c, "commune": n, "department": d} for c, n, d in rows]


_COLUMNS = """segment, rent_ppsqm, low_ppsqm, high_ppsqm, scope, n_obs_commune,
              n_obs_maille, r2_adj, year"""


def _row(con: Any, insee: str, segment: str) -> Optional[dict]:
    if insee in ARRONDISSEMENTS:
        # Paris, Lyon, Marseille: the mean of their arrondissements.
        cur = con.execute(
            """SELECT ? AS code_commune, ? AS commune, segment,
                      round(avg(rent_ppsqm), 2) AS rent_ppsqm,
                      round(avg(low_ppsqm), 2) AS low_ppsqm,
                      round(avg(high_ppsqm), 2) AS high_ppsqm,
                      'arrondissements' AS scope,
                      sum(n_obs_commune)::INTEGER AS n_obs_commune,
                      NULL::INTEGER AS n_obs_maille, min(r2_adj) AS r2_adj,
                      max(year) AS year, count(*) AS n_arrondissements
               FROM ref_rents WHERE segment = ? AND code_commune LIKE ? || '%'
               GROUP BY segment""",
            [insee, _CITY_NAMES[insee], segment, ARRONDISSEMENTS[insee]])
    else:
        cur = con.execute(
            f"""SELECT code_commune, commune, {_COLUMNS}, NULL AS n_arrondissements
                FROM ref_rents WHERE code_commune = ? AND segment = ? LIMIT 1""",
            [insee, segment])
    row = cur.fetchone()
    if row is None:
        return None
    # equivalent mutant: the row and its description come from one cursor, same length
    return dict(zip([d[0] for d in cur.description], row, strict=True))


def national_premium(property_type: Optional[str] = None, note: Optional[str] = None,
                     n_furnished: Optional[int] = None,
                     n_unfurnished: Optional[int] = None) -> dict[str, Any]:
    """The default premium; `note` says why the local one is not used."""
    notes = [note] if note else []
    if property_type == "house":
        notes.append("mesurée sur des appartements, appliquée à une maison par approximation")
    return {"pct": NATIONAL_PREMIUM_PCT, "origin": "national", "source": PREMIUM_SOURCE,
            "source_url": PREMIUM_URL, "n_furnished": n_furnished,
            "n_unfurnished": n_unfurnished, "note": " ; ".join(notes) or None}


def premium(insee: str, property_type: Optional[str] = None) -> dict[str, Any]:
    """What a furnished home asks over an unfurnished one in the commune, in %.

    Measured on our cached rentals when both sides hold enough of them at the
    same type and size, else the national figure. `origin` says which, `note`
    why."""
    kind = "house" if property_type == "house" else "apartment"
    try:
        bands = _premium_bands(insee, kind)
    except Exception as e:  # noqa: BLE001 — no listings cache: the national figure stands
        log.info("no local furnished premium: %s", type(e).__name__)
        bands = []
    n_with = sum(b["n_furnished"] for b in bands)
    n_without = sum(b["n_unfurnished"] for b in bands)
    if min(n_with, n_without) < PREMIUM_ADS:
        return national_premium(
            kind, f"trop peu d'annonces comparables dans la commune ({n_with} meublée(s), "
                  f"{n_without} non meublée(s), {PREMIUM_ADS} de chaque au moins)",
            n_with, n_without)
    weights = [min(b["n_furnished"], b["n_unfurnished"]) for b in bands]
    # equivalent mutant: the weights are made from the bands, one each
    pct = round((sum(w * b["furnished"] / b["unfurnished"] for w, b in zip(weights, bands, strict=True))
                 / sum(weights) - 1) * 100, 1)
    if not 0 < pct <= PREMIUM_MAX_PCT:
        # equivalent mutant: a gap between 0 and 1 % is accepted, it never comes here
        why = ("donnerait le meublé moins cher que le vide ou au même prix" if pct <= 0
               else "dépasse ce que des meubles expliquent")
        return national_premium(
            kind, f"mesure locale écartée ({pct:+g} %) : elle {why}, un effet de mélange "
                  "entre les annonces comparées", n_with, n_without)
    return {"pct": pct, "origin": "local",
            "source": f"annonces en cache de la commune, à type et surface comparables : "
                      f"{n_with} meublées contre {n_without} non meublées, sur un an",
            "source_url": None, "n_furnished": n_with, "n_unfurnished": n_without, "note": None}


def _premium_bands(insee: str, kind: str) -> list[dict]:
    """The surface bands where both sides hold enough ads, with their medians."""
    from . import yields
    from .duck import furnished_sql, query

    where, params = yields.commune_rentals(insee, None, kind)
    # equivalent mutant: SQL keywords and column names are case-insensitive
    band = "CASE " + " ".join(f"WHEN surface < {b} THEN {b}" for b in SURFACE_BANDS) + " ELSE 0 END"
    state = furnished_sql()
    # B608: the bands, the state column and `where` are fixed fragments, every value is bound.
    return query(
        f"""SELECT {band} AS band,
                   count(*) FILTER (WHERE {state} = 1) AS n_furnished,
                   count(*) FILTER (WHERE {state} = 0) AS n_unfurnished,
                   median(price / surface) FILTER (WHERE {state} = 1) AS furnished,
                   median(price / surface) FILTER (WHERE {state} = 0) AS unfurnished
            FROM lbc.listings WHERE {where}
            GROUP BY band
            HAVING n_furnished >= {BAND_ADS} AND n_unfurnished >= {BAND_ADS}
            ORDER BY band""",  # nosec B608
        tuple(params))


def reference(insee: str, property_type: Optional[str] = None,
              rooms: Optional[int] = None, surface: Optional[float] = None,
              furnished: Optional[bool] = None) -> Optional[dict]:
    """The commune's reference rent, and the monthly rent for `surface`.

    `furnished=True` raises it by the premium; None and False read the model
    as it is, a rent for an unfurnished let.

    None when the reference is not built in this DVF file, or does not know
    the commune. A T1-T2 / T3+ the reference lacks falls back to all flats,
    and says so.
    """
    insee = insee.strip().upper()
    asked = segment_for(property_type, rooms)
    with closing(_connect()) as con:
        if not _available(con):
            return None
        row = _lookup(con, insee, asked)
    if row is None:
        return None
    return _shape(row, asked, surface, furnished, premium(insee, property_type))


def _lookup(con: Any, insee: str, asked: str) -> Optional[dict]:
    """The row for segment `asked`, or all flats when a T1-T2 / T3+ is missing."""
    row = _row(con, insee, asked)
    if row is None and asked.startswith("apartment_"):
        row = _row(con, insee, "apartment")
    return row


def _state_caveats(furnished: Optional[bool], gap: dict) -> list[str]:
    """What the figure says of a furnished let."""
    if furnished is None:
        return ["location VIDE (non meublée) : un meublé se loue plus cher, ce chiffre ne le dit pas"]
    if not furnished:
        return ["loyer d'une location VIDE (non meublée)"]
    origin = ("mesurée sur les annonces de la commune" if gap["origin"] == "local"
              else "moyenne nationale, pas une mesure de la commune")
    lines = [f"loyer MEUBLÉ estimé : le loyer vide du modèle augmenté d'une prime de "
             f"{gap['pct']:g} % ({origin})",
             "pas d'intervalle à 95 % : celui du modèle ne vaut que pour une location vide"]
    return lines + ([f"prime du meublé : {gap['note']}"] if gap["note"] else [])


def _shape(row: dict, asked: str, surface: Optional[float],
           furnished: Optional[bool], gap: dict) -> dict:
    segment = row["segment"]
    unfurnished_rent = rent = row["rent_ppsqm"]
    low, high = row["low_ppsqm"], row["high_ppsqm"]
    if furnished:
        # The interval is the model's, on unfurnished lets: scaling it would
        # promise a coverage nobody computed.
        rent, low, high = round(rent * (1 + gap["pct"] / 100), 2), None, None
    caveats = [
        "loyer d'annonce CHARGES COMPRISES : pour rental_cashflow (loyer hors charges), "
        "passe ses charges récupérables en rent_charges_monthly, ou compte les charges "
        "de copropriété entières dans co_ownership_annual",
        *_state_caveats(furnished, gap),
        "modèle statistique sur les annonces, pas un bail signé : les loyers signés "
        "sont en général un peu plus bas",
    ]
    if asked != segment:
        caveats.append(f"pas d'indicateur « {SEGMENT_LABELS[asked]} » pour cette commune : "
                       f"chiffre de tous les appartements")
    if row["scope"] == "maille":
        caveats.append("trop peu d'annonces dans la commune : loyer prédit pour un groupe "
                       "de communes voisines (maille)")
    elif row["scope"] == "epci":
        caveats.append("trop peu d'annonces dans la commune : loyer prédit pour "
                       "l'intercommunalité entière (EPCI)")
    elif row["scope"] == "arrondissements":
        caveats.append(f"ville publiée par arrondissement : moyenne de "
                       f"{row['n_arrondissements']} arrondissements, l'écart entre eux "
                       "est large — passe le code de l'arrondissement")
    elif row["n_obs_commune"] is not None and row["n_obs_commune"] < THIN_OBS:
        caveats.append(f"seulement {row['n_obs_commune']} annonce(s) dans la commune")
    if row["r2_adj"] is not None and row["r2_adj"] < WEAK_R2:
        caveats.append(f"modèle peu explicatif ici (R² ajusté {row['r2_adj']:.2f}) : "
                       "ordre de grandeur seulement")

    out: dict[str, Any] = {
        "source": SOURCE,
        "year": row["year"],
        "insee": row["code_commune"],
        "commune": row["commune"],
        "segment": segment,
        "segment_label": SEGMENT_LABELS[segment],
        "charges": "comprises",
        "furnished": furnished,
        "premium": gap,
        "rent_ppsqm": rent,
        "unfurnished_rent_ppsqm": unfurnished_rent,
        "reference_surface": TYPICAL_SURFACE.get(segment),
        "interval_ppsqm": None if None in (low, high) else [low, high],
        "scope": row["scope"],
        "n_obs_commune": row["n_obs_commune"],
        "n_obs_maille": row["n_obs_maille"],
        "r2_adj": row["r2_adj"],
    }
    if surface is not None and surface > 0:
        out["estimate"] = {
            "surface": round(float(surface), 1),
            "rent_monthly": round(rent * surface),
            "low": round(low * surface) if low is not None else None,
            "high": round(high * surface) if high is not None else None,
        }
        typical = TYPICAL_SURFACE[segment]
        if surface < typical * 0.6:
            caveats.append(f"{surface:g} m² est bien plus petit que le logement type du modèle "
                           f"(~{typical:g} m²) : le loyer réel au m² est sans doute plus haut")
        elif surface > typical * 1.6:
            caveats.append(f"{surface:g} m² est bien plus grand que le logement type du modèle "
                           f"(~{typical:g} m²) : le loyer réel au m² est sans doute plus bas")
    out["caveats"] = caveats
    return out


def _commune(insee: Optional[str], city: Optional[str],
             department: Optional[str]) -> tuple[Optional[str], Optional[dict]]:
    """(INSEE code, None), or (None, the error to answer) when `city` names no
    commune, or several."""
    if insee:
        return insee, None
    if not city:
        return None, {"error": "city or insee is required"}
    found = resolve(city, department)
    if not found:
        return None, {"error": f"commune inconnue de la carte des loyers : {city}",
                      "hint": "passe le code INSEE (geocode le donne), ou reconstruis la "
                              "référence : arpent-init --refresh"}
    if len(found) > 1:
        return None, {"error": f"{len(found)} communes s'appellent {city} : précise insee "
                               f"ou department", "candidates": found}
    return found[0]["insee"], None


_BAD_TYPE = {"error": "property_type : apartment ou house (la carte des loyers "
                      "ne couvre que les logements)"}


def _no_reference(insee: str) -> dict:
    return {"error": f"pas de loyer de référence pour la commune {insee}",
            "hint": "la référence n'est peut-être pas encore construite dans ce "
                    "fichier DVF (arpent-init --status le dit)"}


def estimate(*, insee: Optional[str] = None, city: Optional[str] = None,
             department: Optional[str] = None, property_type: Optional[str] = None,
             rooms: Optional[int] = None, surface: Optional[float] = None,
             furnished: Optional[bool] = None) -> dict:
    """`rent_estimate`: resolve the commune, then read its reference."""
    if property_type not in (None, "apartment", "house"):
        return dict(_BAD_TYPE)
    insee, error = _commune(insee, city, department)
    if error is not None:
        return error
    assert insee is not None
    ref = reference(insee, property_type, rooms, surface, furnished)
    return _no_reference(insee) if ref is None else ref


def _number(value: Any, kind: type) -> Any:
    """`value` as a `kind` (a model may send "45" for 45), None left as None.
    A bool is no number, though Python counts it as one."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError
    # Through float: int("3.0") fails where int(float("3.0")) reads 3.
    return kind(float(value))


# Enough for every ad of one answer's listings card, with room to spare.
MAX_ITEMS = 50
# Said once for the whole batch, not once per dwelling.
_COMMUNE_KEYS = ("source", "year", "insee", "commune", "charges")


def estimate_many(items: list[dict], *, insee: Optional[str] = None,
                  city: Optional[str] = None, department: Optional[str] = None,
                  property_type: Optional[str] = None, rooms: Optional[int] = None,
                  furnished: Optional[bool] = None) -> dict:
    """`rent_estimate(items=[…])`: several dwellings of one commune in one call.

    The commune is resolved and the reference opened once; each segment is read
    once. What every dwelling shares (the commune, the source, the caveats all
    of them carry) is said once at the top; each entry of `estimates` keeps its
    own figures and its own caveats, in the order of `items`, with the `id` it
    was given. `property_type`, `rooms` and `furnished` are the defaults of an item that
    gives none; the premium is said once when all share it. A dwelling the reference cannot price is an entry with an
    `error`, not a failed call.
    """
    if not items:
        return {"error": "items est vide : un objet {surface, rooms, property_type, furnished, id} "
                         "par logement"}
    if len(items) > MAX_ITEMS:
        return {"error": f"{len(items)} logements : {MAX_ITEMS} au plus par appel"}
    insee, error = _commune(insee, city, department)
    if error is not None:
        return error
    assert insee is not None
    insee = insee.strip().upper()
    entries: list[dict] = []
    with closing(_connect()) as con:
        if not _available(con):
            return _no_reference(insee)
        rows: dict[str, Optional[dict]] = {}
        gaps: dict[bool, dict] = {}  # the premium of houses, and that of flats
        for item in items:
            item = item if isinstance(item, dict) else {}
            ptype = item.get("property_type") or property_type
            entry: dict[str, Any] = {} if item.get("id") is None else {"id": str(item["id"])}
            if ptype not in (None, "apartment", "house"):
                entries.append({**entry, **_BAD_TYPE})
                continue
            try:
                surface = _number(item.get("surface"), float)
                item_rooms = _number(item.get("rooms"), int)
            except (TypeError, ValueError):
                entries.append({**entry, "error": "surface et rooms : des nombres"})
                continue
            state = furnished if item.get("furnished") is None else item["furnished"]
            if state is not None and not isinstance(state, bool):
                entries.append({**entry, "error": "furnished : true (meublé) ou false (non meublé)"})
                continue
            item_rooms = rooms if item_rooms is None else item_rooms
            asked = segment_for(ptype, item_rooms)
            if asked not in rows:
                rows[asked] = _lookup(con, insee, asked)
            row = rows[asked]
            if row is None:
                entries.append({**entry, "error": f"pas de loyer de référence "
                                                  f"« {SEGMENT_LABELS[asked]} » ici"})
                continue
            # equivalent mutant: the flag only tells two premiums apart, either way round
            house = ptype == "house"
            if house not in gaps:
                gaps[house] = premium(insee, ptype)
            entries.append({**entry, **_shape(row, asked, surface, state, gaps[house])})
    priced = [e for e in entries if "error" not in e]
    if not priced:
        return {**_no_reference(insee), "estimates": entries}
    commune = {k: priced[0][k] for k in _COMMUNE_KEYS}
    # One premium for all, unless flats and houses are asked together.
    if all(e["premium"] == priced[0]["premium"] for e in priced):
        commune["premium"] = priced[0]["premium"]
        for e in priced:
            del e["premium"]
    shared = [c for c in priced[0]["caveats"] if all(c in e["caveats"] for e in priced)]
    for e in priced:
        for key in _COMMUNE_KEYS:
            del e[key]
        e["caveats"] = [c for c in e["caveats"] if c not in shared]
    return {**commune, "caveats": shared, "estimates": entries}
