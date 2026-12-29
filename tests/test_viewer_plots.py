"""The viewer's maps (oceanval.viewer_plots, ported from ncviewer's tests):
drawn as ncplot draws them, an image or a quadmesh, by the grid's own indices
where its longitudes and latitudes cannot place the cells."""

import re

import numpy as np
import pytest
import xarray as xr
from viewer_simulations import axes_visible, regular_file

from oceanval import viewer_catalogue as catalogue
from oceanval import viewer_plots as plotting


def _titles(item):
    """The text of each title a json_item's figures have."""
    return re.findall(r"'name': 'Title', 'id': '[a-z0-9]+', 'attributes': \{'text': '([^']*)'", str(item))


def _kinds(item):
    """The kinds of glyph a json_item draws (a quadmesh with 2-D coordinates
    is drawn as Patches, one with 1-D ones as Quads)."""
    names = set(re.findall(r"'name': '([A-Za-z]+)'", str(item)))
    found = names & {"Image"}
    if names & {"QuadMesh", "Patches", "Quad"}:
        found.add("QuadMesh")
    return found


@pytest.fixture
def simulation(viewer_simulation):
    return viewer_simulation


@pytest.fixture
def found(simulation):
    return catalogue.scan(simulation, 2)


def test_curvilinear_land_at_zero_is_drawn_on_longitudes_and_latitudes(found):
    # the land cells piled up at 0, 0 are left out (oceanval.viewer_grid), the rest drawn where they are
    data, _ = found.field(0, "votemper", 0, 0)
    item, notes, clim = plotting.map_plot(data, found.about(0, "votemper"), "votemper")
    assert "Image" in _kinds(item)
    assert not any("indices" in note for note in notes)
    assert any("regular" in note for note in notes)
    assert item["aspect"] is not None
    assert clim[0] < clim[1]


def test_cells_the_coordinates_cannot_place_are_drawn_by_index():
    # every cell with a value at 0, 0: nothing can be placed
    data = xr.DataArray(
        np.random.default_rng(0).random((8, 6)), dims=("y", "x"),
        coords={"lon": (("y", "x"), np.zeros((8, 6))), "lat": (("y", "x"), np.zeros((8, 6)))},
    )
    about = {"horizontal": ["y", "x"], "lon": "lon", "lat": "lat", "units": "K", "long_name": "t"}
    item, notes, clim = plotting.map_plot(data, about, "t")
    assert "Image" in _kinds(item)
    assert any("indices" in note for note in notes)
    assert item["aspect"] is None


def test_curvilinear_grid_is_an_image():
    y, x = np.meshgrid(np.arange(8), np.arange(6), indexing="ij")
    data = xr.DataArray(
        np.random.default_rng(0).random((8, 6)), dims=("y", "x"),
        coords={"lon": (("y", "x"), -10 + x + 0.1 * y), "lat": (("y", "x"), 50 + y + 0.1 * x)},
    )
    about = {"horizontal": ["y", "x"], "lon": "lon", "lat": "lat", "units": "K", "long_name": "t"}
    item, notes, clim = plotting.map_plot(data, about, "t")
    assert "indices" not in " ".join(notes)
    assert _kinds(item) == {"Image"}


def _on_2d(lons, lats, dims=("y", "x")):
    """Values, each its own, on a grid of 2-D longitudes and latitudes, and their about."""
    data = xr.DataArray(
        np.arange(lons.size, dtype="float64").reshape(lons.shape), dims=dims, name="t",
        coords={"nav_lon": (dims, lons), "nav_lat": (dims, lats)},
    )
    return data, {"horizontal": ["y", "x"], "lon": "nav_lon", "lat": "nav_lat", "units": "K", "long_name": "t"}


