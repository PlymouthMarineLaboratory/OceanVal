"""The oceanval window's Simulation monitor steps (see oceanval.monitor_app): the
landing page's tile, the simulation, the variables and the files each is read
from, the last page's boxes, the script, the run and what it tells the window."""

import ast
import os

import pytest

from oceanval import app as app_module
from oceanval import history_forms, missing_probe, sim_monitor, user_cache
from oceanval.app import App
from test_app import get, get_json, leftover_dir, post, wait_for  # noqa: F401 (leftover_dir is autouse)
from test_monitor import add_month

MONTHLY = "model_1m_**_**_grid_T.nc"
DAILY = "model_1d_**_**_grid_T.nc"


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
def sim(tmp_path):
    """A run that has written January to April 2000: a monthly-mean file and a file of days for each."""
    for month in (1, 2, 3, 4):
        add_month(str(tmp_path / "sim"), 2000, month)
    return "sim"


@pytest.fixture
def no_probe(monkeypatch):
    """The model's data holds no value that looks like its missing value."""
    monkeypatch.setattr(missing_probe, "probe", lambda files, name: None)


@pytest.fixture
def oceanvalcache(tmp_path, monkeypatch):
    """A cache file of the test's own, so the history is empty to start."""
    monkeypatch.setenv("OCEANVALCACHE", str(tmp_path / "oceanvalcache"))


def state(app):
    return get_json(app, "/api/state")[1]


def monitor(app):
    return state(app)["monitor"]


def to_setup(app):
    assert post(app, "/api/choose", {"action": "monitor"}) == (200, {"ok": True})
    return state(app)


def to_variables(app, simdir="sim"):
    to_setup(app)
    form = dict(app.analyze_setup_form, simdir=simdir, ndown="2")
    assert post(app, "/api/setup", {"form": form}) == (200, {"ok": True})
    # the page's state is what asks for the time resolution of each set of files
    wait_for(lambda: monitor(app)["rows"] is not None or monitor(app)["found"]["status"] == "failed")
    return monitor(app)


ROWS = [
    {"name": "Temperature", "model_variable": "votemper", "files": ""},
    {"name": "Both", "model_variable": "votemper+vosaline", "files": DAILY},
]


def to_bounds(app, rows=ROWS):
    to_variables(app)
    assert post(app, "/api/monitor_variables", {"rows": rows}) == (200, {"ok": True})
    assert state(app)["view"] == "monitor_bounds"
    return monitor(app)


def to_options(app, rows=ROWS):
    shown = to_bounds(app, rows)
    sent = [{"name": row["name"], "low": row["low"], "high": row["high"]} for row in shown["bounds_rows"]]
    assert post(app, "/api/monitor_bounds", {"bounds": sent, "confirmed": True}) == (200, {"ok": True})
    wait_for(lambda: not app.monitor_missing_probing)
    return monitor(app)


def boxes(app, **changes):
    return {**monitor(app)["form"], "cores": "2", **changes}


class TestLanding:
    def test_the_tile_is_the_fifth_before_tools_and_info(self, app):
        page = get(app, "/")[1]
        assert 'id="home-monitor"' in page and "Simulation monitor" in page
        assert "Check a running simulation is not running away." in page
        assert page.index('data-action="validate_menu"') < page.index('data-action="monitor"') < page.index('data-action="help"')
        # the app never runs on a phone
        assert '<meta name="viewport"' not in page

    def test_it_opens_the_simulation_step_and_back_returns(self, app):
        shown = to_setup(app)
        assert shown["view"] == "setup" and shown["action"] == "monitor"
        assert shown["monitor"]["found"] is None and shown["monitor"]["rows"] is None
        assert post(app, "/api/back", {"form": dict(app.analyze_setup_form, simdir="kept")})[0] == 200
        assert state(app)["view"] == "home"
        # what was typed is there when the step is reached again
        assert to_setup(app)["setup"]["form"]["simdir"] == "kept"

    def test_it_is_only_chosen_from_the_landing_page(self, app):
        post(app, "/api/choose", {"action": "help"})
        assert post(app, "/api/choose", {"action": "monitor"})[0] != 200
        assert state(app)["view"] == "help"

    def test_an_analysis_before_it_leaves_nothing_behind(self, app, sim):
        post(app, "/api/choose", {"action": "analyze_menu"})
        post(app, "/api/model_type", {"kind": "biogeochemistry"})
        post(app, "/api/choose", {"action": "analyze"})
        assert post(app, "/api/setup", {"form": dict(app.analyze_setup_form, simdir="sim", ndown="2")})[0] == 200
        wait_for(lambda: app.analyze_found["status"] != "reading")
        app.reset()
        shown = to_setup(app)
        assert shown["monitor"]["found"] is None and shown["setup"]["form"]["simdir"] == ""


