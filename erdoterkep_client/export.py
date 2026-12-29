"""Saving query results to files: GeoJSON, GML, CSV, Excel, Shapefile."""

from __future__ import annotations

import csv
import json
import re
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


def save_csv(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    fields, records = _table(geojson, include_geometry)
    with output_path(path).open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def save_excel(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    workbook = require("openpyxl", "excel").Workbook()
    sheet = workbook.active
    sheet.title = "features"
    fields, records = _table(geojson, include_geometry)
    sheet.append(fields)
    for record in records:
        sheet.append([record.get(field) for field in fields])
    workbook.save(output_path(path))


def save_table(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    suffix = Path(path).suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        save_excel(geojson, path, include_geometry=include_geometry)
        return
    save_csv(geojson, path, include_geometry=include_geometry)


def save_geopackage(geojson: dict[str, Any], path: str | Path, srs: str = WEB_MERCATOR) -> int:
    gpd = _geopandas()
    features = validate_features(geojson)
    if features:
        gdf = gpd.GeoDataFrame.from_features(features, crs=srs)
    else:
        gdf = gpd.GeoDataFrame(geometry=[], crs=srs)
    target = output_path(path)
    gdf.to_file(target, driver="GPKG", layer=target.stem, engine="pyogrio")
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


def _shapefile_field_map(features: list[dict[str, Any]]) -> dict[str, str]:
    names = dict.fromkeys(name for feature in features for name in properties(feature))
    used: set[str] = set()
    return {_short_dbf_name(name, used): name for name in names}


def _dbf_field_spec(values: list[Any]) -> tuple[str, int, int]:
    non_null = [value for value in values if value is not None]
    if non_null and all(isinstance(value, bool) for value in non_null):
        return "L", 1, 0
    if non_null and all(isinstance(value, int) and not isinstance(value, bool) for value in non_null):
        return "N", 18, 0
    if non_null and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in non_null):
        return "F", 24, 8
    return "C", 254, 0


def _dbf_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return json.dumps(value, ensure_ascii=False)


_KNOWN_PRJ = {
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


def _write_prj(shp_path: Path, srs: str) -> None:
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
) -> int:
    """
    Write a GeoJSON FeatureCollection of polygons to an ESRI Shapefile.

    DBF field names are shortened to the 10-character limit; the original
    names are preserved in a sidecar ``*_metadata.json`` file.
    """
    shapefile = require("shapefile", "shp")
    features = validate_features(data)
    # Check every geometry before opening (and truncating) a previous export.
    for feature in features:
        geometry = feature.get("geometry")
        if geometry is not None and (
            not isinstance(geometry, dict)
            or geometry.get("type") not in {"Polygon", "MultiPolygon"}
            or not geometry.get("coordinates")
        ):
            raise ValueError("Shapefile export requires non-empty Polygon/MultiPolygon geometries or null")
    field_map = _shapefile_field_map(features)
    shp_path = output_path(shapefile_path(Path(path), layer))

    with shapefile.Writer(str(shp_path), shapeType=shapefile.POLYGON, encoding="utf-8") as writer:
        if not field_map:
            writer.field("FID", "N", size=18)
        for short_name, original_name in field_map.items():
            values = [properties(feature).get(original_name) for feature in features]
            field_type, size, decimal = _dbf_field_spec(values)
            writer.field(short_name, field_type, size=size, decimal=decimal)

        for index, feature in enumerate(features, start=1):
            geometry = feature.get("geometry")
            if geometry is None:
                writer.null()
            else:
                # The GeoJSON writer also converts ring orientation to the ESRI convention.
                writer.shape(geometry)
            props = properties(feature)
            values = [_dbf_value(props.get(name)) for name in field_map.values()]
            writer.record(*(values or [index]))

    _write_prj(shp_path, srs)
    shp_path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")
    _write_shapefile_metadata(
        shp_path=shp_path,
        layer=layer,
        srs=srs,
        bbox=bbox,
        cql_filter=cql_filter,
        field_map=field_map,
        feature_count=len(features),
    )
    return len(features)
