"""The plots of a location of ROMS output are at the real depths of its levels (oceanval.viewer_roms), and its s, which runs
from -1 at the sea bed to 0 at the surface, is never taken for a depth or a height. The depths expected are worked out here
with numpy, from ROMS's two equations and what the files were made with."""

import json

import numpy as np
import pytest
import xarray as xr
from test_app import get_json, leftover_dir  # noqa: F401 (leftover_dir is autouse)
from test_viewer_app import _view, _wait_for_times, app  # noqa: F401 (app is a fixture)
from test_viewer_browser import page  # noqa: F401 (a fixture)
from test_viewer_linked import _choose, _link, _settled, part
from test_viewer_linked import _open as in_browser
from test_viewer_linked_app import _open
from test_viewer_linked_point import click, plot

from oceanval import viewer_catalogue, viewer_point, viewer_roms
from oceanval.viewer_linked_point import matched
from oceanval.viewer_point_plots import _Depths
from oceanval.viewer_point_together import in_metres, shared_depths

NY, NX, N, TIMES = 6, 7, 5, 3
HC = 4.0
LAND = [(2, 3), (4, 1)]
FILL = 1e37
CELL = (1, 2)


def stretching(count):
    """Cs of a level at each s, evenly spaced: (s, Cs), of the edges of the cells and of their middles."""
    edges = np.arange(count + 1) / count - 1
    middles = (edges[1:] + edges[:-1]) / 2
    return (edges, np.sinh(3 * edges) / np.sinh(3)), (middles, np.sinh(3 * middles) / np.sinh(3))


def bed():
    y, x = np.mgrid[:NY, :NX]
    return 12.0 + 7.0 * x + 11.0 * y


def surface():
    """zeta at each time, tides of a metre or so that are not the same everywhere."""
    y, x = np.mgrid[:NY, :NX]
    return np.stack([time_of * (1.0 + 0.05 * x + 0.02 * y) for time_of in (-1.2, 0.3, 1.5)])


def sea():
    wet = np.ones((NY, NX), dtype=bool)
    for cell in LAND:
        wet[cell] = False
    return wet


def write(path, transform=2, names="s_rho", pieces="Cs_w", time="ocean_time", zeta=True, h=True, mask=True, header=False, flipped=False,
          described=2, times=TIMES, land=FILL):
    """ROMS output with temp, u, and AKt on the edges of the cells, bottom first. names: the variable of s, or None (CROCO's
    can have none). pieces: Cs_w, Cs_r or none of them. header: CROCO's, with s, Cs and hc in its header. described: which
    of CF's names s has. flipped: turned over, surface first."""
    (s_w, cs_w), (s_r, cs_r) = stretching(N)
    wet = sea()
    level = np.arange(N)[None, :, None, None]
    temp = 10.0 + level + 0.1 * np.arange(times)[:, None, None, None] + 0.01 * np.arange(NX)[None, None, None]
    temp = np.where(wet, np.broadcast_to(temp, (times, N, NY, NX)), land)
    # (a velocity has a value beside land too)
    u = np.broadcast_to(0.1 * level + 0.05, (times, N, NY, NX - 1)).copy()
    mixing = np.where(wet, np.broadcast_to(np.arange(N + 1)[None, :, None, None] * 1.0, (times, N + 1, NY, NX)), land)
    y, x = np.mgrid[:NY, :NX].astype("float64")
    fill = {"_FillValue": FILL}
    variables = {
        "temp": ((time, "s_rho", "eta_rho", "xi_rho"), temp, {"units": "Celsius", "coordinates": "lon_rho lat_rho", **fill}),
        "u": ((time, "s_rho", "eta_u", "xi_u"), u, {"units": "meter second-1", "coordinates": "lon_u lat_u", **fill}),
        "AKt": ((time, "s_w", "eta_rho", "xi_rho"), mixing, {"units": "m2 s-1", "coordinates": "lon_rho lat_rho", **fill}),
        "lon_rho": (("eta_rho", "xi_rho"), x - 70, {"units": "degrees_east"}),
        "lat_rho": (("eta_rho", "xi_rho"), y + 30, {"units": "degrees_north"}),
        "lon_u": (("eta_u", "xi_u"), x[:, 1:] - 70.5, {"units": "degrees_east"}),
        "lat_u": (("eta_u", "xi_u"), y[:, 1:] + 30, {"units": "degrees_north"}),
        time: ((time,), np.arange(times) * 30.0 + 15, {"units": "days since 2000-01-01", "standard_name": "time"}),
    }
    attributes = {"type": "ROMS/TOMS history file"}
    if zeta:
        variables["zeta"] = ((time, "eta_rho", "xi_rho"), np.where(wet, surface()[:times], land), {"units": "meter", **fill})
    if h:
        variables["h"] = (("eta_rho", "xi_rho"), bed(), {"units": "meter"})
    if mask:
        variables["mask_rho"] = (("eta_rho", "xi_rho"), wet.astype("float64"), {})
    called = {"positive": "up", "standard_name": f"ocean_s_coordinate_g{described}"} if described else {}
    if names:
        variables[names] = (("s_rho",), s_r, called)
    if header:
        attributes.update(type="ROMS history file", VertCoordType="NEW", hc=HC, sc_w=s_w, Cs_w=cs_w)
    else:
        variables["hc"] = ((), HC, {})
        if transform:
            variables["Vtransform"] = ((), transform, {})
        if pieces == "Cs_w":
            variables.update(s_w=(("s_w",), s_w, called), Cs_w=(("s_w",), cs_w, {}))
        if pieces == "Cs_r":
            variables.update(Cs_r=(("s_rho",), cs_r, {}))
    # (the attribute is the variable's, not a coordinate of xarray's own)
    ds = xr.Dataset({name: (dims, values, dict(said)) for name, (dims, values, said) in variables.items()}, attrs=attributes)
    if flipped:
        ds = ds.isel(s_rho=slice(None, None, -1), s_w=slice(None, None, -1))
    ds.to_netcdf(path)
    return str(path)


