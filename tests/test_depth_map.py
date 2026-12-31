"""The map of the total depth of ROMS and FVCOM output (oceanval.depth_map), which the window offers where it says how it works
out their cell thickness. The right depths are h + zeta at the first time, worked out here with numpy."""

import importlib
import json
import os

import netCDF4
import numpy as np
import pytest
import xarray as xr

from oceanval import depth_map, fvcom, nemo, recipes_gui, roms
from oceanval.app import App
from oceanval.recipes_gui import RecipePage, recipe_rows
from test_app import get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from test_fvcom import _make_fvcom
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


class TestWhatItIsMadeFrom:
    def test_only_output_whose_thickness_is_worked_out(self):
        path = write("sim/run_his.nc")
        assert depth_map.source(roms.look([path])) == (path, False)
        # one that lacks something, NEMO's (which has its own) and any other
        assert depth_map.source(roms.look([write("less/run_his.nc", without=("Cs_w",))])) is None
        assert depth_map.source(nemo.Found("e3t")) is None
        assert depth_map.source(None) is None

    def test_the_fvcom_file_with_the_depths(self):
        with_zeta, _ = fvcom_run("run/b.nc")
        without, _ = fvcom_run("run/a.nc", zeta=False)
        xr.Dataset({"other": ("node", np.zeros(3))}).to_netcdf("run/none.nc")
        assert depth_map.fvcom_source(["run/none.nc", without, with_zeta]) == (with_zeta, True)
        assert depth_map.fvcom_source(["run/none.nc", without]) == (without, True)
        assert depth_map.fvcom_source(["run/none.nc", "run/gone.nc"]) is None

    def test_each_simulation_that_has_one(self):
        path = write("sim/run_his.nc")
        mesh, _ = fvcom_run("run/f.nc")
        placed = {"A": [{"files": [path]}], "B": [{"files": [mesh], "fvcom": True}], "C": [{"files": ["c.nc"]}]}
        assert depth_map.sources(placed, {"A": roms.look([path]), "B": None, "C": None}) == {"A": (path, False), "B": (mesh, True)}


class TestTheReply:
    @pytest.fixture(autouse=True)
    def none_kept(self, monkeypatch):
        monkeypatch.setattr(depth_map, "_kept", {})

    def test_the_map_and_what_is_said_of_it(self, monkeypatch):
        path = write("sim/run_his.nc")
        status, reply = depth_map.reply((path, False))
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
        assert depth_map.reply((path, False))[1]["words"] == words
        os.utime(path, (1, 1))
        monkeypatch.setattr(depth_map, "_made", lambda which: {"words": "again"})
        assert depth_map.reply((path, False))[1]["words"] == "again"

    def test_on_a_mesh_at_rest(self):
        path, right = fvcom_run("run/f_0001.nc", zeta=False)
        _, reply = depth_map.reply((path, True))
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
        words = depth_map.make(path, True)["words"]
        assert (drawn["vmin"], drawn["vmax"]) == (-6.0, high)
        assert words.startswith("From -6.0 to ") and words.endswith("at rest. Below 0, the sea bed is above the sea surface.")

    def test_why_there_is_none(self, capfd):
        with open("bad.nc", "w") as file:
            file.write("not a netCDF file")
        _, reply = depth_map.reply(("bad.nc", False))
        assert reply["ok"] is False and reply["error"].startswith("The total depth could not be worked out: ")
        assert depth_map.reply(("gone.nc", False)) == (200, {"ok": False, "error": "gone.nc cannot be read."})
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


def look_at_the_map(page, opener):
    """Opens the pop-out, waits for the map, and closes it. Returns what is said under it."""
    page.click(opener)
    page.wait_for_selector("#depth-map-box.is-drawn canvas, #depth-map-box.is-drawn .bk-Figure", state="attached", timeout=90_000)
    page.wait_for_function("() => document.getElementById('depth-map-words').textContent")
    said = page.inner_text("#depth-map-words")
    assert page.inner_text("#depth-map-title") == "Total depth (m)"
    # Escape closes it, and goes back to the button
    page.keyboard.press("Escape")
    assert page.locator("#depth-map").count() == 0
    assert "depth-map__open" in page.evaluate("() => document.activeElement.className")
    return said


