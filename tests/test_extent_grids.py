"""Where a model's cells are on every kind of grid CF allows (oceanval.extent.find), and that what matchup, validate and
analyze do with it is right: each file here is of a field that is a known function of the true longitude and latitude, so
a value put in the wrong place is wrong."""

import glob
import os

import netCDF4
import numpy as np
import pandas as pd
import pytest
import xarray as xr

import oceanval
from oceanval import analysis_plots, analysis_series, extent, gridded, matchall, surface
from oceanval.quiet_nc import nc

FILL = 1e20
TIMES = 2
LON, LAT = np.arange(-20, 13.1, 1.0), np.arange(40, 65.1, 1.0)
EAST = {"standard_name": "longitude", "units": "degrees_east"}
NORTH = {"standard_name": "latitude", "units": "degrees_north"}


def field(lon, lat):
    """The value at a place: smooth, and the same either side of the dateline."""
    lon, lat = np.radians(lon), np.radians(lat)
    return 10 + 4 * np.sin(lat) + 3 * np.cos(lon) * np.cos(lat) + 2 * np.sin(lon) * np.cos(lat)


def write(path, dims, lon, lat, coordinates, attrs=None, times=TIMES):
    """A netCDF file of thetao on dims ({name: size}), whose cells are really at lon and lat, saying of it what
    coordinates does: [(name, dimensions, values, attributes)]."""
    shape = tuple(dims.values())
    with netCDF4.Dataset(path, "w") as data:
        data.createDimension("time", None)
        for name, size in dims.items():
            data.createDimension(name, size)
        time = data.createVariable("time", "f8", ("time",))
        time.setncatts({"units": "days since 2000-01-01", "calendar": "standard", "standard_name": "time", "axis": "T"})
        time[:] = 15 + 30.4 * np.arange(times)
        # the field comes after the coordinates: what CDO makes of a grid is told by the first variable on it
        for name, on, values, about in coordinates:
            values = np.asarray(values)
            for dim, size in zip(on, values.shape):
                if dim not in data.dimensions:
                    data.createDimension(dim, size)
            variable = data.createVariable(name, values.dtype, on)
            variable.setncatts(about)
            variable[...] = values
        thetao = data.createVariable("thetao", "f4", ("time", *dims), fill_value=FILL)
        thetao.setncatts({"units": "degC", "long_name": "temperature", **(attrs or {})})
        values = field(np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)).reshape(shape)
        thetao[:] = np.broadcast_to(np.where(np.isfinite(values), values, FILL), (times, *shape))
    return str(path), np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)


def axes(path, lon=LON, lat=LAT, names=("lon", "lat"), east=EAST, north=NORTH):
    """A grid of rows of latitude and columns of longitude."""
    where = np.meshgrid(lon, lat)
    return write(path, {names[1]: lat.size, names[0]: lon.size}, *where,
                 [(names[0], (names[0],), lon, east), (names[1], (names[1],), lat, north)])


def bent():
    i, j = np.meshgrid(np.arange(34.0), np.arange(26.0))
    return -20 + i + 0.1 * j, 40 + j + 0.1 * i


def true_places(across, up, pole_lat, pole_lon, prime=0.0):
    """The places of a rotated grid's cells, by the formula CORDEX and COSMO give, not by pyproj. prime is CF's
    north_pole_grid_longitude: the true north pole's longitude on the rotated grid."""
    x, y = np.meshgrid(across, up)
    x, y, p, q = np.radians(x - prime), np.radians(y), np.radians(pole_lat), np.radians(pole_lon)
    lat = np.arcsin(np.sin(y) * np.sin(p) + np.cos(y) * np.cos(x) * np.cos(p))
    inner = -np.sin(p) * np.cos(x) * np.cos(y) + np.cos(p) * np.sin(y)
    one = np.sin(q) * inner - np.cos(q) * np.sin(x) * np.cos(y)
    two = np.cos(q) * inner + np.sin(q) * np.sin(x) * np.cos(y)
    return np.degrees(np.arctan2(one, two)), np.degrees(lat)


