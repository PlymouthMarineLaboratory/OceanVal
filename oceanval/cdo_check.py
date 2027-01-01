"""Run `cdo sinfo` on every model file, in the background, once the files are
identified.

`cdo sinfo file.nc` must never segfault. A file that makes it do so cannot be
worked with by OceanVal (every step reads the model's files with CDO), and it
points at the data itself: it may not be CF-compliant. Nothing is done with the
output of sinfo, only whether CDO survived reading the file.

The window starts a check when a simulation is chosen (see
App._start_cdo_check) and blocks everything after it if a file fails; matchup(),
analyze() and compare_simulations() start one when they have found their files
and raise an error before doing any work if one fails (see require). A run the
window started leaves it to the window (prompts.news_marker()).

unreadable() is another matter: a file CDO survives, but with a variable that it
skips or cannot open, though its header lists it and the viewer draws it. It
says why, in words for the user, so that nothing is said to be missing that is there.
"""

import contextlib
import os
import signal
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

from oceanval import file_workers, netcdf_lock, processes, prompts

# where to find other versions of CDO
LINK = "https://anaconda.org/conda-forge/cdo"
# the longest one file is given, in seconds: a file that takes longer is not
# said to have failed
TIMEOUT = 300
# the files named in the message
LISTED = 5
# set False to turn the check off (the tests do, those of this module excepted)
ENABLED = True

OK = "ok"
SEGFAULT = "segfault"
# CDO ended with an error that is not a crash (not a netCDF file, say)
ERROR = "error"
# it could not be run (no cdo), or took too long, or was stopped
UNKNOWN = "unknown"


def _workers():
    """How many files are looked at at once (file_workers.workers)."""
    return file_workers.workers()


def crashed(returncode, stderr=""):
    """Whether a process that ended with returncode and printed stderr
    segfaulted: the signal it died of (-11), the shell's 128 + 11, or CDO or
    the shell saying so."""
    return returncode in (-signal.SIGSEGV, 128 + signal.SIGSEGV) or "segmentation fault" in (
        stderr or ""
    ).lower()


def message(faulty, total, mend=None):
    """What to tell the user when `cdo sinfo` segfaulted on the files faulty,
    of total checked. mend: what mending(faulty) says, if anything."""
    shown = [os.path.basename(path) if len(faulty) > 1 else path for path in faulty[:LISTED]]
    more = len(faulty) - len(shown)
    names = ", ".join(shown) + (f" and {more} more" if more > 0 else "")
    files = "file" if total == 1 else "files"
    return (
        f"`cdo sinfo` segfaulted on {len(faulty)} of {total} model {files} ({names}). "
        "OceanVal will not work with these files, as it reads them with CDO. "
        "This indicates that the data could potentially not be CF-compliant. "
        f"Try changing the CDO version: {LINK}"
        + (f"\nOr {mend[0][0].lower()}{mend[0][1:]}, in each file, with: {mend[1]}" if mend else "")
    )


# how many names of a coordinates attribute CDO reads
COORDINATES_READ = 5


def mending(faulty):
    """(what to do, the command that does it) if a file in faulty is one CDO 2.6.5 is known to crash on, else None. CDO reads
    the first COORDINATES_READ names of a variable's coordinates attribute, and crashes if they have its longitudes and not
    its latitudes, or the other way round, when those are named after them: xarray names every coordinate of a file, so
    ROMS output saved with it can be like this. Reads headers: not to be called with the window's lock held."""
    import netCDF4

    for path in faulty[:LISTED]:
        try:
            with netcdf_lock.LOCK, netCDF4.Dataset(path) as data:
                wrong = {}
                for name, variable in data.variables.items():
                    named = str(getattr(variable, "coordinates", "")).split()
                    places = {}
                    for key in named:
                        units = str(getattr(data.variables.get(key), "units", "")).lower()
                        for side in ("east", "north"):
                            if units.startswith("degree") and units.endswith(side):
                                places.setdefault(side, key)
                    if len(places) == 2 and sum(key in named[:COORDINATES_READ] for key in places.values()) == 1:
                        wrong[name] = f"{places['east']} {places['north']}"
        except Exception:  # noqa: BLE001 - there is nothing to add to what is said
            continue
        if wrong:
            edits = " ".join(f'-a coordinates,{name},o,c,"{places}"' for name, places in wrong.items())
            return "Name only the longitudes and latitudes in the coordinates attribute", f"ncatted {edits} in.nc out.nc"
    return None


