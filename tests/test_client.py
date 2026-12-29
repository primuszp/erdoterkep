"""Client-level tests that never touch the network.

The capability guard in erdoterkep_client.catalog.require_capability runs
before any HTTP request is built, so these can run against a real
NebihGeoServerClient instance safely.
"""

from __future__ import annotations

import pytest
from requests import Response

from erdoterkep_client import (
    ErdoterkepResult,
    LayerCapabilityError,
    MapRequest,
    MissingDependencyError,
    NebihGeoServerClient,
    ResponseFormatError,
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


def test_get_vector_partialmethod_shortcut_binds_catalog_key(
    monkeypatch: pytest.MonkeyPatch, client: NebihGeoServerClient
) -> None:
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
    result = ErdoterkepResult(
        layer="x", bbox=(0, 0, 1, 1), vector={"type": "FeatureCollection", "features": [{"properties": {}}]}
    )
    assert result.feature_count == 1
    assert not hasattr(result, "client")


def test_context_closes_session_even_on_error(client, monkeypatch):
    closed = []
    monkeypatch.setattr(client.session, "close", lambda: closed.append(True))
    with pytest.raises(UnknownLayerError), client as active:
        active.get_erdokar(2022)
    assert closed == [True]


def test_wms_style_and_pixel_bounds(client, requests_sent):
    bbox = (1, 2, 11, 12)
    client.identify("uzemmod", (11, 2), bbox, width=20, height=10)
    params = requests_sent[0]
    assert (params["X"], params["Y"]) == (19, 9)
    assert params["LAYERS"] == params["QUERY_LAYERS"] == "KUL_RESZLET_VW"
    assert params["STYLES"] == "ET_uzemmod"
    with pytest.raises(ValueError):
        client.identify("uzemmod", (12, 2), bbox)
    assert len(requests_sent) == 1


def test_describe_resolves_alias(client, requests_sent):
    client.describe_feature_type("Erdőtagok")
    assert requests_sent[0]["typeName"] == "nebih:KUL_TAG"


@pytest.fixture
def response(client, monkeypatch):
    reply = Response()
    reply.status_code = 200
    monkeypatch.setattr(client.session, "get", lambda *args, **kwargs: reply)
    return reply


@pytest.mark.parametrize("body", [b"{}", b'{"features":null}', b'{"features":[null]}', b"invalid"])
def test_invalid_geojson_rejected_before_write(client, response, tmp_path, body):
    response._content = body
    path = tmp_path / "existing.geojson"
    path.write_text("original")
    with pytest.raises(ResponseFormatError):
        client.download_vector_data("erdotagok", path)
    assert path.read_text() == "original"


@pytest.mark.parametrize("operation", ["raster", "gml", "capabilities"])
def test_http_200_service_error(client, response, operation):
    response._content = (
        b"<ServiceExceptionReport><ServiceException>bad layer</ServiceException></ServiceExceptionReport>"
    )
    with pytest.raises(ResponseFormatError, match="bad layer"):
        if operation == "raster":
            client.get_raster("missing", (1, 2, 3, 4))
        elif operation == "gml":
            client.get_features("missing", output_format="GML2")
        else:
            client.list_wfs_layers()


def test_combined_filter_resolves_geometry_once_per_layer(client, requests_sent):
    for layer in ("erdőtagok", "nebih:KUL_TAG"):
        client.get_vector(layer, bbox=(0, 0, 1, 1), cql_filter="A=1 OR B=2")
    assert [p["request"] for p in requests_sent] == ["DescribeFeatureType", "GetFeature", "GetFeature"]
    assert requests_sent[-1]["CQL_FILTER"].endswith("AND (A=1 OR B=2)")


def test_no_geometry_does_not_drop_spatial_filter(client, requests_sent, monkeypatch):
    monkeypatch.setattr(client, "describe_feature_type", lambda layer: "<schema/>")
    with pytest.raises(ResponseFormatError):
        client.get_vector("unknown", bbox=(0, 0, 1, 1), cql_filter="INCLUDE")
    assert not requests_sent


@pytest.mark.parametrize("bbox", [(0, 0, 1, 1), (3, 1, 7, 9)])
def test_bbox_alone_needs_no_schema_request(client, requests_sent, bbox):
    client.get_vector("tagok", bbox=bbox)
    (query,) = requests_sent
    assert query["bbox"] == ",".join(map(str, bbox)) + ",EPSG:3857"


def test_invalid_bbox_rejected_before_fetch(client, requests_sent):
    with pytest.raises(ValueError):
        client.get_vector("tagok", bbox=(1, 1, 0, 2))
    assert not requests_sent


@pytest.mark.parametrize("fmt,module", [("shp", "shapefile"), ("gpkg", "pyogrio")])
def test_missing_writer_fails_before_network(client, tmp_path, requests_sent, monkeypatch, fmt, module):
    import sys

    monkeypatch.setitem(sys.modules, module, None)
    with pytest.raises(MissingDependencyError, match=fmt):
        client.download_vector_data("tagok", tmp_path / "out", file_format=fmt)
    assert not requests_sent


@pytest.mark.parametrize("fmt", ["shp", "gpkg"])
def test_gis_download_round_trip(client, tmp_path, requests_sent, fmt):
    gpd = pytest.importorskip("geopandas")
    pytest.importorskip("pyogrio")
    if fmt == "shp":
        pytest.importorskip("shapefile")
    out = tmp_path / "nested" / f"data.{fmt}"
    assert client.download_vector_data("tagok", out, file_format=fmt) == 1
    frame = gpd.read_file(out)
    assert frame["NAME"].tolist() == ["Béta"]
    assert frame.geometry.area.iloc[0] == pytest.approx(0.5)
    assert frame.crs.to_epsg() == 3857


@pytest.mark.parametrize("operation", ["raster", "gml"])
def test_html_error_page_is_not_saved(client, response, tmp_path, operation):
    response._content = b"<html>Temporarily unavailable</html>"
    with pytest.raises(ResponseFormatError):
        if operation == "gml":
            client.download_vector_data("tagok", tmp_path / "file.gml", file_format="gml2")
        else:
            client.get_raster("tagok", (1, 2, 3, 4))
    assert not list(tmp_path.iterdir())


def test_geojson_bbox_skips_null_geometry_and_combines_polygons(client):
    first = [[[1, 2], [4, 2], [1, 5], [1, 2]]]
    second = [[[-2, 6, 7], [3, 6, 3], [3, 8, 1], [-2, 6, 7]]]
    data = {
        "features": [
            {"geometry": None},
            {"geometry": {"type": "MultiPolygon", "coordinates": [first, second]}},
        ]
    }
    assert client.geojson_bbox(data) == (-2, 2, 4, 8)
