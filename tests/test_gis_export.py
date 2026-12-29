"""Read back small, offline GIS exports with the target format's own readers."""

from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from erdoterkep_client import export
from erdoterkep_client.gis_export import dbf_names, write_layer

EOV = "EPSG:23700"
POLYGON = {"type": "Polygon", "coordinates": [[[749950, 318900], [750100, 318910], [750200, 319100], [749950, 318900]]]}


def _shape_support() -> Any:
    pytest.importorskip("pyproj")
    pytest.importorskip("shapely")
    return pytest.importorskip("shapefile")


def collection(*rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "geometry": POLYGON, "properties": row} for row in rows],
    }


def test_legacy_shape_keeps_precision_and_eov(tmp_path: Path) -> None:
    shapefile = pytest.importorskip("shapefile")
    pyproj = pytest.importorskip("pyproj")
    export.save_shapefile(collection({"AREA": 0.000000010123}), tmp_path, "layer", EOV)
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert reader.record(0)["AREA"] == 0.000000010123
    assert pyproj.CRS.from_wkt((tmp_path / "layer.prj").read_text()).to_epsg() == 23700


def test_shape_field_map_bytes_types_and_values(tmp_path: Path) -> None:
    shapefile = _shape_support()

    schema = {"abcdefghijk": "string", "ABCDEFGHIJK1": "string", "EMPTY": "decimal", "OK": "boolean", "ID": "integer"}
    row = {"abcdefghijk": "ő" * 127, "ABCDEFGHIJK1": "", "EMPTY": None, "OK": False, "ID": 0}
    assert list(dbf_names(schema).values()) == ["ABCDEFGHIJ", "ABCDEFGHI1", "EMPTY", "OK", "ID"]
    write_layer(collection(row), tmp_path, "layer", EOV, "shp", "", schema)
    assert {file.suffix for file in tmp_path.iterdir()} == {".prj", ".cpg", ".dbf", ".shp", ".shx"}
    assert (tmp_path / "layer.cpg").read_text() == "UTF-8"
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert reader.fields[3][1] == "F"
        assert list(reader.record(0)) == ["ő" * 127, "", None, False, 0]
        assert reader.record(0)["OK"] is False


@pytest.mark.parametrize("value", ["ű" * 128, 10**21, 1e-30])
def test_shape_rejects_truncation_before_writing(tmp_path: Path, value: Any) -> None:
    _shape_support()

    with pytest.raises(ValueError, match="OFFENDING.*GeoPackage"):
        write_layer(collection({"OFFENDING": value}), tmp_path, "layer", EOV, "shp", "", {"OFFENDING": "string"})
    assert not list(tmp_path.iterdir())


def test_shape_field_limit(tmp_path: Path) -> None:
    _shape_support()

    with pytest.raises(ValueError, match="GeoPackage"):
        write_layer(collection(), tmp_path, "layer", EOV, "shp", "", {f"F{i}": "integer" for i in range(256)})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("empty", [False, True])
def test_gpkg_typed_nulls_and_reserved_columns(tmp_path: Path, empty: bool) -> None:
    pytest.importorskip("geopandas")
    pyogrio = pytest.importorskip("pyogrio")

    schema = {"fid": "string", "geom": "integer", "geometry": "boolean", "NULL_DECIMAL": "decimal", "TXT": "string"}
    first = {"fid": "001", "geom": 9007199254740993, "geometry": False, "NULL_DECIMAL": None, "TXT": ""}
    second = {"fid": "002", "geom": None, "geometry": None, "NULL_DECIMAL": None, "TXT": None}
    write_layer(collection() if empty else collection(first, second), tmp_path, "layer", EOV, "gpkg", "", schema)
    path = tmp_path / "layer.gpkg"
    info = pyogrio.read_info(path)
    assert info["crs"] == EOV
    assert list(info["fields"]) == list(schema)
    assert list(info["dtypes"]) == ["object", "int64", "bool", "float64", "object"]
    with closing(sqlite3.connect(path)) as db:
        rows = db.execute("SELECT fid, geom, geometry, NULL_DECIMAL, TXT FROM layer").fetchall()
    assert rows == ([] if empty else [("001", 9007199254740993, 0, None, ""), ("002", None, None, None, None)])


def test_empty_shape_and_table_still_have_schema(tmp_path: Path) -> None:
    shapefile = _shape_support()

    write_layer(collection(), tmp_path, "layer", EOV, "shp", "csv", {"N": "integer", "KOD": "string"})
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert len(reader) == 0
        assert [(f[0], f[1]) for f in reader.fields[1:]] == [("N", "N"), ("KOD", "C")]
    assert (tmp_path / "layer.csv").read_text(encoding="utf-8-sig") == "N,KOD\n"


