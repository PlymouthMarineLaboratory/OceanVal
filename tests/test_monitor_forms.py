"""The boxes of the oceanval window's simulation monitor steps (see
oceanval.monitor_forms): what they start as, their checks, the files a variable
can be read from, and the script the window writes."""

import ast
import os

import pytest

from oceanval import history_forms, monitor_forms, sim_monitor, user_cache

MONTHLY = "model_1m_**_**_grid_T.nc"
DAILY = "model_1d_**_**_grid_T.nc"
PTRC = "model_1m_**_**_ptrc_T.nc"


def stream(pattern, names, files=3):
    return {
        "pattern": pattern,
        "files": [pattern.replace("**_**", f"2000{number + 1:02d}") for number in range(files)],
        "variables": {name: {"long_name": name, "units": "", "levels": 3} for name in names},
        "fvcom": False,
    }


# a run with monthly and daily physics (more daily files than monthly) and monthly biogeochemistry
STREAMS = [
    stream(DAILY, ["votemper", "vosaline", "zos"], files=12),
    stream(MONTHLY, ["votemper", "vosaline", "zos"]),
    stream(PTRC, ["N3_n", "P1_Chl", "P2_Chl"]),
]
RESOLUTIONS = {DAILY: "1d", MONTHLY: "monthly", PTRC: "monthly"}


def row(name, model_variable, files="", filled=False):
    return {"name": name, "model_variable": model_variable, "files": files, "filled": filled}


@pytest.fixture
def oceanvalcache(tmp_path, monkeypatch):
    """A cache file of the test's own, so the history is empty to start."""
    monkeypatch.setenv("OCEANVALCACHE", str(tmp_path / "oceanvalcache"))


class TestTheBoxesAsTheyStart:
    def test_the_cores_are_not_filled_in_and_the_history_is_not_answered(self, tmp_path, monkeypatch):
        monkeypatch.setattr(history_forms, "DEFAULT_ANSWER", "")
        form = monitor_forms.default_form(str(tmp_path))
        assert form == {
            "cores": "", "missing_from": "", "missing_to": "", "minutes": "5", "out_dir": str(tmp_path),
            "out": "monitor.py", "add_to_history": "", "work_name": "",
        }

    def test_the_script_has_a_name_no_script_has_yet(self, tmp_path):
        (tmp_path / "monitor.py").write_text("")
        assert monitor_forms.default_form(str(tmp_path))["out"] == "monitor1.py"

    def test_what_the_page_sends_is_kept_as_text(self, tmp_path):
        sent = {
            "cores": 4, "missing_from": " 0 ", "missing_to": "0", "minutes": 2.5, "out_dir": " there ", "out": "mine.py",
            "add_to_history": "YES", "work_name": "A run", "another": "box", "overwrite_history": True,
        }
        assert monitor_forms.clean_form(sent, str(tmp_path)) == {
            "cores": "4", "missing_from": "0", "missing_to": "0", "minutes": "2.5", "out_dir": "there", "out": "mine.py",
            "add_to_history": "yes", "work_name": "A run",
        }

    @pytest.mark.parametrize("sent", [None, "text", ["cores"], {"cores": True, "minutes": None, "out": ["a.py"]}])
    def test_anything_else_leaves_the_boxes_as_they_start(self, tmp_path, sent):
        assert monitor_forms.clean_form(sent, str(tmp_path)) == monitor_forms.default_form(str(tmp_path))


class TestTheRows:
    def test_they_are_kept_as_text(self):
        sent = [
            {"name": " Temperature ", "model_variable": " votemper ", "files": MONTHLY, "filled": 1, "streams": ["x"]},
            {"name": None, "model_variable": None},
            "not a row",
        ]
        assert monitor_forms.clean_rows(sent) == [row("Temperature", "votemper", MONTHLY, True), row("", "")]
        assert monitor_forms.clean_rows(None) == [] and monitor_forms.clean_rows({"name": "a"}) == []

    def test_no_more_than_the_most(self):
        rows = [row(f"v{number}", "votemper") for number in range(monitor_forms.MOST_ROWS + 5)]
        assert len(monitor_forms.clean_rows(rows)) == monitor_forms.MOST_ROWS

    def test_they_start_as_every_variable_oceanval_knows_that_the_simulation_holds(self):
        presets = [
            {"name": "Chlorophyll", "model_variable": "P1_Chl+P2_Chl", "variable": "chlorophyll"},
            {"name": "Oxygen", "model_variable": None, "variable": "oxygen"},
            {"name": "Temperature", "model_variable": "votemper", "variable": "temperature"},
        ]
        assert monitor_forms.preset_rows(presets) == [
            row("Chlorophyll", "P1_Chl+P2_Chl", filled=True), row("Temperature", "votemper", filled=True),
        ]
        assert monitor_forms.preset_rows(None) == []


