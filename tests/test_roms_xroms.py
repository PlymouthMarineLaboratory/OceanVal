"""analyze(), and matchup() then validate(), on ROMS and CROCO output from start to finish, checked against xroms
(https://github.com/xoceanmodel/xroms): the thickness and depths of the cells are those xroms works out from the same
files, and the means and statistics are numpy's and xarray's. Nothing expected here comes from OceanVal.

OceanVal takes the thickness at the output's first time, so xroms's is taken then too. The sea surface differs from month to
month, so that of any other time would not do."""

import glob
import os

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr
from conftest import quietly
from test_roms_levels import NX, NY, NZ, places, sea, write

import oceanval

xroms = pytest.importorskip("xroms")

YEARS = {"start": 2000, "end": 2001}
MONTHS = pd.date_range("2000-01-01", periods=24, freq="MS") + pd.Timedelta(days=14, hours=12)
LAYERS = {"surface": True, "bottom": True, "water_column": ["mean", "integral"]}
STATION = (5, 6)  # the row and column of the cell it is at
OUTPUTS = {"Vtransform 2": {}, "Vtransform 1": {"transform": 1}, "CROCO": {"croco": True, "own_grid": False}}


def middle(values):
    """What is between each cell and the next of its row, where ROMS has u."""
    return (values[..., 1:] + values[..., :-1]) / 2


def simulated(dates, peak=7):
    """temp, warmest in the month peak at the surface and half a year later at the bottom, and u: (time, level, y, x)."""
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    month = (np.asarray(dates.day_of_year) - 1) / 30.5 + 1
    year = np.asarray(dates.year) - 2000
    season = np.cos(2 * np.pi * (month - peak - 0.5) / 12)[:, None] * np.linspace(-2, 4, NZ)
    level = np.array([5.0, 5, 5.5, 6, 8, 11, 11, 20]) + season + 0.7 * year[:, None]
    temp = level[:, :, None, None] + 0.3 * i + 0.9 * j
    flow = (0.05 + 0.1 * np.arange(NZ) + 0.02 * month[:, None])[:, :, None, None] + middle(0.01 * i + 0.02 * j)
    # at rest at the bottom, and in a whole row at the first time: a 0 is a value
    flow[:, 0] = 0
    flow[0, :, 2] = 0
    return temp, flow


def simulation(path, dates=MONTHS, **how):
    """ROMS output at each of dates, its sea surface never the same twice: (its path, its temp, its u), land missing. salt is
    35 + 0.01 times the depth xroms gives each cell, so that what OceanVal has at a depth says which depth it took it to be."""
    write(path, **how)
    temp, flow = simulated(dates)
    _, _, wet = sea()
    i, _ = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    both = wet[:, 1:] & wet[:, :-1]
    lon, lat = places()
    beside = os.path.join(os.path.dirname(path), "run_grd.nc")
    with netCDF4.Dataset(path, "a") as data:
        time = (dates - pd.Timestamp("2000-01-01")) / pd.Timedelta(days=1)
        data["ocean_time"][:] = np.asarray(time)
        height = np.cos(np.arange(len(dates)))[:, None, None] * 1.5 + 0.05 * i
        data["zeta"][:] = np.where(wet, height, 1e20)
        data["temp"][:] = np.where(wet, temp, 1e20)
        data.createDimension("xi_u", NX - 1)
        data.createDimension("eta_v", NY - 1)
        u = data.createVariable("u", "f4", ("ocean_time", "s_rho", "eta_rho", "xi_u"), fill_value=1e20)
        u.units = "m s-1"
        if not os.path.exists(beside):
            u.coordinates = "lon_u lat_u"
        u[:] = np.where(both, flow, 1e20)
    with netCDF4.Dataset(beside if os.path.exists(beside) else path, "a") as data:
        if "xi_u" not in data.dimensions:
            data.createDimension("xi_u", NX - 1)
        for name, held, units in (("lon_u", middle(lon), "degrees_east"), ("lat_u", middle(lat), "degrees_north")):
            one = data.createVariable(name, "f8", ("eta_rho", "xi_u"))
            one.units = units
            one[:] = held
        # one over the sizes of the cells, which is not half a degree each way: what OceanVal would work out from where their middles
        # are is up to a third out, so a mean that is right is weighted by these
        half = np.radians(0.5) * 6371000.0
        uneven = 1 + 0.3 * np.sin(np.arange(NX) * 1.3 + np.arange(NY)[:, None])
        for name, size in (("pm", half * np.cos(np.radians(lat)) * uneven), ("pn", np.full(lat.shape, half))):
            data.createVariable(name, "f8", ("eta_rho", "xi_rho"))[:] = 1 / size
    with netCDF4.Dataset(path, "a") as data:
        salt = data.createVariable("salt", "f8", ("ocean_time", "s_rho", "eta_rho", "xi_rho"), fill_value=1e20)
        salt.units = "1"
        if not os.path.exists(beside):
            salt.coordinates = "lon_rho lat_rho"
        depth = by_xroms(path, **how)["depth"]
        salt[:] = np.broadcast_to(np.where(wet, 35 + 0.01 * np.nan_to_num(depth), 1e20), (len(dates), NZ, NY, NX))
    return path, np.where(wet, temp, np.nan), np.where(both, flow, np.nan)


