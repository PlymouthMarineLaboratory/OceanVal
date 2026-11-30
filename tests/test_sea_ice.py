"""Sea-ice concentration (the ``siconc`` recipes): the NSIDC CDR made one file
(oceanval.obs_convert.nsidc), OISST's open water filled and COBE2's values
capped (oceanval.sea_ice), the recipes, the units and how a model's sea ice is
found. Results are checked with xarray, never with what OceanVal computed."""

import os

import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import obs_convert, sea_ice
from oceanval.create_recipes import RECIPE_CATALOGUE, _candidate_long_names, contents_mapping
from oceanval.parsers import find_recipe
from oceanval.quiet_nc import nc
from oceanval.unit_conversion import suggest

# ---- the NSIDC CDR ----

# NSIDC's polar stereographic grids (EPSG:3411 and 3412), as their files give them
_CRS = {
    "north": dict(straight_vertical_longitude_from_pole=-45.0, latitude_of_projection_origin=90.0,
                  standard_parallel=70.0),
    "south": dict(straight_vertical_longitude_from_pole=0.0, latitude_of_projection_origin=-90.0,
                  standard_parallel=-70.0),
}


def write_nsidc_region(path, region, value, months):
    """A small file of a region's monthly record, as NSIDC writes it: 20 x 20
    cells of 100 km about the pole, the concentration packed as a byte (x 0.01),
    with a column of land (2.54) and a pole hole (2.51) flagged."""
    x = np.arange(-950e3, 951e3, 100e3)
    y = x[::-1]
    conc = np.full((len(months), len(y), len(x)), value)
    conc[:, :, 0] = 2.54
    conc[:, 10, 10] = 2.51
    crs = xr.DataArray(
        0,
        attrs=dict(grid_mapping_name="polar_stereographic", false_easting=0.0, false_northing=0.0,
                   semi_major_axis=6378273.0, inverse_flattening=298.279411123064, **_CRS[region]),
    )
    ds = xr.Dataset(
        {
            obs_convert.NSIDC_VARIABLE: (("time", "y", "x"), conc, {"grid_mapping": "crs", "units": "1"}),
            "crs": crs,
        },
        coords={
            "time": pd.to_datetime(months),
            "x": ("x", x, {"standard_name": "projection_x_coordinate", "units": "m", "axis": "X"}),
            "y": ("y", y, {"standard_name": "projection_y_coordinate", "units": "m", "axis": "Y"}),
        },
    )
    encoding = {obs_convert.NSIDC_VARIABLE: {"dtype": "u1", "scale_factor": 0.01, "_FillValue": 255}}
    ds.to_netcdf(path, encoding=encoding)


LISTING = """<html><a href="../">../</a>
<a href="sic_{g}25_19781025-19781231_v06r00.nc">x</a>
<a href="sic_{g}25_197811-202509_v06r00.nc">x</a>
<a href="sic_{g}25_197811-202610_v06r00.nc">x</a>
<a href="sic_{g}25_19790101-19791231_v06r00.nc">x</a></html>"""


def test_the_monthly_record_is_picked_from_the_listing():
    for region, grid in obs_convert.NSIDC_REGIONS.items():
        assert obs_convert.nsidc_file(LISTING.format(g=grid), region) == f"sic_{grid}25_197811-202610_v06r00.nc"
    with pytest.raises(ValueError):
        obs_convert.nsidc_file("<html>nothing here</html>", "north")


@pytest.fixture(scope="module")
def nsidc_built(tmp_path_factory):
    """obs_convert.nsidc run on two small regions, the north with a month more
    than the south, without the network: (path of the file made, the folder)."""
    folder = str(tmp_path_factory.mktemp("nsidc"))
    sources = str(tmp_path_factory.mktemp("nsidc_sources"))
    north = os.path.join(sources, "sic_psn25_201001-201003_v06r00.nc")
    south = os.path.join(sources, "sic_pss25_201001-201002_v06r00.nc")
    write_nsidc_region(north, "north", 0.6, ["2010-01-01", "2010-02-01", "2010-03-01"])
    write_nsidc_region(south, "south", 0.3, ["2010-01-01", "2010-02-01"])
    files = {"north": north, "south": south}
    patch = pytest.MonkeyPatch()
    patch.setattr(obs_convert, "_read", lambda url: os.path.basename(files[url.split("/")[-3]]).encode())
    patch.setattr(obs_convert, "_fetch", lambda url, path: __import__("shutil").copyfile(
        files[url.split("/")[-3]], path))
    try:
        yield obs_convert.nsidc(folder), folder
    finally:
        patch.undo()


