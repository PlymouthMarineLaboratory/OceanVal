"""NEMO output told from other models', and the thickness of its cells found by its name and its description
(oceanval.nemo). The names are those NEMO's source and its tools write, by version."""

import netCDF4
import numpy as np
import pytest
import xarray as xr

from oceanval import matchall, nemo

LEVELS, ROWS, COLUMNS = 4, 5, 6


def write(path, variables, dims=("time_counter", "deptht", "y", "x"), attrs=None, size=2):
    """A file with variables {name: (attributes, dimensions, or None for dims)} on NEMO's dimensions, written with netCDF4."""
    sizes = {"nav_lev": LEVELS, "z": LEVELS, "lev": LEVELS, "y": ROWS, "x": COLUMNS, "bnds": 2}
    with netCDF4.Dataset(path, "w") as ds:
        ds.setncatts(attrs or {})
        for name, (described, on) in variables.items():
            on = dims if on is None else on
            for dim in on:
                if dim not in ds.dimensions:
                    ds.createDimension(dim, size if dim in ("t", "time", "time_counter") else sizes.get(dim, LEVELS))
            made = ds.createVariable(name, "f4", on)
            made[:] = np.ones([len(ds.dimensions[dim]) for dim in on])
            made.setncatts(described)
    return str(path)


def named(path, point="t"):
    """What nemo.thickness finds in a file, the same by netCDF4 and by xarray."""
    with netCDF4.Dataset(path) as one, xr.open_dataset(path, decode_times=False) as other:
        first, second = nemo.thickness(one, point), nemo.thickness(other, point)
        assert (first and first[:4]) == (second and second[:4])
        assert nemo.signs(one, path) == nemo.signs(other, path)
    return first


METRES = {"units": "m"}
T_CELL = {"units": "m", "long_name": "T-cell thickness", "standard_name": "cell_thickness"}


class TestTheThicknessIsFound:
    @pytest.mark.parametrize("name, described", [
        ("e3t", T_CELL),
        # by its name alone, or almost
        ("e3t", {}), ("E3T", METRES), ("fse3t", METRES), ("e3t_n", METRES), ("fse3t_n", {}),
        ("e3t", {"long_name": "vertical scale factor", "units": "m"}),
        # NEMO without XIOS
        ("vovvle3t", {"long_name": "Level thickness", "units": "m"}), ("vovvle3t", {}),
        # CMIP's, and spellings close to it
        ("thkcello", {"long_name": "Ocean Model Cell Thickness", "standard_name": "cell_thickness", "units": "m"}),
        ("thkcello", {}), ("thickcello", METRES), ("THICKCELLO", {}), ("cell_thickness", METRES), ("cellthk", METRES),
        ("thickness_cello", METRES),
        # SalishSeaCast's
        ("e3t", {"long_name": "Time-Varying z-Layer Thickness", "standard_name": "cell_thickness", "units": "m"}),
        # by its description alone
        ("depth", T_CELL), ("dz", {"long_name": "T-cell thickness", "units": "metres"}),
        ("var12", {"standard_name": "cell_thickness", "units": "m"}),
    ])
    def test_that_of_each_time(self, tmp_path, name, described):
        found = named(write(tmp_path / "a.nc", {"votemper": ({"units": "degC"}, None), name: (described, None)}))
        assert found.name == name and found.moves
        assert found.sizes == (LEVELS, ROWS, COLUMNS) and found.dims == ("deptht", "y", "x")

    @pytest.mark.parametrize("name, described", [
        ("e3t_0", {"long_name": "Initial T-cell thickness", "standard_name": "ref_cell_thickness", "units": "m"}),
        ("e3t_0", {}), ("e3t_0", {"standard_name": "e3t_0", "long_name": "Grid Spacing on T-grid in w Direction"}),
        ("e3t", {"long_name": "Reference T-cell thickness", "units": "m"}),
    ])
    def test_that_of_the_water_at_rest(self, tmp_path, name, described):
        assert not named(write(tmp_path / "a.nc", {name: (described, None)})).moves
        # with no time at all
        assert not named(write(tmp_path / "b.nc", {name: (described, ("nav_lev", "y", "x"))})).moves

    def test_a_mesh_files_is_at_rest_though_it_has_a_time(self, tmp_path):
        """NEMO 3.4 calls it e3t in its mesh_mask."""
        mesh = {"tmask": ({}, None), "glamt": ({}, ("t", "y", "x")), "e3t": ({}, None), "e3u": ({}, None)}
        found = named(write(tmp_path / "mesh_mask.nc", mesh, dims=("t", "z", "y", "x"), size=1))
        assert found.name == "e3t" and not found.moves

    def test_that_of_each_time_is_taken_first_and_that_of_now(self, tmp_path):
        both = {"e3t_0": (T_CELL, None), "e3t_b": (METRES, None), "e3t_n": (METRES, None), "e3t_a": (METRES, None)}
        assert named(write(tmp_path / "restart.nc", both)).name == "e3t_n"
        both = {"e3t_0": (METRES, None), "e3t_b": (METRES, None)}
        assert named(write(tmp_path / "older.nc", both)).name == "e3t_b"

    def test_each_point_has_its_own(self, tmp_path):
        path = write(tmp_path / "a.nc", {
            "e3t": (T_CELL, None), "e3u": ({"long_name": "U-cell thickness", "units": "m"}, None),
            "e3v": (METRES, None), "e3w": (METRES, None),
        })
        assert [named(path, point).name for point in "tuv"] == ["e3t", "e3u", "e3v"]
        only = write(tmp_path / "b.nc", {"e3t": (T_CELL, None)})
        assert named(only, "u") is None
        # a name that says nothing of the point is not taken for another's than it is described as
        other = write(tmp_path / "c.nc", {"thkcello": ({"long_name": "V-cell thickness", "units": "m"}, None)})
        assert named(other, "t") is None and named(other, "v").name == "thkcello"

    def test_old_partial_steps(self, tmp_path):
        mesh = {
            "e3t_0": ({}, ("t", "z")), "e3t_ps": ({}, ("t", "y", "x")), "mbathy": ({}, ("t", "y", "x")),
            "tmask": ({}, ("t", "z", "y", "x")),
        }
        path = write(tmp_path / "mesh_zgr.nc", mesh, size=1)
        assert named(path) is None
        with netCDF4.Dataset(path) as ds:
            assert nemo.partial_steps(ds) == ("e3t_0", "e3t_ps", "mbathy", (LEVELS, ROWS, COLUMNS))
            assert nemo.signs(ds, path)


