"""The simulation monitor: is a simulation that is running, running away?

monitor() follows the output of a simulation as it is written. For each
variable it is given, and each time step of the files holding it, it keeps

- the mean of the surface, every cell counting the same (no cell areas: it is
  a number to follow, got quickly, not a true mean), and
- the smallest and the largest value over every level and cell,

(see oceanval.monitor_read, which reads them), checks whether the variable
looks to be running away (oceanval.monitor_checks), and builds a report of the
variables with a summary of those that do (oceanval.monitor_report). Then it
waits, and does the same for each file the simulation has finished since, for
as long as it is left running.

What it has read is kept, so nothing is read twice, whenever it is started:

    <out_dir>/oceanval_monitor/
        cache/<variable>.csv   file, step, time, mean, min, max, cells, nonfinite
        cache/files.json       which files each variable's rows are of (their
                               size and time of change, so a file that changes
                               is read again), and how the variable was read
        monitor.json           the variables, how far each has got, and what
                               the checks found
        report/, report.html   the report

A new run never removes this folder: it carries on from it. A variable read
differently from before (another model variable, other files, another range
treated as missing) is read again.

A file still being written is left out until it is finished (see
oceanval.unfinished): only the last file of each stream can be.
"""

import contextlib
import datetime
import json
import multiprocessing
import os
import signal
import time
import webbrowser

import numpy as np
import pandas as pd

from oceanval import model_expr, monitor_bounds, monitor_checks, monitor_read, prompts, unfinished
from oceanval import time_res as time_resolution

FOLDER = "oceanval_monitor"
CACHE = "cache"
INDEX = "files.json"
INFO_FILE = "monitor.json"
REPORT = "report"
REPORT_LINK = "report.html"

# what the cache holds and how it was worked out: raise it when the same
# files would give other numbers, and everything is read again
RULE = 1
COLUMNS = ["file", "step", "time", "mean", "min", "max", "cells", "nonfinite"]

# seconds between two looks for new files
INTERVAL = 300
# how long ago, in seconds, a netCDF-4 file whose header says it is closed must have
# changed to be read (other files wait as long as oceanval.unfinished says)
SETTLE = 120
# while files are being read: seconds between two saves of what has been read, and
# between two builds of the report
SAVE_EVERY = 30
REPORT_EVERY = 600
# the share of the memory free that the workers reading files may fill, and how many
# times the size of a time step one of them is allowed for a variable alone (see memory_for:
# 1.6 were measured on AMM7, 2.0 on SE-NEMO)
MEMORY_SHARE = 0.6
STEP_COPIES = 3

# the states the monitor says it is in
READING = "reading"
WATCHING = "watching"
STOPPED = "stopped"
BUILDING = "building"


class NoOutputYet(ValueError):
    """The simulation has no finished output file yet."""


# ---- the arguments ----


def check_interval(interval):
    if isinstance(interval, bool) or not isinstance(interval, (int, float, np.integer, np.floating)) or not interval > 0:
        raise ValueError("interval, the seconds between two looks for new files, must be a number above 0.")
    return float(interval)


def check_variables(variables, files=None):
    """The rows of the variables to monitor, from variables ({name: model
    variable}) and files ({name: the files to read it from}, see monitor).
    Raises ValueError saying what is wrong."""
    from oceanval.analysis import variable_key

    if not isinstance(variables, dict) or not variables:
        raise ValueError(
            'Give variables, the variables to monitor, as {name: model variable}, e.g. {"Temperature": "votemper"}.'
        )
    if files is not None and not isinstance(files, dict):
        raise ValueError('files must be {name: the files to read it from}, e.g. {"Temperature": "1d"}, or left out.')
    unknown = [name for name in files or {} if name not in variables]
    if unknown:
        raise ValueError(f"files names {', '.join(map(str, unknown))}, which {'is' if len(unknown) == 1 else 'are'} not in variables.")
    rows = []
    keys = {}
    for name, model_variable in variables.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Each variable needs a name.")
        key = variable_key(name)
        if not key:
            raise ValueError(f"The name {name!r} has no letter or digit in it.")
        if key in keys:
            raise ValueError(f"{keys[key]!r} and {name!r} are too alike to tell apart in file names.")
        keys[key] = name
        if not isinstance(model_variable, str) or not model_variable.strip():
            raise ValueError(f"{name}: give the model variable holding it.")
        problem = model_expr.problem(model_variable)
        if problem is not None:
            raise ValueError(f"{name}: {problem}")
        which = (files or {}).get(name)
        if which is not None and (not isinstance(which, str) or not which.strip()):
            raise ValueError(f"{name}: files must say which files, e.g. \"1d\" or \"monthly\".")
        rows.append({
            "name": name.strip(),
            "key": key,
            "model_variable": model_expr.normalise(model_variable),
            "files_asked": which.strip() if which else None,
        })
    return rows


