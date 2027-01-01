"""NEMO output: telling it apart, and finding the thickness of its cells.

NEMO's levels have one nominal depth each (deptht), but how deep a cell really
is depends on where it is and on the sea surface: at a place 12 m deep of a
model with terrain-following levels, the lowest cell's nominal depth can be
over 5,000 m. The thickness of the cells, e3t, says where they are, and NEMO
writes it under several names, in the same file as the variables, in another
file type of the run, or, at rest, in its mesh or domain file. thickness()
finds it from what a variable is called and what it is described as.

The names are those in NEMO's own source (field_def_nemo-oce.xml, diawri,
domvvl, domwri and domain_cfg, versions 3.4 to 5.0), and CMIP's. Only headers
are read. An open file is given as a netCDF4 or an xarray Dataset. Nothing here
takes oceanval.netcdf_lock.LOCK: a caller in the window's threads holds it.
"""

import os
import re
from typing import NamedTuple

from oceanval import fvcom

# what the user is told
THINKS = "OceanVal thinks this is NEMO output"

# ---- an open file, however it was opened ----


class _Variable(NamedTuple):
    dims: tuple
    sizes: tuple
    attrs: dict


def _attributes(owner):
    if hasattr(owner, "ncattrs"):
        found = {}
        for name in owner.ncattrs():
            try:
                found[name] = owner.getncattr(name)
            except Exception:  # noqa: BLE001 - an attribute that cannot be read says nothing
                continue
        return found
    return owner.attrs


def _variable(ds, name):
    found = ds.variables[name]
    dims = found.dimensions if hasattr(found, "dimensions") else found.dims
    return _Variable(tuple(str(dim) for dim in dims), tuple(int(size) for size in found.shape), _attributes(found))


def _text(attrs, name):
    value = attrs.get(name, "")
    return str(value).strip() if value is not None else ""


def _stem(name):
    """A file's name without .nc (what is after another full stop is part of the name: ROMEO.01_1d_grid_T)."""
    return re.sub(r"\.nc4?$", "", os.path.basename(str(name)), flags=re.IGNORECASE)


def _dimensions(ds):
    return {str(name) for name in (ds.dimensions if hasattr(ds, "dimensions") else ds.sizes)}


# ---- is it NEMO's? ----

# a scale factor, which only NEMO calls so: e3t, e3t_0, fse3t_n, e3uw_0; and e3t without XIOS (diawri)
_SCALE_FACTOR = re.compile(r"^(fs)?e3([tuvwf]|uw|vw)(_(0|n|b|a|1d|ps|now))?$|^vovvle3t$", re.IGNORECASE)
_DEPTHS = {"deptht", "depthu", "depthv", "depthw"}
_LEVELS = re.compile(r"^vertical ([tuvwf]) levels$", re.IGNORECASE)
# names of variables only NEMO has: diawri's, XIOS's, and the mesh's
_OWN = {
    "votemper", "vosaline", "vozocrtx", "vomecrty", "vovecrtz", "sossheig", "sosstsst", "sosaline", "somxl010",
    "toce", "soce", "uoce", "voce", "glamt", "gphit", "glamu", "gphiv",
}
# a file type of NEMO's, in the name of a file: AMM7_1d_19900101_19900131_grid_T, ..._ptrc_T, ..._icemod
_FILE_TYPE = re.compile(
    r"(^|[_.-])(grid|ptrc|diad|trc|icemod|bdy|scalar|mld|dbio)[_-]?(?P<point>[tuvwf](2d|3d)?|bfm)?([_.-]|$)", re.IGNORECASE
)


