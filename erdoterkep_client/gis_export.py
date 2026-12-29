"""Write a complete normalized GIS layer and verify it before packaging."""

from __future__ import annotations

import csv
import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from itertools import zip_longest
from pathlib import Path
from typing import Any

from . import export
from ._optional import require
from .export import dbf_names
from .geojson_utils import properties, validate_features


def _check_rows(fields: list[str], expected: Iterable[Iterable[Any]], saved: Iterable[Iterable[Any]]) -> None:
    for index, (source, row) in enumerate(zip_longest(expected, saved), 1):
        if source is None or row is None:
            raise ValueError(f"Eltérő rekordszám a(z) {index}. sornál.")
        expected_row, actual = list(source), list(row)
        if len(expected_row) != len(fields) or len(actual) != len(fields):
            raise ValueError(f"Eltérő mezőszám a(z) {index}. sorban.")
        for name, value, stored in zip(fields, expected_row, actual, strict=True):
            if value != stored:
                raise ValueError(f"{name} – eltérő érték a(z) {index}. sorban.")


def _check_geometry(features: list[dict[str, Any]], geometries: Iterable[Any]) -> None:
    shape = require("shapely.geometry", "gui").shape
    for index, (feature, saved) in enumerate(zip(features, geometries, strict=True), 1):
        if saved is None or not shape(feature["geometry"]).equals(saved):
            raise ValueError(f"Eltérő geometria a(z) {index}. rekordban.")


def _check_shp(path: Path, srs: str, types: dict[str, str], features: list[dict[str, Any]]) -> None:
    fields = list(types)
    crs = require("pyproj", "eov").CRS
    if not crs.from_wkt(path.with_suffix(".prj").read_text("ascii")).equals(crs(srs), ignore_axis_order=True):
        raise ValueError("Eltérő vetület.")
    if path.with_suffix(".cpg").read_text("ascii") != "UTF-8" or not path.with_suffix(".shx").is_file():
        raise ValueError("Hibás karakterkódolás vagy hiányzó index.")
    with require("shapefile", "shp").Reader(str(path), encoding="utf-8") as reader:
        definitions = reader.fields[1:]
        if [f[0] for f in definitions] != (list(dbf_names(fields).values()) or ["FID"]):
            raise ValueError("Eltérő DBF-mezők.")
        if fields:
            dbf_types = {"Int64": "N", "Float64": "F", "boolean": "L", "string": "C"}
            for name, spec in zip(fields, definitions, strict=True):
                if spec[1] != dbf_types[types[name]]:
                    raise ValueError(f"{name} – eltérő DBF-mezőtípus.")
            expected = (
                ["" if row[k] is None and types[k] == "string" else row[k] for k in fields]
                for row in map(properties, features)
            )
            _check_rows(fields, expected, reader.iterRecords())
        shape = require("shapely.geometry", "gui").shape
        _check_geometry(features, (shape(item) for item in reader.iterShapes()))


def _check_gpkg(path: Path, srs: str, types: dict[str, str], features: list[dict[str, Any]]) -> None:
    fields = list(types)
    ogr = require("pyogrio", "gpkg")
    info = ogr.read_info(path)
    if info["crs"] != srs or list(info["fields"]) != fields or info["features"] != len(features):
        raise ValueError("Eltérő GeoPackage-vetület, mezők vagy rekordszám.")
    ogr_types = {"Int64": "int64", "Float64": "float64", "boolean": "bool", "string": "object"}
    for name, dtype in zip(fields, info["dtypes"], strict=True):
        if dtype != ogr_types[types[name]]:
            raise ValueError(f"{name} – eltérő GeoPackage-mezőtípus.")
    # SQLite returns nullable 64-bit integers without the float conversion in a DataFrame.
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute(f'SELECT * FROM "{path.stem}" ORDER BY "{info["fid_column"]}"')
        if [col[0] for col in rows.description] != [info["fid_column"], info["geometry_name"], *fields]:
            raise ValueError("Eltérő GeoPackage-oszlopok.")
        expected = ([properties(f).get(k) for k in fields] for f in features)
        _check_rows(fields, expected, (row[2:] for row in rows))
    _check_geometry(features, ogr.read_dataframe(path, columns=[]).geometry)


def _table(path: Path, fields: list[str], records: list[dict[str, Any]]) -> None:
    rows = export._rows(fields, records)
    if path.suffix == ".csv":
        export._write_csv(path, rows)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            expected = (
                ["" if v is None else str(export.csv_safe(v)) for v in row] for row in export._rows(fields, records)
            )
            _check_rows(fields, expected, csv.reader(stream))
    else:
        export._write_excel(path, rows)
        with closing(require("openpyxl", "excel").load_workbook(path, read_only=True)) as book:
            cells = (
                [None if v == "" else export._excel_value(v) for v in row] for row in export._rows(fields, records)
            )
            _check_rows(fields, cells, book.active.values)


def write_layer(
    data: dict[str, Any],
    directory: Path,
    layer: str,
    srs: str,
    vector: str,
    table: str,
    schema: dict[str, str],
    *,
    geometry: str = "",
) -> None:
    """Write the selected files in a temporary directory, from already projected features."""
    if not layer or Path(layer).name != layer or '"' in layer:
        raise ValueError("Érvénytelen rétegnév.")
    if vector not in {"", "shp", "gpkg", "geojson"} or table not in {"", "csv", "xlsx"}:
        raise ValueError("Ismeretlen exportformátum.")
    features = validate_features(data)
    fields = list(schema)
    records = [properties(feature) for feature in features]
    if any(row.keys() != schema.keys() for row in records):
        raise ValueError(f"{layer} – a rekordok mezői eltérnek a mezőjegyzéktől.")
    path = directory / f"{layer}.{vector}"
    family = {
        "MultiSurface": "MultiPolygon",
        "MultiCurve": "MultiLineString",
        "Curve": "LineString",
        "Surface": "Polygon",
    }.get(geometry, geometry)
    empty_geometry = (
        family
        if family in {"Point", "MultiPoint", "Polygon", "MultiPolygon", "LineString", "MultiLineString"}
        else None
    )
    if vector in {"shp", "gpkg"}:
        types = {k: export._column_type([r[k] for r in records], xsd) for k, xsd in schema.items()}
    if vector == "shp":
        try:
            if features:
                shape = require("shapely.geometry", "gui").shape
                if any(not f.get("geometry") or shape(f["geometry"]).has_z for f in features):
                    raise ValueError("A Shapefile-hoz kétdimenziós geometria szükséges.")
            export.save_shapefile(data, path, layer, srs, schema=schema, empty_geometry=empty_geometry)
            _check_shp(path, srs, types, features)
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"{layer} – {exc} Válassza a GeoPackage formátumot.") from exc
    elif vector == "gpkg":
        export.save_geopackage(data, path, srs, schema=schema, empty_geometry=empty_geometry)
        _check_gpkg(path, srs, types, features)
    elif vector == "geojson":
        if srs != "EPSG:4326":
            raise ValueError("A GeoJSON vetülete EPSG:4326 legyen.")
        collection = {"type": "FeatureCollection", "features": features}
        export.save_geojson(collection, path)
        if json.loads(path.read_text("utf-8")) != json.loads(json.dumps(collection, allow_nan=False)):
            raise ValueError("Eltérő GeoJSON-tartalom.")
    if table:
        _table(directory / f"{layer}.{table}", fields, records)
