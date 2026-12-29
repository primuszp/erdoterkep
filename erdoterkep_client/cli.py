"""Command-line interface: ``python -m erdoterkep_client`` / the ``erdoterkep`` script."""

from __future__ import annotations

import argparse
from math import isfinite
from pathlib import Path
from typing import get_args

from requests import RequestException

from . import export
from .client import NebihGeoServerClient
from .exceptions import ErdoterkepError
from .models import (
    DEFAULT_HEIGHT,
    DEFAULT_IMAGE_FORMAT,
    DEFAULT_WIDTH,
    WEB_MERCATOR,
    BBox,
    ImageFormat,
    Point,
    VectorFileFormat,
)


def _parse_bbox(value: str) -> BBox:
    parts = [float(part) for part in value.split(",")]
    if len(parts) != 4 or not all(map(isfinite, parts)):
        raise argparse.ArgumentTypeError("bbox must contain four finite comma-separated numbers")
    return parts[0], parts[1], parts[2], parts[3]


def _parse_eov_bbox(value: str) -> tuple[Point, Point]:
    left, top, right, bottom = _parse_bbox(value)
    return (left, top), (right, bottom)


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download data from the NÉBIH Erdőtérkép GeoServer.")
    parser.add_argument(
        "--layer", default="NYILVANOS_ERDOTERVI_ADATOK", help="Layer name, with or without nebih: prefix."
    )
    parser.add_argument("--bbox", type=_parse_bbox, help="Bounding box as minx,miny,maxx,maxy in the selected CRS.")
    parser.add_argument(
        "--eov-bbox",
        type=_parse_eov_bbox,
        help="EOV bbox as left,top,right,bottom. Overrides --bbox and uses EPSG:3857 requests.",
    )
    parser.add_argument(
        "--srs", default=WEB_MERCATOR, help="Coordinate reference system for bbox and output geometries."
    )
    parser.add_argument("--max-features", type=_positive, default=1000, help="Maximum features to request.")
    parser.add_argument("--cql-filter", help="Optional GeoServer CQL filter.")
    parser.add_argument(
        "--out",
        type=Path,
        help="Output file or Shapefile directory. Defaults to erdoterkep with the selected extension.",
    )
    output_mode = parser.add_mutually_exclusive_group()
    output_mode.add_argument(
        "--raster", action="store_true", help="Download a rendered WMS raster map instead of WFS vector data."
    )
    output_mode.add_argument(
        "--both", action="store_true", help="Download both WFS vector data and a WMS raster map for the same bbox."
    )
    parser.add_argument("--raster-layer", help="Optional WMS layer for --both. Defaults to --layer.")
    parser.add_argument("--width", type=_positive, default=DEFAULT_WIDTH, help="Raster image width in pixels.")
    parser.add_argument("--height", type=_positive, default=DEFAULT_HEIGHT, help="Raster image height in pixels.")
    parser.add_argument("--style", default="", help="Optional WMS style name.")
    parser.add_argument(
        "--image-format",
        choices=get_args(ImageFormat),
        default=DEFAULT_IMAGE_FORMAT,
        help="WMS GetMap output format for raster mode.",
    )
    parser.add_argument("--opaque", action="store_true", help="Disable raster transparency.")
    parser.add_argument(
        "--format",
        choices=get_args(VectorFileFormat),
        default="geojson",
        help="Vector output format. gpkg requires geopandas; shp requires pyshp.",
    )
    parser.add_argument("--list-layers", action="store_true", help="Print advertised WFS layers and exit.")
    parser.add_argument("--catalog", action="store_true", help="Print built-in friendly layer catalog and exit.")
    parser.add_argument("--catalog-group", help="Filter --catalog by group, e.g. erdoreszlet or tematika.")
    parser.add_argument("--describe", action="store_true", help="Print DescribeFeatureType XML and exit.")
    parser.add_argument(
        "--raster-out",
        help="Raster output path when --both is used. Defaults to the --out stem with the image extension.",
    )
    parser.add_argument("--plot-out", help="Write a graphical plot of the downloaded raster/vector result.")
    parser.add_argument(
        "--osm-plot",
        action="store_true",
        help="Use OpenStreetMap basemap for --plot-out. Requires --eov-bbox or --bbox.",
    )
    parser.add_argument("--plot-property", help="Add a top-15 categorical bar chart for this vector property.")
    parser.add_argument("--table-out", help="Save vector attributes to CSV or XLSX.")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        with NebihGeoServerClient() as client:
            _run(client, args)
    except (ErdoterkepError, RequestException, OSError, ValueError) as exc:
        parser.error(str(exc))