class TestTheSimulation:
    def test_the_rows_are_the_variables_oceanval_knows_each_read_from_its_coarsest_files(self, app, sim):
        shown = to_variables(app)
        assert state(app)["view"] == "monitor_variables"
        assert shown["found"]["status"] == "done" and shown["found"]["error"] is None
        assert [(row["name"], row["model_variable"], row["files"], row["filled"]) for row in shown["rows"]] == [
            ("Salinity", "vosaline", "", True), ("Sea surface height", "zos", "", True), ("Temperature", "votemper", "", True),
        ]
        for row in shown["rows"]:
            assert [(one["pattern"], one["label"], one["files"]) for one in row["streams"]] == [
                (MONTHLY, "Monthly", 4), (DAILY, "Daily", 4)]
            assert row["default"] == MONTHLY
        # the names the name box offers, and the model's variables for the pop-out
        assert {"name": "Temperature", "model_variable": "votemper", "variable": "temperature"} in shown["presets"]
        assert "votemper" in shown["picker"]["available"]

    def test_raw_fvcom_output_starts_with_its_surface_elevation_and_currents(self, app, tmp_path):
        """found by the names FVCOM gives them: zeta on the mesh's nodes, u and v on its elements"""
        from viewer_simulations import fvcom_file

        for month in (1, 2):
            folder = tmp_path / "estuary" / "2012" / f"{month:02d}"
            folder.mkdir(parents=True)
            fvcom_file(str(folder / f"estuary_2012{month:02d}.nc"), first_day=31 * (month - 1))
        shown = to_variables(app, "estuary")
        assert shown["found"]["status"] == "done"
        assert [(row["name"], row["model_variable"]) for row in shown["rows"]] == [
            ("Meridional current", "v"), ("Sea surface height", "zeta"), ("Temperature", "temp"), ("Zonal current", "u"),
        ]

    def test_it_needs_a_directory(self, app):
        to_setup(app)
        status, reply = post(app, "/api/setup", {"form": dict(app.analyze_setup_form, simdir="", ndown="2")})
        assert status == 400 and "simdir" in reply["errors"]
        assert state(app)["view"] == "setup"

    def test_a_directory_with_no_output(self, app, tmp_path):
        os.makedirs(tmp_path / "empty" / "2000" / "01")
        shown = to_variables(app, "empty")
        assert shown["found"]["status"] == "failed" and "No netCDF files" in shown["found"]["error"]
        assert shown["rows"] is None
        assert post(app, "/api/monitor_variables", {"rows": ROWS})[0] == 409

    def test_back_and_the_same_simulation_again_keeps_your_rows(self, app, sim):
        to_variables(app)
        assert post(app, "/api/back", {"rows": ROWS})[0] == 200
        assert state(app)["view"] == "setup"
        assert post(app, "/api/setup", {"form": dict(app.analyze_setup_form)}) == (200, {"ok": True})
        wait_for(lambda: monitor(app)["rows"] is not None)
        shown = monitor(app)["rows"]
        assert [(row["name"], row["model_variable"], row["files"]) for row in shown] == [
            ("Temperature", "votemper", ""), ("Both", "votemper+vosaline", DAILY)]
        assert not any(row["filled"] for row in shown)

    def test_another_simulation_starts_the_rows_again(self, app, sim, tmp_path):
        add_month(str(tmp_path / "other"), 2001, 1, daily=False)
        to_variables(app)
        post(app, "/api/back", {"rows": ROWS})
        assert post(app, "/api/setup", {"form": dict(app.analyze_setup_form, simdir="other")}) == (200, {"ok": True})
        wait_for(lambda: monitor(app)["rows"] is not None)
        shown = monitor(app)["rows"]
        assert [row["name"] for row in shown] == ["Salinity", "Sea surface height", "Temperature"]
        assert all(row["filled"] and [one["pattern"] for one in row["streams"]] == [MONTHLY] for row in shown)


class TestTheVariables:
    def test_the_files_of_a_variable_as_it_is_typed(self, app, sim):
        to_variables(app)
        status, reply = post(app, "/api/monitor_streams", {"model_variable": "votemper+vosaline"})
        assert status == 200 and reply["ok"] and reply["default"] == MONTHLY
        assert [(one["pattern"], one["time_res"]) for one in reply["streams"]] == [(MONTHLY, "monthly"), (DAILY, "1d")]
        status, reply = post(app, "/api/monitor_streams", {"model_variable": "nothere"})
        assert status == 200 and reply["streams"] == [] and "not in the simulation's output" in reply["error"]
        assert post(app, "/api/monitor_streams", {"model_variable": ""})[1] == {"ok": True, "streams": [], "default": None}

    def test_rows_that_cannot_be_used_stay_on_the_page(self, app, sim):
        to_variables(app)
        rows = [
            {"name": "Temperature", "model_variable": "nothere", "files": ""},
            {"name": "", "model_variable": "votemper", "files": ""},
            {"name": "Salinity", "model_variable": "vosaline", "files": "other_**.nc"},
        ]
        status, reply = post(app, "/api/monitor_variables", {"rows": rows})
        assert status == 400
        assert reply["errors"] == {
            "0": {"model_variable": "nothere is not in the simulation's output."},
            "1": {"name": "Give this variable a name."},
            "2": {"files": "These files do not hold it: choose again."},
        }
        assert state(app)["view"] == "monitor_variables"
        assert post(app, "/api/monitor_variables", {"rows": []})[1]["errors"] == {"rows": "Give at least one variable to monitor."}

    def test_continue_goes_to_the_last_page(self, app, sim, no_probe):
        shown = to_options(app)
        assert state(app)["view"] == "monitor_options"
        assert shown["chosen"] == 2 and shown["rows"] is None
        assert app.monitor_chosen == {
            "variables": {"Temperature": "votemper", "Both": "votemper+vosaline"}, "files": {"Both": DAILY},
        }

    def test_back_from_the_last_page_keeps_its_boxes_and_the_rows(self, app, sim, no_probe):
        to_options(app)
        assert post(app, "/api/back", {"form": boxes(app, minutes="12", out="mine.py")})[0] == 200
        assert state(app)["view"] == "monitor_bounds"
        assert post(app, "/api/back", {})[0] == 200
        assert state(app)["view"] == "monitor_variables"
        assert [row["name"] for row in monitor(app)["rows"]] == ["Temperature", "Both"]
        assert post(app, "/api/monitor_variables", {"rows": ROWS}) == (200, {"ok": True})
        kept = monitor(app)["form"]
        assert (kept["cores"], kept["minutes"], kept["out"]) == ("2", "12", "mine.py")

    def test_the_steps_are_refused_out_of_turn(self, app, sim):
        to_setup(app)
        assert post(app, "/api/monitor_variables", {"rows": ROWS})[0] == 409
        assert post(app, "/api/monitor_streams", {"model_variable": "votemper"})[0] == 409
        assert post(app, "/api/monitor_bounds", {"bounds": [], "confirmed": True})[0] == 409
        assert post(app, "/api/monitor_run", {"form": {}})[0] == 409