@pytest.mark.parametrize("southwards", [False, True])
@pytest.mark.parametrize("turned", [False, True])
def test_a_regular_grid_of_2d_coordinates_is_an_image_of_its_own_cells(southwards, turned):
    """NEMO's AMM7: 2-D longitudes and latitudes, in float32, of a regular grid."""
    lat = 40 + np.arange(30) / 15
    lons, lats = np.meshgrid(-19.9 + np.arange(20) / 9, lat[::-1] if southwards else lat)
    lons, lats = lons.astype("float32"), lats.astype("float32")
    data, about = _on_2d(lons.T, lats.T, ("x", "y")) if turned else _on_2d(lons, lats)
    layout = plotting._lay_out(data, about, "t")
    assert layout.kind == "image" and layout.notes == []
    assert sorted(layout.data.shape) == [20, 30]
    for row, column in ((0, 0), (7, 13), (29, 19), (29, 0)):
        x, y = float(lons[row, column]), float(lats[row, column])
        cell = layout.cells.at(x + 0.04, y - 0.02)
        assert cell == {"y": row, "x": column}
        shown = layout.data.sel({layout.x: x, layout.y: y}, method="nearest")
        assert float(shown) == float(data.isel(cell))
    assert _kinds(plotting.map_plot(data, about, "t")[0]) == {"Image"}


def _rotated():
    j, i = np.meshgrid(np.arange(30), np.arange(20), indexing="ij")
    return -10 + 0.1 * i + 0.03 * j, 50 + 0.07 * j - 0.02 * i


def _stretched():
    return np.meshgrid(-10 + 0.1 * np.arange(20), 50 + np.cumsum(np.linspace(0.05, 0.1, 30)))


@pytest.mark.parametrize("grid", [_rotated, _stretched])
def test_other_grids_of_2d_coordinates_are_images_of_their_cells_values(grid):
    lons, lats = grid()
    data, about = _on_2d(lons, lats)
    layout = plotting._lay_out(data, about, "t")
    assert layout.kind == "image"
    # every cell is there, and none has a value that is not a cell's
    shown = layout.data.values[np.isfinite(layout.data.values)]
    assert set(shown) == set(data.values.ravel())
    for row in range(0, 30, 7):
        for column in range(0, 20, 6):
            x, y = float(lons[row, column]), float(lats[row, column])
            assert layout.cells.at(x, y) == {"y": row, "x": column}
            assert float(layout.data.sel(lon=x, lat=y, method="nearest")) == float(data[row, column])
    assert _kinds(plotting.map_plot(data, about, "t")[0]) == {"Image"}


@pytest.mark.parametrize("cut", [{"x": slice(3, 4)}, {"y": slice(3, 4)}])
def test_a_section_of_2d_coordinates_one_cell_wide_is_drawn(cut):
    data, about = _on_2d(*_rotated())
    item, _, _ = plotting.map_plot(data.isel(cut), about, "t")
    assert "QuadMesh" in _kinds(item)


def test_regular_grid_is_an_image(tmp_path):
    regular_file(str(tmp_path / "r.nc"))
    found = catalogue.scan(str(tmp_path), 0)
    data, _ = found.field(0, "sst", 1)
    item, notes, clim = plotting.map_plot(data, found.about(0, "sst"), "sst")
    assert notes == []
    assert "Image" in _kinds(item)


def _regular(tmp_path):
    regular_file(str(tmp_path / "r.nc"))
    found = catalogue.scan(str(tmp_path), 0)
    data, _ = found.field(0, "sst", 1)
    return data, found.about(0, "sst"), "sst"


def _curvilinear(tmp_path):
    y, x = np.meshgrid(np.arange(8), np.arange(6), indexing="ij")
    data = xr.DataArray(
        np.random.default_rng(0).random((8, 6)), dims=("y", "x"),
        coords={"lon": (("y", "x"), -10 + x + 0.1 * y), "lat": (("y", "x"), 50 + y + 0.1 * x)},
    )
    return data, {"horizontal": ["y", "x"], "lon": "lon", "lat": "lat", "units": "K", "long_name": "t"}, "t"


def _by_index(tmp_path):
    data = xr.DataArray(
        np.ones((5, 4)), dims=("y", "x"),
        coords={"lon": (("y", "x"), np.full((5, 4), np.nan)), "lat": (("y", "x"), np.full((5, 4), np.nan))},
    )
    return data, {"horizontal": ["y", "x"], "lon": "lon", "lat": "lat", "units": "K", "long_name": "t"}, "t"


