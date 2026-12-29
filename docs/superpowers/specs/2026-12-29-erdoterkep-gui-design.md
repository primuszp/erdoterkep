# Erdőtérkép – térképes letöltés GIS-elemzéshez

**Állapot** – Egyeztetésre kész terv, 2026. december 29. A felhasználó a helyi böngészős alkalmazást és az A jelű, állandó oldalsávos elrendezést választotta. Kérte minden attribútum megtartását és az igazolható hiányok pótlását. A többi döntés javaslat.

## Munkamenet

Az `erdoterkep-gui` parancs a saját gépen nyitja meg a magyar nyelvű felületet. A térkép bal oldalon nagyítható és mozgatható. A jobb oldali panelen a terület, rétegek, adatkiegészítés és mentés egymás alatt látszik. A letöltési összesítő mindig elérhető. Kis ablakban az oldalsáv a térkép alá kerül.

1. **Terület.** Magyarország nézetből nagyítás, majd téglalap rajzolása, mozgatása, átméretezése vagy törlése. A két sarok EOV Y, X sorrendben billentyűzetről is szerkeszthető. A térkép, a méterben mért oldalak és a hektárban megadott terület együtt frissülnek. A képernyőn húzott alakzat EOV tengelyekre igazított téglalappá alakul, ezt a végleges határt rajzoljuk vissza. A pontos kijelölést az EOV-koordináták tárolják.
2. **Rétegek.** A kereshető lista a meglévő katalógust használja. Elsőként Erdőrészletek és Erdőtagok, utána a többi csoport. Több réteg is kijelölhető. Külön kapcsoló szabályozza a térképi láthatóságot és az exportot. Az azonos WFS-forráshoz tartozó tematikus stílusok egy vektoros adatállományt és igény szerint külön WMS-képeket adnak. Csak képi rétegnél az attribútumexport letiltott, indoklással.
3. **Teljes adattartalom.** Az összes oszlop bekerül minden kiválasztott vektoros és táblázatos kimenetbe. A kereshető mezőlista csak betekintésre szolgál. Eredeti név, adattípus, ismert mértékegység, rövid DBF-név és kitöltöttség látszik, amint elérhető. A kód és a feloldott név külön oszlop. A hiányos és a végig üres mezők is megmaradnak.
4. **Előnézet.** A kijelölés befejezésekor rétegenkénti darabszám és a készülő fájlok listája jelenik meg. A végleges ellenőrzés külön mutatja a forrástalálatokat, a pontos kijelölésbe eső elemeket, a pótolt, bizonytalan és hiányzó értékeket. Módosításkor a korábbi előnézet érvényét veszti. Lassú vagy hibás válasz nem írhat felül újabb állapotot.
5. **Mentés.** Vektor, táblázat és térképkép együtt vagy külön kérhető. Alapjavaslat az EOV Shapefile, mellette GeoPackage választási lehetőséggel. Az alkalmazás egy ZIP-csomagot ad át a böngészőnek. Folyamatjelző mutatja az aktuális réteget és a feldolgozási lépést. A megszakítás leállítja a további lekéréseket és törli az ideiglenes fájlokat.

## Térbeli és forrásadatok

