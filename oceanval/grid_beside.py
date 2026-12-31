"""Where a model's cells are, when another file says so: a grid file beside the output (MOM6's ocean_static.nc, NEMO's
mesh_mask, a bathymetry file).

extent.grid_file, which gives CDO the cells' longitudes and latitudes, asks find for them when the output has none, or
only nominal ones (what MOM6's rows and columns are called by, which can be hundreds of km from the cells). The files and
the names looked for are the viewer's (viewer_places), but where it draws the likeliest, a matchup made at the wrong
places looks right, so this is stricter:

- the file is in the output's own folder, or, if none there will do, in the nearest one above it up to the simulation's
  directory (simulation is told of it);
- the grid is, the surest first, the one the variable's coordinates attribute names; one on dimensions of the same names
  and sizes; or, if the output has no longitudes at all, one of the same sizes in the same order;
- it is of the point of the cells the variable is on (their middles, or, for a velocity, an edge: point_of). The middles
  are never used for a variable on an edge;
- if several files will do and do not put the cells in the same places, none is used: Ambiguous names them.

The file used is said once (tell), and its signature is kept with a matchup, so that one made with another grid is made again.

Nothing here takes netcdf_lock.LOCK, which is not re-entrant: the caller of find holds it.
"""

import hashlib
import os
import re
from collections import namedtuple

import numpy as np

from oceanval import nemo, viewer_places

# the grid used for a variable: the file, the names of the longitudes and latitudes in it, the variable's own names of the
# dimensions they are on, their values, and what tells it from another grid (signature)
Beside = namedtuple("Beside", "path lon lat dims places signature")


class Ambiguous(ValueError):
    """More than one file could say where the cells are, and they differ, in words for the user."""


# pairs of the edges and corners of cells, by the point they are of (viewer_places has those of the middles)
_POINTS = {
    "u": (("glamu", "gphiu"), ("geolon_u", "geolat_u"), ("lon_u", "lat_u")),
    "v": (("glamv", "gphiv"), ("geolon_v", "geolat_v"), ("lon_v", "lat_v")),
    "f": (("glamf", "gphif"), ("geolon_c", "geolat_c"), ("lon_psi", "lat_psi"), ("ulong", "ulat"), ("xg", "yg")),
}
_OF_POINT = {pair: point for point, pairs in _POINTS.items() for pair in pairs}
# what the pairs of a file of output are called whichever point the file is of (NEMO's grid_U files)
_ANY_POINT = (("nav_lon", "nav_lat"), ("lon", "lat"), ("longitude", "latitude"))
_POINT_WORDS = {"t": "the middles of the cells", "u": "the cells' east edges (u points)",
                "v": "the cells' north edges (v points)", "f": "the cells' corners"}

# places are the same if they are this close, in cells, in this share of the cells
_CLOSE, _SHARE = 0.1, 0.99
# a file whose places are all but one of a series (a date in the name) is read once
_SERIES = 3

_simulations = []
_found = {}
_said = set()


def simulation(folder):
    """Look for grid files in the simulation's directory folder too, for the files below it."""
    folder = os.path.abspath(folder)
    if folder not in _simulations:
        _simulations.append(folder)


def _folders(path):
    """The folders a grid file for the output file path is looked for in, the nearest first."""
    folder = os.path.dirname(os.path.abspath(path))
    folders = [folder]
    above = [each for each in _simulations if folder.startswith(each.rstrip(os.sep) + os.sep)]
    if above:
        top = min(above, key=len)
        while folder != top:
            folder = os.path.dirname(folder)
            folders.append(folder)
    return folders


def _files(folder, path):
    """The files of folder that can have the grid of the output file path: (those named as a grid's are, one of each other
    type of file). One is enough of a series of files that differ by their dates."""
    from oceanval.create_recipes import _file_pattern

    try:
        names = sorted(name for name in os.listdir(folder) if re.search(r"\.nc4?$", name) and not name.startswith("."))
    except OSError:
        return [], []
    own, series = _file_pattern(path), {}
    for name in names:
        if os.path.join(folder, name) != os.path.abspath(path):
            series.setdefault(_file_pattern(name), []).append(name)
    named, others = [], []
    for pattern, members in series.items():
        if viewer_places.GRID_FILE.search(members[0]):
            named += members if len(members) <= _SERIES else [members[0], members[-1]]
        elif pattern != own:
            others.append(members[0])
    return tuple([os.path.join(folder, name) for name in some[: viewer_places.GRID_FILES]] for some in (named, others))


