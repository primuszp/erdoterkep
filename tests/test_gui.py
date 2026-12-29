"""Loopback HTTP boundary and job lifecycle. No live requests."""

import time
from threading import Event

import pytest

pytest.importorskip("flask")
from erdoterkep_client import gui


@pytest.fixture
def browser(tmp_path):
    app = gui.create_app("token", cache_dir=tmp_path)
    app.testing = True
    with app.test_client() as browser:
        browser.environ_base["HTTP_X_ERDOTERKEP"] = "token"
        yield browser
    app.extensions["jobs"].close()


def test_catalog_is_local_and_protected(browser):
    assert browser.get("/").status_code == 200
    assert browser.get("/api/catalog", headers={"X-Erdoterkep": "wrong"}).status_code == 403
    assert browser.get("/api/catalog", base_url="http://untrusted.test").status_code == 400
    assert browser.get("/api/catalog", headers={"Origin": "http://untrusted.test"}).status_code == 403
    layers = browser.get("/api/catalog").get_json()["layers"]
    assert layers[0]["key"] == "erdoreszletek"
    assert next(layer for layer in layers if layer["key"] == "tuzgyujtas_terkep")["vector"] is False
    assert browser.get("/static/ol.js").status_code == 200


def test_bad_request(browser):
    assert browser.post("/api/jobs", json={"layers": ["../../test"]}).status_code == 400
    assert browser.get("/api/jobs/fake/download").status_code == 404


def test_cancel_invalidates_download(browser, monkeypatch):
    started = Event()
    release = Event()

    def task(self, plan, *, prepare, progress, tracking):
        started.set()
        release.wait(5)
        progress("next")
        self.archive = b"a zip"
        return {"files": ["ok"]}

    monkeypatch.setattr(gui.AreaDownload, "run", task)
    payload = {"bbox": [749957, 318868, 750289, 319441], "layers": ["erdoreszletek"], "vector": "shp", "prepare": True}
    first = browser.post("/api/jobs", json=payload).get_json()["id"]
    assert started.wait(3)
    path = f"/api/jobs/{first}"
    assert browser.get(path + "/download").status_code == 409
    assert browser.delete(path).status_code == 204
    release.set()
    second = browser.post("/api/jobs", json=payload).get_json()["id"]
    assert browser.get(path + "/download").status_code == 404
    state = wait_for_result(browser, f"/api/jobs/{second}")
    assert state["state"] == "ready"
    assert browser.get(f"/api/jobs/{second}/download").data == b"a zip"


MOSAIC = {"bbox": [749000, 318000, 750900, 318500], "layers": ["erdoreszletek"], "raster": True, "prepare": True}


def png(width, height):
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (width, height)).save(out, "PNG")
    return out.getvalue()


def wait_for_result(browser, path):
    for _ in range(250):
        result = browser.get(path).get_json()
        if result["state"] != "running":
            return result
        time.sleep(0.01)
    pytest.fail("worker did not finish")


