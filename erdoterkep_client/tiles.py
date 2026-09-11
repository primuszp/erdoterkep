"""OpenStreetMap slippy-map tile math and mosaic fetching.

The tile math (``_osm_resolution`` and friends) is pure and easy to unit
test. ``fetch_osm_mosaic`` takes a ``requests.Session`` explicitly instead of
reaching for a client instance, so it can be exercised with any session-like
object (or mocked) without spinning up a real client.
"""

from __future__ import annotations

from io import BytesIO
from math import floor, pi
from typing import Any

_EARTH_CIRCUMFERENCE_M = 2 * pi * 6378137
_ORIGIN_SHIFT = 20037508.342789244


def osm_resolution(zoom: int) -> float:
    return _EARTH_CIRCUMFERENCE_M / (256 * 2**zoom)


def mercator_to_osm_tile(x: float, y: float, zoom: int) -> tuple[int, int]:
    resolution = osm_resolution(zoom)
    tile_x = floor((x + _ORIGIN_SHIFT) / (256 * resolution))
    tile_y = floor((_ORIGIN_SHIFT - y) / (256 * resolution))
    return tile_x, tile_y


def osm_tile_bounds(tile_x: int, tile_y: int, zoom: int) -> tuple[float, float, float, float]:
    resolution = osm_resolution(zoom)
    minx = tile_x * 256 * resolution - _ORIGIN_SHIFT
    maxx = (tile_x + 1) * 256 * resolution - _ORIGIN_SHIFT
    maxy = _ORIGIN_SHIFT - tile_y * 256 * resolution
    miny = _ORIGIN_SHIFT - (tile_y + 1) * 256 * resolution
    return minx, miny, maxx, maxy


def fetch_osm_mosaic(
    session: Any,
    timeout: int,
    extent: tuple[float, float, float, float],
    zoom: int = 18,
) -> tuple[Any, tuple[float, float, float, float]]:
    """Fetch and stitch the OSM tiles covering ``extent`` (EPSG:3857) at ``zoom``."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "OSM basemap plotting requires Pillow: python -m pip install erdoterkep-client[plot]"
        ) from exc

    minx, miny, maxx, maxy = extent
    tx_min, ty_max = mercator_to_osm_tile(minx, miny, zoom)
    tx_max, ty_min = mercator_to_osm_tile(maxx, maxy, zoom)
    xs = range(min(tx_min, tx_max), max(tx_min, tx_max) + 1)
    ys = range(min(ty_min, ty_max), max(ty_min, ty_max) + 1)
    mosaic = Image.new("RGB", (len(xs) * 256, len(ys) * 256), "white")

    for ix, tile_x in enumerate(xs):
        for iy, tile_y in enumerate(ys):
            url = f"https://tile.openstreetmap.org/{zoom}/{tile_x}/{tile_y}.png"
            response = session.get(url, timeout=timeout)
            response.raise_for_status()
            tile = Image.open(BytesIO(response.content)).convert("RGB")
            mosaic.paste(tile, (ix * 256, iy * 256))

    mosaic_extent = (
        osm_tile_bounds(min(xs), max(ys), zoom)[0],
        osm_tile_bounds(min(xs), max(ys), zoom)[1],
        osm_tile_bounds(max(xs), min(ys), zoom)[2],
        osm_tile_bounds(max(xs), min(ys), zoom)[3],
    )
    return mosaic, mosaic_extent
