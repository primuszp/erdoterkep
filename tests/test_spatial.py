"""Offline checks for complete WFS queries and exact EOV selection."""

import pytest
from requests import Response

from erdoterkep_client import NebihGeoServerClient, ResponseFormatError

BORSODBOTA = (749957, 318868, 750289, 319441)


def test_hits_and_download_share_filters_and_schema(monkeypatch):
    queries = []
    schema = b"""
    <xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema">
      <xsd:complexType name="KUL_TAGType"><xsd:sequence>
        <xsd:element name="HEG" type="xsd:string"/>
        <xsd:element name="ALAKZAT" type="gml:GeometryPropertyType"/>
        <xsd:element name="TAG" type="xsd:decimal"/>
      </xsd:sequence></xsd:complexType>
      <xsd:element name="KUL_TAG" substitutionGroup="gml:_Feature" type="nebih:KUL_TAGType"/>
    </xsd:schema>"""

    def get(url, *, params, timeout):
        queries.append(params)
        reply = Response()
        reply.status_code = 200
        if params["request"] == "DescribeFeatureType":
            reply._content = schema
        elif params.get("resultType") == "hits":
            reply._content = b'<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs" numberOfFeatures="1214"/>'
        else:
            reply._content = b'{"type":"FeatureCollection","features":[]}'
        return reply

    with NebihGeoServerClient() as client:
        monkeypatch.setattr(client.session, "get", get)
        assert client.feature_schema("tagok") == {"HEG": "string", "TAG": "decimal"}
        assert client.feature_geometry("tagok") == "Geometry"
        assert client.count_features("erdotagok", bbox=(1, 2, 3, 4), cql_filter="TAG=1 OR TAG=2") == 1214
        client.get_vector("nebih:KUL_TAG", bbox=(1, 2, 3, 4), cql_filter="TAG=1 OR TAG=2")
    describe, hits, download = queries
    assert describe["request"] == "DescribeFeatureType"
    assert hits.pop("resultType") == "hits"
    assert download.pop("outputFormat") == "application/json"
    assert hits == download
    assert hits["CQL_FILTER"] == """BBOX("ALAKZAT",1,2,3,4,'EPSG:3857') AND (TAG=1 OR TAG=2)"""
    assert "maxFeatures" not in hits


@pytest.mark.parametrize("value", ["unknown", "-1", "", "1.5", "0"])
def test_hits_distinguishes_empty_from_unknown(monkeypatch, value):
    reply = Response()
    reply.status_code = 200
    reply._content = f'<FeatureCollection numberOfFeatures="{value}"/>'.encode()
    with NebihGeoServerClient() as client:
        monkeypatch.setattr(client.session, "get", lambda *args, **kwargs: reply)
        if value == "0":
            assert client.count_features("tagok", bbox=BORSODBOTA, srs="EPSG:23700") == 0
        else:
            with pytest.raises(ResponseFormatError):
                client.count_features("tagok", bbox=BORSODBOTA, srs="EPSG:23700")


def test_inverse_uses_erdoterkep_eov_and_xy_order():
    pyproj = pytest.importorskip("pyproj")
    from erdoterkep_client import projection

    xy = projection.web_mercator_to_eov(2270058.9075506395, 6141975.392509922)
    assert xy == pytest.approx((749957, 319441), abs=1e-7)
    # The export labels the same projected coordinates EPSG:23700.
    to_eov = pyproj.Transformer.from_crs(3857, 23700, always_xy=True)
    assert xy == pytest.approx(to_eov.transform(2270058.9075506395, 6141975.392509922), abs=0.01)


def test_query_bounds_include_extreme_between_corners():
    pytest.importorskip("pyproj")
    from erdoterkep_client import projection

    bounds = projection.eov_query_bounds((480000, 100000, 830000, 300000))
    # The northern edge peaks near the EOV central meridian, well above the corners.
    assert 6114106.33387 <= bounds[3] < 6114106.34
    assert bounds[:3] == pytest.approx((1866632.995, 5815737.276, 2388983.693), abs=0.005)
    with pytest.raises(ValueError):
        projection.eov_query_bounds((1, 2, 1, 5))


@pytest.fixture
def spatial():
    pytest.importorskip("pyproj")
    pytest.importorskip("shapely", minversion="2")
    from erdoterkep_client import spatial

    return spatial


def test_select_filters_exactly_and_keeps_complete_boundary_feature(spatial):
    from erdoterkep_client.projection import eov_to_web_mercator

    def polygon(feature_id, ring):
        return {
            "type": "Feature",
            "id": feature_id,
            "properties": {"CODE": "003", "EMPTY": None},
            "geometry": {"type": "Polygon", "coordinates": [[eov_to_web_mercator(*p) for p in ring]]},
        }

    touching = polygon("edge", [(750289, 319441), (750305, 319400), (750305, 319460), (750289, 319441)])
    # Within the rotated query envelope but 1 mm to the east of the selection.
    outside = polygon("outside", [(750289.001, 319000), (750290, 319000), (750290, 319001), (750289.001, 319000)])
    # Its EOV envelope overlaps the NE corner, but the triangle itself misses it.
    near = polygon("near", [(750288, 319444), (750292, 319440), (750292, 319444), (750288, 319444)])
    data = {"type": "FeatureCollection", "crs": {"name": "EPSG:3857"}, "features": [outside, touching, near]}
    result = spatial.select_features(data, BORSODBOTA)
    (feature,) = result["features"]
    assert feature["id"] == "edge"
    assert feature["geometry"]["coordinates"][0][1] == pytest.approx((750305, 319400), abs=1e-6)
    assert feature["properties"] == {"CODE": "003", "EMPTY": None}
    assert "crs" not in result
    assert touching["geometry"]["coordinates"][0][1][0] > 2_000_000


def test_invalid_geometries_report_all_ids(spatial):
    data = {
        "type": "FeatureCollection",
        "features": [
            {"id": "missing", "geometry": None},
            {"id": "empty", "geometry": {"type": "Polygon", "coordinates": []}},
            {"id": "broken", "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1]]]}},
            {
                "id": "crossing",
                "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]]},
            },
            {"id": None, "geometry": {"type": "Feature", "geometry": {"type": "Point", "coordinates": [1, 2]}}},
            {"id": 0, "geometry": {"type": "Point", "coordinates": [1e308, 1e308]}},
        ],
    }
    with pytest.raises(ResponseFormatError, match="geometri.*missing.*empty.*broken.*crossing.*#5.*0"):
        spatial.select_features(data, BORSODBOTA)


def test_empty_selection(spatial):
    empty = {"type": "FeatureCollection", "features": []}
    assert spatial.select_features(empty, BORSODBOTA) == empty


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("EPSG:23700", (749957, 319441)),
        ("EPSG:3857", (2270058.9075506395, 6141975.392509922)),
        ("EPSG:4326", (20.39228612504403, 48.21067443249772)),
    ],
)
def test_reproject_preserves_attributes_and_xy_order(spatial, target, expected):
    point = {"type": "Point", "coordinates": [749957, 319441]}
    data = {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "id": "p", "geometry": point, "properties": {"X": 0}}],
    }
    (feature,) = spatial.reproject(data, target)["features"]
    assert feature["geometry"]["coordinates"] == pytest.approx(expected, abs=1e-7)
    assert feature["properties"] == {"X": 0}
    assert point["coordinates"] == [749957, 319441]
