"""Preserve original WFS values and verify each proposed supplement."""

from copy import deepcopy

import pytest

from erdoterkep_client import enrichment


def collection(*rows):
    return {
        "type": "FeatureCollection",
        "features": [{"type": "Feature", "id": "001", "properties": row, "geometry": None} for row in rows],
    }


def test_disabled_retains_schema_union_duplicate_ids_and_all_source_values():
    data = collection(
        {"join_key": "A", "WFS_ID": "old", "TERULET": "12 ha", "ZERO": 0, "LATE": None},
        {"LATE": 4.5, "FLAG": False, "TEXT": ""},
    )
    schema = {"UNUSED": "date", "TERULET": "string"}
    before = deepcopy(data)
    result = enrichment.enrich(data, schema, [], False)
    first, second = [f["properties"] for f in result.data["features"]]
    assert data == before
    assert schema == {"UNUSED": "date", "TERULET": "string"}
    assert list(first) == list(second) == list(result.schema)
    assert first["UNUSED"] is None and second["ZERO"] is None
    assert first["ZERO"] == 0 and second["FLAG"] is False and second["TEXT"] == ""
    assert result.schema["LATE"] == "decimal" and result.schema["FLAG"] == "boolean"
    assert first["join_key"] == "A" and first["WFS_ID"] == "old"
    assert first["WFS_ID_2"] == second["WFS_ID_2"] == "001"
    assert (first[result.key], second[result.key]) == (1, 2)
    assert result.log == [] and sum(result.summary.values()) == 0
    assert "TERULET_HA" not in result.schema


def test_empty_layer_keeps_declared_fields():
    result = enrichment.enrich(collection(), {"EMPTY": "integer"}, [], True)
    assert result.data["features"] == [] and result.schema["EMPTY"] == "integer"
    assert result.key in result.schema and result.log == []


def test_names_require_an_unambiguous_authority_and_only_fill_missing_values():
    places = [
        {"HEG_KOD": "007", "HEG_NEV": "Borsodbóta"},
        {"HEG_KOD": "007", "HEG_NEV": "Borsodbóta"},
        {"HEG_KOD": "8", "HEG_NEV": "Más"},
        {"HEG_KOD": "8", "HEG_NEV": "Másik"},
        {"HEG_KOD": "", "HEG_NEV": "Nincs kód"},
    ]
    data = collection(
        {"HEG_KOD": "007", "HEG_NEV": None},
        {"HEG_KOD": "007"},
        {"HEG_KOD": "007", "HEG_NEV": ""},
        {"HEG_KOD": "8", "HEG_NEV": "Eredeti"},
        {"HEG_KOD": "8"},
        {"HEG_KOD": "7"},
        {"HEG_KOD": ""},
    )
    before = deepcopy(data)
    result = enrichment.enrich(data, {}, places, True)
    assert data == before
    assert [f["properties"]["HEG_NEV_KIT"] for f in result.data["features"]] == [
        "Borsodbóta",
        "Borsodbóta",
        "",
        "Eredeti",
        None,
        None,
        None,
    ]
    assert result.summary == {"filled": 2, "ambiguous": 1, "unknown": 2, "derived": 0}
    assert [(e["key"], e["original"]) for e in result.log[:2]] == [(1, "null"), (2, "missing")]
    first = result.log[0]
    assert first["field"] == "HEG_NEV" and first["value"] == "Borsodbóta"
    assert first["method"] and "007" in first["match"] and "MV_HELYSEGEK" in first["source"]


def test_name_without_source_column_never_replaces_heg_or_existing_kit():
    data = collection({"HEG_KOD": 7, "HEG": "Eredeti (7)", "HEG_NEV_KIT": "Már foglalt"})
    result = enrichment.enrich(data, {}, [{"HEG_KOD": "7", "HEG_NEV": "Bóta"}], True)
    row = result.data["features"][0]["properties"]
    assert row["HEG_NEV_KIT_2"] == "Bóta"
    assert row["HEG_NEV_KIT"] == "Már foglalt" and row["HEG"] == "Eredeti (7)"
    assert result.summary["filled"] == 1


def test_no_guessing_from_neighbours_or_unverified_data():
    data = collection({"HEG_KOD": "1", "HEG_NEV": "Bóta", "FAFAJ": "Tölgy"}, {"HEG_KOD": "1"})
    result = enrichment.enrich(data, {}, [], True)
    assert "HEG_NEV_KIT" not in result.schema and "FAFAJ_KIT" not in result.schema
    assert {e["field"] for e in result.log if e["status"] == "unknown"} == {"HEG_NEV", "FAFAJ"}


