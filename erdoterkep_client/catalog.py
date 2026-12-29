"""Built-in layer catalog: friendly keys/aliases for the raw GeoServer layer names.

Kept free of any HTTP dependency so it can be unit tested and introspected
without a network connection.
"""

from __future__ import annotations

from typing import Any, Literal

from .exceptions import LayerCapabilityError
from .models import LayerInfo


def _entry(key: str, layer: str, title: str, group: str, **kwargs: Any) -> tuple[str, LayerInfo]:
    """Build a (catalog_key, LayerInfo) pair without repeating the key twice."""
    return key, LayerInfo(key=key, layer=layer, title=title, group=group, **kwargs)


LAYER_CATALOG: dict[str, LayerInfo] = dict(
    (
        _entry("erdoreszletek", "KUL_RESZLET_VW", "Erdőrészletek", "erdoreszlet"),
        _entry("erdotagok", "KUL_TAG", "Erdőtagok", "erdoreszlet"),
        _entry("szabad_erdok", "SZRE_VW", "Szabad rendelkezésű erdők", "erdoreszlet"),
        _entry("igazgatasi", "KUL_IGG", "Igazgatási rétegek", "igazgatas"),
        _entry("korzetek", "MV_KORZETEK", "Erdészeti körzetek", "igazgatas"),
        _entry("helysegek", "MV_HELYSEGEK", "Erdészeti helységek", "igazgatas"),
        _entry(
            "nyilvanos_korzetek", "NYILVANOS_KORZETEK", "Nyilvános körzetek", "nyilvanos_tervezes", style="et_korzet"
        ),
        _entry("nyilvanos_erdoterv", "NYILVANOS_ERDOTERVI_ADATOK", "Nyilvános erdőtervi adatok", "nyilvanos_tervezes"),
        _entry(
            "tervezett_reszletjel",
            "NYILVANOS_ERDOTERVI_ADATOK",
            "Tervezett részletjel",
            "nyilvanos_tervezes",
            style="ET_reszlet_felirat",
        ),
        _entry("tulajdonforma", "KUL_RESZLET_VW", "Tulajdonforma", "tematika", style="tulforma"),
        _entry("elsodleges_rendeltetes", "KUL_RESZLET_VW", "Elsődleges rendeltetés", "tematika", style="rendeltetes1"),
        _entry("uzemmod", "KUL_RESZLET_VW", "Üzemmód", "tematika", style="ET_uzemmod"),
        _entry("vedettseg", "KUL_RESZLET_VW", "Védettség", "tematika", style="vedettseg"),
        _entry("natura2000", "KUL_RESZLET_VW", "Natura 2000", "tematika", style="natura"),
        _entry("tuzveszely", "KUL_RESZLET_VW", "Tűzveszélyességi osztály", "tematika", style="tuzveszely"),
        _entry("talajtipus", "KUL_RESZLET_VW", "Talajtípus főcsoport", "tematika", style="genfotal2"),
        _entry("klima", "KUL_RESZLET_VW", "Klíma", "tematika", style="klima"),
        _entry(
            "napi_tuztilalom",
            "NAPI_TUZTILALOM",
            "Napi tűzgyújtási tilalom megyénként",
            "tuzvedelem",
            style="tuztilalom",
        ),
        _entry("tuz_cim", "TUZ_CIM", "Tűzgyújtási tilalom főcíme", "tuzvedelem", style="tuztilalom_cim"),
        _entry(
            "tuz_alcim", "XE_TUZ_CIM", "Tűzgyújtási tilalom alcíme és dátuma", "tuzvedelem", style="tuztilalom_alcim"
        ),
        _entry(
            "tuzgyujtas_terkep",
            "tuzgyujtas",
            "Országos tűzgyújtási tilalom térkép",
            "tuzvedelem",
            vector=False,
            note="Nincs önálló WFS feature type ehhez a réteghez, csak WMS raszterként kérdezhető le.",
        ),
        *(
            _entry(
                f"erdokar_{year}",
                f"kar_reszletek_{year}",
                f"Erdőkár részletek ({year})",
                "erdokar",
                style="kar_sum_kar",
            )
            for year in (2021, 2023, 2024, 2025)
        ),
        _entry("erdeszeti_taj", "etajak", "Erdészeti tájak", "tajbeosztas", style="erdeszeti_taj"),
        _entry(
            "erdotervezesi_osztaly",
            "regionalis_osztalyok",
            "Regionális erdőtervezési osztályok",
            "tajbeosztas",
            style="reg_oszt",
        ),
        _entry("korzet_erdosultseg", "korzet_erdosultseg", "Körzeti erdősültség", "tajbeosztas", style="korzet_charts"),
        _entry(
            "reszlet_friss",
            "RESZLET_FRISS",
            "Frissen módosított erdőrészletek",
            "friss_adatok",
            style="point",
            raster=False,
            note="A szerver oldali WMS renderelés jelenleg hibázik (ORA-13226: nincs térbeli index), "
            "csak WFS-en (vektorosan) kérdezhető le.",
        ),
        _entry(
            "erdo_raszter_2020",
            "erdo2020_raszter",
            "Erdő raszter (2020, bináris)",
            "raszter",
            vector=False,
            note="Bináris erdőfedettségi raszter, nincs hozzá tartozó WFS feature type / attribútumtábla.",
        ),
    )
)


