"""`/api/v1/map/*` — the map page's data (lot 6)."""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query

from ...tools import map_communes
from ..schemas import ApiError, CommunesMap, MapListings, Place
from .listings import _UNAVAILABLE, _run

router = APIRouter(prefix="/api/v1/map", tags=["map"])

BBOX = r"^-?\d+(\.\d+)?(,-?\d+(\.\d+)?){3}$"


def parse_bbox(raw: str) -> tuple[float, float, float, float]:
    # The pattern guarantees four numbers. An empty, inverted or off-planet
    # box is not an error: it simply contains no commune.
    w, s, e, n = (float(v) for v in raw.split(","))
    return w, s, e, n


@router.get("/communes", response_model=CommunesMap, responses=_UNAVAILABLE)
async def communes(
    bbox: Annotated[str, Query(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")],
    kind: Literal["for_sale", "for_rent"] = "for_sale",
) -> Any:
    """Prix de vente au m² par commune dans la zone affichée, et annonces actives par commune."""
    box = parse_bbox(bbox)
    return await _run(map_communes.communes, box, kind)


@router.get("/listings", response_model=MapListings, responses=_UNAVAILABLE)
async def listings(
    bbox: Annotated[str, Query(max_length=100, pattern=BBOX, description="ouest,sud,est,nord")],
    kind: Literal["for_sale", "for_rent"] = "for_sale",
) -> Any:
    """Les annonces actives d'une petite zone, une épingle chacune (carte zoomée)."""
    box = parse_bbox(bbox)
    return await _run(map_communes.listings, box, kind)


@router.get("/place", response_model=Place, responses={**_UNAVAILABLE, 404: {"model": ApiError, "description": "commune inconnue"}})
async def place(name: Annotated[str, Query(min_length=1, max_length=100)]) -> Any:
    """Emprise d'une commune (là où elle a des ventes), pour centrer la carte."""
    found = await _run(map_communes.place, name)
    if found is None:
        raise HTTPException(status_code=404, detail="commune inconnue")
    return found
