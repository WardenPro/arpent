"""Outlines of the French départements, for the map's overview.

`data/departements-1000m.geojson.gz` is Etalab's « contours administratifs »
(https://etalab-datasets.geo.data.gouv.fr/contours-administratifs/latest/geojson/,
from IGN's Admin Express), the version simplified at 1 km: 109 départements,
overseas ones included, 99 kB. Licence Ouverte 2.0: the map credits IGN and
Etalab. Kept as downloaded (March 2026); the boundaries change too rarely to
fetch at build time, and the demo and the tests read it without network.

At 1 km the outlines are exact enough for the whole-France view they serve,
where a pixel is a kilometre or more.
"""
from __future__ import annotations

import functools
import gzip
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PATH = Path(__file__).parent / "data" / "departements-1000m.geojson.gz"

Ring = list[list[float]]


@dataclass(frozen=True)
class Departement:
    code: str
    nom: str
    geometry: dict[str, Any]
    #: West, south, east, north of the outline.
    bbox: tuple[float, float, float, float]
    #: (lng, lat): where its label goes, always inside the outline.
    label: tuple[float, float]


@functools.cache
def outlines() -> dict[str, Departement]:
    """Every département by code (« 54 », « 2A », « 974 »), read once."""
    with gzip.open(PATH, "rt", encoding="utf-8") as f:
        features = json.load(f)["features"]
    return {f["properties"]["code"]: _departement(f) for f in features}


def _departement(feature: dict[str, Any]) -> Departement:
    geometry = feature["geometry"]
    polygons = _polygons(geometry)
    points = [p for polygon in polygons for p in polygon[0]]
    lngs, lats = [p[0] for p in points], [p[1] for p in points]
    return Departement(
        code=feature["properties"]["code"], nom=feature["properties"]["nom"], geometry=geometry,
        bbox=(min(lngs), min(lats), max(lngs), max(lats)),
        # The mainland's, not an island's: the largest polygon carries the label.
        label=label_point(max(polygons, key=lambda polygon: abs(_area(polygon[0])))),
    )


def _polygons(geometry: dict[str, Any]) -> list[list[Ring]]:
    """A Polygon or a MultiPolygon as a list of polygons (outer ring, then holes)."""
    return [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]


def _edges(ring: Ring) -> list[tuple[list[float], list[float]]]:
    """Each vertex with the next one, the last with the first."""
    return [(ring[i - 1], ring[i]) for i in range(len(ring))]


def _area(ring: Ring) -> float:
    """Signed area (shoelace), in square degrees."""
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in _edges(ring)) / 2


def _centroid(ring: Ring) -> tuple[float, float]:
    a = _area(ring)
    cx = sum((x0 + x1) * (x0 * y1 - x1 * y0) for (x0, y0), (x1, y1) in _edges(ring)) / (6 * a)
    cy = sum((y0 + y1) * (x0 * y1 - x1 * y0) for (x0, y0), (x1, y1) in _edges(ring)) / (6 * a)
    return cx, cy


def _crossings(polygon: list[Ring], y: float) -> list[float]:
    """Where the horizontal line at `y` crosses the polygon's edges, holes
    included, west to east: inside between the first and the second, the
    third and the fourth… (even-odd rule). Half-open on y, so a vertex on the
    line is crossed once."""
    xs = []
    for ring in polygon:
        for (x0, y0), (x1, y1) in _edges(ring):
            if (y0 <= y) != (y1 <= y):
                xs.append(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
    return sorted(xs)


def label_point(polygon: list[Ring]) -> tuple[float, float]:
    """A point inside `polygon` (outer ring first, then its holes), near its
    middle: the centroid when it falls inside — most départements — else the
    middle of the widest stretch of the polygon on the centroid's latitude,
    for a crescent or a département around an enclave."""
    cx, cy = _centroid(polygon[0])
    xs = _crossings(polygon, cy)
    spans = [(xs[i], xs[i + 1]) for i in range(0, len(xs), 2)]
    if any(a <= cx <= b for a, b in spans):
        return cx, cy
    a, b = max(spans, key=lambda s: s[1] - s[0])
    return (a + b) / 2, cy
