"""Python client for the public NÉBIH Erdőtérkép GeoServer WMS and WFS services."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .catalog import LAYER_ALIASES, LAYER_CATALOG, SUPPORTED_LAYERS
from .cli import main
from .client import NebihGeoServerClient
from .exceptions import (
    ErdoterkepError,
    LayerCapabilityError,
    MissingDependencyError,
    ResponseFormatError,
    UnknownLayerError,
)
from .models import BBox, ErdoterkepResult, ImageFormat, LayerInfo, MapRequest, OutputFormat, Point, VectorFileFormat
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
    "BBox",
    "ErdoterkepError",
    "ErdoterkepResult",
    "ImageFormat",
    "LayerCapabilityError",
    "LayerInfo",
    "MapRequest",
    "MissingDependencyError",
    "NebihGeoServerClient",
    "OutputFormat",
    "Point",
    "ResponseFormatError",
    "UnknownLayerError",
    "VectorFileFormat",
    "__version__",
    "main",
]
