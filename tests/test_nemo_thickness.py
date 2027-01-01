"""The cell thickness of NEMO output found by matchup(), analyze() and compare_simulations() if it is left out, and filled in
by the oceanval window (oceanval.nemo). The numbers are checked with numpy, from the thickness the files were made with."""

import os
import shutil
import sys

import netCDF4
import numpy as np
import pytest
import xarray as xr

import oceanval
from oceanval import analysis, matchall, nemo, recipes_gui
from oceanval.app import App
from oceanval.quiet_nc import nc
from test_app import get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from viewer_simulations import nemo_cells, nemo_column

MONTHS = [15 + 30.4 * month for month in range(12)]


@pytest.fixture(autouse=True)
def one_core():
    cores = nc.session.session_info["cores"]
    nc.options(cores=1)
    yield
    nc.options(cores=cores)


def write_run(root, where, steps="z"):
    """A year of monthly means: grid_T with votemper, and ptrc_T with N3_n. where: what holds the thickness of the cells:
    "both", "grid_T", "mesh" (a mesh_mask.nc beside the output, with e3t_0) or None."""
    for month, day in enumerate(MONTHS, start=1):
        folder = root / f"{month:02d}"
        os.makedirs(folder)
        for kind, name in (("grid_T", "votemper"), ("ptrc_T", "N3_n")):
            held = where == "both" or where == kind
            nemo_cells(str(folder / f"run_1m_2000{month:02d}01_{kind}.nc"), {name: "tzyx"}, [day],
                       thickness="moves" if held else None, steps=steps)
    if where == "mesh":
        write_mesh(root / "mesh_mask.nc")
    return str(root)


def write_mesh(path):
    """A mesh_mask.nc as NEMO writes it: a time with no variable, e3t_0 below the sea bed too, and a tmask."""
    _, rest, _ = nemo_column([0], steps="z")
    nz, ny, nx = rest.shape
    y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
    with netCDF4.Dataset(path, "w") as ds:
        for dim, size in (("t", None), ("z", nz), ("y", ny), ("x", nx)):
            ds.createDimension(dim, size)
        ds.createVariable("nav_lon", "f4", ("y", "x"))[:] = -10 + x * 0.5
        ds.createVariable("nav_lat", "f4", ("y", "x"))[:] = 48 + y * 0.4
        ds.createVariable("nav_lev", "f4", ("z",))[:] = np.arange(nz) + 1
        ds.createVariable("tmask", "i1", ("t", "z", "y", "x"))[:] = np.isfinite(rest)[None]
        ds.createVariable("e3u_0", "f8", ("t", "z", "y", "x"))[:] = 7
        ds.createVariable("e3t_0", "f8", ("t", "z", "y", "x"))[:] = np.where(np.isfinite(rest), rest, 999.0)[None]


def thickness_used(where):
    """The thickness of the cells (z, y, x) of the first time of write_run's, or at rest."""
    _, rest, moving = nemo_column(MONTHS[:1], steps="z")
    return rest if where == "mesh" else moving[0]


def annual_mean(weights):
    """The mean of the water column of write_run's variables, which are the same in every file."""
    nz, ny, nx = weights.shape
    y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
    values = np.arange(nz)[:, None, None] * 10.0 + y + x / 10
    # (nctoolkit takes a value of 0 as missing, which one cell has)
    return np.where(values.max(axis=0) == values[:, 0, 0].max(), np.nan, np.nansum(values * weights, axis=0) / np.nansum(weights, axis=0))


