"""The times of each output file the viewer shows, read from its time axis alone.

As output_years reads them: h5py reads only the time variable of a netCDF-4
file (netCDF4 reads every variable's metadata as it opens one), and netCDF4
reads netCDF-3 files, and those whose times are not one variable of dates along
one dimension. What the numbers of a time variable mean is cf_times' to say, so
that every form the CF conventions allow is read; the dates are kept as ISO
strings, whose order is that of order().

What is known of a file is its time axis: {"name" (the variable the dates are
read from), "calendar", "dims" (the dimensions it is along), "times" (the
dates), "index" (which step each is, as a missing one is left out)}. "dims" is
[] for one time of the whole file (a scalar coordinate variable), and None if
the file has no times at all. Where the steps have no dates (a calendar of
"none", months 1 to 12, a dimension with no variable, a forecast's runs and
lead times), "times" is empty and "labels" says what each is called, with
"title" what they are of, and "values" their numbers if they have them. "others"
are the axes of the variables that are not along this one.

A simulation can hold thousands of files, so the viewer reads their times in
the background, in a process of its own (see Reading) that runs this file as a
script and can be stopped when the files are no longer wanted. It imports
nothing of OceanVal, as importing the package takes seconds, and so its pool of
workers can be started with spawn. It reads a request as JSON on stdin and
answers with a RESULT_MARKER line on stdout for each file as it is read.

What was read is kept in a cache of its own, ~/.oceanvaltimes (or the file
$OCEANVALTIMES names), by each file's path, size and modification time, so a
simulation looked at again reads only its new or changed files. It is not
.oceanvalcache, which would grow by the times of every file ever looked at.
"""

import collections
import contextlib
import importlib.util
import itertools
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading

import numpy as np

try:
    import h5py
except ImportError:  # pragma: no cover
    h5py = None


def _beside(name):
    """The module name.py beside this file, by its path: this file is also run as a script, which does not know the
    package, and importing that would take seconds."""
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cf_times = _beside("cf_times")

RESULT_MARKER = "@@viewer_times@@"
CACHE_VERSION = 1
# what is read of a file's times: what was kept by an OceanVal that read less of them is read again (and one can use
# what is kept by this)
READER = 3
# files read at once are shared out to worker processes from this many
PARALLEL_FROM = 40
# netCDF's fill value for numbers never written: for real ones this and larger, and for whole ones by their type
_NC_FILL = 9.0e36
_NC_FILLS = {"i2": -32767, "i4": -2147483647, "u4": 4294967295, "i8": -9223372036854775806, "u8": 18446744073709551614}

# the attributes of a variable that say what its numbers mean as times (decode), and with them those that say whether it is
# the file's time axis
DECODED_BY = (
    "units", "calendar", "month_lengths", "leap_year", "leap_month", "_FillValue", "missing_value", "scale_factor", "add_offset",
)
_ATTRIBUTES = (*DECODED_BY, "axis", "standard_name", "long_name", "bounds", "climatology", "CLASS")
_STAMP = re.compile(r"(-?\d+)-(\d+)-(\d+)[ T](\d+):(\d+):(\d+)")
# the names a dimension of times has when nothing else says that it is one
_TIME_NAME = re.compile(
    r"t|time.*|.*_time|date|dates|years?|months?|weeks?|days?|hours?|seasons?|dayofyear|record|run|reftime|step|lead.*|forecast.*"
)
_TIME_STANDARD = ("time", "forecast_period", "forecast_reference_time")


def _text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, np.ndarray) and value.size == 1:
        return _text(value.item())
    return str(value)


