"""What the simulation monitor reads from one output file (see oceanval.sim_monitor).

For each time step of a variable: the mean of its surface, every cell counting
the same (no cell areas: the monitor wants a number quickly, not a true mean),
and its smallest and largest value over every level and cell.

Unlike the rest of OceanVal, which leaves model output to nctoolkit and CDO,
the values are read here directly, one time step of one variable at a time,
with h5py (netCDF4 for a classic netCDF file, which h5py cannot open). It is the
user's choice for the monitor, made on timings of the ways of working these
out (2026-12-11): XIOS writes each time step of a variable as one compressed
chunk holding every level, so the surface cannot be read without decompressing
the step, and one read of it gives the surface mean and the extremes together,
where CDO needs a pass over the file for each (half the time for one variable
on AMM7 and on SE-NEMO). No more than one time step of one variable is ever
held (of each of its parts, for a sum or a formula), as the file holds it, and
what is worked out from it is made a few levels at a time (_slabs): never read
a whole variable here, and never make 64-bit copies of a whole step.

The times are read as the viewer reads them (oceanval.viewer_times, which
imports nothing else of OceanVal's); a sum or a formula of model variables is
worked out by oceanval.model_expr, imported when one is met.
"""

import os

import numpy as np

from oceanval import viewer_times

_HDF5 = b"\x89HDF\r\n\x1a\n"
# what netCDF-4 calls a dimension that no variable is the coordinate of
_NOT_A_VARIABLE = "This is a netCDF dimension but not a netCDF variable"

# how the surface of a variable with levels is read (see surface_plan)
LEVEL = "level"
TOP = "top"
FIRST = "first"
LAST = "last"

# a value this size or more is no value: a missing value the file does not declare (NEMO's 1e20, netCDF's
# 9.97e36, the 1e34 of some of eORCA1's sea surface height), or a number that has blown up. It is counted with
# the values that are not finite, and left out of the mean, minimum and maximum
HUGE = 1e19

# raw FVCOM output's means have its fill value averaged into them where a node was dry for part of the
# mean (FVCOM-ERSEM writes -2e20 at a dry node: aqua_v16's 3 m nodes have means of -7e17 to -1.3e19). A
# value of a fill's sign and at least this share of its size is such a mean, and is left out as missing
# (the user's choice, 2026-12-14). Only fills of HUGE or more in size are taken so: a share of -999 is a value
FILL_SHARE = 1e-9

# how many cells of a time step are worked on at once (see _slabs): what is made of them, a few
# times their size, is all a worker holds beyond the step itself
SLAB_CELLS = 1_000_000


def _text(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, np.ndarray) and value.dtype.kind in "SUO":
        return _text(value.ravel()[0]) if value.size else ""
    return str(value)


def _attribute(value):
    """An attribute as a string, a number or a list of numbers."""
    if isinstance(value, (bytes, str)) or (isinstance(value, np.ndarray) and value.dtype.kind in "SUO"):
        return _text(value)
    array = np.asarray(value)
    if array.dtype.kind in "SUO":
        return _text(array)
    if array.size == 1:
        return array.ravel()[0].item()
    return array.tolist()


class _H5Variable:
    def __init__(self, dataset):
        self.dataset = dataset
        self.shape = tuple(dataset.shape)
        self.dtype = dataset.dtype
        self.attrs = {name: _attribute(value) for name, value in dataset.attrs.items()}
        self.dims = []
        for dim in dataset.dims:
            scales = list(dim.values())
            self.dims.append(os.path.basename(scales[0].name) if scales else None)

    def step(self, index, out=None):
        """The values at one index of the first dimension."""
        if out is None or out.shape != self.shape[1:] or out.dtype != self.dtype:
            out = np.empty(self.shape[1:], self.dtype)
        self.dataset.read_direct(out, np.s_[index])
        return out

    def values(self):
        return self.dataset[()]


class _H5File:
    """A netCDF-4 file, read with h5py: its header is read a variable at a time,
    where netCDF4 reads every variable's as the file is opened."""

    def __init__(self, path):
        import h5py

        self.path = path
        self.file = h5py.File(path, "r")

    def close(self):
        self.file.close()

    def has(self, name):
        """Whether name is a variable (not only a dimension)."""
        if name is None or name not in self.file:
            return False
        dataset = self.file[name]
        if not hasattr(dataset, "shape"):
            return False
        return not _text(dataset.attrs.get("NAME", b"")).startswith(_NOT_A_VARIABLE)

    def variable(self, name):
        return _H5Variable(self.file[name])


