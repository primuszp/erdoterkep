"""Area-weighted progress for adaptive WFS and regular WMS tiles."""

from erdoterkep_client.progress import DownloadProgress

BOX = (0, 0, 100, 100)
LEFT = (0, 0, 50, 100)
TOP = (50, 50, 100, 100)
BOTTOM = (50, 0, 100, 50)


def test_progress_uses_area_and_ignores_cache_speed(monkeypatch):
    now = 100.0
    monkeypatch.setattr("erdoterkep_client.progress.monotonic", lambda: now)
    progress = DownloadProgress(BOX, 2)
    progress.begin(1, "Erdőrészletek")
    progress.complete(LEFT, cached=True)
    state = progress.snapshot()
    assert state["percent"] == 25
    assert state["eta_seconds"] is None
    assert state["completed"] == [LEFT]
    progress.start(TOP)
    assert progress.snapshot()["active"] == TOP
    now += 2
    progress.complete(TOP)
    state = progress.snapshot()
    assert state["percent"] == 37
    assert state["eta_seconds"] == 10
    assert state["active"] is None
    assert progress.snapshot(1, 1)["completed"] == [TOP]
    progress.start(BOTTOM)
    now += 2
    progress.complete(BOTTOM)
    assert progress.snapshot()["percent"] == 50
    progress.begin(2, "Térképkép")
    state = progress.snapshot(1, 2)
    assert state["completed"] == [] and state["source"] == 2 and state["total"] == 2
    assert state["percent"] == 50 and state["eta_seconds"] == 8
    progress.complete(BOX, cached=True)
    assert progress.snapshot()["percent"] == 99
    assert progress.snapshot(ready=True)["percent"] == 100
    assert progress.snapshot(ready=True)["eta_seconds"] == 0


def test_retries_and_split_probes_are_not_completed_tiles():
    progress = DownloadProgress(BOX, 1)
    progress.begin(1, "Vektor")
    progress.start(BOX)
    progress.pause()
    assert progress.snapshot()["active"] is None
    assert progress.snapshot()["percent"] == 0
    progress.complete(LEFT, cached=True)
    progress.begin(1, "Vektor")
    progress.complete(LEFT, cached=True)
    assert progress.snapshot()["completed"] == [LEFT]
    assert progress.snapshot()["percent"] == 50
    assert progress.snapshot(1, 100)["completed"] == [LEFT]


def test_retry_keeps_completed_layer_grid_when_replaying_in_memory():
    progress = DownloadProgress(BOX, 2)
    progress.begin(1, "Vektor")
    for tile in (LEFT, TOP, BOTTOM):
        progress.complete(tile, cached=True)
    again = progress.begin(1, "Vektor")
    if again:
        again.complete(BOX, cached=True)
    assert progress.snapshot()["completed"] == [LEFT, TOP, BOTTOM]
    progress.begin(2, "Térképkép")
    assert progress.begin(1, "Vektor") is None
    assert progress.snapshot()["source"] == 2
