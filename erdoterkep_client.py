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
        layer="NYILVANOS_ERDOTERVI_ADATOK",
        bbox=bbox_3857,
        srs="EPSG:3857",
        max_features=1000,
    )
    client.save_geojson(geojson, "nyilvanos_erdotervi_adatok.geojson")
"""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from io import BytesIO
import json
from math import floor, pi
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Literal
from urllib.parse import urlencode
from xml.etree import ElementTree

import requests


OutputFormat = Literal["application/json", "json", "GML2", "GML3"]
VectorFileFormat = Literal["geojson", "gml2", "gml3", "gpkg", "shp"]
ImageFormat = Literal["image/png", "image/png8", "image/jpeg", "image/svg+xml"]


ERDOTERKEP_EOV_PROJ4 = (
    "+proj=somerc +lat_0=47.14439372222222 +lon_0=19.04857177777778 "
    "+k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67 "
    "+towgs84=52.17,-71.82,-14.9,0,0,0,0 +units=m +no_defs"
)


@dataclass(frozen=True)
class MapRequest:
    layer: str
    bbox: tuple[float, float, float, float]
    width: int = 1600
    height: int = 900
    srs: str = "EPSG:3857"
    style: str = ""


@dataclass(frozen=True)
class LayerInfo:
    key: str
    layer: str
    title: str
    group: str
    style: str = ""
    vector: bool = True
    raster: bool = True


@dataclass
class ErdoterkepResult:
    """Combined high-level result for one Erdoterkep server query."""

    client: "NebihGeoServerClient"
    layer: str
    bbox: tuple[float, float, float, float]
    srs: str = "EPSG:3857"
    vector: dict[str, Any] | None = None
    raster: bytes | None = None
    raster_layer: str | None = None
    width: int = 1600
    height: int = 900

    @property
    def feature_count(self) -> int:
        if not self.vector:
            return 0
        features = self.vector.get("features", [])
        return len(features) if isinstance(features, list) else 0

    def save_vector(self, path: str | Path) -> None:
        if self.vector is None:
            raise RuntimeError("This result does not contain vector data")
        self.client.save_geojson(self.vector, path)

    def save_raster(self, path: str | Path) -> None:
        if self.raster is None:
            raise RuntimeError("This result does not contain raster data")
        self.client.save_bytes(self.raster, path)

    def save_table(self, path: str | Path) -> None:
        if self.vector is None:
            raise RuntimeError("This result does not contain vector data")
        self.client.save_table(self.vector, path)

    def plot(
        self,
        path: str | Path | None = None,
        property_name: str | None = None,
        show: bool = False,
    ) -> Any:
        return self.client.plot_result(
            self,
            path=path,
            property_name=property_name,
            show=show,
        )


SUPPORTED_LAYERS: dict[str, str] = {
    "NYILVANOS_ERDOTERVI_ADATOK": "Nyilvános erdőtervi adatok",
    "MV_KORZETEK": "Erdészeti körzetek",
    "SZRE_VW": "Származékos részlet réteg",
    "KUL_RESZLET_VW": "Különleges részlet réteg",
    "KUL_TAG": "Tag réteg",
    "KUL_IGG": "Igazgatási réteg",
    "MV_HELYSEGEK": "Helységek",
    "NYILVANOS_KORZETEK": "Nyilvános körzetek",
}


LAYER_CATALOG: dict[str, LayerInfo] = {
    "erdoreszletek": LayerInfo("erdoreszletek", "KUL_RESZLET_VW", "Erdoreszletek", "erdoreszlet"),
    "erdotagok": LayerInfo("erdotagok", "KUL_TAG", "Erdotagok", "erdoreszlet"),
    "szabad_erdok": LayerInfo("szabad_erdok", "SZRE_VW", "Szabad rendelkezesu erdok", "erdoreszlet"),
    "igazgatasi": LayerInfo("igazgatasi", "KUL_IGG", "Igazgatasi retegek", "igazgatas"),
    "korzetek": LayerInfo("korzetek", "MV_KORZETEK", "Erdeszeti korzetek", "igazgatas"),
    "helysegek": LayerInfo("helysegek", "MV_HELYSEGEK", "Erdeszeti helysegek", "igazgatas"),
    "nyilvanos_korzetek": LayerInfo("nyilvanos_korzetek", "NYILVANOS_KORZETEK", "Nyilvanos korzetek", "nyilvanos_tervezes", style="et_korzet"),
    "nyilvanos_erdoterv": LayerInfo("nyilvanos_erdoterv", "NYILVANOS_ERDOTERVI_ADATOK", "Nyilvanos erdotervi adatok", "nyilvanos_tervezes"),
    "tervezett_reszletjel": LayerInfo("tervezett_reszletjel", "NYILVANOS_ERDOTERVI_ADATOK", "Tervezett reszletjel", "nyilvanos_tervezes", style="ET_reszlet_felirat"),
    "tulajdonforma": LayerInfo("tulajdonforma", "KUL_RESZLET_VW", "Tulajdonforma", "tematika", style="tulforma"),
    "elsodleges_rendeltetes": LayerInfo("elsodleges_rendeltetes", "KUL_RESZLET_VW", "Elsodleges rendeltetes", "tematika", style="rendeltetes1"),
    "uzemmod": LayerInfo("uzemmod", "KUL_RESZLET_VW", "Uzemmod", "tematika", style="ET_uzemmod"),
    "vedettseg": LayerInfo("vedettseg", "KUL_RESZLET_VW", "Vedettseg", "tematika", style="vedettseg"),
    "natura2000": LayerInfo("natura2000", "KUL_RESZLET_VW", "Natura 2000", "tematika", style="natura"),
    "tuzveszely": LayerInfo("tuzveszely", "KUL_RESZLET_VW", "Tuzveszely", "tematika", style="tuzveszely"),
    "talajtipus": LayerInfo("talajtipus", "KUL_RESZLET_VW", "Talajtipus focsoport", "tematika", style="genfotal2"),
    "klima": LayerInfo("klima", "KUL_RESZLET_VW", "Klima", "tematika", style="klima"),
}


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
}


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

    def resolve_layer(self, layer: str) -> str:
        """Resolve a catalog key, Hungarian alias, or raw GeoServer layer name."""
        raw = layer.strip()
        key = LAYER_ALIASES.get(raw.lower(), raw)
        info = LAYER_CATALOG.get(key)
        return info.layer if info else raw

    def layer_info(self, layer: str) -> LayerInfo | None:
        """Return catalog metadata for a known key, alias, or raw layer."""
        raw = layer.strip()
        key = LAYER_ALIASES.get(raw.lower(), raw)
        if key in LAYER_CATALOG:
            return LAYER_CATALOG[key]
        normalized = raw.split(":")[-1]
        for info in LAYER_CATALOG.values():
            if info.layer == normalized:
                return info
        return None

    def list_catalog_layers(self, group: str | None = None) -> list[LayerInfo]:
        """Return the built-in friendly layer catalog."""
        items = list(LAYER_CATALOG.values())
        if group is not None:
            items = [item for item in items if item.group == group]
        return items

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

    @staticmethod
    def eov_to_web_mercator(
        eov_y: float,
        eov_x: float,
    ) -> tuple[float, float]:
        """
        Convert one EOV coordinate pair to EPSG:3857.

        The public Erdoterkep web client uses the Hungarian EOV definition with
        +towgs84=52.17,-71.82,-14.9. The arguments follow the common map UI
        order: EOV Y/easting first, EOV X/northing second.
        """
        try:
            from pyproj import CRS, Transformer
        except ImportError as exc:
            raise RuntimeError("EOV conversion requires pyproj: python -m pip install pyproj") from exc

        transformer = Transformer.from_crs(
            CRS.from_proj4(ERDOTERKEP_EOV_PROJ4),
            CRS.from_epsg(3857),
            always_xy=True,
        )
        return transformer.transform(eov_y, eov_x)

    @classmethod
    def eov_bbox_to_web_mercator(
        cls,
        upper_left: tuple[float, float],
        lower_right: tuple[float, float],
        padding_ratio: float = 0.0,
    ) -> tuple[float, float, float, float]:
        """
        Convert upper-left/lower-right EOV map coordinates to EPSG:3857 bbox.

        Input coordinate order is EOV Y, EOV X, matching the numeric order most
        Hungarian map UIs show for EOV coordinates.
        """
        left, top = upper_left
        right, bottom = lower_right
        corners = [
            cls.eov_to_web_mercator(left, top),
            cls.eov_to_web_mercator(right, top),
            cls.eov_to_web_mercator(right, bottom),
            cls.eov_to_web_mercator(left, bottom),
        ]
        xs = [point[0] for point in corners]
        ys = [point[1] for point in corners]
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        if padding_ratio:
            pad_x = (maxx - minx) * padding_ratio
            pad_y = (maxy - miny) * padding_ratio
            minx -= pad_x
            maxx += pad_x
            miny -= pad_y
            maxy += pad_y
        return minx, miny, maxx, maxy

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

    def get_features(
        self,
        layer: str,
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
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        """Simple WFS vector request returning GeoJSON."""
        data = self.get_features(
            layer=layer,
            bbox=bbox,
            srs=srs,
            output_format="application/json",
            max_features=max_features,
            cql_filter=cql_filter,
        )
        if not isinstance(data, dict):
            raise RuntimeError("Expected GeoJSON response, got text response")
        return data

    def get_raster(
        self,
        layer: str,
        bbox: tuple[float, float, float, float],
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

    def query(
        self,
        layer: str,
        bbox: tuple[float, float, float, float],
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
            vector_data = self.get_vector(
                layer=layer,
                bbox=bbox,
                srs=srs,
                max_features=max_features,
                cql_filter=cql_filter,
            )
        if raster:
            raster_data = self.get_raster(
                layer=raster_layer or layer,
                bbox=bbox,
                width=width,
                height=height,
                srs=srs,
                style=style,
                image_format=image_format,
                transparent=transparent,
            )

        return ErdoterkepResult(
            client=self,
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
            layer=layer,
            bbox=bbox,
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

    def get_erdoreszletek(
        self,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        max_features: int | None = 1000,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        return self.get_vector("erdoreszletek", bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)

    def get_erdotagok(
        self,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        max_features: int | None = 1000,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        return self.get_vector("erdotagok", bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)

    def get_szabad_rendelkezesu_erdok(
        self,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        max_features: int | None = 1000,
        cql_filter: str | None = None,
    ) -> dict[str, Any]:
        return self.get_vector("szabad_erdok", bbox=bbox, srs=srs, max_features=max_features, cql_filter=cql_filter)

    def get_thematic_map(
        self,
        theme: str,
        bbox: tuple[float, float, float, float],
        width: int = 1600,
        height: int = 900,
        srs: str = "EPSG:3857",
        image_format: ImageFormat = "image/png8",
        transparent: bool = True,
    ) -> bytes:
        """Download a themed WMS map, e.g. tulajdonforma, uzemmod, natura2000."""
        info = self.layer_info(theme)
        if info is None or not info.style:
            raise ValueError(f"Unknown thematic layer or missing style: {theme}")
        return self.get_raster(
            info.layer,
            bbox=bbox,
            width=width,
            height=height,
            srs=srs,
            style=info.style,
            image_format=image_format,
            transparent=transparent,
        )

    def download_vector_data(
        self,
        layer: str,
        path: str | Path,
        bbox: tuple[float, float, float, float] | None = None,
        srs: str = "EPSG:3857",
        file_format: VectorFileFormat = "geojson",
        max_features: int | None = None,
        cql_filter: str | None = None,
    ) -> int | None:
        """
        Download vector geometries and attributes to a GIS file.

        Supported without optional dependencies: GeoJSON, GML2, GML3.
        GeoPackage requires geopandas and pyogrio.
        Shapefile requires pyshp:
            python -m pip install -r requirements-shp.txt

        Returns the feature count when it is known.
        """
        normalized = file_format.lower()
        output_path = Path(path)

        if normalized == "geojson":
            data = self.get_features(
                layer=layer,
                bbox=bbox,
                srs=srs,
                output_format="application/json",
                max_features=max_features,
                cql_filter=cql_filter,
            )
            if not isinstance(data, dict):
                raise RuntimeError("Expected GeoJSON response, got text response")
            self.save_geojson(data, output_path)
            return len(data.get("features", []))

        if normalized in {"gml2", "gml3"}:
            output_format: OutputFormat = "GML2" if normalized == "gml2" else "GML3"
            data = self.get_features(
                layer=layer,
                bbox=bbox,
                srs=srs,
                output_format=output_format,
                max_features=max_features,
                cql_filter=cql_filter,
            )
            if not isinstance(data, str):
                raise RuntimeError("Expected GML text response, got JSON response")
            self.save_text(data, output_path)
            return None

        if normalized == "shp":
            try:
                import shapefile  # noqa: F401
            except ImportError as exc:
                raise RuntimeError(
                    "Shapefile export requires pyshp: python -m pip install -r requirements-shp.txt"
                ) from exc

        if normalized in {"gpkg", "shp"}:
            data = self.get_features(
                layer=layer,
                bbox=bbox,
                srs=srs,
                output_format="application/json",
                max_features=max_features,
                cql_filter=cql_filter,
            )
            if not isinstance(data, dict):
                raise RuntimeError("Expected GeoJSON response, got text response")

        if normalized == "gpkg":
            try:
                import geopandas as gpd
            except ImportError as exc:
                raise RuntimeError(
                    "GeoPackage export requires optional dependencies: "
                    "python -m pip install geopandas pyogrio"
                ) from exc

            gdf = gpd.GeoDataFrame.from_features(data.get("features", []), crs=srs)
            gdf.to_file(output_path, driver="GPKG", layer=Path(output_path).stem)
            return len(gdf)

        if normalized == "shp":
            return self._save_shapefile(
                data=data,
                path=output_path,
                layer=layer,
                srs=srs,
                bbox=bbox,
                cql_filter=cql_filter,
            )

        raise ValueError(f"Unsupported vector file format: {file_format}")

    @staticmethod
    def _resolve_shapefile_path(path: Path, layer: str) -> Path:
        if path.suffix.lower() == ".shp":
            return path
        safe_layer = re.sub(r"[^0-9A-Za-z_]+", "_", layer.split(":")[-1]).strip("_")
        return path / f"{safe_layer or 'erdoterkep'}.shp"

    @staticmethod
    def _prepare_shapefile_columns(gdf: Any) -> tuple[Any, dict[str, str]]:
        """
        Make DBF field names Shapefile-compatible and preserve a mapping file.

        The ESRI Shapefile DBF sidecar has a 10-character field name limit.
        """
        field_map: dict[str, str] = {}
        used: set[str] = {"geometry"}
        renamed: dict[str, str] = {}

        for column in gdf.columns:
            if column == "geometry":
                continue

            base = re.sub(r"[^0-9A-Za-z_]+", "_", str(column)).strip("_").upper()
            if not base:
                base = "FIELD"
            if base[0].isdigit():
                base = f"F_{base}"

            candidate = base[:10]
            index = 1
            while candidate in used:
                suffix = str(index)
                candidate = f"{base[: 10 - len(suffix)]}{suffix}"
                index += 1

            used.add(candidate)
            renamed[column] = candidate
            field_map[candidate] = str(column)

        return gdf.rename(columns=renamed), field_map

    @classmethod
    def _save_shapefile(
        cls,
        data: dict[str, Any],
        path: Path,
        layer: str,
        srs: str,
        bbox: tuple[float, float, float, float] | None,
        cql_filter: str | None,
    ) -> int:
        try:
            import shapefile
        except ImportError as exc:
            raise RuntimeError(
                "Shapefile export requires pyshp: python -m pip install -r requirements-shp.txt"
            ) from exc

        features = data.get("features", [])
        if not isinstance(features, list):
            raise RuntimeError("GeoJSON response does not contain a valid feature list")

        shp_path = cls._resolve_shapefile_path(path, layer)
        shp_path.parent.mkdir(parents=True, exist_ok=True)
        field_map = cls._shapefile_field_map(features)

        with shapefile.Writer(str(shp_path), shapeType=shapefile.POLYGON, encoding="utf-8") as writer:
            for short_name, original_name in field_map.items():
                values = [
                    feature.get("properties", {}).get(original_name)
                    for feature in features
                    if isinstance(feature, dict)
                ]
                field_type, size, decimal = cls._dbf_field_spec(values)
                writer.field(short_name, field_type, size=size, decimal=decimal)

            for feature in features:
                geometry = feature.get("geometry") if isinstance(feature, dict) else None
                if not geometry:
                    continue
                cls._write_geojson_polygon(writer, geometry)
                props = feature.get("properties", {})
                writer.record(
                    *[
                        cls._dbf_value(props.get(original_name))
                        for original_name in field_map.values()
                    ]
                )

        cls._write_prj(shp_path, srs)
        shp_path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")
        cls._write_shapefile_metadata(
            shp_path=shp_path,
            layer=layer,
            srs=srs,
            bbox=bbox,
            cql_filter=cql_filter,
            field_map=field_map,
            feature_count=len(features),
        )
        return len(features)

    @classmethod
    def _shapefile_field_map(cls, features: list[dict[str, Any]]) -> dict[str, str]:
        original_names: list[str] = []
        seen: set[str] = set()
        for feature in features:
            props = feature.get("properties", {})
            if not isinstance(props, dict):
                continue
            for name in props:
                if name not in seen:
                    seen.add(name)
                    original_names.append(name)

        field_map: dict[str, str] = {}
        used: set[str] = set()
        for original_name in original_names:
            short_name = cls._short_dbf_name(original_name, used)
            field_map[short_name] = original_name
        return field_map

    @staticmethod
    def _short_dbf_name(name: str, used: set[str]) -> str:
        base = re.sub(r"[^0-9A-Za-z_]+", "_", str(name)).strip("_").upper()
        if not base:
            base = "FIELD"
        if base[0].isdigit():
            base = f"F_{base}"

        candidate = base[:10]
        index = 1
        while candidate in used:
            suffix = str(index)
            candidate = f"{base[: 10 - len(suffix)]}{suffix}"
            index += 1
        used.add(candidate)
        return candidate

    @staticmethod
    def _dbf_field_spec(values: list[Any]) -> tuple[str, int, int]:
        non_null = [value for value in values if value is not None]
        if non_null and all(isinstance(value, bool) for value in non_null):
            return "L", 1, 0
        if non_null and all(isinstance(value, int) and not isinstance(value, bool) for value in non_null):
            return "N", 18, 0
        if non_null and all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in non_null):
            return "F", 24, 8
        return "C", 254, 0

    @staticmethod
    def _dbf_value(value: Any) -> Any:
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _write_geojson_polygon(writer: Any, geometry: dict[str, Any]) -> None:
        geom_type = geometry.get("type")
        coordinates = geometry.get("coordinates")
        if geom_type == "Polygon":
            writer.poly(coordinates)
            return
        if geom_type == "MultiPolygon":
            parts = [ring for polygon in coordinates for ring in polygon]
            writer.poly(parts)
            return
        raise ValueError(f"Shapefile export supports Polygon/MultiPolygon, got: {geom_type}")

    @staticmethod
    def _write_prj(shp_path: Path, srs: str) -> None:
        epsg = srs.upper().replace("EPSG:", "")
        known_prj = {
            "3857": (
                'PROJCS["WGS 84 / Pseudo-Mercator",GEOGCS["WGS 84",'
                'DATUM["WGS_1984",SPHEROID["WGS 84",6378137,298.257223563]],'
                'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]],'
                'PROJECTION["Mercator_1SP"],PARAMETER["central_meridian",0],'
                'PARAMETER["scale_factor",1],PARAMETER["false_easting",0],'
                'PARAMETER["false_northing",0],UNIT["metre",1],'
                'AXIS["X",EAST],AXIS["Y",NORTH],EXTENSION["PROJ4",'
                '"+proj=merc +a=6378137 +b=6378137 +lat_ts=0 +lon_0=0 '
                '+x_0=0 +y_0=0 +k=1 +units=m +nadgrids=@null +wktext +no_defs"]]'
            ),
            "4326": (
                'GEOGCS["WGS 84",DATUM["WGS_1984",'
                'SPHEROID["WGS 84",6378137,298.257223563]],'
                'PRIMEM["Greenwich",0],UNIT["degree",0.0174532925199433]]'
            ),
        }
        prj = known_prj.get(epsg, f'LOCAL_CS["{srs}"]')
        shp_path.with_suffix(".prj").write_text(prj, encoding="ascii")

    @staticmethod
    def _write_shapefile_metadata(
        shp_path: Path,
        layer: str,
        srs: str,
        bbox: tuple[float, float, float, float] | None,
        cql_filter: str | None,
        field_map: dict[str, str],
        feature_count: int,
    ) -> None:
        metadata = {
            "layer": layer,
            "srs": srs,
            "bbox": bbox,
            "cql_filter": cql_filter,
            "feature_count": feature_count,
            "shapefile_parts": {
                "geometry": shp_path.name,
                "attributes": f"{shp_path.stem}.dbf",
                "index": f"{shp_path.stem}.shx",
                "projection": f"{shp_path.stem}.prj",
                "encoding": f"{shp_path.stem}.cpg",
            },
            "dbf_field_map": field_map,
        }
        metadata_path = shp_path.with_name(f"{shp_path.stem}_metadata.json")
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_feature_info(
        self,
        map_request: MapRequest,
        x: int,
        y: int,
        info_format: str = "application/json",
        feature_count: int = 10,
    ) -> dict[str, Any] | str:
        """Query attributes under a pixel coordinate in a WMS map image."""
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
            MapRequest(
                layer=layer,
                bbox=bbox,
                width=width,
                height=height,
                srs=srs,
                style=style,
            ),
            x=pixel_x,
            y=pixel_y,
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
            layer=layer,
            point=point,
            bbox=bbox,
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
        image_format: ImageFormat = "image/png8",
        transparent: bool = True,
        format_options: str | None = None,
    ) -> bytes:
        """Download a rendered WMS map image. SVG can also be requested."""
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

    def plot_result(
        self,
        result: ErdoterkepResult,
        path: str | Path | None = None,
        property_name: str | None = None,
        show: bool = False,
    ) -> Any:
        """
        Plot a query result as raster, vector geometry, and optional attribute chart.

        Matplotlib is imported lazily so server downloads keep only the requests
        dependency. Install it with: python -m pip install matplotlib
        """
        try:
            import matplotlib.pyplot as plt
        except ImportError as exc:
            raise RuntimeError("Plotting requires matplotlib: python -m pip install matplotlib") from exc

        panels = []
        if result.raster is not None:
            panels.append("raster")
        if result.vector is not None:
            panels.append("vector")
        if result.vector is not None and property_name:
            panels.append("property")
        if not panels:
            raise RuntimeError("This result does not contain raster or vector data to plot")

        fig, axes = plt.subplots(1, len(panels), figsize=(6 * len(panels), 6), squeeze=False)
        flat_axes = list(axes[0])
        for axis, panel in zip(flat_axes, panels):
            if panel == "raster":
                self._plot_raster_axis(axis, result.raster, result.bbox, result.raster_layer or result.layer)
            elif panel == "vector":
                self._plot_vector_axis(axis, result.vector, result.bbox, result.layer)
            elif panel == "property":
                self._plot_property_axis(axis, result.vector, property_name)

        fig.tight_layout()
        if path is not None:
            output_path = Path(path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(output_path, dpi=160)
        if show:
            plt.show()
        return fig

    def plot_geojson(
        self,
        geojson: dict[str, Any],
        bbox: tuple[float, float, float, float] | None = None,
        path: str | Path | None = None,
        property_name: str | None = None,
        show: bool = False,
    ) -> Any:
        """Plot WFS GeoJSON geometry and an optional categorical attribute chart."""
        result = ErdoterkepResult(
            client=self,
            layer="GeoJSON",
            bbox=bbox or self.geojson_bbox(geojson),
            vector=geojson,
        )
        return self.plot_result(result, path=path, property_name=property_name, show=show)

    def plot_raster(
        self,
        raster: bytes,
        bbox: tuple[float, float, float, float],
        path: str | Path | None = None,
        show: bool = False,
    ) -> Any:
        """Plot WMS raster bytes with map coordinates on the axes."""
        result = ErdoterkepResult(client=self, layer="Raster", bbox=bbox, raster=raster)
        return self.plot_result(result, path=path, show=show)

    def plot_on_osm_basemap(
        self,
        layers: list[str],
        bbox: tuple[float, float, float, float] | None = None,
        upper_left_eov: tuple[float, float] | None = None,
        lower_right_eov: tuple[float, float] | None = None,
        path: str | Path | None = None,
        zoom: int = 18,
        max_features: int | None = 1000,
        show: bool = False,
    ) -> Any:
        """Plot WFS vector layers on OpenStreetMap tiles."""
        if bbox is None:
            if upper_left_eov is None or lower_right_eov is None:
                raise ValueError("Provide either bbox or upper_left_eov/lower_right_eov")
            bbox = self.eov_bbox_to_web_mercator(upper_left_eov, lower_right_eov)

        try:
            import matplotlib.pyplot as plt
            import matplotlib.patches as patches
        except ImportError as exc:
            raise RuntimeError("Basemap plotting requires matplotlib: python -m pip install matplotlib") from exc

        pad_x = (bbox[2] - bbox[0]) * 0.10
        pad_y = (bbox[3] - bbox[1]) * 0.10
        extent = (bbox[0] - pad_x, bbox[1] - pad_y, bbox[2] + pad_x, bbox[3] + pad_y)
        basemap, basemap_extent = self._fetch_osm_mosaic(extent, zoom=zoom)

        palette = [
            ("#d95f02", "#fdae61", 0.28),
            ("#1b4f9c", "none", 1.00),
            ("#7b3294", "#c2a5cf", 0.35),
            ("#1b9e77", "#a6dba0", 0.30),
        ]
        fig, axis = plt.subplots(figsize=(10, 10))
        axis.imshow(basemap, extent=basemap_extent, origin="upper")

        legend_items: list[Any] = []
        for index, layer in enumerate(layers):
            edge, face, alpha = palette[index % len(palette)]
            geojson = self.get_vector(layer, bbox=bbox, srs="EPSG:3857", max_features=max_features)
            ring_count = 0
            for ring in self.iter_geojson_rings(geojson):
                if len(ring) < 3:
                    continue
                axis.add_patch(
                    patches.Polygon(
                        ring,
                        closed=True,
                        facecolor=face,
                        edgecolor=edge,
                        alpha=alpha,
                        linewidth=1.4 if face != "none" else 2.0,
                    )
                )
                ring_count += 1
            info = self.layer_info(layer)
            title = info.title if info else layer
            legend_items.append(
                patches.Patch(
                    facecolor=face if face != "none" else "none",
                    edgecolor=edge,
                    alpha=0.85,
                    label=f"{title}: {len(geojson.get('features', []))} features",
                )
            )

        if upper_left_eov is not None and lower_right_eov is not None:
            left, top = upper_left_eov
            right, bottom = lower_right_eov
            eov_quad = [
                self.eov_to_web_mercator(left, top),
                self.eov_to_web_mercator(right, top),
                self.eov_to_web_mercator(right, bottom),
                self.eov_to_web_mercator(left, bottom),
            ]
            axis.add_patch(
                patches.Polygon(eov_quad, closed=True, fill=False, edgecolor="black", linestyle="--", linewidth=2.0)
            )
            legend_items.insert(0, patches.Patch(facecolor="none", edgecolor="black", linestyle="--", label="Input EOV rectangle"))

        axis.set_xlim(extent[0], extent[2])
        axis.set_ylim(extent[1], extent[3])
        axis.set_aspect("equal", adjustable="box")
        axis.set_xlabel("Web Mercator x (EPSG:3857)")
        axis.set_ylabel("Web Mercator y (EPSG:3857)")
        axis.legend(handles=legend_items, loc="lower right", framealpha=0.94)
        axis.text(
            0.01,
            0.01,
            "Basemap: OpenStreetMap contributors",
            transform=axis.transAxes,
            fontsize=8,
            bbox={"facecolor": "white", "alpha": 0.80, "edgecolor": "none"},
        )
        fig.tight_layout()
        if path is not None:
            output_path = Path(path)
            output_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(output_path, dpi=180)
        if show:
            plt.show()
        return fig

    @staticmethod
    def _osm_resolution(zoom: int) -> float:
        return 2 * pi * 6378137 / (256 * 2**zoom)

    @classmethod
    def _mercator_to_osm_tile(cls, x: float, y: float, zoom: int) -> tuple[int, int]:
        origin_shift = 20037508.342789244
        resolution = cls._osm_resolution(zoom)
        tile_x = int(floor((x + origin_shift) / (256 * resolution)))
        tile_y = int(floor((origin_shift - y) / (256 * resolution)))
        return tile_x, tile_y

    @classmethod
    def _osm_tile_bounds(cls, tile_x: int, tile_y: int, zoom: int) -> tuple[float, float, float, float]:
        origin_shift = 20037508.342789244
        resolution = cls._osm_resolution(zoom)
        minx = tile_x * 256 * resolution - origin_shift
        maxx = (tile_x + 1) * 256 * resolution - origin_shift
        maxy = origin_shift - tile_y * 256 * resolution
        miny = origin_shift - (tile_y + 1) * 256 * resolution
        return minx, miny, maxx, maxy

    def _fetch_osm_mosaic(
        self,
        extent: tuple[float, float, float, float],
        zoom: int = 18,
    ) -> tuple[Any, tuple[float, float, float, float]]:
        try:
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError("OSM basemap plotting requires Pillow: python -m pip install pillow") from exc

        minx, miny, maxx, maxy = extent
        tx_min, ty_max = self._mercator_to_osm_tile(minx, miny, zoom)
        tx_max, ty_min = self._mercator_to_osm_tile(maxx, maxy, zoom)
        xs = range(min(tx_min, tx_max), max(tx_min, tx_max) + 1)
        ys = range(min(ty_min, ty_max), max(ty_min, ty_max) + 1)
        mosaic = Image.new("RGB", (len(xs) * 256, len(ys) * 256), "white")

        for ix, tile_x in enumerate(xs):
            for iy, tile_y in enumerate(ys):
                url = f"https://tile.openstreetmap.org/{zoom}/{tile_x}/{tile_y}.png"
                response = self.session.get(url, timeout=self.timeout)
                response.raise_for_status()
                tile = Image.open(BytesIO(response.content)).convert("RGB")
                mosaic.paste(tile, (ix * 256, iy * 256))

        mosaic_extent = (
            self._osm_tile_bounds(min(xs), max(ys), zoom)[0],
            self._osm_tile_bounds(min(xs), max(ys), zoom)[1],
            self._osm_tile_bounds(max(xs), min(ys), zoom)[2],
            self._osm_tile_bounds(max(xs), min(ys), zoom)[3],
        )
        return mosaic, mosaic_extent

    @staticmethod
    def _plot_raster_axis(axis: Any, raster: bytes, bbox: tuple[float, float, float, float], title: str) -> None:
        import matplotlib.image as mpimg

        image = mpimg.imread(BytesIO(raster))
        minx, miny, maxx, maxy = bbox
        axis.imshow(image, extent=[minx, maxx, miny, maxy], origin="upper")
        axis.set_title(f"{title} raster")
        axis.set_xlabel("x")
        axis.set_ylabel("y")

    @classmethod
    def _plot_vector_axis(
        cls,
        axis: Any,
        geojson: dict[str, Any],
        bbox: tuple[float, float, float, float],
        title: str,
    ) -> None:
        import matplotlib.patches as patches

        ring_count = 0
        for ring in cls.iter_geojson_rings(geojson):
            if len(ring) < 3:
                continue
            polygon = patches.Polygon(
                ring,
                closed=True,
                facecolor="#67a95b",
                edgecolor="#1f5d2a",
                linewidth=0.7,
                alpha=0.45,
            )
            axis.add_patch(polygon)
            ring_count += 1

        minx, miny, maxx, maxy = bbox
        axis.set_xlim(minx, maxx)
        axis.set_ylim(miny, maxy)
        axis.set_aspect("equal", adjustable="box")
        axis.set_title(f"{title} vector ({ring_count} polygon rings)")
        axis.set_xlabel("x")
        axis.set_ylabel("y")

    @staticmethod
    def _plot_property_axis(axis: Any, geojson: dict[str, Any], property_name: str) -> None:
        values = []
        for props in NebihGeoServerClient.iter_properties(geojson):
            value = props.get(property_name)
            if value is None or value == "":
                continue
            values.append(str(value))
        counts = Counter(values).most_common(15)
        if not counts:
            axis.text(0.5, 0.5, f"No values for {property_name}", ha="center", va="center")
            axis.set_axis_off()
            return

        labels = [item[0] for item in counts]
        totals = [item[1] for item in counts]
        axis.barh(labels, totals, color="#4b8f8c")
        axis.invert_yaxis()
        axis.set_title(property_name)
        axis.set_xlabel("feature count")

    @staticmethod
    def iter_geojson_rings(geojson: dict[str, Any]) -> Iterable[list[tuple[float, float]]]:
        """Yield exterior rings from GeoJSON Polygon and MultiPolygon features."""
        for feature in geojson.get("features", []):
            geometry = feature.get("geometry") if isinstance(feature, dict) else None
            if not isinstance(geometry, dict):
                continue
            geom_type = geometry.get("type")
            coordinates = geometry.get("coordinates")
            if geom_type == "Polygon" and coordinates:
                yield [(float(x), float(y)) for x, y, *_ in coordinates[0]]
            elif geom_type == "MultiPolygon" and coordinates:
                for polygon in coordinates:
                    if polygon:
                        yield [(float(x), float(y)) for x, y, *_ in polygon[0]]

    @classmethod
    def geojson_bbox(cls, geojson: dict[str, Any]) -> tuple[float, float, float, float]:
        xs: list[float] = []
        ys: list[float] = []
        for ring in cls.iter_geojson_rings(geojson):
            for x, y in ring:
                xs.append(x)
                ys.append(y)
        if not xs or not ys:
            raise RuntimeError("Cannot determine bbox from an empty GeoJSON geometry set")
        return min(xs), min(ys), max(xs), max(ys)

    @staticmethod
    def save_geojson(data: dict[str, Any], path: str | Path) -> None:
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def save_text(data: str, path: str | Path) -> None:
        Path(path).write_text(data, encoding="utf-8")

    @staticmethod
    def save_bytes(data: bytes, path: str | Path) -> None:
        Path(path).write_bytes(data)

    @staticmethod
    def feature_records(geojson: dict[str, Any], include_geometry: bool = False) -> list[dict[str, Any]]:
        """Return GeoJSON feature properties as plain table records."""
        records: list[dict[str, Any]] = []
        for index, feature in enumerate(geojson.get("features", []), start=1):
            if not isinstance(feature, dict):
                continue
            props = feature.get("properties") or {}
            if not isinstance(props, dict):
                props = {}
            record = {"feature_index": index, **props}
            if include_geometry:
                geometry = feature.get("geometry")
                record["geometry"] = json.dumps(geometry, ensure_ascii=False) if geometry else None
            records.append(record)
        return records

    @classmethod
    def save_csv(
        cls,
        geojson: dict[str, Any],
        path: str | Path,
        include_geometry: bool = False,
    ) -> None:
        records = cls.feature_records(geojson, include_geometry=include_geometry)
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = sorted({key for record in records for key in record})
        with output_path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)

    @classmethod
    def save_excel(
        cls,
        geojson: dict[str, Any],
        path: str | Path,
        include_geometry: bool = False,
    ) -> None:
        try:
            from openpyxl import Workbook
        except ImportError as exc:
            raise RuntimeError("Excel export requires openpyxl: python -m pip install openpyxl") from exc

        records = cls.feature_records(geojson, include_geometry=include_geometry)
        output_path = Path(path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "features"
        fieldnames = sorted({key for record in records for key in record})
        sheet.append(fieldnames)
        for record in records:
            sheet.append([record.get(field) for field in fieldnames])
        workbook.save(output_path)

    @classmethod
    def save_table(
        cls,
        geojson: dict[str, Any],
        path: str | Path,
        include_geometry: bool = False,
    ) -> None:
        suffix = Path(path).suffix.lower()
        if suffix in {".xlsx", ".xlsm"}:
            cls.save_excel(geojson, path, include_geometry=include_geometry)
            return
        cls.save_csv(geojson, path, include_geometry=include_geometry)

    @staticmethod
    def iter_properties(geojson: dict[str, Any]) -> Iterable[dict[str, Any]]:
        """Iterate only attribute dictionaries from a GeoJSON FeatureCollection."""
        for feature in geojson.get("features", []):
            props = feature.get("properties")
            if isinstance(props, dict):
                yield props


def _parse_bbox(value: str) -> tuple[float, float, float, float]:
    parts = [float(part.strip()) for part in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("bbox must contain four comma-separated numbers")
    return parts[0], parts[1], parts[2], parts[3]


def _parse_eov_bbox(value: str) -> tuple[tuple[float, float], tuple[float, float]]:
    parts = [float(part.strip()) for part in value.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("eov bbox must be left,top,right,bottom")
    return (parts[0], parts[1]), (parts[2], parts[3])


def main() -> None:
    parser = argparse.ArgumentParser(description="Download data from the NÉBIH Erdőtérkép GeoServer.")
    parser.add_argument("--layer", default="NYILVANOS_ERDOTERVI_ADATOK", help="Layer name, with or without nebih: prefix.")
    parser.add_argument("--bbox", type=_parse_bbox, help="Bounding box as minx,miny,maxx,maxy in the selected CRS.")
    parser.add_argument("--eov-bbox", type=_parse_eov_bbox, help="EOV bbox as left,top,right,bottom. Overrides --bbox and uses EPSG:3857 requests.")
    parser.add_argument("--srs", default="EPSG:3857", help="Coordinate reference system for bbox and output geometries.")
    parser.add_argument("--max-features", type=int, default=1000, help="Maximum features to request.")
    parser.add_argument("--cql-filter", help="Optional GeoServer CQL filter.")
    parser.add_argument("--out", default="erdoterkep.geojson", help="Output GeoJSON path.")
    parser.add_argument("--raster", action="store_true", help="Download a rendered WMS raster map instead of WFS vector data.")
    parser.add_argument("--both", action="store_true", help="Download both WFS vector data and a WMS raster map for the same bbox.")
    parser.add_argument("--raster-layer", help="Optional WMS layer for --both. Defaults to --layer.")
    parser.add_argument("--width", type=int, default=1600, help="Raster image width in pixels.")
    parser.add_argument("--height", type=int, default=900, help="Raster image height in pixels.")
    parser.add_argument("--style", default="", help="Optional WMS style name.")
    parser.add_argument(
        "--image-format",
        choices=["image/png", "image/png8", "image/jpeg", "image/svg+xml"],
        default="image/png8",
        help="WMS GetMap output format for raster mode.",
    )
    parser.add_argument("--opaque", action="store_true", help="Disable raster transparency.")
    parser.add_argument(
        "--format",
        choices=["geojson", "gml2", "gml3", "gpkg", "shp"],
        default="geojson",
        help="Vector output format. gpkg requires geopandas; shp requires pyshp.",
    )
    parser.add_argument("--list-layers", action="store_true", help="Print advertised WFS layers and exit.")
    parser.add_argument("--catalog", action="store_true", help="Print built-in friendly layer catalog and exit.")
    parser.add_argument("--catalog-group", help="Filter --catalog by group, e.g. erdoreszlet or tematika.")
    parser.add_argument("--describe", action="store_true", help="Print DescribeFeatureType XML and exit.")
    parser.add_argument("--raster-out", help="Raster output path when --both is used. Defaults to the --out stem with .png.")
    parser.add_argument("--plot-out", help="Write a graphical plot of the downloaded raster/vector result.")
    parser.add_argument("--osm-plot", action="store_true", help="Use OpenStreetMap basemap for --plot-out. Requires --eov-bbox or --bbox.")
    parser.add_argument("--plot-property", help="Add a top-15 categorical bar chart for this vector property.")
    parser.add_argument("--table-out", help="Save vector attributes to CSV or XLSX.")
    args = parser.parse_args()

    client = NebihGeoServerClient()

    if args.eov_bbox:
        args.bbox = client.eov_bbox_to_web_mercator(*args.eov_bbox)
        args.srs = "EPSG:3857"

    if args.catalog:
        for info in client.list_catalog_layers(args.catalog_group):
            style = f" style={info.style}" if info.style else ""
            print(f"{info.key}\t{info.group}\t{info.layer}{style}\t{info.title}")
        return

    if args.list_layers:
        for layer in client.list_wfs_layers():
            print(layer)
        return

    if args.describe:
        print(client.describe_feature_type(args.layer))
        return

    if args.both:
        if args.bbox is None:
            raise RuntimeError("--bbox is required for combined vector/raster downloads")
        result = client.query(
            layer=args.layer,
            bbox=args.bbox,
            srs=args.srs,
            raster_layer=args.raster_layer,
            vector=True,
            raster=True,
            max_features=args.max_features,
            cql_filter=args.cql_filter,
            width=args.width,
            height=args.height,
            style=args.style,
            image_format=args.image_format,
            transparent=not args.opaque,
        )
        raster_out = Path(args.raster_out) if args.raster_out else Path(args.out).with_suffix(".png")
        result.save_vector(args.out)
        result.save_raster(raster_out)
        if args.plot_out:
            if args.osm_plot:
                if args.eov_bbox:
                    client.plot_on_osm_basemap(
                        [args.layer],
                        upper_left_eov=args.eov_bbox[0],
                        lower_right_eov=args.eov_bbox[1],
                        path=args.plot_out,
                        max_features=args.max_features,
                    )
                else:
                    client.plot_on_osm_basemap([args.layer], bbox=args.bbox, path=args.plot_out, max_features=args.max_features)
            else:
                result.plot(path=args.plot_out, property_name=args.plot_property)
            print(f"Saved plot to {args.plot_out}")
        if args.table_out:
            result.save_table(args.table_out)
            print(f"Saved table to {args.table_out}")
        print(f"Saved {result.feature_count} features to {args.out}")
        print(f"Saved raster map to {raster_out}")
        return

    if args.raster:
        if args.bbox is None:
            raise RuntimeError("--bbox is required for raster WMS GetMap downloads")
        raster = client.get_map(
            MapRequest(
                layer=args.layer,
                bbox=args.bbox,
                width=args.width,
                height=args.height,
                srs=args.srs,
                style=args.style,
            ),
            image_format=args.image_format,
            transparent=not args.opaque,
        )
        client.save_bytes(raster, args.out)
        if args.plot_out:
            client.plot_raster(raster, args.bbox, path=args.plot_out)
            print(f"Saved plot to {args.plot_out}")
        print(f"Saved raster map to {args.out}")
        return

    feature_count = client.download_vector_data(
        layer=args.layer,
        path=args.out,
        bbox=args.bbox,
        srs=args.srs,
        file_format=args.format,
        max_features=args.max_features,
        cql_filter=args.cql_filter,
    )
    if args.plot_out:
        geojson = client.get_vector(
            layer=args.layer,
            bbox=args.bbox,
            srs=args.srs,
            max_features=args.max_features,
            cql_filter=args.cql_filter,
        )
        if args.osm_plot:
            if args.eov_bbox:
                client.plot_on_osm_basemap(
                    [args.layer],
                    upper_left_eov=args.eov_bbox[0],
                    lower_right_eov=args.eov_bbox[1],
                    path=args.plot_out,
                    max_features=args.max_features,
                )
            else:
                client.plot_on_osm_basemap([args.layer], bbox=args.bbox, path=args.plot_out, max_features=args.max_features)
        else:
            client.plot_geojson(geojson, bbox=args.bbox, path=args.plot_out, property_name=args.plot_property)
        print(f"Saved plot to {args.plot_out}")
    if args.table_out:
        geojson = client.get_vector(
            layer=args.layer,
            bbox=args.bbox,
            srs=args.srs,
            max_features=args.max_features,
            cql_filter=args.cql_filter,
        )
        client.save_table(geojson, args.table_out)
        print(f"Saved table to {args.table_out}")
    if feature_count is None:
        print(f"Saved vector data to {args.out}")
    else:
        print(f"Saved {feature_count} features to {args.out}")


if __name__ == "__main__":
    main()