def depths(cells, zeta, transform=2, edges=False, middles=False):
    """The depth of each level below the sea surface, bottom first: the mean of those at some cells, where the sea surface is
    zeta (one for each cell, or for each time and cell, whose mean is given)."""
    (s_w, cs_w), (s_r, cs_r) = stretching(N)
    s, stretched = (s_r, cs_r) if middles else (s_w, cs_w)
    found = []
    for at_time in np.atleast_2d(zeta):
        for cell, level in zip(cells, at_time):
            h = bed()[cell]
            if transform == 2:
                z = level + (level + h) * (HC * s + h * stretched) / (HC + h)
            else:
                still = HC * s + (h - HC) * stretched
                z = still + level * (1 + still / h)
            deep = level - z
            found.append(deep if edges or middles else (deep[1:] + deep[:-1]) / 2)
    return np.mean(found, axis=0)


def zeta_at(cells, times=slice(None)):
    return np.stack([surface()[times][..., j, i] for j, i in cells], axis=-1)


class Plots:
    """The plots of a cell of a simulation, read to the end."""

    def __init__(self, folder, name="temp", cell=CELL):
        self.catalogue = viewer_catalogue.scan(str(folder), 0)
        self.stream = next(each["id"] for each in self.catalogue.streams if name in each["variables"])
        self.about = self.catalogue.about(self.stream, name)
        self.points = viewer_point.Points()
        self.data = self.points.data(self.catalogue, self.stream, [name], dict(zip(self.about["horizontal"], cell)), ())

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.points.close()
        self.catalogue.close()

    def state(self, kind, step=0):
        want = viewer_point.Want(kind, self.data.shown(step), self.about["surface_level"])
        for _ in range(400):
            state, complete, error = self.points.follow("page", self.data, want)
            assert not error
            if complete:
                return state
        raise AssertionError("It was never read.")

    def depths(self, kind="profile", step=0):
        state = self.state(kind, step)
        assert state.about is not None, self.data.notes()
        assert (state.about["level_units"], state.about["level_positive"]) == ("m", "down")
        return np.array(state.about["level_values"])

    def axis(self, kind="profile"):
        state = self.state(kind)
        return _Depths(state.about or self.about, state.levels)


# ---- s is not a depth ----

