"""The levels of output that has no depths along them (oceanval.viewer_levels), in files laid out as the models write them:
which end is the surface, and the depths of a location's plots, by what the file has of them. The depths expected are those
the files were made from, or are worked out with numpy."""

import netCDF4
import numpy as np
import pytest
import xarray as xr
from test_viewer_nemo import Plots
from viewer_simulations import levels_file, nemo_cells

from oceanval import viewer_levels, viewer_missing

NT, NZ, NY, NX = 4, 5, 6, 7
CELL = {"y": 3, "x": 4}
# the thickness of the cells at CELL from the surface down, at rest, and how much they are stretched at each time
THICK = np.array([1.0, 2.0, 4.0, 8.0, 5.0])
STRETCH = np.array([1.0, 1.1, 0.95, 1.2])
BED = float(THICK.sum())
VALUES = 20.0 - np.arange(NZ)


def middles(thickness):
    return np.cumsum(thickness, axis=-1) - thickness / 2


# the depths of the middles of the cells at each time, from the surface down
DEPTHS = middles(THICK * STRETCH[:, None])
ETA = BED * (STRETCH - 1)


def spread(column, up=False):
    """A field (times, levels, y, x) of columns (times by levels, or levels) of the surface first, the same but for a share at
    each cell, that is 1 at CELL. up: with the level at the bed first."""
    column = np.broadcast_to(np.asarray(column, dtype="float64"), (NT, NZ))
    share = 1 + 0.1 * (np.arange(NY)[:, None] - CELL["y"]) + 0.05 * (np.arange(NX) - CELL["x"])
    field = column[:, :, None, None] * share
    return (field[:, ::-1] if up else field).copy()


def dataset(variables, dim, up=False, coordinate=None, attrs=None, **held):
    """An open file of temp on levels along dim, with variables ({name: (dims, values, attributes)})."""
    temp = np.broadcast_to(VALUES[None, :, None, None], (NT, NZ, NY, NX))
    ds = xr.Dataset({
        "temp": (("time", dim, "lat", "lon"), (temp[:, ::-1] if up else temp).copy(), {"units": "degC"}), **variables,
    }, coords={
        "time": ("time", np.arange(NT) + 0.5, {"units": "days since 2000-01-01"}),
        "lat": ("lat", 50 + np.arange(NY) / 10, {"units": "degrees_north"}),
        "lon": ("lon", np.arange(NX) / 10, {"units": "degrees_east"}),
    }, attrs=attrs)
    if coordinate is not None:
        ds[dim] = (dim, *coordinate)
    return ds.assign(**held)


def on(dim):
    return "time", dim, "lat", "lon"


AT = {"lat": CELL["y"], "lon": CELL["x"]}
INDEX = np.arange(1, NZ + 1)


def getm(up=True):
    """GETM's: the levels numbered, from the bed up, and the thickness of each at each time."""
    said = {"units": "level", "long_name": "general vertical coordinates"} if up else {"units": "level", "positive": "down"}
    return dataset({
        "hn": (on("level"), spread(THICK * STRETCH[:, None], up), {"units": "m", "standard_name": "cell_thickness"}),
    }, "level", up, (INDEX.astype("float64"), said))


def gotm():
    """GOTM's: a height, at each time, that is named as the dimension is."""
    return dataset({}, "z", True, None).assign_coords(
        z_=(on("z"), -spread(DEPTHS, True), {"units": "m", "long_name": "depth", "positive": "up", "axis": "Z"}),
    )


def hbm():
    """HBM's: the levels numbered from the surface, and the depth of each, which is 0 below the bed, as are the cells there."""
    depth = spread(DEPTHS)
    depth[:, 4] = 0.0
    ds = dataset({"depth": (on("lev"), depth, {"units": "m", "standard_name": "depth", "positive": "down"})}, "lev", False, (
        INDEX, {"standard_name": "model_level_number", "positive": "down"},
    ))
    ds["temp"][:, 4] = np.nan
    return ds


def symphonie():
    """SYMPHONIE's: nk_t numbers the levels from the bed up, and depth_t, below 0, does not change in time."""
    return dataset({
        "depth_t": (("nk_t", "lat", "lon"), -spread(DEPTHS[0], True)[0], {"units": "m", "long_name": "depth"}),
    }, "nk_t", True, (INDEX, {"axis": "Z", "positive": "up"}))


