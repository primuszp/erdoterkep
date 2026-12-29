"""One EOV selection, cached source layers, and a checked GIS download bundle."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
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

EOV = "EPSG:23700"
WGS84 = "EPSG:4326"
# A single in-memory download must fit before any file can be marked complete.
MAX_FEATURES = 10000
Progress = Callable[[str], None]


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


def _write_map(client: NebihGeoServerClient, key: str, plan: Selection, folder: Path) -> dict:
    bbox = plan.bbox
    left, bottom, right, top = bbox
    w, h = right - left, top - bottom
    scale = min(1.0, 1600 / max(w, h))
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    pixels = client.get_raster(key, bbox, width=width, height=height, srs=EOV, image_format="image/png")
    with require("PIL.Image", "gui").open(io.BytesIO(pixels)) as image:
        if image.format != "PNG" or image.size != (width, height):
            raise ValueError("A kapott térkép formátuma vagy mérete eltér a kérttől.")
        image.verify()
    path = folder / f"{plan.image_name(key)}.png"
    path.write_bytes(pixels)
    dx, dy = w / width, -h / height
    world = (dx, 0, 0, dy, left + dx / 2, top + dy / 2)
    path.with_suffix(".pgw").write_text("".join(f"{v:.16g}\n" for v in world), encoding="ascii")
    export.write_prj(path, EOV)
    info = LAYER_CATALOG[key]
    return {"layer": info.layer, "style": info.style, "width": width, "height": height, "srs": EOV, "file": path.name}


class AreaDownload:
    """Reuse successful WFS requests for one rectangle. Only one caller runs at a time."""

    def __init__(self, client: NebihGeoServerClient, bbox: BBox):
        self.client = client
        self.bbox = bbox
        self.query_bbox = projection.eov_query_bounds(bbox)
        self.archive: bytes | None = None
        self._counts: dict[str, int] = {}
        self._schemas: dict[str, dict[str, str]] = {}
        self._extras: dict[str, dict[str, str]] = {}
        self._data: dict[str, dict] = {}
        self._times: dict[str, str] = {}

    def _count(self, name: str) -> int:
        if name not in self._counts:
            self._counts[name] = self.client.count_features(name, bbox=self.query_bbox)
        return self._counts[name]

    def _load(self, name: str, progress: Progress) -> dict:
        if name not in self._data:
            count = self._count(name)
            if count > MAX_FEATURES:
                raise ValueError(
                    f"{count} találat, egyben legfeljebb {MAX_FEATURES} kérhető. Jelölj ki kisebb területet."
                )
            progress("Objektumok lekérése")
            data = (
                self.client.get_vector(name, bbox=self.query_bbox, max_features=count + 1)
                if count
                else {"type": "FeatureCollection", "features": []}
            )
            candidates = validate_features(data)
            actual = len(candidates)
            if actual != count:
                del self._counts[name]
                raise ValueError(
                    f"A várt {count} helyett {actual} rekord érkezett. Próbáld újra vagy jelölj ki kisebb területet."
                )
            for counter in ("numberMatched", "numberReturned", "totalFeatures"):
                if counter in data and str(data[counter]) != str(count):
                    del self._counts[name]
                    raise ValueError(
                        f"Eltérő WFS-darabszám ({counter} = {data[counter]}, várt = {count}). Frissítsd az előnézetet."
                    )
            progress("Pontos térbeli szűrés")
            selected = spatial.select_features(data, self.bbox)
            self._extras[name] = extra_fields(candidates, self._schemas.get(name, {}))
            self._data[name] = selected
            self._times[name] = _now()
        return self._data[name]

    def _vector(
        self, plan: Selection, item: LayerInfo, folder: Path | None, log: list[dict], progress: Progress
    ) -> dict:
        name, key = item.layer, item.key
        hits = self._count(name)
        if name not in self._schemas:
            progress("Mezőleírás")
            self._schemas[name] = self.client.feature_schema(name)
        schema = self._schemas[name]
        report: dict[str, Any] = {
            "key": key,
            "layer": name,
            "title": item.title,
            "hits": hits,
            "source_fields": len(schema),
            "geometry": self.client.feature_geometry(name),
            "fields": _fields(schema),
        }
        if folder is None:
            return report
        source = self._load(name, progress)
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

    def run(self, plan: Selection, *, prepare: bool, progress: Progress = lambda _: None) -> dict:
        if plan.bbox != self.bbox:
            raise ValueError("A kijelölés megváltozott.")
        self.archive = None
        report: dict[str, Any] = {
            "bbox_eov": self.bbox,
            "bbox_3857": self.query_bbox,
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
        }
        log: list[dict] = []
        with TemporaryDirectory(prefix="erdoterkep-") as temp:
            folder = Path(temp)
            for item in plan.vectors:

                def notify(message: str, title: str = item.title) -> None:
                    progress(f"{title} · {message}")

                notify("Találatok száma")
                try:
                    report["layers"].append(self._vector(plan, item, folder if prepare else None, log, notify))
                except Exception as exc:
                    raise ValueError(f"{item.title} – {exc}") from exc
            if not prepare:
                return report
            for item in plan.images:
                progress(f"{item.title} · Térképkép")
                try:
                    report["images"].append(_write_map(self.client, item.key, plan, folder))
                except Exception as exc:
                    raise ValueError(f"{item.title} – {exc}") from exc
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
