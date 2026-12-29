"""HTTP client for the public NÉBIH Erdőtérkép GeoServer WMS/WFS services."""

from __future__ import annotations

from contextlib import AbstractContextManager
from functools import partialmethod
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode
from xml.etree import ElementTree

import requests

from . import catalog, export, plotting, projection, tiles
from .exceptions import ResponseFormatError, UnknownLayerError
from .geojson_utils import geojson_bbox, iter_geojson_rings, iter_properties, validate_features
from .models import (
    DEFAULT_HEIGHT,
    DEFAULT_IMAGE_FORMAT,
    DEFAULT_WIDTH,
    WEB_MERCATOR,
    BBox,
    ErdoterkepResult,
    ImageFormat,
    LayerInfo,  # noqa: F401 - compatibility import
    MapRequest,
    OutputFormat,
    Point,
    VectorFileFormat,
    validate_bbox,
)

Endpoint = Literal["wms", "wfs"]


def _parse_xml(text: str) -> ElementTree.Element:
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ResponseFormatError("Invalid GeoServer XML") from exc


def _json_object(response: requests.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        raise ResponseFormatError("Expected a JSON response") from exc
    if not isinstance(data, dict):
        raise ResponseFormatError("Expected a JSON object")
    return data


def _check_download(response: requests.Response) -> None:
    prefix = response.content[:128].lstrip().lower()
    if (
        not prefix
        or prefix.startswith((b"<html", b"<!doctype html"))
        or response.headers.get("Content-Type", "").lower().startswith("text/html")
    ):
        raise ResponseFormatError("Expected map or feature data, received an empty or HTML response")


def _check_service_error(response: requests.Response) -> None:
    # GeoServer can send an OGC exception document with HTTP status 200.
    prefix = response.content[:1024]
    if b"ExceptionReport" not in prefix and b"ServiceException" not in prefix:
        return
    try:
        root = ElementTree.fromstring(response.content)
    except ElementTree.ParseError:
        return
    if root.tag.split("}")[-1] in {"ExceptionReport", "ServiceExceptionReport", "ServiceException"}:
        raise ResponseFormatError("GeoServer error: " + " ".join(root.itertext()).strip()[:500])


# Re-exported for backward compatibility; see erdoterkep_client.catalog for the source of truth.
LAYER_CATALOG = catalog.LAYER_CATALOG
LAYER_ALIASES = catalog.LAYER_ALIASES
SUPPORTED_LAYERS = catalog.SUPPORTED_LAYERS


class NebihGeoServerClient(AbstractContextManager["NebihGeoServerClient"]):
    """Small helper around the public NÉBIH GeoServer WMS/WFS endpoints."""

    def __init__(
        self,
        base_url: str = "https://erdoterkep.nebih.gov.hu/geoserver/nebih",
        timeout: int = 60,
        user_agent: str = "erdoterkep-client/0.3",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._feature_types: dict[str, tuple[str, str, dict[str, str]]] = {}
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})

    def close(self) -> None:
        """Release the HTTP connection pool."""
        self.session.close()

    def __exit__(self, exc_type: object, exc_value: object, traceback: object) -> None:
        self.close()

    resolve_layer = staticmethod(catalog.resolve_layer)
    layer_info = staticmethod(catalog.layer_info)
    list_catalog_layers = staticmethod(catalog.list_catalog_layers)

    # -- Low-level WMS/WFS plumbing --

    @property
    def wms_url(self) -> str:
        return f"{self.base_url}/wms"

    @property
    def wfs_url(self) -> str:
        return f"{self.base_url}/wfs"

    @staticmethod
    def typename(layer: str) -> str:
        """Accept either 'KUL_TAG' or 'nebih:KUL_TAG'."""
        return layer if ":" in layer else f"nebih:{layer}"

    @staticmethod
    def bbox_string(bbox: BBox, srs: str | None = None) -> str:
        raw = ",".join(str(v) for v in bbox)
        return f"{raw},{srs}" if srs else raw

    def _endpoint_url(self, endpoint: Endpoint) -> str:
        if endpoint == "wms":
            return self.wms_url
        if endpoint == "wfs":
            return self.wfs_url
        raise ValueError(f"Unknown endpoint: {endpoint}")

    def build_url(self, endpoint: Endpoint, params: dict[str, Any]) -> str:
        return f"{self._endpoint_url(endpoint)}?{urlencode(params)}"

    def request(self, endpoint: Endpoint, params: dict[str, Any]) -> requests.Response:
        response = self.session.get(self._endpoint_url(endpoint), params=params, timeout=self.timeout)
        response.raise_for_status()
        _check_service_error(response)
        return response

    def _wfs_params(self, operation: str, layer: str | None = None) -> dict[str, Any]:
        params = {"service": "WFS", "version": "1.1.0", "request": operation}
        if layer is not None:
            params["typeName"] = self.typename(self.resolve_layer(layer))
        return params

    def wfs_capabilities(self) -> str:
        return self.request("wfs", self._wfs_params("GetCapabilities")).text

    def wms_capabilities(self) -> str:
        params = {"service": "WMS", "version": "1.1.1", "request": "GetCapabilities"}
        return self.request("wms", params).text

    def list_wfs_layers(self) -> list[str]:
        """Return WFS layer names advertised by GetCapabilities."""
        root = _parse_xml(self.wfs_capabilities())
        return [node.text for node in root.findall(".//{*}FeatureType/{*}Name") if node.text]

    def describe_feature_type(self, layer: str) -> str:
        return self.request("wfs", self._wfs_params("DescribeFeatureType", layer)).text

    def _feature_type(self, typename: str) -> tuple[str, str, dict[str, str]]:
        """Resolve geometry and attribute columns once per WFS feature type."""
        if typename not in self._feature_types:
            schema = _parse_xml(self.describe_feature_type(typename))
            geometry = family = ""
            fields = {}
            for field in schema.findall(".//{*}element"):
                field_type = field.get("type", "")
                name = field.get("name")
                if not name or field.get("substitutionGroup"):
                    continue
                if field_type.startswith("gml:") and field_type.endswith("PropertyType"):
                    if not geometry:
                        geometry = name
                        family = field_type.removeprefix("gml:").removesuffix("PropertyType")
                else:
                    fields[name] = field_type.split(":")[-1]
            if not geometry:
                raise ResponseFormatError(f"No geometry field advertised for {typename}")
            self._feature_types[typename] = geometry, family, fields
        return self._feature_types[typename]

    def feature_schema(self, layer: str) -> dict[str, str]:
        """Return non-geometry field names and XML schema types in source order."""
        catalog.require_capability(layer, "vector")
        _, _, fields = self._feature_type(self.typename(self.resolve_layer(layer)))
        return fields.copy()

    def feature_geometry(self, layer: str) -> str:
        """Return the GML geometry family advertised for a WFS layer."""
        catalog.require_capability(layer, "vector")
        _, family, _ = self._feature_type(self.typename(self.resolve_layer(layer)))
        return family

    # -- WFS vector access --

    def _feature_params(
        self, layer: str, bbox: BBox | None, srs: str, cql_filter: str | None, bbox_srs: str | None = None
    ) -> dict[str, Any]:
        catalog.require_capability(layer, "vector")
        params = self._wfs_params("GetFeature", layer)
        params["srsName"] = srs
        if bbox is not None:
            validate_bbox(bbox)
            bbox_srs = bbox_srs or srs
            if cql_filter:
                # GeoServer rejects separate BBOX and CQL_FILTER parameters.
                geometry, _, _ = self._feature_type(params["typeName"])
                field = geometry.replace('"', '""')
                crs = bbox_srs.replace("'", "''")
                cql_filter = f"""BBOX("{field}",{self.bbox_string(bbox)},'{crs}') AND ({cql_filter})"""
            else:
                params["bbox"] = self.bbox_string(bbox, bbox_srs)
        if cql_filter:
            params["CQL_FILTER"] = cql_filter
        return params

    def count_features(
        self,
        layer: str,
        *,
        bbox: BBox,
        srs: str = WEB_MERCATOR,
        bbox_srs: str | None = None,
        cql_filter: str | None = None,
    ) -> int:
        """Get the server's WFS hit count without downloading any geometries."""
        params = self._feature_params(layer, bbox, srs, cql_filter, bbox_srs)
        params["resultType"] = "hits"
        root = _parse_xml(self.request("wfs", params).text)
        count = root.get("numberOfFeatures", root.get("numberMatched", ""))
        if root.tag.split("}")[-1] != "FeatureCollection" or not count.isdecimal():
            raise ResponseFormatError(f"A(z) {layer} réteg találatainak száma nem állapítható meg.")
        return int(count)

    def get_features(
        self,
        layer: str,
        *,
        bbox: BBox | None = None,
        srs: str = WEB_MERCATOR,
        bbox_srs: str | None = None,
        output_format: OutputFormat = "application/json",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> dict[str, Any] | str:
        """
        Download vector features and attributes via WFS GetFeature.

        bbox_srs overrides the input bounds CRS independently of the output srs.
        For GeoJSON output this returns a Python dict. For GML/XML output this
        returns raw text.
        """
        params = self._feature_params(layer, bbox, srs, cql_filter, bbox_srs)
        params["outputFormat"] = output_format
        if max_features is not None:
            params["maxFeatures"] = int(max_features)

        response = self.request("wfs", params)
        if output_format in {"application/json", "json"}:
            data = _json_object(response)
            validate_features(data)
            return data
        _check_download(response)
        return response.text

    def get_vector(
        self,
        layer: str,
        *,
        bbox: BBox | None = None,
        srs: str = WEB_MERCATOR,
        bbox_srs: str | None = None,
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        """Simple WFS vector request returning GeoJSON."""
        data = self.get_features(
            layer,
            bbox=bbox,
            bbox_srs=bbox_srs,
            srs=srs,
            output_format="application/json",
            max_features=max_features,
            cql_filter=cql_filter,
        )
        if not isinstance(data, dict):
            raise ResponseFormatError("Expected GeoJSON response, got text response")
        return data

    # -- WMS raster access --

    def get_raster(
        self,
        layer: str,
        bbox: BBox,
        *,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        srs: str = WEB_MERCATOR,
        style: str = "",
        image_format: ImageFormat = DEFAULT_IMAGE_FORMAT,
        transparent: bool = True,
    ) -> bytes:
        """Simple WMS raster request returning image bytes."""
        return self.get_map(
            MapRequest(
                layer=layer,
                bbox=bbox,
                width=width,
                height=height,
                srs=srs,
                style=style,
            ),
            image_format=image_format,
            transparent=transparent,
        )

    # -- Catalog shortcuts --
    #
    # Callers can override the bound keyword defaults.
    get_erdoreszletek = partialmethod(get_vector, "erdoreszletek", max_features=1000)
    get_erdotagok = partialmethod(get_vector, "erdotagok", max_features=1000)
    get_szabad_rendelkezesu_erdok = partialmethod(get_vector, "szabad_erdok", max_features=1000)
    get_tuztilalom = partialmethod(get_vector, "napi_tuztilalom")
    get_reszlet_friss = partialmethod(get_vector, "reszlet_friss")
    get_tuzgyujtasi_terkep = partialmethod(get_raster, "tuzgyujtas_terkep")

    def get_erdokar(
        self,
        year: int,
        *,
        bbox: BBox | None = None,
        srs: str = WEB_MERCATOR,
        max_features: int | None = 1000,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        """Download forest damage parcels (erdőkár) for a supported year."""
        key = f"erdokar_{year}"
        if key not in catalog.LAYER_CATALOG:
            available = sorted(k.removeprefix("erdokar_") for k in catalog.LAYER_CATALOG if k.startswith("erdokar_"))
            raise UnknownLayerError(f"No erdokar data for {year}. Available years: {', '.join(available)}")
        return self.get_vector(key, bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)

    def get_thematic_map(
        self,
        theme: str,
        bbox: BBox,
        *,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        srs: str = WEB_MERCATOR,
        image_format: ImageFormat = DEFAULT_IMAGE_FORMAT,
        transparent: bool = True,
    ) -> bytes:
        """Download a themed WMS map, e.g. tulajdonforma, uzemmod, natura2000."""
        info = self.layer_info(theme)
        if info is None or not info.style:
            raise UnknownLayerError(f"Unknown thematic layer or missing style: {theme}")
        return self.get_raster(
            info.layer,
            bbox,
            width=width,
            height=height,
            srs=srs,
            style=info.style,
            image_format=image_format,
            transparent=transparent,
        )

    # -- Combined vector + raster queries --

    def query(
        self,
        layer: str,
        bbox: BBox,
        *,
        srs: str = WEB_MERCATOR,
        raster_layer: str | None = None,
        vector: bool = True,
        raster: bool = True,
        max_features: int | None = 1000,
        cql_filter: str | None = None,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        style: str = "",
        image_format: ImageFormat = DEFAULT_IMAGE_FORMAT,
        transparent: bool = True,
    ) -> ErdoterkepResult:
        """
        Request vector and/or raster data for the same area with one call.

        This is the easiest API for scripts: WFS GeoJSON is returned in
        result.vector, WMS image bytes in result.raster, and result.plot(...)
        can write a quick visual check. Use raster_layer when the WMS display
        layer should differ from the WFS vector layer.
        """
        vector_data = None
        raster_data = None

        if vector:
            vector_data = self.get_vector(layer, bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)
        if raster:
            raster_data = self.get_raster(
                raster_layer or layer,
                bbox,
                width=width,
                height=height,
                srs=srs,
                style=style,
                image_format=image_format,
                transparent=transparent,
            )

        return ErdoterkepResult(
            layer=layer,
            bbox=bbox,
            srs=srs,
            vector=vector_data,
            raster=raster_data,
            raster_layer=(raster_layer or layer) if raster_data is not None else None,
            width=width,
            height=height,
        )

    def query_eov(
        self,
        layer: str,
        upper_left: Point,
        lower_right: Point,
        *,
        raster_layer: str | None = None,
        vector: bool = True,
        raster: bool = True,
        max_features: int | None = 1000,
        cql_filter: str | None = None,
        width: int = DEFAULT_WIDTH,
        height: int = DEFAULT_HEIGHT,
        style: str = "",
        image_format: ImageFormat = DEFAULT_IMAGE_FORMAT,
        transparent: bool = True,
        padding_ratio: float = 0.0,
    ) -> ErdoterkepResult:
        """High-level query using EOV upper-left/lower-right coordinates."""
        bbox = self.eov_bbox_to_web_mercator(upper_left, lower_right, padding_ratio=padding_ratio)
        return self.query(
            layer,
            bbox,
            srs=WEB_MERCATOR,
            raster_layer=raster_layer,
            vector=vector,
            raster=raster,
            max_features=max_features,
            cql_filter=cql_filter,
            width=width,
            height=height,
            style=style,
            image_format=image_format,
            transparent=transparent,
        )

    # -- Export to files --

    def download_vector_data(
        self,
        layer: str,
        path: str | Path,
        *,
        bbox: BBox | None = None,
        srs: str = WEB_MERCATOR,
        file_format: VectorFileFormat = "geojson",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> int | None:
        """
        Download vector geometries and attributes to a GIS file.

        Supported without optional dependencies: GeoJSON, GML2, GML3.
        GeoPackage requires geopandas and pyogrio: pip install erdoterkep-client[gpkg]
        Shapefile requires pyshp: pip install erdoterkep-client[shp]

        Returns the feature count when it is known.
        """
        data = self._download_vector(
            layer, path, file_format, bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter
        )
        return len(data["features"]) if data is not None else None

    def _download_vector(
        self,
        layer: str,
        path: str | Path,
        file_format: VectorFileFormat,
        *,
        bbox: BBox | None,
        srs: str,
        max_features: int | None,
        cql_filter: str | None,
    ) -> dict[str, Any] | None:
        """Keep the original features available for other outputs in the same CLI invocation."""
        fmt = file_format.lower()
        output_format = export.vector_output_format(fmt)
        if output_format in {"GML2", "GML3"}:
            text = self.get_features(
                layer, bbox=bbox, srs=srs, output_format=output_format, max_features=max_features, cql_filter=cql_filter
            )
            if not isinstance(text, str):
                raise ResponseFormatError("Expected GML text response")
            export.save_text(text, path)
            return None
        data = self.get_vector(layer, bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)
        if fmt == "gpkg":
            export.save_geopackage(data, path, srs=srs)
        elif fmt == "shp":
            export.save_shapefile(data, path, layer=layer, srs=srs, bbox=bbox, cql_filter=cql_filter)
        else:
            export.save_geojson(data, path)
        return data

    # -- WMS GetFeatureInfo / GetMap --

    def _map_params(self, request: MapRequest, operation: str) -> dict[str, Any]:
        catalog.require_capability(request.layer, "raster")
        info = self.layer_info(request.layer)
        return {
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": operation,
            "LAYERS": self.resolve_layer(request.layer),
            "STYLES": request.style or (info.style if info else ""),
            "SRS": request.srs,
            "BBOX": self.bbox_string(request.bbox),
            "WIDTH": request.width,
            "HEIGHT": request.height,
        }

    def get_feature_info(
        self,
        map_request: MapRequest,
        x: int,
        y: int,
        *,
        info_format: str = "application/json",
        feature_count: int = 10,
    ) -> dict[str, Any] | str:
        """Query attributes under a pixel coordinate in a WMS map image."""
        params = self._map_params(map_request, "GetFeatureInfo")
        if not (0 <= x < map_request.width and 0 <= y < map_request.height):
            raise ValueError("Pixel outside the map")
        params.update(
            QUERY_LAYERS=params["LAYERS"], X=int(x), Y=int(y), INFO_FORMAT=info_format, FEATURE_COUNT=int(feature_count)
        )
        response = self.request("wms", params)
        return _json_object(response) if "json" in info_format.lower() else response.text

    def identify(
        self,
        layer: str,
        point: Point,
        bbox: BBox,
        *,
        width: int = 1200,
        height: int = 800,
        srs: str = WEB_MERCATOR,
        style: str = "",
        info_format: str = "application/json",
        feature_count: int = 10,
    ) -> dict[str, Any] | str:
        """Run WMS GetFeatureInfo at a map coordinate inside a known bbox."""
        request = MapRequest(layer=layer, bbox=bbox, width=width, height=height, srs=srs, style=style)
        minx, miny, maxx, maxy = bbox
        x_coord, y_coord = point
        if not (minx <= x_coord <= maxx and miny <= y_coord <= maxy):
            raise ValueError("Point outside the map")
        pixel_x = min(width - 1, int((x_coord - minx) / (maxx - minx) * width))
        pixel_y = min(height - 1, int((maxy - y_coord) / (maxy - miny) * height))
        return self.get_feature_info(
            request,
            pixel_x,
            pixel_y,
            info_format=info_format,
            feature_count=feature_count,
        )

    def identify_eov(
        self,
        layer: str,
        eov_y: float,
        eov_x: float,
        upper_left: Point,
        lower_right: Point,
        *,
        width: int = 1200,
        height: int = 800,
        style: str = "",
        info_format: str = "application/json",
        feature_count: int = 10,
    ) -> dict[str, Any] | str:
        """Run WMS GetFeatureInfo with EOV map coordinates."""
        point = self.eov_to_web_mercator(eov_y, eov_x)
        bbox = self.eov_bbox_to_web_mercator(upper_left, lower_right)
        return self.identify(
            layer,
            point,
            bbox,
            width=width,
            height=height,
            srs=WEB_MERCATOR,
            style=style,
            info_format=info_format,
            feature_count=feature_count,
        )

    def get_map(
        self,
        map_request: MapRequest,
        *,
        image_format: ImageFormat = DEFAULT_IMAGE_FORMAT,
        transparent: bool = True,
        format_options: str | None = None,
    ) -> bytes:
        """Download a rendered WMS map image. SVG can also be requested."""
        params = self._map_params(map_request, "GetMap")
        params.update(FORMAT=image_format, TRANSPARENT=str(transparent).upper())
        if format_options:
            params["FORMAT_OPTIONS"] = format_options
        response = self.request("wms", params)
        _check_download(response)
        return response.content

    # -- Plotting (fetches data, then hands off to erdoterkep_client.plotting) --

    def plot_on_osm_basemap(
        self,
        layers: list[str] | dict[str, dict[str, Any]],
        *,
        bbox: BBox | None = None,
        upper_left_eov: Point | None = None,
        lower_right_eov: Point | None = None,
        path: str | Path | None = None,
        zoom: int = 18,
        max_features: int | None = 1000,
        show: bool = False,
    ) -> Any:
        """Plot layer names or a mapping of names to downloaded EPSG:3857 GeoJSON."""
        eov_quad = None
        if upper_left_eov is not None and lower_right_eov is not None:
            eov_quad = projection.eov_corners(upper_left_eov, lower_right_eov)
        if bbox is None:
            if not eov_quad:
                raise ValueError("Provide either bbox or upper_left_eov/lower_right_eov")
            bbox = projection.point_bounds(eov_quad)

        validate_bbox(bbox)
        extent = projection.pad_bbox(bbox, 0.1)
        basemap, basemap_extent = tiles.fetch_osm_mosaic(self.session, self.timeout, extent, zoom=zoom)
        layer_data = []
        for layer in layers:
            geojson = (
                layers[layer]
                if isinstance(layers, dict)
                else self.get_vector(layer, bbox=bbox, max_features=max_features)
            )
            info = self.layer_info(layer)
            layer_data.append((info.title if info else layer, geojson))

        return plotting.render_osm_basemap(
            basemap, basemap_extent, extent, layer_data, eov_quad=eov_quad, path=path, show=show
        )

    # -- Backward-compatible delegators to extracted, dependency-free helpers --
    # New code should prefer calling erdoterkep_client.projection / .export / .geojson_utils directly.

    eov_to_web_mercator = staticmethod(projection.eov_to_web_mercator)
    eov_bbox_to_web_mercator = staticmethod(projection.eov_bbox_to_web_mercator)
    iter_geojson_rings = staticmethod(iter_geojson_rings)
    iter_properties = staticmethod(iter_properties)
    geojson_bbox = staticmethod(geojson_bbox)
    save_geojson = staticmethod(export.save_geojson)
    save_text = staticmethod(export.save_text)
    save_bytes = staticmethod(export.save_bytes)
    feature_records = staticmethod(export.feature_records)
    save_csv = staticmethod(export.save_csv)
    save_excel = staticmethod(export.save_excel)
    save_table = staticmethod(export.save_table)

    plot_result = staticmethod(plotting.plot_result)
    plot_geojson = staticmethod(plotting.plot_geojson)
    plot_raster = staticmethod(plotting.plot_raster)