@pytest.mark.parametrize("names", ["s_rho", None], ids=["with s", "without s"])
def test_the_levels_are_numbered_from_the_bottom(tmp_path, names):
    """s of -0.9 to -0.1 was taken for heights in metres, and the bottom for the surface."""
    write(tmp_path / "his.nc", names=names)
    catalogue = viewer_catalogue.scan(str(tmp_path), 0)
    for name, levels in (("temp", N), ("AKt", N + 1)):
        about = catalogue.about(0, name)
        assert about["level_labels"] == ["0 (bottom)", *map(str, range(1, levels - 1)), f"{levels - 1} (surface)"]
        assert about["surface_level"] == levels - 1
        assert about["level_positive"] is None and about["level_units"] == "" and about["level_values"] == list(range(levels))
        # nor are they put beside the depths of another simulation
        assert in_metres(about) is None
        others = dict(about, level_values=[0.5, 1.0, 30.0], level_units="m", level_positive="down", level_labels=None, levels=3)
        assert shared_depths([others, about])[1] is None
    summary = catalogue.summary()
    assert summary["streams"][0]["roms"]
    assert summary["variables"]["temp"]["streams"][0]["level_labels"][-1] == f"{N - 1} (surface)"
    catalogue.close()


def test_the_edges_have_levels_without_a_variable_of_s(tmp_path):
    """CROCO's files can have none of s_w: AKt was taken for a variable with no levels, and its map was of the bottom."""
    write(tmp_path / "his.nc", header=True, names=None)
    with Plots(tmp_path, "AKt") as plots:
        assert (plots.about["vertical"], plots.about["levels"], plots.about["surface_level"]) == ("s_w", N + 1, N)
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0), edges=True), rtol=1e-6, atol=1e-9)


@pytest.mark.parametrize("attributes, values, end", [
    ({"standard_name": "ocean_sigma_coordinate", "positive": "up"}, [-1.0, -0.5, 0.0], "surface_last"),
    ({"standard_name": "ocean_sigma_coordinate", "positive": "up"}, [0.0, -0.5, -1.0], "surface_first"),
    ({"standard_name": "ocean_sigma_coordinate", "positive": "down"}, [0.1, 0.5, 0.9], "surface_first"),
    ({"standard_name": "ocean_s_coordinate_g1"}, [-0.9, -0.5, -0.1], "surface_last"),
    ({"standard_name": "depth", "positive": "down"}, [0.1, 0.5, 0.9], None),
    ({"standard_name": "height", "positive": "up"}, [-0.9, -0.5, -0.1], None),
])
def test_what_is_a_share_of_the_water(attributes, values, end):
    """By CF's name for it, whatever the model: real depths of less than a metre are left as they are."""
    assert viewer_roms.surface_end(xr.Dataset(coords={"lev": ("lev", values, attributes)}), "lev") == end


# ---- the depths ----

@pytest.mark.parametrize("transform", [1, 2])
@pytest.mark.parametrize("names, time", [("s_rho", "ocean_time"), (None, "ocean_time"), ("s_rho", "time3")])
def test_a_profile_is_at_the_depths_of_its_time(tmp_path, transform, names, time):
    write(tmp_path / "his.nc", transform=transform, names=names, time=time, described=transform)
    with Plots(tmp_path) as plots:
        for step in range(TIMES):
            expected = depths([CELL], zeta_at([CELL], step), transform)
            np.testing.assert_allclose(plots.depths(step=step), expected, rtol=1e-6)
        # (the tide moves them by more than that)
        assert np.abs(plots.depths(step=0) - plots.depths(step=2)).max() > 1
        axis = plots.axis()
        assert axis.label == "Depth (m)" and axis.bottom > axis.top >= 0
        assert plots.data.notes() == []


@pytest.mark.parametrize("kind", ["meanprofile", "section", "depths", "series"])
def test_the_depths_over_the_times_are_their_mean(tmp_path, kind):
    write(tmp_path / "his.nc")
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(kind), depths([CELL], zeta_at([CELL])), rtol=1e-6)


def test_the_edges_of_the_cells(tmp_path):
    write(tmp_path / "his.nc")
    with Plots(tmp_path, "AKt") as plots:
        found = plots.depths()
        np.testing.assert_allclose(found, depths([CELL], zeta_at([CELL], 0), edges=True), rtol=1e-6, atol=1e-9)
        assert found[-1] == pytest.approx(0, abs=1e-9) and found[0] == pytest.approx(bed()[CELL] + surface()[0][CELL])


