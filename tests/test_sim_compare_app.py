"""The oceanval window's Compare simulations steps (see oceanval.sim_compare_app):
the simulations, the variables in each, their files, the grids, and the options
step Analyze shares, which ends in the run."""

import ast
import os
import threading
import time

import numpy as np
import pytest

from oceanval import analysis, sim_compare, sim_compare_forms, sim_unify
from oceanval.app import App
from simulations import write_analysis_simulation, write_folders
from test_app import get, get_json, leftover_dir, past_model_page, post, wait_for  # noqa: F401 (leftover_dir is autouse)

B_LATS = list(np.arange(49.5, 53.6, 0.5))
B_LONS = list(np.arange(-4.5, 0.6, 0.5))


@pytest.fixture
def app(tmp_path):
    app = App(cwd=str(tmp_path))
    app.start()
    yield app
    app.close()


@pytest.fixture
def runs(app, monkeypatch):
    """The runs the app starts, which are recorded rather than started."""
    started = []
    monkeypatch.setattr(app, "start_run", lambda args, label: started.append((args, label)))
    return started


@pytest.fixture
def sims(tmp_path):
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    write_analysis_simulation(
        str(tmp_path / "fine"), years=(2013, 2014), daily=False, trend=1.0, lats=B_LATS, lons=B_LONS
    )
    return "base", "fine"


def sims_form(**changes):
    rows = [
        {"name": "Base run", "simdir": "base", "ndown": "1", "exclude": "", "require": ""},
        {"name": "Fine run", "simdir": "fine", "ndown": "1", "exclude": "", "require": ""},
    ]
    form = {"rows": rows}
    form.update(changes)
    return form


# the last page's boxes, which the run takes
OUTPUT = {"form": {"out_dir": "", "out": "comparison.py"}}


def state(app):
    return get_json(app, "/api/state")[1]


def to_sims(app):
    post(app, "/api/choose", {"action": "analyze_menu"})
    post(app, "/api/model_type", {"kind": "biogeochemistry"})
    assert post(app, "/api/choose", {"action": "simcompare"}) == (200, {"ok": True})
    return state(app)["simcompare"]


def to_variables(app):
    to_sims(app)
    assert post(app, "/api/simcompare_sims", {"form": sims_form()}) == (200, {"ok": True})
    wait_for(lambda: app._sc_all_read())
    return state(app)["simcompare"]


ROWS = [
    {"name": "Chlorophyll", "models": {"Base run": "P1_Chl+P2_Chl", "Fine run": "P1_Chl+P2_Chl"}},
    {"name": "Temperature", "models": {"Base run": "thetao", "Fine run": "thetao"}},
]


def to_files(app, rows=ROWS):
    to_variables(app)
    assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
    wait_for(lambda: app._sc_checks_done())
    return state(app)["simcompare"]


def to_grids(app):
    to_files(app)
    assert post(app, "/api/simcompare_files") == (200, {"ok": True})
    wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
    return state(app)["simcompare"]


def to_options(app, unify=None):
    to_grids(app)
    form = {"need": "no"} if unify is None else unify
    assert post(app, "/api/simcompare_grids", {"form": form}) == (200, {"ok": True})
    return state(app)["analyze"]


class TestLanding:
    def test_there_is_a_third_tile(self, app):
        page = get(app, "/")[1]
        assert 'data-action="analyze_menu"' in page and 'id="menu-simcompare"' in page
        assert 'class="choices is-four"' in page
        assert state(app)["view"] == "home"

    def test_the_tile_goes_to_the_simulations_and_back(self, app):
        shown = to_sims(app)
        assert app.view == "simcompare_sims" and app.action == "simcompare"
        assert len(shown["form"]["rows"]) == 2
        assert shown["colours"] == sim_compare.COLOURS and shown["most"] == 5
        assert post(app, "/api/back", {"form": sims_form()})[0] == 200
        assert app.view == "analyze_menu"
        # through the model type step, which Analyze asks first
        assert post(app, "/api/back")[0] == 200
        assert app.view == "model_type"
        assert post(app, "/api/back")[0] == 200
        assert app.view == "home"
        post(app, "/api/choose", {"action": "analyze_menu"})
        post(app, "/api/model_type", {"kind": "biogeochemistry"})
        post(app, "/api/choose", {"action": "simcompare"})
        # what was entered is shown again
        assert state(app)["simcompare"]["form"]["rows"][0]["name"] == "Base run"

    def test_the_other_tiles_start_afresh(self, app, sims):
        to_options(app)
        app.view, app.action = "finished", "simcompare"
        assert post(app, "/api/restart_all")[0] == 200
        post(app, "/api/choose", {"action": "analyze_menu"})
        post(app, "/api/model_type", {"kind": "biogeochemistry"})
        assert post(app, "/api/choose", {"action": "analyze"})[0] == 200
        # the options of the comparison are not an analysis's
        assert app.analyze_placed is None and app.analyze_found is None


class TestSimulations:
    def test_each_row_is_checked(self, app, sims):
        to_sims(app)
        form = sims_form()
        form["rows"][0]["name"] = ""
        form["rows"][1]["simdir"] = "nowhere"
        status, reply = post(app, "/api/simcompare_sims", {"form": form})
        assert status == 400
        assert reply["errors"]["rows"]["0"] == {"name": "Give this simulation a name."}
        assert set(reply["errors"]["rows"]["1"]) == {"simdir"}

    def test_two_are_needed_and_names_must_differ(self, app, sims):
        to_sims(app)
        form = sims_form()
        form["rows"][1] = {"name": "", "simdir": "", "ndown": "", "exclude": "", "require": ""}
        status, reply = post(app, "/api/simcompare_sims", {"form": form})
        assert status == 400 and "at least two" in reply["errors"]["simulations"]
        form = sims_form()
        form["rows"][1]["name"] = "base-run"
        status, reply = post(app, "/api/simcompare_sims", {"form": form})
        assert status == 400 and "same name" in reply["errors"]["rows"]["1"]["name"]

    def test_the_files_skipped_start_empty_and_a_row_of_nothing_is_unused(self, app, sims, tmp_path):
        assert sim_compare_forms.blank_sim()["exclude"] == "restart spinup"
        assert "default_exclude" not in state(app)
        # the rows as they start are no simulations, and nothing is wrong with them
        assert sim_compare_forms.check_sims(sim_compare_forms.default_sims_form(str(tmp_path)), str(tmp_path)) == (
            None, {"simulations": "Give at least two simulations to compare."})
        to_sims(app)
        # a third row left as it starts is not a simulation to name
        form = sims_form()
        form["rows"].append(sim_compare_forms.blank_sim())
        assert post(app, "/api/simcompare_sims", {"form": form}) == (200, {"ok": True})
        # but anything else in it is
        form["rows"][2]["name"] = "Third"
        wait_for(lambda: app._sc_all_read())
        sims_found, errors = sim_compare_forms.check_sims(sim_compare_forms.clean_sims_form(form, str(tmp_path)), str(tmp_path))
        assert errors["rows"]["2"]["simdir"]

    def test_the_simulations_are_read(self, app, sims):
        shown = to_variables(app)
        assert app.view == "simcompare_variables"
        assert [sim["name"] for sim in shown["sims"]] == ["Base run", "Fine run"]
        assert [sim["colour"] for sim in shown["sims"]] == sim_compare.COLOURS[:2]
        for sim in shown["sims"]:
            assert sim["status"] == "done" and sim["streams"] == 2
            assert sim["picker"]["available"] == ["P1_Chl", "P2_Chl", "e3t", "thetao"]
            presets = {preset["name"]: preset["model_variable"] for preset in sim["presets"]}
            assert presets["Temperature"] == "thetao"
        # nothing is filled in for the user
        assert shown["rows"] == []

    def test_the_files_are_read_one_thread_at_a_time(self, tmp_path, sims, monkeypatch):
        # netCDF4/HDF5 is not thread-safe, and each simulation is read in a thread of its own
        import threading
        import time

        from oceanval import analysis

        reading = []
        overlapped = []
        real = analysis._read_variables_of

        def watched(path):
            reading.append(path)
            if len(reading) > 1:
                overlapped.append(list(reading))
            time.sleep(0.05)
            try:
                return real(path)
            finally:
                reading.remove(path)

        monkeypatch.setattr(analysis, "_read_variables_of", watched)
        found = {}

        def read(name):
            found[name] = analysis.streams(str(tmp_path / name), 1)

        threads = [threading.Thread(target=read, args=(name,)) for name in sims]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert overlapped == []
        for name in sims:
            assert len(found[name]) == 2
            variables = {key: value["units"] for stream in found[name] for key, value in stream["variables"].items()}
            assert variables["P1_Chl"] == "mg Chl m-3" and variables["thetao"] == "degC"

    def test_the_fvcom_check_is_made_with_the_files_read_lock_held(self, app, tmp_path, sims, monkeypatch):
        # it opens a file with xarray, which must not overlap another thread's read
        from oceanval import analysis

        held = []

        def looks(path):
            held.append(analysis._FILE_READ_LOCK.locked())
            return False

        monkeypatch.setattr(analysis, "_looks_like_fvcom", looks)
        to_variables(app)
        # once for each stream of each simulation, as its variables are read
        streams = sum(len(found["streams"]) for found in app.sc_found.values())
        assert len(held) == streams and held and all(held)

    def test_a_simulation_that_cannot_be_read(self, app, tmp_path, sims):
        os.makedirs(tmp_path / "empty" / "2013")
        to_sims(app)
        form = sims_form()
        form["rows"][1]["simdir"] = "empty"
        assert post(app, "/api/simcompare_sims", {"form": form}) == (200, {"ok": True})
        wait_for(lambda: app.sc_found["Fine run"]["status"] != "reading")
        shown = state(app)["simcompare"]["sims"]
        assert shown[1]["status"] == "failed" and "No netCDF files" in shown[1]["error"]
        assert post(app, "/api/simcompare_variables", {"rows": ROWS})[0] == 409

    def test_the_directories_are_looked_at_as_they_are_typed(self, app, sims):
        found = get_json(app, "/api/probe", simdir="base", ndown="1", out="", out_dir="")[1]
        assert found["files"] == 4 and found["out_dir_has_comparison"] is False
        os.makedirs(os.path.join(app.cwd, sim_compare.FOLDER))
        assert get_json(app, "/api/probe", simdir="base", ndown="1", out="", out_dir="")[1]["out_dir_has_comparison"]


class TestVariables:
    def test_the_rows_are_checked_in_each_simulation(self, app, sims):
        to_variables(app)
        rows = [
            {"name": "Temperature", "models": {"Base run": "thetao", "Fine run": "votemper"}},
            {"name": "", "models": {"Base run": "thetao", "Fine run": ""}},
        ]
        status, reply = post(app, "/api/simcompare_variables", {"rows": rows})
        assert status == 400
        assert "votemper" in reply["errors"]["0"]["models"]["Fine run"]
        assert reply["errors"]["1"]["name"] == "Give this variable a name."
        assert "Fine run" in reply["errors"]["1"]["models"]
        assert post(app, "/api/simcompare_variables", {"rows": []})[1]["errors"] == {"rows": "Add a variable to compare."}

    def test_the_variables_are_placed_in_every_simulation(self, app, sims):
        shown = to_files(app)
        assert app.view == "simcompare_files"
        assert [row["name"] for row in shown["placed"]] == ["Chlorophyll", "Temperature"]
        assert shown["placed"][1]["per_sim"]["Fine run"]["model_variable"] == "thetao"
        assert shown["shift"]["status"] == "none"
        assert all(sim["check"]["status"] == "done" for sim in shown["sims"])
        # the combined variables are what the options step is for
        assert [row["name"] for row in app.analyze_placed] == ["Chlorophyll", "Temperature"]

    def test_back_keeps_the_rows(self, app, sims):
        to_variables(app)
        assert post(app, "/api/back", {"rows": ROWS})[0] == 200
        assert app.view == "simcompare_sims"
        assert state(app)["simcompare"]["rows"][0]["models"] == ROWS[0]["models"]


def in_kelvin(folder):
    """The temperature of the simulation in folder given in K, as it is in degC."""
    import glob

    import xarray as xr

    for path in glob.glob(os.path.join(folder, "*", "*grid_T.nc")):
        with xr.open_dataset(path) as ds:
            ds = ds.load()
        ds["thetao"] = (ds["thetao"] + 273.15).assign_attrs(ds["thetao"].attrs, units="K")
        # replaced, not written over: HDF5 refuses to open for writing a file this process still holds open
        # (the window's reads can leave one), which comes out as a PermissionError
        ds.to_netcdf(path + ".tmp")
        os.replace(path + ".tmp", path)


# the boxes of the units step for the one row of TestUnits: OceanVal's suggestion
SUGGESTED = {"1:1": {"multiplier": "", "adder": "-273.15"}}