class TestWhatIsNotTheThickness:
    @pytest.mark.parametrize("name, described", [
        # weighted by it
        ("toce_e3t", {"long_name": "temperature (thickness weighted)", "units": "degC"}), ("toce_e3t", {}),
        ("soce_e3t", {"long_name": "salinity * e3t", "units": "1e-3"}),
        ("O3_c_e3t", {"long_name": "carbonate thickness weighted", "units": ""}), ("ttrd_xad_e3t", {}),
        ("heat", {"long_name": "temperature * e3t", "units": "m"}),
        # how much it changed
        ("e3tdef", {"long_name": "T-cell thickness deformation", "units": "%"}), ("e3tdef", {}),
        ("vovvldef", {"long_name": "Squared level deformation", "units": "%^2"}), ("tilde_e3t_n", METRES),
        # another point's, or in other units
        ("e3u", {"long_name": "U-cell thickness", "units": "m"}), ("e3w_0", METRES), ("e3t", {"units": "degC"}),
        # other thicknesses, and other things
        ("sithick", {"long_name": "Sea ice thickness", "standard_name": "sea_ice_thickness", "units": "m"}),
        ("somxl010", {"long_name": "Mixed Layer Depth", "units": "m"}),
        ("layer", {"long_name": "mixed layer thickness", "units": "m"}), ("thickness", {"units": "m"}),
        ("gdept_0", METRES), ("votemper", {"units": "degC"}), ("depth", {"units": "m", "long_name": "depth"}),
    ])
    def test_it_is_refused(self, tmp_path, name, described):
        assert named(write(tmp_path / "a.nc", {name: (described, None)})) is None

    @pytest.mark.parametrize("name", ["e3t", "e3t_surf", "e3ts", "e3tb"])
    def test_one_levels(self, tmp_path, name):
        described = {"long_name": "bottom T-cell thickness", "standard_name": "bottom_cell_thickness", "units": "m"}
        assert named(write(tmp_path / "a.nc", {name: ({} if name == "e3t" else described, ("time_counter", "y", "x"))})) is None

    def test_one_that_is_the_same_everywhere(self, tmp_path):
        assert named(write(tmp_path / "a.nc", {"e3t_1d": (METRES, ("t", "z")), "e3t": (METRES, ("z",))})) is None


