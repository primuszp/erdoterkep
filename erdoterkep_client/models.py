"""Plain data types shared across the package."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .exceptions import ErdoterkepError


@dataclass(frozen=True)
class MapRequest:
    layer: str
    bbox: tuple[float, float, float, float]
    width: int = 1600
    height: int = 900
    srs: str = "EPSG:3857"
    style: str = ""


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
    bbox: tuple[float, float, float, float]
    srs: str = "EPSG:3857"
    vector: dict[str, Any] | None = None
    raster: bytes | None = None
    raster_layer: str | None = None
    width: int = 1600
    height: int = 900

    @property
    def feature_count(self) -> int:
        if not self.vector:
            return 0
        features = self.vector.get("features", [])
        return len(features) if isinstance(features, list) else 0

    def save_vector(self, path: str | Path) -> None:
        if self.vector is None:
            raise ErdoterkepError("This result does not contain vector data")
        from . import export

        export.save_geojson(self.vector, path)

    def save_raster(self, path: str | Path) -> None:
        if self.raster is None:
            raise ErdoterkepError("This result does not contain raster data")
        from . import export

        export.save_bytes(self.raster, path)

    def save_table(self, path: str | Path) -> None:
        if self.vector is None:
            raise ErdoterkepError("This result does not contain vector data")
        from . import export

        export.save_table(self.vector, path)

    def plot(
        self,
        path: str | Path | None = None,
        property_name: str | None = None,
        show: bool = False,
    ) -> Any:
        from . import plotting

        return plotting.plot_result(self, path=path, property_name=property_name, show=show)