- Az EOV-téglalap sűrített pereméből képzett EPSG:3857 befoglalóval kérjük le a jelölteket. A kliens meglévő Erdőtérkép-transzformációjának inverzével EOV-ba vetítünk. Pontos geometriai metszésvizsgálat szűri ki a befoglaló többletét. A határt érintő objektumok teljes geometriával maradnak meg. A kivágás és a területarányos attribútumok külön későbbi igények.
- A WMS-előnézet a térkép tájékoztató háttere. A találatokat a WFS adatai határozzák meg. Érvénytelen vagy hiányzó geometria esetén külön hibajegyzék készül, a rekord nem tűnhet el észrevétlenül. A réteg nem jelölhető teljesnek, ha a térbeli besorolás bizonytalan.
- A WFS `DescribeFeatureType` adja az alapmezőket. Hozzájuk vesszük a válasz bármely rekordjában megjelenő további mezőket, az eredeti objektumazonosítót és a csomagon belüli kapcsolókulcsot. A rétegenként egyedi technikai kulcs neve ütközésmentes. Egy lekért adathalmaz szolgál minden kimenethez.
- A `resultType=hits` ugyanazt a területi és egyéb szűrést használja, mint a letöltés. A szerver által korlátozott vagy félbeszakadt eredmény soha nem kap „teljes” jelölést. Ellenőrzött, stabil rendezési kulccsal és tesztelt szerveroldali lapozással folytatható nagy lekérés. Ennek hiányában az első változat kisebb területet kér, ha az egy kérésből visszakapott rekordszám eltér a várt értéktől. Ismeretlen darabszám esetén nincs igazolt teljes export. Önkényes, 1000 soros csonkolás tilos.

**Ha a lekérés hiányos.** Alapértelmezésben nincs részleges mentés. A felület megnevezi a hibás réteget és felajánlja az újrapróbálást, kisebb téglalapot vagy a réteg kivételét. A sikeres rétegeket változatlan kijelölésnél nem kell ismét lekérni. Kivétel után az új összesítőből indítható a megmaradt teljes rétegek mentése. A forrásban lévő üres attribútum önmagában nem jelent hiányos lekérést és nem blokkolja az exportot.

## Ellenőrizhető hiánypótlás

Az **Ellenőrizhető hiányok pótlása** kapcsoló alapból aktív. Kikapcsolva csak az eredeti adatok és az export ellenőrzési metaadatai készülnek. A felhasználó a térinformatikai programban közvetlenül eléri a kiegészített értékeket.

| Eset | Művelet | Védelem |
|---|---|---|
| A forrásban van érték, az exportból hiányozna | A forrásérték visszaállítása, íróhiba javítása vagy hiba jelzése | Ez mentési hiba, nem becslés. |
| Hiányzó megnevezés ismert kód mellett | Azonos jelentésű, egyértelmű, ellenőrzött kódtár vagy NÉBIH-törzsadat alapján pótolható | Egyező kulcs és megfelelő időállapot szükséges. |
| Hiányzó numerikus terület | Azonos rekord egyértelműen hektárként jelölt `TERULET` szövegéből külön számos érték képezhető | A nyilvántartott érték pontosságát és az eredeti szöveget is megtartjuk. |
| Terület, kerület és elemzési számmezők | Teljes poligonból EOV-ban `AREA_HA` és `PERIM_M`, egyértelmű egységű forrásszövegből külön számmező | A mért és a nyilvántartott terület nem helyettesíti egymást. |
| Másik erdészeti réteg adata | Csak dokumentált mezőmegfeleltetés, azonos objektum, időállapot és egyértelmű kapcsolat alapján vehető át | Tervezett állapot nem írhatja át a jelenlegi adatot. |
| Többértelmű, nem alkalmazható vagy ismeretlen érték | Üresen marad, az ok rögzítésével | Nincs szomszédos poligonból átvett fafaj, talaj, üzemmód vagy védettség. |

Az eredeti oszlopok változatlanok. Amelyik mezőhöz van igazolt pótlás, ahhoz külön `<név>_KIT` elemzési oszlop készül az eredeti értékekkel és csak a hiányok helyén a pótlással. A névütközéseket és DBF-rövidítéseket a mezőjegyzék rögzíti. A nulla, hamis érték és az üres szöveg különbözik a nulltól. Alapesetben csak a null és a hiányzó kulcs pótolható. A kitöltés előtt és után is megmarad az ellenőrizhető állapot.

