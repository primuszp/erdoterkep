# Changelog

## Kiadás előtt

- A térképes letöltő rétegenként egyszerre legfeljebb négy vektoros vagy képi részt kér le. A térképen minden folyamatban lévő rész látható, az időbecslés figyelembe veszi a párhuzamos letöltést.

- Letöltés közben a térkép zölddel jelzi az aktuális réteg kész részeit, kék szaggatott kerettel a folyamatban lévő lekérést. Az oldalsávban a teljes csomag készültsége és a becsült hátralévő idő látható.

- A térképes letöltő a megszakadt lekéréseket automatikusan újrapróbálja. A mentett vektoros és képi részek az alkalmazás újraindítása után is felhasználhatók. A Frissítés törli az adott terület mentett részeit.

- A térképes letöltő automatikusan felosztja a nagy kijelöléseket. Ellenőrzi a NÉBIH teljes találatszámát, kiszűri az átfedő találatokat, és a térképképeket EOV szerint illeszti össze.

- Az opcionális `gui` csomag `erdoterkep-gui` parancsa helyi, magyar nyelvű térképes letöltőt indít. EOV-téglalap, kereshető rétegek, mezőlista és ellenőrzött ZIP-export érhető el.
- A térképes export minden forrásmezőt megőriz. Az igazolható pótlások és számított értékek külön oszlopokba és naplóba kerülnek. A képekhez EOV-illesztés készül.

- A CLI közös GeoJSON-válaszból készíti az exportot, a táblázatot és az ábrát. A `--both` figyelembe veszi a vektorformátumot, az ütköző kimeneti útvonalakat a program elutasítja.
- A WFS a térbeli és a CQL-szűrést egy feltételbe vonja össze. A geometriamező nevét a kliens rétegenként egyszer kéri le.
- Közös WMS-paraméterezés és stílusválasztás, helyes képpontok a térkép szélén, javított OSM-illesztés és JPEG-ábrázolás.
- A Shapefile megőrzi a geometria nélküli rekordokat is. Az üres találati lista exportálható.
- A kliens `with` blokkal használható. A GeoServer hibaüzeneteihez `ResponseFormatError`, a hiányzó extrákhoz `MissingDependencyError` tartozik.
- A csomag tartalmazza a `py.typed` jelölőt. Az alaptelepítés egyetlen közvetlen függősége továbbra is a `requests`.

## 0.3.0

Belső átalakítás, professzionálisabb Python API és karbantarthatóság érdekében. A magas szintű
használat (`from erdoterkep_client import NebihGeoServerClient`, minden meglévő kwarg-alapú
hívás) változatlan marad, de néhány pont **kompatibilitást törő** változás:

**Csomagszerkezet**
- Az egyetlen `erdoterkep_client.py` fájl helyett most `erdoterkep_client/` csomag, felelősség
  szerint szétválasztva (`catalog`, `projection`, `geojson_utils`, `export`, `tiles`, `plotting`,
  `models`, `client`, `cli`) — lásd a README "Csomagszerkezet" szakaszát.
- `python erdoterkep_client.py ...` helyett `python -m erdoterkep_client ...` (vagy a telepített
  `erdoterkep` parancs, ami változatlan).

**Kivétel-hierarchia (BREAKING, de visszafelé kompatibilis módon)**
- Új `ErdoterkepError` közös ősosztály, és alosztályai: `UnknownLayerError` (`+ KeyError`),
  `LayerCapabilityError` (`+ ValueError`), `ResponseFormatError` (`+ RuntimeError`). A régebbi
  `except ValueError`/`except RuntimeError`/`except KeyError` hívási helyek változatlanul
  működnek, mert ezek is azok.

**Csak kulcsszóval megadható argumentumok (BREAKING)**
- A `layer`/`bbox` (és hasonló, mindig megadott) argumentumok után minden más paraméter
  (`srs`, `vector`, `raster`, `max_features`, `style`, ...) mostantól csak kulcsszóval adható meg
  a `NebihGeoServerClient` metódusain (`get_features`, `get_vector`, `get_raster`, `get_map`,
  `query`, `query_eov`, `download_vector_data`, `identify`, `get_feature_info`, ...). Ez kizárja a
  korábbi "boolean trap" hibalehetőséget (pl. `query(layer, bbox, srs, None, False, True)` — melyik
  bool mit jelentett?). Minden README-példa már kwarggal hívott, ezeket nem érinti.