def _horizontal(data, variable):
    """The dimensions of a variable but for those of time and depth."""
    from oceanval import extent
    from oceanval.viewer_catalogue import _is_vertical

    return tuple(
        str(dim) for dim in variable.dims if not extent._is_time(data, dim) and not _is_vertical(data, str(dim))
    )


def point_of(data, variable, path=""):
    """The point of the cells a variable is on: "t" (their middles), "u", "v" or "f" (their corners), by the names of its
    dimensions (MOM6's xq, ROMS's xi_u), POP's grid_loc, or as NEMO's is told. "t" if nothing says."""
    dims = [str(dim).lower() for dim in variable.dims]
    # MOM6: q is on the edges, h in the middles
    east, north = (any(re.match(pattern, dim) for dim in dims) for pattern in (r"[xi]q(_|$)", r"[yj]q(_|$)"))
    if east or north:
        return "f" if east and north else "u" if east else "v"
    for dim in dims:
        roms = re.match(r"(xi|eta)_(u|v|psi)$", dim)
        if roms:
            return "f" if roms.group(2) == "psi" else roms.group(2)
    location = str(variable.attrs.get("grid_loc", ""))
    if re.fullmatch(r"\d{4}", location):
        return {"11": "t", "22": "f"}.get(location[1:3], "t")
    vertical = next((dim for dim in variable.dims if str(dim).lower().startswith("depth")), None)
    point = nemo.point_of(data, str(variable.name), vertical, path)
    return point if point in "uv" else "t"


def _grids(other, path):
    """[(dimensions, sizes, longitudes, latitudes, point)] an open file has: the viewer's, and those of the edges."""
    found = {}
    for dims, sizes, lon, lat in viewer_places.grids_in(other):
        found[lon, lat] = (dims, sizes, lon, lat)
    by_name = {str(name).lower(): str(name) for name in other.variables}
    for pair in _OF_POINT:
        if all(name in by_name for name in pair):
            lon, lat = (by_name[name] for name in pair)
            dims = viewer_places._spread_over(other.variables[lon])
            if dims and dims == viewer_places._spread_over(other.variables[lat]):
                found.setdefault((lon, lat), (dims, tuple(other.sizes[dim] for dim in dims), lon, lat))
    grids = []
    for (lon, lat), grid in found.items():
        pair = (lon.lower(), lat.lower())
        point = _OF_POINT.get(pair) or "t"
        if pair in _ANY_POINT:
            point = nemo.point_of(other, "", None, path)
            point = point if point in "uv" else "t"
        grids.append((*grid, point))
    return grids


# a grid that can be of a variable: how sure that is (0 the surest), the file, and as in Beside
_Candidate = namedtuple("_Candidate", "rank path lon lat on dims")


def _candidates(path, wanted, elsewhere):
    """The _Candidates of the file path, the best rank of them only, the likeliest first. Grids of another point
    are added to elsewhere, as (path, point)."""
    from oceanval.viewer_catalogue import open_dataset

    dims, sizes, point, named, nominal = wanted
    try:
        with open_dataset(path) as other:
            grids = _grids(other, path)
            if len(named) == 2 and all(name in other.variables for name in named) and not any(named == each[2:4] for each in grids):
                on = viewer_places._spread_over(other.variables[named[0]])
                if on == viewer_places._spread_over(other.variables[named[1]]):
                    grids.append((on, tuple(other.sizes[dim] for dim in on), *named, point))
    except Exception:  # noqa: BLE001 - it has no grid that can be read
        return []
    known, found = dict(zip(dims, sizes)), []
    for on, shape, lon, lat, of in grids:
        same_names = all(known.get(dim) == size for dim, size in zip(on, shape))
        same_sizes = tuple(sizes[-len(shape):]) == tuple(shape) and np.prod(shape) >= viewer_places.FEWEST_CELLS
        # what the variable says its places are called, which says their point too, unless every point's are called so
        said = (lon, lat) == named
        if not (same_names or same_sizes) or (nominal and (len(shape) < 2 or not (same_names or said))):
            continue
        if of != point and not (said and (lon.lower(), lat.lower()) not in _ANY_POINT):
            elsewhere.append((path, of))
            continue
        found.append(_Candidate(
            0 if said else 1 if same_names else 2, path, lon, lat, tuple(on), tuple(on) if same_names else dims[-len(shape):],
        ))
    best = min((each.rank for each in found), default=None)
    return [each for each in found if each.rank == best]


