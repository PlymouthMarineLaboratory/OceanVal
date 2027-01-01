"""The map of the total depth of NEMO, ROMS and FVCOM output (oceanval.depth_map), which the windows draw on the page that says
how OceanVal has their cell thickness. The right depths are worked out here with numpy: h + zeta at the first time, and for NEMO the
thickness its file was made with, of the cells of water."""

import importlib
import json
import os
import threading

import netCDF4
import numpy as np
import pytest
import xarray as xr

from oceanval import depth_map, fvcom, nemo, recipes_gui, roms
from oceanval.app import App
from oceanval.recipes_gui import RecipePage, recipe_rows
from test_app import get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from test_fvcom import _make_fvcom
from test_nemo_thickness import thickness_used, write_mesh, write_run
from test_recipes_gui import CONTEXT
from test_roms_levels import afresh, sea, write  # noqa: F401 (afresh is autouse)


def fvcom_run(path, zeta=True):
    """FVCOM output whose sea surface is not the same at any two nodes or times. Returns (its path, the total depth)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    _make_fvcom(path)
    with netCDF4.Dataset(path, "a") as data:
        count = len(data.dimensions["node"])
        height = np.arange(3)[:, None] - 1.5 + np.arange(count)[None] / 100
        data["zeta"][:] = height
        h = np.asarray(data["h"][:], "f8")
        if not zeta:
            data.renameVariable("zeta", "elevation")
    return path, h + height[0] if zeta else h


def values(ds):
    with xr.open_dataset(ds[0], decode_times=False) as data:
        return data[roms.TOTAL_DEPTH].values.squeeze()


class TestTheDepth:
    @pytest.mark.parametrize("how", [
        {}, {"transform": 1}, {"own_grid": False}, {"fill": np.nan}, {"croco": True}, {"zeta": False},
    ], ids=str)
    def test_the_layers_of_roms_output_add_up_to_the_water_column(self, how):
        ds, at_rest = roms.total_depth(write("sim/run_his.nc", **how))
        h, zeta, wet = sea()
        right = h if how.get("zeta") is False else h + zeta[0]
        found = values(ds)
        assert found.shape == wet.shape
        assert np.allclose(found[wet], right[wet], rtol=1e-5)
        assert np.isnan(found[~wet]).all()
        assert at_rest is (how.get("zeta") is False)

    @pytest.mark.parametrize("zeta", [True, False])
    def test_that_of_fvcom_output_is_at_its_nodes(self, zeta):
        path, right = fvcom_run("run/f_0001.nc", zeta)
        ds, at_rest = fvcom.total_depth(path)
        assert np.allclose(values(ds), right, rtol=1e-5)
        assert at_rest is not zeta

    def test_it_is_what_the_sigma_layers_add_up_to(self):
        path, right = fvcom_run("run/f_0001.nc")
        ds = fvcom.thickness_dataset(path, "salinity")
        with xr.open_dataset(ds[0], decode_times=False) as data:
            layers = data[fvcom.THICKNESS].values.squeeze()
        assert np.allclose(layers.sum(axis=0), right, rtol=1e-5)


def nemo_run(folder, land="missing", masked=False, salinity=True):
    """A file of NEMO output whose thickness has values on land and below the sea bed too, unless masked. land: how the
    temperature and salinity have those cells, "missing" or 0. Returns (its path, the total depth, NaN on land)."""
    layers = thickness_used("grid_T").copy()
    layers[:, 0, 0] = np.nan
    wet = np.isfinite(layers)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "run_1m_20000101_20000131_grid_T.nc")
    nz, ny, nx = layers.shape
    names = {"votemper": 5.0, "vosaline": 35.0} if salinity else {"NO3": 0.0}
    with netCDF4.Dataset(path, "w") as ds:
        for dim, size in (("time_counter", None), ("deptht", nz), ("y", ny), ("x", nx)):
            ds.createDimension(dim, size)
        time = ds.createVariable("time_counter", "f8", ("time_counter",))
        time.units, time.calendar = "days since 2000-01-01", "gregorian"
        time[:] = [15.0, 16.0]
        ds.createVariable("deptht", "f4", ("deptht",))[:] = np.arange(nz) * 10.0 + 5
        y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
        for name, values, units in (("nav_lon", -10 + x * 0.5, "degrees_east"), ("nav_lat", 48 + y * 0.4, "degrees_north")):
            made = ds.createVariable(name, "f4", ("y", "x"))
            made.units, made[:] = units, values
        for name, value in names.items():
            made = ds.createVariable(name, "f4", ("time_counter", "deptht", "y", "x"), fill_value=1e20)
            made.coordinates = "nav_lon nav_lat"
            made[:] = np.where(wet, value, 0.0 if land == 0 else 1e20)[None].repeat(2, axis=0)
        e3t = ds.createVariable("e3t", "f4", ("time_counter", "deptht", "y", "x"), fill_value=1e20)
        e3t.coordinates = "nav_lon nav_lat"
        first = np.where(wet, layers, 1e20 if masked else 25.0)
        # another thickness at the second time
        e3t[:] = np.stack([first, np.where(first < 1e19, first * 2, first)])
    return path, np.where(wet.any(axis=0), np.nansum(layers, axis=0), np.nan)


class TestNemosDepth:
    @pytest.mark.parametrize("how", [{}, {"land": 0}, {"masked": True}, {"salinity": False}], ids=str)
    def test_the_cells_of_water_add_up_to_the_water_column(self, how):
        """The thickness on land and below the sea bed is no part of it, and a nitrate of 0 is not land."""
        path, right = nemo_run("run", **how)
        found = depth_map.source(nemo.look([path]), [path])
        assert found[:2] == (path, "nemo")
        assert found.water == (path, "vosaline", True) if how.get("salinity", True) else found.water == (path, "NO3", False)
        ds, at_rest = nemo.total_depth(path, found.water)
        assert np.allclose(values(ds), right, rtol=1e-5, equal_nan=True) and at_rest is False

    def test_it_is_what_setting_0_to_missing_gives(self):
        """As the users of AMM7 output, which has 0 on land and below the sea bed, do."""
        path, right = nemo_run("run", land=0)
        with xr.open_dataset(path, decode_times=False) as data:
            theirs = data["e3t"][0].where(data["votemper"][0] != 0).sum("deptht", min_count=1).values
        ds, _ = nemo.total_depth(path, depth_map.source(nemo.look([path]), [path]).water)
        assert np.allclose(values(ds), theirs, rtol=1e-5, equal_nan=True) and np.allclose(theirs, right, rtol=1e-5, equal_nan=True)

    def test_that_of_a_mesh_file_is_at_rest_and_has_its_own_mask(self, tmp_path):
        write_mesh(tmp_path / "mesh_mask.nc")
        path = str(tmp_path / "mesh_mask.nc")
        ds, at_rest = nemo.total_depth(path)
        assert np.allclose(values(ds), np.nansum(thickness_used("mesh"), axis=0), rtol=1e-5) and at_rest is True

    def test_a_mesh_with_no_mask_has_that_of_the_output(self, tmp_path):
        """e3t_0 alone: the cells below the sea bed are told by the output beside it."""
        output, _ = nemo_run("run")
        write_mesh(tmp_path / "mesh_mask.nc")
        with xr.open_dataset(tmp_path / "mesh_mask.nc") as ds:
            ds.load().drop_vars("tmask").to_netcdf("run/mesh_mask.nc")
        source = depth_map.source(nemo.Found("run/mesh_mask.nc", "e3t_0"), [output])
        assert source == ("run/mesh_mask.nc", "nemo", (output, "vosaline", True))
        ds, _ = nemo.total_depth(source.path, source.water)
        right = np.nansum(thickness_used("mesh"), axis=0)
        right[0, 0] = np.nan
        assert np.allclose(values(ds), right, rtol=1e-5, equal_nan=True)


class TestWhatItIsMadeFrom:
    def test_only_output_whose_thickness_is_told(self):
        path = write("sim/run_his.nc")
        assert depth_map.source(roms.look([path])) == (path, "roms", None)
        # one that lacks something, NEMO's with none and any other
        assert depth_map.source(roms.look([write("less/run_his.nc", without=("Cs_w",))])) is None
        assert depth_map.source(nemo.Found("")) is None and depth_map.source(nemo.Found("e3t", "e3t"), [path]) is None
        assert depth_map.source(None) is None

    def test_the_fvcom_file_with_the_depths(self):
        with_zeta, _ = fvcom_run("run/b.nc")
        without, _ = fvcom_run("run/a.nc", zeta=False)
        xr.Dataset({"other": ("node", np.zeros(3))}).to_netcdf("run/none.nc")
        assert depth_map.fvcom_source(["run/none.nc", without, with_zeta]) == (with_zeta, "fvcom", None)
        assert depth_map.fvcom_source(["run/none.nc", without]) == (without, "fvcom", None)
        assert depth_map.fvcom_source(["run/none.nc", "run/gone.nc"]) is None

    def test_each_simulation_that_has_one(self):
        path = write("sim/run_his.nc")
        mesh, _ = fvcom_run("run/f.nc")
        placed = {"A": [{"files": [path]}], "B": [{"files": [mesh], "fvcom": True}], "C": [{"files": ["c.nc"]}]}
        assert depth_map.sources(placed, {"A": roms.look([path]), "B": None, "C": None}) == {
            "A": (path, "roms", None), "B": (mesh, "fvcom", None),
        }


class TestTheReply:
    @pytest.fixture(autouse=True)
    def none_kept(self, monkeypatch):
        monkeypatch.setattr(depth_map, "_kept", {})

    def test_the_map_and_what_is_said_of_it(self, monkeypatch):
        path = write("sim/run_his.nc")
        status, reply = depth_map.reply((path, "roms"))
        h, zeta, wet = sea()
        right = (h + zeta[0])[wet]
        assert status == 200 and reply["ok"] is True, reply.get("error")
        words = f"From {right.min():.1f} to {right.max():,.0f} m deep, at the first time in run_his.nc."
        assert reply["words"] == words
        # its longitudes and latitudes are those of the cells, in proportion
        west, east, south, north = reply["item"]["extent"]
        assert west < -19 and east > -13 and south < 41 and north > 45
        # made once, while the file is as it was
        monkeypatch.setattr(depth_map, "_made", lambda which: pytest.fail("made again"))
        assert depth_map.reply((path, "roms"))[1]["words"] == words
        os.utime(path, (1, 1))
        monkeypatch.setattr(depth_map, "_made", lambda which: {"words": "again"})
        assert depth_map.reply((path, "roms"))[1]["words"] == "again"

    @pytest.mark.parametrize("kind", ["output", "mesh"])
    def test_that_of_nemo_output(self, tmp_path, kind):
        if kind == "output":
            path, right = nemo_run("run")
            words = ", at the first time in run_1m_20000101_20000131_grid_T.nc."
        else:
            path, right = str(tmp_path / "mesh_mask.nc"), np.nansum(thickness_used("mesh"), axis=0)
            write_mesh(path)
            words = " in mesh_mask.nc, with the sea surface at rest."
        _, reply = depth_map.reply(depth_map.source(nemo.look([path], anywhere=True), [path]))
        assert reply["ok"] is True, reply.get("error")
        low, high = depth_map.in_words(np.nanmin(right)), depth_map.in_words(np.nanmax(right))
        assert reply["words"] == f"From {low} to {high} m deep{words}"

    def test_on_a_mesh_at_rest(self):
        path, right = fvcom_run("run/f_0001.nc", zeta=False)
        _, reply = depth_map.reply((path, "fvcom"))
        assert reply["ok"] is True, reply.get("error")
        assert reply["words"] == (
            f"From {right.min():.1f} to {right.max():,.0f} m deep, at the first time in f_0001.nc, with the sea surface at rest."
        )

    def test_a_bank_above_the_sea_does_not_take_half_the_colours(self, monkeypatch):
        from oceanval import viewer_plots

        path, _ = fvcom_run("run/f_0001.nc", zeta=False)
        with netCDF4.Dataset(path, "a") as data:
            data["h"][0] = -6.0
            high = float(data["h"][:].max())
        drawn = {}
        monkeypatch.setattr(viewer_plots, "map_plot", lambda *given, **options: (drawn.update(options), ({}, [], None))[1])
        words = depth_map.make(depth_map.Source(path, "fvcom"))["words"]
        assert (drawn["vmin"], drawn["vmax"]) == (-6.0, high)
        assert words.startswith("From -6.0 to ") and words.endswith("at rest. Below 0, the sea bed is above the sea surface.")

    def test_why_there_is_none(self, capfd):
        with open("bad.nc", "w") as file:
            file.write("not a netCDF file")
        _, reply = depth_map.reply(("bad.nc", "roms"))
        assert reply["ok"] is False and reply["error"].startswith("The total depth could not be worked out: ")
        assert depth_map.reply(("gone.nc", "roms")) == (200, {"ok": False, "error": "gone.nc cannot be read."})
        assert depth_map.reply(None)[0] == 409


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.leftovers_asked = True
    app.address = app.start()
    yield app
    app.close()


def options_step(app, folder, variable):
    """The state of the options step of an analysis of a variable of the output in folder."""
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    assert post(app, "/api/choose", {"action": "analyze"})[0] == 200
    form = dict(app.analyze_setup_form, simdir=folder, ndown="0")
    assert post(app, "/api/setup", {"form": form}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_found["status"] != "reading")
    assert post(app, "/api/analyze_variables", {"rows": [{"name": "X", "model_variable": variable}]}) == (200, {"ok": True})
    wait_for(lambda: app.analyze_check is not None and app.analyze_check.status != "running")
    times = [each["time"] for each in app.analyze_check.roms or []]
    assert post(app, "/api/analyze_files", {"times": times}) == (200, {"ok": True})
    return get_json(app, "/api/state")[1]["analyze"]


DRAWN = "#depth-map-box.is-drawn canvas, #depth-map-box.is-drawn .bk-Figure"


def look_at_the_map(page):
    """Waits for the map drawn in the page. Returns what is said under it."""
    page.wait_for_selector(DRAWN, state="attached", timeout=90_000)
    page.wait_for_function("() => document.getElementById('depth-map-words').textContent")
    assert page.inner_text("#depth-map-title") == "Total depth (m)"
    # in the page, once, and not in a pop-out
    assert page.locator("#depth-map").count() == 1 and page.locator(".picker #depth-map").count() == 0
    return page.inner_text("#depth-map-words")


def opened(browser, url, problems):
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.goto(url)
    return page


class TestTheAnalyzeWindow:
    @pytest.mark.parametrize("kind", ["nemo", "roms", "fvcom"])
    def test_it_is_on_a_page_of_its_own(self, app, browser, kind):
        if kind == "nemo":
            nemo_run("run")
            variable, name, said = "votemper", "run_1m_20000101_20000131_grid_T.nc", "NEMO output"
        elif kind == "roms":
            write("run/run_his.nc")
            variable, name, said = "temp", "run_his.nc", "ROMS output"
        else:
            fvcom_run("run/f_0001.nc")
            variable, name, said = "salinity", "f_0001.nc", "FVCOM"
        assert options_step(app, "run", variable)["depth_maps"] == [""]
        problems = []
        page = opened(browser, app.address, problems)
        # before the analyses are chosen
        page.wait_for_selector("#ao-page-0:visible")
        assert said in page.inner_text("#ao-model-note")
        assert page.is_hidden("#ao-climatology") and page.is_enabled("#ao-model-continue")
        assert name in look_at_the_map(page)
        # which are asked on the next page, that says nothing of it
        page.click("#ao-model-continue")
        page.wait_for_selector("#ao-climatology:visible")
        assert page.is_hidden("#ao-page-0") and page.locator("#depth-map").count() == 0
        assert said not in page.inner_text("#view-analyze-options") and "Total depth" not in page.inner_text("body")
        # Back from it is this page, and Back from this one the step before
        page.click("#back-open")
        page.wait_for_selector("#ao-page-0:visible")
        assert name in look_at_the_map(page)
        page.click("#back-open")
        wait_for(lambda: app.view == "analyze_files")
        page.wait_for_selector("#view-analyze-files:visible")
        assert page.locator("#depth-map").count() == 0
        assert problems == []

    def test_it_is_not_waited_for(self, app, browser, monkeypatch):
        """Continue works while the map is worked out, and one that comes after it is not drawn."""
        write("run/run_his.nc")
        options_step(app, "run", "temp")
        going, asked = threading.Event(), threading.Event()
        reply = depth_map.reply

        def slow(which):
            asked.set()
            going.wait(60)
            return reply(which)

        monkeypatch.setattr(depth_map, "reply", slow)
        problems = []
        page = opened(browser, app.address, problems)
        page.wait_for_selector("#depth-map .depth-map__spinner")
        assert asked.wait(20) and "Working out the total depth" in page.inner_text("#depth-map-box")
        with page.expect_response("**/api/analyze_depth_map*", timeout=90_000):
            page.click("#ao-model-continue")
            page.wait_for_selector("#ao-climatology:visible")
            going.set()
        page.wait_for_timeout(500)
        assert page.locator("#depth-map, .bk-Figure").count() == 0 and problems == []

    def test_one_that_cannot_be_made_says_why(self, app, browser, monkeypatch):
        write("run/run_his.nc")
        options_step(app, "run", "temp")
        monkeypatch.setattr(depth_map, "reply", lambda which: (200, {"ok": False, "error": "It is no good."}))
        problems = []
        page = opened(browser, app.address, problems)
        page.wait_for_function("() => (document.getElementById('depth-map-box') || {}).textContent === 'It is no good.'")
        page.click("#ao-model-continue")
        page.wait_for_selector("#ao-climatology:visible")
        assert problems == []

    def test_the_page_with_no_thickness_has_no_map(self, app, browser, tmp_path):
        """NEMO output with none: what is said, and nothing else."""
        write_run(tmp_path / "run", None)
        os.rename(tmp_path / "run" / "01", tmp_path / "flat")
        assert options_step(app, "flat", "votemper")["nemo_note"]
        problems = []
        page = opened(browser, app.address, problems)
        page.wait_for_selector("#ao-page-0:visible")
        assert "found no cell thickness" in page.inner_text("#ao-model-note")
        assert page.locator("#depth-map").count() == 0
        page.click("#ao-model-continue")
        page.wait_for_selector("#ao-climatology:visible")
        assert problems == []

    def test_back_from_the_run_is_to_the_analyses(self, app, browser):
        write("run/run_his.nc")
        options_step(app, "run", "temp")
        problems = []
        page = opened(browser, app.address, problems)
        page.click("#ao-model-continue")
        page.wait_for_selector("#ao-climatology:visible")
        for view, first in (("script_saved", False), ("analyze_files", True)):
            with app._lock:
                app.view = view
                app._notify()
            page.wait_for_selector("#view-analyze-options", state="hidden")
            with app._lock:
                app.view = "analyze_options"
                app._notify()
            page.wait_for_selector("#view-analyze-options:visible")
            assert page.is_visible("#ao-page-0") is first and page.is_visible("#ao-page-1") is not first

    def test_none_is_offered_of_other_output(self, app, tmp_path):
        """NEMO output with no thickness."""
        write_run(tmp_path / "run", None)
        os.rename(tmp_path / "run" / "01", tmp_path / "flat")
        assert options_step(app, "flat", "votemper")["depth_maps"] == []
        assert post(app, "/api/analyze_depth_map", {"name": ""})[0] == 409


class TestTheCompareWindow:
    def test_there_is_a_map_of_each_simulation(self, app, browser):
        """The page asks which, and shows that one's."""
        write("one/run_his.nc")
        write("two/run_his.nc", zeta=False)
        post(app, "/api/choose", {"action": "analyze_menu"})
        post(app, "/api/model_type", {"kind": "biogeochemistry"})
        assert post(app, "/api/choose", {"action": "simcompare"})[0] == 200
        sims = [{"name": name, "simdir": name.lower(), "ndown": "0", "exclude": "", "require": ""} for name in ("One", "Two")]
        assert post(app, "/api/simcompare_sims", {"form": {"rows": sims}}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        rows = [{"name": "Temperature", "models": {"One": "temp", "Two": "temp"}}]
        assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
        assert post(app, "/api/simcompare_grids", {"form": {"need": "no"}}) == (200, {"ok": True})
        assert get_json(app, "/api/state")[1]["analyze"]["depth_maps"] == ["One", "Two"]
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(app.address)
        said = "() => document.getElementById('depth-map-words').textContent"
        page.wait_for_function(said, timeout=90_000)
        assert "at rest" not in page.inner_text("#depth-map-words")
        page.select_option("#depth-map-sim", "Two")
        page.wait_for_function("() => document.getElementById('depth-map-words').textContent.includes('at rest')", timeout=90_000)
        assert page.locator("#depth-map-box .bk-Figure").count() == 1


class TestTheValidateWindow:
    @pytest.mark.parametrize("kind", ["nemo", "roms", "fvcom", "other"])
    def test_what_it_is_given(self, tmp_path, monkeypatch, kind):
        module = importlib.import_module("oceanval.create_recipes")
        if kind == "fvcom":
            path, _ = fvcom_run("run/f_0001.nc")
        elif kind == "nemo":
            path, _ = nemo_run("run")
        else:
            path = write("run/run_his.nc", without=() if kind == "roms" else ("Cs_w",))
        seen = {}
        monkeypatch.setattr(recipes_gui, "choose_recipes", lambda mapping, domain, available, context, write: seen.update(context))
        module._create_recipes(
            os.path.abspath("run"), 0, out=str(tmp_path / "matchup.py"), start=2000, end=2000, domain="nwes", ask=False, gui=True,
        )
        # it is sent to the page
        given = json.loads(json.dumps(seen["depth_map"]))
        path = os.path.abspath(path)
        water = [path, "vosaline", True] if kind == "nemo" else None
        assert given == (None if kind == "other" else [path, kind, water])
        assert ("sigma levels" in seen["nemo_note"]) is (kind == "fvcom")

    @pytest.mark.parametrize("kind", ["nemo", "roms", "fvcom"])
    def test_the_map_in_the_page(self, browser, kind):
        path = write("run/run_his.nc") if kind == "roms" else (nemo_run("run") if kind == "nemo" else fvcom_run("run/f_0001.nc"))[0]
        context = dict(
            CONTEXT, app={"action": "matchup", "own_vertical": True}, fvcom=kind == "fvcom", nemo_note="How it is worked out.",
            nemo_thickness={"nemo": "e3t", "roms": path}.get(kind, ""), depth_map=depth_map.Source(os.path.abspath(path), kind),
        )
        window = RecipePage(recipe_rows({}, "global"), {"temp", "e3t"}, context, lambda *chosen: "/out/matchup.py")
        url = window.start()
        try:
            problems = []
            page = opened(browser, url, problems)
            # before the datasets, which it does not wait for the map to go on to
            page.wait_for_selector("#nemo-note:visible")
            assert page.inner_text("#nemo-note").strip() == "How it is worked out."
            assert page.is_hidden("#page-gridded") and page.is_hidden("#page-point")
            assert page.inner_text("#write") == "Continue" and page.is_enabled("#write")
            assert page.inner_text("#summary") == "" and page.is_hidden("#fix-settings")
            assert os.path.basename(path) in look_at_the_map(page)
            page.click("#write")
            page.wait_for_selector("#page-gridded:visible")
            assert page.is_hidden("#page-model") and page.locator("#depth-map").count() == 0
            # FVCOM's thickness is not asked for
            assert page.locator("#s-thickness").is_visible() is (kind != "fvcom")
            assert ("needs the simulation's cell thickness" in page.inner_text("#group-thickness")) is (kind != "fvcom")
            assert "How it is worked out." not in page.inner_text("#page-gridded")
            page.click("#back-open")
            page.wait_for_selector("#page-model:visible")
            assert os.path.basename(path) in look_at_the_map(page) and problems == []
        finally:
            window.close()