def signs(ds, path=""):
    """What says that an open file is NEMO's output, in words, the surest first: [] if nothing does. One of them is enough.
    A cell thickness by CMIP's name (thkcello) is none, as other models have it. path: the file's, if it has one."""
    names, dims = [str(name) for name in ds.variables], _dimensions(ds)
    if fvcom.has_mesh(dims, names):
        return []
    lower = {name.lower() for name in names}
    found = []
    scale = next((name for name in names if _SCALE_FACTOR.match(name)), None)
    if scale:
        found.append(f"its scale factor {scale}")
    axis = next(iter(sorted(dims & _DEPTHS)), None)
    if axis:
        found.append(f"its depths {axis}")
    elif any(_LEVELS.match(_text(_variable(ds, name).attrs, "long_name")) for name in names if name.lower().startswith("dep")):
        found.append("its vertical levels")
    if "nav_lev" in lower and lower & {"nav_lat", "nav_lon", "glamt", "tmask"}:
        found.append("nav_lev")
    if lower & _OWN:
        found.append(f"its variable {next(name for name in names if name.lower() in _OWN)}")
    attrs = _attributes(ds)
    if any("nemo" in _text(attrs, name).lower() for name in ("source", "model", "title")) or "nemo_rebuild_version" in attrs:
        found.append("its description")
    # (the name NEMO gave the file, which it can have lost since. It is one of XIOS's or IOIPSL's, so it is enough with
    # the time they give it; that of the file itself can be anything's, unless it has their longitudes as well)
    own = any(_FILE_TYPE.search(_stem(_text(attrs, name))) for name in ("name", "file_name"))
    named = own or _FILE_TYPE.search(_stem(path))
    if named and "time_counter" in dims and (own or {"nav_lat", "nav_lon"} <= lower):
        found.append("the name of the file")
    return found


def is_nemo(path):
    """Whether the netCDF file at path is NEMO output, or a mesh or domain file of its (see signs). Reads only the header."""
    import netCDF4

    try:
        with netCDF4.Dataset(path) as handle:
            return bool(signs(handle, path))
    except Exception:  # noqa: BLE001 - a file that cannot be read is nobody's
        return False


# ---- which point of the grid a variable is on ----

_POINT_NAMES = {
    "u": {"uo", "umo", "uoce", "vozocrtx", "uos"}, "v": {"vo", "vmo", "voce", "vomecrty", "vos"},
    "w": {"wo", "wmo", "woce", "vovecrtz", "avt", "avm", "votkeavt", "votkeavm", "difvho", "difvso"},
}


def point_of(ds, name, vertical=None, path=""):
    """The point of the cells a variable is on, "t", "u", "v" or "w" ("t" if nothing says): from what its vertical
    dimension is called, or described as, then its own name, then the file type. On "w" are the edges between the cells."""
    if vertical:
        if vertical.lower() in _DEPTHS:
            return vertical.lower()[-1]
        if vertical in ds.variables:
            levels = _LEVELS.match(_text(_variable(ds, vertical).attrs, "long_name"))
            if levels:
                return levels.group(1).lower()
    point = next((point for point, names in _POINT_NAMES.items() if name.lower() in names), None)
    if point:
        return point
    attrs = _attributes(ds)
    for text in (_text(attrs, "name"), _text(attrs, "file_name"), path):
        named = _FILE_TYPE.search(_stem(text))
        if named and named.group("point"):
            point = named.group("point")[0].lower()
            return point if point in "uvw" else "t"
    return "t"


# ---- the thickness of the cells ----


class Thickness(NamedTuple):
    """The thickness of the cells of a file: the name of its variable; whether it is that of each time; the dimensions it
    is on but for time (depth, y, x), and their sizes; whether it is that of the water at rest (a file of one time, with no
    dimension of times, can have neither said of it); and what it is described as."""

    name: str
    moves: bool
    dims: tuple
    sizes: tuple
    rest: bool = False
    described: str = ""


class Steps(NamedTuple):
    """The thickness of the cells of an old mesh file whose lowest cells are cut to the sea bed (partial steps): the
    names of the thickness of each level, of the lowest cell's of each place, and of the number of cells it has; and the
    sizes of the grid (levels, y, x)."""

    levels: str
    lowest: str
    cells: str
    sizes: tuple