A `potlasok.csv` minden megvizsgált hiányra tartalmazza a réteget, kapcsolókulcsot, forrásmezőt, eredeti állapotot, új értéket, státuszt, módszert, egyezési kulcsot, forrást és időpontot. Az első változat konkrét szabályai a területszöveg értelmezése, a geometriai számítás és az erdészeti helységek `HEG_KOD` → `HEG_NEV` összerendelése. A település neve külön adat, a kódot is tartalmazó `HEG` szöveget nem írjuk át. A többi megfeleltetéshez előbb forrásellenőrzés kell.

## Fájlok és adatminőség

| Kimenet | Tartalom |
|---|---|
| Shapefile | Rétegenként SHP, SHX, DBF, PRJ, CPG és mezőnévjegyzék. Minden attribútum a DBF-be kerül. Egyedi, legfeljebb 10 karakteres rövid nevek, ellenőrzött UTF-8 bájthosszak és számpontosság. Az EOV vetülethez valódi WKT szükséges. |
| GeoPackage | Rétegenként külön állomány, eredeti hosszú mezőnevek, típusok, nullértékek és vetület. Elsődleges alternatíva, ha a DBF korlátba ütközik. |
| GeoJSON | WGS84 hosszúság, szélesség sorrendben, teljes attribútumkészlettel. |
| CSV vagy XLSX | Minden mező, egyező kapcsolókulcs, a típusok leírása a mezőjegyzékben. Szöveges azonosítóknál megőrzött vezető nullák. A táblázatkezelő ne futtasson képletet forrásadatból. |
| PNG | A pontos EOV-téglalapot lefedő NÉBIH WMS-kép, térbeli illesztéshez PGW és PRJ. A kép mellé kérhető vektor és táblázat. A kép önmagában nem tárol objektumonkénti oszlopokat. |

A vektoros SHP és GeoPackage célvetülete választható, alapból EOV. A PNG az első változatban mindig EOV. Közvetlen WMS 1.1.1 lekérés készül EPSG:23700 vetületben, EOV Y, X tengelyrenddel és a téglalap oldalarányával. A PGW a bal felső pixel közepét adja meg, negatív függőleges lépésközzel. A próbakérés 332 × 573 méteres területre 332 × 573 képpontos, nem üres PNG-t adott. Az illesztést külön referencia-összevetésnek kell igazolnia. Sikertelen lekérésnél a program nem helyettesíti a képet a nagyobb EPSG:3857 befoglalóval.

Minden csomaghoz tartozik egy `metadata.json` a forrás, réteg, lekérdezési idő, EOV-sarkok, lekérdezési befoglaló, vetületek, szűrés, darabszámok és ellenőrzési eredmények leírásával. A vektoros és táblázatos csomagokban külön rétegenkénti mezőjegyzék és kapcsolókulcsos, típushelyes eredeti JSON is lesz. A JSON megőrzi a null és az üres szöveg különbségét akkor is, ha a célformátum ezt nem tudja. A szervertől nem kapott metaadatot nem tüntetjük fel ismertként.

Export előtt DBF-szélesség, mezőszám, típus és geometria ellenőrzése. Export után visszaolvasás és összevetés a teljes rétegsémával, rekordokkal, értékekkel, vetülettel. Mezővesztés, számtorzulás vagy levágás esetén nem készül hibás SHP, a felület megnevezi az érintett adatot és felajánlja a GeoPackage-et. A DBF-ben összemosódó null és üres szöveg előre jelzett formátumkorlát, az eredeti értékek a kapcsolt JSON-ból visszaállíthatók.

## Megvalósítási irányok

A helyi böngészős változatot választotta a felhasználó. Az önálló asztali alkalmazás natív mentőablakot adna, de külön csomagolást igényelne. A megosztott webhely több felhasználót szolgálna ki, üzemeltetést és hozzáférés-kezelést igényelne. Az A elrendezésnél együtt látszanak a beállítások, a kipróbált B változatban a lépések közötti váltás elrejti a többi beállítást.