SHARES = np.array([-0.05, -0.2, -0.4, -0.65, -0.9])


def sigma(name="layer_sigma", eta=True, bed="bed", terms=True, standard="ocean_sigma_coordinate", up=True):
    """Levels that are shares of the water, by a formula of the CF conventions."""
    share = 1 + 0.1 * (np.arange(NY)[:, None] - CELL["y"]) + 0.05 * (np.arange(NX) - CELL["x"])
    held = {name: ("layer", SHARES[::-1] if up else SHARES, {"standard_name": standard})}
    if terms:
        held[name][2]["formula_terms"] = f"sigma: {name} eta: eta depth: bed"
    if eta:
        held["eta"] = (("time", "lat", "lon"), ETA[:, None, None] * share, {"units": "m"})
    if bed == "bed":
        held["bed"] = (("lat", "lon"), BED * share, {"units": "m", "positive": "down"})
    elif bed == "height":
        held["bed"] = (("lat", "lon"), -BED * share, {"units": "m", "standard_name": "altitude"})
    return dataset({}, "layer", up, None, **held)


def write(ds, path):
    """ds in a file. (GOTM's z has the name of one of its dimensions, which a Dataset with it cannot be made with)"""
    if "z_" not in ds.variables:
        ds.to_netcdf(path)
        return
    with netCDF4.Dataset(path, "w", format="NETCDF3_CLASSIC") as handle:
        for dim, size in ds.sizes.items():
            handle.createDimension(dim, size)
        for name, variable in ds.variables.items():
            made = handle.createVariable(name.rstrip("_"), "f8", variable.dims)
            made.setncatts(variable.attrs)
            made[...] = variable.values


# ---- the plots ----

