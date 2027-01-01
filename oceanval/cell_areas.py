"""The areas of a model's cells, worked out from the places of their centres.

A spatial mean is weighted by the areas of the cells. CDO has them if the file
gives them (CF's cell_measures), or the cells' corners, or if the grid is one of
longitudes by latitudes. Those are used as they are, whatever they are: corners that are wrong are a fault of the data, and
nothing here looks for them. For a curvilinear grid with neither (ROMS, most raw NEMO
output, WRF's) it weights every cell the same. Here the areas are worked out
from the centres, and given to CDO (setgridarea), which then takes the mean of the field as it is.
Nothing is regridded, so no cell is lost beside land.

A cell reaches half way to each of its four neighbours: its sides are half the steps
from the neighbour before it to the one after, in each direction of the grid, and
its area is that of the parallelogram they make (areas). At an edge of the grid, or beside a
cell with no place, the step to the other neighbour stands for both, and a cell between two of them has the
mean area of the cells about it. It holds for any grid of
rows and columns, turned, stretched, on a projection, across the dateline or a pole, as it is
worked out on the globe. A cell has no area, and is not counted, if

- it has no place, or only a placeholder (extent._without_placeholders), or one that OceanVal
  filled in a hair from a neighbour's (extent._filled);
- it is another's copy: the halo of a global grid, and the rows that are folded at the
  north of a tripolar one (copies). The first with a value is counted.

ROMS output has the sizes of its cells, pm and pn. Where OceanVal can read them (roms.keep_sizes) the areas are those, and only
what shares its place with another cell is worked out here.

A mesh, whose cells have no neighbours to be told from the file, a single row, and a
grid with no longitudes and latitudes are left as they were (centre_areas gives None).

The areas are worked out once for each grid, kept by its coordinates. Only the
coordinates are read, and the first map of a small file where cells are repeated.
"""

import hashlib
import os
import warnings

import numpy as np
import xarray as xr

from oceanval import extent, mean_method, netcdf_lock, roms
from oceanval.quiet_nc import nc

# CDO's radius of the Earth, in m
RADIUS = 6371000.0
# steps shorter than this (m), or this share of the grid's usual one, are to a place that was filled in: extent._filled
# puts them 1e-5 degrees apart for each cell
HAIR = 3.0
HAIR_SHARE = 0.05
# a step this many times longer than the one to the other side goes to a cell that is not beside this one: a seam of
# the grid, or an odd place
JUMP = 5.0
# more cells than this at one place are no copies, but have a placeholder
MOST_COPIES = 8
# the rows worked on at once
ROWS = 256
# why there is no total
NO_AREAS = (
    "the areas of the cells of its grid cannot be worked out. The files give neither the cells' areas nor their corners, "
    "and OceanVal can only work them out from the positions of the cells on a grid of rows and columns, "
    "not on a mesh, a single row or column of cells, or a grid with no longitudes and latitudes. " + mean_method.MESH_ADVICE
)


class NoAreas(ValueError):
    """The areas of a grid's cells are not known, so there is no total over them."""


# the grid's coordinates (their hash) -> its Areas, or None if they cannot be told
_known = {}
# (the grid's hash, which of the repeated cells have values) -> the file of areas for CDO
_files = {}


def _globe(lon, lat):
    """Places as points on a globe of radius 1, in an array of (..., 3)."""
    lon, lat = np.radians(lon), np.radians(lat)
    return np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)], axis=-1)


