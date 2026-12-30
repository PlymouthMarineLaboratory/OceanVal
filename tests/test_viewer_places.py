"""Where the viewer puts the cells of models whose files say it in ways of their own (oceanval.viewer_places): meshes the
UGRID conventions describe, in degrees or metres, radians, grids in tiles, and grids in a file of their own. The files are
written here by xarray as the models write them, and what is drawn is checked against the numbers they were written with."""

import json
import time

import numpy as np
import pytest
import xarray as xr
from test_app import get_json, leftover_dir  # noqa: F401 (leftover_dir is autouse)
from test_matchup_viewer import _sources
from test_viewer_app import _view, _wait_for_times, app  # noqa: F401 (app is a fixture)

from oceanval import viewer_catalogue, viewer_places, viewer_plots, viewer_point
from oceanval.viewer_compare import Differences, Side

TIME = ("time", [15.0, 45.0], {"units": "days since 1990-01-01", "calendar": "standard"})
# Delft3D-FM's Dutch grid (EPSG 28992): its origin, 155000 463000, is the tower at Amersfoort
AMERSFOORT = 5.38720621, 52.15517440


@pytest.fixture
def scan():
    opened = []

    def make(path):
        catalogue = viewer_catalogue.scan(str(path), 0)
        opened.append(catalogue)
        return catalogue

    yield make
    for catalogue in opened:
        catalogue.close()


def drawn(catalogue, name, step=0, level=0):
    """(the about, the slice, the _Layout) of a variable, which is also drawn whole."""
    [stream] = [one["id"] for one in catalogue.streams if name in one["variables"]]
    about = catalogue.combined(stream, [name])
    assert viewer_catalogue.mappable(about)
    data, _ = catalogue.field(stream, [name], step, level)
    mesh = catalogue.mesh_under(stream, about)
    viewer_plots.draw_map(data, about, name, mesh=mesh)
    return about, data, viewer_plots._lay_out(data, about, name, mesh)


def shown(layout, x, y):
    """The value of the pixel nearest a place."""
    return float(layout.data.sel({layout.x: x, layout.y: y}, method="nearest"))


def quads(nx, ny):
    """The (cells, 4) corners of nx by ny squares on (nx + 1) by (ny + 1) nodes, numbered from 0 along x first, the last
    cell cut into two triangles, whose fourth corner is -1."""
    cells = []
    for j in range(ny):
        for i in range(nx):
            a = j * (nx + 1) + i
            cells.append([a, a + 1, a + nx + 2, a + nx + 1])
    a, b, c, d = cells.pop()
    return np.array([*cells, [a, b, c, -1], [a, c, d, -1]])


def mesh_file(path, x, y, corners, on="face", metres=True, start=1, fill=-999, crs=None, layers=0, extra=None):
    """A file as Delft3D-FM writes one: field, whose value is the number of the face or node it is on (and 1000 more for
    each later time and each layer), on a mesh called mesh2d."""
    # (a corner a cell has not is the fill value)
    table = np.where(corners >= 0, corners + start, fill).astype("int32")
    has = corners >= 0
    middle_x, middle_y = (np.where(has, values[corners], 0).sum(axis=1) / has.sum(axis=1) for values in (x, y))
    number = len(corners) if on == "face" else len(x)
    base = np.arange(number, dtype="float64")
    dims, values = ["time", on], np.stack([base, base + 1000])
    if layers:
        dims, values = [*dims, "nmesh2d_layer"], np.stack([values + 1000 * k for k in range(layers)], axis=-1)
    units = {"units": "m", "standard_name": "projection_x_coordinate"} if metres else {"units": "degrees_east"}
    other = {"units": "m", "standard_name": "projection_y_coordinate"} if metres else {"units": "degrees_north"}
    about = {
        "cf_role": "mesh_topology", "topology_dimension": 2, "node_coordinates": "mesh2d_node_x mesh2d_node_y",
        "face_node_connectivity": "mesh2d_face_nodes", "face_coordinates": "mesh2d_face_x mesh2d_face_y",
    }
    if layers:
        about["layer_dimension"] = "nmesh2d_layer"
    ds = xr.Dataset({
        "field": (dims, values, {"mesh": "mesh2d", "location": on, "units": "g m-3"}),
        "mesh2d": ((), 0, about),
        "mesh2d_node_x": ("node", x, units), "mesh2d_node_y": ("node", y, other),
        "mesh2d_face_x": ("face", middle_x, units), "mesh2d_face_y": ("face", middle_y, other),
        "mesh2d_face_nodes": (("face", "corner"), table, {"cf_role": "face_node_connectivity", "start_index": start}),
        "time": TIME, **(extra or {}),
    })
    if crs:
        ds["projected_coordinate_system"] = ((), 0, crs)
    ds.to_netcdf(path, encoding={"mesh2d_face_nodes": {"_FillValue": fill}})
    return middle_x, middle_y


# ---- meshes ----

