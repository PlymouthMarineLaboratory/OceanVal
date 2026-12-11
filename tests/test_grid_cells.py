"""Matching casts with the model's nearest water column by the index of its cell
(oceanval.grid_cells): the cell chosen is CDO's remapnn's, the values at the
observed depths are match_points', and a stratification matchup made this way
(with the model's top and bottom cells, and the water depth EN4's profiles are
thinned by, from the same columns) is the one match_points and the whole grid's
fields made, on s-levels and z-levels, and whichever way up the model's levels
are written (GETM's way too)."""

import subprocess

import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import en4, grid_cells, strat_match

from strat_model import CASTS, LATS, LONS, _casts, _s_levels, _z_levels


# places inside, beside and far outside the small model, on land and at sea, and exactly between
# two cells (as EN4's often are, e.g. 160.875 W between quarter-degree cells), which CDO decides
PLACES = [
    (-5.0, 50.0), (-4.92, 50.13), (-5.04, 50.0), (-5.2, 50.0), (-6.0, 50.0), (10.0, 0.0), (-4.7, 50.0), (-4.75, 50.25),
    (-4.95, 50.1), (-4.85, 50.25), (-4.95, 50.05),
]


def _numbered(path, curvilinear=False):
    """A file on the small model's grid whose value in each cell is its index
    (from 0, as CDO numbers the cells), regular or curvilinear."""
    lon, lat = np.meshgrid(np.array(LONS), np.array(LATS))
    index = np.arange(lon.size, dtype="float64").reshape(lon.shape)
    if curvilinear:
        # each row a little east of the one before, so the grid is not regular
        lon = lon + 0.02 * np.arange(len(LATS))[:, None]
        ds = xr.Dataset(
            {"cell": (("y", "x"), index, {"coordinates": "nav_lat nav_lon"})},
            coords={
                "nav_lon": (("y", "x"), lon, {"units": "degrees_east", "standard_name": "longitude"}),
                "nav_lat": (("y", "x"), lat, {"units": "degrees_north", "standard_name": "latitude"}),
            },
        )
    else:
        ds = xr.Dataset(
            {"cell": (("lat", "lon"), index)},
            coords={"lon": ("lon", LONS, {"units": "degrees_east"}), "lat": ("lat", LATS, {"units": "degrees_north"})},
        )
    ds.to_netcdf(path)
    return path


@pytest.mark.parametrize("curvilinear", [False, True])
def test_the_cell_chosen_is_the_one_cdos_remapnn_takes(tmp_path, curvilinear):
    path = _numbered(tmp_path / "cells.nc", curvilinear)
    grid_file = tmp_path / "places.txt"
    grid_file.write_text(
        f"gridtype = unstructured\ngridsize = {len(PLACES)}\n"
        f"xvals = {' '.join(str(x) for x, _ in PLACES)}\nyvals = {' '.join(str(y) for _, y in PLACES)}\n"
    )
    subprocess.run(["cdo", "-s", f"-remapnn,{grid_file}", str(path), str(tmp_path / "nn.nc")], check=True)
    with xr.open_dataset(tmp_path / "nn.nc") as ds:
        expected = ds.cell.values.ravel().astype(int)
    grid = grid_cells.Grid(str(path), "cell")
    try:
        found = grid.nearest([x for x, _ in PLACES], [y for _, y in PLACES])
    finally:
        grid.close()
    # every place has a cell, as remapnn gives one, however far outside the grid
    assert found.tolist() == expected.tolist()


def test_a_mask_keeps_the_cells_asked_for_in_their_order(tmp_path):
    path = _numbered(tmp_path / "cells.nc", curvilinear=True)
    grid = grid_cells.Grid(str(path), "cell")
    try:
        mask = grid.mask(np.array([9, 2, 5]))
        subprocess.run(["cdo", "-s", f"-reducegrid,{mask},nobounds", str(path), str(tmp_path / "kept.nc")], check=True)
        with xr.open_dataset(tmp_path / "kept.nc") as ds:
            assert ds.cell.values.ravel().tolist() == [2.0, 5.0, 9.0]
    finally:
        grid.close()
    # and the files made are gone
    assert not grid_cells.os.path.exists(grid.folder)