LAYER_ALIASES: dict[str, str] = {
    "erdorészletek": "erdoreszletek",
    "erdőrészletek": "erdoreszletek",
    "erdoreszlet": "erdoreszletek",
    "reszlet": "erdoreszletek",
    "erdotag": "erdotagok",
    "erdőtag": "erdotagok",
    "erdőtagok": "erdotagok",
    "tagok": "erdotagok",
    "szabad": "szabad_erdok",
    "szabad_erdok": "szabad_erdok",
    "szabad rendelkezésű erdők": "szabad_erdok",
    "szabad rendelkezesu erdok": "szabad_erdok",
    "tuzgyujtasi tilalom": "tuzgyujtas_terkep",
    "tűzgyújtási tilalom": "tuzgyujtas_terkep",
    "tuzvedelem": "tuzgyujtas_terkep",
    "tűzvédelem": "tuzgyujtas_terkep",
    "erdokar": "erdokar_2025",
    "erdőkár": "erdokar_2025",
    "erdotaj": "erdeszeti_taj",
    "erdőtáj": "erdeszeti_taj",
    "erdotervezesi_osztaly": "erdotervezesi_osztaly",
    "erdőtervezési osztály": "erdotervezesi_osztaly",
    "erdosultseg": "korzet_erdosultseg",
    "erdősültség": "korzet_erdosultseg",
    "friss reszletek": "reszlet_friss",
    "friss részletek": "reszlet_friss",
}


# Deprecated: legacy raw-layer-name -> title view of LAYER_CATALOG, kept only
# for backward compatibility with earlier releases. Several catalog entries
# share the same raw GeoServer layer (e.g. KUL_RESZLET_VW backs nine themed
# layers), so this can only show one title per raw name; prefer LAYER_CATALOG.
SUPPORTED_LAYERS: dict[str, str] = {}
for _info in LAYER_CATALOG.values():
    SUPPORTED_LAYERS.setdefault(_info.layer, _info.title)
del _info


def _lookup(raw: str) -> LayerInfo | None:
    key = raw.lower()
    return LAYER_CATALOG.get(LAYER_ALIASES.get(key, key))


def resolve_layer(layer: str) -> str:
    """Resolve a catalog key, Hungarian alias, or raw GeoServer layer name."""
    raw = layer.strip()
    info = _lookup(raw)
    return info.layer if info else raw


def layer_info(layer: str) -> LayerInfo | None:
    """Return catalog metadata for a known key, alias, or raw layer."""
    raw = layer.strip()
    if info := _lookup(raw):
        return info
    normalized = raw.split(":")[-1]
    for info in LAYER_CATALOG.values():
        if info.layer == normalized:
            return info
    return None


def list_catalog_layers(group: str | None = None) -> list[LayerInfo]:
    """Return the built-in friendly layer catalog, optionally filtered by group."""
    items = list(LAYER_CATALOG.values())
    if group is not None:
        items = [item for item in items if item.group == group]
    return items


def require_capability(layer: str, capability: Literal["vector", "raster"]) -> None:
    """Fail fast for layers known not to support vector or raster access.

    Some catalog layers only expose one side of WFS/WMS on the live server
    (e.g. a raster-only layer group, or a layer whose WMS rendering is
    currently broken server-side). Unknown/raw layers are not restricted here.
    """
    info = layer_info(layer)
    if info is None:
        return
    supported = info.vector if capability == "vector" else info.raster
    if supported:
        return
    kind = "WFS (vektoros)" if capability == "vector" else "WMS (raszteres)"
    reason = f" {info.note}" if info.note else ""
    raise LayerCapabilityError(f"A(z) '{info.key}' réteg nem érhető el {kind} lekérdezésként.{reason}")
