"""Matplotlib plotting helpers.

None of these functions need a live client: they operate on already-fetched
GeoJSON/raster bytes, so a :class:`~erdoterkep_client.models.ErdoterkepResult`
can be plotted long after the client that produced it is gone. Matplotlib is
imported lazily so the core HTTP client stays usable without it installed.
"""

from __future__ import annotations

from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import Any

from ._optional import require
from .exceptions import ErdoterkepError, ResponseFormatError
from .export import output_path
from .geojson_utils import geojson_bbox, iter_geojson_rings, iter_properties
from .models import BBox, ErdoterkepResult, Point

_OSM_PALETTE = [
    ("#d95f02", "#fdae61", 0.28),
    ("#1b4f9c", "none", 1.00),
    ("#7b3294", "#c2a5cf", 0.35),
    ("#1b9e77", "#a6dba0", 0.30),
]


def _finish_figure(fig: Any, path: str | Path | None, show: bool, dpi: int) -> Any:
    fig.tight_layout()
    if path is not None:
        fig.savefig(output_path(path), dpi=dpi)
    if show:
        require("matplotlib.pyplot", "plot").show()
    return fig


def _image_extent(bbox: BBox) -> BBox:
    # Matplotlib expects (left, right, bottom, top), unlike WMS.
    minx, miny, maxx, maxy = bbox
    return minx, maxx, miny, maxy


def _draw_polygons(axis: Any, geojson: dict[str, Any], **style: Any) -> int:
    patches = require("matplotlib.patches", "plot")

    count = 0
    for ring in iter_geojson_rings(geojson):
        if len(ring) >= 3:
            axis.add_patch(patches.Polygon(ring, closed=True, **style))
            count += 1
    return count


def _set_bounds(axis: Any, bbox: BBox) -> None:
    axis.set_xlim(bbox[0], bbox[2])
    axis.set_ylim(bbox[1], bbox[3])
    axis.set_aspect("equal", adjustable="box")


def plot_result(
    result: ErdoterkepResult,
    path: str | Path | None = None,
    property_name: str | None = None,
    show: bool = False,
) -> Any:
    """Plot a query result as raster, vector geometry, and optional attribute chart."""
    plt = require("matplotlib.pyplot", "plot")

    map_count = sum((result.raster is not None, result.vector is not None))
    count = map_count + int(result.vector is not None and bool(property_name))
    if not count:
        raise ErdoterkepError("This result does not contain raster or vector data to plot")

    fig, axes = plt.subplots(1, count, figsize=(6 * count, 6), squeeze=False)
    for axis in axes[0, :map_count]:
        axis.set(xlabel="x", ylabel="y")
    panels = iter(axes[0])
    if result.raster is not None:
        _plot_raster_axis(next(panels), result.raster, result.bbox, result.raster_layer or result.layer)
    if result.vector is not None:
        _plot_vector_axis(next(panels), result.vector, result.bbox, result.layer)
        if property_name:
            _plot_property_axis(next(panels), result.vector, property_name)

    return _finish_figure(fig, path, show, 160)


def plot_geojson(
    geojson: dict[str, Any],
    bbox: BBox | None = None,
    path: str | Path | None = None,
    property_name: str | None = None,
    show: bool = False,
) -> Any:
    """Plot WFS GeoJSON geometry and an optional categorical attribute chart."""

    result = ErdoterkepResult(layer="GeoJSON", bbox=bbox or geojson_bbox(geojson), vector=geojson)
    return plot_result(result, path=path, property_name=property_name, show=show)


def plot_raster(
    raster: bytes,
    bbox: BBox,
    path: str | Path | None = None,
    show: bool = False,
) -> Any:
    """Plot WMS raster bytes with map coordinates on the axes."""

    result = ErdoterkepResult(layer="Raster", bbox=bbox, raster=raster)
    return plot_result(result, path=path, show=show)


def render_osm_basemap(
    basemap: Any,
    basemap_extent: BBox,
    extent: BBox,
    layers: list[tuple[str, dict[str, Any]]],
    eov_quad: list[Point] | None = None,
    path: str | Path | None = None,
    show: bool = False,
) -> Any:
    """
    Render already-fetched vector layers over an OSM tile mosaic.

    ``layers`` is a list of ``(title, geojson)`` pairs, one per overlay, drawn
    in the built-in color palette. ``eov_quad`` optionally outlines the
    requested EOV bounding box as a dashed rectangle.
    """
    plt = require("matplotlib.pyplot", "plot")
    patches = require("matplotlib.patches", "plot")

    fig, axis = plt.subplots(figsize=(10, 10))
    axis.imshow(basemap, extent=_image_extent(basemap_extent), origin="upper")

    legend_items: list[Any] = []
    for index, (title, geojson) in enumerate(layers):
        edge, face, alpha = _OSM_PALETTE[index % len(_OSM_PALETTE)]
        _draw_polygons(
            axis, geojson, facecolor=face, edgecolor=edge, alpha=alpha, linewidth=1.4 if face != "none" else 2.0
        )
        legend_items.append(
            patches.Patch(
                facecolor=face,
                edgecolor=edge,
                alpha=0.85,
                label=f"{title}: {len(geojson.get('features', []))} features",
            )
        )

    if eov_quad is not None:
        axis.add_patch(
            patches.Polygon(eov_quad, closed=True, fill=False, edgecolor="black", linestyle="--", linewidth=2.0)
        )
        legend_items.insert(
            0, patches.Patch(facecolor="none", edgecolor="black", linestyle="--", label="Input EOV rectangle")
        )

    _set_bounds(axis, extent)
    axis.set_xlabel("Web Mercator x (EPSG:3857)")
    axis.set_ylabel("Web Mercator y (EPSG:3857)")
    axis.legend(handles=legend_items, loc="lower right", framealpha=0.94)
    axis.text(
        0.01,
        0.01,
        "Basemap: OpenStreetMap contributors",
        transform=axis.transAxes,
        fontsize=8,
        bbox={"facecolor": "white", "alpha": 0.80, "edgecolor": "none"},
    )
    return _finish_figure(fig, path, show, 180)


def _plot_raster_axis(axis: Any, raster: bytes, bbox: BBox, title: str) -> None:
    image = require("PIL.Image", "plot")
    try:
        with image.open(BytesIO(raster)) as pixels:
            axis.imshow(pixels.convert("RGBA"), extent=_image_extent(bbox), origin="upper")
    except OSError as exc:
        raise ResponseFormatError("Plotting requires a PNG or JPEG raster") from exc
    axis.set_title(f"{title} raster")


def _plot_vector_axis(axis: Any, geojson: dict[str, Any], bbox: BBox, title: str) -> None:
    ring_count = _draw_polygons(axis, geojson, facecolor="#67a95b", edgecolor="#1f5d2a", linewidth=0.7, alpha=0.45)
    _set_bounds(axis, bbox)
    axis.set_title(f"{title} vector ({ring_count} polygon rings)")


def _plot_property_axis(axis: Any, geojson: dict[str, Any], property_name: str) -> None:
    values = []
    for props in iter_properties(geojson):
        value = props.get(property_name)
        if value is None or value == "":
            continue
        values.append(str(value))
    counts = Counter(values).most_common(15)
    if not counts:
        axis.text(0.5, 0.5, f"No values for {property_name}", ha="center", va="center")
        axis.set_axis_off()
        return

    labels = [item[0] for item in counts]
    totals = [item[1] for item in counts]
    axis.barh(labels, totals, color="#4b8f8c")
    axis.invert_yaxis()
    axis.set_title(property_name)
    axis.set_xlabel("feature count")