class TestTheBounds:
    ROWS = [
        {"name": "Temperature", "model_variable": "votemper", "files": ""},
        {"name": "Height", "model_variable": "zos", "files": ""},
        {"name": "Mine", "model_variable": "vosaline", "files": ""},
    ]

    def test_the_literature_for_what_oceanval_knows(self, app, sim, no_probe):
        shown = to_bounds(app, self.ROWS)

        rows = {row["name"]: row for row in shown["bounds_rows"]}
        assert list(rows) == ["Temperature", "Height", "Mine"]
        assert (rows["Temperature"]["units"], rows["Temperature"]["low"], rows["Temperature"]["high"]) == ("degC", "-2.5", "40")
        assert rows["Temperature"]["known"] and rows["Temperature"]["sources"]
        # by the model variable, whatever it is called
        assert (rows["Height"]["low"], rows["Height"]["high"]) == ("-8", "8")
        assert (rows["Mine"]["low"], rows["Mine"]["high"]) == ("0", "41")

    def test_they_must_be_confirmed(self, app, sim, no_probe):
        to_bounds(app, self.ROWS)

        reply = post(app, "/api/monitor_bounds", {"bounds": [], "confirmed": False})
        assert reply == (400, {"ok": False, "error": "Tick to confirm these bounds and their units first."})
        assert state(app)["view"] == "monitor_bounds"

    def test_boxes_that_cannot_be_used_stay_on_the_page(self, app, sim, no_probe):
        to_bounds(app, self.ROWS)

        reply = post(app, "/api/monitor_bounds", {"bounds": [{"name": "Height", "low": "1", "high": ""}], "confirmed": True})
        assert reply == (400, {"ok": False, "errors": {"Height": "Give both bounds, or neither."}})
        assert state(app)["view"] == "monitor_bounds"

    def test_only_what_is_not_oceanvals_goes_into_the_script(self, app, sim, no_probe, runs, tmp_path):
        to_bounds(app, self.ROWS)
        sent = [
            {"name": "Temperature", "low": "-2.5", "high": "40"},
            {"name": "Height", "low": "", "high": ""},
            {"name": "Mine", "low": "30", "high": "38"},
        ]
        assert post(app, "/api/monitor_bounds", {"bounds": sent, "confirmed": True}) == (200, {"ok": True})
        wait_for(lambda: not app.monitor_missing_probing)

        assert post(app, "/api/monitor_run", {"form": boxes(app, out="watch.py")}) == (200, {"ok": True})
        assert script_arguments(str(tmp_path / "watch.py"))["bounds"] == {"Height": None, "Mine": (30.0, 38.0)}

    def test_back_keeps_what_was_typed(self, app, sim, no_probe):
        to_bounds(app, self.ROWS)
        assert post(app, "/api/back", {"bounds": [{"name": "Mine", "low": "30", "high": "38"}]})[0] == 200
        assert state(app)["view"] == "monitor_variables"

        assert post(app, "/api/monitor_variables", {"rows": self.ROWS}) == (200, {"ok": True})
        assert monitor(app)["bounds_typed"] == {"Mine": {"low": "30", "high": "38"}}

    def test_what_was_typed_is_forgotten_for_a_variable_read_from_another_model_variable(self, app, sim, no_probe):
        to_bounds(app, self.ROWS)
        assert post(app, "/api/back", {"bounds": [{"name": "Mine", "low": "30", "high": "38"}]})[0] == 200

        rows = [*self.ROWS[:2], {"name": "Mine", "model_variable": "votemper", "files": ""}]
        assert post(app, "/api/monitor_variables", {"rows": rows}) == (200, {"ok": True})
        assert monitor(app)["bounds_typed"] == {}


