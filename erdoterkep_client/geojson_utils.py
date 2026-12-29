"""Small, dependency-free helpers for working with WFS GeoJSON responses."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .exceptions import ResponseFormatError
from .models import BBox, Point
from .projection import point_bounds


def validate_features(geojson: dict[str, Any]) -> list[dict[str, Any]]:
    features = geojson.get("features")
    if (
        geojson.get("type", "FeatureCollection") != "FeatureCollection"
        or not isinstance(features, list)
        or not all(isinstance(item, dict) for item in features)
    ):
        raise ResponseFormatError("Expected a GeoJSON FeatureCollection with a feature list")
    return features


def properties(feature: dict[str, Any]) -> dict[str, Any]:
    value = feature.get("properties")
    return value if isinstance(value, dict) else {}


def iter_geojson_rings(geojson: dict[str, Any]) -> Iterable[list[Point]]:
    """Yield exterior rings from GeoJSON Polygon and MultiPolygon features."""
    for feature in geojson.get("features", []):
        geometry = feature.get("geometry") if isinstance(feature, dict) else None
        if not isinstance(geometry, dict):
            continue
        geom_type = geometry.get("type")
        coordinates = geometry.get("coordinates")
        if not coordinates or geom_type not in {"Polygon", "MultiPolygon"}:
            continue
        polygons = [coordinates] if geom_type == "Polygon" else coordinates
        for polygon in polygons:
            if polygon:
                yield [(float(x), float(y)) for x, y, *_ in polygon[0]]


def iter_properties(geojson: dict[str, Any]) -> Iterable[dict[str, Any]]:
    """Iterate only attribute dictionaries from a GeoJSON FeatureCollection."""
    for feature in geojson.get("features", []):
        if isinstance(feature, dict) and isinstance(feature.get("properties"), dict):
            yield feature["properties"]


def geojson_bbox(geojson: dict[str, Any]) -> BBox:
    return point_bounds(point for ring in iter_geojson_rings(geojson) for point in ring)
