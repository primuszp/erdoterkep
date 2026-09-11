"""Command-line interface: ``python -m erdoterkep_client`` / the ``erdoterkep`` script."""

from __future__ import annotations

import argparse
from pathlib import Path

from .client import MapRequest, NebihGeoServerClient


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Download data from the NÉBIH Erdőtérkép GeoServer.")
    parser.add_argument("--layer", default="NYILVANOS_ERDOTERVI_ADATOK", help="Layer name, with or without nebih: prefix.")
    parser.add_argument("--bbox", type=_parse_bbox, help="Bounding box as minx,miny,maxx,maxy in the selected CRS.")
    parser.add_argument("--eov-bbox", type=_parse_eov_bbox, help="EOV bbox as left,top,right,bottom. Overrides --bbox and uses EPSG:3857 requests.")
    parser.add_argument("--srs", default="EPSG:3857", help="Coordinate reference system for bbox and output geometries.")
    parser.add_argument("--max-features", type=int, default=1000, help="Maximum features to request.")
    parser.add_argument("--cql-filter", help="Optional GeoServer CQL filter.")
    parser.add_argument("--out", default="erdoterkep.geojson", help="Output GeoJSON path.")
    output_mode = parser.add_mutually_exclusive_group()
    output_mode.add_argument("--raster", action="store_true", help="Download a rendered WMS raster map instead of WFS vector data.")
    output_mode.add_argument("--both", action="store_true", help="Download both WFS vector data and a WMS raster map for the same bbox.")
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
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)

    client = NebihGeoServerClient()

    if args.eov_bbox:
        args.bbox = client.eov_bbox_to_web_mercator(*args.eov_bbox)
        args.srs = "EPSG:3857"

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

    if args.both:
        if args.bbox is None:
            raise RuntimeError("--bbox is required for combined vector/raster downloads")
        result = client.query(
            args.layer,
            args.bbox,
            srs=args.srs,
            raster_layer=args.raster_layer,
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
            MapRequest(layer=args.layer, bbox=args.bbox, width=args.width, height=args.height, srs=args.srs, style=args.style),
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
        args.layer,
        args.out,
        bbox=args.bbox,
        srs=args.srs,
        file_format=args.format,
        max_features=args.max_features,
        cql_filter=args.cql_filter,
    )
    if args.plot_out:
        geojson = client.get_vector(args.layer, bbox=args.bbox, srs=args.srs, max_features=args.max_features, cql_filter=args.cql_filter)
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
        geojson = client.get_vector(args.layer, bbox=args.bbox, srs=args.srs, max_features=args.max_features, cql_filter=args.cql_filter)
        client.save_table(geojson, args.table_out)
        print(f"Saved table to {args.table_out}")
    if feature_count is None:
        print(f"Saved vector data to {args.out}")
    else:
        print(f"Saved {feature_count} features to {args.out}")


if __name__ == "__main__":
    main()
