"""Open-data sources to enrich listing analysis.

All endpoints are free, no API key. Light rate-limit handled by httpx
timeout + the upstream LLM-driven call frequency.

Sources
-------
* **DVF (Demandes de Valeurs Foncières)** — every notarial sale in
  France since 2014, published by Etalab. Queried from a local DuckDB
  file built by `docker/dvf/`, with the OpenDataSoft mirror of the same
  data used for per-commune market stats (no API key either way).
  Note: DVF does not cover Alsace-Moselle (57/67/68) — those
  departments use the livre foncier, not the cadastre.
* **DPE (ADEME)** — Diagnostic de Performance Energétique, base
  nationale des DPE-v2 logements existants.
    https://data.ademe.fr/data-fair/api/v1/datasets/dpe-v2-logements-existants/
* **Géorisques** — official portal for natural/technological risks
  (PPR inondation, sismicité, retrait-gonflement argiles, ICPE,
  radon, sols pollués, ...).
    https://georisques.gouv.fr/api/v1/
* **Tarifs réglementés électricité** (Tarif Bleu EDF) — ODRE open
  dataset, historique des tarifs HT/TTC.
    https://odre.opendatasoft.com/

These are queryable independently or chained with `geocode` / `search`
to compare a listing's asking price against real sold prices,
flag risks, and contextualize charges.
"""
from __future__ import annotations

import asyncio
import logging
import os
import statistics
from pathlib import Path
from typing import Any, Optional

import httpx
from pydantic import BaseModel
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from . import paths

log = logging.getLogger(__name__)

_UA = "arpent/0.1 (+opendata)"
_TIMEOUT = httpx.Timeout(20.0, connect=10.0)


# These endpoints are free public services with no SLA, and they do fall over:
# ADEME has answered 404 mid-migration, Géorisques and OpenDataSoft time out
# under load. One transient failure used to surface as a dead MCP tool.
#
# Retries cover transport errors and 5xx/429 only. A 4xx is a real answer
# ("no such commune") and retrying it just wastes time.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in _RETRY_STATUSES
    return isinstance(exc, (httpx.TransportError, httpx.TimeoutException))


def _log_retry(state) -> None:
    log.warning(
        "%s: attempt %d failed (%s) — retrying",
        getattr(state.fn, "__name__", "opendata call"),
        state.attempt_number,
        state.outcome.exception() if state.outcome else "?",
    )


def with_retry(fn):
    """Retry an async open-data call: 3 attempts, exponential backoff.

    `reraise=True` so the caller still sees the original httpx error rather
    than tenacity's wrapper — existing except-clauses keep working.
    """
    return retry(
        retry=retry_if_exception(_is_retryable),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4),
        before_sleep=_log_retry,
        reraise=True,
    )(fn)


# ---------- DVF (real estate sales) ----------
#
# Backend: a local DuckDB file built by `docker/dvf/` from Etalab's
# official geo-dvf yearly archives. We query that file in-process —
# no network at query time. `arpent-init` (arpent/bootstrap.py) builds it when
# missing and refreshes it when old; the worker runs it every day.
#
# Override the path with DVF_DB_PATH.
DVF_DB_PATH = os.path.expanduser(os.getenv(
    "DVF_DB_PATH",
    str(paths.dvf_home() / "dvf.duckdb"),
))


class DVFSale(BaseModel):
    date: Optional[str] = None
    nature: Optional[str] = None           # "Vente", "Vente en l'état futur", ...
    type_local: Optional[str] = None       # "Maison", "Appartement", "Local", "Dépendance"
    valeur_fonciere: Optional[float] = None
    surface_reelle_bati: Optional[float] = None
    nombre_pieces_principales: Optional[int] = None
    surface_terrain: Optional[float] = None
    adresse: Optional[str] = None
    code_postal: Optional[str] = None
    commune: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    price_per_sqm: Optional[float] = None


def _to_float(x: Any) -> Optional[float]:
    try:
        if x in (None, "", "NULL"):
            return None
        return float(x)
    except (TypeError, ValueError):
        return None


def _to_int(x: Any) -> Optional[int]:
    try:
        if x in (None, "", "NULL"):
            return None
        return int(float(x))
    except (TypeError, ValueError):
        return None