class TestIsItNemo:
    @pytest.mark.parametrize("variables, dims, name, attrs", [
        ({"temp": ({}, None), "e3t": ({}, None)}, ("t", "z", "y", "x"), "a.nc", {}),
        ({"temp": ({}, None)}, ("time_counter", "deptht", "y", "x"), "a.nc", {}),
        ({"votemper": ({}, None)}, ("time", "lev", "y", "x"), "a.nc", {}),
        ({"depth": ({"long_name": "Vertical T levels"}, ("z",)), "temp": ({}, None)}, ("t", "z", "y", "x"), "a.nc", {}),
        ({"tn": ({}, None), "nav_lat": ({}, ("y", "x")), "nav_lev": ({}, ("nav_lev",))}, ("t", "nav_lev", "y", "x"), "r.nc", {}),
        ({"thetao": ({}, None)}, ("time", "lev", "y", "x"), "a.nc", {"source": "CNRM-ESM2-1 (2017): ocean: Nemo 3.6 (eORCA1)"}),
        ({"mld": ({}, ("time_counter", "y", "x"))}, None, "a.nc", {"name": "ROMEO.01_1d_20090101_20090131_grid_T2D"}),
        ({"chl": ({}, ("time_counter", "y", "x")), "nav_lat": ({}, ("y", "x")), "nav_lon": ({}, ("y", "x"))}, None,
         "amm7_1d_20000101_20000131_ptrc_T.nc", {}),
    ])
    def test_it_is(self, tmp_path, variables, dims, name, attrs):
        path = write(tmp_path / name, variables, dims, attrs)
        named(path)
        assert nemo.is_nemo(path)

    @pytest.mark.parametrize("variables, dims, name, attrs", [
        # another CMIP model's thickness
        ({"thkcello": (T_CELL, None), "thetao": ({}, None)}, ("time", "lev", "y", "x"), "a.nc", {"source": "MOM6"}),
        ({"temp": ({}, None), "hnt": (METRES, None)}, ("time", "level", "y", "x"), "a.nc", {"title": "GETM"}),
        ({"temp": ({}, None)}, ("ocean_time", "s_rho", "eta_rho", "xi_rho"), "roms_grid_T.nc", {}),
        # nothing but a file's name, which can be anything's
        ({"temp": ({}, None)}, ("time", "z", "y", "x"), "north_sea_grid_T.nc", {}),
        # FVCOM's mesh
        ({"nv": ({}, ("node", "nele")), "e3t": ({}, None)}, ("time", "z", "y", "x"), "a.nc", {}),
    ])
    def test_it_is_not(self, tmp_path, variables, dims, name, attrs):
        path = write(tmp_path / name, variables, dims, attrs)
        named(path)
        assert not nemo.is_nemo(path)

    def test_a_file_that_cannot_be_read(self, tmp_path):
        (tmp_path / "a.nc").write_text("no")
        assert not nemo.is_nemo(tmp_path / "a.nc") and not nemo.is_nemo(tmp_path / "none.nc")

    def test_which_point_a_variable_is_on(self, tmp_path):
        path = write(tmp_path / "a_grid_U.nc", {"uo": ({}, None), "other": ({}, None)}, ("time_counter", "depthu", "y", "x"))
        with netCDF4.Dataset(path) as ds:
            assert nemo.point_of(ds, "other", "depthu") == "u"
            assert nemo.point_of(ds, "other", None, path) == "u"
            assert [nemo.point_of(ds, name) for name in ("vomecrty", "wo", "other")] == ["v", "w", "t"]


def test_the_files_beside_the_output(tmp_path):
    for name in ("mesh_mask.nc", "domain_cfg.nc", "e3t.nc", "thkcello_fx_X_r1.nc", "a_1d_20000101_ptrc_T.nc", "notes.txt"):
        (tmp_path / name).write_text("")
    found = nemo.files_beside([str(tmp_path)], leave=[str(tmp_path / "mesh_mask.nc")])
    assert [path.rsplit("/", 1)[1] for path in found] == ["domain_cfg.nc", "e3t.nc", "thkcello_fx_X_r1.nc"]
    assert nemo.files_beside([str(tmp_path / "none")]) == []


def test_what_the_user_is_told():
    named, beside, none = nemo.Found("e3t", "e3t"), nemo.Found("/data/mesh_mask.nc", "e3t_0"), nemo.Found("")
    assert named.sentence() == "OceanVal thinks this is NEMO output, and works out its depths from the cell thickness in e3t."
    assert beside.sentence() == "OceanVal thinks this is NEMO output, and works out its depths from the cell thickness in mesh_mask.nc (e3t_0)."
    assert none.sentence() == "OceanVal thinks this is NEMO output, but found no cell thickness (e3t) in it."
    assert named.using() == "OceanVal thinks this is NEMO output: using e3t as the cell thickness"
    # of simulations compared
    assert nemo.sentence_of({"A": None}) == "" == nemo.sentence_of({})
    assert nemo.sentence_of({"": named}) == named.sentence()
    assert nemo.sentence_of({"A": named, "B": named}) == (
        "OceanVal thinks A and B are NEMO output, and work out their depths from the cell thickness in e3t."
    )
    assert nemo.sentence_of({"A": named, "B": None}) == "OceanVal thinks A is NEMO output, and works out its depths from the cell thickness in e3t."
    assert nemo.sentence_of({"A": none, "B": none, "C": none}) == (
        "OceanVal thinks A, B and C are NEMO output, but found no cell thickness (e3t) in them."
    )
    assert nemo.sentence_of({"A": named, "B": none}) == (
        "OceanVal thinks A and B are NEMO output, with their cell thickness in different places (A: e3t; B: none found)."
    )


