"""ROMS output (and that of CROCO, which grew from it): telling it apart, and saying which variable its time is read from.

ROMS calls its time ocean_time, where nearly all other models' names start with "time", so the user is told which variable
is read as the time, with its first date, and approves it on the page that lists the files in Analyze and Validate, as they
do a grid file (oceanval.grid_beside). It is said by what reads the dates for a run (oceanval.viewer_times), so what is
approved is what is used.

ROMS does not write the thickness of its cells, but what they are worked out from: how the s levels are stretched (s_w, Cs_w,
hc and Vtransform), the depth of the sea bed (h) and the height of the sea surface (zeta). So the thickness OceanVal is given
for it (Found, in place of nemo.Found) is the path of a file of its output, and thickness_file works the thickness out from
that file, with CDO, at its first time, as any other thickness is taken.
"""

import os
import re
import tempfile
from typing import NamedTuple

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


# ---- the thickness of the cells ----

# the files beside the output that can have the depth of the sea bed: KakAK_grid.nc, croco_grd.nc
_GRID_FILE = re.compile(r"(grid|grd)[^/]*\.nc4?$", re.IGNORECASE)
GRID_FILES_MOST = 20

# what the coordinates of the s levels are called: ROMS's names, then CROCO's
_NAMES = {"s_w": ("s_w", "sc_w"), "Cs_w": ("Cs_w",), "hc": ("hc",), "Vtransform": ("Vtransform",)}
LEVELS = "s_rho"
# (CF's names for its two equations; ROMS's plain "ocean_s_coordinate" of before says neither)
_BY_NAME = {"ocean_s_coordinate_g1": 1, "ocean_s_coordinate_g2": 2}


class Layers(NamedTuple):
    """What the thickness of the cells of a file is worked out from: a variable on every s level, the levels as
    CDO has them, how they are stretched (s_w and Cs_w, bottom first), hc, Vtransform (1 or 2), the name of zeta (None: there is none, and the sea
    surface is taken to be at rest) and the file that has h (the file itself, or a grid file beside it)."""

    variable: str
    levels: tuple
    s_w: tuple
    stretch: tuple
    hc: float
    transform: int
    zeta: str | None
    grid: str


class Missing(ValueError):
    """The thickness of ROMS output cannot be worked out: what is not in its files."""


def _numbers(data, key):
    """The values of one of _NAMES, from a variable of an open file or its header, as a list, or None."""
    for name in _NAMES[key]:
        held = data[name].values if name in data.variables else data.attrs.get(name)
        if held is None:
            continue
        try:
            return [float(each) for each in (held.ravel() if hasattr(held, "ravel") else [held])]
        except (TypeError, ValueError):
            continue
    return None


def _transform(data):
    """Which of ROMS's two equations gives the depths of the s levels (its Vtransform), or None if the file does not say."""
    said = _numbers(data, "Vtransform")
    if said:
        return int(said[0]) if said[0] in (1, 2) else None
    if str(data.attrs.get("VertCoordType", "")).upper() in ("NEW", "SM09"):
        return 2
    # the name CF gives the levels says it too (files that others have cut down can have lost Vtransform)
    for name in (LEVELS, "s_w"):
        named = str(data[name].attrs.get("standard_name", "")) if name in data.variables else ""
        if named in _BY_NAME:
            return _BY_NAME[named]
    # Rutgers ROMS writes Vtransform since it has had a second equation: a file without it is of the first
    return 1 if str(data.attrs.get("type", "")).upper().startswith("ROMS/TOMS") else None


def _horizontal(dims):
    return tuple(str(dim) for dim in dims[-2:])


def bottom_first(path, name):
    """Whether the first level of a variable of ROMS output is at the bottom, or None if the file is not ROMS's, or the
    variable is not on its s levels. ROMS counts them from the bottom, whether or not the file says so, so it is unless
    their s, from -1 at the bottom to 0 at the surface, runs the other way."""
    try:
        with xr.open_dataset(path, decode_times=False) as data:
            if not is_roms(data) or LEVELS not in data[name].dims:
                return None
            if LEVELS not in data.variables:
                return True
            s = data[LEVELS].values
            return not (s.max() <= 0 and s[0] > s[-1])
    except Exception:  # noqa: BLE001 - as is_roms
        return None


def _with_depth(path, sizes):
    """The file that has h, the depth of the sea bed, on the grid of sizes (rows, columns): path, or a grid file beside it."""
    folder = os.path.dirname(os.path.abspath(path))
    beside = [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if _GRID_FILE.search(name)]
    for each in [path, *beside[:GRID_FILES_MOST]]:
        try:
            with xr.open_dataset(each, decode_times=False) as data:
                if "h" in data.variables and data["h"].shape == sizes:
                    return each
        except (OSError, ValueError):
            continue
    return None