class TestTheFilesOfAVariable:
    def test_the_coarsest_are_first_and_are_what_is_read(self):
        rows, default = monitor_forms.streams_of("votemper", STREAMS, RESOLUTIONS)
        assert rows == [
            {"pattern": MONTHLY, "time_res": "monthly", "label": "Monthly", "files": 3},
            {"pattern": DAILY, "time_res": "1d", "label": "Daily", "files": 12},
        ]
        assert default == MONTHLY

    def test_a_sum_is_read_from_the_files_holding_all_of_it(self):
        rows, default = monitor_forms.streams_of("P1_Chl+P2_Chl", STREAMS, RESOLUTIONS)
        assert [one["pattern"] for one in rows] == [PTRC] and default == PTRC

    def test_files_whose_time_resolution_is_not_known_say_so(self):
        rows, default = monitor_forms.streams_of("N3_n", STREAMS, {})
        assert rows == [{"pattern": PTRC, "time_res": None, "label": "Time resolution not known", "files": 3}]
        assert default == PTRC

    def test_a_variable_the_simulation_does_not_hold(self):
        with pytest.raises(ValueError, match="nothere is not in the simulation's output"):
            monitor_forms.streams_of("nothere", STREAMS, RESOLUTIONS)

    def test_parts_of_a_sum_in_different_files(self):
        with pytest.raises(ValueError, match="not in the same files"):
            monitor_forms.streams_of("votemper+N3_n", STREAMS, RESOLUTIONS)

    def test_raw_fvcom_output_is_offered_coarsest_first(self):
        daily = dict(stream("estuary_**_**.nc", ["temp", "zeta"], files=12), fvcom=True)
        monthly = dict(stream("estuary_avg_**_**.nc", ["temp", "zeta"]), fvcom=True)

        rows, default = monitor_forms.streams_of(
            "temp", [daily, monthly], {daily["pattern"]: "1d", monthly["pattern"]: "monthly"}
        )

        assert [(one["pattern"], one["label"]) for one in rows] == [
            ("estuary_avg_**_**.nc", "Monthly"), ("estuary_**_**.nc", "Daily"),
        ]
        assert default == "estuary_avg_**_**.nc"


class TestTheRowsAreChecked:
    def check(self, rows):
        return monitor_forms.check_rows(rows, STREAMS, RESOLUTIONS)

    def test_the_variables_as_monitor_takes_them(self):
        variables, files, errors = self.check([
            row("Temperature", "votemper"), row("Chlorophyll", "P1_Chl+P2_Chl"), row("", ""),
        ])
        assert variables == {"Temperature": "votemper", "Chlorophyll": "P1_Chl+P2_Chl"}
        assert files == {} and errors == {}
        # they are what the function accepts
        sim_monitor.check_variables(variables, files)

    def test_only_files_that_are_not_the_coarsest_are_named(self):
        variables, files, errors = self.check([row("Temperature", "votemper", DAILY), row("Salinity", "vosaline", MONTHLY)])
        assert files == {"Temperature": DAILY} and errors == {}
        sim_monitor.check_variables(variables, files)

    def test_files_that_do_not_hold_the_variable(self):
        variables, files, errors = self.check([row("Temperature", "votemper", PTRC)])
        assert errors == {"0": {"files": "These files do not hold it: choose again."}}
        assert variables == {} and files == {}

    def test_a_row_needs_both_boxes(self):
        _, _, errors = self.check([row("Temperature", ""), row("", "votemper"), row("Salinity", "vosaline")])
        assert errors == {
            "0": {"model_variable": "Give the model variable holding it."},
            "1": {"name": "Give this variable a name."},
        }

    def test_two_rows_cannot_share_a_name(self):
        _, _, errors = self.check([row("Temperature", "votemper"), row("temperature", "vosaline")])
        assert errors == {"1": {"name": "This is the same name as Temperature: give it another."}}

    def test_a_name_needs_a_letter_or_a_digit(self):
        _, _, errors = self.check([row("???", "votemper")])
        assert errors == {"0": {"name": "The name needs a letter or a digit in it."}}

    def test_a_variable_that_is_not_in_the_output_is_said_without_its_name(self):
        _, _, errors = self.check([row("Mine", "nothere")])
        assert errors == {"0": {"model_variable": "nothere is not in the simulation's output."}}

    def test_a_formula_that_cannot_be_read(self):
        _, _, errors = self.check([row("Mine", "votemper*")])
        assert list(errors) == ["0"] and errors["0"]["model_variable"]
        assert not errors["0"]["model_variable"].startswith("Mine: ")

    def test_no_rows_at_all(self):
        assert self.check([row("", "")]) == ({}, {}, {"rows": "Give at least one variable to monitor."})
        assert self.check([])[2] == {"rows": "Give at least one variable to monitor."}