def test_nsidc_is_one_global_quarter_degree_file_of_the_months_both_regions_have(nsidc_built):
    path, _ = nsidc_built
    with xr.open_dataset(path) as ds:
        assert list(ds.data_vars) == ["siconc"]
        assert ds.siconc.attrs["units"] == "1"
        np.testing.assert_allclose(np.diff(ds.lon.values), 0.25)
        np.testing.assert_allclose(np.diff(ds.lat.values), 0.25)
        assert ds.lon.size == 1440 and ds.lat.size == 720
        assert list(pd.to_datetime(ds.time.values).month) == [1, 2]


def test_nsidc_keeps_each_regions_values_and_leaves_out_its_flags(nsidc_built):
    path, _ = nsidc_built
    with xr.open_dataset(path) as ds:
        field = ds.siconc.isel(time=0)
        north = field.where(field.lat > 0).values
        south = field.where(field.lat < 0).values
        # the cells about each pole hold that region's value, and only it: no
        # flag (2.51, 2.54) and no blend of one with ice
        assert np.isfinite(north).sum() > 1000 and np.isfinite(south).sum() > 1000
        np.testing.assert_allclose(north[np.isfinite(north)], 0.6, atol=1e-5)
        np.testing.assert_allclose(south[np.isfinite(south)], 0.3, atol=1e-5)
        # nothing far from the poles, where neither grid reaches
        assert field.where(abs(field.lat) < 60).count() == 0


def test_no_built_in_source_has_a_space_in_its_name():
    """The source is part of the matchup's file names, which CDO is given on its
    command line: "NSIDC CDR" made NSIDC's matchup fail."""
    from oceanval.parsers import recipe_list

    for recipe in recipe_list:
        assert " " not in find_recipe(recipe, start=2000, end=2001)["source"], recipe


def test_nsidc_is_the_built_in_recipes_data():
    recipe = find_recipe({"siconc": "nsidc"})
    assert recipe["obs_path"] == obs_convert.NSIDC_URL and obs_convert.is_built(recipe["obs_path"])
    assert recipe["obs_variable"] == "siconc" and recipe["climatology"] is False
    assert recipe["thredds"] is False


# ---- OISST's open water and COBE2's highest values ----


def _grid_file(path, name, values, lats, lons, times=None):
    coords = {"lat": ("lat", lats, {"units": "degrees_north", "standard_name": "latitude", "axis": "Y"}),
              "lon": ("lon", lons, {"units": "degrees_east", "standard_name": "longitude", "axis": "X"})}
    dims = ("lat", "lon")
    if times is not None:
        coords["time"] = pd.to_datetime(times)
        dims = ("time",) + dims
    xr.Dataset({name: (dims, np.asarray(values, dtype="f4"))}, coords=coords).to_netcdf(
        path, encoding={name: {"_FillValue": np.float32(1e20)}})
    return path


LATS = np.array([70.125, 70.375, 70.625])
LONS = np.array([10.125, 10.375, 10.625, 10.875])
# 1 sea, 0 land: the last column is land
MASK = np.array([[1, 1, 1, 0]] * 3, dtype="f4")


def _ice(tmp_path):
    """Two months of OISST-like ice: open water empty, as OISST leaves it."""
    nan = np.nan
    ice = np.array([
        [[0.8, nan, 0.5, nan], [nan, nan, 0.2, nan], [nan, nan, nan, nan]],
        [[0.9, 0.4, nan, nan], [nan, nan, nan, nan], [1.0, nan, nan, nan]],
    ])
    return _grid_file(str(tmp_path / "icec.nc"), "icec", ice, LATS, LONS, ["2010-01-15", "2010-02-15"]), ice


def test_open_water_is_made_0_where_the_mask_says_sea(tmp_path):
    path, ice = _ice(tmp_path)
    mask = nc.open_data(_grid_file(str(tmp_path / "mask.nc"), "lsmask", MASK[None], LATS, LONS, ["1981-09-01"]))
    ds = nc.open_data(path)
    sea_ice.fill_open_water(ds, mask)
    with xr.open_dataset(ds[0]) as found:
        values = found.icec.values
    expected = np.where(np.isnan(ice), 0.0, ice)
    expected[:, :, 3] = np.nan
    np.testing.assert_allclose(values, expected, atol=1e-6)


