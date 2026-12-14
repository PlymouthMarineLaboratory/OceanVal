"""The oceanval window's Simulation monitor steps, which oceanval.app.App takes on.

A monitor starts from the landing page's Simulation monitor tile, and goes
through these views:

    "setup"              the simulation (the setup page, as Analyze's, without
                         the domain)
    "monitor_variables"  the variables to follow, as "Your name" and the model
                         variable holding it: OceanVal fills in every variable
                         it knows that the simulation holds, and for each the
                         files it is read from can be chosen (the coarsest
                         output, monthly means where there are any, to start
                         with, as it is the least to read)
    "monitor_bounds"     the credible bounds of each variable's minimum and
                         maximum, in the model's units: OceanVal fills in the
                         literature's (see oceanval.monitor_bounds), which can
                         be changed, and the user's own can be given for the
                         rest; a required tick confirms them and their units
    "monitor_options"    the cores, what is treated as missing, how often to
                         look for new files, and where what is read is kept
    "running"            the script the window writes, which calls
                         oceanval.monitor() and keeps going until it is
                         stopped: the page shows each variable, how many of
                         its files are read, the date its output has reached
                         and what the checks found (see oceanval.sim_monitor)
    "script_saved"       the script written, to be left running from a
                         terminal, when the user chose to save it instead

Back goes a step the other way from each, keeping what was entered. The
simulation is read as Analyze reads it (AnalyzeSteps._read_simulation, whose
state the monitor shares: the setup form, analyze_found), then the time
resolution of each of its sets of files, which the Files lists show. The boxes
and their checks are in oceanval.monitor_forms.
"""

import os
import threading

from oceanval import analysis, analysis_forms, missing_probe, monitor_forms, sim_monitor

# the action of the monitor's steps
MONITOR = "monitor"