@pytest.mark.parametrize("make,up,depths,words", [
    (getm, True, DEPTHS, "worked out from hn"),
    # the same output the other way up is at the same depths
    (lambda: getm(False), False, DEPTHS, "worked out from hn"),
    (gotm, True, DEPTHS, "z"),
    (hbm, False, DEPTHS[:, :4], "depth"),
    (symphonie, True, DEPTHS[[0] * NT], "depth_t"),
    (sigma, True, -SHARES * (BED + ETA[:, None]), "worked out from layer_sigma, bed and eta"),
    (lambda: sigma(up=False), False, -SHARES * (BED + ETA[:, None]), "worked out from layer_sigma, bed and eta"),
    (lambda: sigma(bed="height"), True, -SHARES * (BED + ETA[:, None]), "worked out from layer_sigma, bed and eta"),
], ids=["getm", "getm upside down", "gotm", "hbm", "symphonie", "sigma", "sigma upside down", "the height of the bed"])
def test_a_location_is_at_its_depths(tmp_path, make, up, depths, words):
    write(make(), tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        about = plots.data.about
        surface = NZ - 1 if up else 0
        assert about["surface_level"] == surface and about["level_labels"][surface].endswith("(surface)")
        assert viewer_levels.words(plots.catalogue, 0, about) == words
        assert plots.catalogue.summary()["variables"]["temp"]["streams"][0]["depths_from"] == words
        order = slice(None, None, -1) if up else slice(None)
        for step in (0, 3):
            found, values = plots.depths("profile", step=step, level=surface)
            np.testing.assert_allclose(found[order], depths[step], rtol=1e-6)
            np.testing.assert_allclose(values[0][order], VALUES[:depths.shape[1]])
        # and over all of the times, on average
        found, _ = plots.depths("meanprofile", level=surface)
        np.testing.assert_allclose(found[order], depths.mean(axis=0), rtol=1e-6)
        assert plots.data.notes() == []


def test_a_sea_surface_that_is_not_there(tmp_path):
    write(sigma(eta=False), tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        found, _ = plots.depths("profile", level=NZ - 1)
        np.testing.assert_allclose(found[::-1], -SHARES * BED)
        assert "water at rest" in plots.data.notes()[0]


def test_delft3d_fms_layers_of_two_kinds(tmp_path):
    """The upper ones are shares of the water down to 10 m, and the others at depths: each is missing in the other's variable."""
    ds = sigma(name="layer_sigma", terms=False)
    shares, heights = np.array([np.nan, np.nan, np.nan, -0.75, -0.25]), np.array([-19.0, -16.0, -12.0, np.nan, np.nan])
    ds["layer_sigma"] = ("layer", shares, {"standard_name": "ocean_sigma_coordinate"})
    ds["layer_z"] = ("layer", heights, {"standard_name": "altitude", "units": "m"})
    ds["change"] = ((), 10.0, {"units": "m"})
    ds["layer_sigma_z"] = ("layer", np.arange(5.0), {
        "standard_name": "ocean_sigma_z_coordinate", "units": "m",
        "formula_terms": "sigma: layer_sigma eta: eta depth: bed depth_c: change zlev: layer_z",
    })
    write(ds, tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        assert plots.data.about["surface_level"] == NZ - 1
        for step in range(NT):
            found, _ = plots.depths("profile", step=step, level=NZ - 1)
            eta = ETA[step]
            np.testing.assert_allclose(found, [eta + 19, eta + 16, eta + 12, 0.75 * (10 + eta), 0.25 * (10 + eta)], rtol=1e-6)


def test_delft3d_4s_chosen_layers(tmp_path):
    """Its variables are on the layers chosen for output, whose numbers are along their dimension: here not the third."""
    ds = sigma(name="SIG", up=False).rename(layer="KMAXOUT_RESTR").drop_vars("SIG")
    every = np.array([-0.05, -0.2, -0.3, -0.4, -0.65, -0.9])
    ds["SIG_LYR"] = ("SIG_LYR", every, {"standard_name": "ocean_sigma_coordinate", "formula_terms": "sigma: SIG_LYR eta: eta depth: bed"})
    ds["KMAXOUT_RESTR"] = ("KMAXOUT_RESTR", np.array([1, 2, 4, 5, 6]), {"long_name": "User selected output layer centres", "units": "1"})
    write(ds, tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        assert plots.data.about["vertical"] == "KMAXOUT_RESTR"
        found, _ = plots.depths("profile", step=1)
        np.testing.assert_allclose(found, -SHARES * (BED + ETA[1]), rtol=1e-6)


@pytest.mark.parametrize("standard,a,b", [
    ("ocean_s_coordinate", 3.0, 0.4), ("ocean_s_coordinate_g1", None, None), ("ocean_s_coordinate_g2", None, None),
])
def test_the_other_formulas(tmp_path, standard, a, b):
    """z by the equations of the CF conventions' Appendix D: the depth below the surface is eta - z."""
    ds = sigma(name="s_layer", standard=standard)
    s, hc = SHARES[::-1], 5.0
    ds["hc"] = ((), hc, {"units": "m"})
    terms = "s: s_layer eta: eta depth: bed depth_c: hc"
    if a is not None:
        ds["a"], ds["b"] = ((), a), ((), b)
        stretched = (1 - b) * np.sinh(a * s) / np.sinh(a) + b * (np.tanh(a * (s + 0.5)) / (2 * np.tanh(0.5 * a)) - 0.5)
        ds["s_layer"].attrs["formula_terms"] = f"{terms} a: a b: b"
    else:
        stretched = -((-s) ** 1.5)
        ds["stretched"] = ("layer", stretched)
        ds["s_layer"].attrs["formula_terms"] = f"{terms} C: stretched"
    write(ds, tmp_path / "a.nc")
    eta = ETA[1]
    if standard.endswith("_g2"):
        z = eta + (eta + BED) * (hc * s + BED * stretched) / (hc + BED)
    elif standard.endswith("_g1"):
        rest = hc * s + (BED - hc) * stretched
        z = rest + eta * (1 + rest / BED)
    else:
        z = eta * (1 + s) + hc * s + (BED - hc) * stretched
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        found, _ = plots.depths("profile", step=1, level=NZ - 1)
        np.testing.assert_allclose(found, eta - z, rtol=1e-6)


@pytest.mark.parametrize("names", [("1", "2"), ("20000101", "20000103")])
def test_schism_has_its_depths_in_files_of_their_own(tmp_path, names):
    """temperature_1.nc, temperature_2.nc... beside zCoordinates_1.nc, zCoordinates_2.nc..., on the same nodes. (Files that are
    numbered are each a file type of their own, and those with dates are one.)"""
    ds = dataset({"zCoordinates": (on("nSCHISM_vgrid_layers"), -spread(DEPTHS, True))}, "nSCHISM_vgrid_layers", True)
    for number, name in enumerate(names):
        part = ds.isel(time=slice(2 * number, 2 * number + 2))
        part.drop_vars("zCoordinates").to_netcdf(tmp_path / f"temperature_{name}.nc")
        part.drop_vars("temp").to_netcdf(tmp_path / f"zCoordinates_{name}.nc")
    dated = len(names[0]) > 1
    for number in range(1 if dated else 2):
        expected = DEPTHS if dated else DEPTHS[2 * number:2 * number + 2]
        with Plots(tmp_path, cell=AT, stream=number) as plots:
            assert viewer_levels.words(plots.catalogue, number, plots.data.about) == f"zCoordinates, in zCoordinates_{names[number]}.nc"
            for step, depths in enumerate(expected):
                found, values = plots.depths("profile", step=step, level=NZ - 1)
                np.testing.assert_allclose(found[::-1], depths, rtol=1e-6)
                np.testing.assert_allclose(values[0][::-1], VALUES)
            found, _ = plots.depths("meanprofile", level=NZ - 1)
            np.testing.assert_allclose(found[::-1], expected.mean(axis=0), rtol=1e-6)


def test_levels_that_nothing_says_the_depths_of(tmp_path):
    levels_file(str(tmp_path / "a.nc"), stacking="surface_last")
    with Plots(tmp_path / "a.nc", cell=CELL) as plots:
        assert plots.data.notes() == [viewer_levels.NOT_FOUND]
        assert plots.state("profile").about is None
        assert viewer_levels.words(plots.catalogue, 0, plots.data.about) == "not in the files: the levels are numbered"


def test_a_place_with_no_depths(tmp_path):
    ds = getm()
    ds["hn"][:, :, CELL["y"], CELL["x"]] = np.nan
    write(ds, tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        assert plots.state("profile", level=NZ - 1).about is None
        assert plots.data.notes() == ["The levels are numbered, as hn, which says how deep they are, is missing there."]


def test_a_nemo_4_mesh_mask_says_how_thick_the_cells_are(tmp_path):
    """Its levels are along nav_lev: a profile of output beside it goes down all of them, at their depths."""
    days = np.arange(2) + 0.5
    nemo_cells(tmp_path / "a_grid_T.nc", {"temp": "tzyx"}, days, None)
    nemo_cells(tmp_path / "mesh.nc", {}, days[:1], "moves", name="e3t_0")
    with xr.open_dataset(tmp_path / "mesh.nc", decode_times=False) as ds:
        thick = ds["e3t_0"].isel(time_counter=slice(0, 1)).load()
        rest = {name: ds[name].load() for name in ("nav_lon", "nav_lat")}
    mesh = xr.Dataset({"e3t_0": (("time_counter", "nav_lev", "y", "x"), thick.values)}, coords={
        **rest, "nav_lev": ("nav_lev", np.arange(thick.shape[1], dtype="float64") * 3 + 1),
    })
    (tmp_path / "mesh.nc").unlink()
    mesh.to_netcdf(tmp_path / "mesh_mask.nc")
    column = thick.values[0, :, CELL["y"], CELL["x"]]
    column = column[np.isfinite(column) & (column > 0)]
    with Plots(tmp_path, cell=CELL) as plots:
        found, _ = plots.depths("profile")
        assert len(found) > 3
        np.testing.assert_allclose(found, middles(column)[:len(found)], rtol=1e-5)


# ---- the levels of a map ----

def coordinate(tmp_path, dim, values, attrs, up=False):
    write(dataset({}, dim, up, (values, attrs)), tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        return plots.data.about


def test_depths_from_the_bed_up_open_at_the_surface(tmp_path):
    """MOHID's: the deepest is the first."""
    about = coordinate(tmp_path, "depth", np.array([300.0, 100.0, 40.0, 10.0, -1.4]), {"units": "m", "positive": "down"}, True)
    assert (about["surface_level"], about["level_labels"], about["level_units"]) == (NZ - 1, None, "m")


@pytest.mark.parametrize("dim,values,attrs", [
    ("depth", INDEX, {"units": "m"}), ("lev", INDEX, {"units": "m"}), ("lev", INDEX * 2.0, {}), ("depth", INDEX, {}),
])
def test_whole_numbers_that_are_depths_stay_so(tmp_path, dim, values, attrs):
    about = coordinate(tmp_path, dim, values, attrs)
    assert about["level_positive"] == "down" and about["level_labels"] is None and about["surface_level"] == 0


def test_a_density_is_no_depth(tmp_path):
    """BLOM's layers are of water of a density."""
    about = coordinate(tmp_path, "sigma", 28 + INDEX / 10, {"units": "kg m-3", "standard_name": "sea_water_sigma_theta"})
    assert about["vertical"] == "sigma" and about["level_positive"] is None and about["level_units"] == ""


def test_the_depths_along_another_variable(tmp_path):
    """Delft3D-FM's layers at one depth each: mesh2d_layer_z, of the same dimension and no units: heights, that a location has as depths."""
    ds = dataset({}, "nmesh2d_layer", True)
    ds["mesh2d_layer_z"] = ("nmesh2d_layer", np.array([-40.0, -20.0, -10.0, -5.0, -1.0]), {"standard_name": "altitude"})
    write(ds, tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        about = plots.data.about
        assert (about["level_positive"], about["level_units"], about["surface_level"]) == ("down", "m", NZ - 1)
        assert plots.depths("profile", level=NZ - 1)[0].tolist() == [40.0, 20.0, 10.0, 5.0, 1.0]


@pytest.mark.parametrize("dim", ["nav_lev", "k", "k_l", "nk_t", "laydim", "KMAXOUT", "mesh2d_nInterfaces"])
def test_the_names_of_levels(tmp_path, dim):
    write(dataset({}, dim), tmp_path / "a.nc")
    with Plots(tmp_path / "a.nc", cell=AT) as plots:
        assert plots.data.about["vertical"] == dim


class TestUnits:
    """A plot of a location has its depths in m, whatever unit of length the file has them in."""

    DOWN = np.array([5.0, 20.0, 60.0, 150.0, 400.0])

    @pytest.mark.parametrize("units, values, positive, up", [
        ("centimeters", DOWN * 100, "down", False), ("cm", DOWN * 100, "down", False), ("meters", DOWN, "down", False),
        ("km", DOWN / 1000, "down", False), ("m", -DOWN[::-1], "up", True), ("m", np.array([-400.0, -150.0, -60.0, -20.0, 5.0]), "up", True),
    ])
    def test_depths_are_in_metres(self, tmp_path, units, values, positive, up):
        dataset({}, "z_t", up, (values, {"units": units, "positive": positive, "axis": "Z"})).to_netcdf(tmp_path / "out.nc")
        plots = Plots(tmp_path, "temp", AT)
        about = plots.data.about
        assert (about["level_units"], about["level_positive"]) == ("m", "down")
        assert np.allclose(np.sort(about["level_values"]), np.sort(self.DOWN if values.max() != 5 or units != "m" else -values))

    @pytest.mark.parametrize("attrs", [{"units": "dbar", "positive": "down", "axis": "Z"}, {"positive": "down", "axis": "Z"}])
    def test_what_is_not_said_to_be_a_length_is_left_as_it_is(self, tmp_path, attrs):
        dataset({}, "lev", False, (np.arange(1.0, NZ + 1), attrs)).to_netcdf(tmp_path / "out.nc")
        about = Plots(tmp_path, "temp", AT).data.about
        assert about["level_units"] == attrs.get("units", "")
        assert np.allclose(about["level_values"], np.arange(1.0, NZ + 1))


class TestDelft3D:
    """Delft3D 4's z layers and velocities, and Delft3D-FM's layers on its cells and edges, laid out as real output is."""

    ZK = np.array([-30.0, -18.0, -9.0, -4.0, -1.5, -0.4, 0.6])

    def _four(self, z=True, chosen=None):
        """Delft3D 4's: (M, N) cells, with U1 on (MC, N) and V1 on (M, NC)."""
        numbers = np.arange(len(self.ZK) if z else 5) if chosen is None else np.array(chosen)
        nk, m, n = len(numbers), 5, 6
        field = np.broadcast_to(np.arange(nk, dtype="float64")[None, :, None, None] + 5, (2, nk, m, n)).copy()
        if z:
            # above the water, and below the bed in the first row: -999, that nothing says is missing
            field[:, -1] = -999.0
            field[:, 0, 0] = -999.0
        x, y = np.meshgrid(np.arange(n) / 10, 50 + np.arange(m) / 10)
        ds = xr.Dataset({
            "XZ": (("M", "N"), x, {"units": "degrees_east", "standard_name": "longitude"}),
            "YZ": (("M", "N"), y, {"units": "degrees_north", "standard_name": "latitude"}),
            "XU": (("MC", "N"), x, {"units": "degrees_east", "standard_name": "longitude"}),
            "YU": (("MC", "N"), y, {"units": "degrees_north", "standard_name": "latitude"}),
            "RHO": (("time", "KMAXOUT_RESTR", "M", "N"), field, {"units": "kg/m3", "coordinates": "XZ YZ"}),
            "U1": (("time", "KMAXOUT_RESTR", "MC", "N"), field, {"units": "m/s", "coordinates": "XU YU"}),
            "S1": (("time", "M", "N"), np.stack([np.full((m, n), 0.5), np.full((m, n), 1.5)]), {"units": "m"}),
            "DPS0": (("M", "N"), np.full((m, n), 30.0), {"units": "m"}), "DPU0": (("MC", "N"), np.full((m, n), 20.0), {"units": "m"}),
            "KMAXOUT_RESTR": ("KMAXOUT_RESTR", numbers, {"long_name": "User selected output layer centres", "units": "1"}),
        }, coords={"time": ("time", [0.5, 1.5], {"units": "days since 2000-01-01"})})
        if z:
            ds["ZK_LYR"] = ("K_LYR", self.ZK, {"units": "m", "positive": "up", "long_name": "Vertical coordinates of layer centres"})
        else:
            ds["SIG_LYR"] = ("SIG_LYR", SHARES, {
                "standard_name": "ocean_sigma_coordinate", "formula_terms": "sigma: SIG_LYR eta: S1 depth: DPS0",
            })
        for name in ds.variables:
            ds[name].encoding["_FillValue"] = None
        return ds

    @pytest.mark.parametrize("name, dims", [("RHO", ("M", "N")), ("U1", ("MC", "N"))])
    @pytest.mark.parametrize("chosen", [None, [1, 3, 5, 6]])
    def test_z_layers(self, tmp_path, name, dims, chosen):
        write(self._four(chosen=chosen), tmp_path / "a.nc")
        with Plots(tmp_path / "a.nc", name, dict(zip(dims, (2, 3)))) as plots:
            about = plots.data.about
            assert (about["level_units"], about["level_positive"]) == ("m", "down")
            assert np.allclose(about["level_values"], -self.ZK[chosen] if chosen else -self.ZK)

    def test_what_is_not_water_in_z_layers_is_found(self, tmp_path):
        write(self._four(), tmp_path / "a.nc")
        assert viewer_missing.guess(str(tmp_path / "a.nc"), 0)["value"] == "-999"

    def test_a_file_without_it_has_none(self, tmp_path):
        write(self._four(z=False), tmp_path / "a.nc")
        assert viewer_missing.guess(str(tmp_path / "a.nc"), 0)["value"] is None

    @pytest.mark.parametrize("name, dims, bed", [("RHO", ("M", "N"), 30.0), ("U1", ("MC", "N"), 20.0)])
    def test_sigma_layers_are_of_the_bed_where_the_variable_is(self, tmp_path, name, dims, bed):
        write(self._four(z=False), tmp_path / "a.nc")
        with Plots(tmp_path / "a.nc", name, dict(zip(dims, (2, 3)))) as plots:
            for step, eta in enumerate((0.5, 1.5)):
                assert np.allclose(np.sort(plots.depths("profile", step=step)[0]), np.sort(-SHARES * (bed + eta)))

    BEDS = np.array([10.0, 14.0, 30.0])
    TIDE = np.array([-2.0, 3.0])

    def _fm(self, old=False):
        """Delft3D-FM's: three squares in a row, and a velocity on their edges. old: with the names it had, and shares of the
        water from the bed up."""
        layer, face, edge = ("laydim", "nFlowElem", "nFlowLink") if old else ("mesh2d_nLayers", "mesh2d_nFaces", "mesh2d_nEdges")
        sides = np.array([[1, 2], [2, 3], [1, 0]])
        level = np.broadcast_to(np.arange(5.0), (2, 3, 5)).copy()
        near = {"units": "degrees_east", "standard_name": "longitude"}, {"units": "degrees_north", "standard_name": "latitude"}
        ds = xr.Dataset({
            "fx": (face, [0.5, 1.5, 2.5], near[0]), "fy": (face, [50.5] * 3, near[1]),
            "ex": (edge, [1.0, 2.0, 0.0], near[0]), "ey": (edge, [50.5] * 3, near[1]),
            "tem1": (("time", face, layer), level, {"units": "degC", "coordinates": "fx fy"}),
            "u1": (("time", edge, layer), level, {"units": "m s-1", "coordinates": "ex ey"}),
            "s1": (("time", face), np.repeat(self.TIDE[:, None], 3, axis=1), {"units": "m", "standard_name": "sea_surface_height"}),
        }, coords={"time": ("time", [0.5, 1.5], {"units": "days since 2000-01-01"})})
        if old:
            ds["LayCoord_cc"] = (layer, 1 + SHARES[::-1], {
                "standard_name": "ocean_sigma_coordinate", "positive": "up", "formula_terms": "sigma: LayCoord_cc eta: s1 bedlevel: FlowElem_bl",
            })
            ds["FlowElem_bl"] = (face, -self.BEDS, {"units": "m", "long_name": "Initial bed level at flow element circumcenter"})
            # (what is past the last cell is outside the mesh)
            ds["FlowLink"] = ((edge, "two"), np.where(sides == 0, 4, sides), {"long_name": "link/interface between two flow elements"})
        else:
            ds["mesh2d_layer_sigma"] = (layer, SHARES[::-1], {
                "standard_name": "ocean_sigma_coordinate", "formula_terms": "sigma: mesh2d_layer_sigma eta: s1 depth: waterdepth",
            })
            ds["waterdepth"] = (("time", face), self.BEDS + self.TIDE[:, None], {
                "units": "m", "standard_name": "sea_floor_depth_below_sea_surface", "long_name": "Water depth at pressure points",
            })
            ds["mesh2d"] = ((), 0, {
                "cf_role": "mesh_topology", "topology_dimension": 2, "face_dimension": face, "edge_dimension": edge,
                "node_coordinates": "nx ny", "face_node_connectivity": "corners", "edge_face_connectivity": "sides",
            })
            ds["nx"] = ("node", np.tile(np.arange(4.0), 2), near[0])
            ds["ny"] = ("node", np.repeat([50.0, 51.0], 4), near[1])
            ds["corners"] = ((face, "four"), np.array([[1, 2, 6, 5], [2, 3, 7, 6], [3, 4, 8, 7]]), {
                "cf_role": "face_node_connectivity", "start_index": 1,
            })
            ds["sides"] = ((edge, "two"), sides, {"cf_role": "edge_face_connectivity", "start_index": 1})
        return ds, face, edge

    @pytest.mark.parametrize("old", [False, True])
    def test_the_tide_is_counted_once(self, tmp_path, old):
        ds, face, _ = self._fm(old)
        write(ds, tmp_path / "a.nc")
        with Plots(tmp_path / "a.nc", "tem1", {face: 1}) as plots:
            assert plots.data.about["surface_level"] == 4
            for step, tide in enumerate(self.TIDE):
                assert np.allclose(np.sort(plots.depths("profile", step=step)[0]), -SHARES * (self.BEDS[1] + tide))

    @pytest.mark.parametrize("old", [False, True])
    @pytest.mark.parametrize("at, bed", [(0, 12.0), (1, 22.0), (2, 10.0)])
    def test_a_velocity_is_at_the_mean_of_its_cells(self, tmp_path, old, at, bed):
        ds, _, edge = self._fm(old)
        write(ds, tmp_path / "a.nc")
        with Plots(tmp_path / "a.nc", "u1", {edge: at}) as plots:
            for step, tide in enumerate(self.TIDE):
                assert np.allclose(np.sort(plots.depths("profile", step=step)[0]), -SHARES * (bed + tide))