class Check:
    """Run `cdo sinfo` on paths in a thread, a few at a time.

    on_fault(path) is called from the thread for the first file that segfaults
    (the others are looked at after it, so that all are known), and done(self)
    when every file has been looked at. results is {path: {"status",
    "returncode", "stderr"}} (stderr only for files that did not end well).
    Nothing here raises."""

    def __init__(self, paths, on_fault=None, done=None, workers=None, timeout=None):
        self.paths = list(dict.fromkeys(os.fspath(path) for path in paths))
        self.on_fault = on_fault
        self.done = done
        self.workers = workers or _workers()
        self.timeout = TIMEOUT if timeout is None else timeout
        self.results = {}
        self.cancelled = False
        self._finished = threading.Event()
        self._lock = threading.Lock()
        self._running = set()
        self._told = False

    def start(self):
        threading.Thread(target=self._run, name="oceanval-cdo-check", daemon=True).start()
        return self

    @property
    def finished(self):
        return self._finished.is_set()

    @property
    def faulty(self):
        """The files that segfaulted so far, in the order given."""
        with self._lock:
            return [path for path in self.paths if self.results.get(path, {}).get("status") == SEGFAULT]

    @property
    def total(self):
        return len(self.paths)

    def message(self):
        """What to tell the user, or None if no file has segfaulted."""
        faulty = self.faulty
        return message(faulty, self.total, mending(faulty)) if faulty else None

    def wait(self, timeout=None):
        """Wait for every file to be looked at. Returns whether they have been."""
        return self._finished.wait(timeout)

    def cancel(self):
        self.cancelled = True
        with self._lock:
            running = list(self._running)
        for process in running:
            self._kill(process)

    @staticmethod
    def _kill(process):
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.killpg(process.pid, signal.SIGKILL)

    def _run(self):
        try:
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                list(pool.map(self._one, self.paths))
        except Exception:
            pass
        finally:
            self._finished.set()
            if self.done is not None and not self.cancelled:
                with contextlib.suppress(Exception):
                    self.done(self)

    def _one(self, path):
        if self.cancelled:
            return
        result = {"status": UNKNOWN, "returncode": None, "stderr": ""}
        try:
            process = processes.Popen(
                ["cdo", "sinfo", path],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        except OSError:
            # no cdo to run
            process = None
        if process is not None:
            with self._lock:
                self._running.add(process)
            try:
                try:
                    _, stderr = process.communicate(timeout=self.timeout)
                except subprocess.TimeoutExpired:
                    self._kill(process)
                    process.communicate()
                else:
                    code = process.returncode
                    if crashed(code, stderr):
                        status = SEGFAULT
                    elif code == 0:
                        status = OK
                    elif self.cancelled:
                        status = UNKNOWN
                    else:
                        status = ERROR
                    result = {
                        "status": status,
                        "returncode": code,
                        "stderr": "" if status == OK else (stderr or "")[-500:],
                    }
            finally:
                with self._lock:
                    self._running.discard(process)
        with self._lock:
            self.results[path] = result
            first = result["status"] == SEGFAULT and not self._told
            if first:
                self._told = True
        if first and self.on_fault is not None and not self.cancelled:
            with contextlib.suppress(Exception):
                self.on_fault(path)


def start(paths):
    """Start a check of the files paths for a function of the package, or
    return None: when the check is off, there are no files, or the window
    that started this run has checked them already."""
    # a web address is not a file CDO is asked about
    paths = [path for path in paths if not str(path).lower().startswith(("http://", "https://"))]
    if not ENABLED or not paths or prompts.news_marker() is not None:
        return None
    return Check(paths).start()


def require(check):
    """Wait for check (from start; None is nothing to wait for) to finish and
    raise a ValueError saying what is wrong if `cdo sinfo` segfaulted on a
    file."""
    if check is None:
        return
    check.wait()
    text = check.message()
    if text:
        raise ValueError(text)


# ---- why CDO cannot read a variable ----

# what `cdo showname` said, by file, its size and its modification time
_shown = {}
# the most dimensions of a variable CDO reads: time, a vertical one and two horizontal
MOST_DIMENSIONS = 4


def _is_address(path):
    return str(path).lower().startswith(("http://", "https://"))


def _showname(path):
    """(names, returncode, stderr) of `cdo showname`, which reads the header
    only, or None if it could not be run, took too long or crashed (which is
    for require to say)."""
    try:
        stat = os.stat(path)
    except OSError:
        return None
    key = (os.path.abspath(path), stat.st_size, stat.st_mtime_ns)
    if key in _shown:
        return _shown[key]
    try:
        process = processes.Popen(
            ["cdo", "-s", "showname", path],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        stdout, stderr = process.communicate(timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        Check._kill(process)
        process.communicate()
        return None
    if crashed(process.returncode, stderr):
        return None
    _shown[key] = (set(stdout.split()), process.returncode, stderr or "")
    return _shown[key]


def _header(path):
    """{name: {"dims", "text", "time", "vertical"}} of the variables of a
    file, and the sizes of its dimensions, from its header."""
    import netCDF4

    with netcdf_lock.LOCK, netCDF4.Dataset(path) as data:
        variables = {}
        for name, variable in data.variables.items():
            said = {key: str(getattr(variable, key, "")) for key in ("units", "axis", "positive", "standard_name")}
            variables[name] = {
                "dims": tuple(variable.dimensions),
                "text": variable.dtype is str or getattr(variable.dtype, "kind", "") in "SU",
                "time": " since " in said["units"] or said["standard_name"] == "time" or said["axis"].upper() == "T",
                "vertical": said["axis"].upper() == "Z" or said["positive"].lower() in ("up", "down"),
            }
        return variables, {name: len(dim) for name, dim in data.dimensions.items()}


def _is_time(dim, variables):
    return dim.lower() in ("t", "time", "time_counter", "ocean_time") or variables.get(dim, {}).get("time", False)


def _is_vertical(dim, variables):
    return dim.lower().startswith(("z", "dep", "lev", "lay", "s_", "sig")) or variables.get(dim, {}).get("vertical", False)


def _time_is_first(dims, variables):
    times = [dim for dim in dims if _is_time(dim, variables)]
    return not times or _is_time(dims[0], variables)


def _why(path, name, stderr, failed):
    """Why CDO cannot read the variable name of path, which its header has, as
    (what is wrong, the command that puts it right or None)."""
    variables, sizes = _header(path)
    dims = variables[name]["dims"]
    shape = ", ".join(dims)
    # a coordinate of text, such as the names of the runs, stops CDO opening the file at all
    text = [key for key, about in variables.items() if about["text"] and key in about["dims"]]
    laid_out = len(dims) <= MOST_DIMENSIONS and _time_is_first(dims, variables)
    if laid_out:
        if failed and text:
            one = len(text) == 1
            return (
                f"the file has {'a coordinate' if one else 'coordinates'} of text, {', '.join(text)}, with which CDO cannot "
                f"open it. {'It' if one else 'They'} can be left out of each file",
                f"ncks -C -x -v {','.join(text)} in.nc out.nc",
            )
        said = [" ".join(line.split()) for line in stderr.splitlines() if line.strip()]
        said = next((line for line in said if name in line), said[-1] if said else "no reason given")
        return f"CDO does not support how it is laid out ({shape}). It says: {said[:200].rstrip('!.')}", None
    if len(dims) > MOST_DIMENSIONS:
        wrong = f"it has {len(dims)} dimensions ({shape}), and CDO reads at most {MOST_DIMENSIONS}"
        from oceanval import extent

        pieces = extent.pieces_reason(path, name)
        if pieces is not None:
            return f"{wrong}. {pieces.rstrip('.')}", None
    else:
        wrong = f"its dimensions are ({shape}), and CDO needs time to be the first"
    # of one cell, and neither time, the depth nor the grid
    spare = [
        dim for dim in dims[:-2]
        if sizes[dim] == 1 and not _is_time(dim, variables) and not _is_vertical(dim, variables)
    ]
    left = [dim for dim in dims if dim not in spare]
    if spare and len(left) <= MOST_DIMENSIONS and _time_is_first(left, variables):
        one = len(spare) == 1
        remove = f"ncwa -a {','.join(spare)} in.nc out.nc"
        # its coordinate is left out first if it is of text, which ncwa can crash on
        names = [dim for dim in spare if dim in text]
        if names:
            remove = f"ncks -C -x -v {','.join(names)} in.nc no_text.nc && ncwa -a {','.join(spare)} no_text.nc out.nc"
        return (
            f"{wrong}. {spare[0] if one else ' and '.join(spare)} {'has' if one else 'have'} a size of 1, so can be removed "
            "from each file",
            remove,
        )
    if len(dims) <= MOST_DIMENSIONS and not text:
        order = sorted(dims, key=lambda dim: not _is_time(dim, variables))
        return f"{wrong}. They can be put in order in each file", f"ncpdq -a {','.join(order)} in.nc out.nc"
    return wrong, None


def unreadable(path, names):
    """Why CDO, and so OceanVal, cannot read the variables names of the model
    file path, as a sentence for the user, or None if it can. None too if there
    is no telling (no cdo, a crash, a web address, a name the file does not
    have, a name CDO leaves out without saying so): a file is never refused in doubt.
    Not to be asked of raw FVCOM output, which CDO does not read. The caller
    does not hold netcdf_lock.LOCK."""
    path = os.fspath(path)
    if _is_address(path):
        return None
    shown = _showname(path)
    if shown is None:
        return None
    readable, returncode, stderr = shown
    # CDO names each variable it skips: "skipped variable PH!"
    skipped = {word.strip("!.,:<>") for line in stderr.splitlines() if "skipped" in line for word in line.split()}
    for name in names:
        if name in readable or (returncode == 0 and name not in skipped):
            continue
        try:
            why, command = _why(path, name, stderr, returncode != 0)
        except (OSError, KeyError, RuntimeError):
            # not a netCDF file, or it does not have the variable
            continue
        return (
            f"CDO, which OceanVal reads model files with, cannot read {name} in {os.path.basename(path)}: {why}"
            + (f", e.g. with: {command}" if command else ".")
        )
    return None