@pytest.mark.parametrize("start", [0, 1])
def test_each_cell_of_a_mesh_fills_its_own_shape(tmp_path, scan, start):
    """Long, thin cells, whose centres are far from their ends: every pixel is of the cell it is in, and a click finds it."""
    corners = quads(4, 30)
    x, y = (values.ravel() for values in np.meshgrid(np.linspace(0, 2, 5), np.linspace(50, 50.3, 31)))
    middle_x, middle_y = mesh_file(tmp_path / "a.nc", x, y, corners, metres=False, start=start)
    about, data, layout = drawn(scan(tmp_path / "a.nc"), "field", step=1)
    assert about["horizontal"] == ["face"] and data.sizes["face"] == 121
    assert layout.cells.axes == "lonlat" and (layout.x, layout.y) == ("lon", "lat")
    # there is no gap in it
    assert np.isfinite(layout.data.values).all()
    for number in range(121):
        assert shown(layout, middle_x[number], middle_y[number]) == number + 1000
        assert layout.cells.at(middle_x[number], middle_y[number]) == {"face": number}
        np.testing.assert_allclose(layout.cells.centre({"face": number}), (middle_x[number], middle_y[number]), atol=0.2)
    # near the ends of a cell too, which are 16 times farther from its centre than its sides are
    assert shown(layout, 0.01, 50.005) == 1000 and shown(layout, 0.49, 50.005) == 1000 and shown(layout, 0.51, 50.005) == 1001


def test_metres_of_a_projection_the_file_names_are_longitudes_and_latitudes(tmp_path, scan):
    pytest.importorskip("pyproj")
    corners = quads(6, 5)
    x, y = (values.ravel() for values in np.meshgrid(155000 + np.linspace(-3000, 3000, 7), 463000 + np.linspace(-2500, 2500, 6)))
    crs = {"epsg": 28992, "EPSG_code": "EPSG:28992", "grid_mapping_name": "Unknown projected"}
    mesh_file(tmp_path / "a.nc", x, y, corners, crs=crs)
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "field")
    assert layout.cells.axes == "lonlat" and about["placed"]
    lons, lats = layout.data["lon"].values, layout.data["lat"].values
    # the grid's middle, and how far 6 km and 5 km are there
    assert (lons[0] + lons[-1]) / 2 == pytest.approx(AMERSFOORT[0], abs=0.001)
    assert (lats[0] + lats[-1]) / 2 == pytest.approx(AMERSFOORT[1], abs=0.001)
    assert np.ptp(lons) == pytest.approx(6000 / (111320 * np.cos(np.radians(52.155))), rel=0.01)
    assert np.ptp(lats) == pytest.approx(5000 / 111250, rel=0.01)
    cell = layout.cells.at(AMERSFOORT[0] + 0.001, AMERSFOORT[1] + 0.001)
    assert catalogue.position(0, ["field"], cell) == pytest.approx(AMERSFOORT, abs=0.01)


def test_metres_of_no_known_projection_are_a_map_in_metres(tmp_path, scan):
    """SCHISM's: values on the nodes, shaded across each triangle, as FVCOM's are."""
    corners = quads(6, 5)
    x, y = (values.ravel() for values in np.meshgrid(np.linspace(100000, 160000, 7), np.linspace(-20000, 30000, 6)))
    mesh_file(tmp_path / "a.nc", x, y, corners, on="node")
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "field")
    assert about["lon"] is None and layout.cells.axes == "metres" and (layout.x, layout.y) == ("x", "y")
    assert "no coastline" in " ".join(layout.notes)
    # a node's number changes by 1 along x and by 7 along y, evenly, so its shading is known everywhere
    across, up = np.meshgrid(layout.data["x"].values, layout.data["y"].values)
    np.testing.assert_allclose(layout.data.values, (across - 100000) / 10000 + 7 * (up + 20000) / 10000, atol=1e-6)
    for number in (0, 8, 20, 41):
        assert layout.cells.at(x[number] + (1 if x[number] < 130000 else -1), y[number] + (1 if y[number] < 0 else -1)) == {"node": number}
        assert layout.cells.centre({"node": number}) == (x[number], y[number])
    # it is drawn with a coastline asked for, as every map is at first
    data, _ = catalogue.field(0, ["field"])
    viewer_plots.draw_map(data, about, "field", coast=True, mesh=catalogue.mesh_under(0, about))
    assert viewer_point.place_text(layout.cells, {"node": 8}, *layout.cells.centre({"node": 8})) == "x 110,000 m, y -10,000 m"


def test_the_layers_of_a_mesh_are_its_depths(tmp_path, scan):
    """Delft3D-FM's are last in each variable, after its cells, and count from the bed."""
    corners = quads(6, 5)
    x, y = (values.ravel() for values in np.meshgrid(np.linspace(0, 1, 7), np.linspace(50, 51, 6)))
    mesh_file(tmp_path / "a.nc", x, y, corners, metres=False, layers=3)
    catalogue = scan(tmp_path / "a.nc")
    about = catalogue.about(0, "field")
    assert (about["vertical"], about["levels"], about["surface_level"]) == ("nmesh2d_layer", 3, 2)
    assert about["level_labels"][0].endswith("(bottom)") and about["level_labels"][2].endswith("(surface)")
    _, _, layout = drawn(catalogue, "field", step=1, level=2)
    assert shown(layout, 0.01, 50.01) == 3000


def test_what_describes_a_mesh_is_not_a_map(tmp_path, scan):
    corners = quads(6, 5)
    x, y = (values.ravel() for values in np.meshgrid(np.linspace(0, 1, 7), np.linspace(50, 51, 6)))
    mesh_file(tmp_path / "a.nc", x, y, corners, metres=False)
    assert set(scan(tmp_path / "a.nc").summary()["variables"]) == {"field"}