class TestTheThicknessOfASimulation:
    """nemo.look: a variable's name where the files that need it have it, else a file with it."""

    def files(self, folder, thickness_in="grid_T"):
        """One file of each of grid_T, ptrc_T and icemod: the first two on levels."""
        made = {}
        for kind, variables in (("grid_T", {"votemper": ({}, None)}), ("ptrc_T", {"N3_n": ({}, None)}),
                                ("icemod", {"siconc": ({}, ("time_counter", "y", "x"))})):
            if kind in thickness_in:
                variables["e3t"] = (T_CELL, None)
            made[kind] = write(folder / f"run_1m_20000101_20000131_{kind}.nc", variables)
        return made

    def test_by_name_if_the_files_that_need_it_have_it(self, tmp_path):
        files = self.files(tmp_path)
        assert nemo.look(files.values(), needed=[files["grid_T"]]) == ("e3t", "e3t")
        # with or without the ice, which has no levels
        (tmp_path / "both").mkdir()
        assert nemo.look(self.files(tmp_path / "both", ("grid_T", "ptrc_T")).values()) == ("e3t", "e3t")

    def test_by_a_file_if_they_do_not(self, tmp_path):
        files = self.files(tmp_path)
        assert nemo.look(files.values(), needed=[files["ptrc_T"]]) == (files["grid_T"], "e3t")
        assert nemo.look(files.values()) == (files["grid_T"], "e3t")
        # matchup looks for a name in all of them
        assert nemo.look(files.values(), anywhere=True) == ("e3t", "e3t")

    def test_in_a_file_beside_the_output(self, tmp_path):
        files = self.files(tmp_path, ())
        assert nemo.look(files.values(), [str(tmp_path)]) == ("", "")
        write(tmp_path / "domain_cfg.nc", {"e3t_0": (METRES, None), "glamt": ({}, ("t", "y", "x"))}, ("t", "z", "y", "x"), size=1)
        assert nemo.look(files.values(), [str(tmp_path)]) == (str(tmp_path / "domain_cfg.nc"), "e3t_0")
        # that of each time rather than that of the water at rest
        write(tmp_path / "grid_T.nc", {"e3t": (T_CELL, None)})
        assert nemo.look([*files.values(), str(tmp_path / "grid_T.nc")], [str(tmp_path)]).name == "e3t"

    def test_not_one_of_another_grid(self, tmp_path):
        files = self.files(tmp_path, ())
        with netCDF4.Dataset(tmp_path / "mesh_mask.nc", "w") as ds:
            for dim, size in (("z", 3), ("y", ROWS), ("x", COLUMNS)):
                ds.createDimension(dim, size)
            ds.createVariable("e3t_0", "f4", ("z", "y", "x"))[:] = 1
        assert nemo.look(files.values(), [str(tmp_path)]) == ("", "")

    def test_nothing_for_another_model(self, tmp_path):
        path = write(tmp_path / "a.nc", {"thkcello": (T_CELL, None)}, ("time", "lev", "y", "x"), {"source": "MOM6"})
        assert nemo.look([path], [str(tmp_path)]) is None
        assert nemo.look([str(tmp_path / "none.nc")]) is None and nemo.look([]) is None
        assert nemo.thickness_of(path) is None and nemo.bottom_first(path, "thkcello") is None


@pytest.mark.parametrize("levels, turned", [
    # NEMO's own: no direction said, and depths going down
    ([1.0, 10.0, 100.0, 1000.0], False), ([-1.0, -10.0, -100.0, -1000.0], False), (None, False),
    # something has turned them over
    ([1000.0, 100.0, 10.0, 1.0], True), ([-1000.0, -100.0, -10.0, -1.0], True),
])
def test_which_way_up_nemo_output_is(tmp_path, levels, turned):
    path = write(tmp_path / "a.nc", {"e3t": (T_CELL, None), **({"deptht": ({}, ("deptht",))} if levels else {})})
    if levels:
        with netCDF4.Dataset(path, "a") as ds:
            ds["deptht"][:] = levels
    assert nemo.bottom_first(path, "e3t") is turned
    assert matchall.is_z_up(path, "e3t") is turned
    assert nemo.bottom_first(path, "none") is None