**Opcionális függőségek (BREAKING telepítéskor)**
- A `matplotlib`, `pyproj`, `pillow`, `openpyxl` mostantól tényleg opcionális extrák
  (`eov`, `plot`, `excel`), nem kötelező függőségek — a kód már korábban is lustán importálta
  őket barátságos hibaüzenettel, csak a `pyproject.toml` nem tükrözte ezt. `pip install .` most
  csak a `requests`-et telepíti; a korábbi teljes funkcionalitáshoz `pip install ".[all]"` kell.

**Egyéb**
- `functools.partialmethod`-dal DRY-osítva a katalógus-shortcut metódusok
  (`get_erdoreszletek`, `get_erdotagok`, `get_szabad_rendelkezesu_erdok`, `get_tuztilalom`,
  `get_reszlet_friss`, `get_tuzgyujtasi_terkep`) — egy sor metódusonként, nincs másolt-beillesztett
  szignatúra.
- `ErdoterkepResult` (BREAKING ha valaki közvetlenül példányosította `client=`-sel) már nem tart
  referenciát a klienshez; a mentés/plotolás önálló, hálózat nélküli függvényeket hív.
- `SUPPORTED_LAYERS` mostantól a `LAYER_CATALOG`-ból generálódik (nincs kézzel duplikált adat);
  `LayerInfo.key` sem duplikálható véletlenül a katalógus dict kulcsával.
- Holt kód eltávolítva (`_prepare_shapefile_columns`, amit semmi nem hívott).
- `requirements.txt` / `requirements-shp.txt` törölve — a `pyproject.toml` extra-jai (`eov`, `plot`, `excel`, `shp`, `gpkg`, `all`, `dev`) vették át a szerepüket.
- Magyar ékezetek javítva a `LAYER_CATALOG` címkéiben (pl. "Erdoreszletek" -> "Erdőrészletek").
- Tesztkészlet hozzáadva (`tests/`, `pytest`), a CI mostantól lintel (`ruff`) és tesztel is a
  fordítás-ellenőrzés és a CLI smoke test mellett.

## 0.2.0

- Felmértük az élő `erdoterkep.nebih.gov.hu` GeoServer szolgáltatásait: `KUL_TAG`, `SZRE_VW`, `MV_HELYSEGEK` és `NYILVANOS_KORZETEK` már nem szerepel a `GetCapabilities` válaszban, de a WFS/WMS lekérdezés rájuk továbbra is működik (megtartva a katalógusban).
- Új rétegek a katalógusban: napi tűzgyújtási tilalom (`napi_tuztilalom`, `tuz_cim`, `tuz_alcim`, `tuzgyujtas_terkep`), erdőkár részletek évenként (`erdokar_2021/2023/2024/2025`), erdészeti tájak (`erdeszeti_taj`), regionális erdőtervezési osztályok (`erdotervezesi_osztaly`), körzeti erdősültség (`korzet_erdosultseg`), frissen módosított erdőrészletek (`reszlet_friss`), 2020-as erdőraszter (`erdo_raszter_2020`).
- Új kényelmi metódusok: `get_tuztilalom`, `get_tuzgyujtasi_terkep`, `get_erdokar(year)`, `get_reszlet_friss`.
- README kiegészítve az új rétegek és stílusok listájával, valamint tűzvédelem/erdőkár példákkal.
- `LayerInfo` új `note` mezőt kapott a vektor/raszter kivételek indoklásához; a kliens most explicit `ValueError`-t dob (HTTP hívás nélkül), ha egy réteget olyan irányban kérdezel le (`get_features`/`get_map`/`get_feature_info`), amit az élő szerver nem támogat (`tuzgyujtas_terkep`: csak raszter, `reszlet_friss`: csak vektor, `erdo_raszter_2020`: csak raszter).
- A `--catalog` CLI kimenet mostantól soronként feltünteti a `vector=`/`raster=` támogatottságot és a kapcsolódó megjegyzést.

## 0.1.0

- Initial public-ready release.
- WFS vector downloads as GeoJSON, GML, Shapefile and optional GeoPackage.
- WMS raster downloads and GetFeatureInfo support.
- EOV to Web Mercator helpers using the Erdoterkep-compatible projection definition.
- Friendly layer catalog and EOV-first query helpers.
- CSV/XLSX table export and OSM basemap plotting.