@pytest.mark.parametrize("make", [_regular, _curvilinear, _by_index], ids=["regular", "curvilinear", "indices"])
def test_a_map_has_no_title_colour_bar_label_or_axes(make, tmp_path):
    """The page says what the map is (variable, time, units), so the figure has
    nothing else: no title, nothing beside the colour bar (hvplot would name it
    after the variable), and no axis labels, numbers or ticks (both axes are
    there, not visible), whatever the kind of map."""
    data, about, name = make(tmp_path)
    item, _, _ = plotting.map_plot(data, about, name)
    assert _titles(item) == []
    assert name not in re.findall(r"'title': '([^']*)'", str(item))
    assert axes_visible(item) == ["False", "False"]


def _on_1d(lon, lat):
    """Values, each its own, on a grid of 1-D longitudes and latitudes, and their about."""
    data = xr.DataArray(
        np.arange(lat.size * lon.size, dtype="float64").reshape(lat.size, lon.size), dims=("lat", "lon"),
        coords={"lat": lat, "lon": lon}, name="v",
    )
    return data, {"horizontal": ["lat", "lon"], "lon": "lon", "lat": "lat", "units": "", "long_name": ""}


def _each_cell_is_where_it_is(data, layout, lon, lat):
    """Every cell of data is found at its own place on the map, and just inside its edges, and its pixels there have its value."""
    edges = [np.concatenate([axis[:1] - np.diff(axis[:2]) / 2, (axis[1:] + axis[:-1]) / 2, axis[-1:] + np.diff(axis[-2:]) / 2])
             for axis in (lat, lon)]
    for row in range(lat.size):
        for column in range(lon.size):
            for share in (0.05, 0.5, 0.95):
                y, x = (edge[at] + share * (edge[at + 1] - edge[at]) for edge, at in zip(edges, (row, column)))
                assert layout.cells.at(x, y) == {"lat": row, "lon": column}
                assert float(layout.data.sel(lon=x, lat=y, method="nearest")) == float(data[row, column])
            assert layout.cells.centre({"lat": row, "lon": column}) == (lon[column], lat[row])


@pytest.mark.parametrize("southwards", [False, True])
def test_unevenly_spaced_axes_are_an_image_of_the_cells(southwards):
    """A Mercator grid's latitudes: a mesh of them has a line round each cell."""
    lon, lat = np.arange(4.0), np.array([40, 41, 43, 47, 55.0])
    lat = lat[::-1] if southwards else lat
    data, about = _on_1d(lon, lat)
    assert _kinds(plotting.map_plot(data, about, "v")[0]) == {"Image"}
    _each_cell_is_where_it_is(data, plotting.spread(plotting._lay_out(data, about, "v")), lon, lat)


def test_axes_a_little_off_even_are_an_image_of_the_cells_themselves():
    """Even longitudes as a file rounds them (HYCOM's, CIOPS's): their steps differ by more than a thousandth, but no cell is out of place."""
    lon, lat = np.round(np.arange(0, 40, 0.08) * 8192) / 8192, 47 + np.arange(30) / 10
    assert plotting._uneven(lon)
    data, about = _on_1d(lon, lat)
    layout = plotting.spread(plotting._lay_out(data, about, "v"))
    assert layout.kind == "image" and layout.data.shape == data.shape and layout.notes == []
    assert np.abs(layout.data.lon.values - lon).max() < 0.001
    np.testing.assert_array_equal(layout.data.values, data.values)


def test_a_large_grid_a_little_off_even_is_finer_than_a_mesh_and_as_quick():
    """HYCOM's 19 million cells: sent as an image of as many pixels as a regular grid's, it took longer than its mesh had."""
    lon, lat = np.round(np.arange(0, 160, 0.08) * 8192) / 8192, np.arange(1500) / 20
    data, about = _on_1d(lon, lat)
    layout = plotting.spread(plotting._lay_out(data, about, "v"))
    assert layout.kind == "image" and plotting.MAX_QUADS < layout.data.size <= plotting.MAX_EVENED
    assert layout.cells.at(float(lon[1000]), float(lat[600])) == {"lat": 600, "lon": 1000}


