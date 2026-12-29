from io import BytesIO

import pytest

from erdoterkep_client import ErdoterkepResult, plotting, tiles

Image = pytest.importorskip("PIL.Image")
plt = pytest.importorskip("matplotlib.pyplot")


def test_combined_plot_uses_correct_extent_and_jpeg(tmp_path):
    stream = BytesIO()
    Image.new("RGB", (2, 2)).save(stream, "JPEG")
    result = ErdoterkepResult("test", (1, 2, 4, 8), vector={"features": []}, raster=stream.getvalue())
    out = tmp_path / "plots" / "combined.png"
    fig = result.plot(out)
    assert list(fig.axes[0].images[0].get_extent()) == [1, 4, 2, 8]
    assert all((ax.get_xlabel(), ax.get_ylabel()) == ("x", "y") for ax in fig.axes)
    assert out.stat().st_size
    plt.close(fig)


def test_osm_extent_order():
    fig = plotting.render_osm_basemap(Image.new("RGB", (2, 2)), (1, 2, 4, 8), (1, 2, 4, 8), [])
    assert list(fig.axes[0].images[0].get_extent()) == [1, 4, 2, 8]
    plt.close(fig)


def test_tile_mosaic(monkeypatch):
    from requests import Response, Session

    def get(url, timeout):
        stream = BytesIO()
        Image.new("RGB", (256, 256), "green").save(stream, "PNG")
        response = Response()
        response.status_code = 200
        response._content = stream.getvalue()
        return response

    with Session() as session:
        monkeypatch.setattr(session, "get", get)
        image, bbox = tiles.fetch_osm_mosaic(session, 5, (-1, -1, 1, 1), zoom=1)
    assert image.size == (512, 512)
    assert image.getpixel((300, 300)) == (0, 128, 0)
    assert bbox == pytest.approx((-20037508.34, -20037508.34, 20037508.34, 20037508.34))
