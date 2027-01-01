"""The means of ROMS output are weighted by the areas ROMS itself has, 1 / (pm * pn), where its files have them, and otherwise by
those worked out from where the middles of its cells are, as any other model's. The pm here are not what the places of the cells
say, so that which of the two was used shows. What is expected is numpy's."""

import glob
import os

import netCDF4
import numpy as np
import pytest
import xarray as xr

import oceanval
from oceanval import analysis_series, cell_areas, compat_check, mean_method, roms, skill, totals
from oceanval.quiet_nc import nc

NY, NX = 9, 12
POINTS = {"temp": ("eta_rho", "xi_rho"), "u": ("eta_rho", "xi_u"), "v": ("eta_v", "xi_rho")}


@pytest.fixture(autouse=True)
def _in_a_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)


def half_way(values, name):
    if name == "u":
        return (values[:, 1:] + values[:, :-1]) / 2
    return (values[1:] + values[:-1]) / 2 if name == "v" else values


def grid(west=-20.0):
    """Where the cells are, on a grid that is turned, and their pm and pn, with the land."""
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    lon = (west + 0.2 * i - 0.06 * j + 180) % 360 - 180
    lat = 50 + 0.13 * j + 0.04 * i
    pm, pn = 1 / (9000 + 4000 * np.sin(i * 1.1 + j)), 1 / (12000 + 3000 * np.cos(i - j))
    wet = np.ones((NY, NX), dtype=bool)
    wet[:3, :4] = wet[6, 7] = False
    return lon, lat, pm, pn, wet


def field(name):
    """One of POINTS in every cell, and where there is water."""
    i, j = np.meshgrid(np.arange(float(NX)), np.arange(float(NY)))
    wet = half_way(grid()[4].astype(float), name) == 1
    return half_way(10 + 0.7 * i + 0.4 * j + np.sin(i * j), name), wet


def areas(name):
    _, _, pm, pn, _ = grid()
    return 1 / (half_way(pm, name) * half_way(pn, name))