@pytest.mark.parametrize("name, dims, step", [("u", ("eta_u", "xi_u"), (0, 1)), ("v", ("eta_v", "xi_v"), (1, 0))], ids=["u", "v"])
def test_a_velocity_is_between_two_cells(tmp_path, name, dims, step):
    """u between those of a row, and v those of a column."""
    path = write(tmp_path / "his.nc")
    if name == "v":
        with xr.open_dataset(path, decode_times=False) as ds:
            made = ds.drop_vars("u").load()
        values = np.broadcast_to(0.1 * np.arange(N)[None, :, None, None], (TIMES, N, NY - 1, NX)).copy()
        made["v"] = (("ocean_time", "s_rho", *dims), values, {"units": "meter second-1", "coordinates": "lon_v lat_v"})
        y, x = np.mgrid[:NY - 1, :NX].astype("float64")
        made = made.assign(lon_v=(dims, x - 70, {"units": "degrees_east"}), lat_v=(dims, y + 30.5, {"units": "degrees_north"}))
        made.to_netcdf(path)
    cells = [CELL, (CELL[0] + step[0], CELL[1] + step[1])]
    with Plots(tmp_path, name) as plots:
        for step in range(TIMES):
            np.testing.assert_allclose(plots.depths(step=step), depths(cells, zeta_at(cells, step)), rtol=1e-6)
        np.testing.assert_allclose(plots.depths("meanprofile"), depths(cells, zeta_at(cells)), rtol=1e-6)


@pytest.mark.parametrize("mask", [True, False], ids=["with a mask", "without a mask"])
def test_a_velocity_beside_land(tmp_path, mask):
    """The bed is given over land too, so the mean of the two would be of a depth that is no sea's. Without a mask, land is
    where the sea surface is missing."""
    write(tmp_path / "his.nc", mask=mask)
    (row, column), = LAND[:1]
    with Plots(tmp_path, "u", (row, column)) as plots:
        only = [(row, column + 1)]
        np.testing.assert_allclose(plots.depths(), depths(only, zeta_at(only, 0)), rtol=1e-6)


def test_croco_with_its_grid_in_another_file(tmp_path):
    """s, Cs and hc are in the header, s_rho is not there, and the bed is in croco_grd.nc."""
    write(tmp_path / "croco_his.nc", header=True, names=None, h=False, mask=False)
    grid = {"h": (("eta_rho", "xi_rho"), bed()), "mask_rho": (("eta_rho", "xi_rho"), sea().astype("float64"))}
    xr.Dataset(grid).to_netcdf(tmp_path / "croco_grd.nc")
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0)), rtol=1e-6)
        assert viewer_roms.words(plots.catalogue, plots.stream, plots.about) == "worked out from the s levels, h (in croco_grd.nc) and zeta"


def test_another_file_type_says_how_deep_they_are(tmp_path):
    write(tmp_path / "avg.nc", pieces=None, transform=None, described=None, h=False)
    ds = xr.open_dataset(write(tmp_path / "whole.nc"), decode_times=False).load()
    ds.close()
    ds.rename(temp="salt").drop_vars(["u", "AKt"]).to_netcdf(tmp_path / "whole.nc", mode="w")
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0)), rtol=1e-6)


def test_the_middles_of_the_cells_as_the_file_has_them(tmp_path):
    """Without Cs_w, by Cs_r and s_rho."""
    write(tmp_path / "his.nc", pieces="Cs_r")
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0), middles=True), rtol=1e-6)
    with Plots(tmp_path, "AKt") as plots:
        # (its edges are not said)
        assert plots.state("profile").about is None and "no Cs_w." in plots.data.notes()[0]


@pytest.mark.parametrize("described", [1, 2])
def test_the_equation_by_the_name_of_the_levels(tmp_path, described):
    """A file that has lost Vtransform still says which equation its levels go by, in the name CF gives them."""
    write(tmp_path / "his.nc", transform=None, described=described)
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0), described), rtol=1e-6)


def test_output_turned_over(tmp_path):
    write(tmp_path / "his.nc", flipped=True)
    with Plots(tmp_path) as plots:
        assert plots.about["surface_level"] == 0
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 0))[::-1], rtol=1e-6)


def test_one_time_without_a_dimension(tmp_path):
    with xr.open_dataset(write(tmp_path / "whole.nc"), decode_times=False) as ds:
        ds.isel(ocean_time=2).to_netcdf(tmp_path / "his.nc")
    (tmp_path / "whole.nc").unlink()
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], zeta_at([CELL], 2)), rtol=1e-6)
        assert plots.data.notes() == []