def _steps(points, axis):
    """The steps from each of points to the next along axis (0 or 1), as long as
    the way over the globe (not through it), and their lengths."""
    step = np.diff(points, axis=axis)
    length = np.linalg.norm(step, axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        way = 2 * np.arcsin(np.clip(length / 2, 0, 1))
        step *= np.where(length > 0, way / length, 1.0)[..., None]
    return step, way


def _usual(lon, lat, axis):
    """The usual length of the steps along axis, from a sample of the grid's rows or columns."""
    other = 1 - axis
    chosen = np.unique(np.linspace(0, lon.shape[other] - 1, min(200, lon.shape[other])).astype(int))
    _, way = _steps(_globe(np.take(lon, chosen, axis=other), np.take(lat, chosen, axis=other)), axis)
    way = way[np.isfinite(way) & (way > 1e-9)]
    return float(np.median(way)) if way.size else np.nan


def _side(step, way, axis, count, hair):
    """The side of each cell along axis: half the steps from the cell before it
    and to the one after. NaN if neither can be used. step and way are _steps', with
    the steps into and out of each of the count cells; those off the grid are NaN."""
    def part(values, first):
        index = [slice(None)] * values.ndim
        index[axis] = slice(first, first + count)
        return values[tuple(index)]

    before, after = part(step, 0), part(step, 1)
    long_before, long_after = part(way, 0), part(way, 1)
    with np.errstate(invalid="ignore"):
        use_before, use_after = long_before > hair, long_after > hair
        both = use_before & use_after
        use_before = use_before & ~(both & (long_before > JUMP * long_after))
        use_after = use_after & ~(both & (long_after > JUMP * long_before))
    total = np.where(use_before[..., None], before, 0.0) + np.where(use_after[..., None], after, 0.0)
    number = use_before.astype("float64") + use_after
    with np.errstate(invalid="ignore", divide="ignore"):
        return total / np.where(number > 0, number, np.nan)[..., None]


def areas(lon, lat):
    """The areas (m2, 0 for a cell with none) of the cells of a grid of rows and columns whose centres are at lon and
    lat (2-D arrays, NaN for a cell with no place). A few rows are worked on at a time: the biggest grids have over 20 million cells."""
    rows, columns = lon.shape
    hairs = []
    for axis in (0, 1):
        usual = _usual(lon, lat, axis)
        if not np.isfinite(usual):
            return np.zeros(lon.shape)
        hairs.append(min(HAIR / RADIUS, HAIR_SHARE * usual))
    out = np.zeros(lon.shape)
    alone = []
    for first in range(0, rows, ROWS):
        last = min(first + ROWS, rows)
        low, high = max(first - 1, 0), min(last + 1, rows)
        points = _globe(lon[low:high], lat[low:high])
        # with a row or column of nothing off each edge of the grid
        up, up_way = _steps(np.pad(points, ((first == 0, last == rows), (0, 0), (0, 0)), constant_values=np.nan), 0)
        own = points[first - low:last - low]
        across, across_way = _steps(np.pad(own, ((0, 0), (1, 1), (0, 0)), constant_values=np.nan), 1)
        up = _side(up, up_way, 0, last - first, hairs[0])
        across = _side(across, across_way, 1, columns, hairs[1])
        found = np.linalg.norm(np.cross(up, across), axis=-1) * RADIUS**2
        nothing = ~np.isfinite(found)
        with np.errstate(invalid="ignore"):
            hair = (up_way[:-1] <= hairs[0]) | (up_way[1:] <= hairs[0]) | (across_way[:, :-1] <= hairs[1]) | (across_way[:, 1:] <= hairs[1])
        alone.append(np.flatnonzero(nothing & ~hair & np.isfinite(own[..., 0])) + first * columns)
        found[nothing] = 0.0
        out[first:last] = found
    _between(out, np.concatenate(alone))
    # a row of cells at a pole is all in one place: each is the thin triangle from the pole half way to the next row
    pole = np.abs(lat) > 90 - 1e-6
    for row in np.flatnonzero(pole.all(axis=1)):
        beside = row + 1 if row + 1 < rows else row - 1
        half = np.radians(90 - np.abs(lat[beside])) / 2
        turn = np.abs(np.gradient(np.unwrap(np.radians(lon[beside]))))
        out[row] = np.nan_to_num(turn * (1 - np.cos(half))) * RADIUS**2
    return out


def _between(area, cells):
    """Give cells (their numbers), which have a place but no neighbour with one on either side, as in an inlet a cell wide of a
    grid with no places on land, the mean area of the cells about them that have one: those up to two away. Changes area."""
    rows, columns = area.shape
    total, number = np.zeros(cells.size), np.zeros(cells.size)
    known = area.copy() if cells.size else area
    for down in range(-2, 3):
        for along in range(-2, 3):
            row, column = cells // columns + down, cells % columns + along
            there = (row >= 0) & (row < rows) & (column >= 0) & (column < columns)
            near = np.where(there, known[np.clip(row, 0, rows - 1), np.clip(column, 0, columns - 1)], 0.0)
            total += near
            number += near > 0
    area.ravel()[cells] = np.divide(total, number, out=np.zeros(cells.size), where=number > 0)


def copies(lon, lat, area):
    """The cells that share their place with another, as (their numbers in
    the grid, the number of the place of each), in the order of the places and then of
    the cells. Those with no area are none. area is set to 0 for cells more of which are at one place than a halo and a fold repeat."""
    usual = min(_usual(lon, lat, 0), _usual(lon, lat, 1))
    # as near as a halo written in single precision is to the cells it repeats
    near = min(5e-6, 0.02 * usual)
    held = np.flatnonzero((area.ravel() > 0) & (np.abs(lat.ravel()) < 90 - 1e-6))
    code = np.zeros(held.size, dtype="uint64")
    away, up = np.radians(lon.ravel()[held]), np.radians(lat.ravel()[held])
    with np.errstate(over="ignore"):
        for values, factor in (
            (np.cos(up) * np.cos(away), 0x9E3779B97F4A7C15), (np.cos(up) * np.sin(away), 0xC2B2AE3D27D4EB4F),
            (np.sin(up), 0x165667B19E3779F9),
        ):
            code += np.rint(values / near).astype("int64").astype("uint64") * np.uint64(factor)
            code ^= code >> np.uint64(29)
    order = np.argsort(code, kind="stable")
    code = code[order]
    new = np.concatenate([[True], code[1:] != code[:-1]]) if code.size else np.zeros(0, dtype=bool)
    place = np.cumsum(new) - 1
    number = np.bincount(place) if place.size else np.zeros(0, dtype=int)
    repeated = number[place] > 1 if place.size else np.zeros(0, dtype=bool)
    cells, place = held[order][repeated], place[repeated]
    many = number[place] > MOST_COPIES if place.size else np.zeros(0, dtype=bool)
    area.ravel()[cells[many]] = 0.0
    return cells[~many], place[~many]


class Areas:
    """The areas of a grid's cells, with the copies among them (see copies)."""

    def __init__(self, lon, lat, area=None):
        area = areas(lon, lat) if area is None else area
        self.cells, self.place = copies(lon, lat, area)
        self.area = area.astype("float32")

    def counted(self, there):
        """The areas with each place counted once: the first of its cells that there (which of the cells
        with copies have a value) is true of, or its first."""
        area = self.area
        if self.cells.size:
            order = np.lexsort((self.cells, ~there, self.place))
            first = np.concatenate([[True], np.diff(self.place[order]) != 0])
            area = area.copy()
            area.ravel()[self.cells[order][~first]] = 0.0
        return area


def _hash(*arrays):
    made = hashlib.blake2b(digest_size=16)
    for one in arrays:
        made.update(str(one.shape).encode())
        made.update(np.ascontiguousarray(one).tobytes() if one.size < 1000 else memoryview(np.ascontiguousarray(one)).cast("B"))
    return made.hexdigest()


def _centres(data, key):
    """The longitudes and latitudes of the cells of key in the dataset data, on the last two of
    its dimensions as 2-D arrays (NaN for a cell with no place), or None if it is not on a curvilinear grid of
    rows and columns whose places are known."""
    found = extent.find(data, key)
    if found is None or found.lon.ndim != 2 or found.lon.dims != found.lat.dims or min(found.lon.shape) < 2:
        return None
    dims = [dim for dim in data[key].dims if dim in found.lon.dims]
    if len(dims) != 2:
        return None
    lon, lat = (one.transpose(*dims) for one in extent._without_placeholders(found.lon, found.lat))
    lon = extent._on_earth(np.asarray(lon.values, dtype="float64"), "lon")
    lat = extent._on_earth(np.asarray(lat.values, dtype="float64"), "lat")
    return lon, np.clip(lat, -90, 90), dims


def _first_map(data, key, dims):
    """The first map of key: which cells have a value."""
    variable = data[key]
    return np.isfinite(np.asarray(variable.isel({dim: 0 for dim in variable.dims if dim not in dims}).values, dtype="float64"))


def _of_roms(data, key, lon, lat, dims):
    """(their hash, the Areas of the cells of key at lon and lat) from ROMS's own sizes of them, or None if the file does not
    say where they are, or they are not of these cells."""
    path = roms.sizes_named(data)
    if path is None:
        return None
    there = _first_map(data, key, dims)
    grid = _hash(lon, lat, there, np.frombuffer(path.encode(), dtype="uint8")) + str(os.path.getmtime(path))
    if grid not in _known:
        try:
            area = roms.areas_at(path, lon, lat, there)
        except Exception:  # noqa: BLE001 - worked out from the middles of the cells instead
            area = None
        if area is not None:
            # as for any other grid, a cell with no place is not counted
            area[~(np.isfinite(lon) & np.isfinite(lat))] = 0.0
        _known[grid] = None if area is None else Areas(lon, lat, area)
    return None if _known[grid] is None else (grid, _known[grid])


def _areas_of(data, key):
    """(the hash of the grid of key in the dataset data, its Areas, its dimensions, the route of mean_method they are by), or
    None if they cannot be told."""
    centres = _centres(data, key)
    if centres is None:
        return None
    lon, lat, dims = centres
    own = _of_roms(data, key, lon, lat, dims)
    if own is not None:
        return (*own, dims, mean_method.ROMS)
    grid = _hash(lon, lat)
    if grid not in _known:
        made = Areas(lon, lat)
        _known[grid] = made if (made.area > 0).any() else None
    return None if _known[grid] is None else (grid, _known[grid], dims, mean_method.CENTRES)


def _written(grid, found, there, dims):
    """The file of the areas, for CDO's setgridarea."""
    key = (grid, _hash(there))
    if key not in _files or not os.path.exists(_files[key]):
        path = nc.temp_file.temp_file(".nc")
        nc.session.append_safe(path)
        xr.Dataset({"cell_area": (dims, found.counted(there), {"units": "m2", "standard_name": "cell_area"})}).to_netcdf(
            path, encoding={"cell_area": {"_FillValue": None}}
        )
        _files[key] = path
    return _files[key]


def worked_out(path, key):
    """(a file of the areas of the cells of key's grid in path, a file OceanVal has made of a model's output, for CDO's
    setgridarea, and the route of mean_method they are by: ROMS's own sizes of its cells, or their centres, see the module).
    (None, None) if they cannot be worked out."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        known = _areas_of(data, key)
        if known is None:
            return None, None
        grid, found, dims, route = known
        there = np.zeros(0, dtype=bool)
        if found.cells.size:
            there = _first_map(data, key, dims).ravel()[found.cells]
        return _written(grid, found, there, dims), route


def centre_areas(path, key):
    """worked_out's file alone."""
    return worked_out(path, key)[0]


def roms_areas(path, key):
    """worked_out's file if the areas are by ROMS's own sizes of the cells, else None."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        if roms.sizes_named(data) is None:
            return None
    areas, route = worked_out(path, key)
    return areas if route == mean_method.ROMS else None


def left_out(path, key, dropped):
    """Why dropped of the cells of key's first map in path are not counted by centre_areas: {"copies", "no_position"}."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        _, found, dims, _ = _areas_of(data, key)
        there = _first_map(data, key, dims).ravel()
    copied = 0
    if found.cells.size:
        copied = int((there[found.cells] & (found.counted(there[found.cells]).ravel()[found.cells] == 0)).sum())
    return {"copies": copied, "no_position": max(dropped - copied, 0)}


def example(path, key):
    """A cell of key's grid in path to show how the areas are worked out from the centres, as near the middle of those with values as
    there is one with all its neighbours and theirs: {"lon", "lat" (5 rows by 5 columns, it in the middle), "area_km2"}. None if no
    cell will do, as on a grid of fewer rows, or all of whose cells are far longer than wide (oceanval.area_figure draws it)."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        centres = _centres(data, key)
        known = _areas_of(data, key)
        if centres is None or known is None or known[3] != mean_method.CENTRES:
            return None
        lon, lat, dims = centres
        there = _first_map(data, key, dims)
    area = known[1].area
    if min(lon.shape) < 5:
        return None
    row, column = (each + 2 for each in np.nonzero(there[2:-2, 2:-2] & (area[2:-2, 2:-2] > 0)))
    if not row.size:
        return None
    order = np.argsort((row - np.median(row)) ** 2 + (column - np.median(column)) ** 2, kind="stable")
    for j, i in zip(row[order[:2000]], column[order[:2000]]):
        block = slice(j - 2, j + 3), slice(i - 2, i + 3)
        if not (np.isfinite(lon[block]) & np.isfinite(lat[block])).all() or np.abs(lat[block]).max() > 85:
            continue
        # no seam, and none filled in: all the steps about as long
        ways = np.concatenate([_steps(_globe(lon[block], lat[block]), axis)[1].ravel() for axis in (0, 1)])
        if ways.min() > 0 and ways.max() <= JUMP * ways.min():
            return {
                "lon": np.round(lon[block], 6).tolist(), "lat": np.round(lat[block], 6).tolist(),
                "area_km2": float(area[j, i]) / 1e6,
            }
    return None


def cdo_has_areas(path, key):
    """Whether CDO has the areas of the cells of key's grid in path, from the file's areas or corners, or its axes."""
    ds = nc.open_data(path, checks=False)
    ds.cdo_command(f"gridarea -select,name={key},timestep=1,levidx=1")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ds.run()
    except Exception:
        return False
    return True


def no_total(path, key):
    """Why there can be no total of key, a variable of the model's output file path, or None. Only what the file says of
    its grid is read, for the window to say so before anything is worked out: None too if that does not settle it."""
    try:
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
            found = extent.find(data, key)
            if found is None or key not in data.variables:
                return None
            bounds = [extent._attribute(one, "bounds") for one in (found.lon, found.lat)]
            if all(name in data.variables for name in bounds):
                return None
            if any(word in data.variables for word in extent._attribute(data[key], "cell_measures").split()):
                return None
            if found.lon.ndim == 2:
                known = min(found.lon.shape) > 1
            else:
                known = found.lon.dims != found.lat.dims and min(found.lon.size, found.lat.size) > 1
        # a grid file beside it can have the corners
        return None if known or extent.grid_beside_of(path, key) else NO_AREAS
    except Exception:
        return None


def one_cell_of_a_mesh(path, key):
    """Whether key in path has a single cell, with no place, though it is on a mesh (as SCHISM's output is): CDO takes a mesh it
    does not know for levels, so the surface is one cell, whose mean it gives without a warning."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        variable = data[key]
        cells = int(np.prod([variable.sizes[name] for name in variable.dims if "time" not in name.lower()]))
        return cells == 1 and bool(extent._attribute(variable, "mesh")) and extent.find(data, key) is None
