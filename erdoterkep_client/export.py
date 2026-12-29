"""Saving query results to files: GeoJSON, GML, CSV, Excel, Shapefile."""

from __future__ import annotations

import csv
import json
import re
from collections.abc import Iterable
from decimal import Decimal
from math import isfinite
from pathlib import Path
from typing import Any

from ._optional import require
from .geojson_utils import properties, validate_features
from .models import WEB_MERCATOR, BBox, OutputFormat


def output_path(path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _geopandas() -> Any:
    require("pyogrio", "gpkg")
    return require("geopandas", "gpkg")


def vector_output_format(fmt: str) -> OutputFormat:
    """Check optional writers before sending a WFS request."""
    if fmt == "gml2":
        return "GML2"
    if fmt == "gml3":
        return "GML3"
    if fmt == "gpkg":
        _geopandas()
    elif fmt == "shp":
        require("shapefile", "shp")
    elif fmt != "geojson":
        raise ValueError(f"Unsupported vector file format: {fmt}")
    return "application/json"


def save_geojson(data: dict[str, Any], path: str | Path) -> None:
    save_text(json.dumps(data, ensure_ascii=False, indent=2), path)


def save_text(data: str, path: str | Path) -> None:
    output_path(path).write_text(data, encoding="utf-8")


def save_bytes(data: bytes, path: str | Path) -> None:
    output_path(path).write_bytes(data)


def feature_records(geojson: dict[str, Any], include_geometry: bool = False) -> list[dict[str, Any]]:
    """Return GeoJSON feature properties as plain table records."""
    records: list[dict[str, Any]] = []
    for index, feature in enumerate(geojson.get("features", []), start=1):
        if not isinstance(feature, dict):
            continue
        record = {"feature_index": index, **properties(feature)}
        if include_geometry:
            geometry = feature.get("geometry")
            record["geometry"] = json.dumps(geometry, ensure_ascii=False) if geometry else None
        records.append(record)
    return records


def _table(geojson: dict[str, Any], include_geometry: bool) -> tuple[list[str], list[dict[str, Any]]]:
    records = feature_records(geojson, include_geometry)
    return sorted({key for record in records for key in record}), records


def csv_safe(value: Any) -> Any:
    """Neutralize spreadsheet formulas, preserving genuine negative numbers."""
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    ):
        return "'" + value
    return value


def _write_csv(path: str | Path, rows: Iterable[list[Any]]) -> None:
    with output_path(path).open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerows(map(csv_safe, row) for row in rows)


def _excel_value(value: Any) -> Any:
    # Excel retains at most 15 significant decimal digits in a numeric cell.
    if type(value) in (int, float) and len(Decimal(str(value)).as_tuple().digits) > 15:
        return str(value)
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError("Az Excel cellája legfeljebb 32 767 karaktert tárolhat.")
    return value


def _write_excel(path: str | Path, rows: Iterable[list[Any]]) -> None:
    workbook = require("openpyxl", "excel").Workbook()
    sheet = workbook.active
    sheet.title = "features"
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            cell = sheet.cell(r, c, _excel_value(value))
            if isinstance(cell.value, str):
                cell.data_type = "s"
    workbook.save(output_path(path))


def _rows(fields: list[str], records: Iterable[dict[str, Any]]) -> Iterable[list[Any]]:
    yield fields
    for record in records:
        yield [record.get(field) for field in fields]