class TestTheThicknessFile:
    def test_a_mesh_file_has_the_water_alone(self, tmp_path):
        write_mesh(tmp_path / "mesh_mask.nc")
        path, name = matchall.thickness_in(str(tmp_path / "mesh_mask.nc"))
        assert name == "e3t_0" and path != str(tmp_path / "mesh_mask.nc")
        with xr.open_dataset(path) as ds:
            assert np.allclose(ds["e3t_0"].values, thickness_used("mesh"), equal_nan=True)
            assert float(ds["nav_lon"][0, 1]) == -9.5
        # made once
        assert matchall.thickness_in(str(tmp_path / "mesh_mask.nc")) == (path, name)
        assert matchall.is_z_up(path, name) is False

    @pytest.mark.parametrize("last", ["bottom_level", "mbathy"])
    def test_by_the_number_of_levels_with_no_mask(self, tmp_path, last):
        write_mesh(tmp_path / "mesh_mask.nc")
        with xr.open_dataset(tmp_path / "mesh_mask.nc") as ds:
            ds = ds.load()
        ds[last] = ds["tmask"].sum("z").astype("int32")
        ds.drop_vars("tmask").to_netcdf(tmp_path / "domain_cfg.nc")
        path, name = matchall.thickness_in(str(tmp_path / "domain_cfg.nc"))
        with xr.open_dataset(path) as ds:
            assert np.allclose(ds[name].values, thickness_used("mesh"), equal_nan=True)

    @pytest.mark.parametrize("levels", ["depths", "shallow depths", "numbers", "from 0", "zeros"])
    @pytest.mark.parametrize("cavity", [False, True])
    @pytest.mark.parametrize("last", ["bottom_level", "mbathy"])
    def test_by_the_number_of_levels_whatever_the_file_calls_each(self, tmp_path, last, cavity, levels):
        """A level is told by its place, not by what is written for it: with depths there the cells were kept or lost by
        comparing metres with a number of levels, which left some water columns too short and others with nothing."""
        path, wet = self.domain_file(tmp_path, last, cavity, levels)
        made, name = matchall.thickness_in(path)
        with xr.open_dataset(made) as ds:
            assert np.allclose(ds[name].values, wet, equal_nan=True)
        assert matchall.is_z_up(made, name) is False

    @pytest.mark.parametrize("levels", ["depths", "numbers"])
    def test_by_the_number_of_levels_in_a_file_turned_over(self, tmp_path, levels):
        path, wet = self.domain_file(tmp_path, "bottom_level", True, levels, turned=True)
        made, name = matchall.thickness_in(path)
        with xr.open_dataset(made) as ds:
            assert np.allclose(ds[name].values, wet[::-1], equal_nan=True)
        assert matchall.is_z_up(made, name) is True

    @pytest.mark.parametrize("levels", ["depths", "numbers"])
    def test_by_the_number_of_levels_in_a_file_with_no_places(self, tmp_path, levels):
        """Its levels are not in the copy either, so CDO numbers them itself."""
        path, wet = self.domain_file(tmp_path, "mbathy", False, levels, placed=False)
        made, name = matchall.thickness_in(path)
        with xr.open_dataset(made) as ds:
            assert np.allclose(ds[name].values, wet, equal_nan=True)

    @staticmethod
    def domain_file(folder, last, cavity, levels, turned=False, placed=True):
        """(a domain_cfg.nc with no tmask, whose dimension of levels has a variable of its own, the thickness of its cells of
        water, surface first). cavity: an ice shelf has the first two levels of one column. placed: whether it has longitudes
        and latitudes."""
        write_mesh(folder / "mesh_mask.nc")
        wet = thickness_used("mesh").copy()
        nz = wet.shape[0]
        deepest = np.isfinite(wet).sum(axis=0)
        written = {
            "depths": 5.0 * np.arange(nz) ** 2 + 0.5, "shallow depths": 0.3 * np.arange(nz) + 0.2,
            "numbers": np.arange(nz) + 1.0, "from 0": np.arange(nz) * 1.0, "zeros": np.zeros(nz),
        }[levels]
        with xr.open_dataset(folder / "mesh_mask.nc") as ds:
            ds = ds.load()
        ds = ds.drop_vars(["tmask", "nav_lev"]).rename({"z": "nav_lev"})
        ds["nav_lev"] = ("nav_lev", written.astype("float32"))
        ds[last] = (("t", "y", "x"), deepest[None].astype("int32"))
        if cavity:
            row, column = np.argwhere(deepest > 3)[0]
            first = np.where(deepest > 0, 1, 0)
            first[row, column] = 3
            wet[:2, row, column] = np.nan
            ds["top_level"] = (("t", "y", "x"), first[None].astype("int32"))
        if turned:
            ds = ds.isel(nav_lev=slice(None, None, -1))
        if not placed:
            ds = ds.drop_vars(["nav_lon", "nav_lat"])
        ds.to_netcdf(folder / "domain_cfg.nc")
        return str(folder / "domain_cfg.nc"), wet

    def test_output_with_other_variables_is_used_as_it_is(self, tmp_path):
        path = str(tmp_path / "run_1m_20000101_grid_T.nc")
        nemo_cells(path, {"votemper": "tzyx"}, [15], thickness="moves")
        assert matchall.thickness_in(path) == (path, "e3t")