def preset_of(name):
    """The variable OceanVal knows by name (as the window names its presets:
    "Temperature", "Sea surface height", or their own names, "temperature",
    "ssh"), None if it knows none: what the physical limits of
    oceanval.monitor_checks go by."""
    from oceanval import model_types

    wanted = str(name).strip().casefold()
    titles = {}
    try:
        from oceanval.create_recipes import DERIVED_VARIABLES, RECIPE_VARIABLES
        from oceanval.recipes_gui import _title

        for variable in RECIPE_VARIABLES:
            if variable not in DERIVED_VARIABLES:
                titles[variable] = _title(variable)
    except Exception:
        pass
    titles.update(model_types.ANALYSIS_PHYSICS)
    for variable, title in titles.items():
        if wanted in (variable.casefold(), str(title).casefold()):
            return variable
    return None


# ---- the files ----


def _still_written(path, now):
    """Whether path, the last file of its stream, may still be being
    written (see oceanval.unfinished): a netCDF-4 file whose header says it is
    closed has only to have been left alone for SETTLE seconds."""
    try:
        info = os.stat(path)
    except OSError:
        return True
    if info.st_size == 0:
        return True
    age = now - info.st_mtime
    closed = unfinished._closed(path, info.st_size)
    if closed is False:
        return True
    if closed is None:
        return age < unfinished.quiet()
    return age < min(SETTLE, unfinished.quiet())


def finished_files(sim_dir, n_dirs_down, exclude=None, require=None, now=None):
    """The simulation's output files that are finished, by stream, as
    ({pattern: sorted paths}, the files left out as still being written)."""
    from oceanval.create_recipes import _file_pattern, filter_paths, simulation_listing

    now = time.time() if now is None else now
    streams = {}
    for path in filter_paths(simulation_listing(sim_dir, n_dirs_down), exclude, require):
        streams.setdefault(_file_pattern(path), []).append(path)
    left_out = []
    for pattern, paths in streams.items():
        paths.sort()
        if _still_written(paths[-1], now):
            left_out.append(paths.pop())
    return {pattern: paths for pattern, paths in streams.items() if paths}, sorted(left_out)


def _main_streams(holding):
    """Those of the streams holding a variable that are the run's output,
    not a file or two made from it: at least a tenth as many files as the
    largest (all of them, if none has two)."""
    most = max(len(stream["files"]) for stream in holding)
    least = max(2, most / 10)
    main = [stream for stream in holding if len(stream["files"]) >= least]
    return main or holding


def choose_stream(holding, asked, time_res_of):
    """The stream a variable is read from, of those holding it: the one
    asked for (its pattern, e.g. "amm7_1d_**_**_grid_T.nc", or its time
    resolution, "1d", "monthly"), else the coarsest of the run's output, as
    it is the least to read, then the one with the most files. Returns
    (stream, time_res). Raises ValueError if what is asked for is not there."""
    resolutions = {stream["pattern"]: time_res_of(stream) for stream in holding}
    if asked:
        chosen = [stream for stream in holding if stream["pattern"] == asked]
        if not chosen:
            chosen = [stream for stream in holding if (resolutions[stream["pattern"]] or "") == asked]
        if not chosen:
            there = ", ".join(
                f"{stream['pattern']} ({resolutions[stream['pattern']] or 'time resolution not known'})"
                for stream in holding
            )
            raise ValueError(f"no files {asked!r} hold it. It is in: {there}.")
        holding = chosen
    else:
        holding = _main_streams(holding)
    ranked = sorted(
        holding,
        key=lambda stream: (
            -time_resolution.sort_key(resolutions[stream["pattern"]] or time_resolution.MONTHLY),
            -len(stream["files"]),
            stream["pattern"],
        ),
    )
    return ranked[0], resolutions[ranked[0]["pattern"]]