def save_csv(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    _write_csv(path, _rows(*_table(geojson, include_geometry)))


def save_excel(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    _write_excel(path, _rows(*_table(geojson, include_geometry)))


def save_table(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    suffix = Path(path).suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        save_excel(geojson, path, include_geometry=include_geometry)
        return
    save_csv(geojson, path, include_geometry=include_geometry)


def _column_type(values: list[Any], declared: str) -> str:
    kinds = {type(v) for v in values if v is not None}
    xsd = declared.split(":")[-1].lower()
    if kinds <= {float, int} and xsd in {"decimal", "float", "double"}:
        return "Float64"
    if kinds == {bool}:
        return "boolean"
    if kinds == {int}:
        return "Int64"
    if kinds and kinds <= {float, int}:
        return "Float64"
    if not kinds:
        if xsd in {"integer", "int", "long", "short", "byte", "nonnegativeinteger", "positiveinteger"}:
            return "Int64"
        if xsd == "boolean":
            return "boolean"
    return "string"


def save_geopackage(
    geojson: dict[str, Any],
    path: str | Path,
    srs: str = WEB_MERCATOR,
    *,
    schema: dict[str, str] | None = None,
    empty_geometry: str | None = None,
) -> int:
    gpd = _geopandas()
    pd = require("pandas", "gpkg")
    shape = require("shapely.geometry", "gpkg").shape
    features = validate_features(geojson)
    if schema is None:
        schema = dict.fromkeys((key for f in features for key in properties(f)), "")
    names = {name.lower() for name in schema}

    def reserved(name: str) -> str:
        while name in names:
            name = "_" + name
        return name

    # Construct nullable columns directly. A float intermediate can round a large integer.
    columns = {}
    for name, declared in schema.items():
        values = [properties(f).get(name) for f in features]
        columns[name] = pd.Series(values, dtype=_column_type(values, declared))
    geom = reserved("geometry")
    columns[geom] = gpd.GeoSeries([shape(f["geometry"]) if f.get("geometry") else None for f in features], crs=srs)
    gdf = gpd.GeoDataFrame(columns, geometry=geom)
    target = output_path(path)
    options = {"FID": reserved("fid"), "GEOMETRY_NAME": reserved("geom")}
    gdf.to_file(
        target,
        geometry_type=empty_geometry if not features else None,
        driver="GPKG",
        layer=target.stem,
        engine="pyogrio",
        layer_options=options,
        index=False,
    )
    return len(gdf)


def shapefile_path(path: Path, layer: str) -> Path:
    if path.suffix.lower() == ".shp":
        return path
    safe_layer = re.sub(r"[^0-9A-Za-z_]+", "_", layer.split(":")[-1]).strip("_")
    return path / f"{safe_layer or 'erdoterkep'}.shp"


def shapefile_parts(path: Path) -> dict[str, Path]:
    return {
        "geometry": path,
        "attributes": path.with_suffix(".dbf"),
        "index": path.with_suffix(".shx"),
        "projection": path.with_suffix(".prj"),
        "encoding": path.with_suffix(".cpg"),
        "metadata": path.with_name(f"{path.stem}_metadata.json"),
    }


def _short_dbf_name(name: str, used: set[str]) -> str:
    """Shrink a field name to the ESRI Shapefile DBF's 10-character limit."""
    base = re.sub(r"[^0-9A-Za-z_]+", "_", str(name)).strip("_").upper()
    if not base:
        base = "FIELD"
    if base[0].isdigit():
        base = f"F_{base}"

    candidate = base[:10]
    index = 1
    while candidate in used:
        suffix = str(index)
        candidate = f"{base[: 10 - len(suffix)]}{suffix}"
        index += 1
    used.add(candidate)
    return candidate


def dbf_names(names: Iterable[str]) -> dict[str, str]:
    used: set[str] = set()
    return {name: _short_dbf_name(name, used) for name in dict.fromkeys(names)}


def _dbf_field_spec(name: str, values: list[Any], declared: str) -> tuple[str, int, int]:
    kind = _column_type(values, declared)
    non_null = [value for value in values if value is not None]
    if kind == "boolean":
        return "L", 1, 0
    if kind == "Int64":
        if any(len(str(v)) > 18 for v in non_null):
            raise ValueError(f"{name} – a szám nem fér el 18 helyen.")
        return "N", 18, 0
    if kind == "Float64":
        decimals = max((len(format(Decimal(str(v)), "f").partition(".")[2]) for v in non_null), default=8)
        decimals = max(1, decimals)
        for v in non_null:
            text = format(float(v), f".{decimals}f")
            if not isfinite(v) or len(text) > 24 or float(text) != v:
                raise ValueError(f"{name} – a szám nem tárolható pontosan 24 helyen.")
        return "F", 24, decimals
    if declared and any(not isinstance(v, str) for v in non_null):
        raise ValueError(f"{name} – eltérő vagy összetett adattípusok a szövegmezőben.")
    size = max((len(str(_dbf_value(v)).encode("utf-8")) for v in non_null), default=1)
    if size > 254:
        raise ValueError(f"{name} – a szöveg {size} UTF-8 bájt, a határ 254.")
    return "C", max(1, size), 0


def _dbf_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return json.dumps(value, ensure_ascii=False)


_KNOWN_PRJ = {
    # EPSG:23700 in ESRI WKT1, also usable without pyproj in the shp-only installation.
    "23700": (
        'PROJCS["Hungarian_1972_Egyseges_Orszagos_Vetuleti",GEOGCS["GCS_Hungarian_1972",'
        'DATUM["D_Hungarian_1972",SPHEROID["GRS_1967",6378160.0,298.247167427]],'
        'PRIMEM["Greenwich",0.0],UNIT["Degree",0.0174532925199433]],'
        'PROJECTION["Hotine_Oblique_Mercator_Azimuth_Center"],'
        'PARAMETER["False_Easting",650000.0],PARAMETER["False_Northing",200000.0],'
        'PARAMETER["Scale_Factor",0.99993],PARAMETER["Azimuth",90.0],'
        'PARAMETER["Longitude_Of_Center",19.0485717777778],'
        'PARAMETER["Latitude_Of_Center",47.1443937222222],UNIT["Meter",1.0]]'
    ),
    "3857": (
        'PROJCS["WGS 84 / Pseudo-Mercator",GEOGCS["WGS 84",'
        'DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]],'
        'PROJECTION["Mercator_1SP"],PARAMETER["central_meridian",0],'
        'PARAMETER["scale_factor",1],PARAMETER["false_easting",0],'
        'PARAMETER["false_northing",0],UNIT["metre",1],'
        'AXIS["X",EAST],AXIS["Y",NORTH],EXTENSION["PROJ4",'
        '"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 '
        '+x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +wktext +no_defs"]]'
    ),
    "4326": (
        'GEOGCS["WGS 84",DATUM["WGS_1984",'
        'SPHEROID["WGS 84",6378137,298.257223563]],'
        'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]'
    ),
}


def write_prj(shp_path: Path, srs: str) -> None:
    epsg = srs.upper().replace("EPSG:", "")
    prj = _KNOWN_PRJ.get(epsg, f'LOCAL_CS["{srs}"]')
    shp_path.with_suffix(".prj").write_text(prj, encoding="ascii")


def _write_shapefile_metadata(
    shp_path: Path,
    layer: str,
    srs: str,
    bbox: BBox | None,
    cql_filter: str | None,
    field_map: dict[str, str],
    feature_count: int,
) -> None:
    parts = shapefile_parts(shp_path)
    metadata_path = parts.pop("metadata")
    metadata = {
        "layer": layer,
        "srs": srs,
        "bbox": bbox,
        "cql_filter": cql_filter,
        "feature_count": feature_count,
        "shapefile_parts": {key: part.name for key, part in parts.items()},
        "dbf_field_map": field_map,
    }
    save_geojson(metadata, metadata_path)


def save_shapefile(
    data: dict[str, Any],
    path: str | Path,
    layer: str,
    srs: str = WEB_MERCATOR,
    bbox: BBox | None = None,
    cql_filter: str | None = None,
    *,
    schema: dict[str, str] | None = None,
    empty_geometry: str | None = None,
) -> int:
    """
    Write a GeoJSON FeatureCollection of polygons to an ESRI Shapefile.

    DBF field names are shortened to the 10-character limit; the original
    names are preserved in a sidecar ``*_metadata.json`` file. GIS packages
    pass their own schema and store the mapping in the package field list.
    """
    shapefile = require("shapefile", "shp")
    features = validate_features(data)
    types = {"Polygon": shapefile.POLYGON, "MultiPolygon": shapefile.POLYGON}
    if schema is not None:
        types.update(
            Point=shapefile.POINT,
            MultiPoint=shapefile.MULTIPOINT,
            LineString=shapefile.POLYLINE,
            MultiLineString=shapefile.POLYLINE,
        )
    shape_types = set()
    for feature in features:
        geometry = feature.get("geometry")
        if geometry is None:
            continue
        if not isinstance(geometry, dict) or geometry.get("type") not in types or not geometry.get("coordinates"):
            raise ValueError("Üres vagy nem támogatott Shapefile-geometria.")
        shape_types.add(types[geometry["type"]])
    if len(shape_types) > 1:
        raise ValueError("A Shapefile egyféle geometriát tárolhat.")
    shape_type = next(iter(shape_types), types.get(empty_geometry or "", shapefile.POLYGON))

    fields = schema if schema is not None else dict.fromkeys((key for f in features for key in properties(f)), "")
    if len(fields) > 255:
        raise ValueError(f"{len(fields)} mező helyett legfeljebb 255 fér a DBF-be.")
    names = dbf_names(fields)
    specs = {
        names[name]: _dbf_field_spec(name, [properties(f).get(name) for f in features], declared)
        for name, declared in fields.items()
    }
    shp_path = output_path(shapefile_path(Path(path), layer))

    # pyshp 3 appends to existing paths. Truncate only after preflighting all fields.
    with (
        shp_path.open("w+b") as shp,
        shp_path.with_suffix(".shx").open("w+b") as shx,
        shp_path.with_suffix(".dbf").open("w+b") as dbf,
        shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shape_type, encoding="utf-8") as writer,
    ):
        if not fields:
            writer.field("FID", "N", size=18)
        for short_name, (field_type, size, decimal) in specs.items():
            writer.field(short_name, field_type, size=size, decimal=decimal)

        for index, feature in enumerate(features, start=1):
            geometry = feature.get("geometry")
            if geometry is None:
                writer.null()
            elif geometry["type"] == "Point":
                writer.point(*geometry["coordinates"])
            else:
                # The GeoJSON writer also converts ring orientation to the ESRI convention.
                writer.shape(geometry)
            props = properties(feature)
            # pyshp 3 stringifies None in character fields, even truncating it to "N".
            values = [
                "" if props.get(name) is None and specs[short][0] == "C" else _dbf_value(props.get(name))
                for name, short in names.items()
            ]
            writer.record(*(values or [index]))

    write_prj(shp_path, srs)
    shp_path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")
    if schema is None:
        _write_shapefile_metadata(
            shp_path=shp_path,
            layer=layer,
            srs=srs,
            bbox=bbox,
            cql_filter=cql_filter,
            field_map={short: original for original, short in names.items()},
            feature_count=len(features),
        )
    return len(features)
