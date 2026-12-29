"""One EOV selection, cached source layers, and a checked GIS download bundle."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, CancelledError, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import Any, TypeVar
from zipfile import ZIP_DEFLATED, ZipFile

from . import export, projection, spatial
from ._optional import require
from .catalog import LAYER_CATALOG
from .client import NebihGeoServerClient
from .enrichment import Enriched, enrich, extra_fields
from .exceptions import ResponseFormatError
from .geojson_utils import validate_features
from .gis_export import write_layer
from .models import WEB_MERCATOR, BBox, LayerInfo, validate_bbox
from .progress import DownloadProgress
from .resume import Checkpoint, Parts

EOV = "EPSG:23700"
WGS84 = "EPSG:4326"
MAP_TILE = 1600
MAX_FEATURES = 15  # The public WFS caps resultType=hits and features, but reports full JSON totals.
MAX_TILE_SPAN = 10000  # metres, EOV
Progress = Callable[[str], None]
Clients = tuple[NebihGeoServerClient, ...]
TileResult = TypeVar("TileResult")


@contextmanager
def _layer_errors(item: LayerInfo) -> Iterator[None]:
    try:
        yield
    except CancelledError:
        raise
    except Exception as exc:
        raise ValueError(f"{item.title} – {exc}") from exc


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Selection:
    bbox: BBox
    layers: tuple[LayerInfo, ...]
    vector: str
    table: str
    srs: str
    raster: bool
    enrich: bool

    @classmethod
    def parse(cls, values: dict[str, Any]) -> Selection:
        """Accept only catalogue entries and supported local export choices."""
        area = values.get("bbox")
        if (
            not isinstance(area, list)
            or len(area) != 4
            or not all(type(v) in (float, int) and abs(v) < 10**7 for v in area)
        ):
            raise ValueError("Négy érvényes EOV-koordináta szükséges.")
        bbox: BBox = area[0], area[1], area[2], area[3]
        try:
            validate_bbox(bbox)
        except ValueError as exc:
            raise ValueError("A bal felső sarok legyen a jobb alsótól északnyugatra.") from exc
        keys = values.get("layers")
        if (
            not isinstance(keys, list)
            or not keys
            or len(keys) > len(LAYER_CATALOG)
            or not all(isinstance(k, str) and k in LAYER_CATALOG for k in keys)
        ):
            raise ValueError("Válassz legalább egy réteget a katalógusból.")
        layers = tuple(LAYER_CATALOG[k] for k in dict.fromkeys(keys))
        vector, table, srs = values.get("vector", ""), values.get("table", ""), values.get("srs", EOV)
        raster, augment = values.get("raster", False), values.get("enrich", True)
        if (
            vector not in ("", "geojson", "shp", "gpkg")
            or table not in ("", "xlsx", "csv")
            or srs not in (WGS84, EOV, WEB_MERCATOR)
            or type(raster) is not bool
            or type(augment) is not bool
        ):
            raise ValueError("Érvénytelen formátum, vetület vagy kapcsoló.")
        for item in layers:
            if not ((item.vector and (vector or table)) or (item.raster and raster)):
                raise ValueError(f"{item.title} – válassz a réteghez használható kimenetet.")
        return cls(bbox, layers, vector, table, WGS84 if vector == "geojson" else srs, raster, augment)

    def settings(self) -> dict:
        return {
            "bbox": list(self.bbox),
            "layers": [i.key for i in self.layers],
            "vector": self.vector,
            "table": self.table,
            "srs": self.srs,
            "raster": self.raster,
            "enrich": self.enrich,
        }

    @property
    def vectors(self) -> list[LayerInfo]:
        if not self.vector and not self.table:
            return []
        names = {i.layer for i in self.layers if i.vector}
        # Use the same filename even when only a thematic style was selected.
        result = []
        for item in LAYER_CATALOG.values():
            if item.vector and item.layer in names:
                result.append(item)
                names.remove(item.layer)
        return result

    @property
    def images(self) -> list[LayerInfo]:
        return [i for i in self.layers if self.raster and i.raster]

    def image_name(self, key: str) -> str:
        # A WGS84 SHP and an EOV PNG must never share the same .prj.
        return key + "_map" if self.vector == "shp" else key

    def files(self) -> list[str]:
        names = ["metadata.json"]
        if self.enrich and self.vectors:
            names.append("potlasok.csv")
        for item in self.vectors:
            names.extend([f"{item.key}_mezok.csv", f"{item.key}_eredeti.json"])
            formats = ["shp", "shx", "dbf", "prj", "cpg"] if self.vector == "shp" else [self.vector]
            names.extend(f"{item.key}.{ext}" for ext in [*formats, self.table] if ext)
        for item in self.images:
            names.extend(f"{self.image_name(item.key)}.{ext}" for ext in ("png", "pgw", "prj"))
        return sorted(names)


def _json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")


def _csv(path: Path, columns: Iterable[str], rows: Iterable[dict]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(columns))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: export.csv_safe(v) for k, v in row.items()})


def _fields(schema: dict[str, str], enriched: Enriched | None = None) -> list[dict]:
    short = export.dbf_names(schema)
    return [
        {
            "name": name,
            "type": kind,
            "storage": "string" if kind.lower() in {"date", "datetime", "time"} else "",
            "dbf": short[name],
            "unit": enriched.units.get(name, "") if enriched else "",
            "populated": sum(f["properties"][name] is not None for f in enriched.data["features"])
            if enriched
            else None,
        }
        for name, kind in schema.items()
    ]


def _split(bbox: BBox) -> tuple[BBox, BBox]:
    left, bottom, right, top = bbox
    if right - left >= top - bottom:
        mid = (left + right) / 2
        return (left, bottom, mid, top), (mid, bottom, right, top)
    mid = (bottom + top) / 2
    return (left, bottom, right, mid), (left, mid, right, top)


def _needs_tiles(bbox: BBox, count: int) -> bool:
    return count > MAX_FEATURES or (count > 1 and max(bbox[2] - bbox[0], bbox[3] - bbox[1]) > MAX_TILE_SPAN)


def _matched(data: dict, expected: int | None = None) -> int:
    totals = [str(data[k]) for k in ("numberMatched", "totalFeatures") if k in data]
    if expected is not None:
        totals.append(str(expected))
    if not totals or not totals[0].isdecimal() or len(set(totals)) != 1:
        raise ResponseFormatError("Hiányzó vagy eltérő WFS-darabszám. Frissítsd az előnézetet.")
    return int(totals[0])


def _read_tile(
    client: NebihGeoServerClient, name: str, bbox: BBox, expected: int | None
) -> tuple[int, list[dict] | None]:
    limit = MAX_FEATURES if expected is None else expected + 1
    data = client.get_vector(name, bbox=bbox, bbox_srs=EOV, max_features=limit)
    spatial.check_web_mercator(data)
    rows = validate_features(data)
    count = _matched(data, expected)
    actual = len(rows)
    if "numberReturned" in data and str(data["numberReturned"]) != str(actual):
        raise ResponseFormatError("A kapott rekordok száma eltér a WFS-válaszban jelzettől.")
    if actual == count:
        return count, rows
    if 0 < actual < count and ("numberMatched" in data or "totalFeatures" in data):
        return count, None
    raise ResponseFormatError(f"A várt {count} helyett {actual} rekord érkezett. Próbáld újra.")


def _index_tile(rows: list[dict]) -> dict[tuple[bytes, int], dict]:
    # GeoServer assigns fresh IDs on every call. Preserve repeated equal records within each tile.
    occurrences: Counter[bytes] = Counter()
    indexed = {}
    for row in rows:
        content = json.dumps(
            [row.get("geometry"), row.get("properties")], sort_keys=True, allow_nan=False, separators=(",", ":")
        )
        key = sha256(content.encode()).digest()
        occurrences[key] += 1
        indexed[key, occurrences[key]] = row
    return indexed


def _run_tiles(
    clients: Clients,
    pending: list[BBox],
    parts: Parts,
    tracking: DownloadProgress | None,
    notify: Callable[[], None],
    fetch: Callable[[NebihGeoServerClient, BBox, bytes | None], TileResult],
    accept: Callable[[BBox, TileResult], None],
) -> None:
    """Only the coordinator schedules children, reads checkpoints and assembles results."""
    failed = Event()

    def request(client: NebihGeoServerClient, bounds: BBox, saved: bytes | None) -> TileResult:
        if tracking and saved is None:
            tracking.start(bounds)
        try:
            return fetch(client, bounds, saved)
        except Exception:
            failed.set()
            if tracking:
                tracking.fail(bounds)
            raise

    if len(clients) == 1:
        while pending:
            bounds = pending.pop()
            saved = parts.read(bounds)
            notify()
            accept(bounds, request(clients[0], bounds, saved))
        return

    available = list(reversed(clients))
    # No queued backlog. On error, already running workers finish their atomic saves before retry.
    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        running: dict[Future[TileResult], tuple[NebihGeoServerClient, BBox]] = {}
        while pending or running:
            while pending and available:
                bounds = pending.pop()
                saved = parts.read(bounds)
                notify()
                if failed.is_set():
                    break
                client = available.pop()
                future = pool.submit(request, client, bounds, saved)
                running[future] = client, bounds
            done, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in done:
                client, bounds = running.pop(future)
                available.append(client)
                accept(bounds, future.result())
            if running and not pending:
                notify()


class _MergeError(ResponseFormatError):
    """The source changed across tiles. Invalidate parts only after the workers stop."""


def _download_candidates(
    clients: Clients,
    name: str,
    bbox: BBox,
    count: int,
    progress: Progress,
    parts: Parts,
    tracking: DownloadProgress | None,
) -> tuple[list[dict], dict[str, int]]:
    """Schedule independent WFS requests, then verify every union in spatial order."""
    tiles = received = reused = 0
    pending: list[BBox] = []
    ancestry = {bbox: (bbox, 0, 0, 0)}
    results: dict[BBox, dict[tuple[bytes, int], dict]] = {}

    def fetch(client: NebihGeoServerClient, bounds: BBox, saved: bytes | None) -> tuple[int, list[dict] | None, bool]:
        if saved is None:
            hits, rows = _read_tile(client, name, bounds, count if bounds == bbox else None)
            # Save split decisions as well as complete leaves, including out-of-order replies.
            parts.save(bounds, json.dumps([hits, rows], allow_nan=False).encode())
        else:
            hits, rows = json.loads(saved)
        if tracking:
            tracking.complete(bounds, cached=saved is not None, split=rows is None)
        return hits, rows, saved is not None

    def split(bounds: BBox, hits: int) -> None:
        _, depth, stalled, parent_hits = ancestry[bounds]
        stalled = stalled + 1 if hits == parent_hits else 0
        # A dense cluster may occupy just one corner of a wide rectangle.
        span = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
        if depth >= 24 or (stalled >= 6 and span <= 100):
            raise ResponseFormatError("A felosztás nem csökkenti eléggé a találatszámot. Jelölj ki kisebb területet.")
        for child in reversed(_split(bounds)):
            ancestry[child] = (bounds, depth + 1, stalled, hits)
            pending.append(child)

    def accept(bounds: BBox, result: tuple[int, list[dict] | None, bool]) -> None:
        nonlocal tiles, received, reused
        hits, rows, cached = result
        if rows is None:
            split(bounds, hits)
            return
        tiles += 1
        received += len(rows)
        reused += int(cached)
        results[bounds] = _index_tile(rows)
        # Fold complete sibling pairs immediately, always keeping the first half's records.
        while bounds != bbox:
            parent, _, _, expected = ancestry.pop(bounds)
            first, second = _split(parent)
            if first not in results or second not in results:
                return
            progress(f"Részek egyesítése · {tiles} rész letöltve")
            merged = results.pop(first)
            for key, row in results.pop(second).items():
                merged.setdefault(key, row)
            if len(merged) != expected:
                raise _MergeError(
                    f"Az egyesítés után {expected} helyett {len(merged)} jelölt maradt. Frissítsd az előnézetet."
                )
            results[parent] = merged
            bounds = parent

    def notify() -> None:
        progress(f"Részek lekérése · {tiles} kész · {reused} mentett rész felhasználva")

    if count == 0:
        results[bbox] = {}
        if tracking:
            tracking.complete(bbox, cached=True)
    elif _needs_tiles(bbox, count):
        split(bbox, count)
    else:
        pending.append(bbox)
    try:
        _run_tiles(clients, pending, parts, tracking, notify, fetch, accept)
    except _MergeError:
        parts.clear()
        raise
    candidates = list(results[bbox].values())
    return candidates, {"tiles": tiles, "duplicates_removed": received - count, "reused_tiles": reused}


def _image_size(bbox: BBox) -> tuple[int, int]:
    left, bottom, right, top = bbox
    w, h = right - left, top - bottom
    # Keep one metre per pixel up to four tiles per axis, bounding the RGBA canvas.
    scale = min(1.0, 4 * MAP_TILE / max(w, h))
    return max(1, round(w * scale)), max(1, round(h * scale))


def _write_map(
    clients: Clients,
    item: LayerInfo,
    plan: Selection,
    folder: Path,
    progress: Progress,
    checkpoint: Checkpoint,
    tracking: DownloadProgress | None,
) -> dict:
    key = item.key
    path = folder / f"{plan.image_name(key)}.png"
    left, bottom, right, top = plan.bbox
    width, height = _image_size(plan.bbox)
    parts = checkpoint.layer("wms", item.layer, item.style, width, height, MAP_TILE)
    dx, dy = (right - left) / width, -(top - bottom) / height
    cols, rows = ceil(width / MAP_TILE), ceil(height / MAP_TILE)
    tiles = cols * rows
    pil = require("PIL.Image", "gui")
    mosaic = pil.new("RGBA", (width, height)) if tiles > 1 else None
    positions = {}
    for row in range(rows):
        y0, y1 = row * height // rows, (row + 1) * height // rows
        for col in range(cols):
            x0, x1 = col * width // cols, (col + 1) * width // cols
            bounds = (left + x0 * dx, top + y1 * dy, left + x1 * dx, top + y0 * dy)
            positions[bounds] = (x0, y0, x1 - x0, y1 - y0)

    def fetch(client: NebihGeoServerClient, bounds: BBox, saved: bytes | None) -> Any:
        _, _, w, h = positions[bounds]
        pixels = saved
        if pixels is None:
            pixels = client.get_raster(key, bounds, width=w, height=h, srs=EOV, image_format="image/png")
        with pil.open(io.BytesIO(pixels)) as image:
            if image.format != "PNG" or image.size != (w, h):
                raise ValueError("A kapott térkép formátuma vagy mérete eltér a kérttől.")
            if mosaic is None:
                image.verify()
                result = pixels
            else:
                result = image.convert("RGBA")
        if saved is None:
            parts.save(bounds, pixels)
        if tracking:
            tracking.complete(bounds, cached=saved is not None)
        return result

    completed = 0

    def accept(bounds: BBox, result: Any) -> None:
        nonlocal completed
        if mosaic is None:
            path.write_bytes(result)
        else:
            mosaic.paste(result, positions[bounds][:2])
        completed += 1

    def notify() -> None:
        progress(f"{item.title} · Térképkép · {completed}/{tiles} kész · {parts.reused} mentett rész")

    _run_tiles(clients, list(reversed(positions)), parts, tracking, notify, fetch, accept)
    if mosaic is not None:
        progress(f"{item.title} · {tiles} képrész egyesítése")
        mosaic.save(path)
    world = (dx, 0, 0, dy, left + dx / 2, top + dy / 2)
    path.with_suffix(".pgw").write_text("".join(f"{v:.16g}\n" for v in world), encoding="ascii")
    export.write_prj(path, EOV)
    return {
        "layer": item.layer,
        "style": item.style,
        "width": width,
        "height": height,
        "srs": EOV,
        "file": path.name,
        "tiles": tiles,
        "reused_tiles": parts.reused,
        "oldest_cached_at": parts.oldest_cached_at,
    }


class AreaDownload:
    """Reuse successful WFS requests for one rectangle. Only one caller runs at a time."""

    def __init__(
        self, client: NebihGeoServerClient, bbox: BBox, *, cache_dir: Path | None = None, extra_clients: Clients = ()
    ):
        self.clients = (client, *extra_clients)
        if len({id(c) for c in self.clients}) != len(self.clients) or any(
            c.base_url != client.base_url for c in extra_clients
        ):
            raise ValueError("A párhuzamos lekérésekhez külön kliensek és azonos adatforrás szükséges.")
        self._temp = None
        if cache_dir is None:
            self._temp = TemporaryDirectory(prefix="erdoterkep-parts-")
            cache_dir = Path(self._temp.name)
        self.checkpoint = Checkpoint(cache_dir, client.base_url, bbox)
        self.client = client
        self.bbox = bbox
        self.query_bbox = projection.eov_query_bounds(bbox)
        self.archive: bytes | None = None
        self._counts: dict[str, int] = {}
        self._schemas: dict[str, dict[str, str]] = {}
        self._extras: dict[str, dict[str, str]] = {}
        self._parts: dict[str, dict[str, Any]] = {}
        self._data: dict[str, dict] = {}
        self._times: dict[str, str] = {}

    def clear(self) -> None:
        self.checkpoint.clear()
        self._counts.clear()
        self._schemas.clear()
        self._data.clear()
        self._parts.clear()
        self._times.clear()
        self._extras.clear()
        self.archive = None

    def _count(self, name: str, progress: Progress) -> int:
        if name not in self._counts:
            count = self.client.count_features(name, bbox=self.bbox, bbox_srs=EOV)
            if count == MAX_FEATURES:
                progress("Teljes találatszám ellenőrzése")
                sample = self.client.get_vector(name, bbox=self.bbox, bbox_srs=EOV, max_features=1)
                count = _matched(sample)
                if count < MAX_FEATURES:
                    raise ResponseFormatError("Megváltozott a találatok száma. Frissítsd az előnézetet.")
            self._counts[name] = count
        return self._counts[name]

    def _load(self, name: str, progress: Progress, tracking: DownloadProgress | None = None) -> dict:
        if name not in self._data:
            count = self._count(name, progress)
            parts = self.checkpoint.layer("wfs", name, count, MAX_FEATURES)
            try:
                candidates, stats = _download_candidates(
                    self.clients, name, self.bbox, count, progress, parts, tracking
                )
            except ResponseFormatError:
                del self._counts[name]
                raise
            progress("Pontos térbeli szűrés")
            try:
                selected = spatial.select_features({"type": "FeatureCollection", "features": candidates}, self.bbox)
            except ResponseFormatError:
                parts.clear()
                raise
            self._parts[name] = {**stats, "oldest_cached_at": parts.oldest_cached_at}
            self._extras[name] = extra_fields(candidates, self._schemas.get(name, {}))
            self._data[name] = selected
            self._times[name] = _now()
        elif tracking:
            tracking.complete(self.bbox, cached=True)
        return self._data[name]

    def _vector(
        self,
        plan: Selection,
        item: LayerInfo,
        folder: Path | None,
        log: list[dict],
        progress: Progress,
        tracking: DownloadProgress | None,
    ) -> dict:
        name, key = item.layer, item.key
        hits = self._count(name, progress)
        if name not in self._schemas:
            progress("Mezőleírás")
            self._schemas[name] = self.client.feature_schema(name)
        schema = self._schemas[name]
        report: dict[str, Any] = {
            "key": key,
            "layer": name,
            "title": item.title,
            "hits": hits,
            "split_planned": _needs_tiles(self.bbox, hits),
            "source_fields": len(schema),
            "geometry": self.client.feature_geometry(name),
            "fields": _fields(schema),
        }
        if folder is None:
            return report
        source = self._load(name, progress, tracking)
        report.update(self._parts[name])
        rows = source["features"]
        places = []
        if plan.enrich and any(
            (f.get("properties") or {}).get("HEG_KOD") is not None
            and (f.get("properties") or {}).get("HEG_NEV") is None
            for f in rows
        ):
            progress("Helységnevek ellenőrzése")
            lookup = LAYER_CATALOG["helysegek"].layer
            try:
                places = [f.get("properties") or {} for f in self._load(lookup, progress)["features"]]
                report["lookup"] = {"layer": lookup, "fetched_at": self._times[lookup]}
            except (OSError, ResponseFormatError, ValueError) as exc:
                report["warning"] = f"A helységnevek pótlása elmaradt. {exc}"
        progress("Attribútumok ellenőrzése")
        schema = schema | {k: v for k, v in self._extras[name].items() if k not in schema}
        result = enrich(source, schema, places, plan.enrich)
        fields = _fields(result.schema, result)
        stamp = self._times[name]
        report.update(
            source_fields=len(schema),
            count=len(rows),
            fields=fields,
            summary=result.summary,
            join_key=result.key,
            fetched_at=stamp,
        )
        log.extend({"layer": name, "time": self._times.get(entry["source"], stamp), **entry} for entry in result.log)
        originals = [
            {"key": out["properties"][result.key], "id": f.get("id"), "properties": f.get("properties")}
            for f, out in zip(rows, result.data["features"], strict=True)
        ]
        _json(folder / f"{key}_eredeti.json", originals)
        _csv(folder / f"{key}_mezok.csv", ["name", "type", "storage", "dbf", "unit", "populated"], fields)
        progress("Fájlok írása és visszaolvasása")
        data = spatial.reproject(result.data, plan.srs) if plan.vector else result.data
        write_layer(data, folder, key, plan.srs, plan.vector, plan.table, result.schema, geometry=report["geometry"])
        return report

    def run(
        self,
        plan: Selection,
        *,
        prepare: bool,
        progress: Progress = lambda _: None,
        tracking: DownloadProgress | None = None,
    ) -> dict:
        if plan.bbox != self.bbox:
            raise ValueError("A kijelölés megváltozott.")
        self.archive = None
        if prepare:
            self.checkpoint.remember(plan.settings())
        report: dict[str, Any] = {
            "bbox_eov": self.bbox,
            "bbox_3857": self.query_bbox,
            "query_srs": EOV,
            "created": _now(),
            "source": self.client.base_url,
            "filter": "intersects (EPSG:23700), full geometry",
            "requested": [i.key for i in plan.layers],
            "srs": plan.srs if plan.vector else None,
            "vector": plan.vector,
            "table": plan.table,
            "enrich": plan.enrich,
            "files": plan.files(),
            "layers": [],
            "images": [],
            "split_images": bool(plan.images) and max(_image_size(plan.bbox)) > MAP_TILE,
        }
        log: list[dict] = []
        with TemporaryDirectory(prefix="erdoterkep-") as temp:
            folder = Path(temp)
            vectors = plan.vectors
            for index, item in enumerate(vectors, 1):
                layer = tracking.begin(index, item.title) if tracking else None

                def notify(message: str, title: str = item.title) -> None:
                    progress(f"{title} · {message}")

                notify("Találatok száma")
                with _layer_errors(item):
                    report["layers"].append(self._vector(plan, item, folder if prepare else None, log, notify, layer))
            if not prepare:
                return report
            for index, item in enumerate(plan.images, len(vectors) + 1):
                layer = tracking.begin(index, item.title + " · PNG") if tracking else None
                with _layer_errors(item):
                    report["images"].append(
                        _write_map(self.clients, item, plan, folder, progress, self.checkpoint, layer)
                    )
            progress("ZIP-csomag összeállítása")
            if plan.enrich and plan.vectors:
                _csv(
                    folder / "potlasok.csv",
                    ["layer", "key", "field", "original", "value", "status", "method", "match", "source", "time"],
                    log,
                )
            if report["files"] != sorted([p.name for p in folder.iterdir()] + ["metadata.json"]):
                raise ValueError("A kész fájlok listája eltér a kért csomagtól.")
            report["verified"] = True
            _json(folder / "metadata.json", report)
            buf = io.BytesIO()
            with ZipFile(buf, "w", compression=ZIP_DEFLATED) as archive:
                for path in sorted(folder.iterdir()):
                    archive.write(path, path.name)
            self.archive = buf.getvalue()
        return report