def test_unevenly_spaced_axes_moved_to_another_longitude():
    lon, lat = np.arange(5.0, 360, 10), np.array([-40.0, -10, 0, 5, 40])
    data, about = _on_1d(lon, lat)
    layout = plotting.spread(plotting.moved_to(plotting._lay_out(data, about, "v"), 0))
    assert layout.kind == "image" and float(layout.data.lon.min()) > -180 and float(layout.data.lon.max()) < 180
    for x in (-175, -5, 5, 175):
        for row, y in enumerate(lat):
            assert layout.cells.at(x, y) == {"lat": row, "lon": int((x % 360 - 5) / 10)}
            assert float(layout.data.sel(lon=x, lat=y, method="nearest")) == float(data.isel(layout.cells.at(x, y)))


def _layered():
    """A grid whose last rows, of land, are folded back over its sea in layers, as a ROMS grid's can be: 2-D longitudes and
    latitudes, and values that are missing on land."""
    j, i = np.meshgrid(np.arange(60), np.arange(30), indexing="ij")
    lat = np.where(j < 20, j * 0.1, 1 + 0.45 * np.sin(j * 2.1))
    values = np.where(j < 20, 10.0 + j, np.nan)
    return i * 0.1 + 0.001 * j, lat + 0.002 * i, values


def test_land_folded_over_the_sea_leaves_no_gaps_in_it():
    from oceanval import viewer_cells, viewer_grid

    lons, lats, values = _layered()
    assert viewer_grid.fold_share(lons, lats) > viewer_grid.LAYERED
    raster = viewer_grid.Raster(lons, lats)
    assert raster.layered
    image = raster.image(values)
    x, y = np.meshgrid(raster.x_axis, raster.y_axis)
    sea = (x > 0.05) & (x < 2.85) & (y > 0.05) & (y < 1.85)
    assert np.isfinite(image[sea]).all()
    # and it is not spread past the cells there are
    assert not np.isfinite(image[(y > 2.15) | (y < -0.15)]).any()
    cells = viewer_cells.RasterCells(("y", "x"), raster, values)
    for row, column in np.argwhere(sea)[::37]:
        found = cells.at(raster.x_axis[column], raster.y_axis[row])
        assert values[found["y"], found["x"]] == image[row, column]
    # at another depth other cells have values
    deeper = np.where(lats > 1, values, np.nan)
    assert np.isfinite(raster.image(deeper)).sum() < 0.7 * np.isfinite(image).sum()


def test_a_mesh_much_finer_than_the_pixels_has_no_holes():
    """A coastal mesh: its cells near the coast are far smaller than a pixel, and long and thin, so a pixel's middle can be in none."""
    from oceanval import viewer_grid

    rng = np.random.default_rng(3)
    coarse = np.stack([part.ravel() for part in np.meshgrid(np.arange(0, 20, 0.5), np.arange(0, 20, 0.5))])
    fine = np.stack([rng.uniform(30, 31, 4000), rng.uniform(5, 6, 4000)])
    fine[1] = np.round(fine[1] * 6) / 6
    lon, lat = np.concatenate([coarse, fine], axis=1)
    raster = viewer_grid.Raster(lon, lat, max_side=200)
    image = raster.image(np.ones(lon.size))
    column = np.abs(lon[:, None] - raster.x_axis).argmin(axis=1)
    row = np.abs(lat[:, None] - raster.y_axis).argmin(axis=1)
    assert np.isfinite(image[row, column]).all()
    # what has no cells near it is still empty
    x, y = np.meshgrid(raster.x_axis, raster.y_axis)
    assert not np.isfinite(image[(x > 21) & (x < 29)]).any()


def _box(lat0, lat1, lon0, lon1, n=(11, 21)):
    lat, lon = np.linspace(lat0, lat1, n[0]), np.linspace(lon0, lon1, n[1])
    data = xr.DataArray(np.random.default_rng(0).random(n), dims=("lat", "lon"), coords={"lat": lat, "lon": lon})
    about = {"horizontal": ["lat", "lon"], "lon": "lon", "lat": "lat", "units": "", "long_name": ""}
    return data, about


@pytest.mark.parametrize("coast", [False, True])
def test_the_frame_keeps_distances_on_one_scale(coast):
    """A map's frame is as tall for its width as the area's north-south
    distance is for its east-west one: 10 degrees of latitude by 20 of
    longitude about 55N is nearly as tall as it is wide."""
    if coast and not plotting.has_cartopy():
        pytest.skip("cartopy is not installed")
    data, about = _box(50, 60, -10, 10)
    item, _, _ = plotting.map_plot(data, about, "v", coast=coast)
    # the image's cells reach half a cell past the outer points
    yspan, xspan = 10 + 1, 20 + 1
    assert item["aspect"] == pytest.approx(yspan / (xspan * np.cos(np.radians(55))), rel=1e-6)


