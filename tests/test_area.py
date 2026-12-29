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

    def count_features(self, layer, *, bbox, bbox_srs):
        self.hits.append(layer)
        return 2 if self.limit and layer == "KUL_TAG" else 1

    def get_vector(self, layer, *, bbox, bbox_srs, max_features):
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


def test_unsplittable_area_stops_after_bounded_attempts(monkeypatch):
    c = Server()
    monkeypatch.setattr(c, "count_features", lambda *a, **kw: 10001)

    def capped(*a, **kw):
        c.vectors.append(kw["bbox"])
        return {"features": [{}], "numberMatched": 10001}

    monkeypatch.setattr(c, "get_vector", capped)
    job = AreaDownload(c, tuple(BBOX))
    with pytest.raises(ValueError, match="kisebb területet"):
        job.run(selection(), prepare=True)
    assert 1 < len(c.vectors) < 10 and not job.archive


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


class Tiles(Server):
    """Two identical boundary records have different, request-local WFS IDs."""

    def __init__(self, bbox=BBOX):
        super().__init__()
        self.bounds = tuple(bbox)
        x, y, r, t = self.bounds
        self.mid = (y + t) / 2
        self.points = [
            ((x + r) / 2, (y + self.mid) / 2),
            ((x + r) / 2, self.mid),
            ((x + r) / 2, self.mid),
            ((x + r) / 2, (t + self.mid) / 2),
        ]
        self.inconsistent = False
        self.capped = False

    def rows(self, bbox):
        return [xy for xy in self.points if bbox[0] <= xy[0] <= bbox[2] and bbox[1] <= xy[1] <= bbox[3]]

    def count_features(self, layer, *, bbox, bbox_srs):
        self.hits.append(bbox)
        return len(self.rows(bbox))

    def get_vector(self, layer, *, bbox, bbox_srs, max_features):
        self.vectors.append(bbox)
        rows = self.rows(bbox)
        assert bbox_srs == "EPSG:23700"
        limit = min(3, max_features) if self.capped else max_features
        return {
            "type": "FeatureCollection",
            "numberMatched": len(rows),
            "numberReturned": min(limit, len(rows)),
            "features": [
                {
                    "type": "Feature",
                    "id": f"{len(self.vectors)}-{i}",
                    "geometry": {"type": "Point", "coordinates": eov_to_web_mercator(*xy)},
                    "properties": {"CODE": "changed" if self.inconsistent and bbox[1] == self.mid else "001"},
                }
                for i, xy in enumerate(rows[:limit])
            ],
        }


@pytest.mark.parametrize("reason", ["count", "server_cap", "span"])
def test_split_merge_repeated_boundary_records(monkeypatch, reason):
    from erdoterkep_client import area

    c = Tiles()
    if reason == "count":
        monkeypatch.setattr(area, "MAX_FEATURES", 3)
    if reason == "span":
        monkeypatch.setattr(area, "MAX_TILE_SPAN", 400)
    c.capped = reason == "server_cap"
    job = AreaDownload(c, tuple(BBOX))
    plan = selection(enrich=False)
    preview = job.run(plan, prepare=False)
    assert not c.vectors and preview["layers"][0]["hits"] == 4
    events = []
    report = job.run(plan, prepare=True, progress=events.append)
    info = report["layers"][0]
    assert info["tiles"] == 2 and info["duplicates_removed"] == 2
    assert info["hits"] == info["count"] == 4
    assert len(c.vectors) == 2 + int(c.capped)
    assert c.vectors[-2][3] == c.vectors[-1][1] == c.mid
    assert any("egyesítés" in msg.lower() for msg in events)
    with ZipFile(io.BytesIO(job.archive)) as z:
        records = json.loads(z.read("erdoreszletek_eredeti.json"))
        assert [r["key"] for r in records] == [1, 2, 3, 4]
        assert len(z.read("erdoreszletek.csv").splitlines()) == 5
        assert len(json.loads(z.read("erdoreszletek.geojson"))["features"]) == 4
    assert job.run(plan, prepare=True)["layers"][0] == info
    assert len(c.vectors) == 2 + int(c.capped)


def test_merge_refuses_changed_boundary_features(monkeypatch):
    from erdoterkep_client import area

    monkeypatch.setattr(area, "MAX_FEATURES", 3)
    c = Tiles()
    c.inconsistent = True
    job = AreaDownload(c, tuple(BBOX))
    with pytest.raises(ValueError, match="egyesítés"):
        job.run(selection(), prepare=True)
    assert not job.archive
    c.inconsistent = False
    assert job.run(selection(), prepare=True)["verified"]


