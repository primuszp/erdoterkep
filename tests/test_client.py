"""Client-level tests that never touch the network.

The capability guard in erdoterkep_client.catalog.require_capability runs
before any HTTP request is built, so these can run against a real
NebihGeoServerClient instance safely.
"""

from __future__ import annotations

import pytest

from erdoterkep_client import (
    ErdoterkepResult,
    LayerCapabilityError,
    MapRequest,
    NebihGeoServerClient,
    UnknownLayerError,
)


@pytest.fixture
def client() -> NebihGeoServerClient:
    return NebihGeoServerClient()


def test_get_features_rejects_vector_unsupported_layer(client: NebihGeoServerClient) -> None:
    with pytest.raises(LayerCapabilityError):
        client.get_features("tuzgyujtas_terkep")


def test_get_map_rejects_raster_unsupported_layer(client: NebihGeoServerClient) -> None:
    with pytest.raises(LayerCapabilityError):
        client.get_map(MapRequest(layer="reszlet_friss", bbox=(0, 0, 1, 1)))


def test_get_feature_info_rejects_raster_unsupported_layer(client: NebihGeoServerClient) -> None:
    with pytest.raises(LayerCapabilityError):
        client.get_feature_info(MapRequest(layer="reszlet_friss", bbox=(0, 0, 1, 1)), 0, 0)


def test_get_erdokar_rejects_unsupported_year(client: NebihGeoServerClient) -> None:
    with pytest.raises(UnknownLayerError, match="2022"):
        client.get_erdokar(2022)


def test_query_kwargs_are_keyword_only(client: NebihGeoServerClient) -> None:
    # Guards against the "boolean trap": vector/raster and friends must not
    # be callable positionally, or a call like query(layer, bbox, srs, None,
    # False, True) becomes unreadable and easy to get wrong.
    with pytest.raises(TypeError):
        client.query("erdoreszletek", (0, 0, 1, 1), "EPSG:3857")  # type: ignore[misc]


def test_get_vector_partialmethod_shortcut_binds_catalog_key(monkeypatch: pytest.MonkeyPatch, client: NebihGeoServerClient) -> None:
    captured = {}

    def fake_get_features(self, layer, **kwargs):
        captured["layer"] = layer
        captured["kwargs"] = kwargs
        return {"type": "FeatureCollection", "features": []}

    monkeypatch.setattr(NebihGeoServerClient, "get_features", fake_get_features)

    client.get_erdoreszletek(bbox=(1, 2, 3, 4), max_features=5)

    assert captured["layer"] == "erdoreszletek"
    assert captured["kwargs"]["bbox"] == (1, 2, 3, 4)
    assert captured["kwargs"]["max_features"] == 5  # overrides the partial's own default of 1000


def test_erdoterkep_result_has_no_client_dependency() -> None:
    result = ErdoterkepResult(layer="x", bbox=(0, 0, 1, 1), vector={"type": "FeatureCollection", "features": [{"properties": {}}]})
    assert result.feature_count == 1
    assert not hasattr(result, "client")