def layers(path):
    """The Layers of a file of ROMS output, or None if it is not one, or has no variable on the s levels. Raises Missing,
    naming what is not there, if the thickness of its cells cannot be worked out. Only the header, the coordinates of the
    levels and the header of a grid file are read. In the window's threads the caller holds netcdf_lock.LOCK."""
    with xr.open_dataset(path, decode_times=False) as data:
        if not is_roms(data) or data.sizes.get(LEVELS, 0) < 2:
            return None
        on_levels = [
            str(name) for name in data.variables
            if data[name].dims[-3:-2] == (LEVELS,) and _horizontal(data[name].dims) == ("eta_rho", "xi_rho")
        ]
        if not on_levels:
            return None
        count = data.sizes[LEVELS]
        found = {key: _numbers(data, key) for key in ("s_w", "Cs_w", "hc")}
        if found["s_w"] is None:
            # evenly spaced from -1 to 0, whatever the stretching: that is what s is
            found["s_w"] = [each / count - 1 for each in range(count + 1)]
        found["Vtransform"] = _transform(data)
        grid = _with_depth(path, (data.sizes["eta_rho"], data.sizes["xi_rho"]))
        lacking = [key for key in ("Cs_w", "hc", "Vtransform") if found[key] is None] + (["h"] if grid is None else [])
        if lacking:
            raise Missing(", ".join(lacking))
        if len(found["s_w"]) != count + 1 or len(found["Cs_w"]) != count + 1:
            raise Missing(f"s_w and Cs_w of {count + 1} values")
        zeta = "zeta" if "zeta" in data.variables and _horizontal(data["zeta"].dims) == ("eta_rho", "xi_rho") else None
        held = data[LEVELS].values.ravel().tolist() if LEVELS in data.variables else list(range(1, count + 1))
        if len(set(held)) != count:
            raise Missing(f"{LEVELS} that tells its levels apart")
        return Layers(
            on_levels[0], tuple(held), tuple(found["s_w"]), tuple(found["Cs_w"]), found["hc"][0], found["Vtransform"], zeta,
            grid,
        )


class Found(NamedTuple):
    """As nemo.Found, for a simulation that is ROMS's: thickness is the path of the file its thickness is worked out from
    ("": it cannot be), name what it is worked out from and lacking what is missing."""

    thickness: str
    name: str = ""
    lacking: str = ""

    def where(self):
        """Where it is, in words."""
        return f"{os.path.basename(self.thickness)} (worked out from {self.name})"

    def sentence(self):
        """What the user is told."""
        if not self.thickness:
            return f"{THINKS}, but cannot work out its cell thickness: found no {self.lacking}."
        return f"{THINKS}, and works out its cell thickness from {self.name} in {os.path.basename(self.thickness)}."

    def using(self):
        """What a script is told, that did not give the thickness."""
        return self.sentence()


def _made_from(path, of):
    """What the thickness is worked out from, in words."""
    names = ["the s levels", "h" if of.grid == path else f"h (in {os.path.basename(of.grid)})"]
    names += ["zeta"] if of.zeta else []
    return f"{', '.join(names[:-1])} and {names[-1]}" + ("" if of.zeta else ", with the sea surface at rest,")


def look(paths):
    """What there is of ROMS in a simulation (Found), from one file of each of its file types (paths), or None if none of
    them is ROMS output on s levels."""
    lacking = None
    for path in dict.fromkeys(str(path) for path in paths):
        try:
            of = layers(path)
        except Missing as why:
            lacking = lacking or str(why)
            continue
        except Exception:  # noqa: BLE001 - one that cannot be read says nothing
            continue
        if of is not None:
            return Found(path, _made_from(path, of))
    return None if lacking is None else Found("", lacking=lacking)


# the name of the thickness worked out
THICKNESS = "cell_thickness"


def _on_levels(values, of):
    """An expression of CDO's: on each s level, that level's one of values. The levels are told by their s, as CDO's clevidx
    gives that too, and not their number."""
    middles = of.levels
    gaps = [abs(upper - lower) / 2 for lower, upper in zip(middles, middles[1:])]
    within = min(gaps)
    return "+".join(
        f"(clev({of.variable})>{middle - within!r})*(clev({of.variable})<{middle + within!r})*({value!r})"
        for middle, value in zip(middles, values)
    )