def rotated(path, places="absent", pole=(39.25, -162.0), prime=0.0, mapping=True, half=(15, 12), standard=True,
            units=("degrees", "degrees")):
    """A rotated grid whose true longitudes and latitudes are "named" by the field's coordinates attribute, there but
    "unnamed", or "absent"."""
    across, up = np.arange(-half[0], half[0] + 0.1), np.arange(-half[1], half[1] + 0.1)
    lon, lat = true_places(across, up, *pole, prime)
    about = [{"units": units[0], "axis": "X", "long_name": "longitude in rotated pole grid"},
             {"units": units[1], "axis": "Y", "long_name": "latitude in rotated pole grid"}]
    if standard:
        about[0]["standard_name"], about[1]["standard_name"] = "grid_longitude", "grid_latitude"
    coordinates = [("rlon", ("rlon",), across, about[0]), ("rlat", ("rlat",), up, about[1])]
    attrs = {}
    if mapping:
        pole = {"grid_mapping_name": "rotated_latitude_longitude", "grid_north_pole_latitude": pole[0],
                "grid_north_pole_longitude": pole[1], **({"north_pole_grid_longitude": prime} if prime else {})}
        coordinates.append(("rotated_pole", (), np.int32(0), pole))
        attrs["grid_mapping"] = "rotated_pole"
    if places != "absent":
        coordinates += [("lon", ("rlat", "rlon"), lon, EAST), ("lat", ("rlat", "rlon"), lat, NORTH)]
    if places == "named":
        attrs["coordinates"] = "lon lat"
    return write(path, {"rlat": up.size, "rlon": across.size}, lon, lat, coordinates, attrs)


LAMBERT = {"grid_mapping_name": "lambert_conformal_conic", "standard_parallel": [35.0, 60.0],
           "longitude_of_central_meridian": 0.0, "latitude_of_projection_origin": 50.0, "false_easting": 0.0,
           "false_northing": 0.0, "earth_radius": 6371000.0}


def lambert_places(x, y):
    """Snyder's formulas 15-1 to 15-11 for the sphere, not pyproj."""
    one, two, origin = np.radians([35.0, 60.0, 50.0])

    def t(lat):
        return np.tan(np.pi / 4 + lat / 2)

    n = np.log(np.cos(one) / np.cos(two)) / np.log(t(two) / t(one))
    f = np.cos(one) * t(one) ** n / n
    rho0 = 6371000.0 * f / t(origin) ** n
    x, y = np.meshgrid(x, y)
    rho = np.hypot(x, rho0 - y)
    return np.degrees(np.arctan2(x, rho0 - y) / n), np.degrees(2 * np.arctan((6371000.0 * f / rho) ** (1 / n)) - np.pi / 2)


def projected(path, units="m", mapping=True):
    side = np.arange(-1.5e6, 1.51e6, 1e5)
    lon, lat = lambert_places(side, side)
    shown = side / (1000 if units == "km" else 1)
    coordinates = [("x", ("x",), shown, {"standard_name": "projection_x_coordinate", "units": units}),
                   ("y", ("y",), shown, {"standard_name": "projection_y_coordinate", "units": units})]
    if mapping:
        coordinates.append(("crs", (), np.int32(0), LAMBERT))
    return write(path, {"y": side.size, "x": side.size}, lon, lat, coordinates, {"grid_mapping": "crs"} if mapping else {})


def curved(path, names=("nav_lon", "nav_lat"), named=True, east=EAST, north=NORTH, before=(), dims=("y", "x")):
    lon, lat = bent()
    return write(path, {dims[0]: 26, dims[1]: 34}, lon, lat, [
        *before, (names[0], dims, lon, east), (names[1], dims, lat, north),
    ], {"coordinates": " ".join(names)} if named else {})


def nominal_axes():
    lon, lat = bent()
    return [
        ("xh", ("xh",), lon[0] - 6, {"units": "degrees_east", "long_name": "h point nominal longitude"}),
        ("yh", ("yh",), lat[:, 0] - 3, {"units": "degrees_north", "long_name": "h point nominal latitude"}),
    ]


def beside_nominal(path):
    """MOM6: rows and columns called by the longitude and latitude they would have, and the true ones, which nothing names."""
    return curved(path, ("geolon", "geolat"), named=False, east={"units": "degrees_east"}, north={"units": "degrees_north"},
                  dims=("yh", "xh"), before=nominal_axes())


def beside_edges(path):
    """NEMO: the places of the cells' edges are listed first, on the same dimensions."""
    lon, lat = bent()
    return curved(path, ("glamt", "gphit"), before=[("glamu", ("y", "x"), lon + 0.5, EAST), ("gphiu", ("y", "x"), lat, NORTH)])


UNITS = [("degrees_east", "degrees_north"), ("degree_east", "degree_north"), ("degree_E", "degree_N"), ("degrees_E", "degrees_N"),
         ("degreeE", "degreeN"), ("degreesE", "degreesN")]