class TestAnalyze:
    @pytest.mark.parametrize("where, variable, told", [
        ("both", "votemper", "using e3t as the cell thickness"),
        ("grid_T", "votemper", "using e3t as the cell thickness"),
        ("grid_T", "N3_n", "using run_1m_20000101_grid_T.nc (e3t) as the cell thickness"),
        ("mesh", "N3_n", "using mesh_mask.nc (e3t_0) as the cell thickness"),
    ])
    def test_it_is_found_and_said(self, tmp_path, no_report, capsys, where, variable, told):
        run = write_run(tmp_path / "run", where)
        oceanval.analyze(
            run, {"X": variable}, climatology={"X": {"start": 2000, "end": 2000, "water_column": "mean"}},
            n_dirs_down=1, out_dir=str(tmp_path), cores=1, view=False,
        )
        assert f"OceanVal thinks this is NEMO output: {told}" in capsys.readouterr().out
        path = next(os.path.join(folder, name) for folder, _, names in os.walk(tmp_path / "oceanval_analysis")
                    for name in names if name.endswith("_mean_annual.nc"))
        with xr.open_dataset(path) as ds:
            worked_out = ds["v_x"].values.squeeze()
        expected = annual_mean(thickness_used(where))
        there = np.isfinite(expected)
        assert there.sum() > 60 and np.allclose(worked_out[there], expected[there], rtol=1e-5)

    def test_a_time_dimension_called_t(self, tmp_path, no_report):
        """As in the Met Office's NEMO files: time(t), on the dimensions t, z, y and x."""
        run = write_run(tmp_path / "run", "both")
        for path in sorted((tmp_path / "run").rglob("*.nc")):
            with xr.open_dataset(path, decode_times=False) as ds:
                ds = ds.load()
            ds = ds.drop_vars("deptht").rename_dims({"time_counter": "t", "deptht": "z"}).rename_vars({"time_counter": "time"})
            ds.to_netcdf(path)
        with xr.open_dataset(path, decode_times=xr.coders.CFDatetimeCoder(use_cftime=True)) as ds:
            when = ds["time"].values[0]
        assert ds["time"].dims == ("t",)
        assert list(matchall.index_times([str(path)])[str(path)].iloc[0]) == [when.year, when.month, when.day]
        assert nemo.look([str(path)]) == ("e3t", "e3t")
        oceanval.analyze(
            run, {"X": "votemper"}, climatology={"X": {"start": 2000, "end": 2000, "water_column": "mean"}},
            n_dirs_down=1, out_dir=str(tmp_path), cores=1, view=False,
        )
        (path,) = (tmp_path / "oceanval_analysis").rglob("*_mean_annual.nc")
        with xr.open_dataset(path) as ds:
            worked_out = ds["v_x"].values.squeeze()
        expected = annual_mean(thickness_used("both"))
        there = np.isfinite(expected)
        assert np.allclose(worked_out[there], expected[there], rtol=1e-5)

    def test_none_found_says_so(self, tmp_path, no_report, capsys):
        run = write_run(tmp_path / "run", None)
        with pytest.raises(ValueError, match="thickness"):
            oceanval.analyze(
                run, {"X": "N3_n"}, climatology={"X": {"start": 2000, "end": 2000, "water_column": "mean"}},
                n_dirs_down=1, out_dir=str(tmp_path), cores=1, view=False,
            )
        assert "OceanVal thinks this is NEMO output, but found no cell thickness (e3t) in it." in capsys.readouterr().out

    def test_one_given_is_used(self, tmp_path, no_report, capsys):
        rows = [{"name": "X", "files": ["a.nc"], "climatology": {"layers": ["mean"]}, "transects": None,
                 **{kind: None for kind in ("phenology", "long_term", "seasonal", "map_changes")}}]
        assert analysis.nemo_thickness(rows, "z_level", str(tmp_path), ["a.nc"]) == "z_level"
        # nor is it looked for if nothing needs it
        rows[0]["climatology"] = {"layers": ["surface"]}
        assert analysis.nemo_thickness(rows, None, str(tmp_path), ["a.nc"]) is None
        assert "NEMO" not in capsys.readouterr().out


