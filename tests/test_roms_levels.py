"""ROMS and CROCO output through the water column (oceanval.roms): it has no cell thickness, which is worked out from its s
levels, h and zeta. The right depths here are worked out with numpy from ROMS's own equations, and the observations are the
model's own values, so what is matched has to be what is observed. The bottom level is first, as ROMS writes it."""

import glob
import importlib
import os
import subprocess

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import cdo_check, matchall, nemo, roms

NX, NY, NZ = 14, 12, 8
HC = 20.0
DAYS = (15, 16)
S_W = np.linspace(-1, 0, NZ + 1)
CS_W = -(S_W**2)
S_R, CS_R = (S_W[1:] + S_W[:-1]) / 2, -(((S_W[1:] + S_W[:-1]) / 2) ** 2)


def places():
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    return -20 + 0.5 * i + 0.05 * j, 40 + 0.5 * j + 0.05 * i


def sea():
    """(h, zeta of each day, whether each cell is sea)."""
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    wet = ~((i > 9) & (j > 8))
    return 40 + 10 * i + 3 * j, np.array([0.5 + 0.02 * i, -0.7 + 0.03 * j]), wet


def interfaces(transform=2, rest=False):
    """The heights of the tops and bottoms of the cells at the first time (myroms.org/wiki/Vertical_S-coordinate)."""
    h, zeta, _ = sea()
    zeta = np.zeros_like(h) if rest else zeta[0]
    found = []
    for s, c in zip(S_W, CS_W):
        if transform == 2:
            found.append(zeta + (zeta + h) * (HC * s + h * c) / (HC + h))
        else:
            z = HC * s + (h - HC) * c
            found.append(z + zeta * (1 + z / h))
    return np.array(found)


def depths(**how):
    """The depth of the middle of each cell below the sea surface."""
    z = interfaces(**how)
    return z[-1] - (z[1:] + z[:-1]) / 2


def values():
    """(time, level, y, x): the bottom levels are well mixed, so several have the very same value."""
    level = np.array([5.0, 5, 5, 5, 8, 11, 11, 20])[:, None, None]
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    return np.array([level + i + 0.5 * j + day for day in (0, 100)])