def test_geojson_and_csv_preserve_codes_and_protect_against_formulas(tmp_path: Path) -> None:

    row = {"ID": "0003", "NAME": "=1+2", "NOTE": " \t@cmd", "VALUE": -3}
    data = collection(row)
    data["features"][0]["geometry"] = {"type": "Point", "coordinates": (20.3, 48.5)}
    schema = {"ID": "string", "NAME": "string", "NOTE": "string", "VALUE": "integer"}
    write_layer(data, tmp_path, "layer", "EPSG:4326", "geojson", "csv", schema)
    feature = json.loads((tmp_path / "layer.geojson").read_text())["features"][0]
    assert feature["properties"] == row
    assert feature["geometry"]["coordinates"] == [20.3, 48.5]
    with (tmp_path / "layer.csv").open(encoding="utf-8-sig") as file:
        assert list(csv.reader(file)) == [list(row), ["0003", "'=1+2", "' \t@cmd", "-3"]]
    with pytest.raises(ValueError, match="4326"):
        write_layer(data, tmp_path, "layer", EOV, "geojson", "", schema)


def test_excel_preserves_text_and_large_numbers(tmp_path: Path) -> None:
    openpyxl = pytest.importorskip("openpyxl")

    row = {"ID": "0003", "NOTE": "=1+2", "TEXT": "#N/A", "BIG": 12345678901234567, "OK": False}
    write_layer(collection(row), tmp_path, "layer", EOV, "", "xlsx", dict.fromkeys(row, "string"))
    sheet = openpyxl.load_workbook(tmp_path / "layer.xlsx").active
    assert list(sheet.values) == [tuple(row), ("0003", "=1+2", "#N/A", "12345678901234567", False)]
    assert sheet["B2"].data_type == sheet["C2"].data_type == "s"


def test_readback_detects_unexpected_dbf_value_change(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _shape_support()

    monkeypatch.setattr(export, "_dbf_value", lambda value: "B")
    with pytest.raises(ValueError, match="NAME.*GeoPackage"):
        write_layer(collection({"NAME": "A"}), tmp_path, "layer", EOV, "shp", "", {"NAME": "string"})


def test_shape_null_text_never_becomes_literal_none(tmp_path: Path) -> None:
    shapefile = _shape_support()

    data = collection({"NAME": None, "EMPTY": None}, {"NAME": "Árvíz", "EMPTY": None})
    write_layer(data, tmp_path, "layer", EOV, "shp", "", {"NAME": "string", "EMPTY": "string"})
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert list(reader.record(0)) == ["", ""]
        assert list(reader.record(1)) == ["Árvíz", ""]


@pytest.mark.parametrize("kind,coords", [("Point", (21, 48)), ("LineString", ((21, 48), (22, 47)))])
def test_wgs84_shape_accepts_non_polygon_layers(tmp_path: Path, kind: str, coords: tuple) -> None:
    shapefile = _shape_support()

    data = collection({"ID": 42})
    data["features"][0]["geometry"] = {"type": kind, "coordinates": coords}
    write_layer(data, tmp_path, "layer", "EPSG:4326", "shp", "", {"ID": "integer"})
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert reader.shape(0).__geo_interface__["type"] == kind


def test_shape_readback_rejects_all_null_type_loss(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _shape_support()

    save = export.save_shapefile

    def change_field_type(*args: Any, **kwargs: Any) -> int:
        count = save(*args, **kwargs)
        with (tmp_path / "layer.dbf").open("r+b") as dbf:
            dbf.seek(32 + 11)  # field type byte in the first DBF descriptor
            dbf.write(b"C")
        return count

    monkeypatch.setattr(export, "save_shapefile", change_field_type)
    with pytest.raises(ValueError, match="EMPTY.*GeoPackage"):
        write_layer(collection(), tmp_path, "layer", EOV, "shp", "", {"EMPTY": "integer"})


def test_shape_rejects_z_loss(tmp_path: Path) -> None:
    _shape_support()

    data = collection({"ID": 42})
    data["features"][0]["geometry"] = {"type": "Point", "coordinates": [750000, 319000, 105]}
    with pytest.raises(ValueError, match="GeoPackage"):
        write_layer(data, tmp_path, "layer", EOV, "shp", "", {"ID": "integer"})
    assert not list(tmp_path.iterdir())


def test_overwriting_shape_does_not_append_previous_records(tmp_path: Path) -> None:
    shapefile = pytest.importorskip("shapefile")
    export.save_shapefile(collection({"CODE": "first"}), tmp_path, "layer", EOV)
    export.save_shapefile(collection({"NEW": "changed"}), tmp_path, "layer", EOV)
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert len(reader) == 1
        assert reader.record(0)["NEW"] == "changed"


def test_integral_sample_keeps_declared_decimal_type(tmp_path: Path) -> None:
    shapefile = _shape_support()

    write_layer(collection({"TER": 1}), tmp_path, "layer", EOV, "shp", "", {"TER": "decimal"})
    with shapefile.Reader(str(tmp_path / "layer.shp")) as reader:
        assert reader.fields[1][1] == "F"
        assert reader.record(0)["TER"] == 1


@pytest.mark.parametrize("values", [[float("inf")], ["004", 0], ["text", False]])
def test_shape_rejects_unrepresentable_types_before_writing(tmp_path: Path, values: list[Any]) -> None:
    _shape_support()

    data = collection(*({"FIELD": value} for value in values))
    with pytest.raises(ValueError, match="FIELD.*GeoPackage"):
        write_layer(data, tmp_path, "layer", EOV, "shp", "", {"FIELD": "string"})
    assert not list(tmp_path.iterdir())
