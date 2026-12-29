"""Plain data types shared across the package."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Any, Literal, TypeAlias

from .exceptions import ErdoterkepError

Point: TypeAlias = tuple[float, float]
BBox: TypeAlias = tuple[float, float, float, float]
OutputFormat = Literal["application/json", "json", "GML2", "GML3"]
VectorFileFormat = Literal["geojson", "gml2", "gml3", "gpkg", "shp"]
ImageFormat = Literal["image/png", "image/png8", "image/jpeg", "image/svg+xml"]

WEB_MERCATOR = "EPSG:3857"
DEFAULT_WIDTH = 1600
DEFAULT_HEIGHT = 900
DEFAULT_IMAGE_FORMAT: ImageFormat = "image/png8"


def validate_bbox(bbox: BBox) -> None:
    if len(bbox) != 4 or not all(map(isfinite, bbox)) or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise ValueError("bbox must contain finite minx,miny,maxx,maxy with positive width and height")


@dataclass(frozen=True)
class MapRequest:
    layer: str
    bbox: BBox
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    srs: str = WEB_MERCATOR
    style: str = ""

    def __post_init__(self) -> None:
        validate_bbox(self.bbox)
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Map dimensions must be positive")


@dataclass(frozen=True)
class LayerInfo:
    key: str
    layer: str
    title: str
    group: str
    style: str = ""
    vector: bool = True
    raster: bool = True
    note: str = ""


@dataclass
class ErdoterkepResult:
    """Combined high-level result for one Erdoterkep server query.

    This is a plain data holder: it does not keep a reference back to the
    client that produced it, so it can be saved and plotted with no network
    access at all.
    """

    layer: str
    bbox: BBox
    srs: str = WEB_MERCATOR
    vector: dict[str, Any] | None = None
    raster: bytes | None = None
    raster_layer: str | None = None
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT

    @property
    def feature_count(self) -> int:
        if not self.vector:
            return 0
        features = self.vector.get("features", [])
        return len(features) if isinstance(features, list) else 0

    def _require_vector(self) -> dict[str, Any]:
        if self.vector is None:
            raise ErdoterkepError("This result does not contain vector data")
        return self.vector

    def save_vector(self, path: str | Path) -> None:
        from .export import save_geojson

        save_geojson(self._require_vector(), path)

    def save_raster(self, path: str | Path) -> None:
        if self.raster is None:
            raise ErdoterkepError("This result does not contain raster data")
        from . import export

        export.save_bytes(self.raster, path)

    def save_table(self, path: str | Path) -> None:
        from .export import save_table

        save_table(self._require_vector(), path)

    def plot(
        self,
        path: str | Path | None = None,
        property_name: str | None = None,
        show: bool = False,
    ) -> Any:
        from . import plotting

        return plotting.plot_result(self, path=path, property_name=property_name, show=show)
