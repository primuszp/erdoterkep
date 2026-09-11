"""
Python client for the public NÉBIH Erdőtérkép GeoServer services.

The client can download forest polygons and their descriptive attributes with
WFS, query map-click attributes with WMS GetFeatureInfo, and download rendered
map images with WMS GetMap.

Default service base:
https://erdoterkep.nebih.gov.hu/geoserver/nebih

Example:
    from erdoterkep_client import NebihGeoServerClient

    client = NebihGeoServerClient()
    bbox_3857 = (2029188.1023554, 6036937.6599464, 2089038.2954945, 6063681.0652138)

    geojson = client.get_features(
        "NYILVANOS_ERDOTERVI_ADATOK",
        bbox=bbox_3857,
        srs="EPSG:3857",
        max_features=1000,
    )
    client.save_geojson(geojson, "nyilvanos_erdotervi_adatok.geojson")

Package layout, for anyone extending this library:
    catalog.py       Layer catalog, Hungarian aliases, capability checks (no I/O).
    projection.py    EOV <-> Web Mercator coordinate conversion (no I/O).
    geojson_utils.py Small GeoJSON helpers shared by export/plotting (no I/O).
    export.py        Saving results to GeoJSON/GML/CSV/XLSX/Shapefile/GeoPackage.
    tiles.py          OSM tile math and mosaic fetching.
    plotting.py      Matplotlib rendering, lazily imported.
    models.py        MapRequest / LayerInfo / ErdoterkepResult data classes.
    client.py        NebihGeoServerClient, the HTTP-facing entry point.
    cli.py           The ``erdoterkep`` console script / ``python -m erdoterkep_client``.
"""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .catalog import LAYER_ALIASES, LAYER_CATALOG, SUPPORTED_LAYERS
from .cli import main
from .client import ImageFormat, NebihGeoServerClient, OutputFormat, VectorFileFormat
from .exceptions import ErdoterkepError, LayerCapabilityError, ResponseFormatError, UnknownLayerError
from .models import ErdoterkepResult, LayerInfo, MapRequest
from .projection import ERDOTERKEP_EOV_PROJ4

try:
    __version__ = _version("erdoterkep-client")
except PackageNotFoundError:  # running from a source checkout, not installed
    __version__ = "0.0.0+dev"

__all__ = [
    "ERDOTERKEP_EOV_PROJ4",
    "LAYER_ALIASES",
    "LAYER_CATALOG",
    "SUPPORTED_LAYERS",
    "ErdoterkepError",
    "ErdoterkepResult",
    "ImageFormat",
    "LayerCapabilityError",
    "LayerInfo",
    "MapRequest",
    "NebihGeoServerClient",
    "OutputFormat",
    "ResponseFormatError",
    "UnknownLayerError",
    "VectorFileFormat",
    "__version__",
    "main",
]