def write(path, transform=2, croco=False, own_grid=True, zeta=True, without=(), fill=1e20, numbers=False):
    """ROMS output. croco: with the s coordinate in the header alone, as CROCO's history files have it. own_grid: with the
    places of its cells and h, else they are in a grid file beside it. numbers: with variables of the numbers of its rows
    and columns, as CROCO has."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lon, lat = places()
    h, height, wet = sea()

    def ground(data):
        for name, held, units in (("lon_rho", lon, "degrees_east"), ("lat_rho", lat, "degrees_north"), ("h", h, "m")):
            one = data.createVariable(name, "f8", ("eta_rho", "xi_rho"))
            one.units = units
            one[:] = held
        data["h"].coordinates = "lon_rho lat_rho"

    with netCDF4.Dataset(path, "w") as data:
        for dim, size in (("ocean_time", None), ("s_rho", NZ), ("s_w", NZ + 1), ("eta_rho", NY), ("xi_rho", NX)):
            data.createDimension(dim, size)
        time = data.createVariable("ocean_time", "f8", ("ocean_time",))
        time.setncatts({"units": "days since 2000-01-01", "long_name": "time since initialization"})
        time[:] = np.array(DAYS) - 1
        if croco:
            data.setncatts({"type": "CROCO history file", "VertCoordType": "NEW", "hc": HC, "sc_w": S_W, "Cs_w": CS_W})
        else:
            data.type = "ROMS/TOMS history file"
            for name, held, dims in (
                ("s_rho", S_R, ("s_rho",)), ("s_w", S_W, ("s_w",)), ("Cs_r", CS_R, ("s_rho",)), ("Cs_w", CS_W, ("s_w",)),
                ("hc", HC, ()), ("Vtransform", transform, ()),
            ):
                if name not in without:
                    one = data.createVariable(name, "f8", dims)
                    one[...] = held
                    if name in ("s_rho", "s_w"):
                        one.setncatts({"positive": "up", "axis": "Z"})
        if numbers:
            for dim, size in (("eta_rho", NY), ("xi_rho", NX)):
                data.createVariable(dim, "f8", (dim,))[:] = np.arange(size)
        if own_grid:
            ground(data)
        where = {"coordinates": "lon_rho lat_rho"} if own_grid else {}
        if zeta:
            one = data.createVariable("zeta", "f4", ("ocean_time", "eta_rho", "xi_rho"), fill_value=fill)
            one.setncatts(where)
            one[:] = np.where(wet, height, fill)
        temp = data.createVariable("temp", "f4", ("ocean_time", "s_rho", "eta_rho", "xi_rho"), fill_value=fill)
        temp.setncatts({"units": "Celsius", **where})
        temp[:] = np.where(wet, values(), fill)
    if not own_grid:
        with netCDF4.Dataset(os.path.join(os.path.dirname(path), "run_grd.nc"), "w") as data:
            data.createDimension("eta_rho", NY)
            data.createDimension("xi_rho", NX)
            ground(data)
    return str(path)


def thickness(path):
    made, name = matchall.thickness_in(path)
    assert matchall.is_z_up(made, name) is True
    with xr.open_dataset(made, decode_times=False) as data:
        return data[name].values.squeeze()


@pytest.fixture(autouse=True)
def afresh(monkeypatch, tmp_path):
    from oceanval import grid_beside

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(matchall, "_cut_down", {})
    for name, empty in (("_found", {}), ("_said", set()), ("_simulations", [])):
        monkeypatch.setattr(grid_beside, name, empty)


class TestTheThickness:
    @pytest.mark.parametrize("how", [
        {}, {"transform": 1}, {"fill": 1e37}, {"fill": np.nan}, {"numbers": True}, {"own_grid": False}, {"croco": True},
        {"croco": True, "own_grid": False}, {"without": ("Vtransform",), "transform": 1}, {"without": ("s_w",)},
    ], ids=str)
    def test_is_that_of_roms_equations(self, how):
        path = write("sim/run_his.nc", **how)
        expected = np.diff(interfaces(how.get("transform", 2)), axis=0)
        _, _, wet = sea()
        found = thickness(path)
        assert np.allclose(found[:, wet], expected[:, wet], rtol=1e-5)
        assert np.isnan(found[:, ~wet]).all()
        h, zeta, _ = sea()
        assert np.allclose(found.sum(axis=0)[wet], (h + zeta[0])[wet], rtol=1e-5)

    def test_with_no_zeta_the_surface_is_at_rest_and_it_says_so(self):
        path = write("sim/run_his.nc", zeta=False)
        _, _, wet = sea()
        assert np.allclose(thickness(path)[:, wet], np.diff(interfaces(rest=True), axis=0)[:, wet], rtol=1e-5)
        assert "with the sea surface at rest" in roms.look([path]).sentence()

    @pytest.mark.parametrize("name", ["Cs_w", "hc"])
    def test_what_is_missing_is_named(self, name):
        found = roms.look([write("sim/run_his.nc", without=(name,))])
        assert found.thickness == ""
        assert found.sentence() == f"OceanVal thinks this is ROMS output, but cannot work out its cell thickness: found no {name}."

    def test_a_vtransform_that_is_not_said_is_not_guessed(self):
        path = write("sim/run_his.nc", without=("Vtransform",))
        with netCDF4.Dataset(path, "a") as data:
            data.type = "ROMS output"
        assert roms.look([path]).lacking == "Vtransform"

    def test_a_thickness_file_of_the_users_is_used_as_it_is(self):
        path = write("sim/run_his.nc")
        with xr.open_dataset(path, decode_times=False) as data:
            mine = data[["temp"]].isel(ocean_time=0, drop=True).rename(temp="Hz") * 0 + 3
        mine["s_rho"].attrs["positive"] = "up"
        mine.to_netcdf("Hz.nc")
        assert matchall.thickness_in(os.path.abspath("Hz.nc")) == (os.path.abspath("Hz.nc"), "Hz")

    def test_other_output_has_none(self):
        path = write("sim/run_his.nc")
        with xr.open_dataset(path, decode_times=False) as data:
            data.rename(eta_rho="y", xi_rho="x").assign_attrs(type="a model").to_netcdf("other.nc")
        assert roms.look(["other.nc"]) is None

    def test_several_simulations(self):
        found = roms.look([write("sim/run_his.nc")])
        said = nemo.sentence_of({"A": nemo.Found("e3t", "e3t"), "B": found, "C": None})
        assert "A: OceanVal thinks this is NEMO output" in said and "B: OceanVal thinks this is ROMS output" in said


def match(**options):
    oceanval.matchup(sim_dir="sim", start=2000, end=2000, ask=False, n_dirs_down=0, cores=1, skip_unfinished=False, **options)


def observe(folder="obs"):
    """Observations between the middles of the levels, at cells with sea all round them, on each day."""
    lon, lat = places()
    at, column = depths(), values()
    rows = []
    for j, i in ((2, 3), (5, 6), (7, 2)):
        for day, held in zip(DAYS, column):
            for k in range(NZ - 1):
                rows.append(dict(
                    lon=lon[j, i], lat=lat[j, i], year=2000, month=1, day=day, depth=0.25 * at[k, j, i] + 0.75 * at[k + 1, j, i],
                    observation=0.25 * held[k, j, i] + 0.75 * held[k + 1, j, i],
                ))
    os.makedirs(folder)
    pd.DataFrame(rows).to_csv(f"{folder}/obs.csv", index=False)
    return len(rows)


class TestMatchups:
    @pytest.mark.parametrize("how", [{}, {"croco": True, "own_grid": False}], ids=["ROMS", "CROCO"])
    def test_points_through_the_water_column(self, how, capsys):
        """Levels with the very same value are kept apart: nctoolkit gave those left the depths of others."""
        write("sim/run_his.nc", **how)
        count = observe()
        oceanval.reset()
        oceanval.add_point_comparison(name="temperature", source="mine", model_variable="temp", obs_path="obs", vertical=True)
        match(cache=True)
        assert "OceanVal thinks this is ROMS output, and works out its cell thickness from" in capsys.readouterr().out
        [path] = glob.glob("oceanval_matchups/point/**/temperature/**/*.csv", recursive=True)
        got = pd.read_csv(path)
        assert len(got) == count
        assert np.allclose(got.model, got.observation, atol=2e-3)

    @pytest.mark.parametrize("by", [["year", "month", "day"], ["month"]], ids=["day", "month"])
    def test_several_times_of_a_date_are_averaged(self, by):
        """nctoolkit took the first of them alone at depth."""
        write("sim/run_his.nc")
        with netCDF4.Dataset("sim/run_his.nc", "a") as data:
            # both on 15 January
            data["ocean_time"][:] = [14.25, 14.75]
        lon, lat = places()
        at, mean = depths(), values().mean(axis=0)
        rows = [
            dict(lon=lon[5, 6], lat=lat[5, 6], year=2000, month=1, day=15, depth=(at[k, 5, 6] + at[k + 1, 5, 6]) / 2,
                 observation=(mean[k, 5, 6] + mean[k + 1, 5, 6]) / 2)
            for k in range(NZ - 1)
        ]
        os.makedirs("obs")
        pd.DataFrame(rows).to_csv("obs/obs.csv", index=False)
        oceanval.reset()
        oceanval.add_point_comparison(name="temperature", source="mine", model_variable="temp", obs_path="obs", vertical=True)
        match(point_time_res=by)
        [path] = glob.glob("oceanval_matchups/point/**/temperature/**/*.csv", recursive=True)
        got = pd.read_csv(path)
        assert len(got) == len(rows) and np.allclose(got.model, got.observation, atol=2e-3)

    def test_a_velocity_where_the_thickness_beside_it_is_land(self):
        """u has a value there, but no depths: nctoolkit 1.4.0 gave the surface's for an observation at any depth."""
        write("sim/run_his.nc")
        lon, lat = places()
        _, _, wet = sea()
        middle = lambda a: (a[..., 1:] + a[..., :-1]) / 2  # noqa: E731
        # u is a little north of the line between its two cells, and the observations between them: so they are south of u,
        # among sea cells, and north of the cells the thickness is of, the next of which are land at (8, 10)
        lon_u, lat_u = middle(lon), middle(lat) + 0.02
        flow = np.array([5.0, 6, 7, 8, 9, 10, 11, 12])
        with netCDF4.Dataset("sim/run_his.nc", "a") as data:
            data.createDimension("xi_u", NX - 1)
            for name, held, units in (("lon_u", lon_u, "degrees_east"), ("lat_u", lat_u, "degrees_north")):
                one = data.createVariable(name, "f8", ("eta_rho", "xi_u"))
                one.units = units
                one[:] = held
            # (of 32 bits, what was given was missing)
            u = data.createVariable("u", "f8", ("ocean_time", "s_rho", "eta_rho", "xi_u"), fill_value=1e20)
            u.setncatts({"units": "m s-1", "coordinates": "lon_u lat_u"})
            u[:] = np.where(wet[:, 1:] & wet[:, :-1], flow[:, None, None], 1e20)
        at = middle(depths())
        rows = []
        for j, i in ((5, 4), (8, 10)):
            for k in range(NZ - 1):
                rows.append(dict(lon=lon_u[j, i], lat=lat_u[j, i] - 0.01, year=2000, month=1, day=15,
                                 depth=(at[k, j, i] + at[k + 1, j, i]) / 2, observation=(flow[k] + flow[k + 1]) / 2))
        os.makedirs("obs")
        pd.DataFrame(rows).to_csv("obs/obs.csv", index=False)
        oceanval.reset()
        oceanval.add_point_comparison(name="speed", source="mine", model_variable="u", obs_path="obs", vertical=True)
        match()
        [path] = glob.glob("oceanval_matchups/point/**/speed/**/*.csv", recursive=True)
        got = pd.read_csv(path)
        assert len(got) == NZ - 1 and np.allclose(got.lon, lon_u[5, 4])
        assert np.allclose(got.model, got.observation, atol=2e-2)

    def test_what_is_missing_is_said_by_matchup(self):
        write("sim/run_his.nc", without=("Cs_w",))
        observe()
        oceanval.reset()
        oceanval.add_point_comparison(name="temperature", source="mine", model_variable="temp", obs_path="obs", vertical=True)
        with pytest.raises(ValueError, match="cannot work out its cell thickness: found no Cs_w"):
            match()

    def test_gridded_observations_on_the_models_own_grid(self):
        """Their dimensions have other names. Every cell is matched, those beside land too."""
        write("sim/run_his.nc")
        lon, lat = places()
        _, _, wet = sea()
        month, at = values().mean(axis=0), depths()
        levels = [2.0, 5.0, 12.0]
        column = np.full((len(levels), NY, NX), np.nan)
        for j, i in zip(*np.nonzero(wet)):
            column[:, j, i] = np.interp(levels, at[::-1, j, i], month[::-1, j, i], left=np.nan, right=np.nan)
        os.makedirs("obs")
        data = xr.Dataset(
            {"observation": (("time", "depth", "y", "x"), column[None])},
            coords={
                "time": pd.to_datetime(["2000-01-15"]), "depth": ("depth", levels, {"units": "m", "positive": "down", "axis": "Z"}),
                "lon": (("y", "x"), lon, {"units": "degrees_east"}), "lat": (("y", "x"), lat, {"units": "degrees_north"}),
            },
        )
        data.to_netcdf("obs/obs.nc", encoding={"observation": {"_FillValue": 1e20}})
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="temperature", source="mine", model_variable="temp", obs_path="obs", obs_variable="observation",
            climatology=False, vertical=True,
        )
        match()
        [path] = glob.glob("oceanval_matchups/gridded/temperature/*vertical*.nc")
        with xr.open_dataset(path) as got:
            model, observed = got["model"].values, got["observation"].values
        assert np.isfinite(model).sum() == np.isfinite(column).sum()
        assert np.allclose(model, observed, atol=2e-3, equal_nan=True)

    def test_a_december_and_a_january(self):
        """One time in each of two years stopped the matchup, as nctoolkit then took one year from the other. Where the
        observations are missing the model is too. The first row is all land, which cropping took off the observations, so
        that they were no longer on the model's grid and the cells beside land were lost to interpolation."""
        path = write("sim/run_his.nc")
        lon, lat = np.meshgrid(-20 + np.arange(NX) / 3, 40 + np.arange(NY) / 7)
        _, _, wet = sea()
        wet[0] = False
        with netCDF4.Dataset(path, "a") as data:
            data["ocean_time"][:] = [365.5, 366.5]
            data["lon_rho"][:], data["lat_rho"][:] = lon, lat
            data["temp"][:] = np.where(wet, values(), 1e20)
        top = np.where(wet, values()[:, -1], np.nan)
        top[0, 4, 5] = top[1, 6, 7] = np.nan
        os.makedirs("obs")
        xr.Dataset(
            {"observation": (("time", "y", "x"), top)},
            coords={
                "time": pd.to_datetime(["2000-12-15", "2001-01-15"]), "lon": (("y", "x"), lon, {"units": "degrees_east"}),
                "lat": (("y", "x"), lat, {"units": "degrees_north"}),
            },
        ).to_netcdf("obs/obs.nc", encoding={"observation": {"_FillValue": 1e20}})
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="temperature", source="mine", model_variable="temp", obs_path="obs", obs_variable="observation",
            climatology=False, vertical=False,
        )
        oceanval.matchup(sim_dir="sim", start=2000, end=2001, ask=False, n_dirs_down=0, cores=1, skip_unfinished=False)
        [path] = glob.glob("oceanval_matchups/gridded/temperature/*surface*.nc")
        with xr.open_dataset(path) as got:
            model, observed = got["model"].values.squeeze(), got["observation"].values.squeeze()
        # (what is written is cropped to the cells with values)
        for held in (model, observed):
            assert held.shape == top[:, 1:].shape and np.allclose(held, top[:, 1:], atol=1e-4, equal_nan=True)

    def test_velocities_between_the_cells(self):
        """u has one column fewer than the thickness: its depths are the mean of those either side."""
        write("sim/run_his.nc")
        lon, lat = places()
        _, _, wet = sea()
        middle = lambda a: (a[..., 1:] + a[..., :-1]) / 2  # noqa: E731
        both = wet[:, 1:] & wet[:, :-1]
        i, j = np.meshgrid(np.arange(NX - 1.0), np.arange(float(NY)))
        flow = np.arange(NZ)[:, None, None] * 0.1 + 0.01 * i + 0.02 * j
        with netCDF4.Dataset("sim/run_his.nc", "a") as data:
            data.createDimension("xi_u", NX - 1)
            for name, held, units in (("lon_u", lon, "degrees_east"), ("lat_u", lat, "degrees_north")):
                one = data.createVariable(name, "f8", ("eta_rho", "xi_u"))
                one.units = units
                one[:] = middle(held)
            u = data.createVariable("u", "f4", ("ocean_time", "s_rho", "eta_rho", "xi_u"), fill_value=1e20)
            u.setncatts({"units": "m s-1", "coordinates": "lon_u lat_u"})
            u[:] = np.where(both, flow, 1e20)
        at, levels = middle(depths()), [1.0, 5.0, 12.0]
        column = np.full((len(levels), NY, NX - 1), np.nan)
        for y, x in zip(*np.nonzero(both)):
            column[:, y, x] = np.interp(levels, at[::-1, y, x], flow[::-1, y, x], right=np.nan)
        os.makedirs("obs")
        xr.Dataset(
            {"observation": (("time", "depth", "y", "x"), column[None])},
            coords={
                "time": pd.to_datetime(["2000-01-15"]), "depth": ("depth", levels, {"units": "m", "positive": "down", "axis": "Z"}),
                "lon": (("y", "x"), middle(lon), {"units": "degrees_east"}),
                "lat": (("y", "x"), middle(lat), {"units": "degrees_north"}),
            },
        ).to_netcdf("obs/obs.nc", encoding={"observation": {"_FillValue": 1e20}})
        oceanval.reset()
        oceanval.add_gridded_comparison(
            name="speed", source="mine", model_variable="u", obs_path="obs", obs_variable="observation", climatology=False,
            vertical=True,
        )
        match()
        [path] = glob.glob("oceanval_matchups/gridded/speed/*vertical*.nc")
        with xr.open_dataset(path) as got:
            model, observed = got["model"].values, got["observation"].values
        # (at 1 m, above the middle of the top cell, the value is that of the top cell)
        assert np.isfinite(model).sum() == np.isfinite(column).sum()
        assert np.allclose(model, observed, atol=1e-3, equal_nan=True)