class TestTheMinutes:
    @pytest.mark.parametrize("typed, seconds", [("5", 300), (" 0.5 ", 30), ("1440", 86400), (10, 600)])
    def test_minutes_become_seconds(self, typed, seconds):
        assert monitor_forms.check_minutes(typed) == (seconds, None)

    @pytest.mark.parametrize("typed", ["", "soon", "0", "-1", "1441", "nan"])
    def test_what_cannot_be_used(self, typed):
        seconds, error = monitor_forms.check_minutes(typed)
        assert seconds is None and error


class TestWhereItIsSaved:
    def form(self, tmp_path, **changes):
        return dict(monitor_forms.default_form(str(tmp_path)), add_to_history="no", **changes)

    def test_the_paths_are_full(self, tmp_path, oceanvalcache):
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, out_dir="there", out="mine.py"), str(tmp_path))
        assert errors == {}
        assert arguments == {"out_dir": str(tmp_path / "there"), "out": str(tmp_path / "mine.py"), "history_name": None}

    def test_an_empty_directory_box_is_the_directory_worked_in(self, tmp_path, oceanvalcache):
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, out_dir=""), str(tmp_path))
        assert errors == {} and arguments["out_dir"] == str(tmp_path)

    def test_a_file_is_not_a_directory_and_a_directory_is_not_a_script(self, tmp_path, oceanvalcache):
        (tmp_path / "a_file").write_text("")
        (tmp_path / "a_folder").mkdir()
        _, errors = monitor_forms.check_output(self.form(tmp_path, out_dir="a_file", out="a_folder"), str(tmp_path))
        assert errors == {
            "out_dir": "This is a file, not a directory.", "out": "This is a directory. Add the name of the script.",
        }
        _, errors = monitor_forms.check_output(self.form(tmp_path, out=""), str(tmp_path))
        assert errors == {"out": "Enter the file to write the script to."}

    def test_a_monitor_already_there_is_said(self, tmp_path):
        folder, there = monitor_forms.output_folder(str(tmp_path))
        assert folder == str(tmp_path / sim_monitor.FOLDER) and not there
        os.makedirs(folder)
        assert monitor_forms.output_folder(str(tmp_path)) == (folder, True)


@pytest.mark.history_question
class TestTheHistoryQuestion:
    def form(self, tmp_path, **changes):
        return dict(monitor_forms.default_form(str(tmp_path)), **changes)

    def keep(self, out_dir, name):
        """A monitor in the history whose report is in out_dir."""
        report = history_forms.report_path(history_forms.MONITOR, str(out_dir))
        os.makedirs(os.path.dirname(report), exist_ok=True)
        with open(report, "w") as page:
            page.write("a report")
        assert user_cache.record_history(history_forms.MONITOR, name, report) == (True, "")
        return report

    def test_it_must_be_answered(self, tmp_path, oceanvalcache):
        arguments, errors = monitor_forms.check_output(self.form(tmp_path), str(tmp_path))
        assert errors == {"add_to_history": history_forms.ASK} and arguments["history_name"] is None

    def test_no_keeps_nothing(self, tmp_path, oceanvalcache):
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="no", work_name="A run"), str(tmp_path))
        assert errors == {} and arguments["history_name"] is None

    def test_yes_needs_a_name(self, tmp_path, oceanvalcache):
        _, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="yes"), str(tmp_path))
        assert errors == {"work_name": "Give it a name."}
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="yes", work_name=" A run "), str(tmp_path))
        assert errors == {} and arguments["history_name"] == "A run"

    def test_the_report_is_in_the_monitors_folder(self, tmp_path):
        assert history_forms.report_path(history_forms.MONITOR, str(tmp_path)) == str(
            tmp_path / sim_monitor.FOLDER / sim_monitor.REPORT_LINK)
        assert history_forms.WORDS[history_forms.MONITOR] == "monitor"

    def test_a_name_another_monitor_has_is_refused(self, tmp_path, oceanvalcache):
        self.keep(tmp_path / "other", "A run")
        _, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="yes", work_name="a RUN"), str(tmp_path))
        assert errors == {"work_name": "The name 'A run' is already used in your history. Choose another."}
        # an analysis of that name is no monitor
        report = tmp_path / "analysis" / "report.html"
        report.parent.mkdir()
        report.write_text("")
        assert user_cache.record_history("analysis", "Mine", str(report))[0]
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="yes", work_name="Mine"), str(tmp_path))
        assert errors == {} and arguments["history_name"] == "Mine"

    def test_a_monitor_started_again_replaces_nothing_so_nothing_is_asked(self, tmp_path, oceanvalcache):
        """Analyze asks before a run replaces work in the history. A monitor started again in
        the same directory carries on from what it kept, so it keeps its place, and its name
        if it is given again."""
        self.keep(tmp_path, "A run")
        assert history_forms.overwritten(history_forms.MONITOR, str(tmp_path)) == []
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="yes", work_name="A run"), str(tmp_path))
        assert errors == {} and arguments["history_name"] == "A run"
        arguments, errors = monitor_forms.check_output(self.form(tmp_path, add_to_history="no"), str(tmp_path))
        assert errors == {} and arguments["history_name"] is None
        assert [entry["name"] for entry in user_cache.history(history_forms.MONITOR)] == ["A run"]