class _ClassicVariable:
    def __init__(self, variable):
        variable.set_auto_maskandscale(False)
        self.variable = variable
        self.shape = tuple(variable.shape)
        self.dtype = variable.dtype
        self.attrs = {name: _attribute(variable.getncattr(name)) for name in variable.ncattrs()}
        self.dims = list(variable.dimensions)

    def step(self, index, out=None):
        return np.asarray(self.variable[index])

    def values(self):
        return np.asarray(self.variable[...])


class _ClassicFile:
    """A file h5py cannot open (classic netCDF), read with netCDF4."""

    def __init__(self, path):
        import netCDF4

        self.path = path
        self.file = netCDF4.Dataset(path)

    def close(self):
        self.file.close()

    def has(self, name):
        return name is not None and name in self.file.variables

    def variable(self, name):
        return _ClassicVariable(self.file.variables[name])


def open_file(path):
    with open(path, "rb") as opened:
        start = opened.read(8)
    return _H5File(path) if start == _HDF5 else _ClassicFile(path)


# ---- the times ----


def _fvcom_days(source, coordinate):
    """The days of each time of raw FVCOM output, exactly, from its Itime (whole
    days, in the units of its time) and Itime2 (milliseconds into the day), or
    None if the file has not both on its time dimension. FVCOM's time is 32-bit,
    a few minutes out for output more often than daily."""
    if coordinate.dtype.itemsize >= 8 or not (source.has("Itime") and source.has("Itime2")):
        return None
    days, milliseconds = source.variable("Itime"), source.variable("Itime2")
    if days.shape != coordinate.shape or milliseconds.shape != coordinate.shape:
        return None
    if str(days.attrs.get("units", "")) != str(coordinate.attrs.get("units", "")):
        return None
    if not str(milliseconds.attrs.get("units", "")).startswith("msec"):
        return None
    return (
        np.asarray(days.values(), dtype="float64").ravel()
        + np.asarray(milliseconds.values(), dtype="float64").ravel() / 86_400_000.0
    )


def times_of(source, variable):
    """The time of each step of variable, as "YYYY-MM-DDTHH:MM:SS", read as the
    viewer, matchup and Analyze read them (oceanval.viewer_times.file_times,
    whose oceanval.cf_times knows every form of time CF allows, where cftime
    refuses months since a date, as the World Ocean Atlas has). Raw FVCOM
    output's are from its Itime and Itime2 (see _fvcom_days). Raises
    ValueError if the first dimension of variable has no date for each step."""
    dim = variable.dims[0] if variable.dims else None
    found = None
    if source.has(dim):
        coordinate = source.variable(dim)
        days = _fvcom_days(source, coordinate)
        if days is not None:
            attrs = coordinate.attrs
            found = viewer_times.decode(dim, days, {key: attrs[key] for key in ("units", "calendar") if key in attrs})
            found["dims"] = [dim]
    if found is None:
        read = viewer_times.file_times(source.path)
        if read.get("error"):
            raise ValueError(f"its times could not be read: {read['error']}")
        found = viewer_times.axis(read, [dim])
    times = found.get("times") or []
    if found.get("dims") != [dim] or not times:
        raise ValueError("its first dimension is not time")
    if found["index"] != list(range(variable.shape[0])):
        raise ValueError("not every one of its time steps has a date")
    # without any fraction of a second
    return [time.split(".")[0].replace(" ", "T") for time in times]


# ---- what is missing ----


def _fills(variable):
    found = []
    for name in ("_FillValue", "missing_value"):
        value = variable.attrs.get(name)
        if isinstance(value, (int, float)) and value not in found:
            found.append(value)
    return found


def _valid(values, fills, as_missing, averaged=False):
    """Where values has a value: not the file's missing value, nor in the
    range the user has said is missing (as_missing, [from, to]), nor, if
    averaged (raw FVCOM output), a mean with a fill averaged into it (see
    FILL_SHARE)."""
    ok = np.ones(values.shape, dtype=bool)
    for fill in fills:
        if isinstance(fill, float) and np.isnan(fill):
            ok &= ~np.isnan(values)
        else:
            with np.errstate(over="ignore"):
                ok &= values != values.dtype.type(fill)
            if averaged and abs(fill) >= HUGE:
                limit = abs(fill) * FILL_SHARE
                with np.errstate(invalid="ignore"):
                    ok &= ~(values <= -limit) if fill < 0 else ~(values >= limit)
    if as_missing is not None:
        low, high = as_missing
        ok &= ~((values >= low) & (values <= high))
    return ok