# {grid: how its file is written}: each says where its cells are
GRIDS = {
    "rows and columns": axes,
    "latitudes downwards": lambda path: axes(path, lat=LAT[::-1]),
    "0 to 360": lambda path: axes(path, lon=LON + 360),
    **{f"units {units[0]}": lambda path, units=units: axes(path, names=("x", "y"), east={"units": units[0]}, north={"units": units[1]})
       for units in UNITS},
    "standard names only": lambda path: axes(path, names=("x", "y"), east={**EAST, "units": "degrees"},
                                             north={**NORTH, "units": "degrees"}),
    "names only": lambda path: axes(path, names=("longitude", "latitude"), east={}, north={}),
    "curvilinear": curved,
    "curvilinear, unnamed": lambda path: curved(path, named=False),
    "beside nominal axes": beside_nominal,
    "beside the edges": beside_edges,
    "rotated, named": lambda path: rotated(path, "named"),
    "rotated, unnamed": lambda path: rotated(path, "unnamed"),
    "rotated, absent": rotated,
    "rotated, unnamed, no mapping": lambda path: rotated(path, "unnamed", mapping=False),
    "rotated, in degrees_east": lambda path: rotated(path, "named", units=("degrees_east", "degrees_north")),
    "rotated, no standard names": lambda path: rotated(path, standard=False),
    # CDO 2.4.1 takes this parameter with the wrong sign
    "rotated, with a prime meridian": lambda path: rotated(path, prime=20.0),
    "projected, m": projected,
    "projected, km": lambda path: projected(path, "km"),
}


def observations(path, step=1.0):
    """The same field on a grid of longitudes and latitudes of the whole globe."""
    lon, lat = np.arange(-180 + step / 2, 180, step), np.arange(-90 + step / 2, 90, step)
    with netCDF4.Dataset(path, "w") as data:
        for name, size in (("time", None), ("lat", lat.size), ("lon", lon.size)):
            data.createDimension(name, size)
        time = data.createVariable("time", "f8", ("time",))
        time.setncatts({"units": "days since 2000-01-01", "calendar": "standard"})
        time[:] = 15 + 30.4 * np.arange(12)
        for name, values, about in (("lon", lon, EAST), ("lat", lat, NORTH)):
            variable = data.createVariable(name, "f8", (name,))
            variable.setncatts(about)
            variable[:] = values
        observed = data.createVariable("observation", "f4", ("time", "lat", "lon"), fill_value=-9999.0)
        observed.units = "degC"
        observed[:] = np.broadcast_to(field(*np.meshgrid(lon, lat)), (12, lat.size, lon.size))
    return str(path)


def opened(path):
    """The model file, read as matchup reads it."""
    ds = nc.open_data(path, checks=False)
    surface.choose(ds, ["thetao"], False)
    ds.run()
    return ds


def on_the_observations(path, folder):
    """The model regridded to the observations: (longitudes, latitudes, values) of the cells it has values in."""
    model, observed = opened(path), nc.open_data(observations(os.path.join(folder, "observed.nc")), checks=False)
    model.rename({"thetao": "model"})
    gridded._regrid_onto_common_grid(model, observed)
    model.run()
    with xr.open_dataset(model[0], decode_times=False) as data:
        lon, lat = np.meshgrid(data.lon, data.lat)
        values = data.model.isel(time=0).transpose("lat", "lon").values
    has = np.isfinite(values)
    return lon[has], lat[has], values[has]


@pytest.mark.parametrize("grid", GRIDS)
class TestEveryGrid:
    @pytest.fixture
    def made(self, grid, tmp_path):
        return GRIDS[grid](tmp_path / "model.nc")

    def test_the_extent_is_that_of_the_cells(self, made):
        path, lon, lat = made
        lon = (lon + 180) % 360 - 180
        expected = [lon.min(), lon.max(), lat.min(), lat.max()]
        assert np.allclose(gridded._lonlat_bounds(opened(path)), expected, atol=1e-3)
        assert np.allclose(np.ravel(matchall._model_box(path, "thetao")), expected, atol=1e-3)
        ds = opened(path)
        grid = analysis_plots._plot_grid(ds[0])
        assert np.allclose([*grid["lon"], *grid["lat"]], expected, atol=1e-3)
        grid = analysis_series.estimate_grid(ds[0], "thetao")
        # with two cells more around it
        for (low, high), first, last, step in zip((grid["lon"], grid["lat"]), expected[::2], expected[1::2], grid["res"]):
            assert np.isclose(first - low, 2 * step, atol=1e-2) and np.isclose(high - last, 2 * step, atol=1e-2)

    def test_the_model_is_put_where_it_is_on_the_observations(self, made, tmp_path):
        found_lon, found_lat, values = on_the_observations(made[0], tmp_path)
        assert values.size > 200
        assert np.abs(values - field(found_lon, found_lat)).max() < 0.02

    def test_a_station_is_its_own_cell(self, made):
        path, lon, lat = made
        place = [float((lon[12, 20] + 180) % 360 - 180), float(lat[12, 20])]
        ds = opened(path)
        rows, found = analysis_series.station_values(ds[0], "thetao", {"Here": place}, [(2000, 1), (2000, 2)])
        assert found["Here"]["distance"] < 0.1
        assert np.isclose(rows[0][-1], field(*place), atol=1e-4)


