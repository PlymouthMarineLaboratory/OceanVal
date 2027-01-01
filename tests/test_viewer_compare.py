"""The difference between two simulations' maps in the viewer (oceanval.viewer_compare), checked by xarray and numpy."""

import os

import numpy as np
import pytest
import xarray as xr
from viewer_simulations import fvcom_file, levels_file

from oceanval import viewer_catalogue
from oceanval.viewer_compare import Differences, Side, conversion


def grid_file(folder, step=1.0, lon=(-20, 10), lat=(40, 60), values=None, units="degC", name="sst", nan=True, more=(), **attrs):
    """A directory of one file of name (and each of more, the same again) on a regular grid, step apart, equal to
    values(lon, lat): 2 lon + lat unless given, missing in its south-west corner. Its missing value is NaN, or 1e20."""
    os.makedirs(folder, exist_ok=True)
    lons = np.arange(lon[0] + step / 2, lon[1], step)
    lats = np.arange(lat[0] + step / 2, lat[1], step)
    x, y = np.meshgrid(lons, lats)
    field = (values or (lambda a, b: 2 * a + b))(x, y).astype("float64")
    field[:2, :2] = np.nan
    ds = xr.Dataset(
        {key: (("time", "lat", "lon"), np.stack([field, field + 1]), {"units": units, **attrs}) for key in (name, *more)},
        coords={
            "time": ("time", [15.0, 45.0], {"units": "days since 1990-01-01", "calendar": "standard"}),
            "lat": ("lat", lats, {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", lons, {"units": "degrees_east", "standard_name": "longitude"}),
        },
    )
    fill = np.nan if nan else 1e20
    ds.to_netcdf(os.path.join(folder, "model.nc"), encoding={key: {"_FillValue": fill} for key in (name, *more)})
    return str(folder)


@pytest.fixture
def side():
    opened = []

    def make(folder, names=("sst",), step=0, level=0, missing=(), label="Run"):
        catalogue = viewer_catalogue.scan(folder, 0)
        catalogue.read_times()
        opened.append(catalogue)
        [stream] = [one["id"] for one in catalogue.streams if names[0] in one["variables"]]
        return Side(catalogue, stream, tuple(names), step, level, missing, label)

    yield make
    for catalogue in opened:
        catalogue.close()


@pytest.fixture
def differences():
    made = Differences()
    yield made
    made.close()


def weighted(data, box=None):
    """The mean and RMSD of a difference on a regular grid, by the cosine of the latitude."""
    if box is not None:
        west, east, south, north = box
        data = data.where((data.lon >= west) & (data.lon <= east) & (data.lat >= south) & (data.lat <= north))
    weights = np.cos(np.radians(data.lat))
    return float(data.weighted(weights).mean()), float(np.sqrt((data**2).weighted(weights).mean()))


def test_one_grid_is_not_regridded(tmp_path, side, differences):
    one = side(grid_file(tmp_path / "a"), label="A")
    two = side(grid_file(tmp_path / "b", values=lambda x, y: x), step=1, label="B")
    found = differences.get(one, two)
    assert found.note == ""
    # 2 lon + lat less (lon + 1), and nothing where neither has a value
    x, y = np.meshgrid(found.data.lon, found.data.lat)
    expected = np.where(np.isnan(found.data), np.nan, x + y - 1)
    assert int(np.isnan(found.data).sum()) == 4
    np.testing.assert_allclose(found.data, expected, atol=1e-4)
    # it is kept, and not worked out again
    assert differences.get(one, two) is found
    assert differences.get(two, one) is not found


@pytest.mark.parametrize("nan", [True, False])
def test_the_finer_goes_on_the_coarser_whichever_is_first(tmp_path, side, differences, nan):
    fine = side(grid_file(tmp_path / "fine", step=0.5, nan=nan), label="Fine")
    # the same area with longitudes of 0 to 360
    coarse = side(grid_file(tmp_path / "coarse", step=2, lon=(340, 370), values=lambda x, y: x - 360, nan=nan), label="Coarse")
    for first, second, sign in ((fine, coarse, 1), (coarse, fine, -1)):
        found = differences.get(first, second)
        assert found.note == (
            "Fine is regridded to Coarse's grid, the coarser of the two, by bilinear interpolation. "
            f"The difference is then {first.label} minus {second.label}. Each map is on its own grid."
        )
        assert found.data.shape == (10, 15)
        x, y = np.meshgrid(found.data.lon - 360, found.data.lat)
        there = np.isfinite(found.data.values)
        assert there.sum() > 130
        # a plane is regridded exactly by the bilinear method
        np.testing.assert_allclose(found.data.values[there], sign * (x + y)[there], atol=2e-3)


def test_grids_as_fine_as_each_other(tmp_path, side, differences):
    one = side(grid_file(tmp_path / "a", step=2), label="A")
    two = side(grid_file(tmp_path / "b", step=2, lon=(-19, 11)), label="B")
    # neither is called the coarser
    assert differences.get(one, two).note.startswith("B is regridded to A's grid by bilinear interpolation. ")


def test_cells_along_one_dimension_go_by_the_nearest(tmp_path, side, differences):
    os.makedirs(tmp_path / "cells")
    x, y = (one.ravel() for one in np.meshgrid(np.arange(-19.75, 10, 0.5), np.arange(40.25, 60, 0.5)))
    xr.Dataset(
        {"sst": (("time", "cell"), (x + y)[None], {"units": "degC", "coordinates": "lon lat"})},
        coords={"time": ("time", [15.0], {"units": "days since 1990-01-01"}),
                "lon": ("cell", x, {"units": "degrees_east", "standard_name": "longitude"}),
                "lat": ("cell", y, {"units": "degrees_north", "standard_name": "latitude"})},
    ).to_netcdf(tmp_path / "cells" / "model.nc")
    coarse = side(grid_file(tmp_path / "coarse", step=2), label="Coarse")
    found = differences.get(side(str(tmp_path / "cells"), label="Cells"), coarse)
    assert found.note.startswith("Cells is regridded to Coarse's grid, the coarser of the two, by the nearest cell. ")


def test_units_are_converted_to_the_firsts(tmp_path, side, differences):
    one = side(grid_file(tmp_path / "a", values=lambda x, y: 0 * x + 10), label="A")
    two = side(grid_file(tmp_path / "b", values=lambda x, y: 0 * x + 280.15, units="K", name="temp"), names=("temp",), label="B")
    np.testing.assert_allclose(np.nanmean(differences.get(one, two).data), 3, atol=1e-3)
    assert conversion(one.about, two.about, "B").note == "B is converted from K to degC."
    # units that say nothing are left alone, and those that cannot be converted are refused
    blank = conversion(dict(one.about, units=""), two.about, "B")
    assert blank.possible and not blank.changes and "are not known" in blank.note
    salt = side(grid_file(tmp_path / "c", units="mmol m-3", name="no3"), names=("no3",), label="C")
    with pytest.raises(ValueError, match="C is in mmol m-3, which cannot be converted to degC"):
        differences.get(one, salt)


def test_sums_and_missing_values(tmp_path, side, differences):
    one = side(grid_file(tmp_path / "a", values=lambda x, y: np.where(x > 0, 7.0, 1.0), more=("sst2",)),
               names=("sst", "sst2"), missing=((7, 7),))
    two = side(grid_file(tmp_path / "b", values=lambda x, y: 0 * x))
    data = differences.get(one, two).data
    assert np.isnan(data.where(data.lon > 0, drop=True)).all()
    west = data.where(data.lon < 0, drop=True)
    assert float(west.min()) == float(west.max()) == 2


@pytest.mark.parametrize("levels", [None, 1, 4])
def test_months_with_no_years(tmp_path, side, differences, levels):
    """CDO 2.6 knows no time in them: the month is the one asked for all the same, not every one of them, nor none."""
    from test_viewer_linked_point import dated

    folders = [dated(tmp_path / name, None, months=range(1, 13), offset=offset) for name, offset in (("a", 0), ("b", 2))]
    expected = []
    for folder in folders:
        path = os.path.join(folder, "model.nc")
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ds = ds.isel(lev=0, drop=True) if levels is None else ds.isel(lev=slice(levels))
        os.remove(path)
        ds.to_netcdf(path)
        expected.append(ds["thetao"])
    level = 0 if levels is None else levels - 1
    for step, other in ((2, 7), (0, 11)):
        found = differences.get(
            side(folders[0], names=("thetao",), step=step, level=level), side(folders[1], names=("thetao",), step=other, level=level)
        )
        one, two = (data.isel(month=at) for data, at in zip(expected, (step, other)))
        if levels is not None:
            one, two = one.isel(lev=level), two.isel(lev=level)
        assert found.data.shape == one.shape
        np.testing.assert_allclose(found.data, one - two, atol=1e-5)


def test_levels_written_bottom_first(tmp_path, side, differences):
    for name, height in (("up", "up"), ("down", "down")):
        os.makedirs(tmp_path / name)
        # (CDO 2.6 crashes on a depth that differs from cell to cell if its standard_name is "depth")
        levels_file(str(tmp_path / name / "model.nc"), height=height, depth_name="depth_below_geoid")
    # temp is 10 + the level's number: the surface is the last of one, and the first of the other
    up, down = side(str(tmp_path / "up"), names=("temp",), level=4), side(str(tmp_path / "down"), names=("temp",), level=0)
    found = differences.get(up, down)
    assert float(found.data.min()) == float(found.data.max()) == 4


def test_a_grid_without_coordinates_is_refused(tmp_path, side, differences):
    os.makedirs(tmp_path / "bare")
    xr.Dataset({"sst": (("time", "y", "x"), np.ones((1, 5, 6)), {"units": "degC"})},
               coords={"time": ("time", [15.0], {"units": "days since 1990-01-01"})}).to_netcdf(tmp_path / "bare" / "model.nc")
    with pytest.raises(ValueError, match="Bare's grid has no longitudes and latitudes"):
        differences.get(side(grid_file(tmp_path / "a")), side(str(tmp_path / "bare"), label="Bare"))


def test_fvcom_on_one_mesh_and_on_a_grid(tmp_path, side, differences):
    for name, offset in (("a", 0), ("b", 2.0)):
        os.makedirs(tmp_path / name)
        fvcom_file(str(tmp_path / name / "estuary.nc"), offset=offset)
    a, b = (side(str(tmp_path / name), names=("temp",), label=name) for name in ("a", "b"))
    found = differences.get(b, a)
    assert found.mesh is not None and found.data.dims == ("node",)
    np.testing.assert_allclose(found.data, 2, atol=1e-5)
    # on a grid whose cells are the mesh's nodes: temp is 10 + lon at the surface
    grid = side(grid_file(tmp_path / "grid", step=0.1, lon=(-5.55, -3.45), lat=(49.55, 51.45), values=lambda x, y: x, units="degrees_C"), label="grid")
    found = differences.get(a, grid)
    assert found.mesh is None
    assert found.note.startswith("a is regridded to grid's grid by the nearest node. The difference is then a minus grid. ")
    np.testing.assert_allclose(np.nanmin(found.data), 10, atol=1e-3)
    np.testing.assert_allclose(np.nanmax(found.data), 10, atol=1e-3)
    # nothing where there is no mesh: its north-east corner, and all round it
    assert np.isnan(found.data.sel(lon=-4.1, lat=50.9, method="nearest"))
    assert np.isfinite(found.data.sel(lon=-4.8, lat=50.4, method="nearest"))