def streams_holding(model_variable, found):
    """The streams of found (see oceanval.analysis.streams) holding the model
    variable, each with its time resolution: what a variable of the monitor
    can be read from, coarsest first, as [{"pattern", "time_res", "files": how
    many}]. Raises ValueError as oceanval.analysis.place does."""
    from oceanval import analysis

    holding = analysis.place(model_variable, found)
    rows = [
        {
            "pattern": stream["pattern"],
            "time_res": analysis.stream_time_res(stream["files"], bool(stream.get("fvcom"))),
            "files": len(stream["files"]),
        }
        for stream in holding
    ]
    return sorted(
        rows,
        key=lambda row: (-time_resolution.sort_key(row["time_res"] or time_resolution.MONTHLY), -row["files"], row["pattern"]),
    )


def locate(rows, sim_dir, n_dirs_down, exclude=None, require=None, as_missing=None):
    """Find, for each row (see check_variables), the files it is read from
    and how: its "pattern" (see finished_files), "time_res", "units",
    "long_name", "levels", "parts" (the model variables), "tree" (how they are
    put together, None for one alone), "surface" (see
    oceanval.monitor_read.surface_plan), "preset" and "as_missing". Raises
    NoOutputYet if the simulation has no finished file, and ValueError, naming
    the variable, for one that cannot be read."""
    from oceanval import analysis

    by_pattern, _ = finished_files(sim_dir, n_dirs_down, exclude, require)
    paths = sorted(path for paths in by_pattern.values() for path in paths)
    if not paths:
        raise NoOutputYet(f"No finished output file was found {n_dirs_down} directories below {sim_dir}.")
    found = analysis.streams(sim_dir, n_dirs_down, exclude, require, paths=paths)
    if not found:
        raise ValueError(f"None of the output files {n_dirs_down} directories below {sim_dir} could be read.")
    if as_missing is None and ersem_output(found):
        # NEMO-ERSEM writes 0 where there is no water (land, below the sea bed), as validate and Analyze assume
        as_missing = 0.0
    resolutions = {}

    def time_res_of(stream):
        if stream["pattern"] not in resolutions:
            resolutions[stream["pattern"]] = analysis.stream_time_res(stream["files"], bool(stream.get("fvcom")))
        return resolutions[stream["pattern"]]

    for row in rows:
        name = row["name"]
        try:
            holding = analysis.place(row["model_variable"], found)
            stream, resolution = choose_stream(holding, row.get("files_asked"), time_res_of)
            about = analysis.describe_variable(row["model_variable"], stream)
            parts = analysis.model_variable_names(row["model_variable"])
            alone = model_expr.kind(row["model_variable"]) == model_expr.NAME
            if stream.get("fvcom") and len(parts) > 1:
                same_place_on_mesh(stream["files"][0], parts)
            row.update(
                pattern=stream["pattern"],
                time_res=resolution,
                units=about["units"],
                long_name=about["long_name"],
                levels=int(about["levels"]),
                parts=list(parts),
                tree=None if alone else model_expr.tree(row["model_variable"]),
                as_missing=_missing_range(as_missing),
                preset=preset_of(name),
                sample=stream["files"][0],
            )
            row["surface"] = monitor_read.surface_plan(stream["files"][0], row["parts"], row["levels"], row["as_missing"])
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from None
    return rows


def same_place_on_mesh(path, parts):
    """Check that the model variables parts, of a sum or formula in the raw
    FVCOM file at path, are on the same part of its mesh (its nodes or its
    elements) and on the same vertical dimension (its sigma layers, its sigma
    levels, or none), as the monitor works them out cell by cell. Raises
    ValueError if not."""
    from oceanval import fvcom

    fvcom.location(path, parts)
    vertical = fvcom.vertical(path, parts)
    if len(set(vertical.values())) > 1:
        said = {fvcom.SIGLAY: "the sigma layers", fvcom.SIGLEV: "the sigma levels", None: "no vertical dimension"}
        raise ValueError(
            " and ".join(f"{name} ({said[dim]})" for name, dim in vertical.items())
            + " are not all on the same levels of the FVCOM mesh, so cannot be used together."
        )


def ersem_output(found):
    """Whether the streams found (see oceanval.analysis.streams) are NEMO-ERSEM
    output, which has 0 where there is no water. Raw FVCOM output is left out
    of it: every cell of its mesh is water, so an ERSEM 0 in it is a value (the
    user's choice, 2026-12-14)."""
    from oceanval.recipes_gui import is_likely_nemo_ersem

    return is_likely_nemo_ersem({name for stream in found if not stream.get("fvcom") for name in stream["variables"]})