def test_compare_simulations_finds_that_of_each(tmp_path, no_report, capsys, monkeypatch):
    from oceanval import sim_compare

    runs = [write_run(tmp_path / "one", "grid_T"), write_run(tmp_path / "two", "mesh")]
    given = {}

    class Stop(Exception):
        pass

    def required(rows, thickness):
        given[rows[0]["files"][0].split(os.sep)[-3]] = thickness
        if len(given) == 2:
            raise Stop

    monkeypatch.setattr(sim_compare, "require_thickness", required)
    with pytest.raises(Stop):
        oceanval.compare_simulations(
            [{"name": name, "sim_dir": run, "n_dirs_down": 1} for name, run in zip(("One", "Two"), runs)], {"X": "N3_n"},
            climatology={"X": {"start": 2000, "end": 2000, "water_column": "mean"}},
            out_dir=str(tmp_path), cores=1, view=False,
        )
    assert given == {"one": os.path.join(runs[0], "01", "run_1m_20000101_grid_T.nc"), "two": os.path.join(runs[1], "mesh_mask.nc")}
    said = capsys.readouterr().out
    assert "One: OceanVal thinks this is NEMO output: using run_1m_20000101_grid_T.nc (e3t)" in said
    assert "Two: OceanVal thinks this is NEMO output: using mesh_mask.nc (e3t_0)" in said


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


def analyze_options(app, variable):
    """The state of the options step of an analysis of a variable of the run in "run"."""
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    assert post(app, "/api/choose", {"action": "analyze"})[0] == 200
    form = dict(app.analyze_setup_form, simdir="run", ndown="1")
    assert post(app, "/api/setup", {"form": form}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_found["status"] != "reading")
    return variables_to_options(app, variable)


