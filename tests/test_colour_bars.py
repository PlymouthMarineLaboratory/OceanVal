"""The colour bars on the right of the validation report's maps (oceanval.colour_bars): 80% as tall
as their maps, centred on them, their titles on their right reading from top to bottom."""

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pytest

from oceanval.colour_bars import BARS_CODE, bars_right, wrap_title


@pytest.fixture(autouse=True)
def closed():
    yield
    plt.close("all")


def _bar(fig):
    return [ax for ax in fig.axes if getattr(ax, "_colorbar", None) is not None][0]


def _share(fig, cax):
    """The bar's height and middle, as shares of its parents' drawn height and their middle."""
    boxes = [ax.get_position(original=False) for ax in cax._colorbar_info["parents"]]
    low, high = min(box.y0 for box in boxes), max(box.y1 for box in boxes)
    bar = cax.get_position()
    return bar.height / (high - low), (bar.y0 + bar.y1) / 2, (low + high) / 2


def _shared_bar(label="Nitrate concentration (mmol m$^{-3}$)"):
    # as nctoolkit's panel_plot: maps that keep their shape in a constrained layout, one bar for both
    fig, axes = plt.subplots(1, 2, figsize=(8, 5), layout="constrained")
    for ax in axes:
        mesh = ax.pcolormesh(np.random.default_rng(1).random((10, 20)))
        ax.set_aspect("equal")
    bar = fig.colorbar(mesh, ax=axes, shrink=0.8)
    bar.ax.set_ylabel(label)
    return fig


def _single_bar(label="Model bias (mmol m$^{-3}$)"):
    # as nctoolkit's pub_plot: a bar as tall as the map's axes
    fig = plt.figure(figsize=(6, 4))
    ax = plt.subplot(1, 1, 1)
    mesh = ax.pcolormesh(np.random.default_rng(2).random((10, 30)))
    ax.set_aspect("equal")
    bar = plt.colorbar(mesh, fraction=0.046 * 4 / 6, pad=0.04)
    bar.ax.set_ylabel(label)
    return fig


@pytest.mark.parametrize("make", [_shared_bar, _single_bar])
def test_a_bar_on_the_right_is_80_percent_as_tall_as_its_maps_and_centred(make):
    fig = make()
    bars_right(fig)
    fig.canvas.draw()
    share, middle, maps_middle = _share(fig, _bar(fig))
    assert share == pytest.approx(0.8, abs=0.01)
    assert middle == pytest.approx(maps_middle, abs=0.005)


@pytest.mark.parametrize("make", [_shared_bar, _single_bar])
def test_the_title_is_on_the_right_reading_from_top_to_bottom(make):
    fig = make()
    bars_right(fig)
    fig.canvas.draw()
    cax = _bar(fig)
    label = cax.yaxis.label
    assert label.get_rotation() == 270
    renderer = fig.canvas.get_renderer()
    assert label.get_window_extent(renderer).x0 >= cax.get_window_extent(renderer).x1


def test_a_long_title_is_wrapped_along_the_maps_with_its_units_whole():
    fig = _shared_bar("Diffuse attenuation coefficient at 490 nm (m$^{-1}$)")
    bars_right(fig)
    text = _bar(fig).yaxis.label.get_text()
    assert "\n" in text
    assert text.split("\n")[-1].endswith("(m$^{-1}$)")
    assert " ".join(text.split()) == "Diffuse attenuation coefficient at 490 nm (m$^{-1}$)"


def test_doing_it_twice_changes_nothing():
    fig = _shared_bar()
    bars_right(fig)
    cax = _bar(fig)
    first, text = list(cax.get_position().bounds), cax.yaxis.label.get_text()
    bars_right(fig)
    assert list(cax.get_position().bounds) == first
    assert cax.yaxis.label.get_text() == text


def test_a_bar_along_the_bottom_is_left_as_it_is():
    fig, ax = plt.subplots(figsize=(6, 4))
    mesh = ax.pcolormesh(np.random.default_rng(3).random((10, 10)))
    bar = fig.colorbar(mesh, ax=ax, location="bottom", shrink=0.6)
    bar.ax.set_xlabel("Correlation coefficient")
    before = list(bar.ax.get_position().bounds)
    bars_right(fig)
    assert list(bar.ax.get_position().bounds) == before
    assert bar.ax.xaxis.label.get_rotation() == 0


def test_a_figure_without_a_bar_is_left_as_it_is():
    fig, ax = plt.subplots(layout="constrained")
    ax.plot([1, 2, 3])
    bars_right(fig)
    assert fig.get_layout_engine() is not None


def test_wrap_title_counts_the_characters_shown():
    assert wrap_title("Nitrate concentration (mmol m$^{-3}$)", 40) == "Nitrate concentration (mmol m$^{-3}$)"
    assert wrap_title("Nitrate concentration (mmol m$^{-3}$)", 25) == "Nitrate concentration\n(mmol m$^{-3}$)"
    assert wrap_title("Sea-ice concentration", 12) == "Sea-ice\nconcentration"


def test_a_script_can_write_the_functions_out():
    namespace = {}
    exec(BARS_CODE, namespace)
    fig = _single_bar()
    namespace["bars_right"](fig)
    assert _bar(fig).yaxis.label.get_rotation() == 270


def test_nctoolkit_maps_get_the_bars_too(tmp_path):
    # nctoolkit's own figures, drawn once each: panel_plot's shared bar and pub_plot's
    xr = pytest.importorskip("xarray")
    pytest.importorskip("cartopy")
    from oceanval.quiet_nc import nc

    lon = np.arange(-179.0, 180.0, 4.0)
    lat = np.arange(-78.0, 80.0, 4.0)
    values = np.cos(np.radians(lat))[:, None] * np.ones(lon.size)[None, :]
    data = xr.Dataset(
        {"model": (("lat", "lon"), values), "observation": (("lat", "lon"), values * 0.9)},
        coords={"lon": lon, "lat": lat},
    )
    data.to_netcdf(tmp_path / "maps.nc")
    ds = nc.open_data(str(tmp_path / "maps.nc"), checks=False)
    nc.panel_plot({"Model": ds, "Observation": ds}, var=["model", "observation"], grid_labels=False,
                  legend="Nitrate concentration (mmol m$^{-3}$)")
    fig = plt.gcf()
    bars_right(fig)
    fig.canvas.draw()
    share, middle, maps_middle = _share(fig, _bar(fig))
    assert share == pytest.approx(0.8, abs=0.01) and middle == pytest.approx(maps_middle, abs=0.005)
    assert _bar(fig).yaxis.label.get_rotation() == 270
    plt.close("all")

    single = nc.open_data(str(tmp_path / "maps.nc"), checks=False)
    single.subset(variables="model")
    single.pub_plot(legend="Model bias (mmol m$^{-3}$)")
    fig = plt.gcf()
    bars_right(fig)
    fig.canvas.draw()
    share, middle, maps_middle = _share(fig, _bar(fig))
    assert share == pytest.approx(0.8, abs=0.01) and middle == pytest.approx(maps_middle, abs=0.005)