def _unpacked(values, variable):
    """values as the numbers they stand for, if the file packs them."""
    scale = variable.attrs.get("scale_factor")
    offset = variable.attrs.get("add_offset")
    if not isinstance(scale, (int, float)) and not isinstance(offset, (int, float)):
        return values
    return values.astype("float64") * (scale if isinstance(scale, (int, float)) else 1.0) + (
        offset if isinstance(offset, (int, float)) else 0.0
    )


# ---- the surface ----


def _has_levels(variable, levels):
    return int(levels or 1) > 1 and len(variable.shape) > 2 and variable.shape[1] == int(levels)


def _is_raw_fvcom(source, variable):
    """Whether variable is on the mesh of raw FVCOM output (on its nodes or
    elements, in a file with its triangles, nv), as oceanval.fvcom.has_mesh
    tells it, which is not imported here (it loads nctoolkit)."""
    return bool(variable.dims) and variable.dims[-1] in ("node", "nele") and source.has("nv")


def _surface_end(source, variable, name):
    """Which end of the vertical axis of variable is the surface, FIRST or LAST,
    from the axis's positive attribute and its values (depths, positive down,
    are smallest at the surface; heights, positive up, largest). The values of
    a coordinate with more dimensions than the axis (FVCOM's sigma layers,
    siglay(siglay, node)) are compared level by level, as means. An axis with
    no coordinate variable (GETM's) is read from the coordinate named in the
    variable's coordinates attribute that has one. Raw FVCOM output that says
    none of this has its first sigma layer at the surface, as FVCOM writes it.
    Raises ValueError if nothing says."""
    axis = variable.dims[1]
    if source.has(axis):
        coordinate = source.variable(axis)
        positive = str(coordinate.attrs.get("positive", "")).lower()
        if positive in ("up", "down") and len(coordinate.shape) == 1:
            values = np.asarray(coordinate.values(), dtype="float64")
            rising = values[-1] >= values[0]
            return FIRST if (positive == "down") == bool(rising) else LAST
        if positive in ("up", "down") and len(coordinate.shape) > 1 and coordinate.shape[0] == variable.shape[1]:
            # a coordinate, not model output, so it is read whole (FVCOM's: 24 layers of its nodes)
            values = np.asarray(coordinate.values(), dtype="float64")
            values = values.reshape(values.shape[0], -1)
            both = np.isfinite(values[0]) & np.isfinite(values[-1])
            if both.any():
                rising = float(np.mean(values[-1][both])) >= float(np.mean(values[0][both]))
                return FIRST if (positive == "down") == rising else LAST
    for other in str(variable.attrs.get("coordinates", "")).split():
        if not source.has(other):
            continue
        coordinate = source.variable(other)
        positive = str(coordinate.attrs.get("positive", "")).lower()
        if positive not in ("up", "down") or coordinate.shape != variable.shape:
            continue
        # one time step of it, whose ends are compared
        step = _unpacked(coordinate.step(0), coordinate)
        ok = _valid(step, _fills(coordinate), None) & np.isfinite(step)
        both = ok[0] & ok[-1]
        if not both.any():
            continue
        rising = float(np.mean(step[-1], where=both, dtype="float64")) >= float(
            np.mean(step[0], where=both, dtype="float64")
        )
        return FIRST if (positive == "down") == rising else LAST
    if _is_raw_fvcom(source, variable):
        return FIRST
    raise ValueError(
        f"OceanVal cannot tell whether the first level of {name} is the surface: its vertical axis "
        f"({axis}) has no positive attribute. Add one: \"down\" if depths increase downwards, as in NEMO, "
        f"e.g. ncatted -a positive,{axis},c,c,down <file>"
    )