def test_a_grid_cdo_knows_is_left_alone(tmp_path):
    for grid in ("rows and columns", "0 to 360", "units degreeE", "standard names only", "curvilinear", "beside the edges",
                 "rotated, named", "rotated, in degrees_east"):
        assert extent.grid_file(GRIDS[grid](tmp_path / f"{grid}.nc")[0], "thetao") is None, grid


def test_the_cells_of_a_rotated_grid_are_weighted_by_their_areas(tmp_path):
    for places in ("unnamed", "absent"):
        path, lon, lat = rotated(tmp_path / f"{places}.nc", places)
        values, record = analysis_series.robust_spatial_mean(opened(path), "thetao", TIMES)
        # the area of a rotated grid's cell goes as the cosine of its rotated latitude
        weights = np.cos(np.radians(np.arange(-12, 12.1)))[:, None] * np.ones(lon.shape[1])
        assert record["route"] != "regridded"
        assert np.isclose(values[0], np.average(field(lon, lat), weights=weights), atol=1e-4)


class TestAcrossTheDatelineAndThePole:
    def test_nothing_is_lost_at_the_dateline(self, tmp_path):
        path, _, _ = axes(tmp_path / "model.nc", lon=np.arange(160, 200.1, 1.0))
        # the last middles are at 179 and -180: a box that stopped there left out the observations at 179.5
        assert gridded._lonlat_bounds(opened(path)) == (-180.0, 180.0, 40.0, 65.0)
        lon, lat, values = on_the_observations(path, tmp_path)
        assert {round(x, 2) for x in lon} == {round((x + 180) % 360 - 180, 2) for x in np.arange(160, 200.1, 0.5)}
        assert np.abs(values - field(lon, lat)).max() < 0.02

    def test_a_domain_either_side_of_greenwich_does_not_cross_it(self):
        assert extent.box([-20.0, 0.0, 13.0], [1, 2, 3]) == (-20.0, 13.0, 1.0, 3.0)
        assert extent.box([-179.0, -100.0, 100.0], [1, 2, 3])[:2] == (-180.0, 180.0)
        # the globe, by the middles of its cells, evenly spaced or not
        assert extent.box(np.arange(0.5, 360), [0, 1])[:2] == (-179.5, 179.5)
        assert np.allclose(extent.box([-179.9, *np.arange(-178, 170, 2.0), 175.0, 179.9], [0, 1])[:2], (-179.9, 179.9))

    def test_a_rotated_grid_with_the_pole_in_it(self, tmp_path):
        path, _, lat = rotated(tmp_path / "model.nc", pole=(1.0, -40.0), half=(20, 20))
        west, east, south, north = gridded._lonlat_bounds(opened(path))
        assert west < -179 and east > 179 and np.isclose(south, lat.min(), atol=1e-3) and north > 88.9
        found_lon, found_lat, values = on_the_observations(path, tmp_path)
        assert found_lat.max() > 88 and np.ptp(found_lon) > 350
        assert np.abs(values - field(found_lon, found_lat)).max() < 0.06