class TestTheMissingValue:
    def test_one_found_in_the_data_is_filled_in_to_be_checked(self, app, sim, monkeypatch):
        looked = []
        monkeypatch.setattr(missing_probe, "probe", lambda files, name: looked.append((len(files), name)) or 0.0)
        shown = to_options(app)
        # the first variable, in the files it is read from
        assert looked == [(4, "votemper")]
        assert (shown["form"]["missing_from"], shown["form"]["missing_to"]) == ("0.0", "0.0")
        assert shown["missing_probed"] and not shown["missing_probing"]

    def test_none_found_leaves_the_boxes_empty(self, app, sim, no_probe):
        shown = to_options(app)
        assert (shown["form"]["missing_from"], shown["form"]["missing_to"]) == ("", "")
        assert not shown["missing_probed"]

    def test_a_look_that_fails_is_as_none_found(self, app, sim, monkeypatch):
        def broken(files, name):
            raise OSError("cannot read")

        monkeypatch.setattr(missing_probe, "probe", broken)
        shown = to_options(app)
        assert not shown["missing_probed"] and not shown["missing_probing"]

    def test_the_page_is_told_while_it_looks_and_a_value_typed_meanwhile_is_kept(self, app, sim, monkeypatch):
        import threading

        release = threading.Event()
        monkeypatch.setattr(missing_probe, "probe", lambda files, name: release.wait(30) and 7.0)
        try:
            to_bounds(app)
            assert monitor(app)["missing_probing"]
            assert post(app, "/api/monitor_bounds", {"bounds": [], "confirmed": True}) == (200, {"ok": True})
            # Back, with the boxes as typed
            post(app, "/api/back", {"form": boxes(app, missing_from="-999", missing_to="-999")})
        finally:
            release.set()
        wait_for(lambda: not app.monitor_missing_probing)
        post(app, "/api/monitor_variables", {"rows": ROWS})
        shown = monitor(app)
        assert (shown["form"]["missing_from"], shown["form"]["missing_to"]) == ("-999", "-999")
        assert not shown["missing_probed"]

    @pytest.mark.parametrize("fvcom", [False, True])
    def test_zero_for_nemo_ersem_output_not_for_raw_fvcom(self, app, tmp_path, no_probe, fvcom):
        """NEMO-ERSEM writes 0 on land and below the sea bed; FVCOM's mesh is all water, so its zeros are values"""
        import netCDF4
        import numpy as np
        from oceanval.recipes_gui import ERSEM_VARIABLES
        from test_monitor import monthly_path, write_file
        from viewer_simulations import fvcom_file

        names = ["N3_n", *sorted(ERSEM_VARIABLES - {"N3_n"})[:21]]
        for month in (1, 2):
            if fvcom:
                folder = tmp_path / "ersem" / "2012" / f"{month:02d}"
                folder.mkdir(parents=True)
                path = fvcom_file(str(folder / f"estuary_2012{month:02d}.nc"), first_day=31 * (month - 1))
                with netCDF4.Dataset(path, "a") as ds:
                    for name in names:
                        variable = ds.createVariable(name, "f4", ("time", "siglay", "node"))
                        variable.units = "mmol N/m^3"
                        variable[:] = np.full(variable.shape, 5.0)
            else:
                write_file(monthly_path(str(tmp_path / "ersem"), 2000, month), 2000, month, (15,), variables=names)
        rows = [{"name": "Nitrate", "model_variable": "N3_n", "files": ""}]

        to_variables(app, "ersem")
        assert post(app, "/api/monitor_variables", {"rows": rows}) == (200, {"ok": True})
        sent = [{"name": row["name"], "low": row["low"], "high": row["high"]} for row in monitor(app)["bounds_rows"]]
        assert post(app, "/api/monitor_bounds", {"bounds": sent, "confirmed": True}) == (200, {"ok": True})
        wait_for(lambda: not app.monitor_missing_probing)

        shown = monitor(app)
        assert (shown["form"]["missing_from"], shown["form"]["missing_to"]) == (("", "") if fvcom else ("0", "0"))
        assert shown["nemo_ersem"] is not fvcom


@pytest.mark.history_question
class TestTheLastPage:
    def test_each_box_is_checked(self, app, sim, no_probe, runs, oceanvalcache):
        to_options(app)
        sent = dict(monitor(app)["form"], minutes="0", missing_from="a", out="")
        status, reply = post(app, "/api/monitor_run", {"form": sent})
        assert status == 400 and reply["error"] == "Some of the boxes need putting right."
        assert set(reply["errors"]) == {"cores", "missing_from", "minutes", "out", "add_to_history"}
        assert reply["errors"]["add_to_history"] == history_forms.ASK
        assert state(app)["view"] == "monitor_options" and runs == []
        # the boxes are kept as sent
        assert monitor(app)["form"]["minutes"] == "0"

    def test_yes_needs_a_name_no_monitor_has(self, app, sim, no_probe, runs, oceanvalcache, tmp_path):
        to_options(app)
        status, reply = post(app, "/api/monitor_run", {"form": boxes(app, add_to_history="yes")})
        assert status == 400 and reply["errors"] == {"work_name": "Give it a name."}
        report = tmp_path / "other" / sim_monitor.FOLDER / sim_monitor.REPORT_LINK
        report.parent.mkdir(parents=True)
        report.write_text("a report")
        assert user_cache.record_history("monitor", "North Sea run", str(report))[0]
        status, reply = post(app, "/api/monitor_run", {"form": boxes(app, add_to_history="yes", work_name="north sea run")})
        assert status == 400 and "already used in your history" in reply["errors"]["work_name"]
        assert runs == []

    def test_a_monitor_already_in_the_directory_is_carried_on_from(self, app, sim, no_probe, tmp_path):
        to_options(app)
        assert not monitor(app)["carries_on"]
        os.makedirs(tmp_path / sim_monitor.FOLDER)
        assert monitor(app)["carries_on"]
        found = get_json(app, "/api/probe", simdir="", ndown="", out="monitor.py", exclude="", require="", out_dir="")[1]
        assert found["out_dir_has_monitor"]


def script_arguments(path):
    """What the script the window wrote calls oceanval.monitor with."""
    with open(path) as file:
        tree = ast.parse(file.read())
    call = tree.body[-1].body[0].value
    assert ast.unparse(call.func) == "oceanval.monitor"
    return {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}