def test_raster_mosaic_uses_exact_pixel_boundaries(monkeypatch):
    c = Server()
    requests = []

    def draw(key, bbox, *, width, height, srs, image_format):
        requests.append((bbox, width, height))
        buf = io.BytesIO()
        Image.new("RGBA", (width, height), (len(requests), 22, 33, 124)).save(buf, "PNG")
        return buf.getvalue()

    monkeypatch.setattr(c, "get_raster", draw)
    bbox = [700000, 300000, 701601, 301602]
    job = AreaDownload(c, tuple(bbox))
    report = job.run(selection(bbox=bbox, layers=["erdoreszletek"], vector="", table="", raster=True), prepare=True)
    assert report["images"][0]["tiles"] == 4
    assert len(requests) == 4
    assert requests[0][0][2] == requests[1][0][0]
    assert requests[0][0][1] == requests[2][0][3]
    assert all(w <= 1600 and h <= 1600 for _, w, h in requests)
    with ZipFile(io.BytesIO(job.archive)) as z:
        image = Image.open(io.BytesIO(z.read("erdoreszletek.png")))
        assert image.size == (1601, 1602)
        assert [image.getpixel(p) for p in [(0, 0), (1600, 0), (0, 1601), (1600, 1601)]] == [
            (i, 22, 33, 124) for i in range(1, 5)
        ]
        assert list(map(float, z.read("erdoreszletek.pgw").splitlines())) == [1, 0, 0, -1, 700000.5, 301601.5]


def test_capped_hits_use_total_matches_and_eov_query(monkeypatch):
    from requests import Response

    from erdoterkep_client import area
    from erdoterkep_client.client import NebihGeoServerClient

    c = Tiles()
    monkeypatch.setattr(area, "MAX_FEATURES", 3)
    with NebihGeoServerClient() as client:

        def get(url, *, params, timeout):
            assert params["srsName"] == "EPSG:3857"
            assert params["bbox"].endswith(",EPSG:23700")
            coords = tuple(map(float, params["bbox"].split(",")[:4]))
            assert BBOX[0] <= coords[0] < coords[2] <= BBOX[2]
            response = Response()
            response.status_code = 200
            if params.get("resultType") == "hits":
                response._content = b'<FeatureCollection numberOfFeatures="3"/>'
            else:
                data = c.get_vector("", bbox=coords, max_features=params["maxFeatures"], bbox_srs="EPSG:23700")
                response._content = json.dumps(data).encode()
            return response

        monkeypatch.setattr(client.session, "get", get)
        monkeypatch.setattr(client, "feature_schema", c.feature_schema)
        monkeypatch.setattr(client, "feature_geometry", c.feature_geometry)
        job = AreaDownload(client, tuple(BBOX))
        assert job.run(selection(), prepare=False)["layers"][0]["hits"] == 4
        info = job.run(selection(), prepare=True)["layers"][0]
        assert info["tiles"] == 2 and info["count"] == 4


def test_cancel_before_second_tile_leaves_no_download(monkeypatch):
    from concurrent.futures import CancelledError

    from erdoterkep_client import area

    monkeypatch.setattr(area, "MAX_FEATURES", 3)
    c = Tiles()
    job = AreaDownload(c, tuple(BBOX))

    def stop_after_one(message):
        if c.vectors:
            raise CancelledError

    with pytest.raises(CancelledError):
        job.run(selection(), prepare=True, progress=stop_after_one)
    assert len(c.vectors) == 1
    assert job.archive is None


def test_resume_vector_after_restart_and_cap(monkeypatch, tmp_path):
    c = Tiles()
    c.capped = True
    fetch = c.get_vector
    requests = []

    def interrupted(*a, **kw):
        requests.append(kw["bbox"])
        if len(requests) == 3:
            raise TimeoutError("offline")
        return fetch(*a, **kw)

    monkeypatch.setattr(c, "get_vector", interrupted)
    plan = selection(enrich=False)
    first = AreaDownload(c, tuple(BBOX), cache_dir=tmp_path)
    with pytest.raises(ValueError, match="offline"):
        first.run(plan, prepare=True)
    assert first.archive is None
    # The capped parent request (split decision) and first child are both on disk.
    again = AreaDownload(c, tuple(map(float, BBOX)), cache_dir=tmp_path)
    result = again.run(selection(enrich=False, table="xlsx"), prepare=True)
    assert len(requests) == 4 and requests[2] == requests[3]
    assert result["layers"][0]["reused_tiles"] == 1
    assert result["layers"][0]["oldest_cached_at"] <= result["layers"][0]["fetched_at"]
    assert result["layers"][0]["count"] == 4
    with ZipFile(io.BytesIO(again.archive)) as z:
        assert len(json.loads(z.read("erdoreszletek_eredeti.json"))) == 4
        assert "erdoreszletek.xlsx" in z.namelist()


