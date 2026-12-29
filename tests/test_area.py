"""One query snapshot backs every file, including the audit and map."""

from __future__ import annotations

import io
import json
from zipfile import ZipFile

import pytest

pytest.importorskip("flask")
pytest.importorskip("geopandas")
from PIL import Image

from erdoterkep_client.area import AreaDownload, Selection
from erdoterkep_client.projection import eov_to_web_mercator

BBOX = [749957, 318868, 750289, 319441]


def selection(**changes):
    return Selection.parse(
        {
            "bbox": BBOX,
            "layers": ["erdoreszletek", "uzemmod"],
            "vector": "geojson",
            "table": "csv",
            "srs": "EPSG:4326",
            "raster": False,
            "enrich": True,
            **changes,
        }
    )


class Server:
    base_url = "https://example.test"

    def __init__(self):
        self.vectors = []
        self.hits = []
        self.limit = False

    def feature_geometry(self, layer):
        return "Polygon"

    def feature_schema(self, layer):
        return {"TER": "decimal", "TERULET": "string", "EMPTY": "string", "CODE": "string"}

    def count_features(self, layer, *, bbox):
        self.hits.append(layer)
        return 2 if self.limit and layer == "KUL_TAG" else 1

    def get_vector(self, layer, *, bbox, max_features):
        self.vectors.append(layer)
        ring = [
            eov_to_web_mercator(750000 + x, 319000 + y) for x, y in [(0, 0), (100, 0), (100, 100), (0, 100), (0, 0)]
        ]
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": "abc",
                    "geometry": {"type": "Polygon", "coordinates": [ring]},
                    "properties": {"TER": None, "TERULET": "1,00 ha", "CODE": "003"},
                }
            ],
        }

    def get_raster(self, layer, bbox, *, width, height, srs, image_format):
        assert tuple(bbox) == tuple(BBOX) and srs == "EPSG:23700"
        buf = io.BytesIO()
        Image.new("RGB", (width, height)).save(buf, "PNG")
        return buf.getvalue()


def test_single_request_shared_by_styles_preview_and_zip():
    c = Server()
    job = AreaDownload(c, tuple(BBOX))
    preview = job.run(selection(), prepare=False)
    assert c.vectors == [] and preview["layers"][0]["hits"] == 1
    assert len(preview["layers"]) == 1
    result = job.run(selection(), prepare=True)
    assert c.hits == c.vectors == ["KUL_RESZLET_VW"]
    assert result["layers"][0]["count"] == 1
    with ZipFile(io.BytesIO(job.archive)) as zipfile:
        props = json.loads(zipfile.read("erdoreszletek.geojson"))["features"][0]["properties"]
        assert props["TER"] is None and props["TER_KIT"] == 1 and props["AREA_HA"] == pytest.approx(1, abs=0.001)
        assert props["EMPTY"] is None
        original = json.loads(zipfile.read("erdoreszletek_eredeti.json"))[0]
        assert original["properties"] == {"TER": None, "TERULET": "1,00 ha", "CODE": "003"}
        assert original["key"] == props["JOIN_KEY"]
        assert "TER_KIT" in zipfile.read("erdoreszletek.csv").decode()
        assert "EMPTY" in zipfile.read("erdoreszletek_mezok.csv").decode()
        assert "filled" in zipfile.read("potlasok.csv").decode()
        assert json.loads(zipfile.read("metadata.json"))["bbox_eov"] == BBOX


def test_reject_partial_keep_complete_layer():
    c = Server()
    c.limit = True
    job = AreaDownload(c, tuple(BBOX))
    with pytest.raises(ValueError, match="Erdőtagok"):
        job.run(selection(layers=["erdoreszletek", "erdotagok"]), prepare=True)
    assert job.archive is None
    job.run(selection(layers=["erdoreszletek"]), prepare=True)
    assert c.vectors == ["KUL_RESZLET_VW", "KUL_TAG"]


def test_raster_only_exact_eov():
    c = Server()
    job = AreaDownload(c, tuple(BBOX))
    job.run(selection(layers=["tuzgyujtas_terkep"], vector="", table="", raster=True), prepare=True)
    assert not c.vectors and not c.hits
    with ZipFile(io.BytesIO(job.archive)) as z:
        assert set(z.namelist()) == {
            "metadata.json",
            "tuzgyujtas_terkep.png",
            "tuzgyujtas_terkep.pgw",
            "tuzgyujtas_terkep.prj",
        }
        width, height = Image.open(io.BytesIO(z.read("tuzgyujtas_terkep.png"))).size
        dx, _, _, dy, x, y = map(float, z.read("tuzgyujtas_terkep.pgw").split())
        assert (dx * width, dy * height, x - dx / 2, y - dy / 2) == pytest.approx((332, -573, 749957, 319441))