def surface_plan(path, parts, levels, as_missing=None):
    """How the surface of the model variables parts (those of one variable of
    the monitor, in one file) is read in the files like path:

        None             they have no levels: each is its own surface
        [LEVEL, index]   the level at the surface end, which has a value in every
                         column that has one at all
        [TOP, end]       the first value of each column from the surface end
                         (FIRST or LAST), as CDO's topvalue, for output that is
                         missing at its top level over water (under an ice shelf)

    levels is the number of levels of the variables. Only the header and the
    first time step of each part are read. Raises ValueError if the surface end
    cannot be told (see _surface_end)."""
    source = open_file(path)
    try:
        plan = None
        for name in parts:
            variable = source.variable(name)
            if not _has_levels(variable, levels):
                continue
            end = _surface_end(source, variable, name)
            index = 0 if end == FIRST else variable.shape[1] - 1
            step = _unpacked(variable.step(0), variable)
            ok = _valid(step, _fills(variable), as_missing, _is_raw_fvcom(source, variable))
            whole = bool(np.array_equal(ok[index], ok.any(axis=0)))
            if not whole:
                return [TOP, end]
            if plan is not None and plan != [LEVEL, index]:
                return [TOP, end]
            plan = [LEVEL, index]
        return plan
    finally:
        source.close()