SETUP = {"simdir": "/runs/mine", "ndown": 2, "exclude": ["restart"], "require": []}


class TestTheScript:
    def arguments(self, **changes):
        given = dict(
            setup=SETUP, variables={"Temperature": "votemper", "Chlorophyll": "P1_Chl+P2_Chl"}, files={}, cores=4,
            as_missing=None, seconds=300.0, out_dir="/out",
        )
        given.update(changes)
        return monitor_forms.arguments(**given)

    def test_what_monitor_is_called_with(self):
        assert self.arguments() == {
            "sim_dir": "/runs/mine", "variables": {"Temperature": "votemper", "Chlorophyll": "P1_Chl+P2_Chl"},
            "n_dirs_down": 2, "exclude": ["restart"], "cores": 4, "interval": 300, "out_dir": "/out",
        }

    def test_what_is_only_given_when_it_is_set(self):
        made = self.arguments(
            setup=dict(SETUP, exclude=[], require=["grid_T"]), files={"Temperature": DAILY}, as_missing=[0.0, 0.0],
            seconds=30.5, history_name="A run",
        )
        assert "exclude" not in made
        assert made["require"] == ["grid_T"] and made["files"] == {"Temperature": DAILY}
        assert made["as_missing"] == [0.0, 0.0] and made["interval"] == 30.5 and made["name"] == "A run"

    def test_every_argument_is_one_of_monitors(self):
        import inspect

        made = self.arguments(
            setup=dict(SETUP, require=["grid_T"]), files={"Temperature": DAILY}, as_missing=0, history_name="A run")
        assert set(made) <= set(inspect.signature(sim_monitor.monitor).parameters)

    def test_the_script_calls_monitor_with_them_when_it_is_run(self):
        made = self.arguments(files={"Temperature": DAILY}, as_missing=[0.0, 0.0], history_name="A run")
        text = monitor_forms.script_text(made)
        tree = ast.parse(text)
        # nothing runs when the script is imported (the monitor's workers import it where they are spawned)
        assert [type(node).__name__ for node in tree.body] == ["Import", "If"]
        assert ast.unparse(tree.body[1].test) == "__name__ == '__main__'"
        call = tree.body[1].body[0].value
        assert ast.unparse(call.func) == "oceanval.monitor" and not call.args
        assert {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords} == made
        # the comments at its top say it keeps going and carries on
        assert "Ctrl+C" in text and "carries on from what it has read" in text
        # a line for each variable
        assert "            'Temperature': 'votemper',\n" in text