def _output_paths(args: argparse.Namespace) -> tuple[Path, Path | None]:
    if (args.both or args.raster or args.osm_plot) and not args.bbox:
        raise ValueError("Provide --bbox or --eov-bbox for raster or basemap output")
    if args.osm_plot and (not args.plot_out or args.srs.upper() != WEB_MERCATOR or args.raster):
        raise ValueError("--osm-plot requires --plot-out and vector data in EPSG:3857")
    if args.raster and args.table_out:
        raise ValueError("--table-out requires vector data")
    if (args.both or args.raster) and args.plot_out and not args.osm_plot and args.image_format == "image/svg+xml":
        raise ValueError("Plotting requires a PNG or JPEG raster")

    suffix = {"image/jpeg": ".jpg", "image/svg+xml": ".svg"}.get(args.image_format, ".png")
    vector_suffix = ".gml" if args.format.startswith("gml") else f".{args.format}"
    out = args.out or Path("erdoterkep" + (suffix if args.raster else vector_suffix))
    raster_out = out if args.raster else None
    if args.both:
        raster_out = Path(args.raster_out) if args.raster_out else out.with_suffix(suffix)
    paths = [raster_out, args.table_out, args.plot_out]
    if not args.raster:
        if args.format == "shp":
            out = export.shapefile_path(out, args.layer)
            paths.extend(export.shapefile_parts(out).values())
        else:
            paths.append(out)
    targets = [Path(p).resolve() for p in paths if p]
    if len(targets) != len(set(targets)):
        raise ValueError("Output files must have distinct paths")
    return out, raster_out


def _run(client: NebihGeoServerClient, args: argparse.Namespace) -> None:
    if args.catalog:
        for info in client.list_catalog_layers(args.catalog_group):
            style = f" style={info.style}" if info.style else ""
            capability = f"vector={'Y' if info.vector else 'N'} raster={'Y' if info.raster else 'N'}"
            note = f" note={info.note}" if info.note else ""
            print(f"{info.key}\t{info.group}\t{info.layer}{style}\t{capability}\t{info.title}{note}")
        return

    if args.list_layers:
        for layer in client.list_wfs_layers():
            print(layer)
        return

    if args.describe:
        print(client.describe_feature_type(args.layer))
        return

    if args.eov_bbox:
        args.bbox = client.eov_bbox_to_web_mercator(*args.eov_bbox)
        args.srs = WEB_MERCATOR

    out, raster_out = _output_paths(args)
    result = None
    if raster_out:
        result = client.query(
            args.layer,
            args.bbox,
            srs=args.srs,
            vector=False,
            raster_layer=args.raster_layer,
            width=args.width,
            height=args.height,
            style=args.style,
            image_format=args.image_format,
            transparent=not args.opaque,
        )

    data = None
    if not args.raster:
        filters = {"bbox": args.bbox, "srs": args.srs, "max_features": args.max_features, "cql_filter": args.cql_filter}
        data = client._download_vector(args.layer, out, args.format, **filters)
        if data is None:
            print(f"Saved vector data to {out}")
            # GML is returned verbatim. Only tables and plots need a second, JSON representation.
            if args.table_out or args.plot_out:
                data = client.get_vector(args.layer, **filters)
        else:
            print(f"Saved {len(data['features'])} features to {out}")

    if result is not None and raster_out:
        result.save_raster(raster_out)
        print(f"Saved raster map to {raster_out}")
    if args.table_out and data is not None:
        client.save_table(data, args.table_out)
        print(f"Saved table to {args.table_out}")
    if args.plot_out:
        if args.osm_plot and data is not None:
            upper_left, lower_right = args.eov_bbox or (None, None)
            client.plot_on_osm_basemap(
                {args.layer: data},
                bbox=args.bbox,
                upper_left_eov=upper_left,
                lower_right_eov=lower_right,
                path=args.plot_out,
            )
        elif result is not None:
            result.vector = data
            result.plot(path=args.plot_out, property_name=args.plot_property)
        elif data is not None:
            client.plot_geojson(data, bbox=args.bbox, path=args.plot_out, property_name=args.plot_property)
        print(f"Saved plot to {args.plot_out}")


if __name__ == "__main__":
    main()