class TestUnits:
    """A simulation in other units than the first's is converted into them, as validate's units step converts the
    observations into the model's: a page for each simulation that needs one, which must be confirmed."""

    @pytest.fixture
    def kelvin(self, app, sims, tmp_path):
        in_kelvin(str(tmp_path / "fine"))
        to_variables(app)
        assert post(app, "/api/simcompare_variables", {"rows": ROWS}) == (200, {"ok": True})
        return state(app)["simcompare"]

    def test_units_not_the_firsts_are_asked_about(self, app, kelvin):
        assert app.view == "simcompare_units"
        assert kelvin["units"]["boxes"] == {}
        # chlorophyll is in the same units in both: only temperature has a row
        [row] = kelvin["units"]["rows"]
        assert row["key"] == "1:1"
        assert row["simulation"] == "Fine run" and row["variable"] == "Temperature"
        assert row["model_variable"] == "thetao" and row["units"] == "K"
        assert row["baseline"] == {"simulation": "Base run", "model_variable": "thetao", "units": "degC"}
        assert row["check"]["status"] == "convert"
        assert (row["check"]["multiplier"], row["check"]["adder"]) == (1, -273.15)

    def test_the_units_must_be_confirmed(self, app, kelvin):
        status, reply = post(app, "/api/simcompare_units", {"conversions": SUGGESTED})
        assert status == 400 and reply["error"] == "Confirm the units before carrying on."
        assert app.view == "simcompare_units"

    @pytest.mark.parametrize(
        "boxes, said",
        [
            # (a multiplier that is not a number, or 0, is units.check_conversions', tested in test_units.py)
            ({"multiplier": "-1", "adder": ""}, "more than 0"),
        ],
    )
    def test_boxes_that_cannot_be_used_are_said(self, app, kelvin, boxes, said):
        status, reply = post(app, "/api/simcompare_units", {"conversions": {"1:1": boxes}, "confirmed": True})
        assert status == 400 and said in reply["errors"]["1:1"]
        # kept for the page as they were
        assert state(app)["simcompare"]["units"]["boxes"]["1:1"] == boxes

    def test_continue_goes_on_to_the_files_with_the_conversions(self, app, kelvin):
        assert post(app, "/api/simcompare_units", {"conversions": SUGGESTED, "confirmed": True}) == (200, {"ok": True})
        assert app.view == "simcompare_files"
        assert app.sc_conversions == {"Temperature": {"Fine run": {"multiplier": 1, "adder": -273.15}}}
        # the checks of the files went on while the units were asked about
        wait_for(lambda: app._sc_checks_done())

    def test_blank_boxes_say_the_units_are_the_firsts(self, app, kelvin):
        blank = {"1:1": {"multiplier": "", "adder": ""}}
        assert post(app, "/api/simcompare_units", {"conversions": blank, "confirmed": True}) == (200, {"ok": True})
        assert app.sc_conversions == {"Temperature": {"Fine run": {"multiplier": 1, "adder": 0}}}

    def test_back_keeps_the_boxes(self, app, kelvin):
        typed = {"1:1": {"multiplier": "1", "adder": "-273"}}
        assert post(app, "/api/simcompare_units", {"conversions": typed, "confirmed": True})[0] == 200
        # from the files to the units, and from the units to the variables
        assert post(app, "/api/back", {})[0] == 200
        assert app.view == "simcompare_units"
        assert state(app)["simcompare"]["units"]["boxes"] == typed
        assert post(app, "/api/back", {"conversions": SUGGESTED})[0] == 200
        assert app.view == "simcompare_variables"
        assert post(app, "/api/simcompare_variables", {"rows": ROWS}) == (200, {"ok": True})
        assert state(app)["simcompare"]["units"]["boxes"] == SUGGESTED

    def test_no_step_once_the_units_are_the_same(self, app, kelvin, tmp_path):
        assert post(app, "/api/back", {"conversions": {"1:1": {"multiplier": "", "adder": "5"}}})[0] == 200
        # both simulations in K, read afresh (as other simulations): nothing to convert
        in_kelvin(str(tmp_path / "base"))
        assert post(app, "/api/back", {})[0] == 200
        assert post(app, "/api/simcompare_sims", {"form": sims_form(rows=[
            {"name": "Base run", "simdir": "fine", "ndown": "1", "exclude": "", "require": ""},
            {"name": "Fine run", "simdir": "base", "ndown": "1", "exclude": "", "require": ""},
        ])}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        assert post(app, "/api/simcompare_variables", {"rows": ROWS}) == (200, {"ok": True})
        assert app.view == "simcompare_files" and app.sc_conversions == {}

    def test_the_script_converts_them(self, app, kelvin, runs):
        assert post(app, "/api/simcompare_units", {"conversions": SUGGESTED, "confirmed": True})[0] == 200
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        assert post(app, "/api/simcompare_grids", {"form": {"need": "no"}}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "2"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        assert post(app, "/api/analyze_save_script", OUTPUT) == (200, {"ok": True})
        call = ast.parse(open(os.path.join(app.cwd, "comparison.py")).read()).body[-1].value
        given = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        assert given["unit_conversions"] == {"Temperature": {"Fine run": {"multiplier": 1, "adder": -273.15}}}
        sim_compare.check_unit_conversions(given["unit_conversions"], given["variables"], ["Base run", "Fine run"])

    def test_a_formula_is_always_asked_about(self, app, sims, runs):
        """A formula, not a simple sum (see oceanval.model_expr), whose units OceanVal
        cannot tell: its row is on the units step, flagged, though its first
        variable's units are the first simulation's."""
        rows = [
            {"name": "Chlorophyll", "models": {"Base run": "P1_Chl+P2_Chl", "Fine run": "P1_Chl + 2*P2_Chl"}},
            {"name": "Temperature", "models": {"Base run": "thetao", "Fine run": "thetao"}},
        ]
        to_variables(app)
        assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
        assert app.view == "simcompare_units"
        [row] = state(app)["simcompare"]["units"]["rows"]
        assert (row["simulation"], row["variable"], row["model_variable"]) == ("Fine run", "Chlorophyll", "P1_Chl+2*P2_Chl")
        assert (row["check"]["status"], row["check"]["multiplier"], row["check"]["adder"]) == ("formula", 1, 0)
        assert "This is a formula, not a simple sum (P1_Chl+2*P2_Chl)" in row["check"]["note"]
        # confirmed as they are, the units are the first simulation's
        blank = {row["key"]: {"multiplier": "", "adder": ""}}
        assert post(app, "/api/simcompare_units", {"conversions": blank, "confirmed": True}) == (200, {"ok": True})
        assert app.sc_conversions == {"Chlorophyll": {"Fine run": {"multiplier": 1, "adder": 0}}}

    def test_a_formula_that_cdo_could_not_work_out_is_refused(self, app, sims):
        rows = [{"name": "Chlorophyll", "models": {"Base run": "P1_Chl+", "Fine run": "fldmean(P1_Chl)"}}]
        to_variables(app)
        status, reply = post(app, "/api/simcompare_variables", {"rows": rows})
        assert status == 400
        said = reply["errors"]["0"]["models"]
        assert said["Base run"] == "A + needs something on each side."
        assert said["Fine run"].startswith("“fldmean” works out a statistic over the grid")

    def test_the_same_units_have_no_step(self, app, sims, runs):
        to_files(app)
        assert app.view == "simcompare_files" and app.sc_unit_rows == [] and app.sc_conversions == {}
        assert post(app, "/api/back", {})[0] == 200
        assert app.view == "simcompare_variables"


class TestFiles:
    def test_the_dates_of_every_simulation_are_read(self, app, sims):
        shown = to_files(app)
        for sim in shown["sims"]:
            rows = {row["variable"]: row for row in sim["check"]["rows"]}
            assert rows["Temperature"]["groups"][0]["dates"]["first"].startswith("2013")
        status, reply = get_json(app, "/api/simcompare_check_files", simulation="Fine run", variable="Temperature")
        assert status == 200 and len(reply["files"]) == 2

    def test_the_years_asked_for_are_those_every_simulation_has(self, app, sims, tmp_path):
        import glob
        import shutil

        # the fine run has only 2014
        for path in glob.glob(str(tmp_path / "fine" / "2013")):
            shutil.rmtree(path)
        to_files(app)
        assert app._sc_check_rows()["Temperature"]["groups"][0]["dates"] == {"first": "2014-01-01", "last": "2014-12-31"}

    def test_no_years_in_common_stops_the_step(self, app, sims, tmp_path):
        import shutil

        shutil.rmtree(tmp_path / "fine" / "2013")
        shutil.rmtree(tmp_path / "base" / "2014")
        to_files(app)
        status, reply = post(app, "/api/simcompare_files")
        assert status == 400 and "no years in common" in reply["error"]

    def test_times_that_look_like_ends_are_asked_about(self, app, sims, monkeypatch):
        from oceanval import time_stamps

        row = {
            "key": "Temperature", "variable": "Temperature", "title": "Temperature", "model_variable": "thetao",
            "pattern": "x", "first": "2013-02-01", "last": "2014-01-01", "first_shifted": "2013-01-01",
            "last_shifted": "2013-12-01", "has_bounds": False, "reason": "dated at the end", "cell_methods": "time: mean",
        }

        def check(chosen, files, titles=None):
            return [dict(row, pattern=one.pattern) for one in chosen.itertuples() if one.variable == "Temperature"]

        monkeypatch.setattr(time_stamps, "check_rows", check)
        to_variables(app)
        assert post(app, "/api/simcompare_variables", {"rows": ROWS})[0] == 200
        wait_for(lambda: (app.sc_shift or {}).get("status") == "asked")
        shown = state(app)["simcompare"]
        assert {r["simulation"] for r in shown["shift"]["rows"]} == {"Base run", "Fine run"}
        # nothing is read until it is answered
        assert post(app, "/api/simcompare_files")[0] == 409
        assert post(app, "/api/simcompare_time_shift", {"choice": "maybe"})[0] == 409
        assert post(app, "/api/simcompare_time_shift", {"choice": "shift"})[0] == 200
        wait_for(lambda: app._sc_checks_done())
        assert app._sc_shifts() == {"Base run": time_stamps.SUGGESTED, "Fine run": time_stamps.SUGGESTED}
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})


def opened(monkeypatch):
    """The files xarray opens from now on, with whether the netCDF lock was held."""
    import xarray as xr

    from oceanval import netcdf_lock

    seen = []
    real = xr.open_dataset

    def watched(path, *args, **kwargs):
        seen.append((str(path), netcdf_lock.LOCK.locked()))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(xr, "open_dataset", watched)
    return seen


class TestUnifyForm:
    """The grids step's boxes, as Continue and the preview read them (sim_compare_forms.clean_unify and
    check_unify): the window's two routes call these, and TestGrids drives each route once."""

    NAMES = ["Base run", "Fine run"]
    BOX = {"lon_min": "-4", "lon_max": "0", "lat_min": "50", "lat_max": "53", "res": "0.5"}

    def unify(self, form, **kinds):
        return sim_compare_forms.check_unify(sim_compare_forms.clean_unify(form), self.NAMES, **kinds)

    @pytest.mark.parametrize(
        "form, boxes",
        [
            ({}, {"need"}),
            ({"need": "yes"}, {"method"}),
            ({"need": "yes", "method": "baseline"}, {"baseline"}),
            ({"need": "yes", "method": "baseline", "baseline": "Nobody"}, {"baseline"}),
            ({"need": "yes", "method": "box"}, {"lon_min", "lon_max", "lat_min", "lat_max", "res"}),
            ({"need": "yes", "method": "box", "lon_min": "x", "lon_max": "0", "lat_min": "50", "lat_max": "53", "res": "1"}, {"lon_min"}),
            ({"need": "yes", "method": "box", "lon_min": "0", "lon_max": "-4", "lat_min": "50", "lat_max": "53", "res": "1"}, {"lon_max"}),
        ],
    )
    def test_the_boxes_are_checked(self, form, boxes):
        unify, errors = self.unify(form)
        assert unify is None and set(errors) == boxes

    def test_no(self):
        assert self.unify({"need": "No"}) == (None, {})

    def test_a_baseline(self):
        assert self.unify({"need": "yes", "method": "baseline", "baseline": "Fine run"}) == ({"baseline": "Fine run"}, {})

    def test_a_box(self):
        assert self.unify({"need": "yes", "method": "box", **self.BOX}) == (
            {"lon": [-4.0, 0.0], "lat": [50.0, 53.0], "res": 0.5}, {}
        )

    def test_how_they_are_regridded(self):
        form = {"need": "yes", "method": "box", **self.BOX, "regrid": "DIS"}
        assert self.unify(form)[0] == {"lon": [-4.0, 0.0], "lat": [50.0, 53.0], "res": 0.5, "regrid": "dis"}

    def test_a_method_that_is_not_one_is_bilinear(self):
        form = {"need": "yes", "method": "baseline", "baseline": "Fine run", "regrid": "best"}
        assert self.unify(form) == ({"baseline": "Fine run"}, {})