class TestTheBounds:
    """The bounds step: the literature's, in the model's units, for the
    variables OceanVal knows; what the user types, checked; and only what is
    not OceanVal's given to monitor()."""

    @staticmethod
    def rows():
        streams = [
            dict(stream(MONTHLY, ["votemper", "mldr10_1"]), variables={
                "votemper": {"long_name": "temperature", "units": "K", "levels": 3},
                "mldr10_1": {"long_name": "mixed layer depth", "units": "m", "levels": 1},
            }),
            dict(stream(PTRC, ["O3_TA", "N3_n"]), variables={
                "O3_TA": {"long_name": "total alkalinity", "units": "mmol/m^3", "levels": 3},
                "N3_n": {"long_name": "nitrate", "units": "furlongs", "levels": 3},
            }),
        ]
        variables = {"Temperature": "votemper", "Alkalinity": "O3_TA", "Mixed layer depth": "mldr10_1", "Nitrate": "N3_n"}
        return monitor_forms.bounds_rows(variables, {}, streams, {MONTHLY: "monthly", PTRC: "monthly"})

    def test_the_literature_in_the_models_units(self):
        temperature, alkalinity, mld, nitrate = self.rows()

        assert (temperature["units"], temperature["low"], temperature["high"], temperature["known"]) == ("K", "270.6", "313.1", True)
        assert temperature["source"] == "-2.5 to 40 degC" and temperature["conversion"] == "Converted by OceanVal."
        assert temperature["sources"][0]["short"] == "Argo QC manual"
        assert temperature["sources"][0]["text"].startswith("Argo Data Management Team")
        assert (alkalinity["low"], alkalinity["high"]) == ("1590", "2800")
        assert "1025 kg/m³" in alkalinity["conversion"]
        # none known, and units OceanVal cannot convert into
        assert (mld["low"], mld["high"], mld["known"], mld["sources"]) == ("", "", False, [])
        assert (nitrate["low"], nitrate["high"], nitrate["known"]) == ("", "", False)
        assert "cannot convert" in nitrate["conversion"] and nitrate["sources"]

    def test_a_quantity_without_units_says_none(self):
        streams = [dict(stream(MONTHLY, ["vosaline"]), variables={"vosaline": {"long_name": "salinity", "units": "1e-3", "levels": 3}})]
        salinity, = monitor_forms.bounds_rows({"Salinity": "vosaline"}, {}, streams, {MONTHLY: "monthly"})

        assert salinity["source"] == "0 to 41"

    def test_oceanvals_left_as_they_are_are_not_given(self):
        rows = self.rows()

        given, errors = monitor_forms.check_bounds(rows, {})
        assert (given, errors) == ({}, {})
        typed = monitor_forms.clean_bounds([{"name": row["name"], "low": row["low"], "high": row["high"]} for row in rows])
        assert monitor_forms.check_bounds(rows, typed) == ({}, {})

    def test_the_users_own_and_none(self):
        typed = monitor_forms.clean_bounds([
            {"name": "Temperature", "low": "271", "high": " 305 "},
            {"name": "Alkalinity", "low": "", "high": ""},
            {"name": "Mixed layer depth", "low": "0", "high": 700},
            {"name": "Nitrate", "low": "", "high": ""},
        ])

        given, errors = monitor_forms.check_bounds(self.rows(), typed)
        assert errors == {}
        # emptied literature bounds are none; empty boxes of a variable without bounds are nothing
        assert given == {"Temperature": (271.0, 305.0), "Alkalinity": None, "Mixed layer depth": (0.0, 700.0)}

    @pytest.mark.parametrize("low, high, said", [
        ("0", "", "Give both bounds, or neither."),
        ("", "5", "Give both bounds, or neither."),
        ("deep", "5", "The bounds must be numbers."),
        ("0", "inf", "The bounds must be finite numbers."),
        ("5", "5", "The lowest bound must be below the highest."),
        ("6", "5", "The lowest bound must be below the highest."),
    ])
    def test_what_cannot_be_used(self, low, high, said):
        typed = monitor_forms.clean_bounds([{"name": "Mixed layer depth", "low": low, "high": high}])

        assert monitor_forms.check_bounds(self.rows(), typed) == ({}, {"Mixed layer depth": said})

    def test_anything_else_sent_is_left_out(self):
        assert monitor_forms.clean_bounds("rows") == {}
        assert monitor_forms.clean_bounds([None, {"low": "1"}, {"name": "A", "low": True, "high": 2}]) == {
            "A": {"low": "", "high": "2"},
        }

    def test_the_script_gives_them_to_monitor(self):
        made = monitor_forms.arguments(
            setup=SETUP, variables={"Temperature": "votemper", "Nitrate": "N3_n"}, files={}, cores=4, as_missing=None,
            seconds=300.0, out_dir="/out", bounds={"Temperature": (271.0, 305.0), "Nitrate": None},
        )
        call = ast.parse(monitor_forms.script_text(made)).body[1].body[0].value

        assert made["bounds"] == {"Temperature": (271.0, 305.0), "Nitrate": None}
        assert {keyword.arg: ast.literal_eval(keyword.value) for keyword in call.keywords}["bounds"] == made["bounds"]
        assert "bounds" not in monitor_forms.arguments(
            setup=SETUP, variables={"Temperature": "votemper"}, files={}, cores=4, as_missing=None, seconds=300.0, out_dir="/out", bounds={})
