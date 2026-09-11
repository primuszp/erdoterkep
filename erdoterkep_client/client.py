"""HTTP client for the public NÉBIH Erdőtérkép GeoServer WMS/WFS services."""

from __future__ import annotations

from functools import partialmethod
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode
from xml.etree import ElementTree

import requests

from . import catalog, export, projection, tiles
from .exceptions import ResponseFormatError, UnknownLayerError
from .geojson_utils import geojson_bbox, iter_geojson_rings, iter_properties
from .models import ErdoterkepResult, LayerInfo, MapRequest

OutputFormat = Literal["application/json", "json", "GML2", "GML3"]
VectorFileFormat = Literal["geojson", "gml2", "gml3", "gpkg", "shp"]
ImageFormat = Literal["image/png", "image/png8", "image/jpeg", "image/svg+xml"]

# Re-exported for backward compatibility; see erdoterkep_client.catalog for the source of truth.
LAYER_CATALOG = catalog.LAYER_CATALOG
LAYER_ALIASES = catalog.LAYER_ALIASES
SUPPORTED_LAYERS = catalog.SUPPORTED_LAYERS


class NebihGeoServerClient:
    """Small helper around the public NÉBIH GeoServer WMS/WFS endpoints."""

    def __init__(
        self,
        base_url: str = "https://erdoterkep.nebih.gov.hu/geoserver/nebih",
        timeout: int = 60,
        user_agent: str = "erdoterkep-client/0.3",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": user_agent})

    # -- Layer catalog (thin delegators to the stateless erdoterkep_client.catalog module) --

    def resolve_layer(self, layer: str) -> str:
        """Resolve a catalog key, Hungarian alias, or raw GeoServer layer name."""
        return catalog.resolve_layer(layer)

    def layer_info(self, layer: str) -> LayerInfo | None:
        """Return catalog metadata for a known key, alias, or raw layer."""
        return catalog.layer_info(layer)

    def list_catalog_layers(self, group: str | None = None) -> list[LayerInfo]:
        """Return the built-in friendly layer catalog."""
        return catalog.list_catalog_layers(group)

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
    def bbox_string(bbox: tuple[float, float, float, float], srs: str | None = None) -> str:
        raw = ",".join(str(v) for v in bbox)
        return f"{raw},{srs}" if srs else raw

    def build_url(self, endpoint: Literal["wms", "wfs"], params: dict[str, Any]) -> str:
        base = self.wms_url if endpoint == "wms" else self.wfs_url
        return f"{base}?{urlencode(params)}"

    def request(self, endpoint: Literal["wms", "wfs"], params: dict[str, Any]) -> requests.Response:
        url = self.wms_url if endpoint == "wms" else self.wfs_url
        response = self.session.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response

    def wfs_capabilities(self) -> str:
        params = {"service": "WFS", "version": "1.1.0", "request": "GetCapabilities"}
        return self.request("wfs", params).text

    def wms_capabilities(self) -> str:
        params = {"service": "WMS", "version": "1.1.1", "request": "GetCapabilities"}
        return self.request("wms", params).text

    def list_wfs_layers(self) -> list[str]:
        """Return WFS layer names advertised by GetCapabilities."""
        xml = self.wfs_capabilities()
        root = ElementTree.fromstring(xml)
        namespaces = {
            "wfs": "http://www.opengis.net/wfs",
            "ows": "http://www.opengis.net/ows",
        }
        names: list[str] = []
        for node in root.findall(".//wfs:FeatureType/wfs:Name", namespaces):
            if node.text:
                names.append(node.text)
        if not names:
            for node in root.findall(".//ows:FeatureType/ows:Name", namespaces):
                if node.text:
                    names.append(node.text)
        return names

    def describe_feature_type(self, layer: str) -> str:
        params = {
            "service": "WFS",
            "version": "1.1.0",
            "request": "DescribeFeatureType",
            "typeName": self.typename(layer),
        }
        return self.request("wfs", params).text

    # -- WFS vector access --

    def get_features(
        self,
        layer: str,
        *,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        output_format: OutputFormat = "application/json",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> dict[str, Any] | str:
        """
        Download vector features and attributes via WFS GetFeature.

        For GeoJSON output this returns a Python dict. For GML/XML output this
        returns raw text.
        """
        catalog.require_capability(layer, "vector")
        params: dict[str, Any] = {
            "service": "WFS",
            "version": "1.1.0",
            "request": "GetFeature",
            "typeName": self.typename(self.resolve_layer(layer)),
            "srsName": srs,
            "outputFormat": output_format,
        }
        if bbox is not None:
            params["bbox"] = self.bbox_string(bbox, srs)
        if max_features is not None:
            params["maxFeatures"] = int(max_features)
        if cql_filter:
            params["CQL_FILTER"] = cql_filter

        response = self.request("wfs", params)
        if output_format in {"application/json", "json"}:
            return response.json()
        return response.text

    def get_vector(
        self,
        layer: str,
        *,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        """Simple WFS vector request returning GeoJSON."""
        data = self.get_features(
            layer,
            bbox=bbox,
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
        bbox: tuple[float, float, float, float],
        *,
        width: int = 1600,
        height: int = 900,
        srs: str = "EPSG:3857",
        style: str = "",
        image_format: ImageFormat = "image/png8",
        transparent: bool = True,
    ) -> bytes:
        """Simple WMS raster request returning image bytes."""
        info = self.layer_info(layer)
        return self.get_map(
            MapRequest(
                layer=self.resolve_layer(layer),
                bbox=bbox,
                width=width,
                height=height,
                srs=srs,
                style=style or (info.style if info else ""),
            ),
            image_format=image_format,
            transparent=transparent,
        )

    # -- Catalog shortcuts --
    #
    # These bind get_vector/get_raster to a fixed catalog key with
    # functools.partialmethod instead of hand-written wrapper bodies, so
    # adding one is a single line and there is nothing to keep in sync.
    # The bound keyword defaults (e.g. max_features=1000) can still be
    # overridden by the caller like any other keyword argument.
    # Note: functools.partial rebuilds a plain "partial(...)" docstring on
    # every attribute access, so assigning __doc__ here would silently do
    # nothing useful (verified) — see LAYER_CATALOG / README for what each
    # catalog key actually contains.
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
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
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
        bbox: tuple[float, float, float, float],
        *,
        width: int = 1600,
        height: int = 900,
        srs: str = "EPSG:3857",
        image_format: ImageFormat = "image/png8",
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
        bbox: tuple[float, float, float, float],
        *,
        srs: str = "EPSG:3857",
        raster_layer: str | None = None,
        vector: bool = True,
        raster: bool = True,
        max_features: int | None = 1000,
        cql_filter: str | None = None,
        width: int = 1600,
        height: int = 900,
        style: str = "",
        image_format: ImageFormat = "image/png8",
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
        upper_left: tuple[float, float],
        lower_right: tuple[float, float],
        *,
        raster_layer: str | None = None,
        vector: bool = True,
        raster: bool = True,
        max_features: int | None = 1000,
        cql_filter: str | None = None,
        width: int = 1600,
        height: int = 900,
        style: str = "",
        image_format: ImageFormat = "image/png8",
        transparent: bool = True,
        padding_ratio: float = 0.0,
    ) -> ErdoterkepResult:
        """High-level query using EOV upper-left/lower-right coordinates."""
        bbox = self.eov_bbox_to_web_mercator(upper_left, lower_right, padding_ratio=padding_ratio)
        return self.query(
            layer,
            bbox,
            srs="EPSG:3857",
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
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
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
        normalized = file_format.lower()
        output_path = Path(path)

        if normalized == "geojson":
            data = self.get_features(layer, bbox=bbox, srs=srs, output_format="application/json", max_features=max_features, cql_filter=cql_filter)
            if not isinstance(data, dict):
                raise ResponseFormatError("Expected GeoJSON response, got text response")
            export.save_geojson(data, output_path)
            return len(data.get("features", []))

        if normalized in {"gml2", "gml3"}:
            output_format: OutputFormat = "GML2" if normalized == "gml2" else "GML3"
            data = self.get_features(layer, bbox=bbox, srs=srs, output_format=output_format, max_features=max_features, cql_filter=cql_filter)
            if not isinstance(data, str):
                raise ResponseFormatError("Expected GML text response, got JSON response")
            export.save_text(data, output_path)
            return None

        if normalized in {"gpkg", "shp"}:
            # Check the optional dependency before spending a network round trip.
            if normalized == "shp":
                try:
                    import shapefile  # noqa: F401
                except ImportError as exc:
                    raise RuntimeError(
                        "Shapefile export requires pyshp: python -m pip install erdoterkep-client[shp]"
                    ) from exc
            else:
                try:
                    import geopandas  # noqa: F401
                except ImportError as exc:
                    raise RuntimeError(
                        "GeoPackage export requires geopandas/pyogrio: python -m pip install erdoterkep-client[gpkg]"
                    ) from exc

            data = self.get_features(layer, bbox=bbox, srs=srs, output_format="application/json", max_features=max_features, cql_filter=cql_filter)
            if not isinstance(data, dict):
                raise ResponseFormatError("Expected GeoJSON response, got text response")
            if normalized == "gpkg":
                return export.save_geopackage(data, output_path, srs=srs)
            return export.save_shapefile(data, output_path, layer=layer, srs=srs, bbox=bbox, cql_filter=cql_filter)

        raise ValueError(f"Unsupported vector file format: {file_format}")

    # -- WMS GetFeatureInfo / GetMap --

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
        catalog.require_capability(map_request.layer, "raster")
        params = {
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": self.resolve_layer(map_request.layer),
            "QUERY_LAYERS": self.resolve_layer(map_request.layer),
            "STYLES": map_request.style,
            "SRS": map_request.srs,
            "BBOX": self.bbox_string(map_request.bbox),
            "WIDTH": map_request.width,
            "HEIGHT": map_request.height,
            "X": int(x),
            "Y": int(y),
            "INFO_FORMAT": info_format,
            "FEATURE_COUNT": int(feature_count),
        }
        response = self.request("wms", params)
        if "json" in info_format.lower():
            return response.json()
        return response.text

    def identify(
        self,
        layer: str,
        point: tuple[float, float],
        bbox: tuple[float, float, float, float],
        *,
        width: int = 1200,
        height: int = 800,
        srs: str = "EPSG:3857",
        style: str = "",
        info_format: str = "application/json",
        feature_count: int = 10,
    ) -> dict[str, Any] | str:
        """Run WMS GetFeatureInfo at a map coordinate inside a known bbox."""
        minx, miny, maxx, maxy = bbox
        x_coord, y_coord = point
        if maxx == minx or maxy == miny:
            raise ValueError("bbox width and height must be non-zero")
        pixel_x = round((x_coord - minx) / (maxx - minx) * width)
        pixel_y = round((maxy - y_coord) / (maxy - miny) * height)
        return self.get_feature_info(
            MapRequest(layer=layer, bbox=bbox, width=width, height=height, srs=srs, style=style),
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
        upper_left: tuple[float, float],
        lower_right: tuple[float, float],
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
            srs="EPSG:3857",
            style=style,
            info_format=info_format,
            feature_count=feature_count,
        )

    def get_map(
        self,
        map_request: MapRequest,
        *,
        image_format: ImageFormat = "image/png8",
        transparent: bool = True,
        format_options: str | None = None,
    ) -> bytes:
        """Download a rendered WMS map image. SVG can also be requested."""
        catalog.require_capability(map_request.layer, "raster")
        params: dict[str, Any] = {
            "LAYERS": self.resolve_layer(map_request.layer),
            "STYLES": map_request.style,
            "SRS": map_request.srs,
            "FORMAT": image_format,
            "TRANSPARENT": str(transparent).upper(),
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetMap",
            "BBOX": self.bbox_string(map_request.bbox),
            "WIDTH": map_request.width,
            "HEIGHT": map_request.height,
        }
        if format_options:
            params["FORMAT_OPTIONS"] = format_options
        return self.request("wms", params).content

    # -- Plotting (fetches data, then hands off to erdoterkep_client.plotting) --

    def plot_on_osm_basemap(
        self,
        layers: list[str],
        *,
        bbox: tuple[float, float, float, float] | None = None,
        upper_left_eov: tuple[float, float] | None = None,
        lower_right_eov: tuple[float, float] | None = None,
        path: str | Path | None = None,
        zoom: int = 18,
        max_features: int | None = 1000,
        show: bool = False,
    ) -> Any:
        """Plot WFS vector layers on OpenStreetMap tiles."""
        from . import plotting

        if bbox is None:
            if upper_left_eov is None or lower_right_eov is None:
                raise ValueError("Provide either bbox or upper_left_eov/lower_right_eov")
            bbox = self.eov_bbox_to_web_mercator(upper_left_eov, lower_right_eov)

        pad_x = (bbox[2] - bbox[0]) * 0.10
        pad_y = (bbox[3] - bbox[1]) * 0.10
        extent = (bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y)
        basemap, basemap_extent = tiles.fetch_osm_mosaic(self.session, self.timeout, extent, zoom=zoom)

        layer_data: list[tuple[str, dict[str, Any]]] = []
        for layer in layers:
            geojson = self.get_vector(layer, bbox=bbox, srs="EPSG:3857", max_features=max_features)
            info = self.layer_info(layer)
            layer_data.append((info.title if info else layer, geojson))

        eov_quad = None
        if upper_left_eov is not None and lower_right_eov is not None:
            left, top = upper_left_eov
            right, bottom = lower_right_eov
            eov_quad = [
                self.eov_to_web_mercator(left, top),
                self.eov_to_web_mercator(right, top),
                self.eov_to_web_mercator(right, bottom),
                self.eov_to_web_mercator(left, bottom),
            ]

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

    def plot_result(self, result: ErdoterkepResult, **kwargs: Any) -> Any:
        from . import plotting

        return plotting.plot_result(result, **kwargs)

    def plot_geojson(self, geojson: dict[str, Any], **kwargs: Any) -> Any:
        from . import plotting

        return plotting.plot_geojson(geojson, **kwargs)

    def plot_raster(self, raster: bytes, bbox: tuple[float, float, float, float], **kwargs: Any) -> Any:
        from . import plotting

        return plotting.plot_raster(raster, bbox, **kwargs)
