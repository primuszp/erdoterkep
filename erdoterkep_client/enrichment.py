"""Conservative, auditable supplements to full EOV feature collections."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ._optional import require
from .catalog import LAYER_CATALOG
from .geojson_utils import properties, validate_features

_MEASURES = {
    "TERULET": ("TERULET_HA", "ha", ""),
    "B_FTK_1FSR": ("FTK_M3_HA_EV", "m3/ha/év", "erdőrészlet első fafajsorának megállapított fatermőképessége"),
    "B_FAJL_FAKESZLET_R": ("FAK_M3_HA", "m3/ha", "erdőrészlet fajlagos fakészlete"),
}


@dataclass
class Enriched:
    data: dict
    schema: dict[str, str]
    key: str
    units: dict[str, str]
    log: list[dict]
    summary: dict[str, int]

    def _record(
        self,
        key: int,
        field: str,
        value: Any,
        status: str,
        method: str,
        source: str,
        match: str,
        original: str = "missing",
    ) -> None:
        self.summary[status] += 1
        self.log.append(
            {
                "key": key,
                "field": field,
                "original": original,
                "value": value,
                "status": status,
                "method": method,
                "match": match,
                "source": source,
            }
        )


def enrich(data: dict, schema: dict[str, str], places: list[dict], enabled: bool) -> Enriched:
    """Return one export-ready layer, preserving source properties and feature order."""
    features = validate_features(data)
    rows = [properties(f) for f in features]
    fields = schema | extra_fields(features, schema)
    originals = list(fields)
    units = {name: unit for name, (_, unit, _) in _MEASURES.items() if name in fields}
    if "TER" in fields:
        units["TER"] = "ha"
    key = _add(fields, "JOIN_KEY", "integer")
    fid = _add(fields, "WFS_ID", _infer_type([f.get("id") for f in features]))
    output = []
    for index, (feature, row) in enumerate(zip(features, rows, strict=True), 1):
        values = {name: row.get(name) for name in fields}
        values.update({key: index, fid: feature.get("id")})
        output.append({**feature, "properties": values})
    summary = dict.fromkeys(("filled", "unknown", "ambiguous", "derived"), 0)
    result = Enriched({**data, "features": output}, fields, key, units, [], summary)
    if enabled:
        _fill(result, rows, originals, places)
        _derive(result)
    return result


def extra_fields(features: list[dict], schema: dict[str, str]) -> dict[str, str]:
    """Collect undeclared columns before the exact rectangle discards candidates."""
    extras: dict[str, list] = {}
    for feature in features:
        for name, value in properties(feature).items():
            if name not in schema:
                extras.setdefault(name, []).append(value)
    return {name: _infer_type(values) for name, values in extras.items()}


def _infer_type(values: list) -> str:
    types = {type(value) for value in values if value is not None}
    if types == {bool}:
        return "boolean"
    if types == {int}:
        return "integer"
    if float in types and types <= {float, int}:
        return "decimal"
    return "string"


def _add(fields: dict[str, str], base: str, kind: str) -> str:
    used = {name.casefold() for name in fields}
    name = base
    suffix = 2
    while name.casefold() in used:
        name = f"{base}_{suffix}"
        suffix += 1
    fields[name] = kind
    return name


def _number(text: Any, source: str) -> float | None:
    if not isinstance(text, str):
        return None
    _, unit, description = _MEASURES[source]
    text = text.strip().replace("m³", "m3")
    if description:
        text = text.removesuffix(f"({description})").rstrip()
    match = re.fullmatch(r"([0-9]+(?:[.,][0-9]+)?)\s*" + re.escape(unit), text)
    if not match:
        return None
    number = Decimal(match[1].replace(",", "."))
    value = float(number)
    return value if Decimal(str(value)) == number else None


def _code(row: dict) -> str:
    value = row.get("HEG_KOD")
    if isinstance(value, str) and value.strip():
        return value
    return str(value) if type(value) is int else ""


def _fill(result: Enriched, rows: list[dict], originals: list[str], places: list[dict]) -> None:
    names: dict[str, set[str]] = {}
    for place in places:
        code, name = _code(place), place.get("HEG_NEV")
        if code and isinstance(name, str) and name.strip():
            names.setdefault(code, set()).add(name)
    # Local names can disqualify an external match, never establish one.
    for row in rows:
        code, name = _code(row), row.get("HEG_NEV")
        if code in names and isinstance(name, str) and name.strip():
            names[code].add(name)
    if "HEG_KOD" in originals and "HEG_NEV" not in originals:
        originals.append("HEG_NEV")

    fields = result.schema
    features = result.data["features"]
    fills: dict[str, dict[int, Any]] = {}
    for index, row in enumerate(rows, 1):
        for field in originals:
            if row.get(field) is not None:
                continue
            value: Any = None
            method, match, source = "Nincs igazolt megfeleltetés", "", ""
            status = "unknown"
            if field == "HEG_NEV":
                code = _code(row)
                options = names.get(code, set())
                method, match, source = "Helységkód", f"HEG_KOD={code}", LAYER_CATALOG["helysegek"].layer
                if len(options) == 1:
                    value = next(iter(options))
                elif options:
                    status = "ambiguous"
            elif field == "TER" and "TERULET" in fields:
                value = _number(row.get("TERULET"), "TERULET")
                method, match, source = "Hektárérték", str(index), "TERULET"
            if value is not None:
                fills.setdefault(field, {})[index] = value
                status = "filled"
            state = "null" if field in row else "missing"
            result._record(index, field, value, status, method, source, match, state)

    for field, replacements in fills.items():
        target = _add(fields, f"{field}_KIT", "decimal" if field == "TER" else "string")
        if field in result.units:
            result.units[target] = result.units[field]
        for index, feature in enumerate(features, 1):
            feature["properties"][target] = replacements.get(index, feature["properties"].get(field))


def _derive(result: Enriched) -> None:
    fields = result.schema
    features = result.data["features"]
    derived = {}
    for source, (base, unit, _) in _MEASURES.items():
        if source in fields and not (source == "TERULET" and "TER" in fields):
            derived[source] = _add(fields, base, "decimal")
            result.units[derived[source]] = unit

    def polygon(feature: dict) -> bool:
        return (feature.get("geometry") or {}).get("type") in ("Polygon", "MultiPolygon")

    measure = any(map(polygon, features))
    if measure:
        shape = require("shapely.geometry", "gui").shape
        area = _add(fields, "AREA_HA", "decimal")
        perimeter = _add(fields, "PERIM_M", "decimal")
        result.units.update({area: "ha", perimeter: "m"})

    for index, feature in enumerate(features, 1):
        values = feature["properties"]
        for source, field in derived.items():
            value = _number(values[source], source)
            values[field] = value
            if values[source] is not None:
                status = "derived" if value is not None else "unknown"
                result._record(index, field, value, status, "Mértékegységes számérték", source, str(index))
        if measure:
            values[area] = values[perimeter] = None
            if not polygon(feature):
                continue
            geometry = shape(feature["geometry"])
            if geometry.is_valid and not geometry.is_empty:
                values[area] = geometry.area / 10000
                values[perimeter] = geometry.length
            for field in (area, perimeter):
                status = "derived" if values[field] is not None else "unknown"
                result._record(index, field, values[field], status, "EOV", "geometry", str(index))
