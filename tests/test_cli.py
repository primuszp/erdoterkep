import json

import pytest

from erdoterkep_client import main, plotting, tiles


@pytest.mark.parametrize("both", [False, True])
def test_filtered_output_reused_for_plot_and_table(tmp_path, monkeypatch, requests_sent, both):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(tiles, "fetch_osm_mosaic", lambda *a, **kw: (None, None))
    overlays = []

    def render(basemap, basemap_extent, extent, layers, **kwargs):
        overlays.extend(layers)

    monkeypatch.setattr(plotting, "render_osm_basemap", render)
    args = [
        "--layer",
        "erdotagok",
        "--bbox",
        "0,0,1,1",
        "--cql-filter",
        "AREA>10",
        "--table-out",
        "table.csv",
        "--plot-out",
        "plot.png",
        "--osm-plot",
    ]
    main(args + (["--both"] if both else []))
    (query,) = [p for p in requests_sent if p.get("request") == "GetFeature"]
    assert "bbox" not in query
    assert query["CQL_FILTER"] == """BBOX("ALAKZAT",0.0,0.0,1.0,1.0,'EPSG:3857') AND (AREA>10)"""
    assert overlays == [("Erdőtagok", json.loads((tmp_path / "erdoterkep.geojson").read_text()))]
    assert "Béta" in (tmp_path / "table.csv").read_text(encoding="utf-8-sig")
    assert (tmp_path / "erdoterkep.png").exists() == both


def test_combined_download_honors_gml(tmp_path, requests_sent):
    out = tmp_path / "data.gml"
    main(["--both", "--bbox", "0,0,1,1", "--format", "gml3", "--out", str(out)])
    assert out.read_text() == "<FeatureCollection/>"
    assert out.with_suffix(".png").read_bytes().startswith(b"\x89PNG")
    assert len(requests_sent) == 2


def test_raster_uses_thematic_style(tmp_path, requests_sent):
    main(["--raster", "--layer", "uzemmod", "--bbox", "0,0,1,1", "--out", str(tmp_path / "map.png")])
    assert requests_sent[0]["STYLES"] == "ET_uzemmod"


@pytest.mark.parametrize(
    "args",
    [
        ["--raster"],
        ["--both", "--bbox", "0,0,1,1", "--out", "a.png"],
        ["--bbox", "0,0,nan,1"],
        ["--width", "0"],
        ["--plot-out", "map.png", "--osm-plot"],
    ],
)
def test_argument_errors_before_network(tmp_path, monkeypatch, requests_sent, args):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc:
        main(args)
    assert exc.value.code == 2
    assert not requests_sent


def test_reject_shapefile_sidecar_collision(tmp_path, monkeypatch, requests_sent):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit):
        main(["--format", "shp", "--out", "a.shp", "--table-out", "a.dbf"])
    assert not requests_sent