class TestWhatTheFileDoesNotSay:
    """Rotated coordinates and metres are never taken for longitudes and latitudes."""

    def test_a_rotated_grid(self, tmp_path):
        path = rotated(tmp_path / "model.nc", mapping=False)[0]
        with pytest.raises(extent.NoPlaces, match="rotated pole.*grid_north_pole_latitude"):
            opened(path)
        with pytest.raises(extent.NoPlaces, match="rotated pole"):
            matchall._model_box(path, "thetao")
        assert extent.of_file(path, "thetao") is None

    def test_a_mapping_without_its_pole(self, tmp_path):
        path = rotated(tmp_path / "model.nc")[0]
        with netCDF4.Dataset(path, "a") as data:
            data["rotated_pole"].delncattr("grid_north_pole_latitude")
        with pytest.raises(extent.NoPlaces, match="rotated pole"):
            opened(path)

    def test_a_projection(self, tmp_path):
        with pytest.raises(extent.NoPlaces, match="map projection"):
            opened(projected(tmp_path / "model.nc", mapping=False)[0])

    def test_no_coordinates_at_all(self, tmp_path):
        path = write(tmp_path / "model.nc", {"y": 26, "x": 34}, *bent(), [], {"coordinates": "nav_lon nav_lat"})[0]
        # what needs no places still works
        ds = opened(path)
        with pytest.raises(extent.NoPlaces, match="no longitudes and latitudes"):
            gridded._lonlat_bounds(ds)
        with pytest.raises(extent.NoPlaces, match="no longitudes and latitudes"):
            analysis_series.estimate_grid(ds[0], "thetao")

    def test_only_nominal_longitudes_and_latitudes(self, tmp_path):
        """MOM6's regional grids, whose true places are in a file of their own: never matched up as if they were true."""
        path = write(tmp_path / "model.nc", {"yh": 26, "xh": 34}, *bent(), nominal_axes())[0]
        with pytest.raises(extent.NoPlaces, match="only nominal.*geolon"):
            opened(path)
        with pytest.raises(extent.NoPlaces, match="only nominal"):
            matchall._model_box(path, "thetao")
        # Analyze still makes its maps and means of them, but finds no stations
        ds = nc.open_data(path, checks=False)
        surface.choose(ds, ["thetao"], False, nominal=True)
        ds.run()
        assert analysis_plots._plot_grid(ds[0])["lon"] == [-26.0, 7.0]
        assert "only nominal" in extent.only_nominal(path, "thetao")
        with pytest.raises(extent.NoPlaces, match="only nominal"):
            analysis_series.station_values(ds[0], "thetao", {"Here": [-5.0, 50.0]}, [(2000, 1), (2000, 2)])
        assert extent.only_nominal(beside_nominal(tmp_path / "both.nc")[0], "thetao") is None


    def test_longitudes_and_latitudes_the_wrong_way_round(self, tmp_path):
        lon, lat = np.linspace(-170, 170, 300), np.linspace(-80, 80, 300)
        path = write(tmp_path / "model.nc", {"node": 300}, lon, lat, [("lon", ("node",), lat, {}), ("lat", ("node",), lon, {})])[0]
        with pytest.raises(extent.NoPlaces, match="beyond the poles.*wrong way round"):
            matchall._model_box(path, "thetao")


class TestPlacesWithAnotherDimension:
    @pytest.mark.parametrize("named", [True, False])
    def test_a_grid_in_tiles_is_an_error(self, tmp_path, named):
        """ECCO's native output is on 13 tiles: the first one's box was taken for the model's."""
        lon = np.stack([np.meshgrid(np.arange(west, west + 10.0), np.arange(40.0, 50.0))[0] for west in (-60, 0, 60)])
        lat = np.broadcast_to(np.arange(40.0, 50.0)[None, :, None], lon.shape) + lon / 100
        data = xr.Dataset({"thetao": (("time", "tile", "j", "i"), np.ones((1, *lon.shape), dtype="float32"))},
                          coords={"time": ("time", [15.0], {"units": "days since 2000-01-01"})})
        data["XC"], data["YC"] = (("tile", "j", "i"), lon, EAST), (("tile", "j", "i"), lat, NORTH)
        if named:
            data["thetao"].attrs["coordinates"] = "YC XC"
        data.to_netcdf(tmp_path / "model.nc")
        with pytest.raises(extent.NoPlaces, match="in 3 pieces .its dimension tile."):
            extent.grid_file(str(tmp_path / "model.nc"), "thetao")
        with xr.open_dataset(tmp_path / "model.nc") as data:
            assert extent.valid_lonlat(data, "thetao") is None

    @pytest.mark.parametrize("extra", ["last", "first", "levels"])
    def test_a_level_among_the_places_dimensions_is_not_a_row(self, extra):
        """A NEMO mesh_mask can have its longitudes on (y, x, z): a row was taken for the grid."""
        lon, lat = bent()
        shape = lon.shape
        if extra == "last":
            dims, places = ("y", "x", "z"), [one[..., None] for one in (lon, lat)]
        else:
            dims, places = ("z", "y", "x"), [np.stack([one] * (3 if extra == "levels" else 1)) for one in (lon, lat)]
        deep = 3 if extra == "levels" else 1
        data = xr.Dataset({"tmask": (("z", "y", "x"), np.ones((deep, *shape)))})
        data["glamt"], data["gphit"] = (dims, places[0]), (dims, places[1])
        found = extent.valid_lonlat(data, "tmask")
        assert np.allclose(extent.box(*found), [lon.min(), lon.max(), lat.min(), lat.max()])