def test_only_explicit_hectares_fill_missing_registered_area():
    data = collection(
        {"TERULET": "1,50 ha", "TER": None},
        {"TERULET": "0 ha"},
        {"TERULET": "4.1 ha", "TER": 0},
        {"TERULET": "11 m2"},
        {"TERULET": "1-2 ha"},
        {"TERULET": "1 ha (2 ha)"},
    )
    result = enrichment.enrich(data, {"TER": "decimal"}, [], True)
    rows = [f["properties"] for f in result.data["features"]]
    assert [r["TER_KIT"] for r in rows] == [1.5, 0, 0, None, None, None]
    assert rows[0]["TER"] is None and rows[0]["TERULET"] == "1,50 ha"
    assert result.units["TER_KIT"] == "ha" and result.schema["TER_KIT"] == "decimal"
    assert result.summary["filled"] == 2 and result.summary["unknown"] == 3
    assert result.log[0]["source"] == "TERULET" and result.log[0]["field"] == "TER"
    assert "TERULET_HA" not in result.schema


def test_numeric_columns_only_from_matching_units():
    data = collection(
        {
            "TERULET": "0.75 ha",
            "B_FTK_1FSR": "10,3 m3/ha/év (erdőrészlet első fafajsorának megállapított fatermőképessége)",
            "B_FAJL_FAKESZLET_R": "484 m3/ha (erdőrészlet fajlagos fakészlete)",
        },
        {"TERULET": "kb. 1 ha", "B_FTK_1FSR": "10,3 m3/ha", "B_FAJL_FAKESZLET_R": "484 m3/ha/év"},
    )
    result = enrichment.enrich(data, {}, [], True)
    first, second = [f["properties"] for f in result.data["features"]]
    assert first["TERULET_HA"] == 0.75 and first["FTK_M3_HA_EV"] == 10.3 and first["FAK_M3_HA"] == 484
    assert second["TERULET_HA"] is second["FTK_M3_HA_EV"] is second["FAK_M3_HA"] is None
    assert result.summary["derived"] == 3 and result.summary["filled"] == 0


def test_measure_complete_multipolygon_including_inner_boundaries_without_filling_ter():
    pytest.importorskip("shapely", minversion="2")
    data = collection({"TER": None, "AREA_HA": 12}, {"TER": 2, "AREA_HA": 3})
    outer = [[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]
    hole = [[10, 10], [10, 30], [30, 30], [30, 10], [10, 10]]
    other = [[120, 0], [130, 0], [130, 10], [120, 10], [120, 0]]
    data["features"][0]["geometry"] = {"type": "MultiPolygon", "coordinates": [[outer, hole], [other]]}
    data["features"][1]["geometry"] = {"type": "Point", "coordinates": [0, 0]}
    result = enrichment.enrich(data, {"TER": "decimal"}, [], True)
    first, second = [f["properties"] for f in result.data["features"]]
    assert first["AREA_HA"] == 12 and first["AREA_HA_2"] == 0.97 and first["PERIM_M"] == 520
    assert result.units["AREA_HA_2"] == "ha" and result.units["PERIM_M"] == "m"
    assert first["TER"] is None and "TER_KIT" not in result.schema
    assert second["AREA_HA_2"] is second["PERIM_M"] is None
    assert result.summary["derived"] == 2 and result.summary["filled"] == 0


def test_existing_name_disagreeing_with_authority_prevents_fill():
    data = collection({"HEG_KOD": 1, "HEG_NEV": "Helyi"}, {"HEG_KOD": 1})
    result = enrichment.enrich(data, {}, [{"HEG_KOD": 1, "HEG_NEV": "Más"}], True)
    assert "HEG_NEV_KIT" not in result.schema and result.summary["ambiguous"] == 1


def test_inexact_numbers_and_self_intersecting_geometry_never_become_measurements():
    pytest.importorskip("shapely", minversion="2")
    data = collection({"TERULET": "1.234567890123456789 ha"})
    ring = [[0, 0], [1, 1], [1, 0], [0, 1], [0, 0]]
    data["features"][0]["geometry"] = {"type": "Polygon", "coordinates": [ring]}
    result = enrichment.enrich(data, {}, [], True)
    row = result.data["features"][0]["properties"]
    assert row["TERULET_HA"] is row["AREA_HA"] is row["PERIM_M"] is None
    assert {entry["field"] for entry in result.log if entry["status"] == "unknown"} == {
        "TERULET_HA",
        "AREA_HA",
        "PERIM_M",
    }