class TestWhereAndWhen:
    @pytest.mark.parametrize("named", ["Cs_r lon_rho hc h Vtransform lat_rho", "Cs_r hc h Vtransform s_rho lon_rho lat_rho"])
    def test_places_named_after_the_first_five(self, named):
        """CDO reads five names of a coordinates attribute. xarray writes more."""
        from oceanval import extent
        from oceanval.quiet_nc import nc

        path = write("sim/run_his.nc")
        with netCDF4.Dataset(path, "a") as data:
            data["temp"].coordinates = named
        ds = nc.open_data(path, checks=False)
        ds.subset(variables="temp")
        extent.place(ds, "temp")
        ds.run()
        lon, lat = places()
        with xr.open_dataset(ds[0], decode_times=False) as data:
            found = extent.lonlat(data)
        assert np.allclose(found[0], lon) and np.allclose(found[1], lat)
        observe()

        def matched():
            oceanval.reset()
            oceanval.add_point_comparison(
                name="temperature", source="mine", model_variable="temp", obs_path="obs", vertical=False
            )
            match()

        if cdo_check.crashed(subprocess.run(["cdo", "sinfo", path], capture_output=True).returncode):
            # CDO 2.6.5 on the first: matchup says so, and how to put the file right
            with pytest.raises(ValueError, match="segfaulted on 1 of 1 model file .*\n.*ncatted -a coordinates,temp"):
                matched()
            mended = cdo_check.mending([path])[1].replace("in.nc", path).replace("out.nc", "mended.nc")
            subprocess.run(mended, shell=True, check=True, capture_output=True)
            os.replace("mended.nc", path)
        matched()
        assert glob.glob("oceanval_matchups/point/**/temperature/**/*.csv", recursive=True)

    @pytest.mark.parametrize("units", [None, "second"])
    def test_steps_with_no_dates(self, units):
        path = write("sim/run_his.nc")
        with xr.open_dataset(path, decode_times=False) as data:
            data = data.load()
        if units is None:
            data = data.drop_vars("ocean_time")
        else:
            # as CROCO writes it: CDO takes this to be in the year 26
            data["ocean_time"] = data["ocean_time"] * 0 + [8.2e8, 8.2e8 + 86400]
            data["ocean_time"].attrs = {"units": units}
        data.to_netcdf(path)
        observe()
        oceanval.reset()
        oceanval.add_point_comparison(name="temperature", source="mine", model_variable="temp", obs_path="obs", vertical=False)
        with pytest.raises(ValueError, match="has no dates, so it cannot be matched with observations"):
            match()


    def test_a_velocity_with_no_places_is_named(self, capsys):
        """A grid file can have the places of the rho points alone. The message spoke of "the cells of model"."""
        write("sim/run_his.nc")
        _, _, wet = sea()
        with netCDF4.Dataset("sim/run_his.nc", "a") as data:
            data.createDimension("xi_u", NX - 1)
            u = data.createVariable("u", "f4", ("ocean_time", "s_rho", "eta_rho", "xi_u"), fill_value=1e20)
            u.units = "m s-1"
            u[:] = np.where(wet[:, 1:] & wet[:, :-1], 0.5, 1e20)
        lon, lat = places()
        for folder in ("temperature", "speed"):
            os.makedirs(folder)
            xr.Dataset(
                {"observation": (("time", "y", "x"), np.where(wet, values().mean(axis=0)[-1], np.nan)[None])},
                coords={
                    "time": pd.to_datetime(["2000-01-15"]), "lon": (("y", "x"), lon, {"units": "degrees_east"}),
                    "lat": (("y", "x"), lat, {"units": "degrees_north"}),
                },
            ).to_netcdf(f"{folder}/obs.nc", encoding={"observation": {"_FillValue": 1e20}})
        oceanval.reset()
        for name, variable in (("temperature", "temp"), ("speed", "u")):
            oceanval.add_gridded_comparison(
                name=name, source="mine", model_variable=variable, obs_path=name, obs_variable="observation", climatology=False,
                vertical=False,
            )
        match()
        assert "OceanVal cannot tell where the cells of u are" in capsys.readouterr().out
        # the other is still made
        assert glob.glob("oceanval_matchups/gridded/temperature/*surface*.nc")
        assert not glob.glob("oceanval_matchups/gridded/speed/*surface*.nc")