def _slabs(shape, backwards=False):
    """One time step of this shape as indexes along its first axis, each of
    about SLAB_CELLS cells, so nothing as large as the step is made to work
    its numbers out."""
    if not shape:
        return [Ellipsis]
    each = int(np.prod(shape[1:], dtype="int64")) or 1
    count = max(1, SLAB_CELLS // each)
    slabs = [slice(first, min(first + count, shape[0])) for first in range(0, shape[0], count)]
    return slabs[::-1] if backwards else slabs


# ---- the numbers ----


def _tally(shape, plan, slab):
    """The surface mean, minimum and maximum of one time step of this shape,
    how many of its cells have a value, and how many of those are not finite
    or are HUGE (which the numbers leave out). slab(index) gives (the values, where they
    are not missing) of a part of the step (see _slabs): the step is gone
    through a part at a time, so the memory needed is that of a part.

    plan is how the surface is read (see surface_plan)."""
    if plan is None or len(shape) < 2:
        how = which = None
    else:
        how, which = plan
    cells = finite = 0
    low, high = np.inf, -np.inf
    total, counted = 0.0, 0
    mean = None
    top = has = None
    for index in _slabs(shape, backwards=(how == TOP and which == LAST)):
        values, ok = slab(index)
        # (NaN is not less than anything, so it goes with the huge)
        with np.errstate(invalid="ignore"):
            good = ok & (np.abs(values) < HUGE)
        cells += int(np.count_nonzero(ok))
        here = int(np.count_nonzero(good))
        finite += here
        if here:
            low = min(low, float(np.min(values, where=good, initial=np.inf)))
            high = max(high, float(np.max(values, where=good, initial=-np.inf)))
        if how is None:
            if here:
                total += float(np.sum(values, where=good, dtype="float64"))
                counted += here
        elif how == LEVEL:
            if index.start <= which < index.stop:
                level, there = values[which - index.start], good[which - index.start]
                if there.any():
                    mean = float(np.mean(level, where=there, dtype="float64"))
        else:
            # the first value of each column from the surface end, the slabs coming from that end
            if which == LAST:
                values, good = values[::-1], good[::-1]
            first = np.take_along_axis(values, np.argmax(good, axis=0)[None], axis=0)[0]
            found = good.any(axis=0)
            if top is None:
                top = np.where(found, first, 0).astype("float64")
                has = found
            else:
                new = found & ~has
                top[new] = first[new]
                has |= found
    if how is None and counted:
        mean = total / counted
    if top is not None and has.any():
        mean = float(np.mean(top, where=has, dtype="float64"))
    return {
        "mean": mean if finite else None,
        "min": low if finite else None,
        "max": high if finite else None,
        "cells": cells,
        "nonfinite": cells - finite,
    }


def _statistics(values, ok, plan):
    """_tally() of one time step's values held whole, ok saying where they are not missing."""
    return _tally(values.shape, plan, lambda index: (values[index], ok[index]))


def _steps_of(source, spec):
    """The variables of spec in source, checked to be on one time axis, with
    the time of each step."""
    variables = {name: source.variable(name) for name in spec["parts"]}
    first = variables[spec["parts"][0]]
    for name, variable in variables.items():
        if variable.shape != first.shape:
            raise ValueError(f"{name} and {spec['parts'][0]} are not the same size")
    return variables, times_of(source, first)


def _held(variable, index, buffers, place=0):
    """One time step of variable as the file holds it, read into the buffer
    kept for its size (place tells the buffers of the parts of a sum apart)."""
    key = (place, variable.shape[1:], variable.dtype.str)
    buffers[key] = variable.step(index, buffers.get(key))
    return buffers[key]


def read_variable(source, spec, buffers=None):
    """The rows of one variable of the monitor in an open file: for each
    time step, {"step", "time", "mean", "min", "max", "cells", "nonfinite"}.

    spec is {"parts": the model variables it is made of, "tree": how (see
    oceanval.model_expr.tree; None for one variable alone), "levels": their
    number of levels, "surface": how the surface is read (see surface_plan),
    "as_missing": [from, to] or None}.

    One time step of each part is held, as the file holds it; everything made
    from it (what is missing, a sum, 64-bit numbers) is made a slab at a time."""
    variables, times = _steps_of(source, spec)
    parts = spec["parts"]
    as_missing = spec.get("as_missing")
    first = variables[parts[0]]
    shape = first.shape[1:]
    plan = spec.get("surface") if _has_levels(first, spec.get("levels")) else None
    alone = spec.get("tree") is None or (len(parts) == 1 and spec["tree"] == ["var", parts[0]])
    buffers = {} if buffers is None else buffers
    fills = {name: _fills(variable) for name, variable in variables.items()}
    # raw FVCOM output, whose means can have its fill averaged into them (see FILL_SHARE)
    averaged = {name: _is_raw_fvcom(source, variable) for name, variable in variables.items()}
    rows = []
    for index, time in enumerate(times):
        if alone:
            raw = _held(first, index, buffers)

            def slab(part, raw=raw):
                return _unpacked(raw[part], first), _valid(raw[part], fills[parts[0]], as_missing, averaged[parts[0]])

            found = _tally(shape, plan, slab)
        else:
            from oceanval import model_expr

            held = {name: _held(variable, index, buffers, place) for place, (name, variable) in enumerate(variables.items())}
            nonfinite = dict.fromkeys(held, 0)

            def slab(part, held=held, nonfinite=nonfinite):
                values = {}
                for name, raw in held.items():
                    ok = _valid(raw[part], fills[name], as_missing, averaged[name])
                    numbers = _unpacked(raw[part], variables[name]).astype("float64")
                    with np.errstate(invalid="ignore"):
                        usable = np.abs(numbers) < HUGE
                    nonfinite[name] += int(np.count_nonzero(ok & ~usable))
                    # model_expr reads NaN as missing
                    values[name] = np.where(ok & usable, numbers, np.nan)
                result = np.asarray(model_expr.evaluate(spec["tree"], values), dtype="float64")
                values.clear()
                result = np.broadcast_to(result, raw[part].shape)
                return result, ~np.isnan(result)

            found = _tally(shape, plan, slab)
            found["nonfinite"] = max(nonfinite.values())
            del held
        rows.append({"step": index, "time": time, **found})
    return rows


def read(path, specs):
    """What the monitor keeps of one file: {key: {"rows": [...]}}, or {key:
    {"error": why}} for a variable that could not be read in it, for each of
    specs ({"key": ..., and what read_variable needs})."""
    source = open_file(path)
    found = {}
    buffers = {}
    try:
        for spec in specs:
            try:
                found[spec["key"]] = {"rows": read_variable(source, spec, buffers)}
            except Exception as error:
                found[spec["key"]] = {"error": f"{type(error).__name__}: {error}"}
    finally:
        source.close()
    return found


def read_task(task):
    """read() for a pool of workers: task is (path, specs), and the answer
    (path, found, error), found None if the file could not be opened."""
    path, specs = task
    try:
        return path, read(path, specs), None
    except Exception as error:
        return path, None, f"{type(error).__name__}: {error}"


def step_bytes(path, parts):
    """The size in memory of one time step of the largest of the variables
    parts in path, from its header."""
    source = open_file(path)
    try:
        most = 0
        for name in parts:
            variable = source.variable(name)
            cells = int(np.prod(variable.shape[1:], dtype="int64")) if len(variable.shape) > 1 else 1
            most = max(most, cells * variable.dtype.itemsize)
        return most
    finally:
        source.close()