def test_a_map_of_indices_fills_its_box():
    # longitudes and latitudes that place no cell: the map is of the grid's indices
    data = xr.DataArray(
        np.ones((5, 4)), dims=("y", "x"),
        coords={"lon": (("y", "x"), np.full((5, 4), np.nan)), "lat": (("y", "x"), np.full((5, 4), np.nan))},
    )
    about = {"horizontal": ["y", "x"], "lon": "lon", "lat": "lat", "units": "K", "long_name": "t"}
    item, _, _ = plotting.map_plot(data, about, "t")
    assert item["aspect"] is None


def test_frame_aspect():
    assert plotting.frame_aspect((0, 2), (0, 1), "metres") == 0.5
    assert plotting.frame_aspect((0, 2), (59, 61), "lonlat") == pytest.approx(2 / (2 * 0.5), rel=1e-3)
    assert plotting.frame_aspect((0, 2), (0, 1), None) is None
    assert plotting.frame_aspect((0, 0), (0, 1), "lonlat") is None


def test_colour_limits():
    assert plotting.colour_limits([-1, 3]) == ((-3, 3), True)
    # sea water at its coldest is below 0 enough to be told apart, and a few cells' rounding or a drying bank is not
    assert plotting.colour_limits([-1.8, 31]) == ((-31, 31), True)
    assert plotting.colour_limits([-4.6, 5500]) == ((-4.6, 5500), False)
    assert plotting.colour_limits([-3000, 1e-6]) == ((-3000, 1e-6), False)
    assert plotting.colour_limits([1, 3]) == ((1, 3), False)
    assert plotting.colour_limits([1, 3], vmin=0, vmax=10) == ((0, 10), False)
    assert plotting.colour_limits([np.nan, 2, 4]) == ((2, 4), False)
    low, high = plotting.colour_limits([2, 2])[0]
    assert low < 2 < high


def test_the_window_imports_no_plotting_library():
    """holoviews, hvplot and bokeh take seconds to import: they are imported
    with the first map, not with the window."""
    import subprocess
    import sys

    code = ("import sys, oceanval.app, oceanval.viewer_plots, oceanval.viewer_catalogue; "
            "print(sorted(n for n in ('holoviews', 'hvplot', 'bokeh') if n in sys.modules))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=300)
    assert done.stdout.strip().splitlines()[-1] == "[]", done.stderr


def test_every_map_has_its_coastline_drawn_over_it(monkeypatch):
    """The coastline is drawn over each map in its own axes (coastline_overlay), the
    next map's too: geoviews' coastline, once one map was drawn, refused the next."""
    if not plotting.has_cartopy():
        pytest.skip("cartopy is not installed")
    asked = []

    def coastline(x_range, y_range, scale):
        asked.append((x_range, y_range))
        return np.array([x_range[0], x_range[1]]), np.array([y_range[0], y_range[1]])

    monkeypatch.setattr(plotting, "natural_earth_coastline", coastline)
    image, about = _box(50, 60, -10, 10)
    j, i = np.meshgrid(np.arange(6), np.arange(8), indexing="ij")
    curvilinear = xr.DataArray(
        np.random.default_rng(1).random((6, 8)), dims=("y", "x"),
        coords={"lon": (("y", "x"), -5 + i * 0.5 + j * 0.1), "lat": (("y", "x"), 50 + j * 0.5)},
    )
    for data, about_it in ((image, about), (curvilinear, dict(about, horizontal=["y", "x"])), (image, about)):
        item, notes, _ = plotting.map_plot(data, about_it, "v", coast=True)
        assert "'MultiLine'" in str(item)
        assert not any("coast" in note.lower() for note in notes)
    # to the map's edges: an image's cells reach half a cell past its outer points
    assert asked[0] == ((-10.5, 10.5), (49.5, 60.5))


def test_a_thinned_map_says_every_nth_cell():
    assert [plotting._ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 101, 111)] == [
        "1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "101st", "111th"]