# ---- what is missing ----

@pytest.mark.parametrize("options, missing", [
    ({"pieces": None}, "no Cs_w."), ({"h": False}, "no h."), ({"pieces": None, "h": False}, "no Cs_w or h."),
])
@pytest.mark.parametrize("names", ["s_rho", None], ids=["with s", "without s"])
def test_a_missing_piece_is_named_and_the_levels_numbered(tmp_path, options, missing, names):
    write(tmp_path / "his.nc", names=names, **options)
    with Plots(tmp_path) as plots:
        axis = plots.axis()
        assert axis.label == "Level" and not axis.own
        # the surface, the last level, is on top
        assert axis.at[-1] == axis.at.min() and axis.bottom > axis.top
        assert list(axis.text())[-1] == f"Level {N - 1} (surface)"
        assert plots.data.notes() == [f"The levels are numbered, as the files do not say how deep they are: they have {missing}"]
        assert viewer_roms.words(plots.catalogue, plots.stream, plots.about) == f"not found: {missing[:-1]}"


def test_with_no_sea_surface_the_water_is_at_rest(tmp_path):
    write(tmp_path / "his.nc", zeta=False)
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], [0.0]), rtol=1e-6)
        assert plots.data.still and plots.data.notes() == [viewer_point.NO_SURFACE]


def test_where_the_sea_surface_is_missing_the_water_is_at_rest(tmp_path):
    path = write(tmp_path / "whole.nc")
    ds = xr.open_dataset(path, decode_times=False).load()
    ds.close()
    ds["zeta"][:, CELL[0], CELL[1]] = np.nan
    ds.to_netcdf(tmp_path / "his.nc")
    (tmp_path / "whole.nc").unlink()
    with Plots(tmp_path) as plots:
        np.testing.assert_allclose(plots.depths(), depths([CELL], [0.0]), rtol=1e-6)
        assert plots.data.notes() == [viewer_roms.STILL_THERE]


@pytest.mark.parametrize("value", [np.nan, 1e37])
def test_where_the_bed_is_missing_the_levels_are_numbered(tmp_path, value):
    ds = xr.open_dataset(write(tmp_path / "whole.nc"), decode_times=False).load()
    ds.close()
    ds["h"][CELL] = value
    ds.to_netcdf(tmp_path / "his.nc")
    (tmp_path / "whole.nc").unlink()
    with Plots(tmp_path) as plots:
        assert plots.axis().label == "Level"
        assert plots.data.notes() == ["The levels are numbered, as the depth of the sea bed (h) is missing there."]


# ---- the click, and what is read ----

def test_the_bed_is_not_read_on_the_click(tmp_path):
    write(tmp_path / "his.nc")
    with Plots(tmp_path) as plots:
        assert "profile" in plots.data.plots(viewer_point.Want("series", plots.data.shown(0), N - 1))
        assert plots.data.column.h is None


def asked(app, path, **query):
    """What the page is told of a map of temp, or of a plot of it, asked for until all of it is read."""
    for _ in range(300):
        status, reply = get_json(app, path, stream=0, vars='["temp"]', step=0, level=N - 1, first="", last="", page="p", **query)
        assert status == 200 and reply["ok"], reply
        if reply.get("complete", True):
            return reply
        query["seen"] = reply["seen"]
    raise AssertionError("It was never read.")


def test_the_window(app, tmp_path):
    """The page is given depths for the drop-down of a plot of one depth, and an axis of depths, not of s."""
    folder = tmp_path / "run"
    folder.mkdir()
    write(folder / "his.nc")
    _view(app, str(folder), ndown="0")
    _wait_for_times(app)
    y, x = CELL
    found = asked(app, "/api/viewer/point", x=x - 70, y=y + 30)
    kinds = [plot["kind"] for plot in found["plots"]]
    assert {"series", "profile", "meanprofile"} <= set(kinds)
    cell = json.dumps(found["cell"])
    profile = asked(app, "/api/viewer/point/plot", cell=cell, kind="profile")
    text = json.dumps(profile["item"])
    assert "Depth (m)" in text and "Height" not in text
    series = asked(app, "/api/viewer/point/plot", cell=cell, kind="series")
    texts = [str(each["text"]) for each in series["depths"]]
    expected = depths([CELL], zeta_at([CELL]))
    np.testing.assert_allclose(sorted(float(one.split()[0]) for one in texts), sorted(expected), atol=0.06)