class TestTheRun:
    def test_the_script_is_written_and_run(self, app, sim, no_probe, runs, tmp_path):
        to_options(app)
        sent = boxes(app, cores="3", minutes="0.5", missing_from="0", missing_to="0", out_dir="results", out="watch.py")
        assert post(app, "/api/monitor_run", {"form": sent}) == (200, {"ok": True})
        script = str(tmp_path / "watch.py")
        assert runs == [(["monitor", script], "python watch.py")]
        assert state(app)["view"] == "running"
        assert script_arguments(script) == {
            "sim_dir": str(tmp_path / "sim"),
            "variables": {"Temperature": "votemper", "Both": "votemper+vosaline"},
            "n_dirs_down": 2,
            "exclude": ["restart", "spinup"],
            "files": {"Both": DAILY},
            "as_missing": [0.0, 0.0],
            "cores": 3,
            "interval": 30,
            "out_dir": str(tmp_path / "results"),
        }
        assert app.results_dir == str(tmp_path / "results")

    @pytest.mark.history_question
    def test_yes_gives_the_script_the_name(self, app, sim, no_probe, runs, oceanvalcache, tmp_path):
        to_options(app)
        sent = boxes(app, add_to_history="yes", work_name=" North Sea run ")
        assert post(app, "/api/monitor_run", {"form": sent}) == (200, {"ok": True})
        assert script_arguments(tmp_path / "monitor.py")["name"] == "North Sea run"

    def test_no_leaves_the_name_out(self, app, sim, no_probe, runs, tmp_path):
        to_options(app)
        assert post(app, "/api/monitor_run", {"form": boxes(app, add_to_history="no", work_name="A run")}) == (200, {"ok": True})
        arguments = script_arguments(tmp_path / "monitor.py")
        assert "name" not in arguments and "as_missing" not in arguments and arguments["interval"] == 300

    def test_saving_only_writes_the_script(self, app, sim, no_probe, runs, tmp_path):
        to_options(app)
        assert post(app, "/api/monitor_run", {"form": boxes(app), "save": True}) == (200, {"ok": True})
        assert runs == []
        shown = state(app)
        assert shown["view"] == "script_saved"
        assert os.path.exists(tmp_path / "monitor.py")
        assert script_arguments(tmp_path / "monitor.py")["cores"] == 2
        # nothing was read
        assert not os.path.exists(tmp_path / sim_monitor.FOLDER)

    def test_a_script_that_cannot_be_written(self, app, sim, no_probe, runs, tmp_path):
        to_options(app)
        (tmp_path / "a_file").write_text("")
        status, reply = post(app, "/api/monitor_run", {"form": boxes(app, out="a_file/watch.py")})
        assert status == 400 and reply["error"].startswith("The script could not be written")
        assert runs == [] and state(app)["view"] == "monitor_options"

    def test_the_command_that_runs_it_without_the_window_is_shown(self, app, sim, no_probe, monkeypatch, tmp_path):
        monkeypatch.setattr(app_module.Run, "start", lambda run: None)
        to_options(app)
        try:
            assert post(app, "/api/monitor_run", {"form": boxes(app)}) == (200, {"ok": True})
            assert app.run.args == ["monitor", str(tmp_path / "monitor.py")]
            assert app.script_path == str(tmp_path / "monitor.py")
        finally:
            app.run = None


def news(reading=True, report=None):
    """What a running monitor tells the window (see oceanval.sim_monitor._Monitor.tell)."""
    return {
        "kind": "monitor", "state": "reading" if reading else "watching", "checked": "2026-12-11T11:16:05",
        "updated": "2026-12-11T11:16:09", "left_out": [] if reading else ["model_1m_20000501_20000528_grid_T.nc"], "report": report,
        "variables": [
            {"key": "salinity", "name": "Salinity", "time_res": "monthly", "found": 4, "read": 4, "failed": 0,
             "reading": False, "latest": "2000-04-15T12:00:00", "status": "ok", "reason": ""},
            {"key": "temperature", "name": "Temperature", "time_res": "monthly", "found": 4, "read": 2 if reading else 4, "failed": 0,
             "reading": reading, "latest": "2000-02-15T12:00:00" if reading else "2000-04-15T12:00:00",
             "status": "running_away", "reason": "Maximum above 60 from 15 February 2000: 98.74 at the most."},
            {"key": "sea_surface_height", "name": "Sea surface height", "time_res": "monthly", "found": 4, "read": 0, "failed": 0,
             "reading": False, "latest": None, "status": "waiting", "reason": ""},
        ],
    }


class TestWhatTheRunTells:
    @pytest.fixture
    def running(self, app, sim, no_probe, monkeypatch):
        monkeypatch.setattr(app_module.Run, "start", lambda run: None)
        to_options(app)
        assert post(app, "/api/monitor_run", {"form": boxes(app)}) == (200, {"ok": True})
        yield app.run
        app.run = None

    def test_the_page_is_given_where_each_variable_has_got_to(self, app, running):
        assert monitor(app)["progress"] is None
        app._matchup_news(running, news())
        progress = monitor(app)["progress"]
        assert progress["state"] == "reading"
        assert [(one["name"], one["read"], one["found"], one["status"]) for one in progress["variables"]] == [
            ("Salinity", 4, 4, "ok"), ("Temperature", 2, 4, "running_away"), ("Sea surface height", 0, 4, "waiting")]
        assert monitor(app)["report_href"] is None

    def test_news_of_another_run_is_dropped(self, app, running):
        app._matchup_news(object(), news())
        assert monitor(app)["progress"] is None

    def test_the_report_is_served_once_there_is_one(self, app, running, tmp_path):
        landing = tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT / "_build" / "html" / "notebooks" / "000_summary.html"
        landing.parent.mkdir(parents=True)
        landing.write_text("the summary")
        app._matchup_news(running, news(reading=False, report=str(landing)))
        href = monitor(app)["report_href"]
        assert href and href.endswith("notebooks/000_summary.html")
        assert get(app, "/" + href) == (200, "the summary")
        # a page outside the report is not linked
        app._matchup_news(running, news(reading=False, report=str(tmp_path / "elsewhere.html")))
        assert monitor(app)["report_href"] is None

    def test_starting_again_forgets_it(self, app, running):
        app._matchup_news(running, news())
        app.reset()
        shown = to_setup(app)
        assert shown["monitor"]["progress"] is None and shown["monitor"]["chosen"] == 0
        assert shown["monitor"]["form"]["cores"] == ""


