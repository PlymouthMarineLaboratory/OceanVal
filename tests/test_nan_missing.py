"""Model output with land and a missing value of NaN, as files xarray wrote have.

CDO 2.4.1 regrids nothing from such a field, and its spatial means and sums are missing, so everything
that does either asks for a finite missing value first (oceanval.surface.finite_missing). CDO 2.5 is
right either way: a fault here only shows with 2.4.1 on the PATH.
"""

import glob
import os

import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import analysis, domain_mask, surface, totals
from oceanval.quiet_nc import nc
from simulations import (
    ANALYSIS_LATS,
    ANALYSIS_LEVEL_VALUES,
    ANALYSIS_LONS,
    write_analysis_regions,
    write_analysis_simulation,
)

YEARS = (2012, 2013)
EAST_WEST = 0.5
# the surface of the simulation is this plus the month, and EAST_WEST for each column east of the middle one
SURFACE = ANALYSIS_LEVEL_VALUES[0]
LAT, LON = np.array(ANALYSIS_LATS), np.array(ANALYSIS_LONS)
COLUMNS = EAST_WEST * (np.arange(LON.size) - LON.size // 2)
# the south-west corner is land
WET = np.ones((LAT.size, LON.size), dtype=bool)
WET[0, 0] = False


def beside_land(lat, lon):
    """The places with no value once interpolated (bilinear), as the land is one of the four cells around them."""
    return (lat[:, None] <= LAT[1]) & (lon[None, :] <= LON[1])


@pytest.fixture(scope="module")
def sim(tmp_path_factory):
    root = str(tmp_path_factory.mktemp("land") / "sim")
    write_analysis_simulation(root, years=YEARS, daily=False, east_west=EAST_WEST)
    for path in glob.glob(os.path.join(root, "*", "*grid_T.nc")):
        with xr.open_dataset(path, decode_times=False) as ds:
            ds = ds.load()
        ds["thetao"] = ds["thetao"].where(xr.DataArray(WET, dims=("lat", "lon"))).transpose("time", "deptht", "lat", "lon")
        os.remove(path)
        ds.to_netcdf(path, encoding={"thetao": {"_FillValue": np.float32("nan")}})
    return root


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    oceanval.reset()
    yield str(tmp_path)
    oceanval.reset()


def surface_of(sim):
    """The surface of the first year, read from its first level."""
    ds = nc.open_data(glob.glob(os.path.join(sim, str(YEARS[0]), "*grid_T.nc"))[0], checks=False)
    surface.choose(ds, ["thetao"], True)
    return ds


def area_mean(month, wanted):
    """The area-weighted mean of the surface over the wet cells in wanted. The area of a cell of a regular
    grid goes with the difference of the sines of its edges."""
    edges = np.deg2rad([LAT - 0.5, LAT + 0.5])
    weights = (np.sin(edges[1]) - np.sin(edges[0]))[:, None] * (WET & wanted)
    return ((SURFACE + month + COLUMNS[None, :]) * weights).sum() / weights.sum()


def test_a_gridded_matchup_has_the_cells_with_water(sim, out):
    lat, lon = np.arange(50.0, 53.01, 0.5), np.arange(-4.0, 0.01, 0.5)
    times = [np.datetime64(f"{year}-{month:02d}-15", "ns") for year in YEARS for month in range(1, 13)]
    xr.Dataset(
        {"sst": (("time", "lat", "lon"), np.full((24, lat.size, lon.size), 10, "f4"), {"units": "degC"})},
        coords={
            "time": times,
            "lat": ("lat", lat, {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", lon, {"units": "degrees_east", "standard_name": "longitude"}),
        },
    ).to_netcdf("obs.nc")
    oceanval.add_gridded_comparison(
        name="temperature", obs_path=os.path.join(out, "obs.nc"), source="foo", model_variable="thetao",
        obs_variable="sst", climatology=False, start=2012, end=2013,
    )
    oceanval.matchup(sim_dir=sim, start=2012, end=2013, n_dirs_down=1, out_dir=out, ask=False, cores=1)
    with xr.open_dataset("oceanval_matchups/gridded/temperature/foo_temperature_surface.nc") as ds:
        july = ds.model.values[6]
    dry = beside_land(lat, lon)
    assert (np.isnan(july) == dry).all()
    expected = SURFACE + 7 + EAST_WEST * (lon + 2)
    np.testing.assert_allclose(july[~dry], np.broadcast_to(expected, july.shape)[~dry], atol=1e-4)


@pytest.mark.parametrize("vertical", [False, True])
def test_a_point_matchup_has_a_value_for_each_cast(sim, out, vertical):
    casts = [(lon, lat, 2012, month, 15, 0.5, 10.0) for lon in (-3.1, -0.2) for lat in (51.1, 52.8) for month in (2, 8)]
    pd.DataFrame(casts, columns=["lon", "lat", "year", "month", "day", "depth", "observation"]).to_csv("obs.csv", index=False)
    oceanval.add_point_comparison(
        name="temperature", source="foo", model_variable="thetao", obs_path=os.path.join(out, "obs.csv"), vertical=vertical
    )
    oceanval.matchup(
        sim_dir=sim, start=2012, end=2013, n_dirs_down=1, out_dir=out, ask=False, cores=1, thickness="z_level"
    )
    layer = "all" if vertical else "surface"
    found = pd.read_csv(glob.glob(f"oceanval_matchups/point/**/foo_{layer}_temperature.csv", recursive=True)[0])
    assert len(found) == len(casts)
    # interpolated between the columns, which rise steadily to the east
    np.testing.assert_allclose(found.model, SURFACE + found.month + EAST_WEST * (found.lon + 2), atol=1e-4)


def test_the_series_have_the_domain_and_every_region(sim, out):
    regions = os.path.join(out, "regions.nc")
    write_analysis_regions(regions)
    rows = {"Temperature": {"start": 2012, "end": 2013, "surface": True}}
    oceanval.analyze(
        sim_dir=sim, variables={"Temperature": "thetao"}, seasonal=rows, n_dirs_down=1, out_dir=out, view=False,
        cores=1, subregions=regions,
    )
    found = pd.read_csv(os.path.join(out, analysis.FOLDER, analysis.RESULTS, "temperature_surface_seasonal.csv"))
    assert set(found.name) == {"Full Domain", "West", "East"}
    july = found[(found.year == 2012) & (found.month == 7)].set_index("name").value
    # the domain's mean is of the model's own grid, and a region's of the model interpolated to the regions'
    kept = ~beside_land(LAT, LON)
    for name, wanted in (("Full Domain", WET), ("West", kept & (COLUMNS < 0)), ("East", kept & (COLUMNS > 0))):
        assert july[name] == pytest.approx(area_mean(7, wanted), abs=1e-3), name


def test_a_total_is_of_the_cells_with_water(sim):
    found = totals.field_series(surface_of(sim), "thetao")
    assert len(found) == 12
    assert (found.total / found.area).tolist() == pytest.approx([area_mean(m, WET) for m in range(1, 13)], abs=1e-3)


def test_a_domain_mask_on_another_grid_keeps_the_model(sim, tmp_path):
    lat, lon = np.arange(51.0, 52.6, 0.5), np.arange(-3.0, -0.9, 0.5)
    path = str(tmp_path / "mask.nc")
    xr.Dataset(
        {"mask": (("lat", "lon"), np.ones((lat.size, lon.size), "f4"))},
        coords={
            "lat": ("lat", lat, {"units": "degrees_north", "standard_name": "latitude"}),
            "lon": ("lon", lon, {"units": "degrees_east", "standard_name": "longitude"}),
        },
    ).to_netcdf(path)
    ds = domain_mask.mask_gridded(surface_of(sim), {"path": path, "method": "nn"})
    with xr.open_dataset(ds[0]) as masked:
        values = masked.thetao.values.squeeze()
    assert values.shape == (12, lat.size, lon.size)
    assert np.isfinite(values).all()