def _normalize_dvf(row: dict) -> DVFSale:
    vf = _to_float(row.get("valeur_fonciere"))
    surf = _to_float(row.get("surface_reelle_bati"))
    ppsqm = vf / surf if (vf and surf and surf > 5) else None
    num = row.get("numero_voie") or ""
    voie = " ".join(filter(None, [row.get("type_voie"), row.get("voie")]))
    addr = " ".join(filter(None, [str(num).strip(), voie.strip()])) or None
    return DVFSale(
        date=row.get("date_mutation"),
        nature=row.get("nature_mutation"),
        type_local=row.get("type_local"),
        valeur_fonciere=vf,
        surface_reelle_bati=surf,
        nombre_pieces_principales=_to_int(row.get("nombre_pieces_principales")),
        surface_terrain=_to_float(row.get("surface_terrain")),
        adresse=addr,
        code_postal=row.get("code_postal"),
        commune=row.get("nom_commune") or row.get("commune"),
        lat=_to_float(row.get("lat")),
        lng=_to_float(row.get("lon") or row.get("lng")),
        price_per_sqm=ppsqm,
    )


def _open_duckdb():
    """Open the local DVF DuckDB file (lazy import: duckdb only needed
    when DVF is actually queried)."""
    import duckdb  # type: ignore

    if not Path(DVF_DB_PATH).exists():
        raise RuntimeError(
            f"DVF DuckDB file not found at {DVF_DB_PATH}. "
            f"The worker builds it at start (or run arpent-init; set DVF_DB_PATH "
            f"to use an existing .duckdb file)."
        )
    return duckdb.connect(DVF_DB_PATH, read_only=True)


def _dvf_query(
    code_postal: Optional[str],
    code_commune: Optional[str],
    nom_commune: Optional[str],
    type_local: Optional[str],
    year_min: Optional[int],
    year_max: Optional[int],
    limit: int,
) -> list[dict]:
    where: list[str] = []
    params: list[Any] = []
    if code_postal:
        where.append("code_postal = ?")
        params.append(str(code_postal))
    if code_commune:
        where.append("code_commune = ?")
        params.append(str(code_commune))
    if nom_commune:
        where.append("LOWER(nom_commune) = LOWER(?)")
        params.append(nom_commune)
    if type_local:
        where.append("LOWER(type_local) = LOWER(?)")
        params.append(type_local)
    if year_min is not None:
        where.append("year >= ?")
        params.append(int(year_min))
    if year_max is not None:
        where.append("year <= ?")
        params.append(int(year_max))
    if not where:
        raise ValueError("DVF: provide at least one filter (code_postal, "
                         "code_commune, nom_commune, ...)")

    sql = f"""
        SELECT
            CAST(date_mutation AS VARCHAR) AS date,
            nature_mutation                 AS nature,
            type_local,
            valeur_fonciere,
            surface_reelle_bati,
            nombre_pieces_principales,
            surface_terrain,
            trim(coalesce(adresse_numero,'') || ' ' || coalesce(adresse_nom_voie,''))
                                            AS adresse,
            code_postal,
            nom_commune                     AS commune,
            latitude                        AS lat,
            longitude                       AS lng,
            price_per_sqm
        FROM dvf
        WHERE {' AND '.join(where)}
          AND nature_mutation IN ('Vente', 'Vente en l''état futur d''achèvement')
        ORDER BY date_mutation DESC
        LIMIT ?
    """
    params.append(int(limit))

    con = _open_duckdb()
    try:
        cur = con.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row, strict=True)) for row in cur.fetchall()]
    finally:
        con.close()


async def dvf_search(
    code_postal: Optional[str] = None,
    code_commune: Optional[str] = None,
    nom_commune: Optional[str] = None,
    code_insee: Optional[str] = None,
    type_local: Optional[str] = None,
    year_min: Optional[int] = None,
    year_max: Optional[int] = None,
    limit: int = 200,
) -> list[DVFSale]:
    """Query DVF transactions from the local DuckDB (built via
    `docker/dvf`). At least one of (code_postal, code_commune,
    nom_commune, code_insee) is required."""
    if code_insee and not code_commune:
        code_commune = code_insee

    # DuckDB is sync; offload to a thread so we don't block the event loop.
    rows = await asyncio.to_thread(
        _dvf_query,
        code_postal, code_commune, nom_commune,
        type_local, year_min, year_max, limit,
    )
    return [DVFSale(**r) for r in rows]