@pytest.mark.history_question
def test_a_monitor_run_from_the_window_and_stopped(app, sim, no_probe, oceanvalcache, tmp_path):
    """The whole of it, as the window runs it: the script is run, the output read, the report
    built and served, the monitor kept in the history, and Stop ends it with what it read kept."""
    to_options(app, rows=[{"name": "Temperature", "model_variable": "votemper", "files": ""}])
    sent = boxes(app, cores="1", minutes="0.05", add_to_history="yes", work_name="Trial run")
    assert post(app, "/api/monitor_run", {"form": sent}) == (200, {"ok": True})
    try:
        wait_for(lambda: (monitor(app)["progress"] or {}).get("state") == "watching" and monitor(app)["report_href"], timeout=300)
    except AssertionError:
        raise AssertionError(f"the monitor did not get to watching: {state(app)['run']} {monitor(app)['progress']}")
    shown = monitor(app)
    (variable,) = shown["progress"]["variables"]
    assert (variable["name"], variable["read"], variable["found"], variable["status"]) == ("Temperature", 4, 4, "ok")
    assert variable["latest"].startswith("2000-04-15")
    status, page = get(app, "/" + shown["report_href"])
    assert status == 200 and "Summary" in page
    # it is in the history as soon as there is a report, as a monitor never ends by itself
    (entry,) = user_cache.history("monitor")
    assert entry["name"] == "Trial run"
    assert entry["report"] == str(tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT_LINK)
    # a file the simulation finishes meanwhile is read without being asked
    add_month(str(tmp_path / "sim"), 2000, 5)
    wait_for(lambda: monitor(app)["progress"]["variables"][0]["read"] == 5, timeout=120)
    assert state(app)["run"]["status"] == "running"
    assert post(app, "/api/stop")[0] == 200
    wait_for(lambda: state(app)["run"]["status"] == "stopped", timeout=60)
    shown = state(app)
    assert shown["run"]["report_exists"] and shown["run"]["report"] == str(tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT_LINK)
    assert os.path.exists(tmp_path / sim_monitor.FOLDER / "cache" / "temperature.csv")
    # and it is listed under View previous work
    app.reset()
    app.choose("help")
    assert app.choose("previous_work")
    assert state(app)["previous"]["counts"]["monitor"] == 1
    assert post(app, "/api/previous_open", {"kind": "monitor"})[1]["ok"]
    (listed,) = state(app)["previous"]["entries"]
    assert listed["name"] == "Trial run" and get(app, "/" + listed["href"])[0] == 200


# ---- in a browser ----

def boxes_of(page, selector):
    return page.locator(selector).evaluate_all("tiles => tiles.map((tile) => tile.getBoundingClientRect().toJSON())")


def open_page(browser, app, keep_history_question=False):
    page = browser.new_page(viewport={"width": 1280, "height": 1000})
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    if keep_history_question:
        page.add_init_script("window.__keepHistoryQuestion = true")
    page.goto(f"http://127.0.0.1:{app.port}/?token={app.token}")
    page.wait_for_selector("#view-home:not([hidden])")
    return page, errors


def to_variables_page(page, simdir="sim"):
    page.click("#home-monitor")
    page.wait_for_selector("#view-setup:not([hidden])")
    page.fill("#f-simdir", simdir)
    page.fill("#f-ndown", "2")
    page.wait_for_function("() => !document.querySelector('#continue').disabled")
    page.click("#continue")
    page.wait_for_selector("#mv-main:not([hidden])", timeout=60000)
    page.wait_for_function("() => document.querySelectorAll('#mv-rows tr select option').length > 0")


def through_bounds(page):
    """The bounds step, confirmed as OceanVal filled it in, to the last page."""
    page.wait_for_selector("#view-monitor-bounds:not([hidden])")
    page.check("#mb-confirm")
    page.click("#mb-continue")
    page.wait_for_selector("#view-monitor-options:not([hidden])")


def test_the_landing_page_has_five_tiles_in_a_browser(browser, app):
    page, errors = open_page(browser, app)
    # away from the tiles, as one under the pointer grows
    page.mouse.move(0, 0)
    page.wait_for_timeout(400)
    assert page.locator("#view-home .choice").evaluate_all("tiles => tiles.map((tile) => tile.id)")[3:] == ["home-monitor", "home-help"]
    tiles = boxes_of(page, "#view-home .choice")
    assert len(tiles) == 5
    # three across, then two centred under them, all of one size
    assert len({round(tile["y"]) for tile in tiles[:3]}) == 1 and len({round(tile["y"]) for tile in tiles[3:]}) == 1
    assert tiles[3]["y"] > tiles[0]["y"] + tiles[0]["height"]
    assert len({(round(tile["width"]), round(tile["height"])) for tile in tiles}) == 1
    assert tiles[0]["x"] < tiles[3]["x"] < tiles[1]["x"] < tiles[4]["x"] < tiles[2]["x"]
    middle = lambda tile: tile["x"] + tile["width"] / 2  # noqa: E731
    assert abs((middle(tiles[3]) + middle(tiles[4])) / 2 - middle(tiles[1])) < 2
    assert page.inner_text("#home-monitor .choice__title") == "Simulation monitor"
    # a tile grows 5% and lifts under the pointer, as every tile does
    page.hover("#home-monitor")
    page.wait_for_timeout(500)
    grown = page.locator("#home-monitor").bounding_box()
    assert abs(grown["width"] / tiles[3]["width"] - 1.05) < 0.005
    assert errors == []