def expression(of):
    """The thickness of the cells, as CDO's expr works it out from Layers of. The depths of the tops and bottoms of the cells
    are ROMS's own equations (myroms.org/wiki/Vertical_S-coordinate); what is between two of them is a part in s_w and a
    part in Cs_w, each with a factor that is the same on every level."""
    total = "(h+zeta)" if of.zeta else "h"
    per_across = _on_levels([top - bottom for bottom, top in zip(of.s_w, of.s_w[1:])], of)
    per_stretched = _on_levels([top - bottom for bottom, top in zip(of.stretch, of.stretch[1:])], of)
    # in every cell first (a level's number times a field of one level is of one level), missing on land as the variable is
    across, stretched = (f"({of.variable}-{of.variable}+{part})" for part in ("_across", "_stretched"))
    if of.transform == 2:
        layer = f"({of.hc!r}*{across}+h*{stretched})*{total}/({of.hc!r}+h)"
    else:
        layer = f"({of.hc!r}*{across}+(h-{of.hc!r})*{stretched})*{total}/h"
    return f"_across={per_across};_stretched={per_stretched};{THICKNESS}={layer}"


def works_out(path):
    """Whether path, given as the thickness, is a file of ROMS output that the thickness is worked out from: not one that
    has a cell thickness in it (Hz is what ROMS itself calls it), or that lacks what it is worked out from."""
    try:
        with xr.open_dataset(path, decode_times=False) as data:
            for name in data.variables:
                said = f"{name} {data[name].attrs.get('standard_name', '')}".lower()
                if LEVELS in data[name].dims and (name in ("Hz", "dz") or "thickness" in said):
                    return False
        return layers(path) is not None
    except Exception:  # noqa: BLE001 - it is said when it is opened as any other thickness file
        return False


def thickness_dataset(path):
    """The thickness of the cells of a file of ROMS output, at its first time, as a dataset of nctoolkit's with the one
    variable THICKNESS, bottom first as ROMS's levels are, missing on land."""
    from oceanval import extent, surface
    from oceanval.quiet_nc import nc

    of = layers(path)
    ds = nc.open_data(path, checks=False)
    names = [of.variable] + ([of.zeta] if of.zeta else []) + (["h"] if of.grid == path else [])
    if len(ds.times) > 0:
        ds.subset(variables=names, time=0)
    else:
        ds.subset(variables=names)
    extent.place(ds, of.variable)
    ds.run()
    if of.grid != path:
        bed = nc.open_data(of.grid, checks=False)
        bed.subset(variables="h")
        # the same cells, whatever the grid file calls them
        bed.cdo_command(f"setgrid,{ds[0]}")
        bed.run()
        # (not nctoolkit's merge, which takes other names of the same coordinates for another grid)
        ds.cdo_command(f"merge {bed[0]}")
        ds.run()
    ds.cdo_command(f"expr,'{expression(of)}'")
    ds.run()
    # (a cell that has dried out has none)
    ds.cdo_command("setrtomiss,-1e19,0")
    surface.finite_missing(ds)
    ds.run()
    # its levels said to be bottom first, as CROCO's files can have none
    with tempfile.NamedTemporaryFile("w", suffix=".txt", prefix="oceanval_levels_") as axis:
        axis.write(f"zaxistype = generic\nname = {LEVELS}\nsize = {len(of.levels)}\nlevels = {' '.join(map(repr, of.levels))}\n")
        axis.flush()
        ds.cdo_command(f"setzaxis,{axis.name}")
        ds.run()
    ds.nco_command(f"ncatted -a positive,{LEVELS},o,c,up")
    ds.run()
    return ds


# the name of the total depth
TOTAL_DEPTH = "total_depth"


def total_depth(path):
    """The depth of the water in each cell of a file of ROMS output, at its first time, as a dataset of nctoolkit's with the one
    variable TOTAL_DEPTH: the thickness of its cells (thickness_dataset) added up. And whether the sea surface was taken to
    be at rest, as the file has no zeta."""
    ds = thickness_dataset(path)
    ds.vertical_sum()
    ds.rename({THICKNESS: TOTAL_DEPTH})
    ds.run()
    return ds, layers(path).zeta is None


def on_points_of(thickness, like):
    """thickness, an nctoolkit dataset of the cells of a model, on the points of the output in the file like, if they are
    ROMS's velocities: u is between the cells of a row, so has one column fewer, and v between those of a column. It is the
    mean of the two cells round each, as ROMS has it, or that of one where the other is land. Else thickness itself."""
    with xr.open_dataset(like, decode_times=False) as data, xr.open_dataset(thickness[0], decode_times=False) as cells:
        (ny, nx), (rows, columns) = (max((each[name].shape for name in each.data_vars), key=len)[-2:] for each in (data, cells))
    if (ny, nx) == (rows, columns - 1):
        boxes = f"1,{nx},1,{ny}", f"2,{columns},1,{ny}"
    elif (ny, nx) == (rows - 1, columns):
        boxes = f"1,{nx},1,{ny}", f"1,{nx},2,{rows}"
    else:
        return thickness
    first, second = (thickness.copy() for _ in boxes)
    for each, box in zip((first, second), boxes):
        each.cdo_command(f"-setgrid,{like} -selindexbox,{box}")
        each.run()
    first.append(second)
    first.ensemble_mean()
    first.run()
    return first