def attach_bounds(rows, given=None):
    """Give each row (located, see locate) its credible "bounds" (see
    oceanval.monitor_bounds): the user's own where given ({name: (lowest,
    highest)}, or None for none, see monitor_bounds.check_given), otherwise the
    literature's for a variable OceanVal recognises, in the row's units."""
    given = given or {}
    for row in rows:
        if row["name"] in given:
            pair = given[row["name"]]
            row["bounds"] = monitor_bounds.off(row["units"]) if pair is None else monitor_bounds.own(pair[0], pair[1], row["units"])
        else:
            row["bounds"] = monitor_bounds.bounds_for(row["preset"], row["model_variable"], row["units"], row["long_name"])
    return rows


def _missing_range(as_missing):
    """as_missing (a number, or [from, to], see oceanval.analysis.check_as_missing) as [from, to], or None."""
    if as_missing is None:
        return None
    if isinstance(as_missing, (list, tuple)):
        return [float(as_missing[0]), float(as_missing[-1])]
    return [float(as_missing), float(as_missing)]


def spec_of(row):
    """What oceanval.monitor_read.read needs of a row."""
    return {key: row[key] for key in ("key", "parts", "tree", "levels", "surface", "as_missing")}


def definition_of(row):
    """What a variable's kept rows depend on: with another, they are read again."""
    return {
        "model_variable": row["model_variable"],
        "pattern": row["pattern"],
        "as_missing": row["as_missing"],
        "surface": row["surface"],
    }


# ---- what has been read ----


def _write(path, text):
    from oceanval import _write_atomically

    _write_atomically(path, text)


class Cache:
    """What the monitor has read of the simulation in sim_dir, kept in folder."""

    def __init__(self, folder, sim_dir):
        self.folder = folder
        self.sim_dir = os.path.abspath(sim_dir)
        self.variables = {}
        self.frames = {}
        self.changed = set()
        self._load()

    def _load(self):
        try:
            with open(os.path.join(self.folder, INDEX)) as file:
                index = json.load(file)
        except (OSError, ValueError):
            return
        if not isinstance(index, dict) or index.get("rule") != RULE or index.get("sim_dir") != self.sim_dir:
            return
        variables = index.get("variables")
        if isinstance(variables, dict):
            self.variables = variables

    def _csv(self, key):
        return os.path.join(self.folder, f"{key}.csv")

    def relative(self, path):
        return os.path.relpath(path, self.sim_dir)

    def use(self, row):
        """Take up what was kept of row's variable, if it was read as row says
        it is now; otherwise it starts with nothing."""
        key = row["key"]
        kept = self.variables.get(key)
        frame = None
        if isinstance(kept, dict) and kept.get("definition") == definition_of(row) and isinstance(kept.get("files"), dict):
            try:
                frame = pd.read_csv(self._csv(key), dtype={"file": str, "time": str})
                if list(frame.columns) != COLUMNS:
                    frame = None
            except (OSError, ValueError):
                frame = None if any(len(entry) < 3 for entry in kept["files"].values()) else pd.DataFrame(columns=COLUMNS)
        if frame is None:
            self.variables[key] = {"definition": definition_of(row), "files": {}}
            frame = pd.DataFrame(columns=COLUMNS)
            self.changed.add(key)
        self.frames[key] = frame

    def is_read(self, key, path, stamp):
        """Whether path, as it is now (stamp: its size and time of change), has been read for key."""
        entry = self.variables[key]["files"].get(self.relative(path))
        return entry is not None and list(entry[:2]) == list(stamp)

    def add(self, key, path, stamp, rows=None, error=None):
        """Keep the rows read from path for key (or why it could not be read),
        in place of any kept before."""
        relative = self.relative(path)
        frame = self.frames[key]
        if len(frame) and relative in self.variables[key]["files"]:
            frame = frame[frame["file"] != relative]
        if rows:
            new = pd.DataFrame([{"file": relative, **row} for row in rows], columns=COLUMNS)
            frame = new if not len(frame) else pd.concat([frame, new], ignore_index=True)
        self.frames[key] = frame
        self.variables[key]["files"][relative] = list(stamp) + ([str(error)] if error else [])
        self.changed.add(key)

    def counts(self, key, paths):
        """(read, failed) of paths for key."""
        files = self.variables[key]["files"]
        entries = [files.get(self.relative(path)) for path in paths]
        return (
            sum(1 for entry in entries if entry is not None and len(entry) < 3),
            sum(1 for entry in entries if entry is not None and len(entry) >= 3),
        )

    def failures(self, key):
        return {name: entry[2] for name, entry in self.variables[key]["files"].items() if len(entry) >= 3}

    def frame(self, key):
        return self.frames[key]

    def save(self):
        """Write what has changed since the last save."""
        if not self.changed:
            return
        os.makedirs(self.folder, exist_ok=True)
        for key in sorted(self.changed):
            # by file and time step, whatever order the workers read the files in
            self.frames[key] = self.frames[key].sort_values(["file", "step"], kind="stable", ignore_index=True)
            _write(self._csv(key), self.frames[key].to_csv(index=False))
        index = {"rule": RULE, "sim_dir": self.sim_dir, "variables": {key: self.variables[key] for key in self.frames}}
        _write(os.path.join(self.folder, INDEX), json.dumps(index))
        self.changed = set()