class TestGrids:
    def test_the_simulations_grids_are_looked_at(self, app, sims):
        shown = to_grids(app)
        assert app.view == "simcompare_grids"
        assert shown["grids"]["same"] is False
        assert set(shown["grids"]["extents"]) == {"Base run", "Fine run"}
        assert shown["grids"]["extents"]["Fine run"]["lat"] == [49.5, 53.5]
        # nothing is chosen for the user
        assert shown["unify_form"]["need"] == "" and shown["unify_form"]["method"] == ""

    def test_one_simulation_twice_is_on_the_same_grid(self, app, sims):
        to_sims(app)
        form = sims_form()
        form["rows"][1]["simdir"] = "base"
        assert post(app, "/api/simcompare_sims", {"form": form}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        assert post(app, "/api/simcompare_variables", {"rows": ROWS}) == (200, {"ok": True})
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
        grids = state(app)["simcompare"]["grids"]
        assert grids["same"] is True
        assert grids["extents"]["Base run"] == grids["extents"]["Fine run"]

    def test_the_model_file_is_cut_by_cdo_before_xarray_opens_it(self, tmp_path, sims, monkeypatch):
        # a model file can be many GB: the window loaded all of one, and was killed
        import glob

        import xarray as xr

        from oceanval import sim_unify

        path = sorted(glob.glob(str(tmp_path / "fine" / "**" / "*_grid_T.nc"), recursive=True))[0]
        with xr.open_dataset(path, decode_times=False) as data:
            lon, lat = sim_unify._lonlat(data)
        seen = []
        real = xr.open_dataset

        def watched(target, *args, **kwargs):
            seen.append((str(target), real(target, *args, **kwargs)))
            return seen[-1][1]

        monkeypatch.setattr(xr, "open_dataset", watched)
        found = sim_compare.grid_of(path, "thetao")
        assert np.allclose(found[0], lon) and np.allclose(found[1], lat)
        # with no variable named, every variable's first level and step
        assert np.allclose(sim_compare.grid_of(path)[1], lat)
        # the model's own file is opened for where its cells are, and none of its fields' values are read
        own = [data for target, data in seen if target.startswith(str(tmp_path))]
        assert len(own) < len(seen)
        assert not any(data.variables[name]._in_memory for data in own for name in data.data_vars if data[name].ndim > 2)
        assert sim_compare.grid_of(str(tmp_path / "nothing.nc"), "thetao") is None

    def test_the_window_reads_files_with_the_netcdf_lock_held(self, app, tmp_path, sims, monkeypatch):
        # netCDF-C/HDF5 is not thread-safe: two of the window's threads opening files at once
        # (the grids and the missing value's probe) crashed it with a segmentation fault
        from oceanval import analysis_app

        seen = opened(monkeypatch)
        probed = []
        real = analysis_app.missing_probe.probe
        monkeypatch.setattr(
            analysis_app.missing_probe, "probe", lambda *args, **kwargs: probed.append(real(*args, **kwargs))
        )
        to_options(app)
        wait_for(lambda: probed)
        assert any(opened_path.startswith(str(tmp_path)) for opened_path, _ in seen)
        assert all(held for _, held in seen), [opened_path for opened_path, held in seen if not held]

    def test_the_boxes_are_checked(self, app, sims):
        """Through the window once: the cases are TestUnifyForm's."""
        to_grids(app)
        status, reply = post(app, "/api/simcompare_grids", {"form": {"need": "yes", "method": "baseline"}})
        assert status == 400 and set(reply["errors"]) == {"baseline"}

    def test_no_is_an_answer_and_the_preview_and_maps_are_then_over(self, app, sims):
        to_options(app)
        assert app.view == "analyze_options" and app.sc_unify is None
        # the preview and the maps are for the grids step only
        assert post(app, "/api/simcompare_panel", {"number": 1})[0] == 409
        assert post(app, "/api/simcompare_generate", {"form": {"need": "yes", "method": "baseline", "baseline": "Fine run"}})[0] == 409

    def test_a_baseline_and_how_they_are_regridded(self, app, sims):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Fine run", "regrid": "nn"})
        assert app.sc_unify == {"baseline": "Fine run", "regrid": "nn"}

    def test_a_box(self, app, sims):
        box = {"need": "yes", "method": "box", "lon_min": "-4", "lon_max": "0", "lat_min": "50", "lat_max": "53", "res": "0.5"}
        to_options(app, box)
        assert app.sc_unify == {"lon": [-4.0, 0.0], "lat": [50.0, 53.0], "res": 0.5}

    def test_how_they_are_regridded(self, app, sims):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Fine run", "regrid": "nn"})
        assert app.sc_unify == {"baseline": "Fine run", "regrid": "nn"}

    def test_a_box_regridded(self, app, sims):
        box = {"need": "yes", "method": "box", "lon_min": "-4", "lon_max": "0", "lat_min": "50", "lat_max": "53",
               "res": "0.5", "regrid": "dis"}
        to_options(app, box)
        assert app.sc_unify == {"lon": [-4.0, 0.0], "lat": [50.0, 53.0], "res": 0.5, "regrid": "dis"}

    def test_a_method_that_is_not_one_is_bilinear(self, app, sims):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Fine run", "regrid": "best"})
        assert app.sc_unify == {"baseline": "Fine run"}

    def test_the_methods_and_what_is_drawn_of_each_simulation_are_sent(self, app, sims):
        shown = to_grids(app)
        assert list(shown["regrid_methods"]) == ["bil", "nn", "dis", "con"]
        # the first variable's first file, and the model variable read from it (the first of a sum)
        assert [field["variable"] for field in shown["grid_fields"]] == ["P1_Chl", "P1_Chl"]
        assert all(field["file"].endswith(".nc") for field in shown["grid_fields"])

    def test_each_simulation_is_drawn(self, app, sims):
        to_grids(app)
        status, reply = post(app, "/api/simcompare_panel", {"number": 2})
        assert status == 200 and reply["ok"], reply
        assert reply["variable"] == "P1_Chl" and reply["item"]
        assert post(app, "/api/simcompare_panel", {"number": 3})[0] == 400
        assert post(app, "/api/simcompare_panel", {"number": 0})[0] == 400

    def test_the_maps_are_of_the_second_time_step(self, app, sims, monkeypatch):
        """The second time step of each simulation, which the unified grid is made from too."""
        from oceanval import grid_align

        to_grids(app)
        files = app.sc_placed["Fine run"][0]["files"]
        reply = post(app, "/api/simcompare_panel", {"number": 2})[1]
        # a file a year of monthly output: the first file's second month
        assert reply["ok"] and (reply["file"], reply["step"]) == (os.path.basename(files[0]), 2)
        steps = []
        real = grid_align.field_for_cdo
        monkeypatch.setattr(grid_align, "field_for_cdo", lambda *args: steps.append(args[-1]) or real(*args))
        form = {"need": "yes", "method": "baseline", "baseline": "Fine run"}
        assert post(app, "/api/simcompare_generate", {"form": form})[1]["ok"]
        assert steps == [1, 1]

    def test_a_file_of_one_time_step_gives_the_next_files_first(self, app, tmp_path):
        """The simulation's second time step, wherever it is: a first file of one time is followed by the next's."""
        files = [str(tmp_path / "a.nc"), str(tmp_path / "b.nc")]
        counts = {files[0]: 1, files[1]: 1}

        class Times:
            def __init__(self, path, checks=False):
                self.times = [0] * counts[path]

        import oceanval.sim_compare_app as module

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(module.nc, "open_data", Times)
            assert app._sc_field_step(files) == (files[1], 0)
            # worked out once for each first file
            counts[files[0]] = 5
            assert app._sc_field_step(files) == (files[1], 0)
            # a simulation of one time step has only its first
            assert app._sc_field_step([files[1]]) == (files[1], 0)

    def test_the_unified_grid_is_a_preview_on_a_baseline(self, app, sims):
        to_grids(app)
        form = {"need": "yes", "method": "baseline", "baseline": "Fine run", "regrid": "nn"}
        status, reply = post(app, "/api/simcompare_generate", {"form": form})
        assert status == 200 and reply["ok"], reply
        assert 0 < reply["shared"] <= reply["total"] and reply["item"]
        # the grid of the baseline: the half degree one
        assert reply["total"] == len(B_LATS) * len(B_LONS)
        # a preview: nothing is chosen by it
        assert app.sc_unify is None and app.view == "simcompare_grids"

    def test_the_state_says_what_generating_is_doing(self, app, sims, monkeypatch):
        to_grids(app)
        assert state(app)["simcompare"]["stage"] is None
        entered, release = threading.Event(), threading.Event()
        real = sim_unify.crop_to
        said = []

        def held(ds, box):
            entered.set()
            assert release.wait(60)
            return real(ds, box)

        monkeypatch.setattr(sim_unify, "crop_to", held)
        progress = app._sc_progress
        monkeypatch.setattr(app, "_sc_progress", lambda *args: said.append(sim_unify.stage_text(*args)) or progress(*args))
        form = {"need": "yes", "method": "baseline", "baseline": "Fine run"}
        done = []
        thread = threading.Thread(target=lambda: done.append(post(app, "/api/simcompare_generate", {"form": form})))
        thread.start()
        try:
            assert entered.wait(60)
            assert state(app)["simcompare"]["stage"] == "Cropping Base run…"
        finally:
            release.set()
            thread.join(120)
        assert done[0][0] == 200 and done[0][1]["ok"], done
        # cropping, regridding and unifying, in that order, each said once
        assert said == ["Cropping Base run…", "Regridding Base run…", "Unifying the simulations…"]
        assert state(app)["simcompare"]["stage"] is None

    def test_the_unified_grid_is_a_preview_on_a_box(self, app, sims):
        to_grids(app)
        box = {"need": "yes", "method": "box", "lon_min": "-4", "lon_max": "0", "lat_min": "50", "lat_max": "53", "res": "0.5"}
        status, reply = post(app, "/api/simcompare_generate", {"form": box})
        assert status == 200 and reply["ok"], reply
        # nctoolkit's to_latlon has cells on both edges of the box
        assert reply["total"] == 9 * 7 and 0 < reply["shared"] <= reply["total"]

    def test_the_preview_needs_a_yes(self, app, sims):
        """Checked as Continue is (TestUnifyForm), and a No, which Continue takes, has nothing to preview."""
        to_grids(app)
        status, reply = post(app, "/api/simcompare_generate", {"form": {"need": "no"}})
        assert status == 400 and set(reply["errors"]) == {"need"}

    def test_back_keeps_the_boxes(self, app, sims):
        to_grids(app)
        assert post(app, "/api/back", {"form": {"need": "yes", "method": "box", "res": "0.25"}})[0] == 200
        assert app.view == "simcompare_files"
        assert state(app)["simcompare"]["unify_form"]["res"] == "0.25"


def write_mask(path):
    """A mask on the usual grid, 1 from longitude -2 eastwards."""
    import xarray as xr

    from simulations import ANALYSIS_LATS, ANALYSIS_LONS

    lon, lat = np.array(ANALYSIS_LONS), np.array(ANALYSIS_LATS)
    values = np.where(lon[None, :] >= -2.0, 1.0, 0.0) * np.ones((lat.size, 1))
    coords = {
        "lat": ("lat", lat, {"units": "degrees_north", "standard_name": "latitude"}),
        "lon": ("lon", lon, {"units": "degrees_east", "standard_name": "longitude"}),
    }
    xr.DataArray(values.astype("f4"), coords=coords, dims=("lat", "lon"), name="wanted").to_dataset().to_netcdf(path)
    return str(path)


class TestDomainMask:
    """The grids step's question: No to start, a file for Yes, checked and drawn as validate's is, and written
    into the script (checked on TestMissingValues' run with a mask)."""

    def test_no_to_start_and_a_file_typed_with_no_is_not_used(self, app, sims, tmp_path):
        shown = to_grids(app)
        assert shown["unify_form"]["domain_mask"] == "no" and shown["unify_form"]["domain_mask_path"] == ""
        form = {"need": "no", "domain_mask": "no", "domain_mask_path": write_mask(tmp_path / "mask.nc")}
        assert post(app, "/api/simcompare_grids", {"form": form}) == (200, {"ok": True})
        assert app.sc_domain_mask is None

    def test_the_file_is_checked_when_the_step_is_left(self, app, sims, tmp_path):
        # a relative path is from the directory worked in, and the mask goes with a unified grid
        write_mask(tmp_path / "mask.nc")
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Fine run", "domain_mask": "yes", "domain_mask_path": "mask.nc"})
        assert app.view == "analyze_options"
        assert app.sc_unify == {"baseline": "Fine run"} and app.sc_domain_mask == str(tmp_path / "mask.nc")

    def test_yes_needs_a_file(self, app, sims):
        """The window's wiring of app.check_domain_mask; "There is no file there." is in the map's test below."""
        to_grids(app)
        form = {"need": "no", "domain_mask": "yes", "domain_mask_path": ""}
        status, reply = post(app, "/api/simcompare_grids", {"form": form})
        assert status == 400 and list(reply["errors"]) == ["domain_mask_path"]
        assert reply["errors"]["domain_mask_path"].startswith("Give the path")
        assert app.view == "simcompare_grids"

    def test_the_map_is_drawn_on_the_grids_step_only(self, app, sims, tmp_path):
        mask = write_mask(tmp_path / "mask.nc")
        assert post(app, "/api/domain_mask", {"path": mask})[0] == 409
        to_grids(app)
        status, reply = post(app, "/api/domain_mask", {"path": mask})
        assert status == 200 and reply["ok"], reply
        assert (reply["kept"], reply["total"]) == (12, 20) and reply["item"]["doc"]
        assert post(app, "/api/domain_mask", {"path": "nothing.nc"}) == (
            200, {"ok": False, "error": "There is no file there."})
        assert post(app, "/api/simcompare_grids", {"form": {"need": "no"}}) == (200, {"ok": True})
        assert post(app, "/api/domain_mask", {"path": mask})[0] == 409

    def test_back_keeps_the_boxes(self, app, sims, tmp_path):
        mask = write_mask(tmp_path / "mask.nc")
        to_grids(app)
        form = {"need": "no", "domain_mask": "yes", "domain_mask_path": mask}
        assert post(app, "/api/back", {"form": form})[0] == 200
        shown = state(app)["simcompare"]["unify_form"]
        assert (shown["domain_mask"], shown["domain_mask_path"]) == ("yes", mask)

    def test_the_form_is_cleaned(self):
        clean = sim_compare_forms.clean_unify({"domain_mask": "YES", "domain_mask_path": "  Mask.nc "})
        assert clean["domain_mask"] == "yes" and clean["domain_mask_path"] == "Mask.nc"
        assert sim_compare_forms.clean_unify({"domain_mask": "maybe"})["domain_mask"] == "no"


CLIMATOLOGY = {
    "rows": {
        "Chlorophyll": {"use": True, "start": "2013", "end": "2014", "surface": True},
        "Temperature": {"use": True, "start": "2013", "end": "2014", "surface": True, "mean": True},
    },
    "thickness": "e3t",
}


class TestOptionsAndRun:
    def test_the_options_are_for_the_variables_as_they_are_in_all(self, app, sims):
        shown = to_options(app)
        assert [row["name"] for row in shown["placed"]] == ["Chlorophyll", "Temperature"]
        assert shown["placed"][1]["years"] == [2013, 2014]
        # the thickness is looked for among the model variables of all the simulations
        assert shown["picker"]["available"] == ["P1_Chl", "P2_Chl", "e3t", "thetao"]
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        # years the simulations do not all have are refused
        late = {"rows": {"Temperature": {"use": True, "start": "2013", "end": "2016", "surface": True}}}
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": late})[0] == 400

    def test_the_script_can_be_saved_without_the_times_of_the_checks(self, app, sims, runs):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Base run"})
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "2"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        assert post(app, "/api/analyze_save_script", OUTPUT) == (200, {"ok": True})
        script = os.path.join(app.cwd, "comparison.py")
        assert runs == [] and app.view == "script_saved"
        run = get_json(app, "/api/state")[1]["run"]
        assert run["script_saved"] is True and run["script"] == script
        call = ast.parse(open(script).read()).body[-1].value
        assert ast.unparse(call.func) == "oceanval.compare_simulations"
        given = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        # the times the checks read are temporary, so they are not in a script kept for later
        assert all("times_index" not in sim for sim in given["simulations"])
        sim_compare.check_simulations(given["simulations"])

    def test_where_the_output_is_saved_is_checked_by_the_run(self, app, sims, runs):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Base run"})
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "2"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        # the boxes of the last page are not the first page's: it starts with them
        assert state(app)["analyze"]["output"] == {
            "out_dir": app.cwd, "out": "simulation_comparison.py", "out_typed": False, "replace_analysis": False}
        status, reply = post(app, "/api/analyze_run", {"form": {"out_dir": "", "out": ""}})
        assert status == 400 and set(reply["errors"]) == {"out"} and runs == []
        os.makedirs(os.path.join(app.cwd, "somewhere"))
        status, reply = post(app, "/api/analyze_run", {"form": {"out_dir": "", "out": "somewhere"}})
        assert status == 400 and set(reply["errors"]) == {"out"}
        # what was sent is kept for the page, and the script goes where it says
        assert state(app)["analyze"]["output"] == {
            "out_dir": "", "out": "somewhere", "out_typed": False, "replace_analysis": False}
        assert post(app, "/api/analyze_save_script", {"form": {"out_dir": "", "out": "mine.py"}}) == (200, {"ok": True})
        assert os.path.exists(os.path.join(app.cwd, "mine.py"))

    def test_a_comparison_in_the_output_directory_has_to_be_ticked_to_be_replaced(self, app, sims, runs):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Base run"})
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "2"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        # an analysis there is not this run's to replace: only the empty script name is said
        os.makedirs(os.path.join(app.cwd, analysis.FOLDER))
        status, reply = post(app, "/api/analyze_run", {"form": {"out_dir": app.cwd, "out": ""}})
        assert status == 400 and set(reply["errors"]) == {"out"}
        os.makedirs(os.path.join(app.cwd, sim_compare.FOLDER))
        # which the user must tick to replace, having named the directory
        status, reply = post(app, "/api/analyze_run", {"form": {"out_dir": app.cwd, "out": "comparison.py"}})
        assert status == 400 and reply["errors"] == {"replace_analysis": ""} and runs == []
        status, reply = post(
            app, "/api/analyze_run", {"form": {"out_dir": "", "out": "comparison.py", "replace_analysis": True}}
        )
        assert status == 400 and reply["errors"] == {"out_dir": sim_compare_forms.NAME_THE_DIRECTORY}
        assert "a comparison" in sim_compare_forms.NAME_THE_DIRECTORY
        assert post(
            app, "/api/analyze_save_script", {"form": {"out_dir": app.cwd, "out": "mine.py", "replace_analysis": True}}
        ) == (200, {"ok": True})
        assert os.path.exists(os.path.join(app.cwd, "mine.py"))

    def test_back_goes_to_the_grids(self, app, sims):
        to_options(app)
        assert post(app, "/api/back")[0] == 200
        assert app.view == "simcompare_grids"

    def test_the_run_writes_the_script_and_runs_it(self, app, sims, runs):
        to_options(app, {"need": "yes", "method": "baseline", "baseline": "Base run"})
        assert post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY}) == (200, {"ok": True})
        assert post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "2"}})[0] == 200
        assert post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})[0] == 200
        assert post(app, "/api/analyze_run", OUTPUT) == (200, {"ok": True})
        script = os.path.join(app.cwd, "comparison.py")
        assert runs == [(["simcompare", script], "python comparison.py")]
        assert app.view == "running" and app.results_dir == app.cwd
        tree = ast.parse(open(script).read())
        call = tree.body[-1].value
        assert ast.unparse(call.func) == "oceanval.compare_simulations"
        given = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        assert [sim["name"] for sim in given["simulations"]] == ["Base run", "Fine run"]
        assert given["simulations"][0]["sim_dir"].endswith("base") and given["simulations"][0]["n_dirs_down"] == 1
        assert given["variables"] == {
            "Chlorophyll": {"Base run": "P1_Chl+P2_Chl", "Fine run": "P1_Chl+P2_Chl"},
            "Temperature": {"Base run": "thetao", "Fine run": "thetao"},
        }
        assert given["unify"] == {"baseline": "Base run"}
        assert given["climatology"]["Temperature"]["water_column"] == "mean"
        assert given["thickness"] == "e3t" and given["cores"] == 2 and given["figure_code"] is False
        for left_out in ("sim_dir", "n_dirs_down", "time_shift"):
            assert left_out not in given
        # the script is a valid call of the function
        sim_compare.check_simulations(given["simulations"])
        sim_compare.check_variables(given["variables"], ["Base run", "Fine run"])
        # the times the check of the dates read are kept for the run, though the check's folders are removed
        indexes = [sim["times_index"] for sim in given["simulations"]]
        assert len(set(indexes)) == 2 and all(os.path.isfile(path) for path in indexes)
        assert all(not path.startswith(app.cwd) for path in indexes)
        from oceanval.model_check import load_times_index

        for sim, path in zip(given["simulations"], indexes):
            files = [os.path.join(root, name) for root, _, names in os.walk(sim["sim_dir"]) for name in names if name.endswith(".nc")]
            assert set(load_times_index(path, files)) == set(files)
        # and are removed when the simulations change
        folder = app.sc_times_dir
        assert folder and os.path.isdir(folder)
        with app._lock:
            app._sc_forget_after_sims()
        assert not os.path.exists(folder) and app.sc_times_dir is None

    def test_the_report_is_served_from_its_own_folder(self, app, tmp_path):
        pages = tmp_path / sim_compare.FOLDER / sim_compare.REPORT / "_build" / "html" / "notebooks"
        os.makedirs(pages)
        (pages / "000_overview.html").write_text("<p>a comparison</p>")
        os.symlink(
            os.path.join(sim_compare.REPORT, "_build", "html", "notebooks", "000_overview.html"),
            tmp_path / sim_compare.FOLDER / sim_compare.REPORT_LINK,
        )
        app.action = "simcompare"
        app.results_dir = str(tmp_path)
        run = get_json(app, "/api/state")[1]["run"]
        assert run["report_exists"]
        assert run["report_href"].startswith(f"simcompare/{app.token}/")
        assert get(app, "/" + run["report_href"], token=None) == (200, "<p>a comparison</p>")
        assert get(app, "/simcompare/wrong/notebooks/000_overview.html")[0] == 403