# "{p}" is the point: t, u, v or w
_NOW = r"^(fs)?e3{p}(_(n|now))?$"
_BEFORE = r"^(fs)?e3{p}_(b|a)$"
_REST = r"^(fs)?e3{p}_(0|ini|init|ref)$"
# CMIP's name, close spellings of it (thickcello, cellthk, cell_thickness), and NEMO's own without XIOS
_CELLS = re.compile(
    r"^(vovvle3t|(thk|thick|thickness)_?cell[tuvw]?o?|cell_?(thk|thick|thickness)|(t_?)?cell_?thickness|thkcello_.+)$", re.IGNORECASE
)
# what may well be one, if it is described as one
_PERHAPS = re.compile(r"(^|_)(thk|thick|thickness|dz|dzt|e3|e3t|h)(_|$)", re.IGNORECASE)

_DESCRIBED = re.compile(
    r"\b(?:(?P<point>[tuvwf])[- ]?)?(?:cell|point|level|layer)s?[- ]thickness\b"
    r"|\bthickness of (?:the |each )?(?:ocean |model |grid )*(?:cell|level|layer)s?\b"
    r"|\bvertical scale factor\b|\bgrid spacing on (?P<grid>[tuvwf])-?(?:grid|points?) in w\b",
    re.IGNORECASE,
)
_STANDARD = {"cell_thickness", "ref_cell_thickness", "e3t_0", "e3t"}
# not the thickness of a cell: something weighted by it, how much it changed, that of one level or of all of the water, or
# of something else
_NOT = re.compile(
    r"weighted|\*\s*e3|deformation|squared|tendency|\btrend\b|\b(bottom|surface) ([tuvwf][- ])?cell|bottom_cell|"
    r"\bice\b|sea_ice|\bsnow|mixed|mixing|barrier|\bmelt|sediment|\bwater column\b|before",
    re.IGNORECASE,
)
_NOT_NAMED = re.compile(r"^tilde_|_e3[tuvw]$|e3[tuvw](def|b|s|_surf)$|def$|^(ttrd|strd|utrd|vtrd)_", re.IGNORECASE)
_METRES = {"", "m", "m.", "meter", "meters", "metre", "metres", "1", "-", "none", "unitless", "dimensionless"}
_AT_REST = re.compile(r"\b(initial|reference|rest|ref)\b|^ref_", re.IGNORECASE)


def _is_time(ds, dim):
    if "time" in dim.lower() or dim.lower() == "t":
        return True
    return dim in ds.variables and " since " in _text(_variable(ds, dim).attrs, "units")


def _is_mesh(ds):
    """Whether an open file is a mesh or domain file: it has the sizes of the cells, or the land mask, but no output."""
    lower = {str(name).lower() for name in ds.variables}
    return bool(lower & {"tmask", "e1t", "glamt", "mbathy", "bottom_level"})


def _candidate(ds, name, point):
    """(how sure it is that a variable is the thickness of the cells of a point, the Thickness), or None."""
    held = _variable(ds, name)
    if len(held.dims) < 3 or _NOT_NAMED.search(name):
        return None
    timed = [_is_time(ds, dim) for dim in held.dims]
    space = [(dim, size) for dim, size, time in zip(held.dims, held.sizes, timed) if not time]
    # a depth and the two of the map, and more than one level
    if len(space) != 3 or space[0][1] < 2:
        return None
    long_name, standard = _text(held.attrs, "long_name"), _text(held.attrs, "standard_name")
    # (an underscore is part of a word)
    words = f"{long_name} | {standard}".replace("_", " ")
    if _text(held.attrs, "units").lower() not in _METRES or _NOT.search(words):
        return None
    now, before, rest = (re.match(pattern.format(p=point), name, re.IGNORECASE) for pattern in (_NOW, _BEFORE, _REST))
    if _SCALE_FACTOR.match(name) and not (now or before or rest or (point == "t" and _CELLS.match(name))):
        # another point's
        return None
    described = _DESCRIBED.search(long_name.replace("_", " "))
    if described:
        of = (described.group("point") or described.group("grid") or point).lower()
        if of != point:
            return None
    sure = 2 * bool(now or before or rest or _CELLS.match(name)) + 2 * bool(described or standard.lower() in _STANDARD)
    if sure < 2 and not (_PERHAPS.search(name) and described):
        return None
    still = bool(rest) or bool(_AT_REST.search(words)) or _is_mesh(ds)
    made = Thickness(
        name, any(timed) and not still, tuple(dim for dim, _ in space), tuple(size for _, size in space), still,
        long_name or standard.replace("_", " "),
    )
    # one that changes, then that of now, not of the step before, then the surest, then the plainest name
    return (made.moves, not before, sure, bool(now), -len(name)), made


