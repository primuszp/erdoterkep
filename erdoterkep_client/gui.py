"""Loopback-only interface for the interactive GIS downloader."""

from __future__ import annotations

import argparse
import io
import logging
import secrets
import webbrowser
from concurrent.futures import CancelledError, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from threading import Event, Lock
from typing import Any

from ._optional import require
from .area import AreaDownload, Selection
from .catalog import LAYER_CATALOG
from .client import NebihGeoServerClient
from .projection import ERDOTERKEP_EOV_PROJ4


@dataclass
class _Job:
    id: str = field(default_factory=lambda: secrets.token_hex(12))
    cancelled: Event = field(default_factory=Event)
    status: dict = field(default_factory=lambda: {"state": "running", "message": "Várakozás"})
    archive: bytes | None = None

    def progress(self, message: str) -> None:
        if self.cancelled.is_set():
            raise CancelledError
        self.status = {"state": "running", "message": message}


class _Jobs:
    """One local user and one worker. A stale request can only update its own job."""

    def __init__(self) -> None:
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.client = NebihGeoServerClient(timeout=25)
        self.current: _Job | None = None
        self.area: AreaDownload | None = None
        self.lock = Lock()

    def start(self, plan: Selection, prepare: bool, refresh: bool) -> str:
        with self.lock:
            if self.current:
                self.current.cancelled.set()
            job = self.current = _Job()
            self.worker.submit(self._run, job, plan, prepare, refresh)
            return job.id

    def _run(self, job: _Job, plan: Selection, prepare: bool, refresh: bool) -> None:
        try:
            job.progress("Kijelölés ellenőrzése")
            if refresh or self.area is None or self.area.bbox != plan.bbox:
                self.area = AreaDownload(self.client, plan.bbox)
            report = self.area.run(plan, prepare=prepare, progress=job.progress)
            job.progress("Befejezés")
            job.archive, self.area.archive = self.area.archive, None
            job.status = {"state": "ready", "report": report}
        except Exception as exc:
            if not job.cancelled.is_set():
                logging.getLogger(__name__).exception("Letöltési hiba")
                job.status = {"state": "error", "message": str(exc) or "A lekérés nem sikerült."}

    def close(self) -> None:
        if self.current:
            self.current.cancelled.set()
        self.worker.shutdown(cancel_futures=True)
        self.client.close()


def create_app(token: str) -> Any:
    """Serve the bundled frontend and guard every data request with a per-launch key."""
    flask = require("flask", "gui")
    app = flask.Flask(__name__, static_folder="web", static_url_path="/static")
    app.config.update(TRUSTED_HOSTS=["127.0.0.1", "localhost"], MAX_CONTENT_LENGTH=16384)
    jobs = app.extensions["jobs"] = _Jobs()

    @app.before_request
    def authorize() -> None:
        request = flask.request
        if request.path.startswith("/api/"):
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                flask.abort(403)
            if not secrets.compare_digest(request.headers.get("X-Erdoterkep", "").encode(), token.encode()):
                flask.abort(403)

    @app.after_request
    def headers(response: Any) -> Any:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
            "img-src 'self' data: blob: https://tile.openstreetmap.org https://erdoterkep.nebih.gov.hu"
        )
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if flask.request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def index() -> Any:
        return app.send_static_file("index.html")

    @app.get("/api/catalog")
    def catalog() -> dict:
        return {
            "layers": [asdict(i) for i in LAYER_CATALOG.values()],
            "projection": ERDOTERKEP_EOV_PROJ4,
            "wms": jobs.client.wms_url,
        }

    @app.post("/api/jobs")
    def start() -> Any:
        payload = flask.request.get_json(silent=True)
        if not isinstance(payload, dict) or any(
            type(payload.get(k, False)) is not bool for k in ("prepare", "refresh")
        ):
            return {"message": "Hibás kérés."}, 400
        try:
            plan = Selection.parse(payload)
        except ValueError as exc:
            return {"message": str(exc)}, 400
        return {"id": jobs.start(plan, payload.get("prepare", False), payload.get("refresh", False))}, 202

    def current(job_id: str) -> _Job:
        job = jobs.current
        if job is None or job.cancelled.is_set() or job.id != job_id:
            raise require("werkzeug.exceptions", "gui").NotFound()
        return job

    @app.route("/api/jobs/<job_id>", methods=["GET", "DELETE"])
    def state(job_id: str) -> Any:
        job = current(job_id)
        if flask.request.method == "DELETE":
            job.cancelled.set()
            job.archive = None
            return "", 204
        return job.status

    @app.get("/api/jobs/<job_id>/download")
    def download(job_id: str) -> Any:
        archive = current(job_id).archive
        if archive is None:
            raise require("werkzeug.exceptions", "gui").Conflict()
        return flask.send_file(
            io.BytesIO(archive), mimetype="application/zip", as_attachment=True, download_name="erdoterkep.zip"
        )

    return app


def main() -> None:
    parser = argparse.ArgumentParser(description="Erdőtérkép – helyi GIS-letöltő")
    parser.add_argument("--no-browser", action="store_true", help="Csak az indítási link kiírása.")
    args = parser.parse_args()
    token = secrets.token_urlsafe(32)
    try:
        app = create_app(token)
    except RuntimeError as exc:
        parser.error(str(exc))
    server = require("werkzeug.serving", "gui").make_server("127.0.0.1", 0, app, threaded=True)
    url = f"http://127.0.0.1:{server.server_port}/#{token}"
    print(f"Erdőtérkép · {url}\nLeállítás Ctrl+C billentyűvel.", flush=True)
    try:
        if not args.no_browser:
            webbrowser.open(url)
        server.serve_forever()
    finally:
        server.server_close()
        app.extensions["jobs"].close()


if __name__ == "__main__":
    main()