def test_the_mask_is_put_on_an_area_the_observations_were_cut_to(tmp_path):
    path, ice = _ice(tmp_path)
    mask = nc.open_data(_grid_file(str(tmp_path / "mask.nc"), "lsmask", MASK[None], LATS, LONS, ["1981-09-01"]))
    ds = nc.open_data(path)
    ds.crop(lon=[10.3, 11], lat=[70, 71])
    sea_ice.fill_open_water(ds, mask)
    with xr.open_dataset(ds[0]) as found:
        assert list(found.lon.values) == list(LONS[1:])
        values = found.icec.values
    expected = np.where(np.isnan(ice), 0.0, ice)[:, :, 1:]
    expected[:, :, 2] = np.nan
    np.testing.assert_allclose(values, expected, atol=1e-6)


def test_values_above_1_are_taken_as_1(tmp_path):
    values = np.array([[[1.05, 0.5, np.nan, 1.0]] * 3])
    ds = nc.open_data(_grid_file(str(tmp_path / "cobe.nc"), "icec", values, LATS, LONS, ["2010-01-15"]))
    sea_ice.cap(ds, 1)
    with xr.open_dataset(ds[0]) as found:
        np.testing.assert_allclose(found.icec.values, np.where(values > 1, 1.0, values), atol=1e-6)


def test_prepare_does_what_the_comparison_asks(tmp_path, monkeypatch):
    path, ice = _ice(tmp_path)
    mask_path = _grid_file(str(tmp_path / "mask.nc"), "lsmask", MASK[None], LATS, LONS, ["1981-09-01"])
    monkeypatch.setattr(sea_ice, "land_mask", lambda url: nc.open_data(mask_path))
    untouched = nc.open_data(path)
    sea_ice.prepare(untouched, {"obs_open_water": None, "obs_max": None})
    with xr.open_dataset(untouched[0]) as found:
        np.testing.assert_allclose(found.icec.values, ice, atol=1e-6)
    filled = nc.open_data(path)
    sea_ice.prepare(filled, {"obs_open_water": "the mask", "obs_max": 1})
    with xr.open_dataset(filled[0]) as found:
        assert np.nanmin(found.icec.values) == 0 and np.isnan(found.icec.values[:, :, 3]).all()


# ---- the recipes ----


def test_the_recipes_of_sea_ice():
    entries = {e["recipe"]: e for e in RECIPE_CATALOGUE if e["variable"] == "siconc"}
    assert set(entries) == {"cobe2", "oisst", "nsidc"}
    assert {e["units"] for e in entries.values()} == {"1"}
    # COBE2's sea ice ends in 2019, its sea surface temperature does not
    assert entries["cobe2"]["coverage"]["range"] == (1850, 2019)
    sst = next(e for e in RECIPE_CATALOGUE if e["variable"] == "temperature" and e["recipe"] == "cobe2")
    assert sst["coverage"]["range"] == (1850, None)
    oisst = find_recipe({"siconc": "oisst"})
    assert oisst["obs_variable"] == "icec" and oisst["obs_open_water"] == sea_ice.OISST_LAND_MASK
    assert oisst["obs_path"].endswith("noaa.oisst.v2.highres/icec.mon.mean.nc")
    cobe2 = find_recipe({"siconc": "cobe2"})
    assert cobe2["obs_variable"] == "icec" and cobe2["obs_max"] == 1
    assert cobe2["obs_path"].endswith("COBE2/icec.mon.mean.nc")
    # temperature from the same servers is untouched
    assert "obs_open_water" not in find_recipe({"temperature": "oisst"})


def test_oisst_is_ticked_for_sea_ice_by_default():
    """The first catalogue entry is the default: OISST, as COBE2's ice ends in 2019."""
    from oceanval.create_recipes import _preferred_entries

    assert _preferred_entries({"siconc": "siconc"}, "global")["siconc"]["recipe"] == "oisst"


