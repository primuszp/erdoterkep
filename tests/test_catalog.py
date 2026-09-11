"""Pure catalog-logic tests: no network access."""

from __future__ import annotations

import pytest

from erdoterkep_client import LayerCapabilityError
from erdoterkep_client.catalog import LAYER_CATALOG, layer_info, list_catalog_layers, require_capability, resolve_layer


def test_resolve_layer_by_key() -> None:
    assert resolve_layer("erdoreszletek") == "KUL_RESZLET_VW"


def test_resolve_layer_by_hungarian_alias() -> None:
    assert resolve_layer("erdőrészletek") == "KUL_RESZLET_VW"
    assert resolve_layer("Erdőrészletek") == "KUL_RESZLET_VW"  # case-insensitive


def test_resolve_layer_by_raw_geoserver_name_passthrough() -> None:
    assert resolve_layer("SOME_UNKNOWN_LAYER") == "SOME_UNKNOWN_LAYER"


def test_layer_info_resolves_prefixed_raw_name() -> None:
    info = layer_info("nebih:KUL_TAG")
    assert info is not None
    assert info.key == "erdotagok"


def test_layer_info_unknown_returns_none() -> None:
    assert layer_info("does-not-exist") is None


def test_list_catalog_layers_filters_by_group() -> None:
    erdokar_layers = list_catalog_layers("erdokar")
    assert {info.key for info in erdokar_layers} == {"erdokar_2021", "erdokar_2023", "erdokar_2024", "erdokar_2025"}


def test_every_catalog_entry_key_matches_its_dict_key() -> None:
    # _entry() derives LayerInfo.key from the dict key; this guards against
    # the two ever drifting apart again.
    for key, info in LAYER_CATALOG.items():
        assert info.key == key


@pytest.mark.parametrize(
    ("key", "capability"),
    [
        ("tuzgyujtas_terkep", "vector"),
        ("reszlet_friss", "raster"),
        ("erdo_raszter_2020", "vector"),
    ],
)
def test_require_capability_raises_for_known_exceptions(key: str, capability: str) -> None:
    with pytest.raises(LayerCapabilityError):
        require_capability(key, capability)


@pytest.mark.parametrize(
    ("key", "capability"),
    [
        ("tuzgyujtas_terkep", "raster"),
        ("reszlet_friss", "vector"),
        ("erdo_raszter_2020", "raster"),
        ("erdoreszletek", "vector"),
        ("erdoreszletek", "raster"),
    ],
)
def test_require_capability_allows_supported_combinations(key: str, capability: str) -> None:
    require_capability(key, capability)  # must not raise


def test_require_capability_ignores_unknown_raw_layers() -> None:
    require_capability("SOME_UNKNOWN_RAW_LAYER", "vector")  # must not raise