class TestMissingValues:
    """What to treat as missing: a row for each simulation, or for All."""

    def run_with(self, app, rows, grids=None):
        to_options(app, grids)
        post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY})
        post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "1"}})
        post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})
        if rows is not None:
            post(app, "/api/analyze_option", {"kind": "missing", "form": {"rows": rows}})
        return post(app, "/api/analyze_run", OUTPUT)

    def given(self, app):
        call = ast.parse(open(os.path.join(app.cwd, "comparison.py")).read()).body[-1].value
        return {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}

    def test_each_simulation_is_looked_at_and_gets_its_own_row(self, app, sims, monkeypatch):
        from oceanval import analysis_app

        monkeypatch.setattr(
            analysis_app.missing_probe, "probe", lambda files, name: "1e+20" if "base" in files[0] else None
        )
        shown = to_options(app)
        wait_for(lambda: len(state(app)["analyze"]["missing_rows"]) == 2 or app.sc_missing_probed.keys() == {"Base run", "Fine run"})
        shown = state(app)["analyze"]
        assert shown["missing_targets"] == ["Base run", "Fine run"]
        by_name = {row["apply"]: row for row in shown["missing_auto"]}
        assert by_name["Base run"] == {"apply": "Base run", "from": "1e+20", "to": "1e+20", "source": "found"}
        assert [row["apply"] for row in shown["missing_rows"]] == [row["apply"] for row in shown["missing_auto"]]

    def test_a_row_starts_blank_with_nothing_found(self, app, sims, monkeypatch):
        from oceanval import analysis_app

        monkeypatch.setattr(analysis_app.missing_probe, "probe", lambda files, name: None)
        monkeypatch.setattr(app, "_sc_missing_auto", lambda: [])
        to_options(app)
        assert state(app)["analyze"]["missing_rows"] == [{"apply": "", "from": "", "to": ""}]

    def test_what_the_user_sets_is_not_replaced_by_what_is_found(self, app, sims, monkeypatch):
        from oceanval import analysis_app

        monkeypatch.setattr(analysis_app.missing_probe, "probe", lambda files, name: "-9")
        to_options(app)
        mine = [{"apply": "All", "from": "5", "to": ""}]
        assert post(app, "/api/analyze_option", {"kind": "missing", "form": {"rows": mine}}) == (200, {"ok": True})
        wait_for(lambda: len(app.sc_missing_probed) == 2)
        assert state(app)["analyze"]["missing_rows"] == mine

    def test_a_value_needs_something_to_apply_to_to_run(self, app, sims, runs):
        status, reply = self.run_with(app, [{"apply": "", "from": "0", "to": "0"}])
        assert status == 400 and runs == []
        assert reply["errors"]["missing"]["rows"] == {"0": {"apply": "Choose what this applies to."}}

    def test_while_the_boxes_are_filled_in_only_numbers_and_repeats_are_errors(self, app, sims):
        to_options(app)
        rows = [{"apply": "", "from": "0", "to": ""}, {"apply": "Fine run", "from": "", "to": ""}]
        assert post(app, "/api/analyze_option", {"kind": "missing", "form": {"rows": rows}}) == (200, {"ok": True})
        rows = [{"apply": "Fine run", "from": "x", "to": ""}, {"apply": "Fine run", "from": "1", "to": ""}]
        status, reply = post(app, "/api/analyze_option", {"kind": "missing", "form": {"rows": rows}})
        assert status == 400
        assert set(reply["errors"]["rows"]) == {"0", "1"} and "missing_from" in reply["errors"]["rows"]["0"]

    def test_each_simulation_has_its_own_value_in_the_script(self, app, sims, runs, tmp_path):
        rows = [
            {"apply": "All", "from": "-9", "to": ""},
            {"apply": "Fine run", "from": "0", "to": "1"},
            {"apply": "", "from": "", "to": ""},
        ]
        # with a domain mask too, which the script then has
        mask = write_mask(tmp_path / "mask.nc")
        grids = {"need": "no", "domain_mask": "yes", "domain_mask_path": mask}
        assert self.run_with(app, rows, grids) == (200, {"ok": True})
        given = self.given(app)
        assert given["domain_mask"] == mask
        assert given["as_missing"] == -9.0
        base, fine = given["simulations"]
        assert "as_missing" not in base and fine["as_missing"] == [0.0, 1.0]
        checked = sim_compare.check_simulations(given["simulations"], as_missing=given["as_missing"])
        assert [sim["as_missing"] for sim in checked] == [-9.0, [0.0, 1.0]]

    def test_no_row_means_no_missing_value(self, app, sims, runs):
        assert self.run_with(app, [{"apply": "", "from": "", "to": ""}]) == (200, {"ok": True})
        given = self.given(app)
        assert "as_missing" not in given and all("as_missing" not in sim for sim in given["simulations"])
        # and without unify (no to the grids step) there is no unify, nor a domain mask
        assert "unify" not in given and "domain_mask" not in given


