"""Exact EOV selection and reprojection of WFS feature collections."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from . import projection
from ._optional import require
from .exceptions import ResponseFormatError
from .geojson_utils import validate_features
from .models import WEB_MERCATOR, BBox, validate_bbox


def check_web_mercator(data: dict[str, Any]) -> None:
    """Reject a conflicting CRS before assembling WFS results."""
    if data.get("crs") is not None:
        pyproj = require("pyproj", "eov")
        try:
            crs = data["crs"]
            name = crs["properties"]["name"] if "properties" in crs else crs["name"]
            if not isinstance(name, str) or pyproj.CRS(name) != pyproj.CRS(WEB_MERCATOR):
                raise ValueError
        except (KeyError, TypeError, ValueError, pyproj.exceptions.CRSError) as exc:
            raise ResponseFormatError("A WFS-válasz vetülete eltér a kért EPSG:3857 vetülettől.") from exc


def select_features(data: dict[str, Any], bbox: BBox) -> dict[str, Any]:
    """Project EPSG:3857 candidates to EOV and keep whole intersecting features."""
    validate_bbox(bbox)
    check_web_mercator(data)
    return _project(data, projection.web_mercator_to_eov, bbox)


def reproject(data: dict[str, Any], target: str) -> dict[str, Any]:
    """Project the selected EOV layer to the export CRS in x/y order."""
    if target == "EPSG:23700":
        return data
    return _project(data, projection._transformer(target).transform)


def _project(data: dict[str, Any], transform: Callable, bbox: BBox | None = None) -> dict[str, Any]:
    shapely = require("shapely", "gui")
    pyproj = require("pyproj", "eov")
    rectangle = shapely.box(*bbox) if bbox is not None else None

    def project_xy(coords: Any) -> Any:
        if len(coords) == 1:  # Older pyproj versions coerce one-element arrays to scalars.
            coords[0, :2] = transform(*coords[0, :2])
        else:
            coords[:, 0], coords[:, 1] = transform(coords[:, 0], coords[:, 1])
        return coords

    output = []
    invalid = []
    for index, feature in enumerate(validate_features(data), 1):
        try:
            source = feature.get("geometry")
            if not isinstance(source, dict) or source.get("type") in ("Feature", "FeatureCollection"):
                raise ValueError
            # GEOS rejects unclosed rings instead of silently closing them.
            geom = shapely.from_geojson(json.dumps(source, allow_nan=False))
            if geom.is_empty or not geom.is_valid:
                raise ValueError
            # PROJ can wrap out-of-range Web Mercator positions into usable coordinates.
            if rectangle is not None and max(map(abs, geom.bounds)) > 20_050_000:
                raise ValueError
            geom = shapely.transform(geom, project_xy, include_z=geom.has_z)
            if not geom.is_valid:
                raise ValueError
        except (ValueError, TypeError, shapely.errors.GEOSException, pyproj.exceptions.ProjError):
            fid = feature.get("id")
            invalid.append(str(fid) if fid is not None else f"#{index}")
            continue
        # The inverse datum correction leaves nanometre-scale floating point noise.
        if rectangle is None or rectangle.intersects(geom) or rectangle.distance(geom) <= 1e-7:
            item = {**feature, "geometry": shapely.geometry.mapping(geom)}
            item.pop("bbox", None)
            output.append(item)

    if invalid:
        raise ResponseFormatError("Hiányzó vagy érvénytelen geometria – " + ", ".join(invalid))
    return {"type": "FeatureCollection", "features": output}