def by_xroms(path, transform=2, **_):
    """What xroms says of the output in path at its first time: the thickness of its cells, and of those u is between ("dz"
    and "dz_u"), and the depth of the middle of each below the sea surface, by level, the bottom first."""
    with xr.open_dataset(path) as data:
        data = data[["zeta", "temp", "u"]].isel(ocean_time=[0]).load().assign_attrs(data.attrs).merge(
            data[[name for name in ("h", "pm", "pn", "Cs_w", "Cs_r", "hc") if name in data]].load())
    beside = os.path.join(os.path.dirname(path), "run_grd.nc")
    if os.path.exists(beside):
        # CROCO's: h in a grid file, and the levels in the header, where xroms does not look
        with xr.open_dataset(beside) as grid:
            data = data.merge(grid[["h", "pm", "pn", "lon_rho", "lat_rho"]].load()).set_coords(["lon_rho", "lat_rho"])
        s_w, stretch = np.asarray(data.attrs["sc_w"]), np.asarray(data.attrs["Cs_w"])
        s_rho = (s_w[1:] + s_w[:-1]) / 2
        data = data.assign_coords(s_w=s_w, s_rho=s_rho).assign(
            Cs_w=("s_w", stretch), Cs_r=("s_rho", -(s_rho**2)), hc=float(data.attrs["hc"]))
    data["eta_v_"] = ("eta_v", np.zeros(NY - 1))
    found, _ = xroms.roms_dataset(data.chunk({}), Vtransform=transform, include_3D_metrics=True, include_Z0=False)
    found = found.isel(ocean_time=0)
    edges = found["z_w"].transpose("s_w", ...).values
    return {
        "dz": found["dz"].transpose("s_rho", ...).values, "dz_u": found["dz_u"].transpose("s_rho", ...).values,
        # the middle of a cell, by its top and bottom: what a thickness can say of it
        "depth": edges[-1] - (edges[1:] + edges[:-1]) / 2, "area": found["dA"].values,
        "area_u": (found["dx_u"] * found["dy_u"]).values,
    }


def reduced(values, thickness):
    """Each layer of (time, level, y, x)."""
    column = (values * thickness).sum(axis=1)
    return {"surface": values[:, -1], "bottom": values[:, 0], "mean": column / thickness.sum(axis=0), "integral": column}


def climatology(values):
    return values.reshape(2, 12, *values.shape[1:]).mean(axis=0)


def same(found, expected, rtol=2e-5):
    found = np.asarray(found, "f8").squeeze()
    assert found.shape == expected.shape
    assert np.array_equal(np.isfinite(found), np.isfinite(expected))
    assert np.allclose(found, expected, rtol=rtol, equal_nan=True)