def thickness(ds, point="t"):
    """The Thickness of the cells of an open file on a point of NEMO's grid ("t", "u" or "v"), or None if it has none.
    Both what a variable is called and what it is described as (long_name, standard_name) are gone by: one that says it is
    the thickness of a cell is, whatever it is called, unless it is something weighted by it, one level's, or in other
    units. That of each time is taken over that of the water at rest."""
    found = [_candidate(ds, str(name), point) for name in ds.variables]
    found = [each for each in found if each is not None]
    return max(found, key=lambda each: each[0])[1] if found else None


def partial_steps(ds):
    """The Steps of an open mesh file of NEMO 3.4 or 3.6 that has the lowest cells' thickness apart, or None."""
    lower = {str(name).lower(): str(name) for name in ds.variables}
    levels = next((lower[name] for name in ("e3t_1d", "e3t_0") if name in lower), None)
    lowest, cells = lower.get("e3t_ps"), lower.get("mbathy")
    if None in (levels, lowest, cells):
        return None

    def space(name):
        held = _variable(ds, name)
        return [size for dim, size in zip(held.dims, held.sizes) if not _is_time(ds, dim)]

    sizes = space(levels) + space(lowest)
    return Steps(levels, lowest, cells, tuple(sizes)) if len(sizes) == 3 and space(cells) == space(lowest) else None


# ---- the files beside the output that can have it ----

# those whose names say that they can: mesh_mask.nc, domain_cfg.nc, e3t.nc, thkcello_fx_...nc
_THICKNESS_FILE = re.compile(r"(mesh|mask|domain|dom_?cfg|zgr|grid|coord|e3|thk|thick)[^/]*\.nc4?$", re.IGNORECASE)
FILES_MOST = 40


def files_beside(folders, leave=()):
    """The files in some folders whose names say they can have the thickness, but those in leave: FILES_MOST at most."""
    leave, found = {os.path.abspath(path) for path in leave}, []
    for folder in dict.fromkeys(os.path.abspath(folder) for folder in folders):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        found += [
            os.path.join(folder, name) for name in names
            if _THICKNESS_FILE.search(name) and os.path.join(folder, name) not in leave
        ]
    return found[:FILES_MOST]



# ---- the thickness that matchup() and analyze() are given ----


class Found(NamedTuple):
    """What is found in a simulation that is NEMO's: the cell thickness as matchup() and analyze() take it, the name of its
    variable or the path of a file ("": none was found), and the name of the variable."""

    thickness: str
    name: str = ""

    def where(self):
        """Where it is, in words: "e3t", or "mesh_mask.nc (e3t_0)"."""
        return self.thickness if self.thickness == self.name else f"{os.path.basename(self.thickness)} ({self.name})"

    def sentence(self):
        """What the user is told."""
        if not self.thickness:
            return f"{THINKS}, but found no cell thickness (e3t) in it."
        return f"{THINKS}, and works out its depths from the cell thickness in {self.where()}."

    def using(self):
        """What a script is told, that did not give the thickness."""
        return f"{THINKS}: using {self.where()} as the cell thickness"