class TestCellsAlongOneDimension:
    def cells(self, count=300):
        random = np.random.default_rng(1)
        return random.uniform(-20, 13, count), random.uniform(40, 65, count)

    def check(self, path, lon, lat):
        assert np.allclose(np.ravel(matchall._model_box(path, "thetao")), [lon.min(), lon.max(), lat.min(), lat.max()], atol=1e-3)
        place = [float(lon[7]), float(lat[7])]
        ds = opened(path)
        rows, found = analysis_series.station_values(ds[0], "thetao", {"Here": place}, [(2000, 1), (2000, 2)])
        assert found["Here"]["distance"] < 0.1 and np.isclose(rows[0][-1], field(*place), atol=1e-4)

    def test_radians(self, tmp_path):
        lon, lat = self.cells()
        self.check(*write(tmp_path / "model.nc", {"nCells": 300}, lon, lat, [
            ("lonCell", ("nCells",), np.radians(lon % 360), {"standard_name": "longitude", "units": "radians"}),
            ("latCell", ("nCells",), np.radians(lat), {"standard_name": "latitude", "units": "radians"}),
        ], {"coordinates": "lonCell latCell"}))

    def test_a_mesh_that_only_its_topology_places(self, tmp_path):
        lon, lat = self.cells()
        self.check(*write(tmp_path / "model.nc", {"face": 300}, lon, lat, [
            ("mesh", (), np.int32(0), {"cf_role": "mesh_topology", "topology_dimension": 2, "node_coordinates": "node_x node_y",
                                       "face_coordinates": "face_x face_y"}),
            ("node_x", ("node",), lon[:200] + 40, EAST), ("node_y", ("node",), lat[:200], NORTH),
            ("face_x", ("face",), lon, EAST), ("face_y", ("face",), lat, NORTH),
        ], {"mesh": "mesh", "location": "face"}))

    def test_a_mesh_in_metres_with_only_an_epsg_code(self, tmp_path):
        """Delft3D FM's, on the Dutch grid: Westerkerk's published place, in Amsterdam, and Onze Lieve Vrouwetoren's."""
        x, y = np.array([120700.723, 155000.0, 140000.0]), np.array([487525.502, 463000.0, 470000.0])
        lon, lat = np.array([4.88352559, 5.38720621, np.nan]), np.array([52.37453253, 52.15517440, np.nan])
        path = write(tmp_path / "model.nc", {"face": 3}, lon, lat, [
            ("face_x", ("face",), x, {"standard_name": "projection_x_coordinate", "units": "m"}),
            ("face_y", ("face",), y, {"standard_name": "projection_y_coordinate", "units": "m"}),
            ("projected_coordinate_system", (), np.int32(0), {"grid_mapping_name": "Unknown projected", "epsg": np.int32(28992)}),
        ], {"coordinates": "face_x face_y", "grid_mapping": "projected_coordinate_system"})[0]
        west, east, south, north = np.ravel(matchall._model_box(path, "thetao"))
        # the datum's own shift is about 100 m
        assert np.allclose([west, east, south, north], [lon[0], lon[1], lat[1], lat[0]], atol=2e-3)

    def test_a_grid_compressed_by_gathering(self, tmp_path):
        lon, lat = (one.ravel() for one in np.meshgrid(LON, LAT))
        kept = np.flatnonzero((lon > -15) & ((lon + lat) % 3 > 0))
        self.check(*write(tmp_path / "model.nc", {"points": kept.size}, lon[kept], lat[kept], [
            ("points", ("points",), kept.astype("i4"), {"compress": "lat lon"}),
            ("lat", ("lat",), LAT, NORTH), ("lon", ("lon",), LON, EAST),
        ]))


class TestOneColumn:
    @pytest.fixture(params=["scalar", "one cell"])
    def path(self, request, tmp_path):
        if request.param == "scalar":
            return write(tmp_path / "model.nc", {}, -10.0, 50.0, [("lon", (), -10.0, EAST), ("lat", (), 50.0, NORTH)],
                         {"coordinates": "lon lat"})[0]
        return axes(tmp_path / "model.nc", np.array([-10.0]), np.array([50.0]))[0]

    def test_its_extent_and_station(self, path):
        assert matchall._model_box(path, "thetao") == ([-10.0, -10.0], [50.0, 50.0])
        ds = opened(path)
        rows, _ = analysis_series.station_values(ds[0], "thetao", {"Here": [-10.0, 50.0]}, [(2000, 1), (2000, 2)])
        assert np.isclose(rows[0][-1], field(-10.0, 50.0), atol=1e-4)

    def test_it_is_not_matched_with_a_grid(self, path, tmp_path):
        with pytest.raises(ValueError, match="single column"):
            on_the_observations(path, tmp_path)


def test_a_fill_value_the_file_does_not_declare_is_no_place():
    lon, lat = bent()
    lon[:3, :4], lat[:3, :4] = 1e20, 1e20
    data = xr.Dataset({"thetao": (("y", "x"), field(*bent()))},
                      coords={"lon": (("y", "x"), lon, EAST), "lat": (("y", "x"), lat, NORTH)})
    found = extent.valid_lonlat(data)
    assert found[0].max() < 20 and found[1].max() < 70 and found[0].size == lon.size - 12


