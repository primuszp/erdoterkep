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
from typing import TYPE_CHECKING, Any

from .exceptions import ErdoterkepError
from .geojson_utils import iter_geojson_rings, iter_properties

if TYPE_CHECKING:
    from .models import ErdoterkepResult

_OSM_PALETTE = [
    ("#d95f02", "#fdae61", 0.28),
    ("#1b4f9c", "none", 1.00),
    ("#7b3294", "#c2a5cf", 0.35),
    ("#1b9e77", "#a6dba0", 0.30),
]


def _require_matplotlib() -> Any:
    try:
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError(
            "Plotting requires matplotlib: python -m pip install erdoterkep-client[plot]"
        ) from exc
    return plt


def plot_result(
    result: ErdoterkepResult,
    path: str | Path | None = None,
    property_name: str | None = None,
    show: bool = False,
) -> Any:
    """Plot a query result as raster, vector geometry, and optional attribute chart."""
    plt = _require_matplotlib()

    panels = []
    if result.raster is not None:
        panels.append("raster")
    if result.vector is not None:
        panels.append("vector")
    if result.vector is not None and property_name:
        panels.append("property")
    if not panels:
        raise ErdoterkepError("This result does not contain raster or vector data to plot")

    fig, axes = plt.subplots(1, len(panels), figsize=(6 * len(panels), 6), squeeze=False)
    for axis, panel in zip(axes[0], panels):
        if panel == "raster":
            _plot_raster_axis(axis, result.raster, result.bbox, result.raster_layer or result.layer)
        elif panel == "vector":
            _plot_vector_axis(axis, result.vector, result.bbox, result.layer)
        elif panel == "property":
            _plot_property_axis(axis, result.vector, property_name)

    fig.tight_layout()
    if path is not None:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(output_path, dpi=160)
    if show:
        plt.show()
    return fig


def plot_geojson(
    geojson: dict[str, Any],
    bbox: tuple[float, float, float, float] | None = None,
    path: str | Path | None = None,
    property_name: str | None = None,
    show: bool = False,
) -> Any:
    """Plot WFS GeoJSON geometry and an optional categorical attribute chart."""
    from .geojson_utils import geojson_bbox
    from .models import ErdoterkepResult

    result = ErdoterkepResult(layer="GeoJSON", bbox=bbox or geojson_bbox(geojson), vector=geojson)
    return plot_result(result, path=path, property_name=property_name, show=show)


def plot_raster(
    raster: bytes,
    bbox: tuple[float, float, float, float],
    path: str | Path | None = None,
    show: bool = False,
) -> Any:
    """Plot WMS raster bytes with map coordinates on the axes."""
    from .models import ErdoterkepResult

    result = ErdoterkepResult(layer="Raster", bbox=bbox, raster=raster)
    return plot_result(result, path=path, show=show)


def render_osm_basemap(
    basemap: Any,
    basemap_extent: tuple[float, float, float, float],
    extent: tuple[float, float, float, float],
    layers: list[tuple[str, dict[str, Any]]],
    eov_quad: list[tuple[float, float]] | None = None,
    path: str | Path | None = None,
    show: bool = False,
) -> Any:
    """
    Render already-fetched vector layers over an OSM tile mosaic.

    ``layers`` is a list of ``(title, geojson)`` pairs, one per overlay, drawn
    in the built-in color palette. ``eov_quad`` optionally outlines the
    requested EOV bounding box as a dashed rectangle.
    """
    plt = _require_matplotlib()
    from matplotlib import patches

    fig, axis = plt.subplots(figsize=(10, 10))
    axis.imshow(basemap, extent=basemap_extent, origin="upper")

    legend_items: list[Any] = []
    for index, (title, geojson) in enumerate(layers):
        edge, face, alpha = _OSM_PALETTE[index % len(_OSM_PALETTE)]
        for ring in iter_geojson_rings(geojson):
            if len(ring) < 3:
                continue
            axis.add_patch(
                patches.Polygon(
                    ring,
                    closed=True,
                    facecolor=face,
                    edgecolor=edge,
                    alpha=alpha,
                    linewidth=1.4 if face != "none" else 2.0,
                )
            )
        legend_items.append(
            patches.Patch(
                facecolor=face if face != "none" else "none",
                edgecolor=edge,
                alpha=0.85,
                label=f"{title}: {len(geojson.get('features', []))} features",
            )
        )

    if eov_quad is not None:
        axis.add_patch(
            patches.Polygon(eov_quad, closed=True, fill=False, edgecolor="black", linestyle="--", linewidth=2.0)
        )
        legend_items.insert(0, patches.Patch(facecolor="none", edgecolor="black", linestyle="--", label="Input EOV rectangle"))

    axis.set_xlim(extent[0], extent[2])
    axis.set_ylim(extent[1], extent[3])
    axis.set_aspect("equal", adjustable="box")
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
    fig.tight_layout()
    if path is not None:
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(output_path, dpi=180)
    if show:
        plt.show()
    return fig


def _plot_raster_axis(axis: Any, raster: bytes, bbox: tuple[float, float, float, float], title: str) -> None:
    import matplotlib.image as mpimg

    image = mpimg.imread(BytesIO(raster))
    minx, miny, maxx, maxy = bbox
    axis.imshow(image, extent=[minx, maxx, miny, maxy], origin="upper")
    axis.set_title(f"{title} raster")
    axis.set_xlabel("x")
    axis.set_ylabel("y")


def _plot_vector_axis(axis: Any, geojson: dict[str, Any], bbox: tuple[float, float, float, float], title: str) -> None:
    from matplotlib import patches

    ring_count = 0
    for ring in iter_geojson_rings(geojson):
        if len(ring) < 3:
            continue
        axis.add_patch(
            patches.Polygon(ring, closed=True, facecolor="#67a95b", edgecolor="#1f5d2a", linewidth=0.7, alpha=0.45)
        )
        ring_count += 1

    minx, miny, maxx, maxy = bbox
    axis.set_xlim(minx, maxx)
    axis.set_ylim(miny, maxy)
    axis.set_aspect("equal", adjustable="box")
    axis.set_title(f"{title} vector ({ring_count} polygon rings)")
    axis.set_xlabel("x")
    axis.set_ylabel("y")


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