def sentence_of(found):
    """What the user is told of simulations compared, {name: Found, or None for one that is not NEMO's}: "" if none is."""
    names = [name for name, each in found.items() if each is not None]
    if not names:
        return ""
    if len(found) == 1:
        return found[names[0]].sentence()
    if not all(isinstance(found[name], Found) for name in names):
        # ROMS output among them (see oceanval.roms), whose thickness is its own
        return " ".join(f"{name}: {found[name].sentence()}" for name in names)
    where = {found[name].where() if found[name].thickness else "" for name in names}
    they = f"{', '.join(names[:-1])} and {names[-1]} are" if len(names) > 1 else f"{names[0]} is"
    start = f"OceanVal thinks {they} NEMO output"
    if where == {""}:
        return f"{start}, but found no cell thickness (e3t) in {'them' if len(names) > 1 else 'it'}."
    if len(where) == 1:
        depths = "work out their depths" if len(names) > 1 else "works out its depths"
        return f"{start}, and {depths} from the cell thickness in {where.pop()}."
    each = "; ".join(f"{name}: {found[name].where() if found[name].thickness else 'none found'}" for name in names)
    return f"{start}, with their cell thickness in different places ({each})."


def _grids(ds):
    """The sizes, (levels, y, x), of the variables of an open file with more than one level."""
    found = set()
    for name in ds.variables:
        held = _variable(ds, str(name))
        space = [size for dim, size in zip(held.dims, held.sizes) if not _is_time(ds, dim)] if len(held.dims) > 2 else []
        if len(space) == 3 and space[0] > 1:
            found.add(tuple(space))
    return found


def look(paths, folders=(), needed=None, anywhere=False):
    """What there is of NEMO in a simulation (Found), from one file of each of its file types (paths), or None if it is not
    NEMO's. The thickness is a variable's name if the file types that need it (needed, of paths; by default those with
    variables on levels) all have it, or, if anywhere, one of paths does; else a file with it: one of paths, or one beside
    the output, in folders (see files_beside). Only headers are read. In the window's threads the caller holds
    oceanval.netcdf_lock.LOCK."""
    import netCDF4

    nemos, have, grids = False, {}, {}
    for path in dict.fromkeys(str(path) for path in paths):
        try:
            with netCDF4.Dataset(path) as ds:
                nemos = bool(signs(ds, path)) or nemos
                have[path], grids[path] = thickness(ds), _grids(ds)
        except Exception:  # noqa: BLE001 - one that cannot be read says nothing
            continue
    if not nemos:
        return None
    needed = [path for path in grids if (path in set(map(str, needed)) if needed is not None else grids[path])]
    wanted = set().union(*(grids[path] for path in needed))
    fitting = [(path, each) for path, each in have.items() if each is not None and (not wanted or each.sizes in wanted)]
    names = {have[path].name if have[path] is not None else None for path in needed}
    if len(names) == 1 and None not in names:
        return Found(*names, *names)
    if fitting:
        # that of each time, if there are both
        path, each = max(fitting, key=lambda found: found[1].moves)
        return Found(each.name if anywhere else path, each.name)
    for path in files_beside(folders, leave=paths):
        try:
            with netCDF4.Dataset(path) as ds:
                each = thickness(ds)
        except Exception:  # noqa: BLE001
            continue
        if each is not None and (not wanted or each.sizes in wanted):
            return Found(path, each.name)
    return Found("")


def thickness_of(path):
    """The Thickness in a file of NEMO's (its output, or a mesh or domain file), or None if it is not one, or has none."""
    import netCDF4

    try:
        with netCDF4.Dataset(path) as ds:
            return thickness(ds) if signs(ds, path) else None
    except Exception:  # noqa: BLE001 - as is_nemo
        return None