@pytest.mark.parametrize("position", [(0.0, 0.0), (-1.0, -1.0)])
def test_cells_all_at_one_position_have_no_place(tmp_path, position):
    """NEMO's for the land its processors leave out, whose value can be 0 and not missing."""
    lon, lat = bent()
    held = field(lon, lat)
    lon[:3, :8], lat[:3, :8] = position
    data = xr.Dataset({"thetao": (("y", "x"), held)},
                      coords={"lon": (("y", "x"), lon, EAST), "lat": (("y", "x"), lat, NORTH)})
    found = extent.valid_lonlat(data)
    assert found[0].size == lon.size - 24 and extent.box(*found)[2] > 39.9
    path = write(tmp_path / "model.nc", {"y": 26, "x": 34}, lon, lat, [
        ("nav_lon", ("y", "x"), lon, EAST), ("nav_lat", ("y", "x"), lat, NORTH)], {"coordinates": "nav_lon nav_lat"})[0]
    assert gridded._lonlat_bounds(opened(path))[2] > 39.9 and matchall._model_box(path, "thetao")[1][0] > 39.9
    # nor is a station in one of them
    ds, place = opened(path), [float(lon[12, 20]), float(lat[12, 20])]
    rows, there = analysis_series.station_values(ds[0], "thetao", {"Here": place}, [(2000, 1), (2000, 2)])
    assert there["Here"]["distance"] < 0.1 and np.isclose(rows[0][-1], field(*place), atol=1e-4)
    # CDO has the places as the file does
    assert extent.grid_file(path, "thetao") is None


def test_positions_that_are_repeated_but_real_are_kept():
    # but one can be there
    one = axes_of(np.arange(-5.0, 5.1), np.arange(-5.0, 5.1))
    assert extent.valid_lonlat(one)[0].size == 121
    # a single column as 3 by 3 cells, a row of cells at the pole, and a halo and a folded row
    assert extent.valid_lonlat(axes_of(np.full(3, -5.0), np.full(3, 50.0)))[0].size == 9
    pole = axes_of(np.arange(0, 360, 10.0), np.arange(0, 91, 10.0))
    pole["lon"][-1] = 0.0
    assert extent.valid_lonlat(pole)[0].size == 360 and extent.valid_lonlat(pole)[1].max() == 90
    halo = axes_of(np.arange(0, 380, 10.0) % 360, [*np.arange(0, 81, 10.0), 80.0])
    assert extent.valid_lonlat(halo)[0].size == 380


@pytest.mark.parametrize("filler", [np.nan, 1e30])
def test_cells_without_a_place_do_not_cost_the_others_their_values(tmp_path, filler):
    """eReefs: the cells outside the model have NaN for a longitude and latitude, and CDO then loses most of the sea."""
    lon, lat = bent()
    outside = lat - lon > 65
    held = field(lon, lat)
    lon[outside], lat[outside] = np.nan, np.nan
    path = write(tmp_path / "model.nc", {"y": 26, "x": 34}, lon, lat, [
        ("nav_lon", ("y", "x"), np.where(outside, filler, lon), EAST),
        ("nav_lat", ("y", "x"), np.where(outside, filler, lat), NORTH),
    ], {"coordinates": "nav_lon nav_lat"})[0]
    if filler == 1e30:
        # a missing value that is said to be one, which CDO knows
        with netCDF4.Dataset(path, "a") as data:
            for name in ("nav_lon", "nav_lat"):
                data[name].missing_value = 1e30
        assert extent.grid_file(path, "thetao") is None
    assert 0.1 < outside.mean() < 0.4
    ds = opened(path)
    assert np.allclose(gridded._lonlat_bounds(ds), extent.box(lon, lat), atol=1e-3)
    found_lon, found_lat, values = on_the_observations(path, tmp_path)
    assert np.abs(values - field(found_lon, found_lat)).max() < 0.02
    # but for the cells of 1 degree along the edge
    assert values.size > 0.85 * (~outside).sum()
    place = [float(lon[3, 25]), float(lat[3, 25])]
    rows, found = analysis_series.station_values(ds[0], "thetao", {"Here": place}, [(2000, 1), (2000, 2)])
    assert found["Here"]["distance"] < 0.1 and np.isclose(rows[0][-1], held[3, 25], atol=1e-4)


def test_a_mean_with_land_that_is_nan_though_another_missing_value_is_declared(tmp_path):
    """WAVEWATCH III's: _FillValue is -999, and its land is NaN."""
    path, lon, lat = rotated(tmp_path / "model.nc")
    with netCDF4.Dataset(path, "a") as data:
        data.set_auto_mask(False)
        values = data["thetao"][:]
        values[:, :, :5] = np.nan
        data["thetao"][:] = values
    got, _ = analysis_series.robust_spatial_mean(opened(path), "thetao", TIMES)
    weights = np.cos(np.radians(np.arange(-12, 12.1)))[:, None] * np.ones(lon.shape[1] - 5)
    assert np.allclose(got, np.average(field(lon, lat)[:, 5:], weights=weights), atol=1e-4)