def test_retry_restart_and_acknowledge(tmp_path, monkeypatch):
    import requests

    calls = []

    def download(self, key, bbox, *, width, height, srs, image_format):
        calls.append(bbox)
        if len(calls) in {2, 3}:
            raise requests.Timeout("offline")
        return png(width, height)

    monkeypatch.setattr(gui.NebihGeoServerClient, "get_raster", download)
    monkeypatch.setattr(gui, "RETRY_DELAYS", (0,), raising=False)

    def submit(browser, payload):
        path = "/api/jobs/" + browser.post("/api/jobs", json=payload).get_json()["id"]
        return path, wait_for_result(browser, path)

    for run in range(2):
        app = gui.create_app("token", cache_dir=tmp_path)
        try:
            with app.test_client() as browser:
                browser.environ_base["HTTP_X_ERDOTERKEP"] = "token"
                plans = browser.get("/api/pending").get_json()
                if not run:
                    assert plans == []
                    path, state = submit(browser, MOSAIC)
                    assert state["state"] == "error" and calls[1] == calls[2]
                    assert state["progress"]["active"] is None
                    assert state["progress"]["percent"] == 50
                    assert browser.post(path + "/complete").status_code == 409
                else:
                    assert plans[0]["plan"]["bbox"] == MOSAIC["bbox"]
                    path, state = submit(browser, {**plans[0]["plan"], "prepare": True})
                    assert state["state"] == "ready" and state["report"]["images"][0]["reused_tiles"] == 1
                    assert len(calls) == 4 and calls[-1] == calls[1]
                    assert browser.get(path + "/download").data.startswith(b"PK")
                    assert browser.get("/api/pending").get_json()
                    assert browser.post(path + "/complete").status_code == 204
                    assert not browser.get("/api/pending").get_json()
                    assert not list(tmp_path.rglob("*.part"))
        finally:
            app.extensions["jobs"].close()


def test_live_map_progress_for_mosaic(monkeypatch, browser):
    from threading import Barrier

    both = Barrier(3)
    release = [Event(), Event()]
    calls = {}

    def raster(self, key, bbox, *, width, height, srs, image_format):
        index = int(bbox[0] > MOSAIC["bbox"][0])
        calls[index] = (bbox, self.session)
        both.wait(2)
        assert release[index].wait(5)
        return png(width, height)

    monkeypatch.setattr(gui.NebihGeoServerClient, "get_raster", raster)
    path = "/api/jobs/" + browser.post("/api/jobs", json=MOSAIC).get_json()["id"]
    cursor = path + "?source=1&after=1"
    try:
        both.wait(2)
        assert calls[0][1] is not calls[1][1]
        snapshot = browser.get(path).get_json()["progress"]
        assert sorted(snapshot["active_tiles"]) == [list(calls[i][0]) for i in range(2)]
        release[1].set()
        for _ in range(150):
            snapshot = browser.get(path).get_json()["progress"]
            if snapshot["completed"]:
                break
            time.sleep(0.01)
        assert snapshot["completed"] == [list(calls[1][0])]
        assert snapshot["active_tiles"] == [list(calls[0][0])]
        assert snapshot["percent"] == 50
        assert snapshot["eta_seconds"] >= 1
        assert browser.get(cursor).get_json()["progress"]["completed"] == []
    finally:
        for event in release:
            event.set()
    state = wait_for_result(browser, cursor)
    assert state["state"] == "ready"
    assert state["progress"]["percent"] == 100
    assert state["progress"]["completed"] == [list(calls[0][0])]


def test_cancel_stops_dispatch_and_resume_reuses_in_flight_tiles(monkeypatch, browser):
    from threading import Barrier

    from erdoterkep_client import area

    monkeypatch.setattr(area, "MAP_TILE", 10)
    payload = {**MOSAIC, "bbox": [749000, 318000, 749030, 318030]}
    first_wave = Barrier(5)
    release = Event()
    calls = []

    def raster(self, key, bbox, *, width, height, srs, image_format):
        calls.append(bbox)
        if not release.is_set():
            first_wave.wait(3)
            assert release.wait(5)
        return png(width, height)

    monkeypatch.setattr(gui.NebihGeoServerClient, "get_raster", raster)
    path = "/api/jobs/" + browser.post("/api/jobs", json=payload).get_json()["id"]
    try:
        first_wave.wait(3)
        assert len(browser.get(path).get_json()["progress"]["active_tiles"]) == 4
        assert browser.delete(path).status_code == 204
    finally:
        release.set()
    again = "/api/jobs/" + browser.post("/api/jobs", json=payload).get_json()["id"]
    state = wait_for_result(browser, again)
    assert state["state"] == "ready"
    assert state["report"]["images"][0]["reused_tiles"] == 4
    assert len(set(calls)) == len(calls) == 9