def test_a_mesh_round_the_globe_is_drawn_by_its_nodes(tmp_path, scan):
    """Its cells across the edge of the map would each be drawn right across it."""
    lons, lats = np.meshgrid(np.arange(-180, 180, 10.0), np.arange(-80, 81, 10.0))
    across, up = lons.shape[1], lons.shape[0]
    corners = np.array([
        [j * across + i, j * across + (i + 1) % across, (j + 1) * across + (i + 1) % across, (j + 1) * across + i]
        for j in range(up - 1) for i in range(across)
    ])
    mesh_file(tmp_path / "a.nc", lons.ravel(), lats.ravel(), corners, on="node", metres=False)
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "field")
    assert catalogue.mesh_under(0, about) is None
    for number in (0, 100, 400, lons.size - 1):
        lon, lat = lons.ravel()[number], lats.ravel()[number]
        assert shown(layout, lon, lat) == number and layout.cells.at(lon, lat) == {"node": number}


# ---- radians, tiles, fill values ----

def test_places_in_radians(tmp_path, scan):
    """MPAS-Ocean's, whose variables name no coordinates and have their levels last."""
    lons, lats = (values.ravel() for values in np.meshgrid(np.arange(2.5, 360, 5), np.arange(-77.5, 80, 5)))
    values = np.stack([np.arange(lons.size, dtype="float64"), np.full(lons.size, -1e34)], axis=-1)[None]
    xr.Dataset({
        "diatChl": (("Time", "nCells", "nVertLevels"), values, {"units": "mg m-3"}),
        "lonCell": ("nCells", np.radians(lons), {"units": "radians"}), "latCell": ("nCells", np.radians(lats), {"units": "radians"}),
    }).to_netcdf(tmp_path / "a.nc", encoding={"diatChl": {"_FillValue": None}})
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "diatChl")
    assert (about["vertical"], about["horizontal"], about["surface_level"]) == ("nVertLevels", ["nCells"], 0)
    for number in (0, 500, lons.size - 1):
        lon = lons[number] if lons[number] <= layout.data["lon"].max() else lons[number] - 360
        assert shown(layout, lon, lats[number]) == number
        assert catalogue.position(0, ["diatChl"], {"nCells": number}) == pytest.approx((lons[number], lats[number]))


def turned(rlon, rlat, pole=(-170.0, 40.0)):
    """The longitudes and latitudes of places on a globe with its north pole moved to pole (its longitude, latitude)."""
    x, y, tilt = np.radians(rlon), np.radians(rlat), np.radians(90 - pole[1])
    lat = np.arcsin(np.sin(y) * np.cos(tilt) + np.cos(y) * np.cos(x) * np.sin(tilt))
    lon = np.arctan2(np.cos(y) * np.sin(x), np.cos(y) * np.cos(x) * np.cos(tilt) - np.sin(y) * np.sin(tilt))
    return (np.degrees(lon) + pole[0] + 180 + 180) % 360 - 180, np.degrees(lat)


POLE = {"grid_mapping_name": "rotated_latitude_longitude", "grid_north_pole_longitude": -170.0, "grid_north_pole_latitude": 40.0}


@pytest.mark.parametrize("given", ["in the file", "by its mapping", "not at all"])
def test_the_rows_and_columns_of_a_rotated_grid_are_not_longitudes_and_latitudes(tmp_path, scan, given):
    """MET Norway's wave models: rlon and rlat along the grid, and nothing that says the longitudes are a variable's."""
    rlon, rlat = np.arange(-6, 6.1, 0.25), np.arange(-4, 4.1, 0.25)
    lons, lats = turned(*np.meshgrid(rlon, rlat))
    # (its middle is 10 east, 50 north)
    assert (lons[16, 24], lats[16, 24]) == pytest.approx((10, 50))
    field = np.arange(lons.size, dtype="float64").reshape(lons.shape)
    more = {
        "in the file": {
            "longitude": (("rlat", "rlon"), lons, {"standard_name": "longitude", "units": "degrees_east", "long_name": "longitude of the rotated grid"}),
            "latitude": (("rlat", "rlon"), lats, {"standard_name": "latitude", "units": "degrees_north"}),
        },
        "by its mapping": {"rotated_pole": ((), 0, POLE)}, "not at all": {},
    }[given]
    if given == "by its mapping":
        pytest.importorskip("pyproj")
    xr.Dataset(
        {"hs": (("time", "rlat", "rlon"), np.stack([field, field + 1]), {"grid_mapping": "rotated_pole"}), **more},
        coords={
            "time": TIME, "rlon": ("rlon", rlon, {"standard_name": "grid_longitude", "units": "degrees"}),
            "rlat": ("rlat", rlat, {"standard_name": "grid_latitude", "units": "degrees"}),
        },
    ).to_netcdf(tmp_path / "a.nc")
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "hs")
    if given == "not at all":
        # by its indices, with no coastline, which would be in the wrong place
        assert about["lon"] is None and layout.cells.axes is None
        return
    assert layout.cells.axes == "lonlat" and set(catalogue.summary()["variables"]) == {"hs"}
    for row, column in ((0, 0), (16, 24), (32, 5), (20, 48)):
        cell = {"rlat": row, "rlon": column}
        assert catalogue.position(0, ["hs"], cell) == pytest.approx((lons[row, column], lats[row, column]), abs=1e-4)
        assert layout.cells.at(lons[row, column], lats[row, column]) == cell
    # two of its times less each other: CDO is told the places too
    made = Differences()
    try:
        found = made.get(side(catalogue, "hs", 1), side(catalogue, "hs", 0))
        np.testing.assert_allclose(found.data.values, 1, atol=1e-5)
        assert float(found.data[found.about["lat"]].max()) == pytest.approx(lats.max(), abs=1e-3)
    finally:
        made.close()