def _datasets(con: Any) -> list[dict]:
    """The date of each reference dataset, as `arpent-init` recorded it."""
    # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
    # (the table name compared as a value stays in lower case, on the next line)
    if not con.execute("SELECT 1 FROM duckdb_tables() "
                       # equivalent mutant: SQL keywords are case-insensitive
                       "WHERE table_name = 'arpent_datasets'").fetchall():
        return []  # built by hand, never through arpent-init
    rows = con.execute(
        # equivalent mutant: SQL keywords and DuckDB identifiers are case-insensitive
        "SELECT name, edition, built_at, complete FROM arpent_datasets ORDER BY name"
    ).fetchall()
    # arpent-init dates every row it writes: built_at is never NULL.
    return [{"name": n, "data_until": e, "built_at": str(b), "complete": c}
            for n, e, b, c in rows]


async def dvf_db_info() -> dict:
    """Return rows/year + freshness info about the local DuckDB."""
    def _q():
        con = _open_duckdb()
        try:
            years = con.execute(
                "SELECT year, count(*) AS n, max(date_mutation) AS last_mutation "
                "FROM dvf GROUP BY year ORDER BY year"
            ).fetchall()
            total = con.execute("SELECT count(*) FROM dvf").fetchone()[0]
            return {
                "db_path": DVF_DB_PATH,
                "total_rows": total,
                "datasets": _datasets(con),
                "by_year": [
                    {"year": y, "rows": n,
                     "last_mutation": str(lm) if lm else None}
                    for y, n, lm in years
                ],
            }
        finally:
            con.close()

    return await asyncio.to_thread(_q)