class TestTheAnalyzeWindow:
    @pytest.mark.parametrize("kind", ["roms", "fvcom"])
    def test_it_is_beside_what_is_said_of_the_thickness(self, app, browser, kind):
        if kind == "roms":
            write("run/run_his.nc")
            note, variable, name = "#ao-nemo-note", "temp", "run_his.nc"
        else:
            fvcom_run("run/f_0001.nc")
            note, variable, name = "#ao-fvcom-note", "salinity", "f_0001.nc"
        assert options_step(app, "run", variable)["depth_maps"] == [""]
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.goto(app.address)
        page.wait_for_selector(f"{note}:visible")
        # one button, there as long as the line is, however often the page is drawn again
        assert page.locator(".depth-map__open:visible").count() == 1
        assert page.inner_text(f"{note} + .depth-map__open") == "Show total depth"
        assert name in look_at_the_map(page, f"{note} + .depth-map__open")
        assert problems == []

    def test_none_is_offered_of_other_output(self, app, tmp_path):
        from test_nemo_thickness import write_run

        write_run(tmp_path / "run", "grid_T")
        os.rename(tmp_path / "run" / "01", tmp_path / "flat")
        assert options_step(app, "flat", "votemper")["depth_maps"] == []
        assert post(app, "/api/analyze_depth_map", {"name": ""})[0] == 409


class TestTheCompareWindow:
    def test_there_is_a_map_of_each_simulation(self, app, browser):
        """The pop-out asks which, and shows that one's."""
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
        page.click("#ao-nemo-note + .depth-map__open")
        said = "() => document.getElementById('depth-map-words').textContent"
        page.wait_for_function(said, timeout=90_000)
        assert "at rest" not in page.inner_text("#depth-map-words")
        page.select_option("#depth-map-sim", "Two")
        page.wait_for_function("() => document.getElementById('depth-map-words').textContent.includes('at rest')", timeout=90_000)
        assert page.locator("#depth-map-box .bk-Figure").count() == 1


class TestTheValidateWindow:
    @pytest.mark.parametrize("kind", ["roms", "fvcom", "other"])
    def test_what_it_is_given(self, tmp_path, monkeypatch, kind):
        module = importlib.import_module("oceanval.create_recipes")
        if kind == "fvcom":
            path, _ = fvcom_run("run/f_0001.nc")
        else:
            path = write("run/run_his.nc", without=() if kind == "roms" else ("Cs_w",))
        seen = {}
        monkeypatch.setattr(recipes_gui, "choose_recipes", lambda mapping, domain, available, context, write: seen.update(context))
        module._create_recipes(
            os.path.abspath("run"), 0, out=str(tmp_path / "matchup.py"), start=2000, end=2000, domain="nwes", ask=False, gui=True,
        )
        # it is sent to the page
        given = json.loads(json.dumps(seen["depth_map"]))
        assert given == (None if kind == "other" else [os.path.abspath(path), kind == "fvcom"])
        assert ("sigma levels" in seen["nemo_note"]) is (kind == "fvcom")

    @pytest.mark.parametrize("kind", ["roms", "fvcom"])
    def test_the_map_in_the_page(self, browser, kind):
        path = write("run/run_his.nc") if kind == "roms" else fvcom_run("run/f_0001.nc")[0]
        context = dict(
            CONTEXT, app={"action": "matchup", "own_vertical": True}, fvcom=kind == "fvcom", nemo_note="How it is worked out.",
            nemo_thickness=path if kind == "roms" else "", depth_map=depth_map.Source(os.path.abspath(path), kind == "fvcom"),
        )
        window = RecipePage(recipe_rows({}, "global"), {"temp"}, context, lambda *chosen: "/out/matchup.py")
        url = window.start()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.goto(url)
            page.wait_for_selector("#nemo-note:visible")
            # FVCOM's thickness is not asked for
            assert page.locator("#s-thickness").is_visible() is (kind == "roms")
            assert ("needs the simulation's cell thickness" in page.inner_text("#group-thickness")) is (kind == "roms")
            assert os.path.basename(path) in look_at_the_map(page, "#nemo-note + .depth-map__open")
        finally:
            window.close()