@pytest.fixture(scope="module", params=OUTPUTS, ids=str)
def analysed(request, tmp_path_factory):
    """Everything analyze() works out of monthly output: (a reader of what it saved, temp, u, xroms's depths)."""
    how = OUTPUTS[request.param]
    folder = tmp_path_factory.mktemp("roms")
    path, temp, flow = simulation(str(folder / "sim" / "run_his.nc"), **how)
    lon, lat = places()
    series = {"Temperature": {**YEARS, **LAYERS}, "Flow": {**YEARS, **LAYERS}}
    quietly(
        oceanval.analyze, sim_dir=str(folder / "sim"), variables={"Temperature": "temp", "Flow": "u", "Salinity": "salt"},
        climatology={"Temperature": {**YEARS, **LAYERS}, "Flow": {**YEARS, **LAYERS}}, long_term=series, seasonal=series,
        stations={"Buoy": [float(lon[STATION]), float(lat[STATION])]},
        map_changes={"Temperature": {
            "historical": {"start": 2000, "end": 2000}, "future": [{"start": 2001, "end": 2001}], "plot": "absolute_changes",
            "change": "absolute", "surface": True, "water_column": "mean",
        }},
        transects={"Salinity": [{"start": [-19.0, 43.0], "end": [-14.0, 43.0], "vertical": YEARS}]},
        n_dirs_down=0, out_dir=str(folder), cores=1, view=False, skip_unfinished=False,
    )

    def saved(name):
        [found] = glob.glob(f"{folder}/oceanval_analysis/**/{name}", recursive=True)
        if name.endswith(".csv"):
            return pd.read_csv(found)
        with xr.open_dataset(found, decode_times=False) as data:
            return data[name.split("_")[0]].values

    return saved, temp, flow, by_xroms(path, **how)


@pytest.mark.parametrize("layer", ["surface", "bottom", "mean", "integral"])
class TestAnalyzeByLayer:
    def test_climatology(self, analysed, layer):
        saved, temp, flow, cells = analysed
        for name, values, thickness in (("temperature", temp, cells["dz"]), ("flow", flow, cells["dz_u"])):
            expected = climatology(reduced(values, thickness)[layer])
            same(saved(f"{name}_{layer}_monthly.nc"), expected)
            same(saved(f"{name}_{layer}_annual.nc"), expected.mean(axis=0))

    @pytest.mark.parametrize("name", ["temperature", "flow"])
    def test_series(self, analysed, layer, name):
        """The mean over the domain, weighted by the areas that ROMS's own pm and pn give, and that of the cell a station is in."""
        saved, temp, flow, cells = analysed
        if name == "temperature":
            values, size = reduced(temp, cells["dz"])[layer], cells["area"]
        else:
            values, size = reduced(flow, cells["dz_u"])[layer], cells["area_u"]
        area = np.where(np.isfinite(values[0]), size, 0)
        domain = (np.nan_to_num(values) * area).sum(axis=(1, 2)) / area.sum()
        kinds = [("domain", domain, 2e-5)]
        if name == "temperature":
            # (a station is half a cell from the nearest u on either side)
            kinds.append(("station", values[:, STATION[0], STATION[1]], 2e-5))
        for kind, expected, rtol in kinds:
            years = saved(f"{name}_{layer}_long_term.csv").query("kind == @kind").sort_values("year")
            months = saved(f"{name}_{layer}_seasonal.csv").query("kind == @kind").sort_values(["year", "month"])
            if kind == "domain":
                assert set(years.method) == {"pm and pn"}
            assert years.year.tolist() == [2000, 2001] and months.month.tolist() == 2 * list(range(1, 13))
            assert np.allclose(years.value, expected.reshape(2, 12).mean(axis=1), rtol=rtol, atol=1e-7)
            assert np.allclose(months.value, expected, rtol=rtol, atol=1e-7)
        if name == "temperature" or layer != "bottom":
            # and the weights matter here: the mean of the cells as they are would not pass
            assert not np.allclose(domain, np.nanmean(values, axis=(1, 2)), rtol=3e-4, atol=1e-7)