@pytest.mark.parametrize("words", ["Longitude (deg)", "grid longitude", "Position"])
def test_axes_that_only_their_long_names_say_are_longitudes(tmp_path, scan, words):
    """IMARPE's ROMS of the Humboldt: dimensions Z, T, Y, X, in deg."""
    lons, lats = np.arange(-90.0, -75, 0.5), np.degrees(np.arctan(np.sinh(np.radians(np.arange(-20.0, 5, 0.5)))))
    field = np.arange(lons.size * lats.size, dtype="float64").reshape(lats.size, lons.size)
    xr.Dataset(
        {"DCHL": (("Y", "X"), field)},
        coords={
            "X": ("X", lons, {"long_name": words, "units": "deg"}),
            "Y": ("Y", lats, {"long_name": words.replace("ong", "at"), "units": "deg"}),
        },
    ).to_netcdf(tmp_path / "a.nc")
    catalogue = scan(tmp_path / "a.nc")
    about, _, layout = drawn(catalogue, "DCHL")
    if words != "Longitude (deg)":
        assert about["lon"] is None and layout.cells.axes is None
        return
    assert layout.cells.axes == "lonlat"
    assert catalogue.position(0, ["DCHL"], {"Y": 40, "X": 3}) == pytest.approx((lons[3], lats[40]))
    assert shown(layout, lons[3], lats[40]) == field[40, 3]


def test_rows_and_columns_along_a_map_projection(tmp_path, scan):
    """A polar stereographic grid in km, the pole at its middle: every edge's middle is as far south."""
    pytest.importorskip("pyproj")
    x = np.arange(-2000, 2001, 100.0)
    field = np.arange(x.size**2, dtype="float64").reshape(x.size, x.size)
    crs = {
        "grid_mapping_name": "polar_stereographic", "latitude_of_projection_origin": 90.0, "standard_parallel": 90.0,
        "straight_vertical_longitude_from_pole": 0.0, "false_easting": 0.0, "false_northing": 0.0, "earth_radius": 6371000.0,
    }
    xr.Dataset(
        {"siconc": (("time", "y", "x"), np.stack([field, field]), {"grid_mapping": "crs"}), "crs": ((), 0, crs)},
        coords={
            "time": TIME, "x": ("x", x, {"standard_name": "projection_x_coordinate", "units": "km"}),
            "y": ("y", x, {"standard_name": "projection_y_coordinate", "units": "km"}),
        },
    ).to_netcdf(tmp_path / "a.nc")
    catalogue = scan(tmp_path / "a.nc")
    drawn(catalogue, "siconc")
    # what is 2000 km from the pole on the map is at 2 atan(2000 / (2 x 6371)) from it
    south = 90 - np.degrees(2 * np.arctan(2000 / (2 * 6371)))
    for (row, column), lon in (((0, 20), 0), ((20, 40), 90), ((20, 0), -90)):
        assert catalogue.position(0, ["siconc"], {"y": row, "x": column}) == pytest.approx((lon, south), abs=1e-3)


