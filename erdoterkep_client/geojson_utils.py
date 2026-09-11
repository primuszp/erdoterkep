"""Small, dependency-free helpers for working with WFS GeoJSON responses."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .exceptions import ErdoterkepError


def iter_geojson_rings(geojson: dict[str, Any]) -> Iterable[list[tuple[float, float]]]:
    """Yield exterior rings from GeoJSON Polygon and MultiPolygon features."""
    for feature in geojson.get("features", []):
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        if not isinstance(geometry, dict):
            continue
        geom_type = geometry.get("type")
        coordinates = geometry.get("coordinates")
        if geom_type == "Polygon" and coordinates:
            yield [(float(x), float(y)) for x, y, *_ in coordinates[0]]
        elif geom_type == "MultiPolygon" and coordinates:
            for polygon in coordinates:
                if polygon:
                    yield [(float(x), float(y)) for x, y, *_ in polygon[0]]


def iter_properties(geojson: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Iterate only attribute dictionaries from a GeoJSON FeatureCollection."""
    for feature in geojson.get("features", []):
        props = feature.get("properties")
        if isinstance(props, dict):
            yield props


def geojson_bbox(geojson: dict[str, Any]) -> tuple[float, float, float, float]:
    xs: list[float] = []
    ys: list[float] = []
    for ring in iter_geojson_rings(geojson):
        for x, y in ring:
            xs.append(x)
            ys.append(y)
    if not xs or not ys:
        raise ErdoterkepError("Cannot determine bbox from an empty GeoJSON geometry set")
    return min(xs), min(ys), max(xs), max(ys)