def _read(candidates):
    """The Beside of the first of candidates, all of one file, that places the cells, or None."""
    from oceanval.viewer_catalogue import open_dataset

    for each in candidates:
        with open_dataset(each.path) as other:
            places = viewer_places.read_grid(other, each.on, each.lon, each.lat)
        if places is not None:
            placed = _placed(places)
            places = [np.where(placed, values, np.nan) for values in places]
            # of the places, not of when the file was written: a copy of it is the same grid
            mark = hashlib.sha1(b"".join(np.ascontiguousarray(values).tobytes() for values in places)).hexdigest()[:12]
            signature = f"{os.path.basename(each.path)}|{each.lon}|{each.lat}|{mark}"
            return Beside(each.path, each.lon, each.lat, each.dims, places, signature)
    return None


def _placed(places):
    """Which cells have a place: not missing, nor the one place a model gives every cell it leaves out (NEMO's -1, -1)."""
    lon, lat = places
    good = np.isfinite(lon) & np.isfinite(lat)
    if good.any():
        pairs, counts = np.unique(lon[good] + 1j * lat[good], return_counts=True)
        if counts.max() > max(20, 0.001 * lon.size) and pairs.size > 1:
            good &= lon + 1j * lat != pairs[counts.argmax()]
    return good


def filled(lon, lat):
    """The longitudes and latitudes of a grid (2-D arrays) with those missing (of land the model leaves out) worked out:
    each goes on from the nearest cell with a place by the steps between the cells there. CDO needs them: from a grid with
    places missing it regrids fewer cells than it should, and gives the wrong nearest one. They hold no values, so
    they need only be about where the cells would be."""
    from scipy import ndimage

    missing = ~(np.isfinite(lon) & np.isfinite(lat))
    if not missing.any() or missing.all():
        return lon, lat
    away, up = np.radians(lon), np.radians(lat)
    globe = np.stack([np.cos(up) * np.cos(away), np.cos(up) * np.sin(away), np.sin(up)])
    near = ndimage.distance_transform_edt(missing, return_distances=False, return_indices=True)
    out = globe[:, near[0], near[1]]
    for axis in (0, 1):
        # the step to the next cell, a mean over those about each cell
        step = np.full(globe.shape, np.nan)
        step[(slice(None), *(slice(None, -1) if each == axis else slice(None) for each in (0, 1)))] = np.diff(globe, axis=axis + 1)
        known = np.isfinite(step[0]).astype(float)
        weight = ndimage.uniform_filter(known, 5, mode="constant")
        for each in range(3):
            total = ndimage.uniform_filter(np.nan_to_num(step[each]), 5, mode="constant")
            mean = np.divide(total, weight, out=np.zeros_like(total), where=weight > 1e-9)
            out[each] += mean[near[0], near[1]] * (np.indices(lon.shape)[axis] - near[axis])
    out /= np.linalg.norm(out, axis=0)
    # in the turn of the globe the longitudes are in
    made_lon, made_lat = np.degrees(np.arctan2(out[1], out[0])), np.degrees(np.arcsin(np.clip(out[2], -1, 1)))
    beside = lon[near[0], near[1]]
    made_lon = beside + (made_lon - beside + 180) % 360 - 180
    return np.where(missing, made_lon, lon), np.where(missing, made_lat, lat)


def _same_places(one, other):
    """Whether two grids put the cells that both place in the same places."""
    if one[0].shape != other[0].shape:
        return False
    both = np.isfinite(one[0] + one[1] + other[0] + other[1])
    if not both.any():
        return False
    east = ((one[0] - other[0] + 180) % 360 - 180) * np.cos(np.radians(one[1]))
    apart = np.hypot(east, one[1] - other[1])[both]
    cell = 0.0
    if one[0].ndim == 2 and min(one[0].shape) > 1:
        steps = np.hypot(
            ((np.diff(one[0], axis=1) + 180) % 360 - 180) * np.cos(np.radians(one[1][:, 1:])), np.diff(one[1], axis=1)
        )[both[:, 1:] & both[:, :-1]]
        cell = float(np.median(steps)) if steps.size else 0.0
    return bool(np.mean(apart <= max(_CLOSE * cell, 1e-3)) >= _SHARE)


