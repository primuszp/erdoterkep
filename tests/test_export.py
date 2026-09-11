"""Export helpers: pure file I/O, no network."""

from __future__ import annotations

import json
from pathlib import Path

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
