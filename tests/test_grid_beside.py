"""Where a model's cells are when another file says so (oceanval.grid_beside), and what is said of a matchup that is not
made. The field in each file here is a known function of the true longitude and latitude, so a value put in the wrong place
is wrong."""

import contextlib
import os
import pickle
import shutil

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import extent, grid_beside, matchall, prompts
from oceanval.session import session_info

NX, NY = 34, 26


def places(shift=0.0):
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    return -20 + i + 0.1 * j + shift, 40 + j + 0.1 * i


def field(lon, lat):
    lon, lat = np.radians(lon), np.radians(lat)
    return 10 + 40 * np.sin(lat) + 30 * np.cos(lon) * np.cos(lat) + 20 * np.sin(lon) * np.cos(lat)


def output(path, dims=("y", "x"), nominal=False, coordinates=None, name="thetao", times=2, shift=0.0, land=None):
    """Model output that does not say where its cells are, but for nominal axes."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lon, lat = places(shift)
    values = field(lon, lat)
    if land is not None:
        values = np.where(land, 1e20, values)
    with netCDF4.Dataset(path, "w") as data:
        data.createDimension("time", None)
        for dim, size in zip(dims, (NY, NX)):
            data.createDimension(dim, size)
        time = data.createVariable("time", "f8", ("time",))
        time.setncatts({"units": "days since 2000-01-01", "calendar": "standard", "standard_name": "time", "axis": "T"})
        time[:] = 15 + 30.4 * np.arange(times)
        if nominal:
            for dim, axis, units in ((dims[1], lon[0] - 6, "degrees_east"), (dims[0], lat[:, 0] - 3, "degrees_north")):
                one = data.createVariable(dim, "f8", (dim,))
                one.setncatts({"units": units, "long_name": "h point nominal position"})
                one[:] = axis
        variable = data.createVariable(name, "f4", ("time", *dims), fill_value=1e20)
        variable.setncatts({"units": "degC", **({"coordinates": coordinates} if coordinates else {})})
        variable[:] = np.broadcast_to(values, (times, NY, NX))
    return str(path)


def grid(path, names=("nav_lon", "nav_lat"), dims=("y", "x"), shift=0.0, cut=0, missing=None, turned=False, more=()):
    """A grid file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lon, lat = places(shift)
    if missing is not None:
        lon, lat = (np.where(missing, np.nan, one) for one in (lon, lat))
    if turned:
        lon, lat = lon.T, lat.T
    lon, lat = lon[: lon.shape[0] - cut], lat[: lat.shape[0] - cut]
    with xr.Dataset() as data:
        for pair, by in ((names, 0.0), *more):
            data[pair[0]] = (dims, lon + by, {"units": "degrees_east"})
            data[pair[1]] = (dims, lat, {"units": "degrees_north"})
        data.to_netcdf(path)
    return str(path)


@pytest.fixture(autouse=True)
def afresh(monkeypatch, tmp_path):
    """Nothing kept from another test, and a folder of its own to match up in."""
    monkeypatch.chdir(tmp_path)
    for name, empty in (("_found", {}), ("_said", set()), ("_simulations", [])):
        monkeypatch.setattr(grid_beside, name, empty)
    oceanval.reset()
    session_info["end_messages"] = []
    yield
    oceanval.reset()
    session_info["end_messages"] = []


def found(path, name="thetao"):
    return extent.grid_beside_of(path, name)


def right(path, name="thetao"):
    """Whether the grid CDO is given puts every cell where it is."""
    file = extent.grid_file(path, name)
    if file is None:
        return False
    with xr.open_dataset(file) as data:
        lon, lat = (next(v.values for v in data.variables.values() if v.attrs.get("standard_name") == each)
                    for each in ("longitude", "latitude"))
    return np.allclose(lon, places()[0], atol=1e-3) and np.allclose(lat, places()[1], atol=1e-3)