def _chosen(found, variable):
    """The one of found (Besides) to use. Raises Ambiguous if they do not agree."""
    first = found[0]
    differ = [each for each in found[1:] if not _same_places(first.places, each.places)]
    if differ:
        names = [os.path.basename(first.path), *(os.path.basename(each.path) for each in differ)]
        raise Ambiguous(
            f"OceanVal cannot tell where the cells of {variable} are: {len(names)} files in {os.path.dirname(first.path)} "
            f"could say, and they do not agree ({', '.join(names)}). Keep only the model's own grid file there."
        )
    # the one with the fewest places missing
    return max(found, key=lambda each: int(np.isfinite(each.places[0]).sum()))


def find(path, data, variable, nominal=False):
    """(the Beside of variable, a DataArray of the open output file data at path, or None if no file has its grid; why
    not, "" if there is nothing to add). nominal: the output has longitudes and latitudes, but only nominal ones. Raises
    Ambiguous if there are several that differ."""
    from oceanval.create_recipes import _file_pattern

    dims = _horizontal(data, variable)
    sizes = tuple(int(variable.sizes[dim]) for dim in dims)
    if not dims:
        return None, ""
    named = [name for name in _coordinates(variable) if name not in data.variables]
    lon = next((name for name in named if "lon" in name.lower() or name.lower().startswith(("glam", "x"))), None)
    lat = next((name for name in named if "lat" in name.lower() or name.lower().startswith(("gphi", "y"))), None)
    wanted = (dims, sizes, point_of(data, variable, path), (lon, lat) if lon and lat else (), bool(nominal))
    elsewhere = []
    for folder in _folders(path):
        key = (folder, _changed(folder), _file_pattern(path), wanted)
        if key in _found:
            kept, when = _found[key]
            if _changed(kept.path) == when:
                return kept, ""
        named_so, others = _files(folder, path)
        found = [each for each in (_candidates(file, wanted, elsewhere) for file in named_so) if each]
        if min((each[0].rank for each in found), default=2) == 2:
            # nothing sure among those named as a grid's
            found += [each for each in (_candidates(file, wanted, elsewhere) for file in others) if each]
        for rank in sorted({each[0].rank for each in found}):
            read = [each for each in (_read(some) for some in found if some[0].rank == rank) if each is not None]
            if read:
                chosen = _chosen(read, variable.name)
                _found[key] = (chosen, _changed(chosen.path))
                return chosen, ""
    if elsewhere:
        file, of = elsewhere[0]
        return None, (
            f"{os.path.basename(file)} has the places of {_POINT_WORDS[of]}, but {variable.name} is on "
            f"{_POINT_WORDS[wanted[2]]}."
        )
    return None, ""


def _coordinates(variable):
    return str(variable.attrs.get("coordinates", variable.encoding.get("coordinates", "")) or "").split()


def _changed(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return None


def sentence(found, variable, nominal=False):
    """What is said of the grid file used."""
    why = "only nominal longitudes and latitudes" if nominal else "no longitudes and latitudes"
    return (
        f"The model's output has {why} for {variable}, so where its cells are is read from {found.path} "
        f"({found.lon} and {found.lat})."
    )


# what is said when a page's Continue is asked for before the grid file it names is approved
NOT_APPROVED = "Approve the file the coordinates are read from first."


def not_approved(grids, approved):
    """Whether any of grids (see extent.grids_beside) is not among approved, the paths of the files the user approved."""
    paths = {path for path in approved if isinstance(path, str)} if isinstance(approved, (list, tuple)) else set()
    return any(grid.get("path") not in paths for grid in grids or [])


def tell(found, variable, nominal=False, again=False):
    """Say which grid file is used, once for each file and variable, or again if it is to be. Returns what was said, or None."""
    key = (found.path, found.lon, str(variable))
    if key in _said and not again:
        return None
    _said.add(key)
    text = sentence(found, variable, nominal)
    print(text)
    return text