Javasolt felépítés a Python-csomag opcionális `gui` extrájával, helyi Flask-kiszolgálóval és csomagolt OpenLayers térképpel. Csak a helyi visszacsatolási címre figyel, véletlen porttal és munkamenetkulccsal. A szerver kizárólag ismert adatforrásokat és rétegeket hív, ideiglenes könyvtárban dolgozik, a böngészőnek ZIP-et küld. Az élő források és az alaptérkép hálózatot igényelnek. Az alaptérkép kikapcsolható.

- A `catalog.py` a rétegek, stílusok és képességek egyetlen forrása. A `client.py` közös kérésépítőt használ a darabszámhoz és az adatokhoz. Az új mezőleíró ugyanabból az XML-ből dolgozik, mint a geometriamező feloldása.
- A `projection.py` kezeli az oda-vissza transzformációt. Külön tesztelendő a helyi EOV-definíció és az exportált EPSG:23700 illeszkedése. Az adatkiegészítési szabályok és az exportellenőrzés a könyvtárba kerülnek, a felület csak a beállításokat továbbítja.
- A meglévő `export.py` íróit használjuk. Az exportfolyamatot közösen kell meghívni a kliensből, a parancssorból és a GUI-ból. A meglévő API alapértelmezett adattartalma nem változik. A GUI-függőségek nem kerülnek az alaptelepítésbe.

## Megvalósítási sorrend és elfogadás

1. **Lekérdezés és séma.** Darabszám, mezők, korlátok, vetület, pontos metszés. Teszteset a hiányos válasz, az azonos forrású tematika, az üres réteg és a befoglalót érintő, ténylegesen kívül eső objektum.
2. **GIS-export és pótlás.** Teljes mezőlista visszaolvasva, beleértve a végig üres és az egyező első tíz karakterű neveket. Teszteset a hosszú ékezetes érték, nulla, hamis, hiányzó kulcs, null, üres szöveg, kódütközés és egymásnak ellentmondó források. Az eredeti értékek ellenőrizhetők, minden pótlás naplózott.
3. **A nézet és ZIP.** Rajzolás, EOV-beírás és visszaállítás azonos eredménnyel. A kijelölés módosításakor nem marad régi darabszám. A táblázat és vektor ugyanazon rekordokból készül. A kizárólag képi rétegnél nincs hibás mezőígéret.
4. **Kiadás előtti próba.** Üres, kis és korlátozott lekérés. Megszakítás, időtúllépés és újrapróbálás. SHP és GeoPackage megnyitása GIS-ben, helyes vetület, objektumszám, ékezetek, azonosítók és attribútumok összevetése. A minimális Python-telepítés és a meglévő tesztek változatlanul működnek.

## Ellenőrzött minta és hivatkozások

A 2026. december 29-i borsodbótai próba EOV-sarkai (749957, 319441) és (750289, 318868). A NÉBIH-szerver a transzformált Web Mercator befoglalóra 8 erdőrészletet és 2 erdőtagot jelzett. A forrásrétegek 47 és 2 attribútumot adtak. Ezek változó mintaadatok, a pontos geometriai metszés darabszáma eltérhet. A jelenlegi mentő mind a 47 mezőt kiírta, de 19 mezőben legalább egy null üres szövegként jött vissza. A 16/C és a 16/NY1 WMS-lekérdezése nem adott további kitöltött adatot, a nyilvános tervréteg erre a területre üres volt. Ebből nem következik, hogy minden hiány pótolható.

A mezőlekérdezések forrása a [NÉBIH erdőrészlet-sémája](https://erdoterkep.nebih.gov.hu/geoserver/nebih/wfs?service=WFS&version=1.1.0&request=DescribeFeatureType&typeName=nebih%3AKUL_RESZLET_VW). A DBF-korlátokat a [GDAL Shapefile-leírása](https://gdal.org/en/stable/drivers/vector/shapefile.html), a GeoJSON koordinátasorrendjét az [RFC 7946 4. szakasza](https://www.rfc-editor.org/rfc/rfc7946.html#section-4) részletezi.