def variables_to_options(app, variable):
    assert post(app, "/api/analyze_variables", {"rows": [{"name": "X", "model_variable": variable}]}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
    assert post(app, "/api/analyze_files") == (200, {"ok": True})
    return get_json(app, "/api/state")[1]["analyze"]


class TestTheAnalyzeWindow:
    def test_it_is_filled_in_and_said(self, app, tmp_path):
        write_run(tmp_path / "run", "grid_T")
        state = analyze_options(app, "votemper")
        assert state["nemo_note"] == "OceanVal thinks this is NEMO output, and works out its depths from the cell thickness in e3t."
        assert state["nemo_thickness"] == "e3t"
        chosen = {"rows": {"X": {"use": True, "start": "2000", "end": "2000", "mean": True}}, "thickness": "e3t"}
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": chosen})[0] == 200
        assert app.analyze_chosen["climatology"]["thickness"] == "e3t"
        # another variable, whose files do not have it: that of a file that does, in the pop-outs filled in before too
        assert post(app, "/api/back")[0] == 200 and post(app, "/api/back")[0] == 200
        state = variables_to_options(app, "N3_n")
        path = str(tmp_path / "run" / "01" / "run_1m_20000101_grid_T.nc")
        assert state["nemo_thickness"] == path
        assert state["nemo_note"].endswith("and works out its depths from the cell thickness in run_1m_20000101_grid_T.nc (e3t).")
        if app.analyze_chosen["climatology"]:
            assert app.analyze_chosen["climatology"]["thickness"] == path
        assert app.analyze_forms["climatology"] is None or app.analyze_forms["climatology"]["thickness"] == path

    def test_none_found_is_said_and_nothing_filled_in(self, app, tmp_path):
        write_run(tmp_path / "run", None)
        state = analyze_options(app, "votemper")
        assert state["nemo_note"] == "OceanVal thinks this is NEMO output, but found no cell thickness (e3t) in it."
        assert state["nemo_thickness"] == ""


def test_the_thickness_box_in_a_browser(browser, tmp_path):
    """Ticking a vertical mean shows the box filled in, marked as OceanVal's until it is changed, and the line under it."""
    write_run(tmp_path / "run", "grid_T")
    app = App(cwd=str(tmp_path))
    url = app.start()
    try:
        analyze_options(app, "votemper")
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.goto(url)
        note = "OceanVal thinks this is NEMO output, and works out its depths from the cell thickness in e3t."
        page.wait_for_selector("#ao-model-note:visible")
        assert page.inner_text("#ao-model-note").strip() == note
        page.click("#ao-model-continue")
        page.click("#ao-climatology")
        assert page.is_hidden("#clim-thickness-row")
        page.click("#clim-body input[type=checkbox] >> nth=0")
        page.evaluate("""() => {
          const box = [...document.querySelectorAll("#clim-body input[type=checkbox]")].find((x) => /mean/i.test(x.getAttribute("aria-label") || x.id || x.name || ""));
          box.click();
        }""")
        page.wait_for_selector("#clim-thickness-row:visible")
        assert page.input_value("#clim-thickness") == "e3t"
        assert "is-assumed" in page.get_attribute("#clim-thickness", "class")
        assert page.inner_text("#clim-thickness-row [data-nemo]").strip() == note
        page.fill("#clim-thickness", "z_level")
        assert "is-assumed" not in page.get_attribute("#clim-thickness", "class")
        assert problems == []
    finally:
        app.close()


def test_nothing_is_said_of_other_output(tmp_path, no_report, capsys):
    """A thickness, but nothing that is NEMO's: it is asked for as it always was."""
    os.makedirs(tmp_path / "run")
    dims = ("time", "level", "y", "x")
    made = {name: (dims, np.ones((2, 3, 4, 5), "float32"), {"units": units}) for name, units in (("temp", "degC"), ("hnt", "m"))}
    time = ("time", [15.0, 45.0], {"units": "days since 2000-01-01", "calendar": "standard", "standard_name": "time"})
    # where its cells are, which is asked for first of a file that does not say
    lon = ("x", np.arange(5.0), {"units": "degrees_east", "standard_name": "longitude"})
    lat = ("y", 50 + np.arange(4.0), {"units": "degrees_north", "standard_name": "latitude"})
    xr.Dataset(made, coords={"time": time, "lon": lon, "lat": lat}).to_netcdf(tmp_path / "run" / "getm_2000.nc")
    with pytest.raises(ValueError, match="thickness"):
        oceanval.analyze(
            str(tmp_path / "run"), {"X": "temp"}, climatology={"X": {"start": 2000, "end": 2000, "water_column": "mean"}},
            n_dirs_down=0, out_dir=str(tmp_path), cores=1, view=False,
        )
    assert "NEMO" not in capsys.readouterr().out


class TestTheValidateWindow:
    @pytest.mark.parametrize("where, thickness", [("grid_T", "e3t"), ("mesh", "mesh_mask.nc"), (None, "")])
    def test_what_it_is_given(self, tmp_path, monkeypatch, where, thickness):
        module = sys.modules["oceanval.create_recipes"]
        run = write_run(tmp_path / "run", where)
        seen = {}
        monkeypatch.setattr(recipes_gui, "choose_recipes", lambda mapping, domain, available, context, write: seen.update(context))
        module._create_recipes(run, 1, out=str(tmp_path / "matchup.py"), start=2000, end=2000, domain="nwes", ask=False, gui=True)
        assert os.path.basename(seen["nemo_thickness"]) == thickness
        assert seen["nemo_note"].startswith("OceanVal thinks this is NEMO output, ")
        # what the box starts with is what matchup takes
        form = dict(recipes_gui.default_form(2000, 2000), thickness=seen["nemo_thickness"], cores="1")
        settings, errors = recipes_gui.check_settings(form, {"e3t"})
        assert errors == {} and (settings["thickness"] or "") == seen["nemo_thickness"]


def matchups_of(tmp_path, sim, out, **thickness):
    """The point matchups of temperature through the water column, of a few of the example observations."""
    import pandas as pd

    os.makedirs(tmp_path / "obs", exist_ok=True)
    obs = pd.read_csv("data/evaldata/point/nws/all/temperature/model_temperature.csv")
    obs.query("month == 1").iloc[::500].to_csv(tmp_path / "obs" / "obs.csv", index=False)
    oceanval.reset()
    try:
        oceanval.add_point_comparison(
            name="temperature", source="foo", model_variable="votemper", obs_path=str(tmp_path / "obs"), vertical=True,
            obs_adder=273.15,
        )
        oceanval.matchup(sim_dir=sim, start=2000, end=2000, ask=False, cores=1, out_dir=str(tmp_path / out), **thickness)
    finally:
        oceanval.reset()
    df = pd.read_csv(tmp_path / out / "oceanval_matchups/point/all/temperature/foo/foo_all_temperature.csv")
    columns = sorted(df.columns)
    return df[columns].sort_values(columns).reset_index(drop=True)


class TestMatchup:
    @pytest.fixture(scope="class")
    def given(self, tmp_path_factory):
        """The matchups when the thickness is given."""
        cores = nc.session.session_info["cores"]
        nc.options(cores=1)
        try:
            return matchups_of(tmp_path_factory.mktemp("given"), "data/example", "out", thickness="data/example/e3t.nc")
        finally:
            nc.options(cores=cores)

    def test_the_same_as_when_it_is_given(self, tmp_path, capsys, given):
        """The example simulation has its e3t in a file of its own, above its folders of months."""
        import pandas as pd

        capsys.readouterr()
        found = matchups_of(tmp_path, "data/example", "found")
        assert "OceanVal thinks this is NEMO output: using e3t.nc (e3t) as the cell thickness" in capsys.readouterr().out
        assert len(given) > 0
        pd.testing.assert_frame_equal(given, found)

    def test_a_mesh_file_gives_the_same_too(self, tmp_path, capsys, given):
        import pandas as pd

        shutil.copytree("data/example/2000/01", tmp_path / "sim" / "2000" / "01")
        with xr.open_dataset("data/example/e3t.nc", decode_times=False) as ds:
            e3t = ds["e3t"].isel(time_counter=0).load()
        lon, lat = np.meshgrid(e3t.lon.values, e3t.lat.values)
        with netCDF4.Dataset(tmp_path / "sim" / "mesh_mask.nc", "w") as ds:
            for dim, size in (("t", None), ("z", e3t.shape[0]), ("y", e3t.shape[1]), ("x", e3t.shape[2])):
                ds.createDimension(dim, size)
            ds.createVariable("nav_lon", "f4", ("y", "x"))[:] = lon
            ds.createVariable("nav_lat", "f4", ("y", "x"))[:] = lat
            wet = np.isfinite(e3t.values) & (e3t.values > 0)
            ds.createVariable("tmask", "i1", ("t", "z", "y", "x"))[:] = wet[None]
            ds.createVariable("e3t_0", "f4", ("t", "z", "y", "x"))[:] = np.where(wet, e3t.values, 50.0)[None]
        found = matchups_of(tmp_path, str(tmp_path / "sim"), "found")
        assert "using mesh_mask.nc (e3t_0) as the cell thickness" in capsys.readouterr().out
        # nothing is interpolated at the edge of a grid with a longitude for each cell, as a mesh file's has
        inside = given[(given.lon > e3t.lon.values[0]) & (given.lon < e3t.lon.values[-1])].reset_index(drop=True)
        assert len(inside) == len(found) > 0
        pd.testing.assert_frame_equal(inside, found, rtol=1e-4)

    def test_none_found_stops_with_what_to_give(self, tmp_path):
        shutil.copytree("data/example/2000/01", tmp_path / "sim" / "2000" / "01")
        with pytest.raises(ValueError, match="Please provide the name of the thickness variable. OceanVal thinks this is NEMO"):
            matchups_of(tmp_path, str(tmp_path / "sim"), "out")