def axes_of(lon, lat):
    where = np.meshgrid(lon, lat)
    return xr.Dataset({"thetao": (("y", "x"), field(*where))},
                      coords={"lon": (("y", "x"), where[0], EAST), "lat": (("y", "x"), where[1], NORTH)})


@pytest.mark.parametrize("places", ["unnamed", "absent"])
def test_a_rotated_model_is_matched_up(tmp_path, monkeypatch, places):
    """matchup() against gridded and point observations of the model's own field."""
    monkeypatch.chdir(tmp_path)
    os.makedirs("sim")
    os.makedirs("points")
    _, lon, lat = rotated(tmp_path / "sim" / "model.nc", places)
    observed = observations(tmp_path / "observed.nc")
    cells = np.random.default_rng(3).permutation(lon.size)[:60]
    pd.DataFrame({
        "lon": lon.ravel()[cells], "lat": lat.ravel()[cells], "year": 2000, "month": 1, "day": 16,
        "observation": field(lon.ravel()[cells], lat.ravel()[cells]),
    }).to_csv("points/observed.csv", index=False)
    oceanval.reset()
    oceanval.add_gridded_comparison(name="temperature", source="made", obs_path=observed, obs_variable="observation",
                                    model_variable="thetao", climatology=True)
    oceanval.add_point_comparison(name="temperature", source="made", obs_path="points", model_variable="thetao")
    oceanval.matchup(sim_dir="sim", start=2000, end=2000, n_dirs_down=0, ask=False, cores=1)
    oceanval.reset()
    with xr.open_dataset("oceanval_matchups/gridded/temperature/made_temperature_surface.nc") as data:
        both = data[["model", "observation"]].to_dataframe().dropna()
    # two months of the cells of 0.5 or 1 degree
    assert len(both) > 1800 and (both.model - both.observation).abs().max() < 0.02
    points = pd.read_csv(glob.glob("oceanval_matchups/point/surface/temperature/made/*_surface_temperature.csv")[0])
    # exact, but for those on the grid's edge, which are given what is just inside it
    assert len(points) > 45 and (points.model - points.observation).abs().max() < 0.05


def test_a_model_with_only_nominal_places_is_an_error_for_points_too(tmp_path, monkeypatch):
    """Those of MOM6's regional grids were matched with observations up to 700 km away."""
    monkeypatch.chdir(tmp_path)
    os.makedirs("sim")
    os.makedirs("points")
    write(tmp_path / "sim" / "model.nc", {"yh": 26, "xh": 34}, *bent(), nominal_axes())
    pd.DataFrame({"lon": [-5.0, 0.0], "lat": [50.0, 52.0], "year": 2000, "month": 1, "day": 16, "observation": 1.0}).to_csv(
        "points/observed.csv", index=False)
    oceanval.reset()
    oceanval.add_point_comparison(name="temperature", source="made", obs_path="points", model_variable="thetao")
    try:
        with pytest.raises(extent.NoPlaces, match="only nominal"):
            oceanval.matchup(sim_dir="sim", start=2000, end=2000, n_dirs_down=0, ask=False, cores=1)
    finally:
        oceanval.reset()


def test_analyze_makes_maps_and_means_of_nominal_places_and_says_so(tmp_path, monkeypatch, no_report):
    monkeypatch.chdir(tmp_path)
    os.makedirs("sim")
    write(tmp_path / "sim" / "model.nc", {"yh": 26, "xh": 34}, *bent(), nominal_axes())
    chosen = {"Temperature": {"start": 2000, "end": 2000, "surface": True}}
    settings = {"climatology": chosen, "long_term": chosen, "n_dirs_down": 0, "out_dir": str(tmp_path), "cores": 1, "view": False}
    with pytest.warns(UserWarning, match="only nominal.*only roughly in the right place"):
        oceanval.analyze("sim", {"Temperature": "thetao"}, **settings)
    results = tmp_path / "oceanval_analysis" / "results"
    with xr.open_dataset(results / "temperature_surface_annual.nc") as data:
        assert np.allclose(data["temperature"].squeeze(), field(*bent()), atol=1e-4)
    means = pd.read_csv(results / "temperature_surface_long_term.csv")
    assert np.isclose(means.value[0], field(*bent()).mean(), atol=0.1)
    with pytest.warns(UserWarning, match="only nominal"), pytest.raises(extent.NoPlaces, match="only nominal"):
        oceanval.analyze("sim", {"Temperature": "thetao"}, stations={"Here": [-5.0, 50.0]}, **settings)