def test_a_comparison_keeps_what_its_recipe_asks_only_for_oceanvals_own_data():
    from oceanval.parsers import definitions

    oceanval.reset()
    try:
        oceanval.add_gridded_comparison(model_variable="siconc", recipe={"siconc": "oisst"}, file_check=False)
        comparison = definitions["siconc"].gridded_comparisons["OISST"]
        assert comparison["obs_open_water"] == sea_ice.OISST_LAND_MASK and comparison["obs_max"] is None
        oceanval.reset()
        oceanval.add_gridded_comparison(model_variable="siconc", recipe={"siconc": "oisst"},
                                        obs_path="mine/icec.nc", file_check=False)
        comparison = definitions["siconc"].gridded_comparisons["OISST"]
        assert comparison["obs_open_water"] is None
    finally:
        oceanval.reset()


@pytest.mark.parametrize(
    "obs, model, status, multiplier",
    [("1", "1", "same", 1), ("1", "%", "convert", 100), ("1", "percent", "convert", 100),
     ("%", "1", "convert", 0.01), ("fr", "fraction", "same", 1), ("1", "m", "unknown", None)],
)
def test_the_units_of_sea_ice(obs, model, status, multiplier):
    found = suggest("siconc", obs, model)
    assert found["status"] == status and found["multiplier"] == multiplier


def test_a_ratio_of_another_variable_is_still_not_converted():
    assert suggest("salinity", "1", "1e-3")["status"] == "same"
    assert suggest("o2sat", "percent", "1")["status"] == "unknown"


# ---- a model's sea ice ----

# NEMO-SI3's names, as the SE-NEMO run writes them
SI3 = {
    "siconc": "Sea-ice area fraction",
    "soicecov": "Ice fraction",
    "siconcat": "Sea-ice concentration per category",
    "simsk15": "Ice mask (0 if ice conc. lower than 15%, 1 otherwise)",
    "simsk": "Fraction of time steps with sea ice",
    "siapnd": "melt pond concentration",
    "siapncat": "Ice melt pond grid fraction",
    "sithic": "Sea-ice thickness",
    "albedo": "Mean albedo over sea ice and ocean",
    "fsitherm": "Water flux due to freezing/melting",
    "sohflisf": "Ice shelf latent heat flux",
}


def test_the_sea_ice_fraction_is_found_and_not_its_categories_masks_or_ponds():
    contents = pd.DataFrame({"variable": list(SI3), "long_name": list(SI3.values())})
    found = _candidate_long_names("siconc", contents)
    assert sorted(found) == ["Ice fraction", "Sea-ice area fraction"]
    cmip = pd.DataFrame({"variable": ["siconc"], "long_name": ["Sea-Ice Area Percentage (Ocean Grid)"]})
    assert _candidate_long_names("siconc", cmip) == ["Sea-Ice Area Percentage (Ocean Grid)"]


def test_an_icemod_file_gives_its_sea_ice_fraction():
    names = {k: v for k, v in SI3.items() if k != "soicecov"}
    # the per-category fields are on an axis that looks like levels
    contents = pd.DataFrame({
        "variable": list(names),
        "long_name": list(names.values()),
        "nlevels": [5 if name.endswith("cat") else 1 for name in names],
    })
    mapping, _ = contents_mapping(contents)
    assert mapping["siconc"] == "siconc"
    # sea ice is not taken for the ocean's temperature or salinity
    assert mapping.get("temperature") is None


# ---- the report's maps of the polar regions (oceanval.polar_maps) ----


def _global_field(path, north=True, south=True):
    lats = np.arange(-89.5, 90, 1.0)
    lons = np.arange(-179.5, 180, 1.0)
    values = np.full((1, lats.size, lons.size), np.nan)
    if north:
        values[0, lats > 60] = 0.8
    if south:
        values[0, lats < -60] = 0.4
    values[0, abs(lats) < 30] = 0.0
    return _grid_file(path, "model", values, lats, lons, ["2010-01-15"])


def test_a_sea_ice_map_is_a_panel_for_each_pole(tmp_path):
    from oceanval import polar_maps

    ds = nc.open_data(_global_field(str(tmp_path / "both.nc")))
    panels, var = polar_maps.panels(ds, {"Model": "model", "Observation": "model"})
    assert list(panels) == ["Model, Arctic", "Observation, Arctic", "Model, Antarctic", "Observation, Antarctic"]
    assert var == ["model"] * 4
    for title, part in panels.items():
        with xr.open_dataset(part[0]) as found:
            lat = found.lat.values
            if "Arctic" in title and "Antarctic" not in title:
                assert lat.min() >= 40 and lat.max() <= 90
            else:
                assert lat.max() <= -55
    assert polar_maps.is_polar("siconc") and not polar_maps.is_polar("temperature")
    assert "Arctic" in polar_maps.note("siconc") and polar_maps.note("temperature") == ""