class TestPhenology:
    """Phenology needs daily output in every simulation."""

    @staticmethod
    def write(tmp_path, base_daily, fine_daily):
        write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=base_daily)
        write_analysis_simulation(
            str(tmp_path / "fine"), years=(2013, 2014), daily=fine_daily, trend=1.0, lats=B_LATS, lons=B_LONS
        )

    def test_it_can_be_chosen_and_run_when_all_are_daily(self, app, tmp_path, runs):
        self.write(tmp_path, True, True)
        shown = to_options(app)
        assert [(row["time_res"], row["time_res_by_sim"]) for row in shown["placed"]] == [
            ("1d", {"Base run": "1d", "Fine run": "1d"})
        ] * 2
        phenology = {"rows": {"Chlorophyll": {"use": True, "start": "2013", "end": "2014"}}}
        assert post(app, "/api/analyze_option", {"kind": "phenology", "form": phenology}) == (200, {"ok": True})
        post(app, "/api/analyze_option", {"kind": "cores", "form": {"cores": "1"}})
        post(app, "/api/analyze_option", {"kind": "figure_code", "form": {"choice": "no"}})
        assert post(app, "/api/analyze_run", OUTPUT) == (200, {"ok": True})
        call = ast.parse(open(os.path.join(app.cwd, "comparison.py")).read()).body[-1].value
        given = {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}
        assert given["phenology"] == {"Chlorophyll": {"start": 2013, "end": 2014}}

    def test_one_simulation_that_is_not_daily_is_named(self, app, tmp_path):
        self.write(tmp_path, True, False)
        shown = to_options(app)
        assert shown["placed"][0]["time_res"] == "monthly"
        assert shown["placed"][0]["time_res_by_sim"] == {"Base run": "1d", "Fine run": "monthly"}
        phenology = {"rows": {"Chlorophyll": {"use": True, "start": "2013", "end": "2014"}}}
        status, reply = post(app, "/api/analyze_option", {"kind": "phenology", "form": phenology})
        assert status == 400 and "not daily" in str(reply)


def test_phenology_is_ticked_in_a_browser(browser, tmp_path):
    for name, daily, kwargs in (("base", True, {}), ("fine", True, dict(trend=1.0, lats=B_LATS, lons=B_LONS))):
        write_analysis_simulation(str(tmp_path / name), years=(2013, 2014), daily=daily, **kwargs)
    app = App(cwd=str(tmp_path))
    url = app.start()
    errors = []
    try:
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        for number, (name, folder) in enumerate((("Base run", "base"), ("Fine run", "fine")), 1):
            page.fill(f"#sc-name_{number}", name)
            page.fill(f"#sc-dir_{number}", folder)
            page.fill(f"#sc-ndown_{number}", "1")
        page.wait_for_function("() => !document.querySelector('#sc-continue').disabled")
        page.click("#sc-continue")
        page.wait_for_selector("#scv-main:not([hidden])", timeout=60000)
        cells = page.locator("#scv-rows > tr").first.locator("input.s-input")
        for cell, text in zip((cells.nth(0), cells.nth(1), cells.nth(2)), ("Chlorophyll", "P1_Chl+P2_Chl", "P1_Chl+P2_Chl")):
            cell.fill(text)
        page.wait_for_function("() => !document.querySelector('#scv-continue').disabled")
        page.click("#scv-continue")
        page.wait_for_selector("#view-simcompare-files:not([hidden])")
        page.wait_for_function("() => !document.querySelector('#scf-continue').disabled", timeout=60000)
        page.click("#scf-continue")
        page.wait_for_selector("#view-simcompare-grids:not([hidden])")
        page.check("#scg-need-no")
        page.click("#scg-continue")
        page.wait_for_selector("#view-analyze-options:not([hidden])")
        past_model_page(page)
        page.click("#ao-phenology")
        page.wait_for_selector("#phen-dialog:not([hidden])")
        tick = page.locator("#phen-body input.tick").first
        assert tick.is_enabled()
        tick.check()
        # the years are asked for, not assumed
        years = page.locator("#phen-body input.is-year")
        years.nth(0).fill("2013")
        years.nth(1).fill("2014")
        page.wait_for_function("() => !document.querySelector('#phen-confirm').disabled")
        page.click("#phen-confirm")
        page.wait_for_selector("#phen-dialog", state="hidden")
        # the tile says what was chosen once the window has it
        page.wait_for_selector("#ao-phenology.is-chosen")
        assert "Chlorophyll" in page.inner_text("#ao-phenology-text")
        page.click("#ao-continue")
        page.wait_for_selector("#ao-page-2:not([hidden])")
        assert page.is_hidden("#title")
        assert page.is_disabled("#ao-next")
        page.select_option("#ao-cores", "1")
        page.check("#ao-code-no")
        page.click("#ao-next")
        page.wait_for_selector("#ao-page-3:not([hidden])")
        # where the comparison is saved is asked last, for it, and has no tick to replace anything
        assert page.is_hidden("#title")
        assert page.inner_text("#ao-save-lede") == "Choose where to save the comparison"
        assert page.input_value("#ao-out") == "simulation_comparison.py" and page.is_hidden("#ao-row-replace")
        assert page.inner_text("#ao-run") == "Run the comparison"
        assert page.inner_text("#ao-save") == "Save Python script to run later"
        assert errors == []
    finally:
        app.close()


def test_the_child_runs_a_comparison_script(tmp_path, monkeypatch):
    import sys

    from oceanval import app_child

    script = tmp_path / "script.py"
    script.write_text("print('ran the comparison')\n")
    monkeypatch.setattr(sys, "argv", ["x"])
    app_child.main(["simcompare", str(script)])


def test_a_simulation_row_says_it_is_finding_files_until_the_answer_is_in(browser, tmp_path):
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    app = App(cwd=str(tmp_path))
    url = app.start()
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    try:
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        held = []
        page.route("**/api/probe*", lambda route: held.append(route))
        page.fill("#sc-dir_1", "base")
        page.fill("#sc-ndown_1", "1")
        assert "Finding files" in page.inner_text("#sc-m-1")
        assert page.is_visible("#sc-m-1 .identify__spinner")
        for _ in range(50):
            if held:
                break
            page.wait_for_timeout(100)
        assert held
        for route in held:
            route.continue_()
        page.unroute("**/api/probe*")
        page.wait_for_function("() => document.querySelector('#sc-m-1').innerText.includes('netCDF files')")
        assert "Finding files" not in page.inner_text("#sc-m-1")
        assert page.locator("#sc-m-1 .identify__spinner").count() == 0
    finally:
        page.close()
        app.close()


def test_a_simulation_row_fills_in_the_directories_down_from_the_layout(browser, tmp_path):
    write_folders(tmp_path / "months", "YYYY/MM")
    write_folders(tmp_path / "flat", "flat")
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    app = App(cwd=str(tmp_path))
    url = app.start()
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    try:
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        page.fill("#sc-dir_1", "months")
        page.wait_for_function("document.querySelector('#sc-ndown_1').value === '2'")
        box = page.locator("#sc-ndown_1")
        assert box.evaluate("node => node.classList.contains('is-detected')")
        assert box.evaluate("node => getComputedStyle(node).fontWeight") == "700"
        assert "Folder structure was identified" not in page.inner_text("#sc-m-1")
        page.fill("#sc-dir_2", "flat")
        page.wait_for_function("document.querySelector('#sc-ndown_2').value === '0'")
        # typing over it makes it the user's, and the suggestion goes
        page.fill("#sc-ndown_1", "1")
        assert not page.locator("#sc-ndown_1").evaluate("node => node.classList.contains('is-detected')")
        # a directory without the layout empties what OceanVal filled in
        page.fill("#sc-dir_2", "base")
        page.wait_for_function("document.querySelector('#sc-ndown_2').value === ''")
    finally:
        app.close()


def set_words(page, store, text):
    """Sets a file filter's words as typing them into its list would: the
    store is a hidden input, so it is written and its input event fired."""
    page.evaluate(
        "([id, value]) => { const node = document.getElementById(id); node.value = value;"
        " node.dispatchEvent(new Event('input', { bubbles: true })); }",
        [store.lstrip("#"), text],
    )


def test_a_simulation_row_starts_skipping_nothing(browser, tmp_path):
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    app = App(cwd=str(tmp_path))
    url = app.start()
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    amber = lambda n: page.locator(f"#sc-exclude_{n}").evaluate("node => node.classList.contains('is-detected')")
    try:
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        # every row starts with restart and spinup skipped, and an unused row is not a simulation to name
        assert [page.input_value(f"#sc-exclude_{n}") for n in (1, 2)] == ["restart spinup", "restart spinup"]
        assert not amber(1) and not amber(2)
        assert page.is_hidden("#sc-row-3")
        assert "skipped" not in page.inner_text("#sc-m-1")
        assert "Give this simulation a name" not in page.inner_text("#sc-m-1")
        page.fill("#sc-dir_1", "base")
        page.wait_for_function("document.querySelector('#sc-m-1').innerText.includes('Folder structure') || true")
        assert "skipped" not in page.inner_text("#sc-m-1")
        # a row added starts the same way
        page.click("#sc-add")
        assert page.input_value("#sc-exclude_3") == "restart spinup" and not amber(3)
        # changing it: the filters are always shown, not behind an expander (the user's rule, 2026-11-06)
        assert page.locator("#sc-row-1 details, #sc-row-1 summary").count() == 0
        assert page.is_visible("#sc-exclude_1-add") and page.is_visible("#sc-require_1-add")
        # the words are typed and added with Enter, and an x removes them
        # (the word lists are redrawn when they notice the box changed, every 0.3 s)
        page.wait_for_selector("#sc-row-1 .word-list__word")
        assert page.locator("#sc-row-1 .word-list__word").all_inner_texts() == ["restart", "spinup"]
        page.fill("#sc-exclude_1-add", "5d")
        page.press("#sc-exclude_1-add", "Enter")
        assert page.input_value("#sc-exclude_1") == "restart spinup 5d"
        page.click("#sc-row-1 .word-list__item:has-text('5d') .word-list__remove")
        assert page.input_value("#sc-exclude_1") == "restart spinup"
        set_words(page, "#sc-exclude_1", "restart 5d")
        assert not amber(1)
        assert "skipped" not in page.inner_text("#sc-m-1")
        set_words(page, "#sc-exclude_1", "")
        assert not amber(1)
    finally:
        app.close()