def test_cancel_resume_and_refresh(monkeypatch, tmp_path):
    from concurrent.futures import CancelledError

    from erdoterkep_client import area

    monkeypatch.setattr(area, "MAX_FEATURES", 3)
    c = Tiles()
    job = AreaDownload(c, tuple(BBOX), cache_dir=tmp_path)

    def cancel(msg):
        if c.vectors:
            raise CancelledError

    with pytest.raises(CancelledError):
        job.run(selection(), prepare=True, progress=cancel)
    assert len(c.vectors) == 1
    result = job.run(selection(), prepare=True)
    assert len(c.vectors) == 2 and len(set(c.vectors)) == 2
    assert result["layers"][0]["reused_tiles"] == 1
    job.clear()
    fresh = AreaDownload(c, tuple(BBOX), cache_dir=tmp_path)
    assert fresh.run(selection(), prepare=True)["layers"][0]["reused_tiles"] == 0
    assert len(c.vectors) == 4


def test_resume_only_missing_or_corrupt_map_parts(monkeypatch, tmp_path):
    c = Server()
    calls = []

    def raster(key, bbox, *, width, height, srs, image_format):
        calls.append(bbox)
        if len(calls) == 3:
            raise TimeoutError("offline")
        buf = io.BytesIO()
        Image.new("RGB", (width, height), (1, 2, 3)).save(buf, "PNG")
        return buf.getvalue()

    monkeypatch.setattr(c, "get_raster", raster)
    bbox = [700000, 300000, 701601, 301602]
    plan = selection(bbox=bbox, layers=["erdoreszletek"], vector="", table="", raster=True)
    first = AreaDownload(c, tuple(bbox), cache_dir=tmp_path)
    with pytest.raises(ValueError, match="offline"):
        first.run(plan, prepare=True)
    assert first.archive is None
    second = AreaDownload(c, tuple(bbox), cache_dir=tmp_path)
    assert second.run(plan, prepare=True)["images"][0]["reused_tiles"] == 2
    assert len(calls) == 5 and calls[2] == calls[3]
    next(tmp_path.rglob("*.part")).write_bytes(b"damaged")
    third = AreaDownload(c, tuple(bbox), cache_dir=tmp_path)
    assert third.run(plan, prepare=True)["images"][0]["reused_tiles"] == 3
    assert len(calls) == 6


def test_saved_vector_parts_are_scoped_by_area_source_and_count(monkeypatch, tmp_path):
    c = Server()
    plan = selection()

    def prepare(current):
        return AreaDownload(c, current.bbox, cache_dir=tmp_path).run(current, prepare=True)["layers"][0]

    assert prepare(plan)["reused_tiles"] == 0
    assert prepare(plan)["reused_tiles"] == 1
    assert prepare(selection(bbox=[749957, 318870, 750289, 319441]))["reused_tiles"] == 0
    c.base_url = "https://another.example.test"
    assert prepare(plan)["reused_tiles"] == 0
    monkeypatch.setattr(c, "count_features", lambda *a, **kw: 2)
    with pytest.raises(ValueError, match="rekord"):
        prepare(plan)
    assert len(c.vectors) == 4


def test_progress_tracks_only_complete_leaf_tiles_across_resume(tmp_path):
    from concurrent.futures import CancelledError

    from erdoterkep_client.progress import DownloadProgress

    c = Tiles()
    c.capped = True
    plan = selection(enrich=False)
    first = AreaDownload(c, plan.bbox, cache_dir=tmp_path)
    tracker = DownloadProgress(plan.bbox, 1)

    def cancel(message):
        if len(c.vectors) == 2:
            raise CancelledError

    with pytest.raises(CancelledError):
        first.run(plan, prepare=True, progress=cancel, tracking=tracker)
    assert tracker.snapshot()["completed"] == [c.vectors[1]]
    assert tracker.snapshot()["percent"] == 50
    resumed = AreaDownload(c, plan.bbox, cache_dir=tmp_path)
    tracker = DownloadProgress(plan.bbox, 1)
    resumed.run(plan, prepare=True, tracking=tracker)
    assert tracker.snapshot()["completed"] == c.vectors[1:]
    assert tracker.snapshot()["percent"] == 99
    assert tracker.snapshot()["active"] is None


