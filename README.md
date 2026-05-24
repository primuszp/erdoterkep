# NÉBIH Erdőtérkép Python kliens

Python kliens a publikus [NÉBIH Erdőtérkép](https://erdoterkep.nebih.gov.hu/) GeoServer WMS/WFS szolgáltatásaihoz.

## Funkciók

- WFS vektoros lekérdezés GeoJSON/GML formátumban.
- Shapefile export adattáblával (`.shp`, `.dbf`, `.shx`, `.prj`, `.cpg`).
- Opcionális GeoPackage export `geopandas`/`pyogrio` használatával.
- WMS raszter letöltés PNG/JPEG/SVG formátumban.
- WMS `GetFeatureInfo` kattintási információ.
- EOV koordináták kezelése az Erdőtérkép webes proj4 definíciójával.
- Beépített rétegkatalógus: erdőrészletek, erdőtagok, szabad rendelkezésű erdők, tematikák.
- CSV/XLSX adattábla export.
- Gyors matplotlib plotok, opcionálisan OpenStreetMap alaptérképpel.

## Telepítés

Lokális használathoz:

```powershell
python -m pip install -r requirements.txt
```

Telepíthető csomagként:

```powershell
python -m pip install .
```

Shapefile exporthoz:

```powershell
python -m pip install -r requirements-shp.txt
# vagy
python -m pip install ".[shp]"
```

GeoPackage exporthoz:

```powershell
python -m pip install ".[gpkg]"
```

## Gyors Python példa

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()

result = client.query_eov(
    layer="erdoreszletek",
    upper_left=(749957, 319441),
    lower_right=(750289, 318868),
    vector=True,
    raster=False,
    max_features=1000,
)

result.save_vector("erdoreszletek.geojson")
result.save_table("erdoreszletek.csv")
print(result.feature_count)
```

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

A Shapefile mezőnevei a DBF 10 karakteres limitje miatt rövidülhetnek. Az eredeti mezőnév mapping a létrejövő `*_metadata.json` fájlban található.

## OSM alaptérképes plot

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

## Parancssori használat

Ha a projektet `python -m pip install .` paranccsal telepíted, az `erdoterkep` parancs is elérhető. Lokálisan ugyanaz futtatható `python erdoterkep_client.py` formában.

Rétegkatalógus:

```powershell
python erdoterkep_client.py --catalog
python erdoterkep_client.py --catalog --catalog-group erdoreszlet
python erdoterkep_client.py --catalog --catalog-group tematika
```

EOV bboxból GeoJSON + CSV + OSM plot:

```powershell
python erdoterkep_client.py `
  --layer erdoreszletek `
  --eov-bbox 749957,319441,750289,318868 `
  --out erdoreszletek.geojson `
  --table-out erdoreszletek.csv `
  --plot-out erdoreszletek_osm.png `
  --osm-plot
```

Shapefile export:

```powershell
python erdoterkep_client.py `
  --layer erdoreszletek `
  --eov-bbox 749957,319441,750289,318868 `
  --format shp `
  --out erdoreszletek_shp
```

WMS raszter:

```powershell
python erdoterkep_client.py `
  --raster `
  --layer korzetek `
  --eov-bbox 749957,319441,750289,318868 `
  --out korzetek.png
```

Tematikus WMS térkép Pythonból:

```python
from erdoterkep_client import NebihGeoServerClient

client = NebihGeoServerClient()
bbox = client.eov_bbox_to_web_mercator((749957, 319441), (750289, 318868))
raster = client.get_thematic_map("uzemmod", bbox=bbox)
client.save_bytes(raster, "uzemmod.png")
```

## Beépített rétegek

Fontosabb kulcsok:

- `erdoreszletek` -> `KUL_RESZLET_VW`
- `erdotagok` -> `KUL_TAG`
- `szabad_erdok` -> `SZRE_VW`
- `korzetek` -> `MV_KORZETEK`
- `helysegek` -> `MV_HELYSEGEK`
- `nyilvanos_erdoterv` -> `NYILVANOS_ERDOTERVI_ADATOK`

Tematikák:

- `tulajdonforma`
- `elsodleges_rendeltetes`
- `uzemmod`
- `vedettseg`
- `natura2000`
- `tuzveszely`
- `talajtipus`
- `klima`

## EOV koordináták

Az EOV helper metódusok a webes Erdőtérképben használt proj4 definíciót követik:

```text
+proj=somerc +lat_0=47.14439372222222 +lon_0=19.04857177777778
+k_0=0.99993 +x_0=650000 +y_0=200000 +ellps=GRS67
+towgs84=52.17,-71.82,-14.9,0,0,0,0 +units=m +no_defs
```

A metódusok bemeneti sorrendje a térképi gyakorlatban használt `EOV Y, EOV X`, vagyis keleti koordináta, északi koordináta:

```python
client.eov_to_web_mercator(eov_y=749957, eov_x=319441)
client.eov_bbox_to_web_mercator(
    upper_left=(749957, 319441),
    lower_right=(750289, 318868),
)
```

## Megjegyzések

- A WFS `bbox` szűrés a bboxot metsző objektumokat adja vissza, nem vágja le a geometriát a bbox határán.
- Az OpenStreetMap alaptérkép használatakor tartsd be az OSM tile usage policy-t.
- A NÉBIH szolgáltatás publikus, de nagy tömegű lekérdezés előtt érdemes saját cache-t és késleltetést használni.

## Licenc

MIT. Lásd: [LICENSE](LICENSE).
