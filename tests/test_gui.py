"""Loopback HTTP boundary and job lifecycle. No live requests."""

import time
from threading import Event

import pytest

pytest.importorskip("flask")
from erdoterkep_client import gui


@pytest.fixture
def browser():
    app = gui.create_app("token")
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

    def task(self, plan, *, prepare, progress):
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
    for _ in range(100):
        state = browser.get(f"/api/jobs/{second}").get_json()
        if state["state"] != "running":
            break
        time.sleep(0.01)
    assert state["state"] == "ready"
    assert browser.get(f"/api/jobs/{second}/download").data == b"a zip"
