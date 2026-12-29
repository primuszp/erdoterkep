"""Export helpers: pure file I/O, no network."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from erdoterkep_client import export

SAMPLE_GEOJSON = {
    "type": "FeatureCollection",
    "features": [
        {"type": "Feature", "properties": {"NAME": "Alfa", "AREA": 12.5}, "geometry": None},
        {"type": "Feature", "properties": {"NAME": "Béta", "AREA": 7.0}, "geometry": None},
    ],
}


def test_feature_records_adds_feature_index() -> None:
    records = export.feature_records(SAMPLE_GEOJSON)
    assert [r["feature_index"] for r in records] == [1, 2]
    assert records[0]["NAME"] == "Alfa"


def test_save_geojson_roundtrip(tmp_path: Path) -> None:
    out = tmp_path / "out.geojson"
    export.save_geojson(SAMPLE_GEOJSON, out)
    assert json.loads(out.read_text(encoding="utf-8")) == SAMPLE_GEOJSON


def test_save_csv_writes_expected_rows(tmp_path: Path) -> None:
    out = tmp_path / "out.csv"
    export.save_csv(SAMPLE_GEOJSON, out)
    text = out.read_text(encoding="utf-8-sig")
    assert "Alfa" in text
    assert "Béta" in text


def test_save_table_dispatches_on_extension(tmp_path: Path) -> None:
    csv_out = tmp_path / "out.csv"
    export.save_table(SAMPLE_GEOJSON, csv_out)
    assert csv_out.exists()


def test_nested_export_paths(tmp_path):
    out = tmp_path / "nested" / "data.geojson"
    export.save_geojson(SAMPLE_GEOJSON, out)
    assert json.loads(out.read_text()) == SAMPLE_GEOJSON


def test_shape_null_geometry_keeps_record_count_and_mapping(tmp_path):
    shapefile = pytest.importorskip("shapefile")
    path = tmp_path / "sample.shp"
    assert export.save_shapefile(SAMPLE_GEOJSON, path, "test") == 2
    with shapefile.Reader(str(path)) as reader:
        assert len(reader) == 2
        assert reader.record(1)["NAME"] == "Béta"
    assert json.loads(path.with_name("sample_metadata.json").read_text())["feature_count"] == 2


@pytest.mark.parametrize("features", [[], [{"geometry": None, "properties": None}]])
def test_shapefile_without_fields(tmp_path, features):
    shapefile = pytest.importorskip("shapefile")
    path = tmp_path / "empty.shp"
    export.save_shapefile({"features": features}, path, "test")
    with shapefile.Reader(str(path)) as reader:
        assert len(reader) == len(features)


def test_invalid_shape_does_not_truncate_existing_file(tmp_path):
    pytest.importorskip("shapefile")
    out = tmp_path / "saved.shp"
    out.write_bytes(b"original")
    with pytest.raises(ValueError):
        export.save_shapefile(
            {"features": [{"properties": {"X": 1}, "geometry": {"type": "Point", "coordinates": [0, 0]}}]}, out, "test"
        )
    assert out.read_bytes() == b"original"


def test_excel_and_csv_columns_match(tmp_path):
    import csv

    openpyxl = pytest.importorskip("openpyxl")
    export.save_table(SAMPLE_GEOJSON, tmp_path / "data.xlsx")
    export.save_table(SAMPLE_GEOJSON, tmp_path / "data.csv")
    sheet = openpyxl.load_workbook(tmp_path / "data.xlsx").active
    with (tmp_path / "data.csv").open(encoding="utf-8-sig") as stream:
        header, *rows = csv.reader(stream)
    assert header == ["AREA", "NAME", "feature_index"]
    assert list(sheet.values) == [tuple(header), *((float(area), name, int(i)) for area, name, i in rows)]


def test_shapefile_normalizes_exterior_ring_orientation(tmp_path):
    shapefile = pytest.importorskip("shapefile")
    polygon = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    path = tmp_path / "parcel.shp"
    export.save_shapefile({"features": [{"geometry": polygon}]}, path, "test")
    with shapefile.Reader(str(path)) as reader:
        assert shapefile.is_cw(reader.shape(0).points)