def test_comparing_simulations_in_a_browser(browser, tmp_path):
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    write_analysis_simulation(str(tmp_path / "fine"), years=(2013, 2014), daily=False, trend=1.0, lats=B_LATS, lons=B_LONS)
    app = App(cwd=str(tmp_path))
    url = app.start()
    errors = []
    try:
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        assert page.locator("#view-home .choice").count() == 6
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        # two simulations to start, a third can be added
        assert page.is_visible("#sc-row-2") and page.is_hidden("#sc-row-3")
        assert page.is_disabled("#sc-continue")
        page.fill("#sc-name_1", "Base run")
        page.fill("#sc-dir_1", "base")
        # the directories down can be picked from a list of 0 to 5, opened by the arrow in the box, or typed
        edge = page.locator("#sc-ndown_1").bounding_box()
        page.locator("#sc-ndown_1").click(position={"x": edge["width"] - 8, "y": edge["height"] / 2})
        options = page.locator("body > .year-list .combo__option")
        assert [text[0] for text in options.all_inner_texts()] == list("012345")
        options.nth(1).click()
        assert page.input_value("#sc-ndown_1") == "1"
        page.fill("#sc-name_2", "Fine run")
        page.fill("#sc-dir_2", "fine")
        page.fill("#sc-ndown_2", "1")
        page.wait_for_function("() => !document.querySelector('#sc-continue').disabled")
        page.wait_for_function("() => document.querySelector('#sc-m-1').innerText.includes('netCDF files')")
        page.click("#sc-add")
        assert page.is_visible("#sc-row-3")
        page.click("#sc-remove-3")
        assert page.is_hidden("#sc-row-3")
        page.click("#sc-continue")
        page.wait_for_selector("#scv-main:not([hidden])", timeout=60000)
        # one row, a model variable for each simulation
        assert page.locator("#scv-rows > tr").count() == 1
        cells = page.locator("#scv-rows > tr").first.locator("input.s-input")
        assert cells.count() == 3
        # each row has its + and × in one box: + adds a row directly below this one
        names = lambda: [page.locator("#scv-rows > tr").nth(n).locator("input.s-input").first.input_value()
                         for n in range(page.locator("#scv-rows > tr").count())]
        page.locator("#scv-rows > tr").first.locator("input.s-input").first.fill("A")
        page.locator("#scv-rows > tr").first.locator(".analyze-pill .analyze-add").click()
        assert names() == ["A", ""]
        page.locator("#scv-rows > tr").nth(1).locator("input.s-input").first.fill("B")
        page.locator("#scv-rows > tr").first.locator(".analyze-pill .analyze-add").click()
        assert names() == ["A", "", "B"]
        page.locator("#scv-rows > tr").nth(1).locator(".analyze-pill .analyze-remove").click()
        page.locator("#scv-rows > tr").last.locator(".analyze-pill .analyze-remove").click()
        assert names() == ["A"]
        # a lone row with something in it can be removed: a blank row takes its place, with a grey ×
        pill = page.locator("#scv-rows > tr").first.locator(".analyze-pill")
        assert pill.locator(".analyze-remove").is_enabled()
        pill.locator(".analyze-remove").click()
        assert names() == [""]
        assert pill.locator(".analyze-remove").is_disabled()
        assert pill.locator(".analyze-add").is_enabled()
        page.locator("#scv-rows > tr").first.locator("input.s-input").first.fill("C")
        assert page.locator("#scv-rows > tr").first.locator(".analyze-remove").is_enabled()
        pill.locator(".analyze-add").click()
        assert page.locator("#scv-rows > tr").first.locator(".analyze-remove").is_enabled()
        page.locator("#scv-rows > tr").first.locator(".analyze-remove").click()
        assert names() == [""]
        # a variable of a simulation entered with the name empty names it (bold, OceanVal's); it goes with the variable, and a
        # name the user has typed stays
        cells.nth(1).fill("P1_Chl")
        assert names()[0] != "" and "is-oceanval" in cells.nth(0).get_attribute("class")
        cells.nth(1).fill("")
        assert names() == [""] and "is-oceanval" not in cells.nth(0).get_attribute("class")
        cells.nth(0).fill("Mine")
        cells.nth(1).fill("P1_Chl")
        assert names() == ["Mine"]
        cells.nth(1).fill("")
        cells.nth(0).fill("")
        assert names() == [""]
        # a simulation's box lists its variables as it is typed in, with wildcards
        assert page.locator("details.vars").count() == 0
        cells.nth(1).fill("P*_Chl")
        assert page.evaluate("() => [...document.querySelectorAll('.vars__popover:not([hidden]) tbody tr:not([hidden])')].map((row) => row.cells[1].textContent)") == ["P1_Chl", "P2_Chl"]
        cells.nth(1).press("Escape")
        # the name box lists the names that match as it is typed, with the model variable each simulation holds
        cells.nth(0).fill("Temp")
        listed = page.locator(".vars__popover:not([hidden]) tbody tr:not([hidden])")
        assert listed.count() == 1 and listed.first.locator("td").first.inner_text() == "Temperature"
        assert "Base run: thetao" in listed.first.locator("td").nth(1).inner_text()
        cells.nth(0).press("Escape")
        # the search of a simulation's box survives a tick, so P2_Chl can be ticked after P1_Chl
        cells.nth(1).fill("chl")
        # the tick boxes are clicked themselves: each shows ticked, and both rows are still there
        page.locator('.vars__popover:not([hidden]) button.vars__pm[data-name="P1_Chl"]').click()
        assert cells.nth(1).input_value() == "P1_Chl"
        assert page.evaluate("() => [...document.querySelectorAll('.vars__popover:not([hidden]) tbody tr:not([hidden])')].map((row) => row.cells[1].textContent)") == ["P1_Chl", "P2_Chl"]
        page.locator('.vars__popover:not([hidden]) button.vars__pm[data-name="P2_Chl"]').click()
        assert cells.nth(1).input_value() == "P1_Chl+P2_Chl"
        assert page.evaluate("() => [...document.querySelectorAll('.vars__popover:not([hidden]) tbody tr.is-picked .vars__pm')].map((box) => box.closest('tr').cells[1].textContent)") == ["P1_Chl", "P2_Chl"]
        cells.nth(1).press("Escape")
        cells.nth(0).fill("Temperature")
        cells.nth(1).fill("thetao")
        cells.nth(2).fill("thetao")
        page.wait_for_function("() => !document.querySelector('#scv-continue').disabled")
        page.click("#scv-continue")
        page.wait_for_selector("#view-simcompare-files:not([hidden])")
        page.wait_for_function("() => !document.querySelector('#scf-continue').disabled", timeout=60000)
        assert page.locator("#scf-sims .review").count() == 2
        page.click("#scf-continue")
        page.wait_for_selector("#view-simcompare-grids:not([hidden])")
        # nothing is chosen; the question must be answered
        assert page.is_disabled("#scg-continue")
        assert not page.is_checked("#scg-need-yes") and not page.is_checked("#scg-need-no")
        assert page.is_hidden("#scg-how")
        # the question is inside its box, not across the box's top edge
        legend_inside = """(box) => {
            const fieldset = document.querySelector(box);
            const legend = fieldset.querySelector('legend').getBoundingClientRect();
            const edge = fieldset.getBoundingClientRect();
            return legend.top >= edge.top + parseFloat(getComputedStyle(fieldset).paddingTop) - 1 && legend.bottom <= edge.bottom;
        }"""
        assert page.evaluate(legend_inside, "#scg-need-group")
        page.check("#scg-need-yes")
        page.wait_for_selector("#scg-how:not([hidden])")
        assert page.evaluate(legend_inside, "#scg-how .sc-choice")
        # the missing-in-all rule is said, whichever way they are put on one grid
        assert "missing in all of them" in page.inner_text("#scg-note")
        assert page.is_disabled("#scg-continue")
        page.check("#scg-method-baseline")
        assert page.is_visible("#scg-baseline") and page.is_hidden("#scg-box")
        page.select_option("#scg-baseline-select", "Base run")
        assert page.is_enabled("#scg-continue")
        # a baseline is the only choice: the lon/lat box option went (2026-11-11)
        assert page.locator("#scg-method-box").count() == 0
        page.click("#scg-continue")
        page.wait_for_selector("#view-analyze-options:not([hidden])")
        past_model_page(page)
        assert page.is_visible("#ao-compare-note")
        # the tiles are the first page; the run buttons are on the second, once something is chosen
        assert page.is_hidden("#title")
        assert page.is_disabled("#ao-continue")
        assert app.sc_unify == {"baseline": "Base run"}

        # a comparison already where it is to be saved must be ticked to be replaced
        os.makedirs(tmp_path / "old" / sim_compare.FOLDER)
        # an analysis there is not this run's to replace
        os.makedirs(tmp_path / "other" / analysis.FOLDER)
        for kind, form in (
            ("climatology", {"rows": {"Temperature": {"use": True, "start": "2013", "end": "2014", "surface": True}}}),
            ("cores", {"cores": "1"}), ("missing", {"rows": [{"apply": "All", "from": "0", "to": "0"}]}), ("figure_code", {"choice": "no"}),
        ):
            assert post(app, "/api/analyze_option", {"kind": kind, "form": form})[0] == 200
        page.wait_for_function("() => !document.querySelector('#ao-continue').disabled")
        page.click("#ao-continue")
        page.wait_for_function("() => !document.querySelector('#ao-next').disabled")
        page.click("#ao-next")
        page.wait_for_selector("#ao-page-3:not([hidden])")
        assert page.is_hidden("#ao-row-replace")
        page.fill("#ao-out_dir", "other")
        page.wait_for_function("() => document.querySelector('#ao-m-out_dir').textContent.includes('inside this directory')")
        assert page.is_hidden("#ao-row-replace")
        page.fill("#ao-out_dir", "old")
        page.wait_for_selector("#ao-row-replace:not([hidden])")
        assert page.text_content("#ao-row-replace") == (
            "Required: tick to replace the comparison files in this directory (oceanval_simulation_comparison), or you cannot continue")
        assert page.text_content("#ao-m-out_dir .group__line.is-warn") == (
            "There is a comparison here already, from an earlier run. It will be replaced: "
            "choose another directory to keep it, or tick below to replace it.")
        assert page.is_disabled("#ao-run") and page.is_disabled("#ao-save")
        page.check("#ao-replace_analysis")
        assert page.is_enabled("#ao-run") and page.is_enabled("#ao-save")
        # the tick was for that directory
        page.fill("#ao-out_dir", "old/")
        assert not page.is_checked("#ao-replace_analysis")
        assert page.is_disabled("#ao-run")

        # an empty box is the directory worked in, which must be named
        os.makedirs(tmp_path / sim_compare.FOLDER)
        page.fill("#ao-out_dir", "")
        page.wait_for_function("() => document.querySelector('#ao-m-out_dir').textContent.includes('a comparison in the directory')")
        assert page.is_disabled("#ao-run")
        assert errors == []
    finally:
        app.close()


class TestClosingTheBrowser:
    """At the options step, which Compare shares with Analyze, test_analysis_app's TestClosingTheBrowser."""

    def test_it_quits_while_the_simulations_are_read(self, app, sims, monkeypatch):
        app.page_timeout = 2
        release = threading.Event()
        monkeypatch.setattr(app, "_sc_read_streams", lambda *args, **kwargs: release.wait(30))
        to_sims(app)
        assert post(app, "/api/simcompare_sims", {"form": sims_form()}) == (200, {"ok": True})
        assert get_json(app, "/api/state", page="a")[0] == 200
        try:
            assert app.closed.wait(15)
            assert app.closed_reason == "The browser window was closed."
        finally:
            release.set()


def test_the_missing_values_are_set_for_each_simulation_in_a_browser(browser, app, sims, monkeypatch):
    from oceanval import analysis_app

    monkeypatch.setattr(
        analysis_app.missing_probe, "probe", lambda files, name: "1e+20" if "base" in files[0] else None
    )
    to_options(app)
    wait_for(lambda: set(app.sc_missing_probed) == {"Base run", "Fine run"})
    post(app, "/api/analyze_option", {"kind": "climatology", "form": CLIMATOLOGY})
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(app.url)
        page.wait_for_selector("#view-analyze-options:not([hidden])")
        past_model_page(page)
        page.wait_for_function("() => !document.querySelector('#ao-continue').disabled")
        page.click("#ao-continue")
        page.wait_for_selector("#ao-page-2:not([hidden])")
        # one table, not the single From-To of Analyze
        assert page.is_visible("#ao-missing-multi") and page.is_hidden("#ao-missing_from")
        rows = page.locator("#ao-missing-rows > tr")
        # the value found in the data of the first simulation is in its row, in amber, and says so
        assert page.locator("#ao-missing-rows select").first.input_value() == "Base run"
        assert page.locator("#ao-missing-rows input").first.input_value() == "1e+20"
        assert page.locator("#ao-missing-rows input").first.evaluate("node => node.classList.contains('is-found')")
        assert page.is_visible("#ao-missing-found")
        # the choices of Apply to: nothing, All and each simulation
        options = page.locator("#ao-missing-rows select").first.locator("option").all_inner_texts()
        assert options == ["", "All", "Base run", "Fine run"]
        # + adds a row below with Apply to empty; a value with nothing to apply to is red
        before = rows.count()
        rows.first.locator(".analyze-add").click()
        assert rows.count() == before + 1
        added = rows.nth(1)
        assert added.locator("select").input_value() == ""
        added.locator("input").first.fill("-9")
        assert added.locator("select").evaluate("node => node.classList.contains('is-required')")
        added.locator("select").select_option("All")
        assert not added.locator("select").evaluate("node => node.classList.contains('is-required')")
        # the choice reaches the server
        wait_for(lambda: {"apply": "All", "from": "-9", "to": ""} in app.sc_missing_rows)
        # a target twice is told
        added.locator("select").select_option("Base run")
        page.wait_for_function("() => document.querySelector('#ao-missing-msg').textContent.includes('already set')")
        # x removes a row, and on the only row it clears it
        rows.nth(1).locator(".analyze-remove").click()
        wait_for(lambda: len(app.sc_missing_rows) == 1)
        rows.first.locator(".analyze-remove").click()
        assert rows.count() == 1 and rows.first.locator("select").input_value() == ""
        assert rows.first.locator("input").first.input_value() == ""
        assert rows.first.locator(".analyze-remove").is_disabled()
        wait_for(lambda: app.sc_missing_rows == [{"apply": "", "from": "", "to": ""}])
        assert errors == []
    finally:
        page.close()


