"""ROMS output (and that of CROCO, which grew from it): telling it apart, and saying which variable its time is read from.

ROMS calls its time ocean_time, where nearly all other models' names start with "time", so the user is told which variable
is read as the time, with its first date, and approves it on the page that lists the files in Analyze and Validate, as they
do a grid file (oceanval.grid_beside). It is said by what reads the dates for a run (oceanval.viewer_times), so what is
approved is what is used.
"""

import re

import xarray as xr

from oceanval import netcdf_lock, viewer_times

THINKS = "OceanVal thinks this is ROMS output"

# what is said when a page's Continue is asked for before the time it names is approved
NOT_APPROVED = "Approve the variable the time is read from first."

_NAMED = re.compile(r"\b(?:ROMS|CROCO)\b", re.IGNORECASE)


def is_roms(data):
    """Whether an open file (an xarray Dataset) is ROMS output: by its own dimensions, or by what its header says it is."""
    if {"xi_rho", "eta_rho"} <= set(data.sizes):
        return True
    return any(_NAMED.search(str(data.attrs.get(each, ""))) for each in ("type", "source", "model"))


def _time_of(path, name):
    """What the time of the variable name in the file path is read from: {"time" (the variable, None if there is none),
    "units", "first" (its first date, None if it has no dates)}, or None if the file is not ROMS output."""
    with netcdf_lock.LOCK:
        with xr.open_dataset(path, decode_times=False) as data:
            if name not in data.variables or not is_roms(data):
                return None
            dims = data[name].dims
            units = {each: str(data[each].attrs.get("units", "")) for each in data.variables}
        read = viewer_times.file_times(path)
    along = next((dim for dim in dims if [dim] in [one["dims"] for one in (read, *read.get("others", ()))]), None)
    one = viewer_times.axis(read, [along]) if along else read
    if one.get("times"):
        return {"time": one["name"], "units": units.get(one["name"], ""), "first": one["times"][0][:10]}
    # its steps have no dates
    time = along if along in units else None
    return {"time": time, "units": units.get(time, ""), "first": None}


def times_read(rows):
    """What the time of ROMS output is read from, as the user is told of it and approves it: for rows of (a model file, the
    name of a variable in it), a list of {"time", "units", "first" (see _time_of), "variables"}, one for each time. A row whose
    file is not ROMS output, or cannot be read, adds nothing."""
    found = {}
    for path, name in rows:
        try:
            time = _time_of(path, name)
        except Exception:  # noqa: BLE001 - a file that cannot be read is said when it is used
            continue
        if time is None:
            continue
        one = found.setdefault((time["time"], time["units"], time["first"] is None), {**time, "variables": []})
        if name not in one["variables"]:
            one["variables"].append(name)
    return list(found.values())


def sentence(time):
    """What is said of one of times_read's."""
    of = ", ".join(time["variables"])
    if time["time"] is None:
        return f"{THINKS}, but found no variable that gives the time of {of}."
    if time["first"] is None:
        units = f' (its units are "{time["units"]}")' if time["units"] else ""
        return f"{THINKS}. The time of {of} is read from {time['time']}, which has no dates{units}."
    return f"{THINKS}. The time of {of} is read from {time['time']}, whose first date is {time['first']}."


def not_approved(times, approved):
    """Whether any of times (see times_read) is not among approved, the names of the variables the user approved."""
    names = approved if isinstance(approved, (list, tuple)) else ()
    return any(time.get("time") not in names for time in times or [])
