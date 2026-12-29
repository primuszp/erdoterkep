# NÉBIH Erdőtérkép Python client

Python client for the public [NÉBIH Erdőtérkép](https://erdoterkep.nebih.gov.hu/) GeoServer WMS/WFS services.

## Features

- WFS vector queries in GeoJSON/GML format.
- Shapefile export with attribute table (`.shp`, `.dbf`, `.shx`, `.prj`, `.cpg`).
- Optional GeoPackage export via `geopandas`/`pyogrio`.
- WMS raster download in PNG/JPEG/SVG format.
- WMS `GetFeatureInfo` click queries.
- EOV coordinate handling using the Erdőtérkép web client's proj4 definition.
- Built-in layer catalog: forest parcels, forest units, freely disposable forests, thematic maps, fire protection, forest damage, regional divisions.
- Daily fire-ban status per county plus a combined national fire-ban map.
- Forest damage parcels by year (2021, 2023, 2024, 2025).
- CSV/XLSX attribute table export.
- Quick matplotlib plots, optionally with an OpenStreetMap basemap.

## Installation

Requires Python 3.10 or later. The base package only needs `requests` — that alone covers every WFS/WMS download
(GeoJSON, GML, PNG/JPEG/SVG raster) plus CSV export (the `csv` module is part of the
standard library). Every other feature is an optional extra, since each one is only
needed for a specific capability:

```powershell
python -m pip install .
```

| Extra | Needed for | Packages |
|---|---|---|
| `eov` | EOV <-> Web Mercator coordinate conversion | `pyproj` |
| `plot` | matplotlib plots, OSM basemap | `matplotlib`, `pillow` |
| `excel` | `.xlsx` attribute table export | `openpyxl` |
| `shp` | Shapefile export | `pyshp` |
| `gpkg` | GeoPackage export | `geopandas`, `pyogrio` |
| `gui` | Local Hungarian map and checked GIS bundles | `eov`, `excel`, `shp`, `gpkg`, Flask, Shapely, Pillow |
| `all` | everything above | — |

```powershell
python -m pip install ".[eov,plot]"
# or simply install every feature:
python -m pip install ".[all]"
```

If a package required for some feature is missing, the method you called (e.g.
`eov_to_web_mercator`, `plot_on_osm_basemap`, `save_excel`) raises a clear error telling
you which extra to install — you don't need to guess up front what you'll need.

To run the development checks from a checkout:

```powershell
python -m pip install -e ".[dev,all]"
python -m pytest -q
python -m ruff check erdoterkep_client tests
python -m ruff format --check erdoterkep_client tests
python -m mypy erdoterkep_client
python -m build
```

## Local map downloader

From a checkout, install the GUI and start it in your browser.

```sh
python -m pip install ".[gui]"
erdoterkep-gui
```

The server listens on 127.0.0.1 with a random port and a per-launch key. Use
`erdoterkep-gui --no-browser` to print the private launch link instead. Stop it
with Ctrl+C. The browser loads OpenStreetMap tiles unless you turn off **OSM**.
The map view and selected area are sent to the respective map and data services.
The frontend ships with OpenLayers 10.11.0 and proj4js 2.23.1 under their
included licenses. No Node installation is needed.

1. Zoom in and choose **Téglalap**. Drag inside the rectangle to move it or
   drag an edge to resize it. You can also enter two EOV corners in Y, X order
   and click **Koordináták alkalmazása**. Try **Borsodbóta mintaterület** for a small example.
2. Select layers under **Összes réteg**. Checkboxes select exports and eye
   buttons control map overlays independently. Styles sharing a WFS layer share
   one data file. The preview lists candidates, fields and planned files.
3. Choose SHP, GeoPackage or WGS84 GeoJSON, optionally XLSX or CSV, and/or a
   georeferenced EOV PNG. An image alone has no feature attributes. Use
   **Csomag előkészítése** to filter, export and verify, then **ZIP letöltése**.
   The final count includes complete geometries touching the EOV rectangle.
   The server can return extra candidates before exact intersection filtering.

Every vector and table includes all source fields, even entirely null columns.
Read `metadata.json` for the query, counts, CRS and join keys. Each layer has a
`*_mezok.csv` field dictionary and `*_eredeti.json` original properties keyed
to the export. DBF names are limited to ten characters and blank text can be
indistinguishable from null. Date and time strings retain their original text and
the field dictionary flags their storage type. Use GeoPackage for full names and typed nulls.
If a DBF value would be truncated, the export stops. Spreadsheet-sensitive CSV
strings are escaped, and XLSX stores high-precision numbers as text when needed.

With **Ellenőrizhető hiányok pótlása** enabled, separate fields hold verified
hectare values, unambiguous place names matched by code, parsed measurements
and full-polygon EOV areas and perimeters where available. Original values
stay intact. See `potlasok.csv` for the source, method and unresolved cases.

Large selections are split automatically. The downloader sends EOV bounds
and requests Web Mercator geometries. When the public service reports its
15-record hit limit, the preview checks the full GeoJSON match count. The
downloader bisects the longer side for dense layers and wide selections,
then subdivides partial responses until each part is complete. It matches
overlaps by full geometry and original attributes because WFS identifiers
can change between calls. Equal records present together in one part retain
their multiplicity. Each merge must match its parent count before export.

You receive one dataset per source and one PNG per selected map style.
PNG tiles are at most 1,600 pixels per side. The merged image uses about
one metre per pixel up to 6,400 pixels on its longest side, then coarser
pixels to bound memory use. Labels are rendered separately on each tile.
The summary and `metadata.json` record the part and overlap counts.

If subdivision cannot establish completeness or a geometry is invalid, no
partial ZIP is offered. Final layers and the archive still need to fit in memory.

### Tracking a download

The GUI requests up to four independent parts of the current WFS or WMS
layer at once. Each worker uses a separate HTTP session. The downloader
merges vector results in a fixed spatial order and places PNG parts at
their original pixel offsets, regardless of which response arrives first.
The speedup depends on network latency and server capacity.

During **Csomag előkészítése**, green rectangles show completed parts of the
current layer and dashed blue rectangles mark active requests. The map
legend identifies the layer and shows how many parts are in progress.
The overall percentage weights each distinct
vector source and each requested PNG equally, using the area of finished
parts so adaptive splits do not skew the result. It reaches 100% once the
ZIP is ready. Pausing keeps the completed area visible.

The time estimate starts after the first fresh part. It uses measured
download time per unit area, counting overlapping transfers once and
excluding cached reads. Data density, network
retries and final export work can change the actual completion time.

### Resuming interrupted downloads

The GUI retries temporary network failures after 2, 5 and 10 seconds.
**Megszakítás** stops new requests. Parts already in flight can finish
and are saved if valid. Use **Letöltés folytatása** to retry
the interrupted job. After reopening the page or restarting the app, select
the saved area under **Félbehagyott letöltések** and click **Kijelölés
visszaállítása és folytatás**. The latest export settings are saved per
rectangle. Only missing or damaged parts need to be downloaded again.
The interrupted part starts over. The app can recheck counts and field
definitions and rebuilds the final ZIP locally.

Temporary source records, PNG tiles and selection settings stay on this
computer under `~/.cache/erdoterkep/resume/` until the browser acknowledges
receipt of the ZIP or you click **Frissítés** for that rectangle. Refresh
discards saved parts and requests current data. Use it when you need a fresh
snapshot, since a resumed job may combine records retrieved at different times.
A changed layer count prevents reuse of its old tiles. The metadata records
`reused_tiles` and the earliest reused file timestamp in `oldest_cached_at`.

## Quick Python example

Install the `eov` extra for this example. The context manager closes the HTTP session.
The returned data remains available for offline export and plotting.

```python
from erdoterkep_client import NebihGeoServerClient

with NebihGeoServerClient() as client:
    result = client.query_eov(
        layer="erdoreszletek",
        upper_left=(749957, 319441),
        lower_right=(750289, 318868),
        raster=False,
        max_features=1000,
    )

result.save_vector("erdoreszletek.geojson")
result.save_table("erdoreszletek.csv")
print(result.feature_count)
```

Use `get_vector()` for a GeoJSON dictionary and `get_features(..., output_format="GML3")` for raw GML.
A bounding box uses `(minx, miny, maxx, maxy)` in the requested CRS. When you supply both
`bbox` and `cql_filter`, the client looks up the geometry field with `DescribeFeatureType`
once per layer and client, then combines the conditions in a single CQL expression.
The filter applies to WFS features. WMS rendering uses the selected layer and style.

## Shapefile export

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()
bbox = client.eov_bbox_to_web_mercator(
    upper_left=(749957, 319441),
    lower_right=(750289, 318868),
)

count = client.download_vector_data(
    layer="erdoreszletek",
    bbox=bbox,
    path="erdoreszletek_shp",
    file_format="shp",
    max_features=1000,
)

print(count)
```

Shapefile field names may be shortened due to the DBF sidecar's 10-character limit. The
original field name mapping is written to the resulting `*_metadata.json` file.
Polygon and MultiPolygon geometries are supported. A feature with null geometry retains
its attribute row. Exports with no attributes include a generated `FID` column.

## OSM basemap plot

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()

client.plot_on_osm_basemap(
    layers=["erdoreszletek", "erdotagok"],
    upper_left_eov=(749957, 319441),
    lower_right_eov=(750289, 318868),
    path="erdoreszletek_osm.png",
)
```

Pass a mapping such as `{"erdoreszletek": geojson}` instead of a list of layer names to
reuse previously downloaded EPSG:3857 features. The basemap still requires a network connection.

## Command-line usage

If you installed the project with `python -m pip install .`, the `erdoterkep` command is
also available. Without installing, from a source checkout, the same thing runs as
`python -m erdoterkep_client`.

The CLI reuses one GeoJSON response for vector export, tables and plots, including
`--osm-plot`. GML with a table or plot needs one additional GeoJSON request.
Use `--both` with any vector format and optionally set `--raster-out`. Default paths
use the selected formats' extensions. Give each output a distinct path.
Raster plots support PNG and JPEG. SVG is available for direct download.

Layer catalog:

```powershell
erdoterkep --catalog
erdoterkep --catalog --catalog-group erdoreszlet
erdoterkep --catalog --catalog-group tematika
```

GeoJSON + CSV + OSM plot from an EOV bbox:

```powershell
erdoterkep `
  --layer erdoreszletek `
  --eov-bbox 749957,319441,750289,318868 `
  --out erdoreszletek.geojson `
  --table-out erdoreszletek.csv `
  --plot-out erdoreszletek_osm.png `
  --osm-plot
```

Shapefile export:

```powershell
erdoterkep `
  --layer erdoreszletek `
  --eov-bbox 749957,319441,750289,318868 `
  --format shp `
  --out erdoreszletek_shp
```

WMS raster:

```powershell
erdoterkep `
  --raster `
  --layer korzetek `
  --eov-bbox 749957,319441,750289,318868 `
  --out korzetek.png
```

Thematic WMS map from Python:

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()
bbox = client.eov_bbox_to_web_mercator((749957, 319441), (750289, 318868))
raster = client.get_thematic_map("uzemmod", bbox=bbox)
client.save_bytes(raster, "uzemmod.png")
```

## Built-in layers

Key catalog entries:

- `erdoreszletek` -> `KUL_RESZLET_VW` (forest parcels)
- `erdotagok` -> `KUL_TAG` (forest units)
- `szabad_erdok` -> `SZRE_VW` (freely disposable forests)
- `korzetek` -> `MV_KORZETEK` (forestry districts)
- `helysegek` -> `MV_HELYSEGEK` (forestry settlements)
- `nyilvanos_erdoterv` -> `NYILVANOS_ERDOTERVI_ADATOK` (public forest plan data)

> Note: `KUL_TAG`, `SZRE_VW`, `MV_HELYSEGEK` and `NYILVANOS_KORZETEK` no longer appear in
> the server's `GetCapabilities` response, but WFS/WMS queries against them still work
> (unadvertised but reachable layers).

Thematic maps (`KUL_RESZLET_VW`-based WMS styles):

- `tulajdonforma` (ownership type)
- `elsodleges_rendeltetes` (primary purpose)
- `uzemmod` (management mode)
- `vedettseg` (protection status)
- `natura2000`
- `tuzveszely` (fire hazard class)
- `talajtipus` (soil type group)
- `klima` (climate)

Fire protection (`tuzvedelem` group):

- `napi_tuztilalom` -> `NAPI_TUZTILALOM` (daily fire-ban status per county)
- `tuz_cim` -> `TUZ_CIM` (ban title)
- `tuz_alcim` -> `XE_TUZ_CIM` (ban subtitle and date)
- `tuzgyujtas_terkep` -> `tuzgyujtas` (combined national fire-ban map, raster only)

Forest damage (`erdokar` group, one layer per year): `erdokar_2021`, `erdokar_2023`,
`erdokar_2024`, `erdokar_2025` -> `kar_reszletek_<year>`.
Their default style is `kar_sum_kar` (total damage extent); earlier years also offer
styles for specific damage types (e.g. `kar_rovar`, `kar_korokozo`, `kar_abiotikus`,
`kar_gerinces`, `kar_emberi`, `kar_novenyi`, `kar_fapusztul`, `kar_ismeretlen`,
`kar_vedekezes`) — request these via the `style` parameter of `get_raster`.

Regional divisions (`tajbeosztas` group):

- `erdeszeti_taj` -> `etajak` (forestry landscape zones)
- `erdotervezesi_osztaly` -> `regionalis_osztalyok` (regional forest planning divisions)
- `korzet_erdosultseg` -> `korzet_erdosultseg` (forest cover % per district)

Other:

- `reszlet_friss` -> `RESZLET_FRISS` (recently modified forest parcels; WFS only, the
  server-side WMS rendering currently errors out)
- `erdo_raszter_2020` -> `erdo2020_raszter` (2020 binary forest raster, WMS only)

Every catalog layer supports both vector (WFS) **and** raster (WMS) access, except these 3:

| Key | Vector (WFS) | Raster (WMS) | Reason |
|---|---|---|---|
| `tuzgyujtas_terkep` | ❌ | ✅ | No standalone WFS feature type; only exists as a combined WMS raster. |
| `reszlet_friss` | ✅ | ❌ | Server-side WMS rendering fails (`ORA-13226`: no spatial index). |
| `erdo_raszter_2020` | ❌ | ✅ | Binary forest-cover raster; no WFS feature type behind it. |

If you try to query one of these in an unsupported direction (`get_vector`/`get_features`
or `get_raster`/`get_map`/`get_feature_info`), the client immediately raises
`LayerCapabilityError` (no HTTP call is made) with the reason above, instead of the NÉBIH
server's cryptic error message. This is also a `ValueError`, so older `except ValueError`
call sites still catch it. `erdoterkep --catalog` also prints the `vector=`/`raster=` flags
and any note for each layer.

## Fire protection and forest damage

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()

fire_ban = client.get_tuztilalom()
print(fire_ban["features"][0]["properties"])

bbox = client.eov_bbox_to_web_mercator((400000, 350000), (900000, 50000))
client.save_bytes(client.get_tuzgyujtasi_terkep(bbox), "tuzgyujtas.png")

forest_damage_2025 = client.get_erdokar(2025, max_features=500)
client.save_table(forest_damage_2025, "erdokar_2025.csv")
```

## EOV coordinates

The EOV helper methods follow the proj4 definition used by the Erdőtérkép web client:

```text
+proj=somerc +lat_0=47.14439372222222 +lon_0=19.04857177777778
+k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67
+towgs84=52.17,-71.82,-14.9,0,0,0,0 +units=m +no_defs
```

The methods take arguments in the `EOV Y, EOV X` order commonly used in map UIs, i.e.
easting first, then northing:

```python
client.eov_to_web_mercator(eov_y=749957, eov_x=319441)
client.eov_bbox_to_web_mercator(
    upper_left=(749957, 319441),
    lower_right=(750289, 318868),
)
```

## Package layout

As of 0.3.0 the client is a package (not a single file), split by responsibility:

| Module | Responsibility |
|---|---|
| `catalog.py` | Layer catalog, Hungarian aliases, `require_capability` — no network dependency. |
| `projection.py` | EOV <-> Web Mercator conversion — no network dependency. |
| `geojson_utils.py` | GeoJSON ring/property iterators — no network dependency. |
| `export.py` | Saving to GeoJSON/GML/CSV/XLSX/Shapefile/GeoPackage. |
| `tiles.py` | OSM tile math and mosaic fetching. |
| `plotting.py` | matplotlib rendering (lazily imported). |
| `models.py` | `MapRequest`, `LayerInfo`, `ErdoterkepResult` data classes. |
| `client.py` | `NebihGeoServerClient` — the class that actually does the HTTP work. |
| `cli.py` | The `erdoterkep` command / `python -m erdoterkep_client`. |

`from erdoterkep_client import NebihGeoServerClient` imports keep working unchanged — the
split above is internal organization; the package root (`__init__.py`) still exposes
everything from one place.

## Error handling

Catch `ErdoterkepError` for library-specific errors. Invalid arguments can raise
`ValueError`. HTTP and filesystem failures keep their original
`requests.RequestException` and `OSError` types.

```python
from erdoterkep_client import ErdoterkepError, LayerCapabilityError

try:
    client.get_features("tuzgyujtas_terkep")
except LayerCapabilityError as exc:
    print("unsupported query direction:", exc)
except ErdoterkepError as exc:
    print("other library error:", exc)
```

The subclasses also inherit from the built-in exception types earlier releases raised, so
existing `except ValueError` / `except RuntimeError` / `except KeyError` call sites still
catch them unchanged:

- `UnknownLayerError` — `ErdoterkepError` + `KeyError` (e.g. `get_erdokar(2022)`, an unsupported year).
- `LayerCapabilityError` — `ErdoterkepError` + `ValueError` (the vector/raster check above).
- `ResponseFormatError` — `ErdoterkepError` + `RuntimeError` (the server responded in an unexpected format).
- `MissingDependencyError` — `ErdoterkepError` + `RuntimeError` with the installation command for the missing extra.

## Notes

- WFS `bbox` filtering returns objects that intersect the bbox; it does not clip the geometry to the bbox boundary.
- Follow the OpenStreetMap tile usage policy when using the OSM basemap.
- The NÉBIH service is public, but for high-volume querying consider your own caching and rate limiting.

## License

MIT. See [LICENSE](LICENSE).
