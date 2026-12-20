"""`/api/v1/img?u=` — the photo proxy (see api/images.py for the why)."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from .. import images

router = APIRouter(prefix="/api/v1", tags=["images"])


@router.get(
    "/img",
    response_class=Response,
    responses={200: {"content": {"image/*": {}}}, 400: {}, 502: {}},
)
async def image(u: Annotated[str, Query(max_length=2048)]) -> Response:
    try:
        images.check_url(u)
    except images.ImageRejected as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    try:
        img = await images.fetch(u)
    except images.ImageRejected as e:
        raise HTTPException(status_code=502, detail=str(e)) from e
    return Response(
        img.body,
        media_type=img.content_type,
        headers={"Cache-Control": "private, max-age=604800, immutable"},
    )