def test_a_grid_cdo_cannot_read_is_not_supported(tmp_path):
    with pytest.raises(grid_cells.Unsupported):
        grid_cells.Grid(str(tmp_path / "none.nc"), "cell")


def test_the_first_columns_are_cut_from_files_with_times_and_without(tmp_path):
    _s_levels(tmp_path / "sim")
    path = next((tmp_path / "sim").rglob("*.nc"))
    with xr.open_dataset(path) as ds:
        ds = ds.load()
    # a thickness file of its own, without times
    static = tmp_path / "thickness.nc"
    ds[["e3t"]].isel(time_counter=0, drop=True).to_netcdf(static)
    cells = [(i, j) for i, j, _ in CASTS]
    lon = np.array([LONS[i] for i, _ in cells])
    lat = np.array([LATS[j] for _, j in cells])

    found, values, levels, others = grid_cells.first_columns(
        str(path), ["votemper", "vosaline"], lon, lat, more=[str(static)]
    )
    assert found.tolist() == [j * len(LONS) + i for i, j in cells]
    assert levels.tolist() == ds.deptht.values.tolist()
    for name, got in [("votemper", values["votemper"]), ("vosaline", values["vosaline"]), ("e3t", others[0])]:
        expected = np.array([ds[name].isel(time_counter=0).values[:, j, i] for i, j in cells])
        np.testing.assert_array_equal(got, expected)

    # what is done to the model before it is read, as inverting its levels
    _, values, levels, _ = grid_cells.first_columns(
        str(path), ["votemper"], lon, lat, setup=lambda x: x.cdo_command("-invertlev")
    )
    expected = np.array([ds.votemper.isel(time_counter=0).values[::-1, j, i] for i, j in cells])
    np.testing.assert_array_equal(values["votemper"], expected)

    # another file on another grid is not cut at the same cells
    other = tmp_path / "other.nc"
    ds[["e3t"]].isel(time_counter=0, drop=True).assign_coords(lon=ds.lon + 1).to_netcdf(other)
    with pytest.raises(grid_cells.Unsupported, match="another grid"):
        grid_cells.first_columns(str(path), ["votemper"], lon, lat, more=[str(other)])


class TestInterpolation:
    """The values at the observed depths, as match_points gave them (nctoolkit's interp, max_extrap=0)"""

    @staticmethod
    def _as_match_points(depths, values, wanted):
        from nctoolkit.mp_matchups import interp

        return np.array([
            float(np.asarray(interp(list(d), v, [w], max_extrap=0)).ravel()[0]) for d, v, w in zip(depths, values, wanted)
        ])

    def test_between_levels_it_is_linear(self):
        depths = np.array([[1.0, 3.0, 7.0, 15.0]] * 5)
        values = np.array([[10.0, 8.0, 4.0, 2.0]] * 5, dtype="float32")
        wanted = np.array([1.0, 2.0, 3.0, 11.0, 15.0])
        found = grid_cells.interpolate(depths, values, wanted)
        np.testing.assert_allclose(found, [10.0, 9.0, 8.0, 3.0, 2.0])
        np.testing.assert_array_equal(found, self._as_match_points(depths, values, wanted))

    def test_outside_the_levels_and_beside_a_missing_one_it_is_missing(self):
        depths = np.array([[1.0, 3.0, 7.0, 15.0]] * 4)
        values = np.array([[10.0, 8.0, np.nan, np.nan]] * 4)
        found = grid_cells.interpolate(depths, values, np.array([0.5, 16.0, 5.0, 2.0]))
        assert np.isnan(found[:3]).all() and found[3] == pytest.approx(9.0)

    def test_levels_without_a_depth_are_the_sea_bed(self):
        # land under the sea bed: no depth, and no value
        depths = np.array([[1.0, 3.0, np.nan, np.nan]] * 2)
        values = np.array([[10.0, 8.0, np.nan, np.nan]] * 2)
        found = grid_cells.interpolate(depths, values, np.array([3.0, 4.0]))
        assert found[0] == pytest.approx(8.0) and np.isnan(found[1])

    def test_it_is_what_match_points_gave(self):
        rng = np.random.default_rng(0)
        n, levels = 300, 12
        depths = np.sort(rng.uniform(0, 200, (n, levels)), axis=1)
        values = rng.normal(10, 3, (n, levels)).astype("float32")
        # the deepest levels of some columns are under the sea bed
        bed = rng.integers(2, levels + 1, n)
        values[np.arange(levels)[None, :] >= bed[:, None]] = np.nan
        wanted = rng.uniform(-5, 210, n)
        wanted[:20] = depths[:20, 3]
        np.testing.assert_allclose(
            grid_cells.interpolate(depths, values, wanted), self._as_match_points(depths, values, wanted),
            rtol=1e-12, equal_nan=True,
        )