def test_a_pole_with_no_data_has_no_panel(tmp_path):
    from oceanval import polar_maps

    ds = nc.open_data(_global_field(str(tmp_path / "north.nc"), south=False))
    panels, _ = polar_maps.panels(ds, {"": "model"})
    assert list(panels) == ["Arctic"]
    neither = nc.open_data(_global_field(str(tmp_path / "neither.nc"), north=False, south=False))
    assert polar_maps.panels(neither, {"": "model"}) is None


def test_a_file_without_units_has_none_written():
    from oceanval import unit_display
    from oceanval.tidiers import fix_unit

    for absent in (None, "None", "nan"):
        assert fix_unit(absent) == "" and unit_display.mathtext(absent) == ""
    assert fix_unit("1") == "1"


# ---- a global NEMO ORCA grid's halo (gridded._orca_halo) ----


def _orca_like(path, halo=True):
    """A small global curvilinear grid, 2 degrees, its columns starting at 73E
    as eORCA025's do, with ORCA's two halo columns (the first repeats the last
    but one, the second the last) if halo, and a row of land NEMO did not
    compute (-1 longitudes in the halo)."""
    lons = (73.0 + 2.0 * np.arange(180) + 180) % 360 - 180
    if halo:
        lons = np.concatenate([lons[-1:], lons, lons[:1]])
    lats = np.arange(-79.0, 80.0, 2.0)
    lon2, lat2 = np.meshgrid(lons, lats)
    lon2[5, [0, -1]] = -1.0
    values = np.ones((1,) + lon2.shape)
    # each cell's corners, as NEMO writes them (bounds_nav_lon/lat)
    corners_lon = np.stack([lon2 - 1, lon2 + 1, lon2 + 1, lon2 - 1], axis=-1)
    corners_lat = np.stack([lat2 - 1, lat2 - 1, lat2 + 1, lat2 + 1], axis=-1)
    xr.Dataset(
        {
            "tos": (("time", "y", "x"), values, {"coordinates": "nav_lat nav_lon"}),
            "bounds_nav_lon": (("y", "x", "nvertex"), corners_lon),
            "bounds_nav_lat": (("y", "x", "nvertex"), corners_lat),
        },
        coords={
            "time": pd.to_datetime(["2010-01-15"]),
            "nav_lon": (("y", "x"), lon2, {"units": "degrees_east", "standard_name": "longitude", "bounds": "bounds_nav_lon"}),
            "nav_lat": (("y", "x"), lat2, {"units": "degrees_north", "standard_name": "latitude", "bounds": "bounds_nav_lat"}),
        },
    ).to_netcdf(path)
    return path


def test_an_orca_halo_is_found_and_only_on_an_orca_grid(tmp_path):
    from oceanval.gridded import _orca_halo

    with xr.open_dataset(_orca_like(str(tmp_path / "orca.nc"))) as ds:
        assert _orca_halo(ds) == (182, 80)
    with xr.open_dataset(_orca_like(str(tmp_path / "plain.nc"), halo=False)) as ds:
        assert _orca_halo(ds) is None


def test_an_orca_grid_loses_its_two_halo_columns_and_nothing_else(tmp_path):
    """Its first column repeats its last but one, which kept CDO from regridding
    the cells beside it (a column with no model value at 72.6E for eORCA025,
    checked on the SE-NEMO run: a regular grid like this one does not show it)."""
    from oceanval.gridded import _without_orca_halo

    for halo, width in ((True, 180), (False, 180)):
        path = _orca_like(str(tmp_path / f"orca_{halo}.nc"), halo=halo)
        ds = nc.open_data(path, checks=False)
        with xr.open_dataset(path) as coords:
            _without_orca_halo(ds, coords)
        ds.run()
        with xr.open_dataset(ds[0]) as out, xr.open_dataset(path) as before:
            assert out.sizes["x"] == width and out.sizes["y"] == before.sizes["y"]
            # the columns kept are the grid's own, in order
            kept = before.nav_lon.values[:, 1:-1] if halo else before.nav_lon.values
            np.testing.assert_allclose(out.nav_lon.values, kept)