def test_the_grids_step_shows_each_simulation_and_a_preview_in_a_browser(browser, app, sims, monkeypatch):
    """Yes shows a map of each simulation and, after Generate unified grid, the
    cells they share on the grid chosen, none of which Continue waits for."""
    to_grids(app)
    # each stage of generating is held for a moment, as it may be over before the page is told of it
    said_progress = app._sc_progress
    monkeypatch.setattr(app, "_sc_progress", lambda *args: said_progress(*args) or time.sleep(0.8))
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        page.goto(app.url)
        page.wait_for_selector("#view-simcompare-grids:not([hidden])")
        # nothing is drawn, or asked of the files, until Yes
        assert page.locator("#scg-grid .ag-card").count() == 0
        page.check("#scg-need-no")
        assert page.locator("#scg-grid .ag-card").count() == 0
        page.check("#scg-need-yes")
        page.wait_for_selector("#scg-map-1.is-drawn", timeout=60000)
        page.wait_for_selector("#scg-map-2.is-drawn", timeout=60000)
        # a card for each simulation, then the unified grid, and no plus: the simulations are given
        assert page.locator("#scg-grid .ag-card").count() == 3
        assert page.locator("#scg-add, #ag-add").count() == 0
        assert "Base run" in page.text_content("#scg-title-1") and "Fine run" in page.text_content("#scg-title-2")
        assert page.text_content("#scg-card-1 .ag-card__line:nth-of-type(2)").strip() == "Variable: P1_Chl"
        # the choices, then Generate
        assert page.is_hidden("#scg-controls") and page.is_disabled("#scg-continue")
        page.check("#scg-method-baseline")
        assert page.is_visible("#scg-controls") and page.is_disabled("#scg-generate")
        page.select_option("#scg-baseline-select", "Fine run")
        page.wait_for_function("() => !document.getElementById('scg-generate').disabled")
        assert page.locator("#scg-regrid-select option").all_text_contents() == [
            "Bilinear (default)", "Nearest neighbour", "Distance-weighted", "Conservative"]
        page.select_option("#scg-regrid-select", "nn")
        # the spinner beside the text while it is generated, which may be over in a moment, so it is watched for,
        # with each thing said to be done
        page.evaluate("""(id) => { window.sawSpinner = []; new MutationObserver(() => {
            const busy = document.querySelector(`#${id} .ag-map__empty.is-busy`);
            if (busy && busy.querySelector('.identify__spinner') && !window.sawSpinner.includes(busy.textContent)) window.sawSpinner.push(busy.textContent); })
            .observe(document.getElementById(id), { childList: true, subtree: true }); }""", "scg-map-unified")
        page.click("#scg-generate")
        page.wait_for_selector("#scg-map-unified.is-drawn", timeout=60000)
        said = page.evaluate("() => window.sawSpinner")
        assert said[0] == "Putting the simulations on one grid…"
        assert said[1:] == ["Cropping Base run…", "Regridding Base run…", "Unifying the simulations…"]
        assert "have a value in every simulation" in page.text_content("#scg-unified-msg")
        # a change makes it out of date, but does not stop Continue
        page.select_option("#scg-regrid-select", "")
        assert "Generate unified grid again" in page.text_content("#scg-map-unified")
        assert page.is_enabled("#scg-continue")
        page.click("#scg-continue")
        page.wait_for_selector("#view-analyze-options:not([hidden])")
        past_model_page(page)
        assert app.sc_unify == {"baseline": "Fine run"}
        assert errors == []
    finally:
        page.close()


def test_the_domain_mask_is_asked_in_a_browser(browser, tmp_path):
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    write_analysis_simulation(str(tmp_path / "fine"), years=(2013, 2014), daily=False, trend=1.0, lats=B_LATS, lons=B_LONS)
    mask = write_mask(tmp_path / "mask.nc")
    app = App(cwd=str(tmp_path))
    url = app.start()
    errors = []
    try:
        to_grids(app)
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector("#view-simcompare-grids:not([hidden])")
        # No to start, with the file's box hidden
        assert page.is_checked("#scg-dm-no") and page.is_hidden("#scg-dm-detail")
        assert page.inner_text("#scg-dm-question") == "Do you want to mask part of the domain?"
        page.check("#scg-need-no")
        assert page.is_enabled("#scg-continue")
        # Yes needs a file that is a mask, which is drawn
        page.check("#scg-dm-yes")
        assert page.is_visible("#scg-dm-detail") and page.is_disabled("#scg-continue")
        assert "single variable and a single time step" in page.inner_text("#scg-dm-detail")
        page.fill("#scg-domain_mask_path", "nothing.nc")
        page.wait_for_function("() => document.querySelector('#scm-domain_mask_path').innerText.includes('There is no file there.')")
        assert page.is_disabled("#scg-continue")
        page.fill("#scg-domain_mask_path", mask)
        page.wait_for_function("() => document.querySelector('#scm-domain_mask_path').innerText.includes('12 of 20 cells will be matched up.')", timeout=60000)
        page.wait_for_selector("#dm-map-scg.is-drawn", timeout=60000)
        page.wait_for_function("() => !document.querySelector('#scg-continue').disabled", timeout=60000)
        page.click("#scg-continue")
        page.wait_for_selector("#view-analyze-options:not([hidden])")
        past_model_page(page)
        assert app.sc_domain_mask == mask
        assert not errors, errors
    finally:
        app.close()


