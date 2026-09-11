"""Saving query results to files: GeoJSON, GML, CSV, Excel, Shapefile."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from .exceptions import ResponseFormatError


def save_geojson(data: dict[str, Any], path: str | Path) -> None:
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def save_text(data: str, path: str | Path) -> None:
    Path(path).write_text(data, encoding="utf-8")


def save_bytes(data: bytes, path: str | Path) -> None:
    Path(path).write_bytes(data)


def feature_records(geojson: dict[str, Any], include_geometry: bool = False) -> list[dict[str, Any]]:
    """Return GeoJSON feature properties as plain table records."""
    records: list[dict[str, Any]] = []
    for index, feature in enumerate(geojson.get("features", []), start=1):
        if not isinstance(feature, dict):
            continue
        props = feature.get("properties") or {}
        if not isinstance(props, dict):
            props = {}
        record = {"feature_index": index, **props}
        if include_geometry:
            geometry = feature.get("geometry")
            record["geometry"] = json.dumps(geometry, ensure_ascii=False) if geometry else None
        records.append(record)
    return records


def save_csv(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    records = feature_records(geojson, include_geometry=include_geometry)
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = sorted({key for record in records for key in record})
    with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(records)


def save_excel(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    try:
        from openpyxl import Workbook
    except ImportError as exc:
        raise RuntimeError(
            "Excel export requires openpyxl: python -m pip install erdoterkep-client[excel]"
        ) from exc

    records = feature_records(geojson, include_geometry=include_geometry)
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "features"
    fieldnames = sorted({key for record in records for key in record})
    sheet.append(fieldnames)
    for record in records:
        sheet.append([record.get(field) for field in fieldnames])
    workbook.save(output_path)


def save_table(geojson: dict[str, Any], path: str | Path, include_geometry: bool = False) -> None:
    suffix = Path(path).suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        save_excel(geojson, path, include_geometry=include_geometry)
        return
    save_csv(geojson, path, include_geometry=include_geometry)


def save_geopackage(geojson: dict[str, Any], path: str | Path, srs: str = "EPSG:3857") -> int:
    try:
        import geopandas as gpd
    except ImportError as exc:
        raise RuntimeError(
            "GeoPackage export requires optional dependencies: "
            "python -m pip install erdoterkep-client[gpkg]"
        ) from exc

    output_path = Path(path)
    gdf = gpd.GeoDataFrame.from_features(geojson.get("features", []), crs=srs)
    gdf.to_file(output_path, driver="GPKG", layer=output_path.stem)
    return len(gdf)


def _resolve_shapefile_path(path: Path, layer: str) -> Path:
    if path.suffix.lower() == ".shp":
        return path
    safe_layer = re.sub(r"[^0-9A-Za-z_]+", "_", layer.split(":")[-1]).strip("_")
    return path / f"{safe_layer or 'erdoterkep'}.shp"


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
    original_names: list[str] = []
    seen: set[str] = set()
    for feature in features:
        props = feature.get("properties", {})
        if not isinstance(props, dict):
            continue
        for name in props:
            if name not in seen:
                seen.add(name)
                original_names.append(name)

    field_map: dict[str, str] = {}
    used: set[str] = set()
    for original_name in original_names:
        short_name = _short_dbf_name(original_name, used)
        field_map[short_name] = original_name
    return field_map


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


def _write_geojson_polygon(writer: Any, geometry: dict[str, Any]) -> None:
    geom_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geom_type == "Polygon":
        writer.poly(coordinates)
        return
    if geom_type == "MultiPolygon":
        parts = [ring for polygon in coordinates for ring in polygon]
        writer.poly(parts)
        return
    raise ValueError(f"Shapefile export supports Polygon/MultiPolygon, got: {geom_type}")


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
    bbox: tuple[float, float, float, float] | None,
    cql_filter: str | None,
    field_map: dict[str, str],
    feature_count: int,
) -> None:
    metadata = {
        "layer": layer,
        "srs": srs,
        "bbox": bbox,
        "cql_filter": cql_filter,
        "feature_count": feature_count,
        "shapefile_parts": {
            "geometry": shp_path.name,
            "attributes": f"{shp_path.stem}.dbf",
            "index": f"{shp_path.stem}.shx",
            "projection": f"{shp_path.stem}.prj",
            "encoding": f"{shp_path.stem}.cpg",
        },
        "dbf_field_map": field_map,
    }
    metadata_path = shp_path.with_name(f"{shp_path.stem}_metadata.json")
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")


def save_shapefile(
    data: dict[str, Any],
    path: str | Path,
    layer: str,
    srs: str = "EPSG:3857",
    bbox: tuple[float, float, float, float] | None = None,
    cql_filter: str | None = None,
) -> int:
    """
    Write a GeoJSON FeatureCollection of polygons to an ESRI Shapefile.

    DBF field names are shortened to the 10-character limit; the original
    names are preserved in a sidecar ``*_metadata.json`` file.
    """
    try:
        import shapefile
    except ImportError as exc:
        raise RuntimeError(
            "Shapefile export requires pyshp: python -m pip install erdoterkep-client[shp]"
        ) from exc

    features = data.get("features", [])
    if not isinstance(features, list):
        raise ResponseFormatError("GeoJSON response does not contain a valid feature list")

    shp_path = _resolve_shapefile_path(Path(path), layer)
    shp_path.parent.mkdir(parents=True, exist_ok=True)
    field_map = _shapefile_field_map(features)

    with shapefile.Writer(str(shp_path), shapeType=shapefile.POLYGON, encoding="utf-8") as writer:
        for short_name, original_name in field_map.items():
            values = [
                feature.get("properties", {}).get(original_name)
                for feature in features
                if isinstance(feature, dict)
            ]
            field_type, size, decimal = _dbf_field_spec(values)
            writer.field(short_name, field_type, size=size, decimal=decimal)

        for feature in features:
            geometry = feature.get("geometry") if isinstance(feature, dict) else None
            if not geometry:
                continue
            _write_geojson_polygon(writer, geometry)
            props = feature.get("properties", {})
            writer.record(*[_dbf_value(props.get(original_name)) for original_name in field_map.values()])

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
