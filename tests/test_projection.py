"""EOV <-> Web Mercator conversion tests. Skipped if pyproj is not installed."""

from __future__ import annotations

import pytest

pytest.importorskip("pyproj")

from erdoterkep_client.projection import eov_bbox_to_web_mercator, eov_to_web_mercator


def test_eov_projection_matches_original_client() -> None:
    x, y = eov_to_web_mercator(eov_y=650000, eov_x=200000)
    assert (x, y) == pytest.approx((2120352.69, 5965630.72), abs=0.01)


def test_eov_bbox_to_web_mercator_orders_min_max_correctly() -> None:
    minx, miny, maxx, maxy = eov_bbox_to_web_mercator((749957, 319441), (750289, 318868))
    assert minx < maxx
    assert miny < maxy


def test_eov_bbox_padding_expands_the_box() -> None:
    unpadded = eov_bbox_to_web_mercator((749957, 319441), (750289, 318868))
    padded = eov_bbox_to_web_mercator((749957, 319441), (750289, 318868), padding_ratio=0.1)
    assert padded[0] < unpadded[0]
    assert padded[2] > unpadded[2]


def test_eov_bbox_padding_ratio_is_keyword_only() -> None:
    with pytest.raises(TypeError):
        eov_bbox_to_web_mercator((749957, 319441), (750289, 318868), 0.1)  # type: ignore[misc]