DOWN = np.array([1.0, 5.0, 10.0, 20.0, 40.0])


def on_depths(folder):
    """Output of the same place whose levels are at depths, as many of them as ROMS has: 20 degrees less a tenth of each."""
    folder.mkdir()
    lons, lats = np.arange(-71.0, -62.0), np.arange(29.0, 38.0)
    values = np.broadcast_to(20 - DOWN[None, :, None, None] / 10, (TIMES, N, lats.size, lons.size)).astype("float32")
    xr.Dataset(
        {"temp": (("time", "z", "lat", "lon"), values, {"units": "Celsius"})},
        coords={
            "time": ("time", np.arange(TIMES) * 30.0 + 15, {"units": "days since 2000-01-01"}),
            "z": ("z", DOWN, {"units": "m", "positive": "down"}),
            "lat": ("lat", lats, {"units": "degrees_north"}), "lon": ("lon", lons, {"units": "degrees_east"}),
        },
    ).to_netcdf(folder / "grid.nc")
    return str(folder)


def test_a_linked_profile_is_beside_real_depths(app, tmp_path):
    """Beside a model on depths, the levels are at theirs; and a depth of one goes with the nearest of the other's, where s
    was taken for metres and every level but the last went with the shallowest."""
    here, there = tmp_path / "roms", on_depths(tmp_path / "depths")
    here.mkdir()
    write(here / "his.nc")
    _open(app, str(here), str(there))
    maps = {1: {"vars": ["temp"], "level": 1}, 2: {"vars": ["temp"], "level": 0}}
    y, x = CELL
    found = click(app, maps, lon=x - 70.0, lat=y + 30.0)
    assert found["found"], found
    drawn, _ = plot(app, "profile", found, maps)
    np.testing.assert_allclose(np.sort(drawn["pt-drawn-1"]["y"]), np.sort(depths([CELL], zeta_at([CELL], 0))), rtol=1e-3)
    np.testing.assert_allclose(np.sort(drawn["pt-drawn-2"]["y"]), DOWN, rtol=1e-6)
    # level 1 is 26 m down, and goes with 20 m
    about = viewer_catalogue.scan(str(here), 0).about(0, "temp")
    others = viewer_catalogue.scan(str(there), 0).about(0, "temp")
    deep = viewer_point.at_depths(about, depths([CELL], zeta_at([CELL], 0)))
    assert matched((deep, list(range(N))), (others, list(range(5))), 1)[0] == int(np.abs(DOWN - deep["level_values"][1]).argmin())


def test_the_page(page, tmp_path):
    """The map opens at the surface, its levels numbered. Beside a model on depths only the surface has its match, however
    many levels each has: s was matched as if it were metres."""
    tab, app = page
    folder = tmp_path / "a"
    folder.mkdir()
    write(folder / "his.nc")
    in_browser(tab, app, str(folder), on_depths(tmp_path / "b"))
    _choose(tab, "temp")
    options = tab.locator(f"{part(1, 'level')} option").all_text_contents()
    assert options == ["0 (bottom)", "1", "2", "3", "4 (surface)"] and tab.input_value(part(1, "level")) == "4"
    told = tab.text_content(part(1, "info"))
    assert "ROMS" in told and "worked out from the s levels, h and zeta" in told
    _link(tab)
    assert tab.text_content(part(2, "at")).endswith("1 m")
    tab.select_option("#vw-shared-side [data-vw=level]", "1")
    _settled(tab)
    assert "with no depths to match them by" in tab.inner_text("[data-panel='2']")


def test_two_runs_of_roms_go_by_their_levels(page, tmp_path):
    tab, app = page
    folders = [tmp_path / "a", tmp_path / "b"]
    for folder in folders:
        folder.mkdir()
        write(folder / "his.nc", flipped=folder is folders[1])
    in_browser(tab, app, *map(str, folders))
    _choose(tab, "temp")
    _link(tab)
    assert tab.text_content(part(2, "at")).endswith("0 (surface)")
    tab.select_option("#vw-shared-side [data-vw=level]", "1")
    _settled(tab)
    # (the second's are surface first)
    assert tab.text_content(part(2, "at")).endswith(" 3") and "depths to match" not in tab.inner_text("[data-panel='2']")
