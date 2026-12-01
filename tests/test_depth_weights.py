"""gridded.depth_weights: the weights of a depth mean of gridded observations
(depth_mean, COPEPOD's 0-200 m), from the model's cell thickness."""
import os

import numpy as np
import pytest
import xarray as xr

from oceanval import gridded

# three levels: 0-8, 8-16 and 16-30 m
THICKNESS = np.array([8.0, 8.0, 14.0])
CENTRES = np.array([4.0, 12.0, 23.0])


def nemo_thickness(path, thickness=True):
    """A NEMO thickness file as CDO cuts one: its coordinates' cell bounds
    (nav_lon_bnds, y x nvertex) before thkcello."""
    lon, lat = np.meshgrid(np.arange(4.0), np.arange(3.0))
    variables = {
        "nav_lon_bnds": (("y", "x", "nvertex"), np.zeros((3, 4, 4))),
        "nav_lat_bnds": (("y", "x", "nvertex"), np.zeros((3, 4, 4))),
        "deptht_bnds": (("deptht", "bnds"), np.zeros((3, 2))),
    }
    if thickness:
        variables["thkcello"] = (
            ("time_counter", "deptht", "y", "x"),
            np.broadcast_to(THICKNESS[None, :, None, None], (1, 3, 3, 4)).copy(),
        )
    xr.Dataset(
        variables,
        coords={
            "nav_lon": (("y", "x"), lon, {"bounds": "nav_lon_bnds"}),
            "nav_lat": (("y", "x"), lat, {"bounds": "nav_lat_bnds"}),
            "deptht": ("deptht", CENTRES, {"bounds": "deptht_bnds"}),
            "time_counter": ("time_counter", [0.0]),
        },
    ).to_netcdf(path)
    return path


def test_the_depth_weights_are_of_the_thickness_not_its_cell_bounds(tmp_path):
    """The cell bounds were taken for the thickness, and CDO could not read
    the weights (y, x, nvertex) that made."""
    weights_path = gridded.depth_weights(nemo_thickness(str(tmp_path / "thickness.nc")), (10, 20))
    try:
        with xr.open_dataset(weights_path) as weights:
            assert weights.weight.dims == ("deptht", "y", "x")
            # 10-20 m: 6 m of the second level, 4 m of the third
            np.testing.assert_allclose(weights.weight.values[:, 0, 0], [0.0, 6.0, 4.0])
    finally:
        os.remove(weights_path)


def test_a_thickness_file_of_only_cell_bounds_is_refused(tmp_path):
    with pytest.raises(ValueError, match="no variable of cell thickness"):
        gridded.depth_weights(nemo_thickness(str(tmp_path / "bounds.nc"), thickness=False), (10, 20))