def whereabouts(path, name):
    """(whether a variable of a file of NEMO's says where its cells are; the variables of the file that do, longitude first,
    and that of its levels; the name of its time dimension, None if it has none; which cells are water, as an expression of
    CDO's of the variables named after it, or None: a mesh file has a thickness for the cells below the sea bed too)."""
    import netCDF4

    with netCDF4.Dataset(path) as ds:
        held = _variable(ds, name)
        time = held.dims[0] if len(held.dims) > 3 else None
        placed = "coordinates" in held.attrs or all(dim in ds.variables for dim in held.dims[-2:])
        pairs = [pair for pair in (("nav_lon", "nav_lat"), ("glamt", "gphit")) if all(one in ds.variables for one in pair)]
        places = [*pairs[0], *(key for key in held.dims[-3:-2] if key in ds.variables)] if pairs else []
        water = None
        if "tmask" in ds.variables and _variable(ds, "tmask").dims[-3:] == held.dims[-3:]:
            water = "tmask>0.5", ["tmask"]
        else:
            for last in ("bottom_level", "mbathy"):
                if last in ds.variables and _variable(ds, last).dims[-2:] == held.dims[-2:]:
                    first = ["top_level"] if "top_level" in ds.variables else []
                    values = _levels_apart(ds, held.dims[-3]) if held.dims[-3] in places else None
                    if values is None:
                        # (levels CDO could not tell apart are left out)
                        places = places[:2]
                    numbers = _level_numbers(name, held.sizes[-3], values, bottom_first(path, name))
                    level = f"({name}*0+{numbers})"
                    water = f"({level}<={last})" + "".join(f"*({level}>={one})*({one}>0)" for one in first), [last, *first]
                    break
        return placed, places, time, water


def _levels_apart(ds, dim):
    """The values of the levels of an open file, if they tell the levels apart, or None."""
    import numpy as np

    held = _variable(ds, dim)
    if held.dims != (dim,):
        return None
    values = np.ma.filled(np.ma.asarray(ds.variables[dim][:], dtype="float64"), np.nan)
    steps = np.diff(values)
    return values.tolist() if (steps > 0).all() or (steps < 0).all() else None


def _level_numbers(name, size, values, turned):
    """An expression of CDO's: the number of each level of a variable, 1 for the one at the surface, which is the last if
    turned. CDO knows a level by its value alone (its clevidx gives that too, not a number), which in a mesh file can be the
    level's number or its depth. values: those of the levels in the file CDO is given, or None if it has none, whose levels
    CDO numbers itself from 1."""
    if values is None:
        return f"{size + 1}-clev({name})" if turned else f"clev({name})"
    return f"({on_levels(range(size, 0, -1) if turned else range(1, size + 1), values, name)})"


def on_levels(values, levels, name):
    """An expression of CDO's: on each level of the variable called name, that level's one of values. The levels are told by
    their own value in the file (levels), which is all CDO has of them."""
    within = min((abs(after - before) / 2 for before, after in zip(levels, levels[1:])), default=0.5)
    return "+".join(
        f"(clev({name})>{level - within!r})*(clev({name})<{level + within!r})*({value!r})"
        for level, value in zip(levels, values)
    )


# ---- the total depth, for the user to check ----

# salinity and temperature, which are 0 in no cell of water (or as good as none), so 0 is land where a file has no missing value
_SALINITY = {"vosaline", "so", "soce", "salinity"}
_TEMPERATURE = {"votemper", "thetao", "toce", "temperature"}
_TRACER = re.compile(r"^sea_water_(\w+_)?(?P<of>salinity|temperature)$")


class Water(NamedTuple):
    """A variable of a file that has no value in the cells that are not water, and whether 0 is no value either."""

    path: str
    name: str
    zero: bool


def water_in(paths, sizes):
    """The Water that says which cells of some sizes (levels, y, x) are water, from files of the output on them: salinity, else
    temperature, else the first other variable in the middle of the cells that can be missing; None if there is none. NEMO
    can write a thickness for the cells on land and below the sea bed too, which are no part of the depth. Reads headers only."""
    import netCDF4

    best = None
    for path in dict.fromkeys(str(path) for path in paths):
        try:
            with netCDF4.Dataset(path) as ds:
                mesh = _is_mesh(ds)
                for name in map(str, ds.variables):
                    held = _variable(ds, name)
                    space = [(dim, size) for dim, size in zip(held.dims, held.sizes) if not _is_time(ds, dim)]
                    if tuple(size for _, size in space) != tuple(sizes) or point_of(ds, name, space[0][0], path) != "t":
                        continue
                    if _SCALE_FACTOR.match(name) or _candidate(ds, name, "t"):
                        continue
                    told = _TRACER.match(_text(held.attrs, "standard_name").lower())
                    of = told.group("of") if told else ""
                    sure = 2 if of == "salinity" or name.lower() in _SALINITY else 1 if of or name.lower() in _TEMPERATURE else 0
                    # (what a mesh file has, and the depths of the cells, can be on land too)
                    can_miss = {"_FillValue", "missing_value"} & set(held.attrs)
                    if not sure and (mesh or name.lower().startswith("gdep") or not can_miss):
                        continue
                    if best is None or sure > best[0]:
                        best = sure, Water(path, name, sure > 0)
        except Exception:  # noqa: BLE001 - one that cannot be read says nothing
            continue
    return best and best[1]