def write(path="sim/his.nc", sizes=True, beside=False, west=-20.0, change=None):
    """Output of two times, with pm and pn in it, or in a grid file beside it, or nowhere. change is given them first."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lon, lat, pm, pn, wet = grid(west)
    held = {"pm": pm.copy(), "pn": pn.copy()}
    if change:
        change(held, wet)
    with netCDF4.Dataset(path, "w") as data:
        for dim, size in (("ocean_time", None), ("eta_rho", NY), ("xi_rho", NX), ("xi_u", NX - 1), ("eta_v", NY - 1)):
            data.createDimension(dim, size)
        time = data.createVariable("ocean_time", "f8", ("ocean_time",))
        time.units, time[:] = "days since 2000-01-01", [15, 45]
        for name, dims in POINTS.items():
            at = {"temp": "rho"}.get(name, name)
            for one, values, units in (("lon", lon, "degrees_east"), ("lat", lat, "degrees_north")):
                if one == "lon":
                    values = (values - west + 180) % 360 - 180 + west
                place = data.createVariable(f"{one}_{at}", "f8", dims)
                place.units = units
                place[:] = (half_way(values, name) + 180) % 360 - 180 if one == "lon" else half_way(values, name)
            variable = data.createVariable(name, "f4", ("ocean_time", *dims), fill_value=1e20)
            variable.coordinates, variable.units = f"lon_{at} lat_{at}", "1"
            values, there = field(name)
            variable[:] = np.stack([np.where(there, values, 1e20)] * 2)
    if sizes:
        with netCDF4.Dataset("sim/his_grd.nc", "w") if beside else netCDF4.Dataset(path, "a") as data:
            if beside:
                data.createDimension("eta_rho", NY)
                data.createDimension("xi_rho", NX)
                for name, values in (("lon_rho", lon), ("lat_rho", lat)):
                    data.createVariable(name, "f8", ("eta_rho", "xi_rho"))[:] = values
            for name, values in held.items():
                data.createVariable(name, "f8", ("eta_rho", "xi_rho"))[:] = values
    return path


def opened(path, name):
    """The variable as OceanVal has read it: the sizes are not with it, only what says where they are."""
    ds = nc.open_data(path, checks=False)
    ds.subset(variables=name)
    roms.keep_sizes(ds, path)
    ds.run()
    return ds


def mean(ds, name):
    with xr.open_dataset(ds[0]) as data:
        assert "pm" not in data.variables
    values, record = analysis_series.robust_spatial_mean(ds, name, 2, facts=True)
    return float(values[0]), record


@pytest.mark.parametrize("name", POINTS)
@pytest.mark.parametrize("beside", [False, True], ids=["in the output", "in a grid file"])
def test_the_mean_is_by_romss_own_areas(name, beside):
    found, record = mean(opened(write(beside=beside), name), name)
    values, there = field(name)
    weights = areas(name)[there]
    assert found == pytest.approx(np.average(values[there], weights=weights), rel=1e-6)
    assert found != pytest.approx(values[there].mean(), rel=1e-3)
    assert record["route"] == mean_method.ROMS and record["cells"] == [there.sum()] * 2
    assert record["area_km2"] == pytest.approx([weights.sum() / 1e6] * 2, rel=1e-5)
    assert "pm and pn" in mean_method.statement(record)


@pytest.mark.parametrize("name", POINTS)
def test_over_the_dateline(name):
    found, record = mean(opened(write(west=179.0), name), name)
    values, there = field(name)
    assert record["route"] == mean_method.ROMS
    assert found == pytest.approx(np.average(values[there], weights=areas(name)[there]), rel=1e-6)


@pytest.mark.parametrize("name", POINTS)
def test_a_box_of_the_grid_has_its_own_cells(name):
    ds = opened(write(), name)
    ds.cdo_command("selindexbox,5,10,3,8")
    ds.run()
    found, record = mean(ds, name)
    values, there = (one[2:8, 4:10] for one in field(name))
    assert record["route"] == mean_method.ROMS
    assert found == pytest.approx(np.average(values[there], weights=areas(name)[2:8, 4:10][there]), rel=1e-6)


def _nothing_in_the_water(held, wet):
    held["pm"][5, 5] = 0


def _missing_in_the_water(held, wet):
    held["pn"][5, 5] = np.nan


FALLBACKS = {
    "no pm or pn": {"sizes": False}, "one is 0 in the water": {"change": _nothing_in_the_water},
    "one is missing in the water": {"change": _missing_in_the_water},
}


@pytest.mark.parametrize("how", FALLBACKS)
def test_without_usable_sizes_the_areas_are_by_the_middles_of_the_cells(how):
    """As they were for all ROMS output before."""
    path = write(**FALLBACKS[how])
    found, record = mean(opened(path, "temp"), "temp")
    plain = nc.open_data(path, checks=False)
    plain.subset(variables="temp")
    plain.run()
    assert record["route"] == mean_method.CENTRES
    assert found == mean(plain, "temp")[0]


def test_sizes_missing_on_land_alone_will_do():
    def on_land(held, wet):
        held["pm"][~wet] = np.nan
        held["pn"][~wet] = 0

    found, record = mean(opened(write(change=on_land), "temp"), "temp")
    values, there = field("temp")
    assert record["route"] == mean_method.ROMS
    assert found == pytest.approx(np.average(values[there], weights=areas("temp")[there]), rel=1e-6)


def test_cells_that_are_not_romss_any_more():
    """Regridded, or a grid file of another model of the same size: the sizes are not of these cells."""
    ds = opened(write(), "temp")
    ds.to_latlon(lon=[-19.5, -18.5], lat=[50.3, 51], res=0.1)
    ds.run()
    assert mean(ds, "temp")[1]["route"] not in (mean_method.ROMS, mean_method.CENTRES)
    ds = opened(write(), "temp")
    moved = write("other/his.nc", west=-25.0)
    ds.cdo_command(f"setattribute,{roms.SIZES}={os.path.abspath(moved)}")
    ds.run()
    assert mean(ds, "temp")[1]["route"] == mean_method.CENTRES


def test_a_report_whose_model_output_has_gone():
    path = write()
    ds = opened(path, "temp")
    os.remove(path)
    assert mean(ds, "temp")[1]["route"] == mean_method.CENTRES


def test_a_folder_with_a_space_and_a_comma():
    assert mean(opened(write("my run, 2/his.nc"), "temp"), "temp")[1]["route"] == mean_method.ROMS


def test_other_models_are_left_alone():
    path = write()
    with xr.open_dataset(path) as data:
        data.load().rename({"eta_rho": "y", "xi_rho": "x"}).to_netcdf("nemo.nc")
    assert roms.sizes_file("nemo.nc") is None and roms.sizes_file("nothing.nc") is None


def test_a_total():
    frame = totals.field_series(opened(write(), "temp"), "temp")
    values, there = field("temp")
    assert frame.total[0] == pytest.approx((values * areas("temp"))[there].sum(), rel=1e-6)
    assert frame.attrs["mean_method"]["route"] == mean_method.ROMS


@pytest.mark.parametrize("sizes", [True, False])
def test_the_statistics_of_a_gridded_matchup(sizes):
    """Without the sizes they are weighted by the cosine of the latitude, as for any model with no corners."""
    path = write(sizes=sizes)
    ds = opened(path, "temp")
    ds.rename({"temp": "model"})
    ds.assign(observation=lambda x: x.model * x.model / 10)
    ds.run()
    found = skill.stats_from_sums(skill.sums(ds))
    values, there = field("temp")
    weights = (areas("temp") if sizes else np.cos(np.radians(grid()[1])))[there]
    apart = (values - values**2 / 10)[there]
    assert found["bias"] == pytest.approx(np.average(apart, weights=weights), rel=1e-5)
    assert found["rmsd"] == pytest.approx(np.sqrt(np.average(apart**2, weights=weights)), rel=1e-5)


def test_the_compatibility_check_says_so():
    told = []
    compat_check.run(write(), told.append, variable="temp")
    [said] = [each for each in told if each.get("key") == "mean" and each.get("status") == compat_check.OK]
    assert "pm and pn" in said["message"]


def test_the_grid_is_read_once(monkeypatch):
    ds, calls = opened(write(), "temp"), []
    real = roms.areas_at
    monkeypatch.setattr(roms, "areas_at", lambda *args: calls.append(1) or real(*args))
    cell_areas._known.clear()
    for _ in range(2):
        mean(ds, "temp")
    assert len(calls) == 1


@pytest.mark.parametrize("sizes", [True, False], ids=["pm and pn", "estimated"])
def test_the_report_has_a_page_on_how_its_means_were_made(sizes):
    """It says what was done for this report's means, and nothing of what was not."""
    write(sizes=sizes)
    years = {"Temperature": {"start": 2000, "end": 2000, "surface": True}}
    oceanval.analyze(
        "sim", {"Temperature": "temp"}, long_term=years, n_dirs_down=0, cores=1, view=False, skip_unfinished=False)
    pages = {os.path.basename(path): open(path).read() for path in glob.glob(
        "oceanval_analysis/report/_build/html/notebooks/*.html")}
    page = pages.pop("spatial_means.html")
    assert len(pages) == 2
    for name, text in pages.items():
        # in the words beside the mean, and the list of pages
        assert text.count('href="spatial_means.html"') == 2, name
    assert "Traceback" not in page and "What was done in this report" in page and "<strong>Temperature</strong> (surface)" in page
    assert str(field("temp")[1].sum()) in page and "sufficient information" not in page and "FVCOM" not in page
    drawings = page.count('src="data:image/png;base64,iVBOR')
    if sizes:
        assert drawings == 0 and "1 / (<code>pm</code>" in page and "How the area of a cell was estimated" not in page
    else:
        assert drawings == 1 and "one cell of the model's own grid" in page and "generic example" not in page
        assert "How the area of a cell was estimated" in page and "1 / (<code>pm</code>" not in page


def test_so_has_that_of_a_comparison():
    write(sizes=True)
    os.rename("sim", "known")
    write(sizes=False)
    oceanval.compare_simulations(
        simulations=[{"name": name, "sim_dir": folder, "n_dirs_down": 0} for name, folder in (("Known", "known"), ("Rough", "sim"))],
        variables={"Temperature": "temp"}, long_term={"Temperature": {"start": 2000, "end": 2000, "surface": True}},
        cores=1, view=False, skip_unfinished=False)
    [path] = glob.glob("oceanval_*/report/_build/html/notebooks/spatial_means.html")
    with open(path) as file:
        page = file.read()
    assert "Traceback" not in page and ">Rough</td>" in page and ">Known</td>" in page
    assert "<strong>Temperature in Known</strong>" in page and "<strong>Temperature in Rough</strong>" in page
    for other in glob.glob(os.path.join(os.path.dirname(path), "0*.html")):
        with open(other) as file:
            assert file.read().count('href="spatial_means.html"') == 2, other