@pytest.mark.parametrize(
    "changes",
    [
        {"layers": ["../../tmp"]},
        {"layers": ["tuzgyujtas_terkep"]},
        {"layers": []},
        {"bbox": [1, 2, 3, float("nan")]},
        {"table": "../csv"},
        {"srs": "xyz"},
        {"vector": "", "table": ""},
        {"bbox": [1, 2, 3]},
        {"bbox": [True, 0, 1, 1]},
        {"layers": ["reszlet_friss"], "vector": "", "table": "", "raster": True},
        {"enrich": "false"},
    ],
)
def test_bad_plan(changes):
    with pytest.raises(ValueError):
        selection(**changes)


def test_preview_files_match_archive():
    job = AreaDownload(Server(), tuple(BBOX))
    plan = selection(vector="shp", table="xlsx", raster=True, srs="EPSG:23700")
    preview = job.run(plan, prepare=False)
    assert job.archive is None
    prepared = job.run(plan, prepare=True)
    assert prepared["files"] == preview["files"]
    assert prepared["layers"][0]["source_fields"] == 4


def test_png_never_overwrites_wgs84_projection():
    job = AreaDownload(Server(), tuple(BBOX))
    job.run(selection(vector="shp", raster=True), prepare=True)
    from pyproj import CRS

    with ZipFile(io.BytesIO(job.archive)) as z:
        assert CRS(z.read("erdoreszletek.prj").decode()).to_epsg() == 4326
        assert CRS(z.read("erdoreszletek_map.prj").decode()).to_epsg() == 23700


def test_lookup_outage_keeps_originals_with_warning(monkeypatch):
    c = Server()
    vector = c.get_vector

    def request(name, **kwargs):
        if name != "KUL_RESZLET_VW":
            raise TimeoutError("offline")
        data = vector(name, **kwargs)
        data["features"][0]["properties"]["HEG_KOD"] = "123"
        return data

    monkeypatch.setattr(c, "get_vector", request)
    job = AreaDownload(c, tuple(BBOX))
    layer = job.run(selection(), prepare=True)["layers"][0]
    assert "hely" in layer["warning"].lower()
    assert layer["summary"]["unknown"] >= 1
    assert job.archive


def test_over_limit_never_starts_download(monkeypatch):
    c = Server()
    monkeypatch.setattr(c, "count_features", lambda *a, **kw: 10001)
    job = AreaDownload(c, tuple(BBOX))
    with pytest.raises(ValueError, match="kisebb területet"):
        job.run(selection(), prepare=True)
    assert not c.vectors and not job.archive


def test_keep_candidate_only_attributes(monkeypatch):
    c = Server()
    vector = c.get_vector

    def request(name, **kwargs):
        data = vector(name, **kwargs)
        data["features"].append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": eov_to_web_mercator(750289.001, 319000)},
                "properties": {"EXTRA": 1},
            }
        )
        return data

    monkeypatch.setattr(c, "get_vector", request)
    monkeypatch.setattr(c, "count_features", lambda *a, **kw: 2)
    job = AreaDownload(c, tuple(BBOX))
    layer = job.run(selection(), prepare=True)["layers"][0]
    assert layer["count"] == 1 and layer["source_fields"] == 5
    with ZipFile(io.BytesIO(job.archive)) as z:
        assert json.loads(z.read("erdoreszletek.geojson"))["features"][0]["properties"]["EXTRA"] is None


@pytest.mark.parametrize(
    "extra",
    [
        {"crs": {"type": "name", "properties": {"name": "EPSG:23700"}}},
        {"numberMatched": "2", "numberReturned": 1},
        {"numberReturned": 0},
    ],
)
def test_inconsistent_response_never_verified(monkeypatch, extra):
    c = Server()
    vector = c.get_vector
    monkeypatch.setattr(c, "get_vector", lambda *a, **kw: {**vector(*a, **kw), **extra})
    job = AreaDownload(c, tuple(BBOX))
    with pytest.raises(ValueError, match="Erdőrészletek"):
        job.run(selection(), prepare=True)
    assert job.archive is None


@pytest.mark.parametrize("fmt", ["shp", "gpkg"])
def test_empty_point_layer_preserves_schema(monkeypatch, fmt, tmp_path):
    import pyogrio

    c = Server()
    monkeypatch.setattr(c, "count_features", lambda *a, **kw: 0)
    monkeypatch.setattr(c, "feature_schema", lambda name: {"ERVTOL": "dateTime"})
    monkeypatch.setattr(c, "feature_geometry", lambda name: "Point")
    job = AreaDownload(c, tuple(BBOX))
    report = job.run(selection(vector=fmt, table="", layers=["tuz_cim"]), prepare=True)
    with ZipFile(io.BytesIO(job.archive)) as z:
        z.extractall(tmp_path)
    assert pyogrio.read_info(tmp_path / ("tuz_cim." + fmt))["geometry_type"] == "Point"
    assert report["layers"][0]["fields"][0]["storage"] == "string"