@pytest.mark.history_question
def test_monitoring_a_simulation_in_a_browser(browser, app, sim, no_probe, monkeypatch, oceanvalcache, tmp_path):
    monkeypatch.setattr(app_module.Run, "start", lambda run: None)
    page, errors = open_page(browser, app, keep_history_question=True)
    try:
        to_variables_page(page)
        # a row for each variable OceanVal knows, what it filled in bold, each read from its coarsest files
        rows = page.locator("#mv-rows tr")
        assert rows.count() == 3
        assert rows.locator("td:first-child input").evaluate_all("boxes => boxes.map((box) => box.value)") == [
            "Salinity", "Sea surface height", "Temperature"]
        assert rows.locator("input.is-oceanval").count() == 6
        first = rows.nth(0).locator("select")
        assert first.locator("option").all_inner_texts() == [
            f"Monthly: {MONTHLY} (4 files)", f"Daily: {DAILY} (4 files)"]
        assert first.input_value() == MONTHLY and "is-oceanval" in first.get_attribute("class")
        # the daily files can be read instead, which is then the user's choice
        first.select_option(DAILY)
        assert "is-oceanval" not in first.get_attribute("class")
        # a variable the simulation does not hold cannot be continued with
        model = rows.nth(1).locator("td:nth-child(2) input")
        model.fill("nothere")
        page.wait_for_function("() => document.querySelector('#mv-continue').disabled")
        assert rows.nth(1).locator("select").is_disabled()
        model.fill("zos")
        page.wait_for_function("() => !document.querySelector('#mv-continue').disabled")
        assert rows.nth(1).locator("select").input_value() == MONTHLY
        # a row is removed
        rows.nth(2).locator(".analyze-remove").click()
        assert rows.count() == 2
        page.click("#mv-continue")
        through_bounds(page)

        page.wait_for_selector("#view-monitor-options:not([hidden])")
        page.wait_for_function("() => !document.querySelector('#mo-missing-msg .is-finding')")
        assert app.monitor_chosen == {"variables": {"Salinity": "vosaline", "Sea surface height": "zos"}, "files": {"Salinity": DAILY}}
        assert page.inner_text("#mo-save") == "Save Python script to run later" and page.inner_text("#mo-run") == "Start monitoring"
        # the cores are not filled in, and the question of the history is not answered: both are required
        assert page.input_value("#mo-cores") == "" and page.input_value("#mo-minutes") == "5"
        assert page.is_disabled("#mo-run") and page.is_disabled("#mo-save")
        question = page.locator("#mo-history-group .history-question")
        assert "needs-answer" in question.get_attribute("class")
        assert question.locator(".g-label").inner_text() == "Do you want to add this monitor to your OceanVal history?"
        assert question.evaluate("row => getComputedStyle(row).borderTopWidth") == "3px"
        page.select_option("#mo-cores", "2")
        assert page.is_disabled("#mo-run")
        page.check("#mo-history-yes")
        assert "needs-answer" not in question.get_attribute("class")
        # Yes needs a name
        assert page.is_visible("#mo-work_name") and page.is_disabled("#mo-run")
        page.fill("#mo-work_name", "Trial run")
        assert page.is_enabled("#mo-run") and page.is_enabled("#mo-save")
        # the minutes are checked as they are typed
        page.fill("#mo-minutes", "0")
        assert "above 0" in page.inner_text("#mo-m-minutes") and page.is_disabled("#mo-run")
        page.fill("#mo-minutes", "10")
        assert page.inner_text("#mo-m-minutes") == "" and page.is_enabled("#mo-run")
        assert "saved in oceanval_monitor, inside this directory" in page.inner_text("#mo-m-out_dir")
        # Back and on again keeps the boxes
        page.click("#back-open")
        page.wait_for_selector("#view-monitor-bounds:not([hidden])")
        page.click("#back-open")
        page.wait_for_selector("#view-monitor-variables:not([hidden])")
        page.click("#mv-continue")
        through_bounds(page)
        assert page.input_value("#mo-cores") == "2" and page.input_value("#mo-minutes") == "10"
        assert page.is_checked("#mo-history-yes") and page.input_value("#mo-work_name") == "Trial run"
        page.wait_for_function("() => !document.querySelector('#mo-run').disabled")
        page.click("#mo-run")

        # while it runs: a spinner and what it is doing, then a row for each variable
        page.wait_for_selector("#view-run:not([hidden])")
        page.wait_for_function("() => document.querySelector('#progress-title').textContent === 'Starting the monitor'")
        assert page.inner_text("#title") == "Monitoring the simulation"
        assert page.is_hidden("#progress-grid")
        run = app.run
        assert run.args == ["monitor", str(tmp_path / "monitor.py")]
        arguments = script_arguments(tmp_path / "monitor.py")
        assert arguments["cores"] == 2 and arguments["interval"] == 600 and arguments["name"] == "Trial run"
        assert arguments["files"] == {"Salinity": DAILY}
        app._matchup_news(run, news())
        page.wait_for_selector("#progress-grid.is-monitor:not([hidden]) tbody tr")
        assert page.inner_text("#progress-title") == "Reading the simulation's output"
        assert page.locator("#progress-grid thead th").all_text_contents() == [
            "Variable", "Files read", "Output to", "Status", "What the checks found"]
        grid = page.locator("#progress-grid tbody tr")
        # what looks to be running away is first
        assert grid.locator("td:first-child").all_inner_texts() == ["Temperature", "Salinity", "Sea surface height"]
        assert grid.locator('[data-column="files"]').all_inner_texts() == ["2/4", "4/4", "0/4"]
        assert grid.locator('[data-column="latest"]').all_inner_texts() == ["15 Feb 2000", "15 Apr 2000", "—"]
        assert grid.locator('[data-column="found"]').all_inner_texts() == [
            "Maximum above 60 from 15 February 2000: 98.74 at the most.", "OK", ""]
        # the one being read has a turning circle
        assert grid.nth(0).locator('[data-column="files"] .identify__spinner').count() == 1
        assert grid.nth(1).locator('[data-column="files"] .identify__spinner').count() == 0
        assert grid.nth(0).get_attribute("data-status") == "running_away"
        red = page.evaluate("() => { const probe = document.createElement('span'); probe.style.color = 'var(--red)'; document.body.append(probe); const colour = getComputedStyle(probe).color; probe.remove(); return colour; }")
        assert grid.nth(0).locator('[data-column="found"]').evaluate("cell => getComputedStyle(cell).color") == red
        assert page.is_hidden("#interim")

        # caught up: it says when it last looked and what is left, and the report is linked
        landing = tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT / "_build" / "html" / "notebooks" / "000_summary.html"
        landing.parent.mkdir(parents=True)
        landing.write_text("<title>Summary</title>the summary")
        # report.html is a link to the summary, as the monitor makes it
        os.symlink(os.path.relpath(landing, tmp_path / sim_monitor.FOLDER), tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT_LINK)
        app._matchup_news(run, news(reading=False, report=str(landing)))
        page.wait_for_function("() => document.querySelector('#progress-title').textContent === 'Watching for new files'")
        assert page.inner_text("#progress-text") == "Last checked at 11:16. 1 file still being written is left until finished."
        assert grid.locator('[data-column="files"]').all_inner_texts() == ["4/4", "4/4", "0/4"]
        assert grid.locator('[data-column="files"] .identify__spinner').count() == 0
        page.wait_for_selector("#interim:not([hidden])")
        assert page.inner_text("#interim .interim__title") == "Monitor report"
        link = page.locator("#interim a")
        assert link.inner_text() == "Open the monitor report"
        assert get(app, "/" + link.get_attribute("href").lstrip("/"))[1].endswith("the summary")

        # stopped: what it read is kept, and its report can still be opened
        run.stopped = True
        run.returncode = -15
        app._run_finished(run)
        page.wait_for_selector("#result:not([hidden])")
        assert "The monitor was stopped" in page.inner_text("#result")
        assert "a monitor started again here carries on from it" in page.inner_text("#result")
        assert str(tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT_LINK) in page.inner_text("#result")
        assert page.locator("#result a", has_text="Open the monitor report").count() == 1
        assert errors == []
    finally:
        app.run = None
        page.close()