# a stratification matchup made by the index of the cells and by match_points


def _upside_down(sim):
    """The model's file written first level at the bottom, on heights (positive up)."""
    path = next(sim.rglob("*.nc"))
    with xr.open_dataset(path) as ds:
        ds = ds.load()
    ds = ds.isel(deptht=slice(None, None, -1))
    ds = ds.assign_coords(deptht=-ds.deptht.values)
    ds.deptht.attrs.update(units="m", positive="up")
    return path, ds


def _write(path, ds):
    path.unlink()
    ds.to_netcdf(path, encoding={x: {"_FillValue": 1e20} for x in ds.data_vars})


def _getm_like(sim):
    """As GETM writes it: first level at the bottom, on a vertical dimension with
    no coordinate variable, its heights a 4D coordinate named in the variables'
    coordinates attribute."""
    path, ds = _upside_down(sim)
    heights = ds.deptht.values
    ds = ds.drop_vars("deptht").rename({"deptht": "z"})
    shape = [ds.sizes[x] for x in ("time_counter", "z", "lat", "lon")]
    ds = ds.assign_coords(zct=(("time_counter", "z", "lat", "lon"), np.broadcast_to(heights[None, :, None, None], shape).copy()))
    ds.zct.attrs.update(axis="Z", positive="up", standard_name="height_above_mean_sea_level", units="m")
    for name in ("votemper", "vosaline", "e3t"):
        ds[name].encoding["coordinates"] = "zct"
    return path, ds


def _outputs(folder):
    path = folder / "stratification" / "EN4" / "EN4_all_stratification.csv"
    keys = ["lon", "lat", "year", "month", "day"]
    profiles = pd.read_csv(strat_match.profile_path(str(path))).sort_values(keys + ["depth"]).reset_index(drop=True)
    casts = pd.read_csv(strat_match.casts_path(str(path))).sort_values(keys).reset_index(drop=True)
    measures = pd.read_csv(path).sort_values(keys + ["measure"]).reset_index(drop=True)
    return profiles, casts, measures


# the places the model's water depth is asked at, for thinning EN4's profiles: the casts' and PLACES
ASKED = np.array([(LONS[i], LATS[j]) for i, j, _ in CASTS] + PLACES)


def _run(sim_dir, out_dir, observations, monkeypatch, thickness, water):
    """An EN4 stratification matchup of observations: the model's water depth
    at ASKED, as the thinning asks for it, goes in water."""

    def download(recipe, start, end, lon, lat, **more):
        if more.get("water_depth") is not None:
            water.append(more["water_depth"](ASKED[:, 0], ASKED[:, 1]))
        return observations.copy()

    monkeypatch.setattr(en4, "download_point_data", download)
    oceanval.reset()
    try:
        oceanval.add_point_comparison(
            name="stratification", model_variable="votemper", salinity_variable="vosaline",
            recipe={"stratification": "en4"}, start=2012, end=2012,
        )
        oceanval.matchup(
            sim_dir=str(sim_dir), start=2012, end=2012, ask=False, cores=1, out_dir=str(out_dir),
            thickness=thickness,
        )
    finally:
        oceanval.reset()
    return out_dir / "oceanval_matchups" / "point" / "all"


