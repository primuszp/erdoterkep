"""EOV <-> Web Mercator conversion helpers.

Pulled out of the HTTP client because these are pure coordinate-math
functions with no network dependency: they are easy to unit test on their
own and useful even to callers who never touch :class:`NebihGeoServerClient`.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from typing import Any

from ._optional import require
from .exceptions import ErdoterkepError
from .models import WEB_MERCATOR, BBox, Point

ERDOTERKEP_EOV_PROJ4 = (
    "+proj=somerc +lat_0=47.14439372222222 +lon_0=19.04857177777778 "
    "+k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67 "
    "+towgs84=52.17,-71.82,-14.9,0,0,0,0 +units=m +no_defs"
)


@cache
def _transformer() -> Any:
    pyproj = require("pyproj", "eov")
    return pyproj.Transformer.from_crs(pyproj.CRS.from_proj4(ERDOTERKEP_EOV_PROJ4), WEB_MERCATOR, always_xy=True)


def eov_to_web_mercator(eov_y: float, eov_x: float) -> Point:
    """
    Convert one EOV coordinate pair to EPSG:3857.

    The public Erdoterkep web client uses the Hungarian EOV definition with
    +towgs84=52.17,-71.82,-14.9. The arguments follow the common map UI
    order: EOV Y/easting first, EOV X/northing second.
    """
    return _transformer().transform(eov_y, eov_x)


def eov_corners(upper_left: Point, lower_right: Point) -> list[Point]:
    """Project the four corners in clockwise order, starting at the upper left."""
    left, top = upper_left
    right, bottom = lower_right
    return [eov_to_web_mercator(y, x) for y, x in ((left, top), (right, top), (right, bottom), (left, bottom))]


def pad_bbox(bbox: BBox, ratio: float) -> BBox:
    minx, miny, maxx, maxy = bbox
    dx = (maxx - minx) * ratio
    dy = (maxy - miny) * ratio
    return minx - dx, miny - dy, maxx + dx, maxy + dy


def point_bounds(points: Iterable[Point]) -> BBox:
    """Calculate an extent without accumulating all the vertices in memory."""
    iterator = iter(points)
    try:
        minx, miny = maxx, maxy = next(iterator)
    except StopIteration:
        raise ErdoterkepError("Cannot determine bbox from an empty geometry set") from None
    for x, y in iterator:
        minx, maxx = min(minx, x), max(maxx, x)
        miny, maxy = min(miny, y), max(maxy, y)
    return minx, miny, maxx, maxy


def eov_bbox_to_web_mercator(
    upper_left: Point,
    lower_right: Point,
    *,
    padding_ratio: float = 0.0,
) -> BBox:
    """
    Convert upper-left/lower-right EOV map coordinates to EPSG:3857 bbox.

    Input coordinate order is EOV Y, EOV X, matching the numeric order most
    Hungarian map UIs show for EOV coordinates.
    """
    return pad_bbox(point_bounds(eov_corners(upper_left, lower_right)), padding_ratio)