def test_saving_the_monitor_script_in_a_browser(browser, app, sim, no_probe, runs, tmp_path):
    page, errors = open_page(browser, app)
    try:
        to_variables_page(page)
        page.click("#mv-continue")
        through_bounds(page)
        page.select_option("#mo-cores", "1")
        page.fill("#mo-out", "watch.py")
        page.wait_for_function("() => !document.querySelector('#mo-save').disabled")
        page.click("#mo-save")
        page.wait_for_selector("#view-script-saved:not([hidden])")
        assert page.inner_text("#script-saved-title") == "Your monitor script is saved"
        assert "It keeps going until you stop it with Ctrl+C." in page.inner_text("#script-saved-text")
        assert "watch.py" in page.inner_text("#view-script-saved")
        assert runs == [] and script_arguments(tmp_path / "watch.py")["cores"] == 1
        assert errors == []
    finally:
        page.close()


def test_a_monitor_is_listed_under_view_previous_work_in_a_browser(browser, app, oceanvalcache, tmp_path):
    landing = tmp_path / "run" / sim_monitor.FOLDER / sim_monitor.REPORT / "_build" / "html" / "notebooks" / "000_summary.html"
    landing.parent.mkdir(parents=True)
    landing.write_text("<title>Summary</title><p id='summary'>the summary</p>")
    report = tmp_path / "run" / sim_monitor.FOLDER / sim_monitor.REPORT_LINK
    os.symlink(os.path.relpath(landing, report.parent), report)
    assert user_cache.record_history("monitor", "North Sea run", str(report), str(landing)) == (True, "")
    page, errors = open_page(browser, app)
    try:
        page.click("#home-help")
        page.click("#help-history")
        page.wait_for_selector("#view-previous-work:not([hidden])")
        page.mouse.move(0, 0)
        page.wait_for_timeout(400)
        # five kinds of work: three across, then two centred under them, the monitors last
        tiles = boxes_of(page, "#view-previous-work .choice")
        assert len(tiles) == 5
        assert len({round(tile["y"]) for tile in tiles[:3]}) == 1 and len({round(tile["y"]) for tile in tiles[3:]}) == 1
        assert tiles[3]["y"] > tiles[0]["y"] + tiles[0]["height"] and tiles[0]["x"] < tiles[3]["x"] < tiles[1]["x"] < tiles[4]["x"]
        assert page.inner_text("#history-monitor .choice__title") == "Simulation monitors"
        assert page.inner_text("#history-count-monitor") == "1 report"
        page.click("#history-monitor")
        page.wait_for_selector("#history-rows tr")
        assert page.inner_text("#history-lede") == "Simulation monitors: choose a name to see its report here."
        page.click("text=North Sea run")
        page.wait_for_selector("#view-previous-report:not([hidden])")
        frame = page.frame_locator("#history-frame")
        assert frame.locator("#summary").inner_text() == "the summary"
        # a kind with nothing in it says how a monitor gets there
        user_cache.remove_history("monitor", user_cache.history("monitor")[0]["id"])
        page.click("#back-open")
        page.wait_for_selector("#view-previous-list:not([hidden])")
        page.wait_for_selector("#history-empty:not([hidden])")
        assert "When you start one, say you want it added to your history." in page.inner_text("#history-empty")
        assert errors == []
    finally:
        page.close()