def dvf_aggregate(sales: list[DVFSale]) -> dict:
    """count + mean/median price-per-sqm + price stats."""
    ppsqm = [s.price_per_sqm for s in sales if s.price_per_sqm]
    prices = [s.valeur_fonciere for s in sales if s.valeur_fonciere]
    surfaces = [s.surface_reelle_bati for s in sales if s.surface_reelle_bati]

    def _agg(xs: list[float]) -> dict:
        if not xs:
            return {"count": 0}
        xs_sorted = sorted(xs)
        return {
            "count": len(xs),
            "mean": round(statistics.mean(xs), 2),
            "median": round(statistics.median(xs), 2),
            "p25": round(xs_sorted[len(xs_sorted) // 4], 2),
            "p75": round(xs_sorted[(3 * len(xs_sorted)) // 4], 2),
            "min": round(min(xs), 2),
            "max": round(max(xs), 2),
        }

    return {
        "price_per_sqm": _agg(ppsqm),
        "valeur_fonciere": _agg(prices),
        "surface_reelle_bati": _agg(surfaces),
    }


# ---------- Géorisques (flood / seismic / industrial / pollution) ----------

GEORISQUES_BASE = "https://www.georisques.gouv.fr/api/v1"


# Available risk endpoints. Each accepts code_insee (or lat/lon for some).
_GEORISQUES_ENDPOINTS = {
    "gaspar":          "/gaspar/risques",                    # natural+tech risks summary
    "ppr":             "/gaspar/ppr",                        # plans de prévention des risques
    "catnat":          "/gaspar/catnat",                     # arrêtés de catastrophe naturelle
    "tri":             "/gaspar/tri",                        # territoires risque inondation
    "azi":             "/gaspar/azi",                        # atlas zones inondables
    "sismicite":       "/zonage_sismique",                   # zone sismique réglementaire
    "rga":             "/rga",                               # retrait-gonflement argiles
    "icpe":            "/installations_classees",            # sites ICPE (Seveso etc.)
    "sis":             "/sis",                               # sols pollués (SIS)
    "radon":           "/radon",                             # potentiel radon
    "mvt":             "/mvt",                               # mouvements de terrain
    "cavites":         "/cavites",                           # cavités souterraines
}


@with_retry
async def georisques(
    kind: str,
    code_insee: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    rayon_m: int = 1000,
    limit: int = 50,
) -> dict:
    """Query a Géorisques endpoint. `kind` ∈ available kinds (see list)."""
    if kind not in _GEORISQUES_ENDPOINTS:
        raise ValueError(f"unknown georisques kind: {kind}. "
                         f"Choices: {sorted(_GEORISQUES_ENDPOINTS)}")
    path = _GEORISQUES_ENDPOINTS[kind]
    params: dict[str, Any] = {"page": 1, "page_size": min(limit, 100)}
    if code_insee:
        params["code_insee"] = code_insee
    if lat is not None and lng is not None:
        params["latlon"] = f"{lng},{lat}"
        params["rayon"] = rayon_m

    url = f"{GEORISQUES_BASE}{path}"
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(url, params=params)
        r.raise_for_status()
        return r.json()


def georisques_kinds() -> list[str]:
    return sorted(_GEORISQUES_ENDPOINTS.keys())


# ---------- Tarifs réglementés électricité (Tarif Bleu) ----------

# CRE open-data CSVs (one per option). Authoritative historic series
# of regulated electricity tariffs published by the Commission de
# Régulation de l'Energie.
CRE_TARIF_BASE = "https://www.cre.fr/fileadmin/Documents/Open_data/Marches_de_detail"
_CRE_OPTIONS = {
    "base":  f"{CRE_TARIF_BASE}/Option_Base.csv",
    "hphc":  f"{CRE_TARIF_BASE}/Option_HPHC.csv",
    "tempo": f"{CRE_TARIF_BASE}/Option_Tempo.csv",
}


def _parse_fr_float(s: str) -> Optional[float]:
    if not s:
        return None
    try:
        return float(s.replace(",", ".").strip())
    except ValueError:
        return None


def _parse_fr_date_year(s: str) -> Optional[int]:
    # dd/mm/yyyy
    try:
        return int(s.strip().split("/")[-1])
    except (ValueError, IndexError):
        return None


@with_retry
async def electricity_tariff(
    option: str = "base",
    puissance_kva: Optional[int] = None,
    year_min: Optional[int] = None,
    limit: int = 50,
) -> list[dict]:
    """Historic Tarif Bleu (regulated electricity) from CRE open data.

    Args:
        option: "base" | "hphc" | "tempo"
        puissance_kva: filter by subscribed power (3, 6, 9, 12, 15, ...)
        year_min: keep tariffs in effect from this year onward
        limit: max rows (most recent first)

    Each row: {date_debut, date_fin, p_souscrite, part_fixe_ht/ttc,
    part_variable_ht/ttc}. Variable parts are €/kWh, fixed parts €/year.
    """
    opt = option.lower()
    if opt not in _CRE_OPTIONS:
        raise ValueError(f"unknown option: {option}. Choices: {sorted(_CRE_OPTIONS)}")

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(_CRE_OPTIONS[opt])
        r.raise_for_status()
        text = r.text

    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    header = [h.strip().lower() for h in lines[0].split(";")]
    rows: list[dict] = []
    for ln in lines[1:]:
        cells = ln.split(";")
        if len(cells) != len(header):
            continue
        row: dict[str, Any] = dict(zip(header, cells, strict=True))
        if puissance_kva is not None:
            try:
                if int(row.get("p_souscrite", "-1")) != puissance_kva:
                    continue
            except ValueError:
                continue
        if year_min is not None:
            y = _parse_fr_date_year(row.get("date_debut", ""))
            if y is None or y < year_min:
                continue
        for k in ("part_fixe_ht", "part_fixe_ttc",
                  "part_variable_ht", "part_variable_ttc"):
            if k in row:
                row[k] = _parse_fr_float(row[k])
        try:
            row["p_souscrite"] = int(row["p_souscrite"])
        except (KeyError, ValueError):
            pass
        row["option"] = opt
        rows.append(row)

    # Most recent first by date_debut (dd/mm/yyyy → reverse-iso for sort)
    def _iso(d: str) -> str:
        parts = d.split("/")
        return f"{parts[2]}-{parts[1]}-{parts[0]}" if len(parts) == 3 else ""

    rows.sort(key=lambda r: _iso(r.get("date_debut", "")), reverse=True)
    return rows[:limit]


# ---------- INSEE code lookup helper ----------

@with_retry
async def insee_from_postal(code_postal: str) -> list[dict]:
    """Resolve a code postal to INSEE commune codes (one CP → N communes).
    Uses geo.api.gouv.fr (free, official)."""
    url = "https://geo.api.gouv.fr/communes"
    params = {"codePostal": code_postal, "fields": "nom,code,codesPostaux,centre"}
    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(url, params=params)
        r.raise_for_status()
        return r.json()


# ---------- DPE (Diagnostic de Performance Energétique — ADEME) ----------
#
# ADEME publishes the national DPE database via data.ademe.fr (data-fair).
# No API key required. We query the "logements existants" dataset.
#
# ADEME migrated it away from the readable `dpe-v2-logements-existants` slug
# to an opaque generated id, and renamed every field to snake_case at the
# same time. The old slug now 404s. Since they can do that again, the id is
# overridable via DPE_DATASET_ID and `_resolve_dpe_dataset` re-discovers it
# by title on a 404 rather than leaving the tool dead.

_DPE_BASE = "https://data.ademe.fr/data-fair/api/v1/datasets"
_DPE_DATASET = os.getenv("DPE_DATASET_ID", "meg-83tjwtg8dyz4vv7h1dqe")
_DPE_DATASET_TITLE = "DPE Logements existants"
_DPE_FIELDS = ",".join([
    "numero_dpe",
    "date_etablissement_dpe",
    "etiquette_dpe",
    "etiquette_ges",
    "conso_5_usages_par_m2_ep",       # kWh EP/(m²·an)
    "emission_ges_5_usages_par_m2",   # kg CO2eq/(m²·an)
    "surface_habitable_logement",
    "adresse_ban",
    "nom_commune_ban",
    "code_postal_ban",
    "_geopoint",
])


async def _resolve_dpe_dataset(client: httpx.AsyncClient) -> Optional[str]:
    """Re-discover the DPE dataset id by title after ADEME moves it."""
    try:
        r = await client.get(
            _DPE_BASE,
            params={"q": _DPE_DATASET_TITLE, "size": 10, "select": "id,title"},
            headers={"User-Agent": _UA},
        )
        r.raise_for_status()
        for d in r.json().get("results", []):
            if (d.get("title") or "").startswith(_DPE_DATASET_TITLE):
                log.warning(
                    "ADEME DPE dataset moved: %s -> %s (set DPE_DATASET_ID to pin it)",
                    _DPE_DATASET, d["id"],
                )
                return d["id"]
    except Exception as e:
        log.warning("DPE dataset re-discovery failed: %s: %s", type(e).__name__, e)
    return None


class DPERecord(BaseModel):
    adresse: Optional[str] = None
    commune: Optional[str] = None
    code_postal: Optional[str] = None
    etiquette_dpe: Optional[str] = None       # A–G
    etiquette_ges: Optional[str] = None       # A–G
    consommation_energie: Optional[float] = None   # kWh EP/(m²·an)
    emission_ges: Optional[float] = None           # kg CO2eq/(m²·an)
    surface: Optional[float] = None
    date_dpe: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None


def _parse_dpe_row(item: dict) -> DPERecord:
    surf = _to_float(item.get("surface_habitable_logement"))
    dpe = (item.get("etiquette_dpe") or "").strip().upper() or None
    ges = (item.get("etiquette_ges") or "").strip().upper() or None
    lat, lng = None, None
    gp = item.get("_geopoint")
    if isinstance(gp, str) and "," in gp:
        parts = gp.split(",", 1)
        lat = _to_float(parts[0])
        lng = _to_float(parts[1])
    return DPERecord(
        adresse=item.get("adresse_ban"),
        commune=item.get("nom_commune_ban"),
        code_postal=item.get("code_postal_ban"),
        etiquette_dpe=dpe,
        etiquette_ges=ges,
        consommation_energie=_to_float(item.get("conso_5_usages_par_m2_ep")),
        emission_ges=_to_float(item.get("emission_ges_5_usages_par_m2")),
        surface=surf,
        date_dpe=item.get("date_etablissement_dpe"),
        lat=lat,
        lng=lng,
    )


@with_retry
async def dpe_search(
    commune: Optional[str] = None,
    code_postal: Optional[str] = None,
    address: Optional[str] = None,
    surface_min: Optional[float] = None,
    surface_max: Optional[float] = None,
    etiquettes: Optional[list] = None,
    limit: int = 100,
) -> list[DPERecord]:
    """Fetch DPE certificates from ADEME (logements existants, depuis 2021).

    At least one of commune / code_postal is required.
    Results sorted by date DESC (most recent DPE first).
    """
    global _DPE_DATASET

    qs_parts: list[str] = []
    if commune:
        # data-fair `qs` is a Lucene query — matching is case-insensitive.
        qs_parts.append(f'nom_commune_ban:"{commune}"')
    if code_postal:
        qs_parts.append(f'code_postal_ban:"{code_postal}"')

    params: dict[str, Any] = {
        "size": min(limit, 10000),
        "select": _DPE_FIELDS,
        "sort": "-date_etablissement_dpe",
    }
    if qs_parts:
        params["qs"] = " AND ".join(qs_parts)
    if address:
        params["q"] = address
        params["q_fields"] = "adresse_ban"

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(f"{_DPE_BASE}/{_DPE_DATASET}/lines", params=params)
        if r.status_code == 404:
            # ADEME moved the dataset again — find it and retry once.
            new_id = await _resolve_dpe_dataset(c)
            # Not found and no new home: the 404 below raises.
            if new_id:
                _DPE_DATASET = new_id
                r = await c.get(f"{_DPE_BASE}/{new_id}/lines", params=params)
        r.raise_for_status()
        data = r.json()

    results: list[DPERecord] = []
    for item in data.get("results", []):
        rec = _parse_dpe_row(item)
        if surface_min is not None and (rec.surface is None or rec.surface < surface_min):
            continue
        if surface_max is not None and (rec.surface is None or rec.surface > surface_max):
            continue
        if etiquettes and rec.etiquette_dpe not in {e.upper() for e in etiquettes}:
            continue
        results.append(rec)
    return results


def dpe_aggregate(records: list[DPERecord]) -> dict:
    """Distribution A–G + energy consumption stats over a DPE set."""
    dist: dict[str, int] = {}
    consumptions: list[float] = []
    for r in records:
        if r.etiquette_dpe:
            dist[r.etiquette_dpe] = dist.get(r.etiquette_dpe, 0) + 1
        if r.consommation_energie and r.consommation_energie > 0:
            consumptions.append(r.consommation_energie)

    energy: Optional[dict] = None
    if consumptions:
        cs = sorted(consumptions)
        n = len(cs)
        energy = {
            "median_kwh_m2_an": round(statistics.median(cs), 1),
            "mean_kwh_m2_an": round(statistics.mean(cs), 1),
            "p25_kwh_m2_an": round(cs[n // 4], 1),
            "p75_kwh_m2_an": round(cs[(3 * n) // 4], 1),
        }
    return {
        "count": len(records),
        "distribution_dpe": dist,
        "energy_consumption": energy,
    }


# The map's panels read the same dataset two more ways: the exact A→G count
# of a whole commune (or a box) through data-fair's `values_agg` — every DPE,
# not a sample of the latest hundred — and the certificates of one address.

DPE_LABELS = "ABCDEFG"

_DPE_ADDRESS_FIELDS = ",".join([
    "numero_dpe",
    "date_etablissement_dpe",
    "etiquette_dpe",
    "etiquette_ges",
    "conso_5_usages_par_m2_ep",
    "surface_habitable_logement",
    "type_energie_principale_chauffage",
    "numero_etage_appartement",
    "complement_adresse_logement",
    "type_batiment",
    "adresse_ban",
    "identifiant_ban",
    "_geopoint",
])


async def _dpe_get(endpoint: str, params: dict[str, Any]) -> dict:
    """One call on the DPE dataset, following ADEME if it moved the dataset."""
    global _DPE_DATASET

    async with httpx.AsyncClient(timeout=_TIMEOUT, headers={"User-Agent": _UA}) as c:
        r = await c.get(f"{_DPE_BASE}/{_DPE_DATASET}/{endpoint}", params=params)
        if r.status_code == 404:
            new_id = await _resolve_dpe_dataset(c)
            # Not found and no new home: the 404 below raises.
            if new_id:
                _DPE_DATASET = new_id
                r = await c.get(f"{_DPE_BASE}/{new_id}/{endpoint}", params=params)
        r.raise_for_status()
        return dict(r.json() or {})


@with_retry
async def dpe_distribution(
    *,
    code_insee: Optional[str] = None,
    bbox: Optional[tuple[float, float, float, float]] = None,
) -> dict:
    """Every DPE label of a commune (INSEE code) or of a box (west, south, east,
    north), counted by ADEME: `{counts: {A..G}, total, passoires_pct}`.

    `passoires_pct` is the share of F and G — the « passoires thermiques » the
    rental ban targets — over the labelled DPE, None when there is none.
    """
    if not code_insee and bbox is None:
        raise ValueError("dpe_distribution: code_insee or bbox is required")
    params: dict[str, Any] = {"field": "etiquette_dpe", "agg_size": 20, "size": 0}
    if code_insee:
        params["qs"] = f'code_insee_ban:"{code_insee}"'
    if bbox is not None:
        params["bbox"] = ",".join(f"{v:.6f}" for v in bbox)
    data = await _dpe_get("values_agg", params)
    counts = dict.fromkeys(DPE_LABELS, 0)
    for agg in data.get("aggs") or []:
        label = str(agg.get("value") or "").strip().upper()
        if label in counts:
            counts[label] += int(agg.get("total") or 0)
    total = sum(counts.values())
    passoires = counts["F"] + counts["G"]
    return {
        "counts": counts,
        "total": total,
        "passoires_pct": round(100.0 * passoires / total, 1) if total else None,
    }


def _parse_dpe_address_row(item: dict) -> dict:
    floor = _to_int(item.get("numero_etage_appartement"))
    return {
        "numero_dpe": item.get("numero_dpe"),
        "etiquette_dpe": (item.get("etiquette_dpe") or "").strip().upper() or None,
        "etiquette_ges": (item.get("etiquette_ges") or "").strip().upper() or None,
        "surface": _to_float(item.get("surface_habitable_logement")),
        "conso_kwh_m2": _to_float(item.get("conso_5_usages_par_m2_ep")),
        "energie": item.get("type_energie_principale_chauffage") or None,
        "date": item.get("date_etablissement_dpe") or None,
        "etage": floor,
        "complement": (item.get("complement_adresse_logement") or "").strip() or None,
        "type_batiment": item.get("type_batiment") or None,
        "adresse": item.get("adresse_ban") or None,
        "identifiant_ban": item.get("identifiant_ban") or None,
    }


@with_retry
async def dpe_at_address(
    *,
    ban_ids: Optional[list[str]] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    radius_m: int = 20,
    limit: int = 300,
) -> list[dict]:
    """The DPE certificates of a building, most recent first.

    By BAN address id when the caller knows the building's addresses (the RNB
    gives them: exact), else around a point (`radius_m` metres: the DPE are
    geolocated on their BAN address, so a small radius catches the door).
    """
    params: dict[str, Any] = {
        "size": min(limit, 1000),
        "select": _DPE_ADDRESS_FIELDS,
        "sort": "-date_etablissement_dpe",
    }
    ids = [i for i in (ban_ids or []) if i]
    if ids:
        quoted = " OR ".join(f'"{i}"' for i in ids[:20])
        params["qs"] = f"identifiant_ban:({quoted})"
    elif lat is not None and lng is not None:
        params["geo_distance"] = f"{lng:.6f},{lat:.6f},{int(radius_m)}m"
    else:
        raise ValueError("dpe_at_address: ban_ids or lat/lng is required")
    data = await _dpe_get("lines", params)
    return [_parse_dpe_address_row(item) for item in data.get("results") or []]


# ---------- Marché immobilier (OpenDataSoft DVF) ----------
#
# Uses the free OpenDataSoft API (public.opendatasoft.com) to fetch
# real-estate transaction statistics per commune. No API key needed.
# Same source data as Pappers Immobilier (Etalab DVF), always up-to-date.
#
_ODS_BASE = (
    "https://public.opendatasoft.com/api/explore/v2.1/catalog/datasets"
    "/buildingref-france-demande-de-valeurs-foncieres-geolocalisee-millesime/records"
)
_ODS_TYPE: dict[str, str] = {
    "apartment": "Appartement",
    "house":     "Maison",
    "land":      "Terrain",
    "other":     "Local industriel. commercial ou assimilé",
}


def _ods_commune_where(commune: str, property_type: Optional[str]) -> str:
    """Build the ODSQL `where` clause selecting a commune's sale records.

    Three things a naive `com_name='<Commune>'` gets wrong:

    * `com_name` matching is case-SENSITIVE, and title-casing mangles
      compound names — "Aix-en-Provence" becomes "Aix-En-Provence" and
      matches zero rows. Compare on `lower(com_name)` instead.
    * Paris, Lyon and Marseille are stored per arrondissement
      ("Lyon 6e Arrondissement"), so an exact match alone returns nothing
      for the three largest cities in France. Accept the "<name> " prefix
      too. `startswith` only accepts a raw field, hence the capitalised
      literal — harmless for every other commune, which won't match it.
    * ODSQL has no escape sequence for a quote inside a string literal.
      Single-quoted literals break on "L'Haÿ-les-Roses", so use the
      double-quoted form and drop any embedded `"` / `\\` — otherwise a
      crafted commune name escapes the clause (`"a" OR 1=1 OR "b"`
      matches the whole 38M-row dataset).
    """
    name = commune.strip().replace('"', "").replace("\\", "").lower()
    capitalized = name[:1].upper() + name[1:]
    parts = [
        f'(lower(com_name)="{name}" OR startswith(com_name,"{capitalized} "))',
        "surface_reelle_bati>9",
        "valeur_fonciere>5000",
        "nature_mutation='Vente'",
    ]
    type_local = _ODS_TYPE.get(property_type or "")
    if type_local:
        parts.append(f"type_local='{type_local}'")
    return " AND ".join(parts)


class ODSMarket(BaseModel):
    """Market price statistics for a commune — sourced from OpenDataSoft DVF."""
    commune: Optional[str] = None
    code_postal: Optional[str] = None
    type_bien: Optional[str] = None
    nb_transactions: Optional[int] = None
    prix_median_m2: Optional[float] = None
    prix_moyen_m2: Optional[float] = None
    prix_p25_m2: Optional[float] = None
    prix_p75_m2: Optional[float] = None
    surface_mediane: Optional[float] = None
    annee_min: Optional[int] = None
    annee_max: Optional[int] = None


@with_retry
async def ods_market_stats(
    commune: Optional[str] = None,
    code_postal: Optional[str] = None,
    property_type: Optional[str] = None,
    sample: int = 500,
) -> Optional[ODSMarket]:
    """Fetch market price stats from OpenDataSoft (free DVF data, no API key).

    Returns None when the commune has no DVF coverage (notably Alsace-Moselle,
    departments 57/67/68) or the upstream call fails.
    """
    if not commune:
        return None

    where = _ods_commune_where(commune, property_type)

    # ODS caps at 100 records per request — paginate to reach `sample`
    _ODS_PAGE = 100
    pages = max(1, (sample + _ODS_PAGE - 1) // _ODS_PAGE)
    base_params: dict[str, Any] = {
        "where": where,
        "select": "valeur_fonciere,surface_reelle_bati,date_mutation,code_postal",
        "limit": _ODS_PAGE,
        "order_by": "date_mutation DESC",
    }

    records: list[dict] = []
    total_count: Optional[int] = None
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as c:
            for page in range(pages):
                params = {**base_params, "offset": page * _ODS_PAGE}
                r = await c.get(_ODS_BASE, params=params, headers={"User-Agent": _UA})
                r.raise_for_status()
                data = r.json()
                if total_count is None:
                    total_count = data.get("total_count")
                batch = data.get("results", [])
                records.extend(batch)
                if len(batch) < _ODS_PAGE:
                    break  # no more pages
    except Exception as e:
        # Without this the caller cannot tell "commune not in DVF" from
        # "the request blew up" — both used to surface as a bare None.
        log.warning("ods_market_stats(%r) failed: %s: %s", commune, type(e).__name__, e)
        return None

    if not records:
        return None

    ppsqms: list[float] = []
    surfaces: list[float] = []
    years: list[int] = []
    postals: list[str] = []

    for rec in records:
        v = _to_float(rec.get("valeur_fonciere"))
        s = _to_float(rec.get("surface_reelle_bati"))
        if v and s and s > 0:
            ppsqm = v / s
            if 300 < ppsqm < 30000:
                ppsqms.append(ppsqm)
                surfaces.append(s)
        date = rec.get("date_mutation") or ""
        if date:
            try:
                years.append(int(date[:4]))
            except ValueError:
                pass
        if rec.get("code_postal"):
            postals.append(str(rec["code_postal"]))

    if not ppsqms:
        return None

    ppsqms.sort()
    surfaces.sort()
    n = len(ppsqms)

    return ODSMarket(
        commune=commune.strip(),
        code_postal=postals[0] if postals else code_postal,
        type_bien=_ODS_TYPE.get(property_type or ""),
        nb_transactions=total_count or n,
        prix_median_m2=round(statistics.median(ppsqms), 0),
        prix_moyen_m2=round(statistics.mean(ppsqms), 0),
        prix_p25_m2=round(ppsqms[n // 4], 0),
        prix_p75_m2=round(ppsqms[(3 * n) // 4], 0),
        surface_mediane=round(statistics.median(surfaces), 0) if surfaces else None,
        annee_min=min(years) if years else None,
        annee_max=max(years) if years else None,
    )