class MonitorSteps:
    """The Simulation monitor steps of oceanval.app.App: its lock, _notify,
    view, action and the rest are the App's own."""

    def _init_monitor(self):
        # the variables step's rows as last left (None until OceanVal has filled them in)
        self.monitor_rows = None
        # the time resolution of each of the simulation's sets of files, as they are read:
        # {"status": "reading" or "done", "resolutions": {pattern: time_res}}
        self.monitor_streams = None
        self._monitor_number = getattr(self, "_monitor_number", 0) + 1
        # the variables as checked: {"variables": {name: model variable}, "files": {name: pattern}}
        self.monitor_chosen = None
        # the bounds step's rows (see monitor_forms.bounds_rows), its boxes as last left ({name: {"low", "high"}},
        # for the rows typed in), and the bounds it gave that are not OceanVal's (monitor()'s bounds)
        self.monitor_bounds_rows = None
        self.monitor_bounds_typed = {}
        self.monitor_bounds_given = {}
        # the last page's boxes
        self.monitor_form = monitor_forms.default_form(self.cwd)
        # whether the missing value boxes hold a value found in the model's data, and whether the user set them
        self.monitor_missing_probed = False
        self._monitor_missing_set = False
        # whether the model's data is being looked through for its missing value
        self.monitor_missing_probing = False
        self._monitor_probe_number = getattr(self, "_monitor_probe_number", 0) + 1
        # what the running monitor last told (see oceanval.sim_monitor._Monitor.tell)
        self.monitor_progress = None

    # ---- the simulation ----

    def _monitor_setup(self, form):
        """The simulation step, for a monitor."""
        from oceanval.analysis_app import _same_simulation

        with self._lock:
            if self.view != "setup":
                return 409, {"ok": False, "error": "This step is over."}
            self.analyze_setup_form = self._analyze_form(form)
            arguments, errors = analysis_forms.check_setup(self.analyze_setup_form, self.cwd)
            if errors:
                self._notify()
                return 400, {"ok": False, "errors": errors}
            self.setup_error = None
            same = _same_simulation(self.analyze_setup, arguments) and (
                self.analyze_found is not None and self.analyze_found["status"] != "failed"
            )
            self.analyze_setup = arguments
            self._start_cdo_check([arguments])
            self.view = "monitor_variables"
            if not same:
                self._forget_after_simulation()
                # the rows and the files they are read from were the other simulation's
                kept = self.monitor_form
                self._init_monitor()
                self.monitor_form = dict(kept, missing_from="", missing_to="")
                self._read_simulation()
            self._notify()
        return 200, {"ok": True}

    def _monitor_resolve_streams(self):
        """Read the time resolution of each set of files, in a thread, once
        the simulation is read. Called with the lock held."""
        found = self.analyze_found
        if self.action != MONITOR or found is None or found["status"] != "done" or self.monitor_streams is not None:
            return
        self.monitor_streams = {"status": "reading", "resolutions": {}}
        threading.Thread(
            target=self._monitor_resolutions,
            args=(self._monitor_number, list(found["streams"]), found.get("presets")),
            name="oceanval-monitor-streams",
            daemon=True,
        ).start()

    def _monitor_resolutions(self, number, streams, presets):
        resolutions = {}
        for stream in streams:
            if number != self._monitor_number:
                return
            try:
                resolutions[stream["pattern"]] = analysis.stream_time_res(stream["files"], bool(stream.get("fvcom")))
            except Exception:
                resolutions[stream["pattern"]] = None
        with self._lock:
            if number != self._monitor_number:
                return
            self.monitor_streams = {"status": "done", "resolutions": resolutions}
            if self.monitor_rows is None:
                # every variable OceanVal knows that the simulation holds
                self.monitor_rows = monitor_forms.preset_rows(presets)
            self._notify()

    # ---- the variables ----

    def _monitor_streams_of(self, model_variable):
        """(rows, default, error) of the files a model variable can be read
        from (see monitor_forms.streams_of). Called with the lock held."""
        found, streams = self.analyze_found, self.monitor_streams
        if not found or found["status"] != "done" or not streams or streams["status"] != "done":
            return [], None, "The simulation has not been read yet."
        if not str(model_variable or "").strip():
            return [], None, None
        try:
            rows, default = monitor_forms.streams_of(model_variable, found["streams"], streams["resolutions"])
        except ValueError as error:
            return [], None, str(error)
        return rows, default, None

    def monitor_row_streams(self, model_variable):
        """What the page asks as a row's model variable is typed: the files it can be read from."""
        with self._lock:
            if self.view != "monitor_variables":
                return 409, {"ok": False, "error": "This step is over."}
            rows, default, error = self._monitor_streams_of(model_variable)
        if error:
            return 200, {"ok": True, "streams": [], "default": None, "error": error}
        return 200, {"ok": True, "streams": rows, "default": default}

    def monitor_variables(self, rows):
        """The variables step's Continue, with its rows."""
        with self._lock:
            if self.view != "monitor_variables":
                return 409, {"ok": False, "error": "This step is over."}
            found, streams = self.analyze_found, self.monitor_streams
            if not found or found["status"] != "done" or not streams or streams["status"] != "done":
                return 409, {"ok": False, "error": "The simulation has not been read yet."}
            self.monitor_rows = monitor_forms.clean_rows(rows)
            variables, files, errors = monitor_forms.check_rows(self.monitor_rows, found["streams"], streams["resolutions"])
            if errors:
                return 400, {"ok": False, "errors": errors}
            changed = self.monitor_chosen is None or self.monitor_chosen["variables"] != variables
            self.monitor_chosen = {"variables": variables, "files": files}
            self._monitor_offer_bounds(found["streams"], streams["resolutions"])
            self.view = "monitor_bounds"
            if changed:
                self._monitor_probe_missing()
            self._notify()
        return 200, {"ok": True}

    # ---- the credible bounds ----

    def _monitor_offer_bounds(self, streams, resolutions):
        """The bounds step's rows for the variables chosen, keeping what was
        typed for a variable read as before. Called with the lock held."""
        was = {row["name"]: row for row in self.monitor_bounds_rows or []}
        rows = monitor_forms.bounds_rows(self.monitor_chosen["variables"], self.monitor_chosen["files"], streams, resolutions)
        self.monitor_bounds_typed = {
            row["name"]: self.monitor_bounds_typed[row["name"]]
            for row in rows
            if row["name"] in self.monitor_bounds_typed and row["name"] in was
            and (was[row["name"]]["model_variable"], was[row["name"]]["units"]) == (row["model_variable"], row["units"])
        }
        self.monitor_bounds_rows = rows

    def monitor_bounds(self, rows, confirmed):
        """The bounds step's Continue, with its boxes, and whether the bounds
        and their units were confirmed."""
        with self._lock:
            if self.view != "monitor_bounds" or self.monitor_bounds_rows is None:
                return 409, {"ok": False, "error": "This step is over."}
            self.monitor_bounds_typed = monitor_forms.clean_bounds(rows)
            given, errors = monitor_forms.check_bounds(self.monitor_bounds_rows, self.monitor_bounds_typed)
            if errors:
                return 400, {"ok": False, "errors": errors}
            if confirmed is not True:
                return 400, {"ok": False, "error": "Tick to confirm these bounds and their units first."}
            self.monitor_bounds_given = given
            self.view = "monitor_options"
            self._notify()
        return 200, {"ok": True}

    def _monitor_probe_missing(self):
        """Look for the model's missing value in a thread, unless the user
        has set the boxes. Called with the lock held."""
        if self._monitor_missing_set or not self.monitor_chosen:
            return
        from oceanval import model_expr

        found, streams = self.analyze_found, self.monitor_streams
        name, model_variable = next(iter(self.monitor_chosen["variables"].items()))
        try:
            offered, default = monitor_forms.streams_of(model_variable, found["streams"], streams["resolutions"])
        except ValueError:
            return
        pattern = self.monitor_chosen["files"].get(name, default)
        stream = next((stream for stream in found["streams"] if stream["pattern"] == pattern), None)
        if stream is None or not stream["files"]:
            return
        self._monitor_probe_number += 1
        self.monitor_missing_probing = True
        threading.Thread(
            target=self._monitor_probe_thread,
            args=(self._monitor_probe_number, list(stream["files"]), model_expr.names(model_variable)[0]),
            kwargs={"ersem": self._monitor_ersem() and not stream.get("fvcom")},
            name="oceanval-monitor-missing",
            daemon=True,
        ).start()

    def _monitor_ersem(self):
        """Whether the simulation is NEMO-ERSEM output, with 0 where there is
        no water (raw FVCOM output is not: see sim_monitor.ersem_output)."""
        found = self.analyze_found or {}
        return bool(found.get("ersem")) and any(not stream.get("fvcom") for stream in found.get("streams") or [])

    def _monitor_probe_thread(self, number, files, name, ersem=False):
        try:
            value = missing_probe.probe(files, name)
        except Exception:
            value = None
        with self._lock:
            if number != self._monitor_probe_number:
                return
            self.monitor_missing_probing = False
            if self._monitor_missing_set:
                self._notify()
                return
            if value is not None:
                self.monitor_form = dict(self.monitor_form, missing_from=str(value), missing_to=str(value))
            elif ersem:
                # as in validate and Analyze, NEMO-ERSEM output has zeros where there is no water (raw
                # FVCOM's mesh is all water, so its zeros are values: the user's choice, 2026-12-14)
                self.monitor_form = dict(self.monitor_form, missing_from="0", missing_to="0")
            self.monitor_missing_probed = value is not None
            self._notify()

    # ---- the options, and the run ----

    def _monitor_keep_form(self, form):
        """Keep the last page's boxes as sent. Called with the lock held."""
        if not isinstance(form, dict):
            return
        kept = monitor_forms.clean_form(form, self.cwd)
        was = (self.monitor_form["missing_from"], self.monitor_form["missing_to"])
        if (kept["missing_from"], kept["missing_to"]) != was:
            self._monitor_missing_set = True
            self.monitor_missing_probed = False
        self.monitor_form = kept

    def monitor_run(self, form=None, save=False):
        """Write the monitor's script, and run it, or, with save, only write
        it, to be left running from a terminal."""
        from oceanval.app import _path, _shown

        with self._lock:
            if self.view != "monitor_options":
                return 409, {"ok": False, "error": "This step is over."}
            if not self.monitor_chosen:
                return 409, {"ok": False, "error": "Choose the variables first."}
            self._monitor_keep_form(form)
            boxes = self.monitor_form
            errors = {}
            cores, error = analysis_forms.check_cores(boxes["cores"])
            if error:
                errors["cores"] = error
            as_missing, missing_errors = analysis_forms.check_missing(boxes["missing_from"], boxes["missing_to"])
            if missing_errors:
                errors.update(missing_errors)
            seconds, error = monitor_forms.check_minutes(boxes["minutes"])
            if error:
                errors["minutes"] = error
            paths, path_errors = monitor_forms.check_output(boxes, self.cwd)
            errors.update(path_errors)
            if errors:
                self._notify()
                return 400, {"ok": False, "errors": errors, "error": "Some of the boxes need putting right."}
            arguments = monitor_forms.arguments(
                self.analyze_setup, self.monitor_chosen["variables"], self.monitor_chosen["files"],
                cores, as_missing, seconds, paths["out_dir"], paths.get("history_name"), self.monitor_bounds_given,
            )
            script = _path(paths["out"], self.cwd)
            try:
                os.makedirs(os.path.dirname(script) or ".", exist_ok=True)
                with open(script, "w") as file:
                    file.write(monitor_forms.script_text(arguments))
            except OSError as error:
                return 400, {"ok": False, "error": f"The script could not be written: {error}"}
            self.results_dir = paths["out_dir"]
            self.monitor_progress = None
            if save:
                self._script_saved(script)
                return 200, {"ok": True}
            self.view = "running"
            self.status = "starting"
            self.console.clear()
            label_run = (["monitor", script], f"python {_shown(script, self.cwd)}")
        self.start_run(*label_run)
        with self._lock:
            if self.run is not None and self.run.args[:1] == ["monitor"]:
                # the page shows the command that runs it without the window (see App._rerun_command)
                self.script_path = script
                self._notify()
        return 200, {"ok": True}

    def _monitor_news(self, run, news):
        """What the running monitor tells: where each variable has got to."""
        with self._lock:
            if run is not self.run:
                return
            self.monitor_progress = news
            self._notify()

    # ---- Back ----

    def _monitor_back(self, sent):
        """Back from a monitor step, keeping what its boxes hold. Called with
        the lock held. Returns None if the view is not one of them."""
        if self.view == "setup":
            if isinstance(sent.get("form"), dict):
                self.analyze_setup_form = self._analyze_form(sent["form"])
            self.view = "home"
        elif self.view == "monitor_variables":
            # rows made before the read was in are not the user's
            if isinstance(sent.get("rows"), list) and self.monitor_rows is not None:
                self.monitor_rows = monitor_forms.clean_rows(sent["rows"])
            # a read still going is of no use if another directory is chosen next
            if (self.analyze_found or {}).get("status") == "reading":
                self._analyze_reading += 1
                self.analyze_found = None
                self.analyze_setup = None
            self.view = "setup"
        elif self.view == "monitor_bounds":
            if isinstance(sent.get("bounds"), list):
                self.monitor_bounds_typed = monitor_forms.clean_bounds(sent["bounds"])
            self.view = "monitor_variables"
        elif self.view == "monitor_options":
            self._monitor_keep_form(sent.get("form"))
            self.view = "monitor_bounds"
        else:
            return None
        self._notify()
        return True

    # ---- what the page shows ----

    def _monitor_state(self):
        """What the monitor's steps show. Called with the lock held."""
        if self.action != MONITOR:
            return None
        self._monitor_resolve_streams()
        found, streams = self.analyze_found, self.monitor_streams
        ready = bool(found) and found["status"] == "done" and bool(streams) and streams["status"] == "done"
        rows = None
        if ready and self.view == "monitor_variables":
            rows = []
            for row in self.monitor_rows or []:
                offered, default, _ = self._monitor_streams_of(row["model_variable"])
                rows.append(dict(row, streams=offered, default=default))
        progress = self.monitor_progress
        report = None
        if progress and progress.get("report"):
            report = self._report_href("monitor", progress["report"])
        chosen = self.monitor_chosen or {"variables": {}, "files": {}}
        return {
            "found": None if found is None else {
                "status": "reading" if found["status"] == "done" and not ready else found["status"],
                "progress": found["progress"],
                "error": found["error"],
            },
            # the model's variables, for the pop-out of the variables step
            "picker": (found or {}).get("picker") if self.view == "monitor_variables" else None,
            # the names "Your name" offers, with the model variable of each
            "presets": (found or {}).get("presets") or [] if self.view == "monitor_variables" else [],
            "rows": rows,
            "chosen": len(chosen["variables"]),
            # the bounds step's rows, and its boxes as last left
            "bounds_rows": self.monitor_bounds_rows if self.view == "monitor_bounds" else None,
            "bounds_typed": dict(self.monitor_bounds_typed),
            "form": dict(self.monitor_form),
            "missing_probed": self.monitor_missing_probed,
            "missing_probing": self.monitor_missing_probing,
            "nemo_ersem": self._monitor_ersem(),
            "cpu_count": os.cpu_count(),
            "folder": sim_monitor.FOLDER,
            # a monitor in the directory already is carried on from
            "carries_on": monitor_forms.output_folder(
                os.path.join(self.cwd, os.path.expanduser(self.monitor_form["out_dir"] or "."))
            )[1] if self.view == "monitor_options" else False,
            "progress": progress,
            "report_href": report,
        }