class TestFVCOM:
    """Raw FVCOM output (oceanval.fvcom): compared on its mesh when every simulation is FVCOM, or, beside output
    on a grid, regridded to the grid the grids step chooses (oceanval.sim_fvcom). On its mesh no thickness is
    asked for."""

    @pytest.fixture
    def fvcom_sims(self, tmp_path):
        from viewer_simulations import fvcom_months

        months = ((2012, 1), (2012, 2), (2013, 1), (2013, 2))
        fvcom_months(str(tmp_path / "fa"), months)
        fvcom_months(str(tmp_path / "fb"), months, trend=2.0)
        return "fa", "fb"

    @staticmethod
    def form(first, second):
        return {
            "rows": [
                {"name": "Base run", "simdir": first, "ndown": "1", "exclude": "", "require": ""},
                {"name": "Fine run", "simdir": second, "ndown": "1", "exclude": "", "require": ""},
            ]
        }

    def to_variables(self, app, first, second):
        to_sims(app)
        assert post(app, "/api/simcompare_sims", {"form": self.form(first, second)}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())

    def to_grids(self, app, fvcom_sims):
        self.to_variables(app, *fvcom_sims)
        assert all(found["fvcom"] for found in app.sc_found.values())
        rows = [{"name": "Temperature", "models": {"Base run": "temp", "Fine run": "temp"}}]
        assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
        return state(app)["simcompare"]

    def test_the_grids_step_asks_nothing_and_keeps_the_mesh(self, app, fvcom_sims):
        """Meshes alone are not put on one grid in the window (the user's choice, 2026-12-15): there is no box to
        give and a mesh is no baseline, so the page does not ask, and whatever form comes, the mesh is kept."""
        shown = self.to_grids(app, fvcom_sims)
        assert app.view == "simcompare_grids"
        assert shown["fvcom"] == ["Base run", "Fine run"] and shown["mixed"] is False
        assert set(shown["grids"]["extents"]) == {"Base run", "Fine run"}
        box = {"need": "yes", "method": "box", "lon_min": "-6", "lon_max": "-3", "lat_min": "49", "lat_max": "52", "res": "0.1"}
        for form in ({"need": "no"}, {}, box, {"need": "yes", "method": "baseline", "baseline": "Base run"}):
            assert post(app, "/api/simcompare_grids", {"form": form}) == (200, {"ok": True}), form
            assert app.view == "analyze_options"
            assert app.sc_unify is None and app.sc_domain_mask is None
            # on the mesh: no thickness is asked for
            assert state(app)["analyze"]["fvcom"] is True
            # Back from the options goes to the grids
            assert post(app, "/api/back", {})[0] == 200
            assert app.view == "simcompare_grids"

    def test_a_mesh_is_drawn_and_there_is_no_unified_grid(self, app, fvcom_sims):
        self.to_grids(app, fvcom_sims)
        status, reply = post(app, "/api/simcompare_panel", {"number": 1})
        assert status == 200 and reply["ok"] is True and reply["item"] and reply["step"] >= 1
        box = {"need": "yes", "method": "box", "lon_min": "-6", "lon_max": "-3", "lat_min": "49", "lat_max": "52", "res": "0.5"}
        status, reply = post(app, "/api/simcompare_generate", {"form": box})
        assert status == 400 and "need" in reply["errors"]

    def test_the_page_does_not_ask_in_a_browser(self, app, fvcom_sims, browser):
        self.to_grids(app, fvcom_sims)
        errors = []
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        try:
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(app.url)
            page.wait_for_selector("#view-simcompare-grids:not([hidden])")
            # no Yes/No, a note that they are compared on their mesh, and Continue goes on with no unify
            assert page.is_hidden("#scg-need-group") and page.is_hidden("#scg-fvcom-note")
            assert page.is_hidden("#scg-lede") and page.is_hidden("#scg-no")
            assert page.inner_text("#scg-same") == "The simulations are FVCOM output, on one mesh of triangles, so they are compared on it, cell by cell."
            assert page.is_hidden("#scg-how")
            page.wait_for_function("() => !document.querySelector('#scg-continue').disabled")
            page.click("#scg-continue")
            page.wait_for_selector("#view-analyze-options:not([hidden])")
            past_model_page(page)
            assert app.sc_unify is None
            assert errors == []
        finally:
            page.close()

    def mixed_to_grids(self, app, mixed_simulations):
        fvcom_dir, _, grid_dir, _ = mixed_simulations
        to_sims(app)
        form = {
            "rows": [
                {"name": "Mesh", "simdir": fvcom_dir, "ndown": "1", "exclude": "", "require": ""},
                {"name": "Grid", "simdir": grid_dir, "ndown": "1", "exclude": "", "require": ""},
            ]
        }
        assert post(app, "/api/simcompare_sims", {"form": form}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        rows = [{"name": "Temperature", "models": {"Mesh": "temp", "Grid": "thetao"}}]
        assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
        # degrees_C and degC: said to be the same
        assert app.view == "simcompare_units"
        blank = {row["key"]: {"multiplier": "", "adder": ""} for row in app.sc_unit_rows}
        assert post(app, "/api/simcompare_units", {"conversions": blank, "confirmed": True}) == (200, {"ok": True})
        wait_for(lambda: app._sc_checks_done())
        assert post(app, "/api/simcompare_files") == (200, {"ok": True})
        wait_for(lambda: (app.sc_grids or {}).get("status") == "done")
        return state(app)["simcompare"]

    def test_with_other_output_the_grids_step_has_no_no(self, app, mixed_simulations):
        shown = self.mixed_to_grids(app, mixed_simulations)
        assert app.view == "simcompare_grids"
        assert shown["fvcom"] == ["Mesh"] and shown["mixed"] is True
        # no "no" is needed: the answer is yes whatever is sent, and the choice of grid is still asked
        status, reply = post(app, "/api/simcompare_grids", {"form": {"need": "no"}})
        assert status == 400 and "method" in reply["errors"]
        status, reply = post(app, "/api/simcompare_grids", {"form": {"need": "yes", "method": "baseline", "baseline": "Mesh"}})
        assert status == 400 and "FVCOM" in reply["errors"]["baseline"]

    def test_fvcom_is_compared_with_other_output_on_the_others_grid(self, app, mixed_simulations):
        self.mixed_to_grids(app, mixed_simulations)
        form = {"need": "no", "method": "baseline", "baseline": "Grid", "regrid": "nn"}
        assert post(app, "/api/simcompare_grids", {"form": form}) == (200, {"ok": True})
        assert app.view == "analyze_options" and app.sc_unify == {"baseline": "Grid", "regrid": "nn"}
        assert app.sc_domain_mask is None
        # FVCOM output regridded to a grid needs a thickness like any other output, from the one that is not FVCOM
        shown = state(app)["analyze"]
        assert shown["fvcom"] is False
        assert "e3t" in app.analyze_found["picker"]["available"] and "temp" not in app.analyze_found["picker"]["available"]
        assert post(app, "/api/back", {})[0] == 200
        assert app.view == "simcompare_grids"

    def test_with_other_output_the_mesh_is_drawn_and_previewed_on_the_baselines_grid(self, app, mixed_simulations):
        self.mixed_to_grids(app, mixed_simulations)
        status, reply = post(app, "/api/simcompare_panel", {"number": 1})
        assert status == 200 and reply["ok"] is True and reply["item"]
        status, reply = post(app, "/api/simcompare_panel", {"number": 2})
        assert status == 200 and reply["ok"] is True
        # no "need" is sent: the FVCOM output has to go on a grid
        form = {"method": "baseline", "baseline": "Grid", "regrid": "nn"}
        status, reply = post(app, "/api/simcompare_generate", {"form": form})
        assert status == 200 and reply["ok"] is True and reply["item"]
        assert 0 < reply["shared"] <= reply["total"]
        box = {"method": "box", "lon_min": "-6", "lon_max": "-3", "lat_min": "49", "lat_max": "52", "res": "0.25"}
        status, reply = post(app, "/api/simcompare_generate", {"form": box})
        assert status == 200 and reply["ok"] is True and 0 < reply["shared"] <= reply["total"]

    def test_with_other_output_a_box_can_be_chosen_too(self, app, mixed_simulations):
        self.mixed_to_grids(app, mixed_simulations)
        form = {"method": "box", "lon_min": "-6", "lon_max": "-3", "lat_min": "49", "lat_max": "52", "res": "0.25"}
        assert post(app, "/api/simcompare_grids", {"form": form}) == (200, {"ok": True})
        assert app.sc_unify == {"lon": [-6.0, -3.0], "lat": [49.0, 52.0], "res": 0.25}
        assert "e3t" in app.analyze_found["picker"]["available"]

    def test_fvcom_is_refused_with_other_output_only_as_the_mesh_requires(self, app, tmp_path, sims):
        # a mesh in metres has no longitudes and latitudes to regrid from
        from viewer_simulations import fvcom_simulation

        metres = fvcom_simulation(str(tmp_path / "metres"), cartesian=True)
        to_sims(app)
        form = {
            "rows": [
                {"name": "Base run", "simdir": "base", "ndown": "1", "exclude": "", "require": ""},
                {"name": "Fine run", "simdir": metres, "ndown": "0", "exclude": "", "require": ""},
            ]
        }
        assert post(app, "/api/simcompare_sims", {"form": form}) == (200, {"ok": True})
        wait_for(lambda: app._sc_all_read())
        rows = [{"name": "Temperature", "models": {"Base run": "thetao", "Fine run": "temp"}}]
        status, reply = post(app, "/api/simcompare_variables", {"rows": rows})
        assert status == 400 and "in metres" in reply["errors"]["rows"]
        assert app.view == "simcompare_variables"


def test_a_refusal_of_the_variables_stays_on_the_page(browser, tmp_path):
    """FVCOM on a mesh in metres cannot be regridded to another's grid: the reason is said under the table
    and stays there, as the buttons are redrawn."""
    from viewer_simulations import fvcom_simulation

    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    metres = fvcom_simulation(str(tmp_path / "metres"), cartesian=True)
    app = App(cwd=str(tmp_path))
    url = app.start()
    try:
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.goto(url)
        page.wait_for_selector("#view-home:not([hidden])")
        page.click("#home-analyze")
        page.click("#model-bgc")
        page.click("#menu-simcompare")
        page.wait_for_selector("#view-simcompare-sims:not([hidden])")
        page.fill("#sc-name_1", "Base run")
        page.fill("#sc-dir_1", "base")
        page.fill("#sc-ndown_1", "1")
        page.fill("#sc-name_2", "Mesh")
        page.fill("#sc-dir_2", metres)
        page.fill("#sc-ndown_2", "0")
        page.wait_for_function("() => document.querySelector('#sc-m-2').innerText.includes('netCDF files')")
        page.click("#sc-continue")
        page.wait_for_selector("#scv-main:not([hidden])", timeout=60000)
        cells = page.locator("#scv-rows > tr").first.locator("input.s-input")
        cells.nth(0).fill("Temperature")
        cells.nth(1).fill("thetao")
        cells.nth(2).fill("temp")
        cells.nth(2).press("Escape")
        page.wait_for_function("() => !document.querySelector('#scv-continue').disabled")
        page.click("#scv-continue")
        page.wait_for_function("() => document.querySelector('#scv-msg').textContent.includes('in metres')")
        page.wait_for_function("() => !document.querySelector('#scv-continue').disabled")
        assert "in metres" in page.inner_text("#scv-msg")
        # typing in a box takes it away
        cells.nth(2).fill("temp ")
        page.wait_for_function("() => document.querySelector('#scv-msg').textContent === ''")
        assert app.view == "simcompare_variables"
    finally:
        app.close()


def test_the_grids_page_with_fvcom_and_other_output(browser, tmp_path, mixed_simulations):
    """The FVCOM output must go to a grid, so there is no Yes/No: the baseline is the first simulation on
    a grid, the mesh is not offered as one, and there is no preview, mask or FVCOM map."""
    app = App(cwd=str(tmp_path))
    url = app.start()
    try:
        TestFVCOM().mixed_to_grids(app, mixed_simulations)
        page = browser.new_page(viewport={"width": 1280, "height": 1000})
        page.goto(url)
        page.wait_for_selector("#view-simcompare-grids:not([hidden])", timeout=60000)
        page.wait_for_function("() => document.querySelector('#scg-how') && !document.querySelector('#scg-how').hidden")
        assert page.is_hidden("#scg-need-group")
        assert page.is_checked("#scg-method-baseline")
        assert page.eval_on_selector_all("#scg-baseline-select option", "(options) => options.map((o) => o.value)") == ["", "Grid"]
        assert page.input_value("#scg-baseline-select") == "Grid"
        assert page.is_visible("#scg-fvcom-note")
        assert page.is_visible("#scg-generate") and page.is_hidden("#scg-dm-group")
        assert "regrid" in page.inner_text("#scg-same")
        # the mesh is drawn, like the other simulation
        page.wait_for_function("() => document.querySelector('#scg-map-1').classList.contains('is-drawn')", timeout=60000)
        page.wait_for_function("() => document.querySelector('#scg-map-2').classList.contains('is-drawn')", timeout=60000)
        assert "not drawn" not in page.inner_text("#scg-card-1")
        # and the unified grid can be generated
        page.wait_for_function("() => !document.querySelector('#scg-generate').disabled")
        page.click("#scg-generate")
        page.wait_for_function("() => document.querySelector('#scg-map-unified').classList.contains('is-drawn')", timeout=120000)
        assert "have a value in every simulation" in page.inner_text("#scg-unified-msg")
        # Continue is allowed as it stands
        page.wait_for_function("() => !document.querySelector('#scg-continue').disabled")
        page.click("#scg-continue")
        page.wait_for_function("() => !document.querySelector('#view-analyze-options').hidden", timeout=60000)
        assert app.sc_unify == {"baseline": "Grid"}
    finally:
        app.close()


def open_compare_variables(browser, tmp_path, exclude_second=""):
    """The Compare variables page of two simulations, in a browser: (page, app)."""
    write_analysis_simulation(str(tmp_path / "base"), years=(2013, 2014), daily=False)
    write_analysis_simulation(str(tmp_path / "fine"), years=(2013, 2014), daily=False)
    app = App(cwd=str(tmp_path))
    url = app.start()
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    page.goto(url)
    page.click("#home-analyze")
    page.click("#model-bgc")
    page.click("#menu-simcompare")
    page.wait_for_selector("#view-simcompare-sims:not([hidden])")
    for number, (name, folder) in enumerate([("Base run", "base"), ("Fine run", "fine")], start=1):
        page.fill(f"#sc-name_{number}", name)
        page.fill(f"#sc-dir_{number}", folder)
        page.fill(f"#sc-ndown_{number}", "1")
    if exclude_second:
        set_words(page, "#sc-exclude_2", exclude_second)
    page.wait_for_function("() => document.querySelector('#sc-m-2').innerText.includes('netCDF files')")
    page.wait_for_function("() => !document.querySelector('#sc-continue').disabled")
    page.click("#sc-continue")
    page.wait_for_selector("#scv-main:not([hidden])", timeout=60000)
    return page, app


def add_every_compare_variable(page):
    page.click("#scv-add-multiple")
    page.wait_for_selector("#multi-dialog:not([hidden])")
    for cell in page.locator("#multi-grid .multi-cell:not([disabled])").all():
        cell.click()
    page.click("#multi-confirm")


def compare_rows(page):
    """[(name, [model variable in each simulation])] of the rows of the page."""
    return page.evaluate(
        """() => [...document.querySelectorAll('#scv-rows > tr')].map((row) => {
            const boxes = [...row.querySelectorAll('input.s-input')];
            return [boxes[0].value, boxes.slice(1).map((box) => box.value)];
        })"""
    )


def test_add_multiple_variables_in_compare_fills_the_other_simulations(browser, tmp_path):
    page, app = open_compare_variables(browser, tmp_path)
    try:
        picker = state(app)["simcompare"]["sims"][0]["picker"]
        # the button names the first simulation and starts under its variable boxes
        assert page.inner_text("#scv-add-multiple") == "Add multiple variables from Base run"
        button = page.locator("#scv-add-multiple").bounding_box()
        box = page.locator("#scv-rows > tr").first.locator("input.s-input").nth(1).bounding_box()
        assert abs(button["x"] - box["x"]) <= 3
        add_every_compare_variable(page)
        rows = compare_rows(page)
        assert sorted(row[1][0] for row in rows) == sorted(picker["available"])
        # the same variables are in the second simulation, so its boxes are filled, in red and bold
        assert all(row[1][0] == row[1][1] for row in rows)
        assert page.locator("#scv-rows > tr:first-child input.s-input").nth(2).evaluate("(box) => box.classList.contains('is-oceanval')")
        # the name is the first simulation's long_name where it has one
        for name, (variable, _) in rows:
            assert name.startswith(picker["long_names"].get(variable) or variable)
        # nothing is left to fill, so the page can go on; those already held cannot be added again
        page.wait_for_function("() => !document.querySelector('#scv-continue').disabled")
        page.click("#scv-add-multiple")
        page.wait_for_selector("#multi-dialog:not([hidden])")
        assert page.locator("#multi-grid .multi-cell:not([disabled])").count() == 0
        page.click("#multi-cancel")
    finally:
        page.close()
        app.close()


def test_add_multiple_variables_in_compare_leaves_missing_ones_blank(browser, tmp_path):
    page, app = open_compare_variables(browser, tmp_path, exclude_second="ptrc_T")
    try:
        assert not any(name.startswith("P") for name in state(app)["simcompare"]["sims"][1]["picker"]["available"])
        add_every_compare_variable(page)
        rows = {row[1][0]: row[1][1] for row in compare_rows(page)}
        assert rows["thetao"] == "thetao"
        assert rows["P1_Chl"] == "" and rows["P2_Chl"] == ""
        # the blank boxes are flagged and the page cannot go on until they are filled
        assert page.is_disabled("#scv-continue")
        assert "Give the model variable" in page.inner_text("#scv-rows")
    finally:
        page.close()
        app.close()


def test_a_formula_is_flagged_on_the_units_step_in_a_browser(browser, tmp_path, sims):
    """A formula's units cannot be told (see oceanval.model_expr): its row of the units step is
    amber, tagged Formula, says what it is based on, and the page says why it is there."""
    app = App(cwd=str(tmp_path))
    url = app.start()
    errors = []
    try:
        to_variables(app)
        rows = [
            {"name": "Chlorophyll", "models": {"Base run": "P1_Chl+P2_Chl", "Fine run": "P1_Chl+2*P2_Chl"}},
            {"name": "Temperature", "models": {"Base run": "thetao", "Fine run": "thetao"}},
        ]
        assert post(app, "/api/simcompare_variables", {"rows": rows}) == (200, {"ok": True})
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(url)
        page.wait_for_selector("tr.is-formula[data-units-row]")
        row = page.locator("tr.is-formula[data-units-row]")
        assert "FORMULA" in row.inner_text().upper() and "Expression based on P1_Chl, P2_Chl" in row.inner_text()
        assert "This is a formula, not a simple sum (P1_Chl+2*P2_Chl)" in page.locator("tr.units__check.is-formula").inner_text()
        assert page.locator("#scu-lede").inner_text().startswith("Fine run gives a variable as a formula")
        # its units are only assumed, so its boxes are outlined in red until a number is typed in them
        needed = "tr.is-formula[data-units-row] input.is-needed"
        page.wait_for_function(f"document.querySelectorAll('{needed}').length === 2")
        assert row.locator("input").first.evaluate("n => getComputedStyle(n).borderTopWidth") == "4px"
        row.locator("input").first.fill("1")
        page.wait_for_function(f"document.querySelectorAll('{needed}').length === 1")
        row.locator("input").nth(1).fill("0")
        page.wait_for_function(f"document.querySelectorAll('{needed}').length === 0")
        row.locator("input").first.fill("")
        page.wait_for_function(f"document.querySelectorAll('{needed}').length === 1")
        assert errors == []
    finally:
        app.close()