def tiled(folder, values=lambda lon, lat: 2 * lat + lon / 10):
    """MITgcm's: a grid in tiles, here 6 of 20 by 20 degrees, two up and three along, one of them turned on its side."""
    xs, ys, tiles = [], [], []
    for tile in range(6):
        lon, lat = np.meshgrid(np.arange(20) + 20 * (tile % 3) + 0.5, np.arange(20) + 20 * (tile // 3) + 0.5)
        if tile == 4:
            lon, lat = lon.T[::-1], lat.T[::-1]
        xs.append(lon), ys.append(lat), tiles.append(values(lon, lat))
    folder.mkdir(exist_ok=True)
    xr.Dataset(
        {"THETA": (("time", "k", "tile", "j", "i"), np.stack([tiles, np.add(tiles, 1)])[:, None], {"units": "degC"})},
        coords={
            "time": TIME, "XC": (("tile", "j", "i"), np.array(xs), {"units": "degrees_east", "standard_name": "longitude"}),
            "YC": (("tile", "j", "i"), np.array(ys), {"units": "degrees_north", "standard_name": "latitude"}),
            "k": ("k", [0], {"axis": "Z"}),
        },
    ).to_netcdf(folder / "model.nc")
    return folder


def test_every_tile_of_a_grid_is_on_one_map(tmp_path, scan):
    catalogue = scan(tiled(tmp_path / "a"))
    about, data, layout = drawn(catalogue, "THETA")
    assert about["horizontal"] == ["tile", "j", "i"] and data.dims == ("tile", "j", "i")
    assert "6 tiles of 20 by 20" in " ".join(layout.notes)
    for lon in np.arange(60) + 0.5:
        for lat in (0.5, 19.5, 20.5, 39.5):
            assert shown(layout, lon, lat) == pytest.approx(2 * lat + lon / 10)
            cell = layout.cells.at(lon, lat)
            assert catalogue.position(0, ["THETA"], cell) == (lon, lat) and float(data.isel(cell)) == pytest.approx(2 * lat + lon / 10)


def test_places_written_again_for_each_of_something_else_are_not_tiles(tmp_path, scan):
    """Longitudes along each member of an ensemble as well as the grid: one member is shown, as before."""
    lon, lat = np.meshgrid(np.arange(20.0), np.arange(40, 55.0))
    field = lon + 100 * lat
    xr.Dataset(
        {"sst": (("time", "member", "y", "x"), np.stack([np.stack([field, field + 7])] * 2))},
        coords={"time": TIME, "nav_lon": (("member", "y", "x"), np.stack([lon] * 2)), "nav_lat": (("member", "y", "x"), np.stack([lat] * 2))},
    ).to_netcdf(tmp_path / "a.nc")
    about = scan(tmp_path / "a.nc").about(0, "sst")
    assert about["horizontal"] == ["y", "x"] and about["cells"] is None


@pytest.mark.parametrize("fill", [9.969209968386869e36, -1e34, 1e37, 2.0**100])
def test_a_fill_value_the_file_does_not_name_is_missing(tmp_path, scan, fill):
    lon, lat = np.arange(10.0), np.arange(40, 48.0)
    field = np.add.outer(lat, lon).astype("float32")
    field[2, 3] = fill
    xr.Dataset(
        {"no3": (("time", "lat", "lon"), np.stack([field] * 2))},
        coords={"time": TIME, "lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})},
    ).to_netcdf(tmp_path / "a.nc", encoding={"no3": {"_FillValue": None}})
    _, data, layout = drawn(scan(tmp_path / "a.nc"), "no3")
    assert np.isnan(data.values[2, 3]) and np.isfinite(data.values).sum() == 79
    assert viewer_plots.colour_limits(layout.data.values)[0] == (40.0, 56.0)
    # and in the plots of its cell
    assert np.isnan(viewer_point.decoded(np.array([[fill]], dtype="float32"), {}, ())).all()


# ---- a grid in a file of its own ----

def output(path, dims, sizes, ending=""):
    """A file of a variable, no3, that says nothing of where its cells are: each is its number."""
    field = np.arange(np.prod(sizes), dtype="float64").reshape(sizes)
    xr.Dataset({f"no3{ending}": (("time", *dims), np.stack([field, field + 1]))}, coords={"time": TIME}).to_netcdf(path)
    return field


def rotated(ny, nx):
    """A curvilinear grid turned on its side by 20 degrees."""
    x, y = np.meshgrid(np.arange(nx) * 0.1, np.arange(ny) * 0.1)
    turn = np.radians(20)
    return x * np.cos(turn) - y * np.sin(turn), 45 + x * np.sin(turn) + y * np.cos(turn)


GRIDS = {
    # MOM6's ocean_static, on the same dimensions as the output
    "MOM6": ("ocean_static.nc", ("yh", "xh"), ("yh", "xh"), ("geolon", "geolat")),
    # NEMO's mesh_mask, with a time, and the places of the cells' edges too
    "NEMO": ("mesh_mask.nc", ("y", "x"), ("t", "y", "x"), ("glamt", "gphit")),
    # MITgcm's grid, whose dimensions have names of their own
    "MITgcm": ("grid.glob.nc", ("lat", "lon"), ("Y", "X"), ("XC", "YC")),
}


@pytest.mark.parametrize("model", GRIDS)
@pytest.mark.parametrize("folder", [True, False])
def test_a_grid_in_a_file_beside_the_output(tmp_path, scan, model, folder):
    """Found when the folder is looked in, and when only the output is chosen."""
    name, dims, grid_dims, (lon, lat) = GRIDS[model]
    field = output(tmp_path / "ptrc.nc", dims, (30, 40))
    lons, lats = rotated(30, 40)
    places = {lon: lons, lat: lats}
    if model == "NEMO":
        places = {**{key: value[None] for key, value in places.items()}, "glamu": lons[None] + 0.05, "gphiu": lats[None] + 0.02}
    xr.Dataset({key: (grid_dims, value) for key, value in places.items()}).to_netcdf(tmp_path / name)
    catalogue = scan(tmp_path if folder else tmp_path / "ptrc.nc")
    about, _, layout = drawn(catalogue, "no3")
    assert about["placed"] and layout.cells.axes == "lonlat"
    [stream] = [one["id"] for one in catalogue.streams if "no3" in one["variables"]]
    for row, column in ((0, 0), (29, 39), (12, 30)):
        place = lons[row, column], lats[row, column]
        assert shown(layout, *place) == field[row, column]
        assert layout.cells.at(*place) == {dims[0]: row, dims[1]: column}
        assert catalogue.position(stream, ["no3"], {dims[0]: row, dims[1]: column}) == pytest.approx(place)


def test_a_mesh_in_a_file_beside_the_output_with_its_names_the_wrong_way_round(tmp_path, scan):
    """FESOM's, of an archive that calls the longitudes lat and the latitudes lon."""
    lons, lats = (values.ravel() for values in np.meshgrid(np.arange(-177.5, 180, 5), np.arange(-77.5, 80, 5)))
    field = output(tmp_path / "npp.nc", ("nodes_2d",), (lons.size,))
    xr.Dataset({"lat": ("nodes_2d", lons), "lon": ("nodes_2d", lats)}).to_netcdf(tmp_path / "mesh_information.nc")
    about, _, layout = drawn(scan(tmp_path / "npp.nc"), "no3")
    assert about["cells"] == "nodes_2d"
    for number in (0, 700, lons.size - 1):
        assert shown(layout, lons[number], lats[number]) == field[number]


@pytest.mark.parametrize("beside", [True, False])
def test_nominal_longitudes_give_way_to_the_grid_file(tmp_path, scan, beside):
    """MOM6's: axes that look like longitudes and latitudes, of a grid that is turned."""
    lons, lats = rotated(30, 40)
    field = np.arange(1200, dtype="float64").reshape(30, 40)
    axes = {
        "xh": ("xh", lons[0], {"units": "degrees_east", "long_name": "h point nominal longitude", "axis": "X"}),
        "yh": ("yh", lats[:, 0], {"units": "degrees_north", "long_name": "h point nominal latitude", "axis": "Y"}),
    }
    xr.Dataset({"chlos": (("time", "yh", "xh"), np.stack([field, field]))}, coords={"time": TIME, **axes}).to_netcdf(tmp_path / "chlos.nc")
    if beside:
        xr.Dataset({"geolon": (("yh", "xh"), lons), "geolat": (("yh", "xh"), lats), "wet": (("yh", "xh"), field)}, coords=axes).to_netcdf(
            tmp_path / "ocean_static.nc")
    catalogue = scan(tmp_path / "chlos.nc")
    about, _, layout = drawn(catalogue, "chlos")
    assert about["nominal"] != beside and ("nominal" in " ".join(layout.notes)) != beside
    for row, column in ((0, 0), (29, 39), (12, 30)):
        place = (lons[row, column], lats[row, column]) if beside else (lons[0, column], lats[row, 0])
        assert shown(layout, *place) == field[row, column]
        assert catalogue.position(0, ["chlos"], {"yh": row, "xh": column}) == pytest.approx(place)
    if beside:
        # the grid's own file, too
        about, _, layout = drawn(scan(tmp_path / "ocean_static.nc"), "wet")
        assert not about["nominal"] and shown(layout, lons[12, 30], lats[12, 30]) == field[12, 30]


@pytest.mark.parametrize("beside", [True, False])
def test_a_map_on_nominal_longitudes_is_warned_of(app, tmp_path, beside):  # noqa: F811
    """The page says a map's "warning"; its other notes are not on it."""
    lons, lats = rotated(6, 8)
    field = np.arange(48, dtype="float64").reshape(6, 8)
    axes = {
        "xh": ("xh", lons[0], {"units": "degrees_east", "long_name": "h point nominal longitude"}),
        "yh": ("yh", lats[:, 0], {"units": "degrees_north", "long_name": "h point nominal latitude"}),
    }
    folder = tmp_path / "a"
    folder.mkdir()
    xr.Dataset({"chlos": (("time", "yh", "xh"), np.stack([field, field]))}, coords={"time": TIME, **axes}).to_netcdf(folder / "chlos.nc")
    if beside:
        xr.Dataset({"geolon": (("yh", "xh"), lons), "geolat": (("yh", "xh"), lats)}, coords=axes).to_netcdf(folder / "ocean_static.nc")
    _view(app, str(folder), ndown="0")
    _wait_for_times(app)
    [stream] = [one["id"] for one in app.viewers[1].catalogue.streams if "chlos" in one["variables"]]
    reply = get_json(app, "/api/viewer/plot", stream=stream, vars='["chlos"]', step=0, level=0)[1]
    assert reply["ok"] and reply["warning"] == (None if beside else viewer_plots.NOMINAL)


def test_only_a_grid_of_the_same_shape_is_taken(tmp_path, scan):
    """Nor one that places nothing: a restart's longitudes can all be 0."""
    output(tmp_path / "ptrc.nc", ("y", "x"), (30, 40))
    lons, lats = rotated(31, 40)
    xr.Dataset({"glamt": (("y", "x"), lons), "gphit": (("y", "x"), lats)}).to_netcdf(tmp_path / "mesh_mask.nc")
    zeros = np.zeros((30, 40))
    xr.Dataset({"nav_lon": (("y", "x"), zeros), "nav_lat": (("y", "x"), zeros)}).to_netcdf(tmp_path / "coordinates.nc")
    catalogue = scan(tmp_path / "ptrc.nc")
    about, _, layout = drawn(catalogue, "no3")
    assert about["lon"] is None and layout.cells.axes is None and not catalogue.grids


def test_a_mesh_whose_places_are_nowhere_is_said_to_be_so(tmp_path, scan):
    field = output(tmp_path / "npp.nc", ("nodes_2d",), (2000,))
    found = scan(tmp_path / "npp.nc").summary()
    assert not found["variables"] and found["unplaced"]
    # as it is until the file of them is put there
    xr.Dataset({"lon": ("nodes_2d", field / 10), "lat": ("nodes_2d", field / 50)}).to_netcdf(tmp_path / "mesh.nc")
    found = scan(tmp_path / "npp.nc").summary()
    assert set(found["variables"]) == {"no3"} and not found["unplaced"]


def test_no_other_file_is_opened_for_output_that_has_its_places(tmp_path, scan, monkeypatch):
    lons, lats = rotated(30, 40)
    xr.Dataset({"no3": (("y", "x"), lons)}, coords={"lon": (("y", "x"), lons), "lat": (("y", "x"), lats)}).to_netcdf(tmp_path / "a.nc")
    xr.Dataset({"glamt": (("y", "x"), lons), "gphit": (("y", "x"), lats)}).to_netcdf(tmp_path / "mesh_mask.nc")
    monkeypatch.setattr(viewer_places, "grids_in", lambda ds: pytest.fail("looked for a grid"))
    scan(tmp_path / "a.nc")


# ---- two simulations ----

def side(catalogue, name, step):
    catalogue.read_times()
    return Side(catalogue, 0, (name,), step, 0, (), "Run")


def test_grids_in_tiles_and_placed_by_another_file_are_compared(tmp_path, scan):
    """The second time less the first is 1 everywhere: CDO is given each as cells with places it knows."""
    output_folder = tmp_path / "b"
    output_folder.mkdir()
    output(output_folder / "ptrc.nc", ("y", "x"), (30, 40))
    lons, lats = rotated(30, 40)
    xr.Dataset({"glamt": (("y", "x"), lons), "gphit": (("y", "x"), lats)}).to_netcdf(output_folder / "mesh_mask.nc")
    made = Differences()
    try:
        for path, name in ((tiled(tmp_path / "a"), "THETA"), (output_folder / "ptrc.nc", "no3")):
            catalogue = scan(path)
            found = made.get(side(catalogue, name, 1), side(catalogue, name, 0))
            values = found.data.values
            assert np.isfinite(values).sum() == values.size > 1000
            np.testing.assert_allclose(values, 1, atol=1e-5)
            viewer_plots.draw_map(found.data, found.about, "difference", mesh=found.mesh)
    finally:
        made.close()


# ---- the app ----

def places_of(case, folder):
    """A simulation of one of the layouts, its variable, a place in it, and the cell and values there."""
    corners = quads(6, 5)
    folder.mkdir(exist_ok=True)
    if case == "tiles":
        tiled(folder)
        # tile 4 is on its side: 20.5 to 39.5 east, 20.5 to 39.5 north
        return "THETA", (32.5, 21.5), {"tile": 4, "j": 7, "i": 1}, 43 + 3.25
    if case == "faces":
        x, y = (values.ravel() for values in np.meshgrid(np.linspace(0, 6, 7), np.linspace(50, 55, 6)))
        mesh_file(folder / "model.nc", x, y, corners, metres=False, layers=2)
        return "field", (2.5, 51.5), {"face": 8}, 8
    x, y = (values.ravel() for values in np.meshgrid(np.linspace(100000, 160000, 7), np.linspace(-20000, 30000, 6)))
    mesh_file(folder / "model.nc", x, y, corners, on="node")
    return "field", (120100, 100), {"node": 16}, 16


@pytest.mark.parametrize("case", ["tiles", "faces", "nodes in metres"])
def test_a_map_a_click_and_its_plot_in_the_app(app, tmp_path, case):  # noqa: F811
    name, (x, y), cell, value = places_of(case, tmp_path / "run")
    _view(app, str(tmp_path / "run"), ndown="0")
    _wait_for_times(app)
    asked = dict(stream=0, vars=json.dumps([name]), step=0, level=0)
    plot = get_json(app, "/api/viewer/plot", coast=1, **asked)[1]
    assert plot["ok"], plot
    clicked = get_json(app, "/api/viewer/point", x=x, y=y, **asked)[1]
    assert clicked["ok"] and clicked["found"] and clicked["cell"] == cell
    assert float(clicked["value"].split()[0]) == pytest.approx(value, rel=0.001)
    assert ("m, y" in clicked["place"]) == (case == "nodes in metres")
    kinds = [plot["kind"] for plot in clicked["plots"]]
    for kind in kinds:
        deadline = time.monotonic() + 30
        while True:
            made = get_json(app, "/api/viewer/point/plot", cell=json.dumps(cell), kind=kind, **asked)[1]
            assert made["ok"], made
            if made["complete"] or time.monotonic() > deadline:
                break
            time.sleep(0.05)
        assert made["item"] is not None, kind


def test_two_simulations_in_tiles_side_by_side_and_their_difference(app, tmp_path):  # noqa: F811
    tiled(tmp_path / "a"), tiled(tmp_path / "b", values=lambda lon, lat: 2 * lat + lon / 10 + 3)
    _view(app, str(tmp_path / "a"), ndown="0"), _view(app, str(tmp_path / "b"), panel=2, ndown="0")
    for panel in (1, 2):
        _wait_for_times(app, panel=panel)
    maps = json.dumps([{"viewer": n, "stream": 0, "vars": ["THETA"], "step": 0, "level": 0} for n in (1, 2)])
    reply = get_json(app, "/api/viewer/linked", maps=maps, difference="[2, 1]")[1]
    assert reply["ok"] and reply["difference"]["ok"], reply
    drawn = json.dumps({"1": reply["maps"]["1"]["drawn"], "2": reply["maps"]["2"]["drawn"], "difference": reply["difference"]["drawn"]})
    found = get_json(app, "/api/viewer/linked/values", x=32.5, y=21.5, drawn=drawn)[1]
    assert found["values"] == pytest.approx({"1": 46.25, "2": 49.25, "difference": 3}, abs=1e-3)


def test_two_meshes_in_metres_are_shown_and_their_difference_refused(app, tmp_path):  # noqa: F811
    for number, folder in enumerate(("a", "b"), 1):
        places_of("nodes in metres", tmp_path / folder)
        _view(app, str(tmp_path / folder), panel=number, ndown="0")
        _wait_for_times(app, panel=number)
    maps = json.dumps([{"viewer": n, "stream": 0, "vars": ["field"], "step": 0, "level": 0} for n in (1, 2)])
    reply = get_json(app, "/api/viewer/linked", maps=maps, difference="[2, 1]")[1]
    assert reply["ok"] and reply["maps"]["1"]["ok"] and reply["maps"]["2"]["ok"], reply
    assert not reply["difference"]["ok"] and "no longitudes and latitudes" in reply["difference"]["error"]


@pytest.mark.parametrize("name", ["lat", "lon"])
def test_a_variable_named_as_the_axis_of_its_map(name):
    """A mesh file's own latitudes can be mapped, on a map whose axis has that name too."""
    lat, lon = np.meshgrid(np.arange(20.0), np.arange(30.0, 50), indexing="ij")
    data = xr.DataArray(
        {"lat": lat, "lon": lon}[name], dims=("lat", "lon"), name="v",
        coords={"lat": ("lat", lat[:, 0], {"units": "degrees_north"}), "lon": ("lon", lon[0], {"units": "degrees_east"})},
    )
    about = viewer_catalogue.describe_variables(data.to_dataset(), None)["v"]
    item, _, limits, _ = viewer_plots.draw_map(data, about, name)
    assert item["axes"] == "lonlat" and limits == {"lat": [0, 19], "lon": [30, 49]}[name]


# ---- a column with gaps in it ----

@pytest.mark.parametrize("times, large", [(1, False), (3, False), (3, True)])
def test_values_below_a_gap_in_the_water_are_plotted(app, tmp_path, times, large, monkeypatch):  # noqa: F811
    """A mean of observations, as the World Ocean Atlas's, can have no value at some depths and one below them: each that
    there is is in the plots of all depths, down to the last. large: where the grid is, only a gap that has been seen has the
    depths below it looked at, so the value below the only gap of a column is not found."""
    if large:
        monkeypatch.setattr(viewer_point, "PAST_BYTES", 0)
    folder = tmp_path / "run"
    folder.mkdir()
    depth = np.arange(0.0, 200, 10)
    values = np.zeros((times, 20, 3, 4), dtype="float32") + 5 + np.arange(20)[:, None, None] + 100 * np.arange(times)[:, None, None, None]
    values[:, [6, 7, 11, 12, 13, 15, 16, 18, 19], 1, 1] = np.nan
    values[:, 12:, 1, 2] = np.nan
    values[:, [*range(9, 15), *range(16, 20)], 1, 3] = np.nan
    xr.Dataset(
        {"n_mn": (("time", "depth", "lat", "lon"), values, {"units": "umol kg-1"})},
        coords={
            "time": ("time", 15.0 + 30 * np.arange(times), {"units": "days since 1990-01-01"}),
            "depth": ("depth", depth, {"units": "m", "positive": "down", "axis": "Z"}),
            "lat": ("lat", [50.0, 51, 52], {"units": "degrees_north"}), "lon": ("lon", [0.0, 1, 2, 3], {"units": "degrees_east"}),
        },
    ).to_netcdf(folder / "woa.nc", encoding={"n_mn": {"_FillValue": 1e20, "chunksizes": (1, 1, 3, 4)}})
    _view(app, str(folder), ndown="0")
    _wait_for_times(app)
    asked = dict(stream=0, vars=json.dumps(["n_mn"]), step=0, level=0)
    for lon, deepest in ((1, 17), (2, 11), (3, 8 if large else 15)):
        cell = {"lat": 1, "lon": lon}
        clicked = get_json(app, "/api/viewer/point", x=lon, y=51, **asked)
        assert clicked[1].get("cell", cell) == cell
        for kind in ("profile", "meanprofile", "section")[:3 if times > 1 else 1]:
            for _ in range(100):
                made = get_json(app, "/api/viewer/point/plot", cell=json.dumps(cell), kind=kind, **asked)[1]
                assert made["ok"], made
                if made["complete"]:
                    break
            data = app.viewers[1].points.data(app.viewers[1].catalogue, 0, ["n_mn"], cell, ())
            assert data.depths == (0, deepest)
            here = np.where(np.arange(20) <= deepest, values[:, :, 1, lon], np.nan)
            drawn = _sources(made["item"])
            if kind == "section":
                assert sorted(drawn["pt-cells"]["value"][np.isfinite(drawn["pt-cells"]["value"])]) == pytest.approx(sorted(here[np.isfinite(here)]))
            else:
                line = drawn["pt-line"]
                wanted = here[0] if kind == "profile" else here.mean(axis=0)
                has = np.isfinite(line["y"]) & np.isfinite(line[next(key for key in ("value", "x", "mean") if key in line)])
                assert line["y"][has] == pytest.approx(depth[np.isfinite(wanted)])
