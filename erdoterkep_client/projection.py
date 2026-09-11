"""EOV <-> Web Mercator conversion helpers.

Pulled out of the HTTP client because these are pure coordinate-math
functions with no network dependency: they are easy to unit test on their
own and useful even to callers who never touch :class:`NebihGeoServerClient`.
"""

from __future__ import annotations

ERDOTERKEP_EOV_PROJ4 = (
    "+proj=somerc +lat_0=47.14439372222222 +lon_0=19.04857177777778 "
    "+k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67 "
    "+towgs84=52.17,-71.82,-14.9,0,0,0,0 +units=m +no_defs"
)


def eov_to_web_mercator(eov_y: float, eov_x: float) -> tuple[float, float]:
    """
    Convert one EOV coordinate pair to EPSG:3857.

    The public Erdoterkep web client uses the Hungarian EOV definition with
    +towgs84=52.17,-71.82,-14.9. The arguments follow the common map UI
    order: EOV Y/easting first, EOV X/northing second.
    """
    try:
        from pyproj import CRS, Transformer
    except ImportError as exc:
        raise RuntimeError(
            "EOV conversion requires pyproj: python -m pip install erdoterkep-client[eov]"
        ) from exc

    transformer = Transformer.from_crs(
        CRS.from_proj4(ERDOTERKEP_EOV_PROJ4),
        CRS.from_epsg(3857),
        always_xy=True,
    )
    return transformer.transform(eov_y, eov_x)


def eov_bbox_to_web_mercator(
    upper_left: tuple[float, float],
    lower_right: tuple[float, float],
    *,
    padding_ratio: float = 0.0,
) -> tuple[float, float, float, float]:
    """
    Convert upper-left/lower-right EOV map coordinates to EPSG:3857 bbox.

    Input coordinate order is EOV Y, EOV X, matching the numeric order most
    Hungarian map UIs show for EOV coordinates.
    """
    left, top = upper_left
    right, bottom = lower_right
    corners = [
        eov_to_web_mercator(left, top),
        eov_to_web_mercator(right, top),
        eov_to_web_mercator(right, bottom),
        eov_to_web_mercator(left, bottom),
    ]
    xs = [point[0] for point in corners]
    ys = [point[1] for point in corners]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    if padding_ratio:
        pad_x = (maxx - minx) * padding_ratio
        pad_y = (maxy - miny) * padding_ratio
        minx -= pad_x
        maxx += pad_x
        miny -= pad_y
        maxy += pad_y
    return minx, miny, maxx, maxy
