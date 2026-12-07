"""Vertical calculations rest on thickness: z-level output's layers
(oceanval.z_levels), the depth mean of gridded observations on z-levels,
Analyze's water column on z-levels, and the depths of a transect's section
on output whose first level is the bottom (GETM's). The expected values are
worked out here by hand or with numpy, not by CDO."""
import numpy as np
import pytest
import xarray as xr

from oceanval import analysis, analysis_transects, gridded, z_levels
from oceanval.quiet_nc import nc

LEVELS = np.array([0.0, 10.0, 100.0])
# halfway between levels, the surface for the first, the last as thick as the gap above
TOPS = np.array([0.0, 5.0, 55.0])
BOTTOMS = np.array([5.0, 55.0, 145.0])
VALUES = np.array([1.0, 2.0, 10.0])


def z_level_file(path, values=VALUES, bounds=None, missing_at=None):
    """Two times of a 2x2 field on LEVELS, with or without level bounds; the
    level missing_at is missing in the cell (0, 0)."""
    data = np.broadcast_to(values[None, :, None, None], (2, 3, 2, 2)).copy()
    if missing_at is not None:
        data[:, missing_at, 0, 0] = np.nan
    attrs = {"positive": "down", "units": "m", "axis": "Z"}
    variables = {"t": (("time", "depth", "lat", "lon"), data)}
    if bounds is not None:
        attrs["bounds"] = "depth_bnds"
        variables["depth_bnds"] = (("depth", "bnds"), np.asarray(bounds, dtype="float64"))
    xr.Dataset(
        variables,
        coords={
            "time": ("time", [0.0, 1.0], {"units": "days since 2000-01-01", "calendar": "standard"}),
            "depth": ("depth", LEVELS, attrs),
            "lat": ("lat", [50.0, 51.0], {"units": "degrees_north"}),
            "lon": ("lon", [0.0, 1.0], {"units": "degrees_east"}),
        },
    ).to_netcdf(path)
    return str(path)


def values_of(ds):
    with xr.open_dataset(ds[0], decode_times=False) as data:
        return np.asarray(data[list(data.data_vars)[0]].values, dtype="float64").squeeze()


def test_the_layers_are_halfway_between_levels():
    tops, bottoms = z_levels.layer_bounds(LEVELS)
    np.testing.assert_allclose(tops, TOPS)
    np.testing.assert_allclose(bottoms, BOTTOMS)


@pytest.mark.parametrize("layer", ["mean", "integral"])
def test_the_water_column_of_levels_without_bounds_is_weighted_by_their_layers(tmp_path, layer):
    """CDO weights a file without level bounds equally: 4.33 instead of 6.93"""
    ds = nc.open_data(z_level_file(tmp_path / "z.nc"), checks=False)
    ds.run()
    analysis._reduce_column(ds, layer, analysis.Z_LEVEL)
    ds.run()
    thickness = BOTTOMS - TOPS
    expected = np.sum(VALUES * thickness)
    if layer == "mean":
        expected /= np.sum(thickness)
    np.testing.assert_allclose(values_of(ds), expected, rtol=1e-5)


def test_a_files_own_level_bounds_are_kept(tmp_path):
    bounds = [[0.0, 2.0], [2.0, 20.0], [20.0, 200.0]]
    ds = nc.open_data(z_level_file(tmp_path / "z.nc", bounds=bounds), checks=False)
    ds.run()
    analysis._reduce_column(ds, "mean", analysis.Z_LEVEL)
    ds.run()
    thickness = np.diff(np.asarray(bounds), axis=1)[:, 0]
    np.testing.assert_allclose(values_of(ds), np.sum(VALUES * thickness) / np.sum(thickness), rtol=1e-5)


def test_a_depth_mean_on_z_levels_counts_the_part_of_a_layer_inside_it(tmp_path):
    """0-30 m: all of the first layer (0-5 m) and 25 m of the second (5-55 m);
    where the second level is missing, the first alone"""
    ds = nc.open_data(z_level_file(tmp_path / "z.nc", missing_at=1), checks=False)
    ds.run()
    mean = gridded.mean_over_depths(ds, [0, 30], None)
    found = values_of(mean)
    if found.ndim == 3:
        found = found[0]
    expected = (VALUES[0] * 5 + VALUES[1] * 25) / 30
    np.testing.assert_allclose(found[1, 1], expected, rtol=1e-5)
    np.testing.assert_allclose(found[0, 0], VALUES[0], rtol=1e-5)


def test_a_depth_mean_on_z_levels_outside_the_levels_says_so(tmp_path):
    ds = nc.open_data(z_level_file(tmp_path / "z.nc"), checks=False)
    ds.run()
    with pytest.raises(ValueError, match="no levels between"):
        gridded.mean_over_depths(ds, [500, 600], None)


def test_the_cell_depths_of_upside_down_thickness_are_the_same_cells(tmp_path):
    thickness = np.array([[2.0, 3.0], [4.0, 5.0], [10.0, np.nan]])
    normal = analysis_transects.cell_depths(thickness)
    upside_down = analysis_transects.cell_depths(thickness[::-1], z_up=True)
    np.testing.assert_allclose(upside_down[::-1], normal, equal_nan=True)
    np.testing.assert_allclose(normal[:, 0], [1.0, 4.0, 11.0])


@pytest.mark.parametrize("positive, z_up", [("down", False), ("up", True)])
def test_the_direction_of_the_thickness_is_read(tmp_path, positive, z_up):
    path = tmp_path / "e3t.nc"
    xr.Dataset(
        {"e3t": (("depth", "lat", "lon"), np.ones((3, 2, 2)))},
        coords={"depth": ("depth", LEVELS, {"positive": positive}), "lat": [50.0, 51.0], "lon": [0.0, 1.0]},
    ).to_netcdf(path)
    assert analysis.thickness_is_z_up(str(path), []) is z_up