# what each way prints when the casts' columns cannot be cut out
FALLBACKS = ["by remapping", "from the whole grid"]


@pytest.fixture(scope="module")
def matchups(tmp_path_factory):
    """Stratification matchups of the s-level model (written right way up, upside
    down and as GETM writes it) and the z-level one, each by the cells' index
    and the casts' columns, and by match_points and the whole grid's fields;
    the water depths asked for, and what each printed."""
    root = tmp_path_factory.mktemp("grid_cells")
    made = {}
    for name in ("s_levels", "upside_down", "getm", "z_levels"):
        for how in ("index", "remap"):
            sim = root / name / how / "sim"
            if name == "z_levels":
                levels, wet = _z_levels(sim)
                top = lambda i, j: levels[0]
                bottom = lambda i, j: levels[wet[:, j, i]].max()
                thickness = "z_level"
            else:
                centres = _s_levels(sim)
                top = lambda i, j: centres[0, j, i]
                bottom = lambda i, j: centres[4, j, i]
                thickness = "e3t"
                if name != "s_levels":
                    _write(*(_upside_down(sim) if name == "upside_down" else _getm_like(sim)))

            observations = _casts(top, bottom)[en4.COLUMNS]
            water = []
            with pytest.MonkeyPatch.context() as monkeypatch:
                printed = []
                monkeypatch.setattr("builtins.print", lambda *a, **k: printed.append(" ".join(str(x) for x in a)))
                if how == "remap":
                    def refuse(*args, **kwargs):
                        raise grid_cells.Unsupported("refused here")

                    monkeypatch.setattr(grid_cells, "Cut", refuse)
                    monkeypatch.setattr(grid_cells, "first_columns", refuse)
                folder = _run(sim, root / name / how / "out", observations, monkeypatch, thickness, water)
            made[(name, how)] = (_outputs(folder), water, printed)
    return made


@pytest.mark.parametrize("name", ["s_levels", "upside_down", "getm", "z_levels"])
def test_the_cells_index_gives_the_matchup_match_points_gave(matchups, name):
    (index, water, printed), (remap, water_remap, printed_remap) = matchups[(name, "index")], matchups[(name, "remap")]
    # it was matched by the index and the casts' columns, and the other by match_points and the whole grid
    assert not any(x in line for line in printed for x in FALLBACKS)
    assert any("by remapping (refused here)" in x for x in printed_remap)
    assert any("cells at the casts are found from the whole grid (refused here)" in x for x in printed_remap)
    assert any("water depth at the profiles is found from the whole grid (refused here)" in x for x in printed_remap)
    for found, expected in zip(index, remap):
        assert len(found) == len(expected) > 0
        pd.testing.assert_frame_equal(found, expected, check_exact=False, rtol=1e-6)
    # the water depths EN4's profiles are thinned by: the same, missing at the same places (land)
    assert len(water) == len(water_remap) == 1
    assert np.isnan(water[0]).any() and np.isfinite(water[0]).any()
    np.testing.assert_allclose(water[0], water_remap[0], rtol=1e-6, equal_nan=True)


@pytest.mark.parametrize("name", ["upside_down", "getm"])
def test_it_is_the_same_whichever_way_up_the_levels_are_written(matchups, name):
    for found, expected in zip(matchups[(name, "index")][0], matchups[("s_levels", "index")][0]):
        pd.testing.assert_frame_equal(found, expected, check_exact=False, rtol=1e-6)
    np.testing.assert_allclose(
        matchups[(name, "index")][1][0], matchups[("s_levels", "index")][1][0], rtol=1e-6, equal_nan=True
    )