def test_parallel_wfs_reversed_completion_preserves_export_order(monkeypatch, tmp_path):
    from threading import Event

    from erdoterkep_client.progress import DownloadProgress

    server = Tiles()
    server.capped = True
    second = Tiles()
    upper_done = Event()
    plan = selection(enrich=False)
    tracker = DownloadProgress(plan.bbox, 1)
    fetch = server.get_vector

    def request(layer, **kwargs):
        bounds = kwargs["bbox"]
        if bounds[3] == server.mid:
            assert upper_done.wait(2), "lower half blocked the upper half"
        return fetch(layer, **kwargs)

    complete = tracker.complete

    def done(bounds, **kwargs):
        complete(bounds, **kwargs)
        if bounds[1] == server.mid:
            upper_done.set()

    monkeypatch.setattr(tracker, "complete", done)
    for client in (server, second):
        monkeypatch.setattr(client, "get_vector", request)
    job = AreaDownload(server, plan.bbox, cache_dir=tmp_path, extra_clients=(second,))
    report = job.run(plan, prepare=True, tracking=tracker)
    assert report["layers"][0]["count"] == 4
    assert tracker.snapshot()["completed"][0][1] == server.mid
    assert len(server.vectors) == 3
    with ZipFile(io.BytesIO(job.archive)) as z:
        features = json.loads(z.read("erdoreszletek.geojson"))["features"]
        latitudes = [feature["geometry"]["coordinates"][1] for feature in features]
        assert latitudes == sorted(latitudes)
    again = AreaDownload(server, plan.bbox, cache_dir=tmp_path, extra_clients=(second,))
    assert again.run(plan, prepare=True)["layers"][0]["reused_tiles"] == 2
    assert len(server.vectors) == 3


def test_invalid_subtree_stops_before_requesting_rest(monkeypatch, tmp_path):
    from erdoterkep_client import area

    c = Tiles()
    monkeypatch.setattr(area, "MAX_FEATURES", 3)
    lower, upper = area._split(c.bounds)

    def inconsistent(layer, *, bbox, **kwargs):
        c.vectors.append(bbox)
        if bbox == lower:
            return {"features": [{}], "numberMatched": 3}
        return {"features": [], "numberMatched": 0}

    monkeypatch.setattr(c, "get_vector", inconsistent)
    job = AreaDownload(c, c.bounds, cache_dir=tmp_path)
    with pytest.raises(ValueError, match="egyesítés"):
        job.run(selection(), prepare=True)
    assert upper not in c.vectors
    assert not list(tmp_path.rglob("*.part"))


def test_cancel_during_checkpoint_read_does_not_dispatch(monkeypatch):
    from concurrent.futures import CancelledError

    from erdoterkep_client import area

    cancelled = False
    c = Tiles()
    c.capped = True

    def read(self, bounds):
        nonlocal cancelled
        cancelled = True

    def notify(message):
        if cancelled:
            raise CancelledError

    monkeypatch.setattr(area.Parts, "read", read)
    job = AreaDownload(c, c.bounds, extra_clients=(Tiles(),))
    with pytest.raises(CancelledError):
        job.run(selection(), prepare=True, progress=notify)
    assert not c.vectors


def test_worker_failure_stops_dispatch_during_checkpoint_read(monkeypatch):
    from threading import Event

    from erdoterkep_client import area
    from erdoterkep_client.progress import DownloadProgress

    failed = Event()
    c = Tiles()
    other = Tiles()
    plan = selection()
    tracker = DownloadProgress(plan.bbox, 1)
    _, second = area._split(plan.bbox)
    monkeypatch.setattr(area, "MAX_FEATURES", 3)

    def offline(*args, **kwargs):
        raise TimeoutError("offline")

    def read(self, bounds):
        if bounds == second:
            assert failed.wait(2)

    monkeypatch.setattr(c, "get_vector", offline)
    monkeypatch.setattr(area.Parts, "read", read)
    monkeypatch.setattr(tracker, "fail", lambda bounds: failed.set())
    job = AreaDownload(c, c.bounds, extra_clients=(other,))
    with pytest.raises(ValueError, match="offline"):
        job.run(plan, prepare=True, tracking=tracker)
    assert not other.vectors