def total_depth_from(found, paths):
    """(the path of the file with the cell thickness of a simulation of NEMO's, the Water of its cells or None), for
    total_depth, or None: found is what look found in it, and paths are files of it."""
    import netCDF4

    if not found.thickness:
        return None
    for path in [found.thickness] if os.path.isfile(found.thickness) else dict.fromkeys(str(path) for path in paths):
        try:
            with netCDF4.Dataset(path) as ds:
                each = thickness(ds)
        except Exception:  # noqa: BLE001
            continue
        if each is not None and each.name == found.name:
            return path, water_in([path, *paths], each.sizes)
    return None


def total_depth(path, water=None):
    """The depth of the water in each cell of NEMO output, at the first time of the file at path, as a dataset of nctoolkit's
    with the one variable roms.TOTAL_DEPTH: the thickness of its cells, as matchups and analyses have it, added up, of the
    cells of water (see water_in; a mesh file says itself which they are). And whether it is that of the water at rest."""
    import netCDF4

    from oceanval import analysis, model_expr, surface
    from oceanval.quiet_nc import nc
    from oceanval.roms import TOTAL_DEPTH

    with netCDF4.Dataset(path) as handle:
        held = thickness(handle)
    ds = analysis.thickness_data(path, [])
    surface.finite_missing(ds)
    # (a cell with no thickness is no cell)
    ds.cdo_command("setrtomiss,-1e19,0")
    ds.run()
    if water is not None and whereabouts(path, held.name)[3] is None:
        water = Water(*water)
        cells = nc.open_data(water.path, checks=False)
        if len(cells.times) > 0:
            cells.subset(variables=water.name, time=0)
        else:
            cells.subset(variables=water.name)
        # (not surface.finite_missing first: in one chain with it, isMissval sees no cell as missing)
        name = model_expr.sum_of([water.name])
        cells.cdo_command(model_expr.cdo_operator("water", f"isMissval({name})?0:{f'({name}!=0)' if water.zero else 1}"))
        cells.run()
        ds.cdo_command(f"ifthen {cells[0]}")
        ds.run()
    ds.vertical_sum()
    ds.rename({ds.variables[0]: TOTAL_DEPTH})
    ds.run()
    return ds, held.rest


def bottom_first(path, name):
    """Whether the first level of a variable is at the bottom, in a file of NEMO's (None: it is not one, or has no such
    variable on levels). NEMO writes the surface first, whether or not the file says so, so it is only if the depths of its
    levels, where they have any, run the other way: something has turned them over."""
    import netCDF4
    import numpy as np

    try:
        with netCDF4.Dataset(path) as ds:
            if not signs(ds, path) or name not in ds.variables:
                return None
            space = [dim for dim in _variable(ds, name).dims if not _is_time(ds, dim)]
            if len(space) < 3:
                return None
            for key in ds.variables:
                held = _variable(ds, key)
                described = f"{key} {_text(held.attrs, 'standard_name')} {_text(held.attrs, 'long_name')}".lower()
                if held.dims == (space[0],) and (key == space[0] or "dep" in described or key.lower().startswith("nav_lev")):
                    values = np.ma.filled(np.ma.asarray(ds.variables[key][:], dtype="float64"), np.nan)
                    steps = np.diff(np.abs(values))
                    if len(steps) and (steps < 0).all():
                        return True
            return False
    except Exception:  # noqa: BLE001
        return None