def natural_key(path):
    """path in the order of the numbers in it, so 10 follows 9."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path)]


def default_cores():
    """The processes the times are read by in the background: half the cores
    this process may use, and at most 6 (and at least 1), so the window keeps
    the rest. This is file_workers.workers(), which this file, run as a script
    importing nothing of OceanVal, cannot use (a test checks they agree)."""
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:
        # macOS and Windows
        cores = os.cpu_count() or 1
    return max(1, min(6, cores // 2))


def order(stamp):
    """What puts an ISO text of a date in the order of the times: its year as a number, as those before year 0 and after
    9999 are not in the order of their texts."""
    year = re.match(r"-?\d+", stamp)[0]
    return int(year), stamp[len(year):]


def parts(stamps):
    """The year, month, day, hour, minute and second (whole) of each of the ISO texts of dates: a row of an array each."""
    return np.array([[int(part) for part in _STAMP.match(stamp).groups()] for stamp in stamps], dtype="int64")


def _score(name, attrs, dimensions):
    """How likely a variable of dates is the file's time axis: a coordinate
    variable first, then axis T, then standard_name time, and the time a
    forecast was started at last."""
    standard = _text(attrs.get("standard_name", ""))
    return (
        2 * (name in dimensions) + (_text(attrs.get("axis", "")) == "T") + (standard == "time")
        - (standard == "forecast_reference_time")
    )


def _numbers(values, attrs):
    """(the numbers a file has stored, as attrs say to unpack them, which of them are there)."""
    stored = np.asarray(values).ravel()
    values = stored.astype("float64")
    there = np.isfinite(values) & (np.abs(values) < _NC_FILL)
    if stored.dtype.str[1:] in _NC_FILLS:
        there &= stored != _NC_FILLS[stored.dtype.str[1:]]
    for key in ("_FillValue", "missing_value"):
        if key in attrs:
            there &= values != float(np.asarray(attrs[key]).ravel()[0])
    if "scale_factor" in attrs or "add_offset" in attrs:
        scale, offset = (np.asarray(attrs.get(key, usual), dtype="float64") for key, usual in (("scale_factor", 1), ("add_offset", 0)))
        stored = values * scale.ravel()[0] + offset.ravel()[0]
    return stored, there


def decode(name, values, attrs):
    """{"name", "calendar", "times", "index"}: the times in values, as ISO
    strings, by attrs' units and calendar, and the index in the file of each.
    Missing values are left out. "times" is None if they are not dates."""
    values, keep = _numbers(values, attrs)
    calendar = [_text(attrs.get("calendar", "")).strip(), *(attrs.get(key) for key in ("month_lengths", "leap_year", "leap_month"))]
    return {
        "name": name,
        "calendar": cf_times.calendar_of(*calendar)[0],
        "times": cf_times.decode(values[keep], _text(attrs.get("units", "")), *calendar),
        "index": np.flatnonzero(keep).tolist(),
    }


def _none(dims=None, **more):
    """What is known of a file's times where it has no dates (see the module's account)."""
    return {"name": None, "calendar": None, "dims": dims, "times": [], "index": [], **more}


def _brief(dates):
    """Dates without the clock, or its seconds, where that is 0 in all of them."""
    zero = next((zero for zero in (" 00:00:00", ":00") if all(date.endswith(zero) for date in dates)), "")
    return [date[:len(date) - len(zero)] for date in dates]


def _is_time(name, attrs):
    """Whether a dimension is of times, by its name and what its coordinate variable, if it has one, says."""
    return (
        _TIME_NAME.fullmatch(name.lower()) is not None or _text(attrs.get("axis", "")) == "T"
        or _text(attrs.get("standard_name", "")) in _TIME_STANDARD
    )


def _read_h5py(path):
    """The time axis of a netCDF-4 file, if its times are dates along one dimension, as nearly all are. Else None: what
    they are takes the dimensions of every variable, which netCDF4 tells (_Variables)."""
    with h5py.File(path, "r") as handle:
        dated, times = [], set()
        for name, item in handle.items():
            if not isinstance(item, h5py.Dataset) or item.ndim not in (1, 2):
                continue
            is_dated = "units" in item.attrs and cf_times.dated(_text(item.attrs["units"]))
            if item.ndim == 2:
                # (the bounds of the times can have their units)
                if is_dated and not name.endswith(("_bnds", "_bounds")):
                    return None
                continue
            # only these: a coordinate's REFERENCE_LIST, say, need not be read
            attrs = {key: item.attrs[key] for key in _ATTRIBUTES if key in item.attrs}
            # a netCDF coordinate variable is a dimension scale, and so is a dimension with no variable
            dimension = name if _text(attrs.get("CLASS", "")) == "DIMENSION_SCALE" else None
            if dimension is not None and _is_time(name, attrs):
                times.add(name)
            if is_dated:
                if dimension is None:
                    scales = item.dims[0]
                    dimension = scales[0].name.rsplit("/", 1)[-1] if len(scales) else None
                dated.append((_score(name, attrs, {dimension}), dimension, name, item, attrs))
        if not dated:
            return None
        # (the first of those as likely)
        _, dimension, name, item, attrs = max(dated, key=lambda one: one[0])
        if dimension is None or times - {dimension} or {one[1] for one in dated} != {dimension}:
            return None
        found = decode(name, item[()], attrs)
        # with no date of any of its steps, they are numbered
        return {**found, "dims": [dimension]} if found["times"] or not item.size else None


class _Variables:
    """The variables of an open file (netCDF4's), for finding its time axes (axes)."""

    def __init__(self, handle):
        # the numbers as they are stored
        handle.set_auto_maskandscale(False)
        self.variables = handle.variables
        self.sizes = {name: len(dimension) for name, dimension in handle.dimensions.items()}
        self.attrs = {
            name: {key: variable.getncattr(key) for key in set(_ATTRIBUTES) & set(variable.ncattrs())}
            for name, variable in self.variables.items()
        }
        bounds = {_text(attrs[key]) for attrs in self.attrs.values() for key in ("bounds", "climatology") if key in attrs}
        self.numbers = [
            name for name, variable in self.variables.items() if name not in bounds and getattr(variable.dtype, "kind", "") in ("i", "u", "f")
        ]
        self.dated = [name for name in self.numbers if cf_times.dated(_text(self.attrs[name].get("units", "")))]
        # the dimensions of times: those of a variable of dates, and those that say they are
        self.times = {self.variables[name].dimensions[0] for name in self.dated if self.variables[name].ndim == 1}
        self.times |= {name for name in self.sizes if _is_time(name, self.attrs.get(name, {}))}
        if not self.times:
            # else the one a file can grow by, where it is the first of a map's
            self.times = {
                self.variables[name].dimensions[0] for name in self.numbers if self.variables[name].ndim > 2
                and handle.dimensions[self.variables[name].dimensions[0]].isunlimited()
            }

    def axes(self):
        """The time axes of the file's variables, that of the most of them first."""
        along = collections.Counter()
        for name in self.numbers:
            dims = self.variables[name].dimensions
            times = [dim for dim in dims if dim in self.times]
            if name not in self.dated and 0 < len(times) < len(dims):
                # a dimension of one time says nothing beside one of several
                several = [dim for dim in times if self.sizes[dim] != 1]
                along[tuple(several or [max(times, key=self._likely)])] += 1
        if along:
            return [self._axis(list(dims)) for dims, _ in along.most_common()]
        # none of them has a time of its own: those of the file, or the one time of all of it
        for name in sorted(self.dated, key=lambda name: (-self.variables[name].ndim, -self._points(name))):
            dates = self._dates(name) if self.variables[name].ndim < 2 else None
            if dates is not None:
                return [{**dates, "dims": list(self.variables[name].dimensions)}]
        return [_none()]

    def _points(self, name):
        return _score(name, self.attrs[name], self.variables[name].dimensions)

    def _likely(self, dim):
        return max([self._points(name) for name in self.dated if dim in self.variables[name].dimensions], default=-1)

    def _dates(self, name, dims=()):
        """The dates of a variable (see decode), in the order of the steps along dims, or None if it has none for them."""
        values = np.asarray(self.variables[name][...])
        if len(dims) > 1:
            own = [dim for dim in self.variables[name].dimensions if dim in dims]
            values = values.reshape([self.sizes[dim] for dim in own]).transpose([own.index(dim) for dim in dims])
        found = decode(name, values, self.attrs[name])
        return found if found["times"] or (found["times"] is not None and not values.size) else None

    def _axis(self, dims):
        """The time axis along dimensions."""
        # the variables of dates along all of them, and no other but of one step
        found = [
            name for name in self.dated
            if {dim for dim in self.variables[name].dimensions if dim in dims or self.sizes[dim] != 1} == set(dims)
        ]
        dates = self._dates(max(found, key=self._points), dims) if found else None
        if len(dims) == 1:
            return {**dates, "dims": dims} if dates else _none(dims, **self._steps(dims[0]))
        # several (the runs and lead times of forecasts): a step is called by its date, and by where it is along each
        names = [
            ", ".join(name for name in names if name)
            for names in itertools.product(*(self._along(dim, bool(dates)) for dim in dims))
        ]
        if dates:
            for step, date in zip(dates["index"], _brief(dates["times"])):
                names[step] = f"{date} ({names[step]})" if names[step] else date
        return _none(dims, labels=names, title="Step", numbered=True)

    def _along(self, dim, dated):
        """What the steps along one of several dimensions of times are called: "" where they are only numbered, if there
        are dates that say which is which."""
        found = self._axis([dim])
        if len(found["times"]) == self.sizes[dim]:
            started = _text(self.attrs[found["name"]].get("standard_name", "")) == "forecast_reference_time"
            return [f"{'run' if started else dim} {date}" for date in _brief(found["times"])]
        found = found if "labels" in found else self._numbered(dim)
        return [""] * self.sizes[dim] if dated and found.get("numbered") else found["labels"]

    def _numbered(self, dim):
        numbers = list(range(1, self.sizes[dim] + 1))
        return {"labels": [f"Step {number}" for number in numbers], "title": "Step", "values": numbers, "numbered": True}

    def _steps(self, dim):
        """What each step along a dimension is called, where they have no dates: {"labels", "title" (what they are of),
        "values" (their numbers), "numbered" (whether those are only where they come), "months" (of each, 1 to 12, where they
        are months of no year)}."""
        named = [
            name for name, variable in self.variables.items() if variable.dimensions[:1] == (dim,)
            and variable.ndim == (2 if getattr(variable.dtype, "kind", "") == "S" else 1)
            and (name in (dim, *self.dated) or _is_time(name, self.attrs[name]))
        ]
        if not named or not self.sizes[dim]:
            return self._numbered(dim)
        name = max(named, key=self._points)
        values, attrs = np.asarray(self.variables[name][...]), self.attrs[name]
        title = _text(attrs.get("long_name", "")).strip() or name.replace("_", " ")
        title = title[:1].upper() + title[1:]
        if values.dtype.kind not in "iuf":
            # texts: the seasons, say
            if values.ndim == 2:
                values = [b"".join(each).decode("utf-8", "replace") for each in values]
            labels = [str(value).strip("\0 ") for value in values]
            return {"labels": labels, "title": title} if all(labels) else self._numbered(dim)
        values, there = _numbers(values, attrs)
        if not there.all():
            return self._numbered(dim)
        units = cf_times.words(_text(attrs.get("units", "")))
        months, named = set(values.tolist()) <= set(range(1, 13)), name.lower().startswith("month")
        if months and named:
            labels = [cf_times.MONTHS[int(value) - 1] for value in values]
        else:
            if cf_times.unit(units):
                title = f"Time ({units})"
            one = units[:-1] if len(units) > 2 and units.endswith("s") else units
            texts = [np.format_float_positional(value, trim="-") for value in values]
            labels = [f"{text} {one if text == '1' else units}".strip() for text in texts]
        found = {"labels": labels, "title": title, "values": values.astype("float64").tolist()}
        if months and (named or re.fullmatch(r"mon(th)?s?", units, re.I)):
            found["months"] = values.astype("int64").tolist()
        return found


def file_times(path):
    """What is known of a file's times (see the module's account), with an
    "error" if they could not be read. Never raises. In the window's own
    process the caller holds oceanval.netcdf_lock.LOCK."""
    try:
        if h5py is not None and not str(path).lower().startswith(("http://", "https://")):
            try:
                found = _read_h5py(path)
                if found is not None:
                    return found
            except OSError:
                # not HDF5
                pass
        import netCDF4

        with netCDF4.Dataset(path) as handle:
            first, *others = _Variables(handle).axes()
        return {**first, "others": others} if others else first
    except Exception as error:  # noqa: BLE001 - a file that cannot be read is reported
        return _none(error=str(error))


def axis(read, dims):
    """The time axis of a file (file_times) that is along dims, or its first, if none is."""
    return next((one for one in read.get("others", ()) if one["dims"] == dims), read)


# ---- the cache ----

def _stat(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return [info.st_size, info.st_mtime_ns]


def cache_path():
    """Where what was read is kept: $OCEANVALTIMES, else ~/.oceanvaltimes."""
    return os.environ.get("OCEANVALTIMES") or os.path.join(os.path.expanduser("~"), ".oceanvaltimes")


def _load():
    with open(cache_path(), encoding="utf-8") as handle:
        kept = json.load(handle)
    if not isinstance(kept, dict) or kept.get("version") != CACHE_VERSION or not isinstance(kept.get("files"), dict):
        return None
    return kept


def load_cache(paths):
    """{path: times} kept for those of paths whose size and modification time
    are unchanged since, and that were read as fully as they are now (READER).
    Never raises.

    The files are looked at by several threads, as file_workers.stat_all does
    and for the same reason (os.stat waits for the disk without holding the
    GIL): a simulation of thousands of files on a network disk took seconds
    one at a time. Only those the cache knows are looked at."""
    try:
        files = _load()["files"]
    except Exception:  # noqa: BLE001 - a cache must not stop anything
        return {}
    known = [
        path for path in dict.fromkeys(paths)
        if isinstance(files.get(path), dict) and files[path].get("reader") == READER
    ]
    if not known:
        return {}
    stats = _stat_all(known)
    return {
        path: files[path]["times"] for path in known
        if files[path].get("stat") == stats.get(path)
    }


def _stat_all(paths):
    """{path: _stat(path)} for each of paths, by several threads (see
    load_cache). Never raises: a file that cannot be looked at has None, as
    _stat gives it."""
    count = min(default_cores(), len(paths))
    if count <= 1:
        return {path: _stat(path) for path in paths}
    # imported here, as the module is run as a script and keeps its import light
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=count) as pool:
        return dict(zip(paths, pool.map(_stat, paths, chunksize=max(1, len(paths) // (4 * count)))))


def save_cache(read):
    """Add read ({path: times}) to the cache, keeping what else is in it.
    Written whole to a file beside it first, so a reader never sees half of
    it. A cache of a newer version, or one that cannot be read, is left as it
    is. Never raises."""
    read = {path: times for path, times in read.items() if not times.get("error")}
    if not read:
        return
    path = cache_path()
    try:
        kept = _load()
        if kept is None:
            # another version's: left alone
            return
    except FileNotFoundError:
        kept = {"version": CACHE_VERSION, "files": {}}
    except Exception:  # noqa: BLE001 - unreadable: left alone
        return
    for name, times in read.items():
        stat = _stat(name)
        if stat is not None:
            kept["files"][name] = {"stat": stat, "reader": READER, "times": times}
    with contextlib.suppress(Exception):
        folder = os.path.dirname(path) or "."
        handle, partial = tempfile.mkstemp(dir=folder, prefix=".oceanvaltimes.")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(kept, out)
            os.replace(partial, path)
        finally:
            with contextlib.suppress(OSError):
                os.remove(partial)


# ---- reading in a process of its own ----

def _read_all(paths, workers):
    """(path, times) of each of paths as it is read: in a pool of workers
    processes when there are many and this file is run as a script (a worker
    of this module imported as oceanval.viewer_times would import all of
    OceanVal)."""
    if __name__ == "__main__" and workers > 1 and len(paths) >= PARALLEL_FROM:
        import concurrent.futures
        import multiprocessing

        try:
            pool = concurrent.futures.ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
        except Exception:  # noqa: BLE001 - read here instead
            pool = None
        if pool is not None:
            with pool:
                futures = {pool.submit(file_times, path): path for path in paths}
                for future in concurrent.futures.as_completed(futures):
                    yield futures[future], future.result()
            return
    for path in paths:
        yield path, file_times(path)


class Reading:
    """Read the times of files in a process of their own, which cancel stops
    (as output_years.Reading). run(paths, found) calls found(path, times) for
    each file as it is read, in the thread that runs it, and returns whether
    every file was read.

    The process runs script, given a request as JSON on stdin, and answers
    with lines starting with marker, JSON after it (answers): another script
    of the same kind is read by a class with its own two
    (viewer_point.CellReading)."""

    script = os.path.abspath(__file__)
    marker = RESULT_MARKER

    def __init__(self, workers=None):
        self.workers = workers or default_cores()
        self.process = None
        self.cancelled = False
        self._lock = threading.Lock()

    def answers(self, request):
        """The script's answers to request, as they come. The process goes
        with this: closed part way (contextlib.closing), or by an error, it is
        stopped."""
        from oceanval import processes

        with self._lock:
            if self.cancelled:
                return
            self.process = processes.Popen(
                [sys.executable, "-I", self.script],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        process = self.process
        ended = False
        try:
            with contextlib.suppress(BrokenPipeError, OSError):
                process.stdin.write(json.dumps(request))
                process.stdin.close()
            for line in process.stdout:
                if self.cancelled:
                    break
                if line.startswith(self.marker):
                    yield json.loads(line[len(self.marker):])
            else:
                ended = True
        finally:
            if not ended:
                # stopped part way, or by an error: the process goes too
                self.cancel()
            with contextlib.suppress(Exception):
                process.stdout.close()
            process.wait()

    def run(self, paths, found):
        left = set(paths)
        with contextlib.closing(self.answers({"paths": list(paths), "workers": self.workers})) as answers:
            for answer in answers:
                left.discard(answer["path"])
                found(answer["path"], answer["times"])
        return not left and not self.cancelled

    def cancel(self):
        with self._lock:
            self.cancelled = True
            process = self.process
        if process is not None and process.poll() is None:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)


def main():
    try:
        request = json.load(sys.stdin)
        paths = [str(path) for path in request["paths"]]
        workers = int(request.get("workers") or 1)
    except Exception:  # noqa: BLE001 - nothing to read
        return
    for path, times in _read_all(paths, workers):
        sys.stdout.write(RESULT_MARKER + json.dumps({"path": path, "times": times}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