class TestTheGridFileChosen:
    def test_one_on_dimensions_of_the_same_names(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc", ("glamt", "gphit"))
        assert found(model).path == beside
        assert right(model)

    def test_the_one_the_variable_names(self, tmp_path):
        # two pairs that differ, on the same dimensions: the coordinates attribute settles it
        model = output(tmp_path / "sim/out.nc", coordinates="tlon tlat")
        grid(tmp_path / "sim/grid.nc", ("lon", "lat"), shift=5, more=((("tlon", "tlat"), -5.0),))
        assert (found(model).lon, found(model).lat) == ("tlon", "tlat")
        assert right(model)

    def test_one_of_the_same_sizes_if_nothing_else_says(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/bathymetry.nc", dims=("gridY", "gridX"))
        assert right(model)

    def test_the_middles_of_a_file_with_every_point(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/mesh_mask.nc", ("glamu", "gphiu"), shift=0.5, more=((("glamt", "gphit"), -0.5),))
        assert found(model).lon == "glamt"
        assert right(model)

    def test_true_places_and_not_the_nominal_axes_of_the_output(self, tmp_path):
        model = output(tmp_path / "sim/out.nc", ("yh", "xh"), nominal=True)
        grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        assert right(model)
        assert extent.only_nominal(model, "thetao") is None

    def test_a_folder_above_up_to_the_simulations(self, tmp_path):
        model = output(tmp_path / "sim/2000/out.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        assert found(model) is None
        grid_beside.simulation(tmp_path / "sim")
        assert found(model).path == beside
        # and no further
        shutil.move(beside, tmp_path / "mesh_mask.nc")
        assert found(model) is None

    def test_files_that_agree_are_no_trouble(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/mesh_mask.nc")
        grid(tmp_path / "sim/coordinates.nc", ("glamt", "gphit"))
        assert right(model)

    def test_the_output_s_own_places_are_used_first(self, tmp_path):
        model = grid(tmp_path / "sim/out.nc")
        with xr.open_dataset(model) as data:
            data = data.load()
        data["thetao"] = (("y", "x"), field(*places()), {"coordinates": "nav_lon nav_lat"})
        data.to_netcdf(model)
        grid(tmp_path / "sim/mesh_mask.nc", ("glamt", "gphit"), shift=9)
        assert found(model) is None
        assert extent.grid_signature(model, "thetao") == ""

    def test_places_missing_over_land_are_worked_out(self, tmp_path):
        # CDO regrids wrongly from a grid with places missing
        missing = np.zeros((NY, NX), bool)
        missing[:9, :12] = True
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/mesh_mask.nc", missing=missing)
        with xr.open_dataset(extent.grid_file(model, "thetao")) as data:
            for name, true in zip(("longitude", "latitude"), places()):
                got = next(v.values for v in data.variables.values() if v.attrs.get("standard_name") == name)
                assert np.isfinite(got).all()
                assert np.allclose(got[~missing], true[~missing], atol=1e-3)
                assert np.abs(got - true).max() < 1


class TestRefused:
    def refused(self, path, match, name="thetao"):
        with pytest.raises(extent.NoPlaces, match=match) as error:
            extent.grid_file(path, name)
        return str(error.value)

    def test_the_wrong_size(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/mesh_mask.nc", cut=1)
        assert found(model) is None
        assert "in the same folder" in extent.no_places_reason(model, "thetao")

    def test_rows_and_columns_the_other_way_round(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/bathymetry.nc", dims=("a", "b"), turned=True)
        assert found(model) is None

    def test_several_that_differ(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        grid(tmp_path / "sim/mesh_mask.nc")
        grid(tmp_path / "sim/mesh_mask_old.nc", shift=2)
        text = self.refused(model, "do not agree")
        assert "mesh_mask.nc" in text and "mesh_mask_old.nc" in text

    def test_the_middles_for_a_velocity(self, tmp_path):
        model = output(tmp_path / "sim/ORCA_grid_U.nc", ("yh", "xq"), name="uo")
        grid(tmp_path / "sim/bathymetry.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        self.refused(model, "east edges", "uo")
        grid(tmp_path / "sim/ocean_static.nc", ("geolon_u", "geolat_u"), dims=("yh", "xq"))
        assert found(model, "uo").lon == "geolon_u"

    def test_nominal_axes_with_nothing_beside(self, tmp_path):
        model = output(tmp_path / "sim/out.nc", ("yh", "xh"), nominal=True)
        self.refused(model, "only nominal.*ocean_static.nc.*geolon.*same folder")
        # a file of the same sizes alone is not enough to go against the axes
        grid(tmp_path / "sim/bathymetry.nc", dims=("a", "b"))
        self.refused(model, "only nominal")
        # and one put there after is found
        grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        assert right(model)


class TestTheGridAMatchupWasMadeWith:
    def test_kept_by_the_places_and_not_the_file_s_date(self, tmp_path):
        model = output(tmp_path / "sim/out.nc")
        beside = grid(tmp_path / "sim/mesh_mask.nc")
        was = extent.grid_signature(model, "thetao")
        assert was.startswith("mesh_mask.nc|nav_lon|nav_lat|")
        assert "mesh_mask.nc" in extent.grid_text(was)
        os.utime(beside, (1, 1))
        assert extent.grid_signature(model, "thetao") == was
        grid(beside, shift=1)
        now = extent.grid_signature(model, "thetao")
        assert now != was
        with open("matchup_dict.pkl", "wb") as f:
            pickle.dump({"grid": was}, f)
        assert extent.grid_kept("matchup_dict.pkl", was)
        assert not extent.grid_kept("matchup_dict.pkl", now)
        # a matchup of before is not thrown away as the grid file has gone
        assert extent.grid_kept("matchup_dict.pkl", extent.NO_PLACES)

    def test_one_made_before_grids_were_kept(self):
        with open("matchup_dict.pkl", "wb") as f:
            pickle.dump({}, f)
        assert extent.grid_kept("matchup_dict.pkl", "")
        assert not extent.grid_kept("matchup_dict.pkl", "ocean_static.nc|geolon|geolat|abc")

    def test_that_the_cells_have_not_moved_is_looked_at_once(self, tmp_path, monkeypatch):
        """Looking takes minutes for a mesh of millions of cells, so what was found is kept with the matchup."""
        looked = []
        answer = {"cells": False}

        def cells(path, name):
            looked.append(path)
            if isinstance(answer["cells"], Exception):
                raise answer["cells"]
            return answer["cells"]

        monkeypatch.setattr(extent, "_cells_moved", cells)

        def kept():
            # as a run of its own finds it
            extent._have_moved.clear()
            extent._not_told.clear()
            return extent.grid_kept(str(stored), "", str(tmp_path / "out.nc"), "thetao")

        stored = tmp_path / "matchup_dict.pkl"
        before = {"time_shift": 3, "start": 2000}

        def write():
            stored.write_bytes(pickle.dumps(before))
            looked.clear()

        write()
        assert kept() and kept() and len(looked) == 1
        assert pickle.loads(stored.read_bytes()) == {**before, "grid": ""}
        assert os.listdir(tmp_path) == ["matchup_dict.pkl"]
        # one whose cells have moved is made again, and one that cannot be told is kept: neither is written down
        for answer["cells"], keep in ((True, False), (OSError("unreadable"), True)):
            write()
            assert kept() is keep and kept() is keep and len(looked) == 2
            assert pickle.loads(stored.read_bytes()) == before


def observations(folder, lon, lat, month=1, year=2000, value=None, name="obs.csv"):
    os.makedirs(folder, exist_ok=True)
    value = field(lon, lat) if value is None else value
    pd.DataFrame({"lon": lon, "lat": lat, "year": year, "month": month, "observation": value}).to_csv(
        os.path.join(folder, name), index=False
    )
    return str(folder)


# at the middles of some cells well inside the grid
AT = tuple(one[4:22:4, 4:30:5].ravel() for one in places())


def add(source, folder, name="temperature", **more):
    oceanval.add_point_comparison(name=name, source=source, model_variable="thetao", obs_path=folder, **more)


def match(sim="sim", cores=1, told=None, **more):
    arguments = {"start": 2000, "end": 2000, "ask": False, "n_dirs_down": 0, "point_time_res": ["year", "month"], **more}
    with prompts.told_by((told if told is not None else []).append):
        oceanval.matchup(sim_dir=str(sim), cores=cores, **arguments)


def table(source, name="temperature"):
    return pd.read_csv(f"oceanval_matchups/point/surface/{name}/{source}/{source}_surface_{name}.csv")


def said(told, source):
    """The states and the last reason told of a source's matchup."""
    news = [each for each in told if each["kind"] == "matchup" and f"|{source}|" in each["key"].lower()]
    return [each["state"] for each in news], news[-1].get("reason")


class TestMatchup:
    @pytest.mark.parametrize("nominal, cores", [(False, 1), (True, 2)])
    def test_points_at_the_true_places(self, tmp_path, nominal, cores):
        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=nominal)
        beside = grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        add("mine", observations("obs", *AT))
        match(cores=cores)
        got = table("mine")
        assert len(got) == AT[0].size
        assert np.allclose(got.model, got.observation, atol=0.05)
        assert any(beside in text for text in session_info["end_messages"])
        with open("oceanval_matchups/point/surface/temperature/mine/matchup_dict.pkl", "rb") as f:
            assert pickle.load(f)["grid"].startswith("ocean_static.nc|geolon")

    def test_made_again_when_the_grid_file_changes(self, tmp_path, capsys):
        output(tmp_path / "sim/out_2000.nc")
        grid(tmp_path / "sim/mesh_mask.nc", shift=3)
        add("mine", observations("obs", *AT))
        match(overwrite=False)
        assert not np.allclose(table("mine").model, table("mine").observation, atol=0.05)
        grid(tmp_path / "sim/mesh_mask.nc")
        match(overwrite=False)
        assert "cells in other places" in capsys.readouterr().out
        assert np.allclose(table("mine").model, table("mine").observation, atol=0.05)
        # and not again
        when = os.stat("oceanval_matchups/point/surface/temperature/mine/mine_surface_temperature.csv").st_mtime_ns
        match(overwrite=False)
        assert os.stat("oceanval_matchups/point/surface/temperature/mine/mine_surface_temperature.csv").st_mtime_ns == when


class TestWhyAPointMatchupIsNotMade:
    @pytest.mark.parametrize("nominal, words", [(False, "no longitudes and latitudes"), (True, "only nominal")])
    def test_no_places(self, tmp_path, nominal, words):
        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=nominal)
        add("mine", observations("obs", *AT))
        told = []
        with pytest.raises(ValueError, match=f"{words}.*same folder"):
            match(told=told)
        states, reason = said(told, "mine")
        assert states[-1] == "not_made" and words in reason
        assert any(text.startswith("No matchup was made for temperature (mine") for text in session_info["end_messages"])
        assert not os.path.exists("oceanval_matchups/point/surface/temperature/mine/mine_surface_temperature.csv")

    def model(self, tmp_path):
        output(tmp_path / "sim/out_2000.nc")
        grid(tmp_path / "sim/mesh_mask.nc")

    def test_nothing_to_match_is_said_and_is_no_error(self, tmp_path):
        self.model(tmp_path)
        add("mine", observations("obs", *AT, month=7))
        told = []
        match(told=told)
        states, reason = said(told, "mine")
        assert states[-1] == "not_made"
        assert "at a time the model has output for" in reason
        assert "month 7" in reason or "2000-07" in reason

    def test_a_good_one_is_kept_beside_one_that_fails(self, tmp_path):
        self.model(tmp_path)
        add("mine", observations("obs", *AT))
        add("faraway", observations("far", AT[0] + 150, AT[1]))
        told = []
        match(told=told)
        assert said(told, "mine")[0][-1] == "made"
        states, reason = said(told, "faraway")
        assert states[-1] == "not_made" and "outside its area" in reason
        finished = told[-1]
        assert finished["kind"] == "matchups_finished"
        assert any("faraway" in text and "outside its area" in text for text in finished["messages"])

    def test_one_that_raises_does_not_lose_the_others(self, tmp_path, monkeypatch):
        self.model(tmp_path)
        add("mine", observations("obs", *AT))
        add("broken", observations("bad", *AT))
        real = matchall.mm_match

        def some(ff, *arguments, **named):
            broken = any(getattr(each, "attrs", None) is not None and "observation" in getattr(each, "columns", [])
                         and np.allclose(each.observation, -1) for each in arguments)
            if broken:
                raise RuntimeError("the disk is on fire")
            return real(ff, *arguments, **named)

        observations("bad", *AT, value=np.full(AT[0].size, -1.0))
        monkeypatch.setattr(matchall, "mm_match", some)
        told = []
        match(told=told)
        assert said(told, "mine")[0][-1] == "made"
        assert "the disk is on fire" in said(told, "broken")[1]
        assert len(table("mine")) == AT[0].size

    def test_the_last_run_s_reasons_are_not_said_again(self, tmp_path):
        self.model(tmp_path)
        add("mine", observations("obs", *AT, month=7))
        match()
        assert any("No matchup was made" in text for text in session_info["end_messages"])
        observations("obs", *AT)
        match()
        assert not any("No matchup was made" in text for text in session_info["end_messages"])


class TestAnalyze:
    def test_a_station_is_read_at_its_true_place(self, tmp_path):
        from conftest import quietly

        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=True, times=12)
        grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        lon, lat = (float(one[12, 15]) for one in places())
        info = quietly(
            oceanval.analyze, sim_dir=str(tmp_path / "sim"), n_dirs_down=0, variables={"Temperature": "thetao"},
            stations={"here": (lon, lat)}, long_term={"Temperature": {"start": 2000, "end": 2000, "surface": True}},
            out_dir=str(tmp_path), view=False, cores=1,
        )
        assert "ocean_static.nc" in " ".join(info["grids"])
        series = [os.path.join(at, name) for at, _, names in os.walk(tmp_path / "oceanval_analysis")
                  for name in names if name.endswith("long_term.csv")]
        got = pd.read_csv(series[0])
        assert np.allclose(got[got.kind == "station"].value, field(lon, lat), atol=0.05)


class TestOtherGrids:
    def test_an_unstructured_mesh_says_so(self, tmp_path):
        """A mesh with its places, but not one a model file's cells can be told from as a grid of rows and columns."""
        os.makedirs(tmp_path / "sim")
        lon, lat = (one.ravel() for one in places())
        with netCDF4.Dataset(tmp_path / "sim/out_2000.nc", "w") as data:
            data.createDimension("time", None)
            data.createDimension("nod2", lon.size)
            time = data.createVariable("time", "f8", ("time",))
            time.setncatts({"units": "days since 2000-01-01", "calendar": "standard"})
            time[:] = [15, 45]
            variable = data.createVariable("thetao", "f4", ("time", "nod2"), fill_value=1e20)
            variable.units = "degC"
            variable[:] = np.broadcast_to(field(lon, lat), (2, lon.size))
        add("mine", observations("obs", *AT))
        told = []
        with pytest.raises(ValueError, match="No matchups were made"):
            match(told=told)
        assert "no longitudes and latitudes" in said(told, "mine")[1]

    def test_gridded_with_no_places_leaves_the_point_matchups(self, tmp_path):
        """And the other way round: gridded observations beside a variable whose cells cannot be placed."""
        output(tmp_path / "sim/a_2000.nc")
        grid(tmp_path / "sim/mesh_mask.nc")
        lon, lat = np.arange(-19, 12.0), np.arange(41, 65.0)
        xr.Dataset({"sst": (("time", "lat", "lon"), field(*np.meshgrid(lon, lat))[None].repeat(12, 0), {"units": "degC"})},
                   {"time": pd.date_range("2000-01-15", periods=12, freq="30D"),
                    "lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})},
                   ).to_netcdf(tmp_path / "obs.nc")
        oceanval.add_gridded_comparison(
            name="temperature", source="grid", model_variable="thetao", obs_path=str(tmp_path / "obs.nc"),
            obs_variable="sst", climatology=False, file_check=False,
        )
        add("mine", observations("obs", *AT))
        told = []
        match(told=told)
        assert said(told, "mine")[0][-1] == "made"
        assert said(told, "grid")[0][-1] == "made"
        with xr.open_dataset("oceanval_matchups/gridded/temperature/grid_temperature_surface.nc") as data:
            assert float(np.abs(data.model - data.observation).max()) < 0.3
        # the grid file gone, and made afresh: neither can be
        os.remove(tmp_path / "sim/mesh_mask.nc")
        shutil.rmtree("oceanval_matchups")
        told = []
        with pytest.raises(ValueError, match="cannot tell where the cells"):
            match(told=told)
        assert {said(told, each)[0][-1] for each in ("mine", "grid")} == {"not_made"}


class TestAnalyzeRefuses:
    @pytest.mark.parametrize("nominal, words", [(False, "Put it|put it in the same folder"), (True, "stations cannot be found")])
    def test_before_anything_is_worked_out(self, tmp_path, nominal, words):
        from conftest import quietly

        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=nominal, times=12)
        with pytest.warns(UserWarning) if nominal else contextlib.nullcontext():
            with pytest.raises(ValueError, match=words) as error:
                quietly(
                    oceanval.analyze, sim_dir=str(tmp_path / "sim"), n_dirs_down=0, variables={"Temperature": "thetao"},
                    stations={"here": (-5.0, 50.0)}, long_term={"Temperature": {"start": 2000, "end": 2000, "surface": True}},
                    out_dir=str(tmp_path), view=False, cores=1,
                )
        assert "thetao" in str(error.value) and "nctoolkit" not in str(error.value)


class TestDepths:
    def test_the_columns_of_casts_are_at_the_true_places(self, tmp_path):
        """Stratification and profiles take each cast's cell by its index (oceanval.grid_cells)."""
        from oceanval import grid_cells

        model = output(tmp_path / "sim/out.nc")
        with pytest.raises(grid_cells.Unsupported):
            grid_cells.Grid(model, "thetao")
        grid(tmp_path / "sim/mesh_mask.nc")
        cells = grid_cells.Grid(model, "thetao")
        try:
            # a cell's index, in rows
            want = (np.arange(NY * NX).reshape(NY, NX))[4:22:4, 4:30:5].ravel()
            assert cells.nearest(AT[0] + 0.1, AT[1] - 0.1).tolist() == want.tolist()
        finally:
            cells.close()

    def test_an_all_depths_matchup(self, tmp_path):
        model = output(tmp_path / "sim/out_2000.nc")
        grid(tmp_path / "sim/mesh_mask.nc")
        with xr.open_dataset(model, decode_times=False) as data:
            data = data.load()
        depths = np.array([5.0, 15.0, 30.0, 60.0])
        deep = data.thetao.expand_dims(depth=depths, axis=1) - 0.1 * xr.DataArray(depths, dims="depth")
        out = data.drop_vars("thetao").assign(thetao=deep.astype("f4").assign_attrs(units="degC"))
        out["depth"].attrs = {"units": "m", "positive": "down", "axis": "Z", "standard_name": "depth"}
        out.time.attrs = data.time.attrs
        out.to_netcdf(model, unlimited_dims="time")
        os.makedirs("obs")
        pd.concat([
            pd.DataFrame({"lon": AT[0], "lat": AT[1], "depth": depth, "year": 2000, "month": 1,
                          "observation": field(*AT) - 0.1 * depth}) for depth in (10.0, 25.0)
        ]).to_csv("obs/obs.csv", index=False)
        add("mine", "obs", vertical=True)
        match(thickness="z_level")
        got = pd.read_csv("oceanval_matchups/point/all/temperature/mine/mine_all_temperature.csv")
        assert len(got) == 2 * AT[0].size
        assert np.allclose(got.model, got.observation, atol=0.06)


def of_before(folder, change=None):
    """Make the matchup in folder one of before OceanVal kept a "grid" with each: (its table or netCDF file, when written)."""
    names = [os.path.join(at, name) for at, _, files in os.walk(folder) for name in files]
    for path in names:
        if path.endswith("matchup_dict.pkl"):
            with open(path, "rb") as f:
                kept = pickle.load(f)
            del kept["grid"]
            with open(path, "wb") as f:
                pickle.dump(kept, f)
    path = next(path for path in names if path.endswith(("_surface.nc", "_surface_temperature.csv")))
    os.utime(path, (1e9, 1e9))
    return path


def rotated(path, named=True):
    """A file on a rotated grid, whose true places its variable names, or which are only in its grid mapping."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rlon, rlat = np.arange(-8.0, 8.5), np.arange(-6.0, 6.5)
    x, y = np.radians(np.meshgrid(rlon, rlat))
    pole = np.radians(39.25)
    lat = np.arcsin(np.sin(y) * np.sin(pole) + np.cos(y) * np.cos(x) * np.cos(pole))
    east = np.arctan2(np.cos(y) * np.sin(x), np.sin(pole) * np.cos(x) * np.cos(y) - np.cos(pole) * np.sin(y))
    lon, lat = np.degrees(east) + 18.0, np.degrees(lat)
    data = xr.Dataset(coords={
        "rlon": ("rlon", rlon, {"standard_name": "grid_longitude", "units": "degrees"}),
        "rlat": ("rlat", rlat, {"standard_name": "grid_latitude", "units": "degrees"}),
        "time": ("time", [15.0, 45.0], {"units": "days since 2000-01-01", "calendar": "standard", "standard_name": "time"}),
    })
    data["rotated_pole"] = ((), 0, {
        "grid_mapping_name": "rotated_latitude_longitude", "grid_north_pole_latitude": 39.25,
        "grid_north_pole_longitude": -162.0,
    })
    data["thetao"] = (("time", "rlat", "rlon"), np.broadcast_to(field(lon, lat), (2, *lon.shape)).astype("f4"),
                      {"units": "degC", "grid_mapping": "rotated_pole", **({"coordinates": "lon lat"} if named else {})})
    if named:
        data["lon"] = (("rlat", "rlon"), lon, {"units": "degrees_east", "standard_name": "longitude"})
        data["lat"] = (("rlat", "rlon"), lat, {"units": "degrees_north", "standard_name": "latitude"})
    data.to_netcdf(path, unlimited_dims="time")
    return lon, lat


class TestMatchupsOfBefore:
    """Those made before the cells' places were kept with each are made again only if they have moved."""

    def ordinary(self, tmp_path, kind):
        path = output(tmp_path / "sim/out_2000.nc")
        lon, lat = places()
        with xr.open_dataset(path, decode_times=False) as data:
            data = data.load()
        if kind == "axes":
            lon, lat = lon[0], lat[:, 0]
            data = data.rename(x="lon", y="lat").assign_coords(lon=lon, lat=lat)
            data["thetao"] = data.thetao.copy(data=np.broadcast_to(field(*np.meshgrid(lon, lat)), data.thetao.shape))
        else:
            data = data.assign_coords(nav_lon=(("y", "x"), lon), nav_lat=(("y", "x"), lat))
        for name in data.coords:
            if name != "time":
                data[name].attrs = {"units": "degrees_east" if "lon" in name else "degrees_north",
                                    "standard_name": "longitude" if "lon" in name else "latitude"}
        data.to_netcdf(path, unlimited_dims="time")

    def gridded(self, tmp_path, west=-15.0):
        lon, lat = np.arange(west, west + 25), np.arange(44, 62.0)
        xr.Dataset({"sst": (("time", "lat", "lon"), field(*np.meshgrid(lon, lat))[None].repeat(12, 0), {"units": "degC"})},
                   {"time": pd.date_range("2000-01-15", periods=12, freq="30D"),
                    "lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})},
                   ).to_netcdf(tmp_path / "obs.nc")
        oceanval.add_gridded_comparison(
            name="temperature", source="grid", model_variable="thetao", obs_path=str(tmp_path / "obs.nc"),
            obs_variable="sst", climatology=False, file_check=False,
        )

    @pytest.mark.parametrize("kind", ["axes", "curvilinear"])
    def test_an_ordinary_grid_s_are_kept(self, tmp_path, capsys, kind):
        self.ordinary(tmp_path, kind)
        self.gridded(tmp_path)
        add("mine", observations("obs", *AT))
        match(overwrite=False)
        made = [of_before(f"oceanval_matchups/{each}") for each in ("gridded", "point")]
        match(overwrite=False)
        assert [os.stat(path).st_mtime for path in made] == [1e9, 1e9]
        assert "made again" not in capsys.readouterr().out

    @pytest.mark.parametrize("named, again", [(True, [False, False]), (False, [True, False])])
    def test_a_rotated_grid_s_gridded_ones_are_made_again(self, tmp_path, capsys, named, again):
        """They were cropped to rlon and rlat, where the file has no other longitudes. CDO did place the cells for points."""
        lon, lat = rotated(str(tmp_path / "sim/out_2000.nc"), named)
        self.gridded(tmp_path, west=5.0)
        at = (slice(3, 10, 3), slice(3, 14, 4))
        add("mine", observations("obs", lon[at].ravel(), lat[at].ravel()))
        match(overwrite=False)
        made = [of_before(f"oceanval_matchups/{each}") for each in ("gridded", "point")]
        match(overwrite=False)
        assert ("cells in other places, so it is made again" in capsys.readouterr().out) == any(again)
        assert [os.stat(path).st_mtime != 1e9 for path in made] == again
        with xr.open_dataset(made[0]) as data:
            assert float(np.abs(data.model - data.observation).max()) < 0.3
        # and only once
        when = [os.stat(path).st_mtime_ns for path in made]
        match(overwrite=False)
        assert [os.stat(path).st_mtime_ns for path in made] == when

    def test_with_only_nominal_places_it_is_an_error(self, tmp_path):
        output(tmp_path / "sim/out_2000.nc", ("yh", "xh"), nominal=True)
        beside = grid(tmp_path / "sim/ocean_static.nc", ("geolon", "geolat"), dims=("yh", "xh"))
        self.gridded(tmp_path)
        add("mine", observations("obs", *AT))
        match(overwrite=False)
        for each in ("gridded", "point"):
            of_before(f"oceanval_matchups/{each}")
        # with the grid file, they are made again
        told = []
        match(overwrite=False, told=told)
        assert {said(told, each)[0][0] for each in ("mine", "grid")} == {"matching"}
        for each in ("gridded", "point"):
            of_before(f"oceanval_matchups/{each}")
        os.remove(beside)
        with pytest.raises(extent.NoPlaces, match="only nominal") as error:
            match(overwrite=False)
        assert str(error.value).count("do not use it") == 2