class TestAnalyze:
    def test_the_mean_of_the_water_column(self, monkeypatch, capsys):
        from oceanval import analysis

        write("sim/run_his.nc")
        rows = [{"files": [os.path.abspath("sim/run_his.nc")], "levels": NZ, "transects": None}]
        monkeypatch.setattr(analysis, "_needs_thickness", lambda row: True)
        given = analysis.nemo_thickness(rows, None, os.path.abspath("sim"), rows[0]["files"])
        assert given == rows[0]["files"][0]
        used = analysis.thickness_data(given, rows[0]["files"])
        with xr.open_dataset(used[0], decode_times=False) as data:
            held = data["cell_thickness"].values.squeeze()
        _, _, wet = sea()
        assert np.allclose(held[:, wet], np.diff(interfaces(), axis=0)[:, wet], rtol=1e-5)
        assert analysis.thickness_is_z_up(given, rows[0]["files"]) is True

    @pytest.mark.parametrize("layer", ["integral", "mean"])
    def test_land_stored_as_nan_is_missing_whatever_the_file_says(self, layer):
        """Output that says its missing value is 1e37 and has NaN on land: its depth integral was 0 there."""
        from oceanval import analysis
        from oceanval.quiet_nc import nc

        path = write("sim/run_his.nc", fill=1e37)
        _, _, wet = sea()
        with netCDF4.Dataset(path, "a") as data:
            data.set_auto_mask(False)
            data["temp"][:] = np.where(wet, values(), np.nan)
        ds = nc.open_data(path, checks=False)
        ds.subset(variables="temp", time=0)
        analysis._reduce_column(ds, layer, analysis.thickness_data(path, [path]))
        ds.run()
        with xr.open_dataset(ds[0], decode_times=False) as data:
            found = data["temp"].values.squeeze()
        cells = np.diff(interfaces(), axis=0)
        expected = (values()[0] * cells).sum(axis=0) / (cells.sum(axis=0) if layer == "mean" else 1)
        assert np.isnan(found[~wet]).all()
        assert np.allclose(found[wet], expected[wet], rtol=1e-5)

    @pytest.mark.parametrize("packed", [False, True], ids=["floats", "short integers"])
    def test_a_value_of_0_counts_in_the_mean_of_the_water_column(self, packed):
        """A velocity at rest, a nutrient used up: nctoolkit's vertical_mean, before 1.4.3, takes a 0 at the first time as missing,
        so the mean was of the other cells' thickness, and a column of 0 had none."""
        from oceanval import analysis
        from oceanval.quiet_nc import nc

        path = write("sim/run_his.nc")
        _, _, wet = sea()
        used_up = values().copy()
        used_up[:, 0] = 0
        used_up[:, :, 2] = 0
        with netCDF4.Dataset(path, "a") as data:
            no3 = data.createVariable("NO3", "i2" if packed else "f4", ("ocean_time", "s_rho", "eta_rho", "xi_rho"), fill_value=-32768)
            no3.units = "mmol m-3"
            if packed:
                no3.scale_factor, no3.add_offset = 0.01, 20.0
            no3[:] = np.ma.masked_where(np.broadcast_to(~wet, used_up.shape), used_up)
        ds = nc.open_data(path, checks=False)
        ds.subset(variables="NO3")
        analysis._reduce_column(ds, "mean", analysis.thickness_data(path, [path]))
        ds.run()
        with xr.open_dataset(ds[0], decode_times=False) as data:
            found = data["NO3"].values.squeeze()
        cells = np.diff(interfaces(), axis=0)
        expected = (used_up * cells).sum(axis=1) / cells.sum(axis=0)
        assert np.isnan(found[:, ~wet]).all()
        assert np.allclose(found[:, wet], expected[:, wet], atol=0.01 if packed else 2e-5)

    def test_a_seasonal_cycle_of_one_month_says_why_not(self):
        """Two days of January: the message said that it needed monthly output, or more often, and that this was daily."""
        write("sim/run_his.nc")
        with pytest.raises(ValueError, match="need output of more than one month of a year, .* has one month in each year of 2000-2000"):
            oceanval.analyze(
                "sim", {"Temperature": "temp"}, seasonal={"Temperature": {"start": 2000, "end": 2000, "surface": True}},
                n_dirs_down=0, cores=1, view=False, skip_unfinished=False,
            )

    def test_velocities_have_the_thickness_of_the_cells_either_side(self):
        """Their mean through the water column stopped, as the thickness has one column more."""
        from oceanval import analysis
        from oceanval.quiet_nc import nc

        path = write("sim/run_his.nc")
        i, j = np.meshgrid(np.arange(NX - 1.0), np.arange(float(NY)))
        flow = np.arange(NZ)[:, None, None] * 0.1 + 0.01 * i + 0.02 * j
        _, _, wet = sea()
        both = wet[:, 1:] & wet[:, :-1]
        with netCDF4.Dataset(path, "a") as data:
            data.createDimension("xi_u", NX - 1)
            u = data.createVariable("u", "f4", ("ocean_time", "s_rho", "eta_rho", "xi_u"), fill_value=1e20)
            u.units = "m s-1"
            u[:] = np.where(both, flow, 1e20)
        ds = nc.open_data(path, checks=False)
        ds.subset(variables="u", time=0)
        analysis._reduce_column(ds, "mean", analysis.thickness_data(path, [path]))
        ds.run()
        cells = np.diff(interfaces(), axis=0)
        cells = (cells[..., 1:] + cells[..., :-1]) / 2
        with xr.open_dataset(ds[0], decode_times=False) as data:
            found = data["u"].values.squeeze()
        assert np.allclose(found[both], ((flow * cells).sum(axis=0) / cells.sum(axis=0))[both], atol=1e-5)

    def test_the_recipes_window_is_given_the_file(self):
        """Its thickness box starts with the file it is worked out from."""
        # (oceanval.create_recipes is the function of that name)
        create_recipes = importlib.import_module("oceanval.create_recipes")
        path = write("sim/run_his.nc")
        found = create_recipes._look_for_nemo(os.path.abspath("sim"), 0)
        assert os.path.abspath(found.thickness) == os.path.abspath(path)
        assert "works out its cell thickness" in found.sentence()