class TestAnalyze:
    def test_map_changes(self, analysed):
        saved, temp, _, cells = analysed
        for layer in ("surface", "mean"):
            years = reduced(temp, cells["dz"])[layer].reshape(2, 12, NY, NX).mean(axis=1)
            same(saved(f"temperature_{layer}_historical.nc"), years[0])
            same(saved(f"temperature_{layer}_future1.nc"), years[1])
            same(saved(f"temperature_{layer}_change1.nc"), years[1] - years[0], rtol=1e-3)

    def test_a_section_is_at_xromss_depths(self, analysed):
        saved, *_ = analysed
        section = saved("salinity_transect_1_vertical.csv").dropna()
        assert len(section) > 100 and section.depth.max() > 30
        assert np.allclose(section.value, 35 + 0.01 * section.depth, atol=2e-4)


def test_phenology_is_of_the_surface(tmp_path):
    """Its peak is in July, and that of the bottom in January."""
    days = pd.date_range("2001-01-01", "2001-12-31") + pd.Timedelta(hours=12)
    _, temp, _ = simulation(str(tmp_path / "sim" / "run_avg.nc"), dates=days)
    quietly(
        oceanval.analyze, sim_dir=str(tmp_path / "sim"), variables={"Temperature": "temp"}, n_dirs_down=0, cores=1, view=False,
        phenology={"Temperature": {"start": 2001, "end": 2001}}, out_dir=str(tmp_path), skip_unfinished=False,
    )
    [path] = glob.glob(f"{tmp_path}/oceanval_analysis/**/temperature_phenology.nc", recursive=True)
    with xr.open_dataset(path) as data:
        found = data["peak_day"].values.squeeze()
    top = temp[:, -1]
    wet = np.isfinite(top[0])
    assert np.array_equal(np.isfinite(found), wet)
    assert np.array_equal(found[wet], np.argmax(top[:, wet], axis=0) + 1)
    assert 180 < found[wet].min() and found[wet].max() < 220


LEVELS = [2.0, 5.0, 12.0]
BINS = [[0, 3], [3, 8], [8, 100]]


@pytest.fixture(scope="module")
def validated(tmp_path_factory):
    """matchup() and validate() of monthly output, with observations between the depths of its cells, as xroms has them,
    that differ from the model by known amounts: (the folder, the point observations with what the model has there, the
    model and the observations of the gridded ones)."""
    folder = tmp_path_factory.mktemp("roms")
    path, temp, _ = simulation(str(folder / "sim" / "run_his.nc"))
    cells = by_xroms(path)
    depth, (lon, lat) = cells["depth"], places()
    rng = np.random.default_rng(3)

    rows = []
    for j, i in ((2, 3), (5, 6), (7, 2), (3, 9)):
        for date, held in zip(MONTHS, temp):
            for k in range(NZ - 1):
                rows.append(dict(
                    lon=lon[j, i], lat=lat[j, i], year=date.year, month=date.month, day=date.day,
                    depth=0.25 * depth[k, j, i] + 0.75 * depth[k + 1, j, i],
                    right=0.25 * held[k, j, i] + 0.75 * held[k + 1, j, i],
                ))
    points = pd.DataFrame(rows)
    points["observation"] = points.right + 0.4 + rng.normal(0, 0.8, len(points))
    os.makedirs(folder / "points")
    points.drop(columns="right").to_csv(folder / "points" / "obs.csv", index=False)

    model = np.full((24, len(LEVELS), NY, NX), np.nan)
    for j, i in zip(*np.nonzero(np.isfinite(temp[0, 0]))):
        for month in range(24):
            model[month, :, j, i] = np.interp(LEVELS, depth[::-1, j, i], temp[month, ::-1, j, i], right=np.nan)
    # further from the model to the north, so that the areas of the cells matter
    grid = model - 0.5 - 0.3 * (lat - 42) - 0.1 * np.arange(len(LEVELS))[:, None, None]
    os.makedirs(folder / "grid")
    xr.Dataset(
        {"observation": (("time", "depth", "y", "x"), grid, {"units": "Celsius"})},
        coords={
            "time": MONTHS, "depth": ("depth", LEVELS, {"units": "m", "positive": "down", "axis": "Z"}),
            "lon": (("y", "x"), lon, {"units": "degrees_east"}), "lat": (("y", "x"), lat, {"units": "degrees_north"}),
        },
    ).to_netcdf(folder / "grid" / "obs.nc", encoding={"observation": {"_FillValue": 1e20}})

    oceanval.reset()
    oceanval.add_point_comparison(
        name="temperature", source="casts", model_variable="temp", obs_path=str(folder / "points"), vertical=True)
    oceanval.add_gridded_comparison(
        name="temperature", source="atlas", model_variable="temp", obs_path=str(folder / "grid"), obs_variable="observation",
        climatology=False, vertical=True)
    oceanval.matchup(
        sim_dir=str(folder / "sim"), start=2000, end=2001, ask=False, n_dirs_down=0, cores=1, skip_unfinished=False,
        out_dir=str(folder))
    oceanval.validate(data_dir=str(folder), out_dir=str(folder / "out"), depth_bins=BINS, test=True)
    yield folder, points, model, grid, cells["area"]
    oceanval.reset()