def load_series(folder, key):
    """The rows kept of the variable key in the monitor's folder, in time
    order (see oceanval.monitor_checks.with_times): what the report reads."""
    frame = pd.read_csv(os.path.join(folder, CACHE, f"{key}.csv"), dtype={"file": str, "time": str})
    return monitor_checks.with_times(frame)


def load(folder):
    """The monitor's info (monitor.json) in its folder."""
    with open(os.path.join(folder, INFO_FILE)) as file:
        return json.load(file)


# ---- reading ----


def _stamp(path):
    info = os.stat(path)
    return [info.st_size, info.st_mtime_ns]


def memory_for(row):
    """The memory a worker needs to read the variable of row, measured on AMM7
    and SE-NEMO (2026-12-11): a time step of each of its parts as the file
    holds it, another that HDF5 decompresses the step into, one to spare, and
    the slabs the numbers are worked out in (see monitor_read._slabs)."""
    step = monitor_read.step_bytes(row["sample"], row["parts"])
    parts = len(row["parts"])
    return step * (parts + STEP_COPIES - 1) + monitor_read.SLAB_CELLS * 8 * (2 * parts + 6)


def workers_for(cores, rows):
    """How many processes read files at once: cores, or fewer if the memory
    free would not hold what that many need for the largest variable."""
    if cores <= 1:
        return 1
    try:
        import psutil

        free = psutil.virtual_memory().available
        most = max((memory_for(row) for row in rows), default=0)
        if most > 0:
            return max(1, min(int(cores), int(free * MEMORY_SHARE // most)))
    except Exception:
        pass
    return int(cores)


def _worker_starts():
    # a forked worker has the monitor's own answer to SIGTERM (see _stopped_cleanly),
    # and to Ctrl+C: it is the monitor that stops its workers
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _pool(workers):
    # forked where it can be, so a worker has nothing to import
    methods = multiprocessing.get_all_start_methods()
    context = multiprocessing.get_context("fork" if "fork" in methods else "spawn")
    return context.Pool(workers, initializer=_worker_starts)


class _Stop(BaseException):
    """The monitor was told to stop (SIGTERM, as the window's Stop sends)."""


@contextlib.contextmanager
def _stopped_cleanly():
    """SIGTERM raises _Stop inside the block, so what has been read is saved.
    Only the first does: one that comes while the monitor is stopping (timeout
    and some schedulers send two) must not stop the saving."""
    told = []

    def stop(signum, frame):
        if not told:
            told.append(signum)
            raise _Stop()

    try:
        previous = signal.signal(signal.SIGTERM, stop)
    except ValueError:
        # not the main thread
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _say(text):
    print(f"OceanVal monitor: {text}", flush=True)


class _Monitor:
    """One monitor at work: the rows, the cache, and what it tells."""

    def __init__(self, rows, settings, folder, report, view):
        self.rows = rows
        self.settings = settings
        self.folder = folder
        self.report = report
        self.view = view
        self.cache = Cache(os.path.join(folder, CACHE), settings["sim_dir"])
        for row in rows:
            self.cache.use(row)
        self.assessed = {}
        self.found = {row["key"]: 0 for row in rows}
        self.left_out = []
        self.state = READING
        self.checked = None
        self.landing = None
        self.report_built = None
        self.report_keys = set()
        self.told = 0.0
        self.reading = set()

    # ---- what it knows ----

    def assess_row(self, row):
        return monitor_checks.assess(
            self.cache.frame(row["key"]), row["preset"], row["units"], monitor_bounds.usable(row.get("bounds"))
        )

    def assess(self, keys=None):
        for row in self.rows:
            if keys is None or row["key"] in keys or row["key"] not in self.assessed:
                self.assessed[row["key"]] = self.assess_row(row)

    def variables(self, by_pattern=None):
        described = []
        for row in self.rows:
            key = row["key"]
            if by_pattern is not None:
                paths = by_pattern.get(row["pattern"], [])
                self.found[key] = len(paths)
                read, failed = self.cache.counts(key, paths)
                row["read"], row["failed"] = read, failed
            assessed = self.assessed.get(key) or self.assess_row(row)
            described.append({
                "name": row["name"],
                "key": key,
                "model_variable": row["model_variable"],
                "pattern": row["pattern"],
                "time_res": row["time_res"],
                "units": row["units"],
                "long_name": row["long_name"],
                "levels": row["levels"],
                "preset": row["preset"],
                "bounds": row.get("bounds"),
                "surface": row["surface"],
                "files": {"found": self.found[key], "read": row.get("read", 0), "failed": row.get("failed", 0)},
                "failures": self.cache.failures(key),
                "reading": key in self.reading,
                **assessed,
            })
        return described

    def info(self, by_pattern=None):
        from oceanval import __version__

        return {
            "version": 1,
            "oceanval": __version__,
            "updated": datetime.datetime.now().isoformat(timespec="seconds"),
            "state": self.state,
            "checked": self.checked,
            **self.settings,
            "left_out": [os.path.basename(path) for path in self.left_out],
            "report": self.landing,
            "variables": self.variables(by_pattern),
        }

    def save(self, by_pattern=None):
        """Save what has been read, and say where things stand: to
        monitor.json, and to the window if there is one."""
        self.cache.save()
        info = self.info(by_pattern)
        os.makedirs(self.folder, exist_ok=True)
        _write(os.path.join(self.folder, INFO_FILE), json.dumps(info, indent=1))
        self.tell(info)
        return info

    def tell(self, info=None):
        info = self.info() if info is None else info
        self.told = time.monotonic()
        prompts.tell({
            "kind": "monitor",
            "state": info["state"],
            "checked": info["checked"],
            "updated": info["updated"],
            "left_out": info["left_out"],
            "report": info["report"],
            "variables": [
                {
                    "key": one["key"],
                    "name": one["name"],
                    "time_res": one["time_res"],
                    "found": one["files"]["found"],
                    "read": one["files"]["read"],
                    "failed": one["files"]["failed"],
                    "reading": one["reading"],
                    "latest": one["latest"],
                    "status": one["status"],
                    "reason": one["findings"][0]["text"] if one["findings"] else "",
                }
                for one in info["variables"]
            ],
        })

    # ---- the report ----

    def build_report(self, by_pattern=None, force=False):
        if not self.report:
            return
        if not force and not self.report_keys and self.landing is not None:
            return
        from oceanval import monitor_report

        was = self.state
        self.state = BUILDING
        info = self.save(by_pattern)
        try:
            first = self.landing is None
            self.landing = monitor_report.build(self.folder, info, None if first else self.report_keys)
            self.report_keys = set()
            self.report_built = time.monotonic()
            if first and self.landing:
                _say(f"The report is {os.path.join(self.folder, REPORT_LINK)}")
                if self.view:
                    webbrowser.open("file://" + os.path.abspath(self.landing))
        except Exception as error:
            _say(f"The report could not be built: {type(error).__name__}: {error}")
        finally:
            self.state = was

    # ---- one look at the simulation ----

    def look(self, cores):
        """Read every finished file not read yet. Returns how many were read."""
        settings = self.settings
        by_pattern, self.left_out = finished_files(
            settings["sim_dir"], settings["n_dirs_down"], settings["exclude"], settings["require"]
        )
        self.checked = datetime.datetime.now().isoformat(timespec="seconds")
        stamps = {}
        tasks = {}
        for row in self.rows:
            for path in by_pattern.get(row["pattern"], []):
                if path not in stamps:
                    try:
                        stamps[path] = _stamp(path)
                    except OSError:
                        continue
                if not self.cache.is_read(row["key"], path, stamps[path]):
                    tasks.setdefault(path, []).append(row)
        if not tasks:
            self.state = WATCHING
            self.assess()
            self.save(by_pattern)
            if self.landing is None or self.report_keys:
                self.build_report(by_pattern, force=self.landing is None)
                self.save(by_pattern)
            return 0
        self.state = READING
        self.reading = {row["key"] for rows in tasks.values() for row in rows}
        self.assess()
        self.save(by_pattern)
        paths = sorted(tasks)
        count = len(paths)
        _say(f"Reading {count} file{'' if count == 1 else 's'}")
        work = [(path, [spec_of(row) for row in tasks[path]]) for path in paths]
        workers = min(workers_for(cores, [row for rows in tasks.values() for row in rows]), count)
        saved = time.monotonic()
        touched = set()
        pool = _pool(workers) if workers > 1 else None
        try:
            # each file is kept as soon as it is read: a quick one does not wait for a slow one before it
            answers = pool.imap_unordered(monitor_read.read_task, work) if pool is not None else map(monitor_read.read_task, work)
            for done, (path, found, error) in enumerate(answers, start=1):
                for row in tasks[path]:
                    key = row["key"]
                    answer = {"error": error} if found is None else found.get(key, {"error": "it was not read"})
                    self.cache.add(key, path, stamps[path], answer.get("rows"), answer.get("error"))
                    touched.add(key)
                now = time.monotonic()
                if now - saved >= SAVE_EVERY and done < count:
                    saved = now
                    self.assess(touched)
                    self.report_keys |= touched
                    touched = set()
                    self.save(by_pattern)
                    if self.report_built is None or now - self.report_built >= REPORT_EVERY:
                        self.build_report(by_pattern, force=True)
                elif now - self.told >= 1:
                    # how far the reading has got, without writing anything
                    for row in self.rows:
                        row["read"], row["failed"] = self.cache.counts(row["key"], by_pattern.get(row["pattern"], []))
                    self.tell()
        finally:
            if pool is not None:
                pool.terminate()
                pool.join()
            self.reading = set()
            self.assess(touched)
            self.report_keys |= touched
            self.state = WATCHING
            self.save(by_pattern)
        self.build_report(by_pattern, force=True)
        self.save(by_pattern)
        return count


def monitor(
    sim_dir=None,
    variables=None,
    n_dirs_down=2,
    exclude=None,
    require=None,
    cores=None,
    out_dir=".",
    files=None,
    as_missing=None,
    interval=INTERVAL,
    watch=True,
    report=True,
    view=True,
    name=None,
    bounds=None,
):
    """
    Monitor a simulation as it runs, to see whether it is running away.

    For each variable, and each time step of the output files holding it, the
    mean of the surface (every cell counting the same, or every node or element
    of a raw FVCOM mesh: cell areas are not used, for speed) and the minimum and
    maximum over every level and cell are
    kept, checked, and plotted in an HTML report with a summary of the variables
    that look to be running away. Each file is read once, when the simulation
    has finished writing it; what is read is kept in
    <out_dir>/oceanval_monitor/cache, so a monitor started again carries on
    from where it was.

    Parameters
    -------------
    sim_dir : str
        The directory the simulation's output is in.
    variables : dict
        The variables to monitor, as {name: model variable}, e.g.
        {"Temperature": "votemper", "Chlorophyll": "P1_Chl+P2_Chl"}. A model
        variable can be a sum or a formula of the model's, as in analyze().
        A name OceanVal knows ("Temperature", "Salinity", "Nitrate", ...) is
        also checked against the values a sea can have.
    n_dirs_down : int
        How many directories below sim_dir the output files are.
    exclude, require : list of str
        File names containing any word of exclude are skipped; with require,
        only file names containing all its words are used.
    cores : int
        The number of cores OceanVal may use to read files. It must be given.
    out_dir : str
        Where the oceanval_monitor folder is made (or carried on from).
    files : dict
        Which files a variable is read from, where several sets hold it, as
        {name: "1d"} (a time resolution: "monthly", "1d", "5d", ...) or
        {name: the files' pattern, e.g. "amm7_1d_**_**_grid_T.nc"}. A variable
        not named is read from the coarsest output holding it (monthly means,
        where there are any), the least to read.
    as_missing : float or list
        A value, or a [minimum, maximum] range, treated as missing, as well as
        the files' own missing values (e.g. 0 for a model that writes 0 on land).
        Left out, 0 is treated as missing in NEMO-ERSEM output, which writes 0
        on land and below the sea bed, but not in raw FVCOM output (FVCOM-ERSEM
        included), whose every cell is water; there, a mean with FVCOM's fill
        value averaged into it (a node dry for part of the time) is left out
        instead. Values of 1e19 or more in size are always left out: they are missing
        values a file does not declare, or numbers that have blown up, and are
        counted with the values that are not finite.
    interval : float
        The seconds between two looks for new files.
    watch : bool
        True to keep going until stopped (Ctrl+C). False to read what is
        finished now, build the report and return.
    report : bool
        Whether the report is built.
    view : bool
        Whether the report is opened in a browser when it is first built.
    name : str
        A name to keep the report under in the OceanVal history, or None.
    bounds : dict
        Credible bounds of the variables' minimum and maximum, in the model's
        units, as {name: (lowest, highest)}: a maximum above the highest, or a
        minimum below the lowest, by more than a tenth of the range between
        them is worth a look, and by more than the whole range is running
        away. A variable OceanVal recognises (by its name, or its model
        variable: ERSEM's, MEDUSA's and the usual physics names) has bounds
        from the literature, converted into the model's units; those given
        here replace them, and {name: None} leaves a variable unbounded. They
        are drawn on the report's figures of the minimum and maximum.

    Returns
    -------------
    str
        The path of the report's first page (of the monitor's folder, with
        report=False), once it stops.
    """
    from oceanval import user_cache
    from oceanval.analysis import check_as_missing

    if isinstance(cores, bool) or not isinstance(cores, (int, np.integer)) or cores < 1:
        raise ValueError("Give cores, the number of cores OceanVal may use, a whole number of 1 or more.")
    if sim_dir is None:
        raise ValueError("Give sim_dir, the directory the simulation's output is in.")
    if not os.path.isdir(sim_dir):
        raise ValueError(f"There is no directory {sim_dir}.")
    try:
        n_dirs_down = int(n_dirs_down)
    except (TypeError, ValueError):
        raise ValueError("n_dirs_down must be a whole number, 0 or more.")
    if isinstance(exclude, str):
        exclude = [exclude]
    if isinstance(require, str):
        require = [require]
    for what, value in (("watch", watch), ("report", report), ("view", view)):
        if not isinstance(value, (bool, np.bool_)):
            raise ValueError(f"{what} must be True or False.")
    interval = check_interval(interval)
    as_missing = check_as_missing(as_missing)
    rows = check_variables(variables, files)
    given_bounds = monitor_bounds.check_given(bounds, {row["name"] for row in rows})
    sim_dir = os.path.abspath(sim_dir)
    out_dir = os.path.abspath(out_dir or ".")
    if os.path.isfile(out_dir):
        raise ValueError(f"out_dir, {out_dir}, is a file, not a directory.")
    folder = os.path.join(out_dir, FOLDER)
    user_cache.require_free_history_name("monitor", name, os.path.join(folder, REPORT_LINK))

    with _stopped_cleanly():
        waited = False
        while True:
            try:
                locate(rows, sim_dir, n_dirs_down, exclude, require, as_missing)
                attach_bounds(rows, given_bounds)
                if as_missing is None and rows[0]["as_missing"] is not None:
                    as_missing = rows[0]["as_missing"][0]
                    _say("This is NEMO-ERSEM output: 0 is treated as missing (land, below the sea bed).")
                break
            except NoOutputYet as error:
                if not watch:
                    raise
                if not waited:
                    _say(f"{error} Waiting for the first.")
                    prompts.tell({"kind": "monitor", "state": WATCHING, "variables": [], "waiting": True})
                    waited = True
                try:
                    time.sleep(interval)
                except (KeyboardInterrupt, _Stop):
                    _say("Stopped")
                    return folder

        settings = {
            "sim_dir": sim_dir,
            "n_dirs_down": n_dirs_down,
            "exclude": list(exclude or []),
            "require": list(require or []),
            "as_missing": as_missing,
            "interval": interval,
            "watch": bool(watch),
        }
        at_work = _Monitor(rows, settings, folder, bool(report), bool(view))
        user_cache.record_sim_dir(sim_dir)
        recorded = False
        try:
            while True:
                at_work.look(int(cores))
                if not recorded and at_work.landing:
                    user_cache.keep_work("monitor", name, os.path.join(folder, REPORT_LINK), at_work.landing)
                    recorded = True
                if not watch:
                    break
                time.sleep(interval)
        except (KeyboardInterrupt, _Stop):
            _say("Stopped")
        finally:
            at_work.state = STOPPED
            with contextlib.suppress(Exception):
                info = at_work.save()
                if at_work.landing and watch:
                    # the note at the top of its pages says the monitor is no longer looking
                    from oceanval import monitor_report

                    monitor_report.bind(folder, info)
    return at_work.landing or folder
