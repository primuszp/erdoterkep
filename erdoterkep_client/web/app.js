"use strict";
const $ = (id) => document.getElementById(id);
function element(tag, text = "", classes = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = classes;
  return node;
}
function statusText(message, kind = "") {
  $("status").className = kind;
  $("status").textContent = message;
}
const number = (n) => n.toLocaleString("hu-HU", { maximumFractionDigits: 2 });
const normalize = (text) => text.toLowerCase().normalize("NFD").replace(/\p{M}/gu, "");

if (location.hash) {
  sessionStorage.setItem("key", location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
}
async function request(path, method = "GET", data) {
  const response = await fetch("/api/" + path, {
    method,
    headers: { "X-Erdoterkep": sessionStorage.getItem("key") || "", "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  if (response.status === 403) throw Error("Nyisd meg az indításkor kiírt teljes hivatkozást.");
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw Error(error.message || "A munkamenet megszakadt. Frissítsd az előnézetet.");
  }
  if (response.status === 204) return;
  return path.endsWith("/download") ? response.blob() : response.json();
}

function remainingTime(seconds) {
  if (seconds === null) return "Hátralévő idő becslése…";
  if (seconds === 0) return "Elkészült";
  const minutes = Math.floor(seconds / 60);
  const duration =
    minutes >= 60
      ? Math.floor(minutes / 60) + " óra " + (minutes % 60) + " perc"
      : (minutes ? minutes + " perc " : "") + (seconds % 60) + " mp";
  return "Kb. " + duration + " van hátra";
}

function downloadView(map) {
  function overlay(fill, color, width, lineDash) {
    const source = new ol.source.Vector({ wrapX: false });
    const style = new ol.style.Style({
      fill: new ol.style.Fill({ color: fill }),
      stroke: new ol.style.Stroke({ color, width, lineDash }),
    });
    map.addLayer(new ol.layer.Vector({ source, style, zIndex: 10 }));
    return source;
  }
  const completed = overlay("#00a66a66", "#006744", 1.5);
  const active = new ol.Feature();
  overlay("#2685ff55", "#064bb5", 3, [8, 4]).addFeature(active);
  let source = 0,
    drawn = 0;
  function highlight(bounds) {
    const geometry = active.getGeometry();
    $("working").hidden = !bounds;
    if (bounds && geometry && ol.extent.equals(bounds, geometry.getExtent())) return;
    if (bounds || geometry) active.setGeometry(bounds ? ol.geom.Polygon.fromExtent(bounds) : undefined);
  }
  function reset() {
    source = drawn = 0;
    completed.clear(true);
    highlight(null);
    $("transfer").hidden = $("tileLegend").hidden = true;
    $("guide").hidden = false;
  }
  function update(p) {
    if (p.source !== source || p.after !== drawn) completed.clear(true);
    source = p.source;
    drawn = p.after + p.completed.length;
    if (p.completed.length)
      completed.addFeatures(p.completed.map((b) => new ol.Feature(ol.geom.Polygon.fromExtent(b))));
    highlight(p.active);
    $("guide").hidden = !!source;
    $("tileLegend").hidden = !source;
    $("tileLayer").textContent = source + "/" + p.total + " · " + p.title;
    $("finished").textContent = number(drawn) + " kész rész";
    $("transfer").hidden = false;
    $("percent").textContent = "Összesen " + p.percent + "%";
    $("bar").value = p.percent;
    $("eta").textContent =
      p.percent === 99 && !p.active && p.eta_seconds === null
        ? "Véglegesítés…"
        : remainingTime(p.eta_seconds);
  }
  function pause() {
    highlight(null);
    $("eta").textContent = "Szünetel";
  }
  return { reset, update, pause, cursor: () => "?source=" + source + "&after=" + drawn };
}

function mapView(catalog, changed) {
  proj4.defs("EPSG:23700", catalog.projection);
  ol.proj.proj4.register(proj4);
  const projection = ol.proj.get("EPSG:23700");
  projection.setExtent([300000, -80000, 1030000, 480000]);
  const view = new ol.View({
    projection,
    center: [655000, 200000],
    resolution: 800,
    constrainOnlyCenter: true,
    enableRotation: false,
    minResolution: 0.1,
    maxResolution: 1800,
  });
  const base = new ol.layer.Tile({ source: new ol.source.OSM() });
  const map = new ol.Map({ target: "map", layers: [base], view });
  map.addControl(new ol.control.ScaleLine());
  map.getControls().forEach((c) => {
    if (c instanceof ol.control.Attribution) c.setCollapsible(false);
  });
  const overlays = new Map();
  const warnings = new Set();
  function warning(text, active) {
    if (active) warnings.add(text);
    else warnings.delete(text);
    $("mapWarning").hidden = !warnings.size;
    $("mapWarning").textContent = [...warnings].join(" ");
  }
  const osmWarning = "Az OSM-alaptérkép nem érhető el.";
  base.getSource().on("tileloaderror", () => warning(osmWarning, base.getVisible()));
  base.getSource().on("tileloadend", () => warning(osmWarning, false));
  $("basemap").onclick = () => {
    base.setVisible(!base.getVisible());
    $("basemap").setAttribute("aria-pressed", base.getVisible());
    warning(osmWarning, false);
  };
  function toggle(info) {
    const text = info.title + " – a térképkép nem érhető el.";
    if (overlays.has(info.key)) {
      map.removeLayer(overlays.get(info.key));
      overlays.delete(info.key);
      warning(text, false);
      return;
    }
    const source = new ol.source.ImageWMS({
      url: catalog.wms,
      ratio: 1,
      hidpi: false,
      params: {
        LAYERS: info.layer,
        STYLES: info.style,
        VERSION: "1.1.1",
        FORMAT: "image/png",
        TRANSPARENT: true,
      },
      attributions: "NÉBIH Erdőtérkép",
    });
    const overlay = new ol.layer.Image({ source, opacity: 0.76 });
    source.on("imageloaderror", () => warning(text, overlays.get(info.key) === overlay));
    source.on("imageloadend", () => warning(text, false));
    overlays.set(info.key, overlay);
    map.addLayer(overlay);
  }
  const orange = "#df6c13";
  let drawing = false;
  const extent = new ol.interaction.Extent({
    drag: true,
    condition: () => drawing,
    boxStyle: [
      new ol.style.Style({
        fill: new ol.style.Fill({ color: "rgba(246,151,35,.14)" }),
        stroke: new ol.style.Stroke({ color: "#fff", width: 5 }),
      }),
      new ol.style.Style({ stroke: new ol.style.Stroke({ color: orange, width: 2.5 }) }),
      new ol.style.Style({
        geometry: (f) => new ol.geom.MultiPoint(f.getGeometry().getCoordinates()[0]),
        image: new ol.style.Circle({
          radius: 5,
          fill: new ol.style.Fill({ color: "white" }),
          stroke: new ol.style.Stroke({ color: orange, width: 2 }),
        }),
      }),
    ],
  });
  map.addInteraction(extent);
  function mode(draw) {
    drawing = draw;
    $("map").classList.toggle("drawing", draw);
    $("draw").setAttribute("aria-pressed", draw);
    $("pan").setAttribute("aria-pressed", !draw);
    $("guide").textContent = draw
      ? "Húzással jelölj ki, a sarkokkal méretezz át, belül húzva mozgass."
      : extent.getExtent()
        ? "A kijelölés módosításához válaszd a Téglalap eszközt."
        : "Nagyíts a térképre, majd válaszd a Téglalap eszközt.";
  }
  $("pan").onclick = () => mode(false);
  $("draw").onclick = () => mode(true);
  map.on(
    "pointermove",
    (e) => ($("pointer").textContent = "Y " + number(e.coordinate[0]) + " · X " + number(e.coordinate[1])),
  );
  const inputs = ["left", "bottom", "right", "top"].map($);
  let dragging = false;
  map.on("pointerdown", () => {
    dragging = drawing;
  });
  window.addEventListener("pointerup", () => {
    if (dragging) {
      dragging = false;
      changed();
    }
  });
  window.addEventListener("pointercancel", () => {
    dragging = false;
    changed();
  });
  let pending = false;
  extent.on("extentchanged", (event) => {
    const b = event.extent;
    pending = false;
    inputs.forEach((input, i) => (input.value = b ? +b[i].toFixed(3) : ""));
    $("clear").disabled = !b;
    $("dimensions").textContent = b
      ? number(b[2] - b[0]) +
        " × " +
        number(b[3] - b[1]) +
        " m · " +
        number(ol.extent.getArea(b) / 10000) +
        " ha"
      : "Jelölj ki egy területet";
    mode(drawing);
    changed();
  });
  function fit(b) {
    view.fit(b, { padding: [80, 30, 155, 30], maxZoom: 22 });
  }
  function select(b) {
    extent.setExtent(b);
    mode(true);
    fit(b);
  }
  $("home").onclick = () => {
    mode(false);
    fit([415000, 41500, 940000, 365000]);
  };
  $("home").click();
  $("sample").onclick = () => {
    const parcels = catalog.layers.find((l) => l.key === "erdoreszletek");
    if (!overlays.has(parcels.key)) toggle(parcels);
    select([749957, 318868, 750289, 319441]);
  };
  $("clear").onclick = () => {
    extent.setExtent(null);
    mode(true);
  };
  $("coordinates").oninput = () => {
    pending = true;
    $("clear").disabled = false;
    changed();
  };
  $("coordinates").onsubmit = (e) => {
    e.preventDefault();
    const b = inputs.map((input) => Number(input.value.replace(/\s/g, "").replace(",", ".")));
    if (
      !b.every(Number.isFinite) ||
      b[0] >= b[2] ||
      b[1] >= b[3] ||
      !ol.extent.containsExtent(projection.getExtent(), b)
    ) {
      statusText(
        "Adj meg érvényes EOV-sarkokat. A bal felső pont legyen a jobb alsótól északnyugatra.",
        "error",
      );
      return;
    }
    select(b);
  };
  return {
    download: downloadView(map),
    pan: () => mode(false),
    select,
    toggle,
    visible: (k) => overlays.has(k),
    pending: () => pending,
    dragging: () => dragging,
    bbox: () => extent.getExtent()?.map((n) => +n.toFixed(3)),
  };
}

function start(catalog) {
  const layers = catalog.layers;
  const chosen = new Set(["erdoreszletek"]);
  const map = mapView(catalog, changed);
  const groups = {
    erdoreszlet: "Erdőrészletek és tagok",
    igazgatas: "Igazgatás",
    nyilvanos_tervezes: "Nyilvános tervezés",
    tematika: "Tematikus térképek",
    tuzvedelem: "Tűzvédelem",
    erdokar: "Erdőkárok",
    tajbeosztas: "Tájbeosztás",
    friss_adatok: "Friss adatok",
    raszter: "Raszter",
  };
  const dialog = $("dialog"),
    contents = $("contents"),
    filter = $("filter");
  let report,
    job,
    timer,
    version = 0;
  let mode = "preview";
  function entry(info, showCount = false) {
    const row = element("div", "", "entry row");
    const label = element("label", "", "row");
    const box = element("input");
    box.type = "checkbox";
    box.checked = chosen.has(info.key);
    box.onchange = () => {
      if (box.checked) chosen.add(info.key);
      else chosen.delete(info.key);
      changed();
    };
    label.append(box, info.title);
    const stats = showCount && chosen.has(info.key) && report?.layers.find((l) => l.layer === info.layer);
    if (!info.vector) label.append(element("small", "Csak kép"));
    else if (!info.raster) label.append(element("small", "Csak adat"));
    else if (stats) label.append(element("small", number(stats.count ?? stats.hits) + " db"));
    const eye = element("button", "", "eye");
    eye.disabled = !info.raster;
    eye.title = info.raster ? info.title + " megjelenítése a térképen" : "Ehhez a réteghez nincs térképkép.";
    eye.setAttribute("aria-label", eye.title);
    function icon() {
      const visible = map.visible(info.key);
      eye.setAttribute("aria-pressed", visible);
      eye.innerHTML = visible
        ? '<svg class="icon"><use href="#eye"/></svg>'
        : '<svg class="icon"><use href="#off"/></svg>';
    }
    icon();
    eye.onclick = () => {
      map.toggle(info);
      icon();
      renderLayers();
    };
    row.append(label, eye);
    return row;
  }
  function renderLayers() {
    const visible = layers.filter((l, i) => i < 2 || chosen.has(l.key) || map.visible(l.key));
    $("chosen").replaceChildren(...visible.map((l) => entry(l, true)));
  }
  function show(title, render, download = false) {
    $("confirm").disabled = false;
    $("heading").textContent = title;
    filter.value = "";
    filter.hidden = download;
    filter.oninput = () => {
      contents.replaceChildren();
      render(normalize(filter.value));
      if (!contents.childElementCount) contents.append(element("p", "Nincs találat."));
      contents.scrollTop = 0;
    };
    filter.oninput();
    $("confirm").textContent = download ? "ZIP letöltése" : "Kész";
    $("confirm").onclick = download ? save : () => dialog.close();
    dialog.showModal();
    if (!download) filter.focus();
  }
  $("close").onclick = () => dialog.close();
  $("pick").onclick = () =>
    show("Rétegek kiválasztása", (term) => {
      let group;
      for (const l of layers) {
        if (!normalize([l.title, l.layer, groups[l.group]].join(" ")).includes(term)) continue;
        if (l.group !== group) {
          group = l.group;
          contents.append(element("h3", groups[group] || group));
        }
        contents.append(entry(l));
        if (l.note) contents.append(element("p", l.note, "note"));
      }
    });
  function details(term) {
    for (const l of report.layers) {
      const fields = l.fields.filter((f) =>
        normalize([l.title, f.name, f.dbf, f.unit, f.type].join(" ")).includes(term),
      );
      if (!fields.length) continue;
      const title =
        l.title +
        " · " +
        number(l.hits) +
        " jelölt" +
        (l.count === undefined ? "" : " → " + number(l.count) + " objektum");
      contents.append(element("h3", title));
      contents.append(
        element(
          "p",
          l.source_fields +
            " forrásmező" +
            (l.join_key ? " · Kapcsolókulcs " + l.join_key : " · A kitöltöttség előkészítés után látható."),
          "note",
        ),
      );
      const table = element("table");
      function row(tag, values) {
        const tr = element("tr");
        for (const v of values) tr.append(element(tag, v));
        table.append(tr);
      }
      row("th", ["Mező", "Típus", "Egység", "DBF", "Kitöltve"]);
      for (const f of fields)
        row("td", [
          f.name,
          f.storage ? f.type + " → " + f.storage : f.type,
          f.unit || "–",
          f.dbf,
          f.populated === null ? "–" : f.populated + "/" + l.count,
        ]);
      contents.append(table);
    }
    const files = report.files.filter((f) => normalize(f).includes(term));
    if (files.length)
      contents.append(element("h3", "Fájlok a ZIP-ben"), element("p", files.join(" · "), "note"));
  }
  $("fields").onclick = () => show("Mezők és fájlok", details);
  function summary() {
    show(
      "Ellenőrzött csomag",
      () => {
        const reused = [...report.layers, ...report.images].reduce((n, l) => n + l.reused_tiles, 0);
        if (reused)
          contents.append(
            element("p", number(reused) + " korábban letöltött részt használtunk fel.", "muted"),
          );
        for (const l of report.layers) {
          contents.append(element("h3", l.title + " · " + number(l.count) + " objektum"));
          contents.append(
            element(
              "div",
              number(l.hits) +
                " jelöltből · " +
                l.source_fields +
                " eredeti mező · " +
                l.fields.length +
                " oszlop összesen",
            ),
          );
          if (l.tiles > 1)
            contents.append(
              element(
                "p",
                number(l.tiles) +
                  " rész egyesítve · " +
                  number(l.duplicates_removed) +
                  " ismételt találat kiszűrve",
                "note",
              ),
            );
          if (l.warning) contents.append(element("p", l.warning, "note"));
          if (report.enrich) {
            const s = l.summary;
            contents.append(
              element(
                "p",
                s.filled +
                  " pótolt · " +
                  s.derived +
                  " számított · " +
                  s.ambiguous +
                  " bizonytalan · " +
                  s.unknown +
                  " ismeretlen érték",
                "note",
              ),
            );
          }
        }
        for (const img of report.images)
          contents.append(
            element(
              "h3",
              img.file +
                " · " +
                img.width +
                " × " +
                img.height +
                " px · EOV" +
                (img.tiles > 1 ? " · " + img.tiles + " részből" : ""),
            ),
          );
        contents.append(element("p", $("formatNote").textContent, "note"));
        contents.append(
          element("h3", report.files.length + " fájl a ZIP-ben"),
          element("p", report.files.join(" · "), "note"),
        );
      },
      true,
    );
  }
  async function save() {
    const current = version;
    const active = () => current === version && dialog.open && $("confirm").onclick === save;
    $("confirm").disabled = true;
    try {
      const data = await request(job + "/download");
      if (!active()) return;
      const link = element("a");
      link.download = "erdoterkep.zip";
      link.href = URL.createObjectURL(data);
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      dialog.close();
      statusText("A ZIP-et átadtuk a böngészőnek.");
      request(job + "/complete", "POST")
        .then(loadPending)
        .catch(() => {});
    } catch (error) {
      if (!active()) return;
      dialog.close();
      statusText(error.message, "error");
    } finally {
      if (active()) $("confirm").disabled = false;
    }
  }

  $("formats").onclick = () => {
    $("outputs").focus({ preventScroll: true });
    $("outputs").scrollIntoView({ block: "nearest" });
  };
  let preferredCrs = $("srs").value;
  function options() {
    const selected = layers.filter((l) => chosen.has(l.key));
    const sources = selected.filter((l) => l.vector).map((l) => l.layer);
    const data = sources.length > 0;
    const imageOnly = selected.some((l) => !l.vector);
    const png = selected.some((l) => l.raster);
    $("vector").disabled = $("table").disabled = !data;
    $("raster").disabled = !png || imageOnly;
    if (imageOnly) $("raster").checked = true;
    const vector = data ? $("vector").value : "";
    const table = data ? $("table").value : "";
    $("srs").disabled = !vector || vector === "geojson";
    $("srs").value = vector === "geojson" ? "EPSG:4326" : preferredCrs;
    $("enrich").disabled = !vector && !table;
    const raster = png && $("raster").checked;
    const notes = [];
    if (vector === "shp")
      notes.push(
        "A DBF rövid mezőneveit a mezőjegyzék oldja fel. A null és az üres szöveg az eredeti JSON-ban különül el.",
      );
    if (vector === "geojson") notes.push("A GeoJSON mindig WGS 84 vetületű.");
    if (imageOnly || (!vector && !table && png))
      notes.push("A csak képként kért rétegekhez nem tartozik attribútumtábla.");
    if (new Set(sources).size < sources.length)
      notes.push("Az azonos forrású tematikák közös adatfájlt kapnak.");
    $("formatNote").textContent = notes.join(" ");
    const crs = $("srs").value === "EPSG:23700" ? "EOV" : $("srs").value;
    $("formats").textContent =
      [vector && vector.toUpperCase() + " · " + crs, table.toUpperCase(), raster && "PNG · EOV"]
        .filter(Boolean)
        .join(" + ") || "Formátum választása";
    return {
      bbox: map.bbox(),
      layers: [...chosen],
      vector,
      table,
      srs: $("srs").value,
      raster,
      enrich: !!(vector || table) && $("enrich").checked,
    };
  }

  let pending = [];
  async function loadPending() {
    try {
      pending = await request("pending");
      $("pending").replaceChildren(
        ...pending.map(({ plan, updated }, i) => {
          const date = new Date(updated * 1000).toLocaleString("hu-HU", {
            dateStyle: "short",
            timeStyle: "short",
          });
          const [left, bottom, right, top] = plan.bbox;
          const size = number(((right - left) * (top - bottom)) / 10000);
          const title = layers.find((l) => l.key === plan.layers[0]).title;
          return new Option(
            date +
              " · " +
              size +
              " ha · " +
              title +
              (plan.layers.length > 1 ? " + " + (plan.layers.length - 1) : ""),
            i,
          );
        }),
      );
      $("resumeBox").hidden = !pending.length;
    } catch (error) {
      statusText(error.message, "error");
    }
  }
  $("resume").onclick = () => {
    const { plan } = pending[$("pending").value];
    chosen.clear();
    plan.layers.forEach((key) => chosen.add(key));
    $("vector").value = plan.vector;
    $("table").value = plan.table;
    preferredCrs = plan.srs;
    $("enrich").checked = plan.enrich;
    $("raster").checked = plan.raster;
    map.select(plan.bbox);
    run(true);
  };

  function stop() {
    ++version;
    clearTimeout(timer);
    if (job) request(job, "DELETE").catch(() => {});
    job = null;
    $("cancel").hidden = true;
  }
  function changed() {
    stop();
    map.download.reset();
    report = null;
    mode = "preview";
    $("prepare").disabled = $("fields").disabled = $("refresh").disabled = true;
    $("prepare").textContent = "Csomag előkészítése";
    $("fields").textContent = "Mezők és fájlok";
    renderLayers();
    const plan = options();
    $("total").textContent = map.pending()
      ? "Módosított koordináták"
      : plan.bbox
        ? "Kijelölt terület"
        : "Nincs kijelölés";
    if (map.pending()) return statusText("Alkalmazd a beírt koordinátákat.");
    if (!plan.bbox) return statusText("Rajzolj téglalapot vagy írd be az EOV-sarkokat.");
    if (!chosen.size) return statusText("Válassz legalább egy réteget.");
    if (!plan.vector && !plan.table && !plan.raster) return statusText("Válassz kimeneti formátumot.");
    if (map.dragging()) return statusText("A kijelölés befejezésekor frissül.");
    statusText("Előnézet készül…", "busy");
    timer = setTimeout(() => run(false), 400);
  }
  async function run(prepare, refresh = false) {
    stop();
    if (prepare) {
      map.pan();
      map.download.reset();
      $("prepare").textContent = "Előkészítés…";
    }
    const current = version;
    const plan = options();
    mode = prepare ? "prepare" : "preview";
    $("prepare").disabled = $("refresh").disabled = true;
    $("cancel").hidden = false;
    statusText("Kapcsolódás…", "busy");
    try {
      const result = await request("jobs", "POST", { ...plan, prepare, refresh });
      const path = "jobs/" + result.id;
      if (current !== version) {
        request(path, "DELETE").catch(() => {});
        return;
      }
      job = path;
      while (current === version) {
        const state = await request(path + (prepare ? map.download.cursor() : ""));
        if (current !== version) return;
        if (state.progress) map.download.update(state.progress);
        if (state.state === "error") throw Error(state.message);
        if (state.state === "ready") {
          report = state.report;
          renderLayers();
          const count = report.layers.reduce((n, l) => n + (l.count ?? l.hits), 0);
          const fieldCount = report.layers.reduce((n, l) => n + l.fields.length, 0);
          $("total").textContent = report.layers.length
            ? number(count) + (prepare ? " objektum" : " jelölt")
            : "Térképkép";
          $("fields").disabled = false;
          $("fields").textContent =
            (fieldCount ? fieldCount + " mező · " : "") + report.files.length + " fájl megtekintése";
          $("refresh").disabled = $("prepare").disabled = false;
          $("cancel").hidden = true;
          mode = prepare ? "save" : "prepare";
          $("prepare").textContent = prepare ? "Összesítés és letöltés" : "Csomag előkészítése";
          statusText(
            prepare
              ? "A fájlok ellenőrzése sikerült."
              : report.split_images || report.layers.some((l) => l.split_planned)
                ? "A területet részenként töltjük le, majd rétegenként egyesítjük."
                : report.layers.length
                  ? "A pontos metszést az előkészítéskor ellenőrizzük."
                  : "A képekhez EOV-illesztés készül.",
          );
          if (refresh) loadPending();
          if (prepare) summary();
          return;
        }
        statusText(state.message + "…", "busy");
        await new Promise((resolve) => setTimeout(resolve, 350));
      }
    } catch (error) {
      if (current !== version) return;
      allowRetry();
      statusText(error.message, "error");
    }
  }
  function allowRetry() {
    $("cancel").hidden = true;
    $("refresh").disabled = $("prepare").disabled = false;
    $("prepare").textContent = mode === "prepare" ? "Letöltés folytatása" : "Újrapróbálás";
    if (mode === "prepare") {
      map.download.pause();
      loadPending();
    }
  }
  $("refresh").onclick = () => {
    changed();
    run(false, true);
  };
  $("prepare").onclick = () => (mode === "save" ? summary() : run(mode === "prepare"));
  $("cancel").onclick = () => {
    stop();
    allowRetry();
    statusText(
      mode === "prepare"
        ? "Szünetel. A már letöltött részek megmaradnak."
        : "Az előnézet lekérése megszakadt.",
    );
  };
  for (const id of ["vector", "table", "enrich", "raster"]) $(id).onchange = changed;
  $("srs").onchange = () => {
    preferredCrs = $("srs").value;
    changed();
  };
  changed();
  loadPending();
}
request("catalog")
  .then(start)
  .catch((error) => statusText(error.message, "error"));