def statistics(model, observed, weights):
    """Bias, root mean square difference and correlation, weighted."""
    weights = weights / weights.sum()
    apart_model, apart_observed = model - (weights * model).sum(), observed - (weights * observed).sum()
    return {
        "Bias": (weights * (model - observed)).sum(), "RMSD": np.sqrt((weights * (model - observed) ** 2).sum()),
        "Correlation": (weights * apart_model * apart_observed).sum()
        / np.sqrt((weights * apart_model**2).sum() * (weights * apart_observed**2).sum()),
    }


class TestValidate:
    def test_every_page_ran(self, validated):
        pages = {os.path.basename(path): open(path).read() for path in glob.glob(
            f"{validated[0]}/out/oceanval_report/_build/html/notebooks/*.html")}
        for source in ("casts", "atlas"):
            [text] = [text for name, text in pages.items() if source in name and "temperature" in name]
            assert text.count("<img") > 1
        for name, text in pages.items():
            assert "Traceback (most recent call last)" not in text, name

    def test_points(self, validated):
        """What is matched, then the statistics the report gives of each range of depths."""
        folder, points, *_ = validated
        [path] = glob.glob(f"{folder}/oceanval_matchups/point/all/temperature/casts/casts_all_temperature.csv")
        at = ["lon", "lat", "year", "month", "depth"]
        both = pd.read_csv(path).round({key: 3 for key in at}).merge(points.round({key: 3 for key in at}), on=at)
        assert len(both) == len(points)
        assert np.allclose(both.model, both.right, atol=2e-3)
        found = pd.read_csv(folder / "out/oceanval_results/temperature_casts_depth_summary.csv")
        assert len(found) == len(BINS)
        for (low, high), row in zip(BINS, found.to_dict("records")):
            held = points[(points.depth > low) & (points.depth <= high)]
            assert row["Number of observations"] == len(held)
            for key, expected in statistics(held.right, held.observation, np.ones(len(held))).items():
                assert row[key] == pytest.approx(expected, abs=2e-3), (low, high, key)

    def test_gridded(self, validated):
        """Each range of depths has one level in it."""
        folder, _, model, grid, area = validated
        [path] = glob.glob(f"{folder}/oceanval_matchups/gridded/temperature/*vertical*.nc")
        with xr.open_dataset(path) as data:
            assert np.allclose(data["model"].values, model, atol=2e-3, equal_nan=True)
        found = pd.read_csv(folder / "out/oceanval_results/temperature_atlas_gridded_depth_summary.csv")
        assert len(found) == len(LEVELS)
        for k, row in enumerate(found.to_dict("records")):
            ok = np.isfinite(model[0, k])
            mine, theirs = model[:, k].mean(axis=0)[ok], grid[:, k].mean(axis=0)[ok]
            for key, expected in statistics(mine, theirs, area[ok]).items():
                assert row[key] == pytest.approx(expected, abs=2e-3), (LEVELS[k], key)
