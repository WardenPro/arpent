"""`/api/v1/map/*` — the map page's data (lot 6)."""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import Field

from ... import coverage, living
from ...tools import map_building, map_communes, map_pois, map_sections, map_zones
from ...tools.cache_search import CacheFilters
from ..schemas import (
    ApiError,
    BuildingSheet,
    CommunesMap,
    Coverage,
    Living,
    MapListings,
    MapPois,
    Place,
    SectionsMap,
    ZoneCompare,
)
from .listings import _UNAVAILABLE, _run, coverage_of

router = APIRouter(prefix="/api/v1/map", tags=["map"])

BBOX = r"^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}$"
# One to four codes, commune (« 33063 », « 2A004 ») or section (« 33063000HT »):
# INSEE code, then optionally a three-digit prefix and a two-character section.
_ZONE = r"\d[\dAB]\d{3}(\d{3}[0-9A-Z]{2})?"
ZONE_CODES = rf"^{_ZONE}(,{_ZONE}){{0,3}}$"


_FURNISHED = ("loyers : true les seuls meublés, false les seuls non meublés ; absent, tous, avec "
              "la répartition dans by_furnishing")


def parse_bbox(raw: str) -> tuple[float, float, float, float]:
    # The pattern guarantees four numbers. An empty, inverted or off-planet
    # box is not an error: it simply contains no commune.
    w, s, e, n = (float(v) for v in raw.split(","))
    return w, s, e, n


@router.get("/communes", response_model=CommunesMap, responses=_UNAVAILABLE)
async def communes(
    bbox: Annotated[str, Query(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")],
    kind: Literal["for_sale", "for_rent"] = "for_sale",
    furnished: Annotated[Optional[bool], Query(description=_FURNISHED)] = None,
) -> Any:
    """Prix de vente ou loyers mensuels demandés au m² et annonces actives par commune."""
    box = parse_bbox(bbox)
    return await _run(map_communes.communes, box, kind, furnished)


class MapListingsQuery(CacheFilters):
    """The explorer's filters, minus its order and page, plus the box shown.
    Immobilier only: a car has no place on the price map."""

    bbox: str = Field(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")
    kind: Literal["for_sale", "for_rent"] = "for_sale"


@router.get("/listings", response_model=MapListings, responses=_UNAVAILABLE)
async def listings(q: Annotated[MapListingsQuery, Query()]) -> Any:
    """Les annonces actives de la zone affichée qui répondent aux filtres, une épingle chacune."""
    box = parse_bbox(q.bbox)
    return await _run(map_communes.listings, box, q)


@router.get("/pois", response_model=MapPois, responses=_UNAVAILABLE)
async def pois(
    bbox: Annotated[str, Query(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")],
) -> Any:
    """Gares SNCF et écoles de la zone affichée : le référentiel de la recherche par proximité."""
    return await _run(map_pois.pois, parse_bbox(bbox))


@router.get("/sections", response_model=SectionsMap, responses=_UNAVAILABLE)
async def sections(
    bbox: Annotated[str, Query(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")],
    kind: Literal["all", "apartment", "house"] = "all",
) -> Any:
    """Médiane €/m² des ventes par section cadastrale dans la zone affichée (contours Etalab)."""
    return await _run(map_sections.sections, parse_bbox(bbox), kind)


@router.get("/zones/compare", response_model=ZoneCompare)
async def compare_zones(
    codes: Annotated[str, Query(max_length=60, pattern=ZONE_CODES,
                                description="communes (INSEE) et/ou sections, séparées par des virgules ; la première est la référence")],
    kind: Literal["all", "apartment", "house"] = "all",
    furnished: Annotated[Optional[bool], Query(description=_FURNISHED)] = None,
) -> Any:
    """Zones comparables : prix, loyers, DPE, cadre de vie, sécurité et santé, zone par zone."""
    # The pattern already holds every rule parse_codes checks; it also dedupes.
    return await map_zones.compare(map_zones.parse_codes(codes), kind, furnished)


@router.get("/living/{insee}", response_model=Living,
            responses={**_UNAVAILABLE, 404: {"model": ApiError, "description": "commune inconnue"}})
async def living_conditions(insee: Annotated[str, Path(pattern=r"^\d[\dAB]\d{3}$")]) -> Any:
    """Cadre de vie d'une commune : classement, délinquance enregistrée, urgences les plus proches."""
    found = await _run(living.commune, insee)
    if found is None:
        raise HTTPException(status_code=404, detail="commune inconnue")
    return found


@router.get("/coverage/{insee}", response_model=Coverage, responses=_UNAVAILABLE)
async def commune_coverage(
    insee: Annotated[str, Path(pattern=r"^\d[\dAB]\d{3}$")],
    kind: Literal["for_sale", "for_rent"] = "for_sale",
) -> Any:
    """Suivi d'une commune : annonces lues, dernière lecture, lecture complète, délai."""
    return await _run(lambda: coverage_of(coverage.by_code(insee), kind))


@router.get("/building", response_model=BuildingSheet)
async def building(
    lat: Annotated[float, Query(ge=-90, le=90)],
    lng: Annotated[float, Query(ge=-180, le=180)],
) -> Any:
    """Fiche bâtiment : parcelle, PLU, RNB/BDNB, DPE de l'adresse et ventes DVF de la parcelle."""
    return await map_building.building(lat, lng)


@router.get("/place", response_model=Place, responses={**_UNAVAILABLE, 404: {"model": ApiError, "description": "commune inconnue"}})
async def place(name: Annotated[str, Query(min_length=1, max_length=100)]) -> Any:
    """Emprise des ventes ou des annonces d’une commune, pour centrer la carte."""
    found = await _run(map_communes.place, name)
    if found is None:
        raise HTTPException(status_code=404, detail="commune inconnue")
    return found
