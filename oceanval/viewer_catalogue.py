"""What a simulation's output holds, for the viewer (the window's View
simulation output): its streams (file types), the variables in each, and the
times of every file. Also the reading of the slices the viewer plots, which is
all that is ever read of the data, as the files can be many GB.

The variables are read from the first file of each stream (every file of a
stream holds the same ones), as analysis.streams does; the times from every
file (see oceanval.viewer_times). Files whose variables are not all on the same
time axis are a stream for each of them. Steps that have no dates (the months
of a climatology, files with no time in them) are in the order of the files,
and called by what they are. Reading every file's times is the long part
for output of thousands of files, so scan(wait=False) returns a Catalogue that
has only the first file of each stream's times (and those kept in the cache),
and Catalogue.read_times, run in the background, reads the rest in a process
of its own and then gives each stream all its times.

Every read of a file in the window's process holds oceanval.netcdf_lock.LOCK,
which is not re-entrant: nothing here takes it while holding it.
"""

import os
import re
import threading
from collections import OrderedDict

import numpy as np
import xarray as xr
from xarray.backends.locks import HDF5_LOCK, NETCDFC_LOCK, combine_locks

from oceanval import nemo, unfinished
from oceanval import viewer_mesh as fvcom
from oceanval import viewer_levels, viewer_nemo, viewer_places, viewer_roms
from oceanval import viewer_times as file_times
from oceanval.create_recipes import _file_pattern, simulation_paths
from oceanval.netcdf_lock import LOCK
from oceanval.viewer_places import LAT_UNITS as _LAT_UNITS
from oceanval.viewer_places import LON_UNITS as _LON_UNITS
from oceanval.viewer_times import default_cores, natural_key

# read in a process of their own once there are this many files to read
PARALLEL_FROM = file_times.PARALLEL_FROM

# the names of vertical dimensions, as OceanVal tells them
_VERTICAL = ("depth", "lev", "sig", "s_rho", "z", "height", "nz", "deptht", "depthu", "depthv", "depthw")
# and what is in the names meshes give theirs (nmesh2d_layer, nVertLevels, nSCHISM_vgrid_layers)
_LAYERED = ("layer", "level", "vgrid")


class Stopped(Exception):
    """A scan that was stopped as it is no longer wanted."""


# ---- the variables of a file ----

def _attr(variable, name):
    value = variable.attrs.get(name, "")
    return str(value) if value is not None else ""


def _is_vertical(ds, dim):
    name = dim.lower()
    if dim in ds.variables:
        attrs = ds[dim].attrs
        if str(attrs.get("axis", "")).upper() == "Z" or attrs.get("positive") in ("up", "down"):
            return True
        if str(attrs.get("standard_name", "")) in ("depth", "height", "altitude"):
            return True
    # (the edges of ROMS's cells, which CROCO's files can have no variable of; not a prefix, as "s_w" begins other words)
    if name == viewer_roms.EDGES or viewer_levels.DIMENSIONS.fullmatch(name):
        return True
    return any(name.startswith(word) for word in _VERTICAL) or any(word in name for word in _LAYERED)


def _bounds_names(ds):
    names = set()
    for variable in ds.variables.values():
        for key in ("bounds", "climatology", "edges"):
            if key in variable.attrs:
                names.add(str(variable.attrs[key]))
    return names


def _lonlat(ds, name, spanning=None):
    """The names of the longitude and latitude of variable name, or Nones:
    its coordinates with a standard_name, units or name that says so (the
    rules of ncplot's get_dims, without metpy). A variable no coordinates
    name (an unstructured mesh's, as SHYFEM, ADCIRC and SCHISM write them:
    longitude and latitude variables on its nodes, which nothing points at)
    takes any variable of the file on its dimensions whose standard_name or
    units say it is a longitude or latitude.

    Attributes and dimensions are read through ds.variables, never ds[key]:
    the latter builds a DataArray every time, which made this quadratic in
    the number of variables (36 seconds for a 335-variable NEMO restart).
    spanning, if given, is a dict this keeps the variables on each set of
    dimensions in: that list is the same for every variable on them.
    """
    variables = ds.variables
    variable = variables[name]
    dims = set(variable.dims)
    candidates = list(ds[name].coords)
    for word in _attr(variable, "coordinates").split():
        if word in variables and word not in candidates:
            candidates.append(word)
    candidates += [dim for dim in variable.dims if dim in variables and dim not in candidates]
    # (a rotated grid's rlon is no longitude: a coastline would be in the wrong place)
    candidates = [key for key in candidates if not viewer_places.on_a_projection(variables[key])]
    # (those worked out or found for it are better than its own)
    candidates = [key for key in candidates if viewer_places.ADDED in variables[key].attrs] or candidates

    def find(keys, standard, units, words):
        for key in keys:
            attrs = variables[key].attrs
            if str(attrs.get("standard_name", "")) == standard:
                return key
        for key in keys:
            if str(variables[key].attrs.get("units", "")).lower() in units:
                return key
        for key in keys:
            if any(key.lower().startswith(word) or key.lower().endswith(word) for word in words):
                return key
        return None

    lon = find(candidates, "longitude", _LON_UNITS, ("lon", "nav_lon", "glamt"))
    lat = find(candidates, "latitude", _LAT_UNITS, ("lat", "nav_lat", "gphit"))
    if lon is None or lat is None:
        on_dims = spanning if spanning is not None else {}
        over = frozenset(variable.dims)
        if over not in on_dims:
            on_dims[over] = [
                key for key, other in variables.items()
                if other.ndim and set(other.dims) <= dims
            ]
        others = [key for key in on_dims[over] if key != name]
        lon = lon or find(others, "longitude", _LON_UNITS, ())
        lat = lat or find(others, "latitude", _LAT_UNITS, ())
    # coordinates that do not span the variable's own dimensions cannot place it
    for key in (lon, lat):
        if key is not None and not set(variables[key].dims) <= dims:
            return None, None
    return lon, lat


def _is_connectivity(ds, name):
    """Whether variable name is a mesh's table of the nodes of each element
    (UGRID's face_node_connectivity, FVCOM's nv, SHYFEM's element_index): a
    table of indices, not a field to map."""
    variable = ds[name]
    if str(variable.attrs.get("cf_role", "")).endswith("_connectivity"):
        return True
    return variable.dtype.kind in "iu" and variable.ndim == 2 and min(variable.shape) in (3, 4)


def _time_dims(dims, times):
    """The dimensions of times among dims, those of a variable: times is the name of the one there can be (None: there is
    none), or a list of the dimensions of each time axis (viewer_times), of which it is on the one of the most of its."""
    axes = [] if times is None else [[times]] if isinstance(times, str) else times
    on = [axis for axis in axes if axis and set(axis) <= set(dims)]
    return max(on, key=lambda axis: (len(axis), axis == [dim for dim in dims if dim in axis]), default=[])


def describe_variables(ds, times):
    """{name: about} for each data variable of ds (an open xarray Dataset):
    its long_name, units, dims, sizes, which dims are times (see _time_dims),
    which is vertical, which are the horizontal ones, and its
    longitude/latitude names. Those of text are left out. For FVCOM output
    (see describe_fvcom), "mesh" says what of the mesh a variable is on."""
    if fvcom.looks_like_fvcom(ds):
        return describe_fvcom(ds, times)
    skip = _bounds_names(ds)
    coords = set(ds.coords)
    found = {}
    # vertical dim -> which end is the surface, for levels with no depths (the variables on one dim share it)
    ends = {}
    # vertical dim -> which way its depths run (see _positive)
    ways = {}
    # vertical dim -> which end is the surface, where its values are s or sigma (viewer_roms.surface_end), else None
    shares = {}
    # vertical dim -> what says how deep its levels are, where they have no depths of their own (viewer_levels.Source)
    deep = {}
    # dimensions -> the variables on them, which every variable on them shares (see _lonlat)
    spanning = {}
    places = {
        name: _lonlat(ds, name, spanning) for name, variable in ds.data_vars.items()
        if name not in skip and name not in coords and variable.ndim
    }
    # the longitudes and latitudes of other variables (a mesh's, which are data variables) are not maps of their own
    skip |= {key for pair in places.values() for key in pair if key is not None}
    # nor is what describes a mesh
    skip |= viewer_places.mesh_variables(ds)
    meshes = viewer_places.meshes_in(ds)
    for name, variable in ds.data_vars.items():
        if name in skip or name in coords or variable.ndim == 0 or variable.dtype.kind in "SUO":
            continue
        if name.endswith(("_bnds", "_bounds")):
            continue
        lon, lat = places[name]
        if lon is None and _is_connectivity(ds, name):
            continue
        dims = list(variable.dims)
        time_dims = _time_dims(dims, times)
        rest = [dim for dim in dims if dim not in time_dims]
        vertical = next((dim for dim in rest if _is_vertical(ds, dim)), None)
        # the last two of the others are the horizontal ones; any before them are taken at their first index
        others = [dim for dim in rest if dim != vertical]
        horizontal = others[-2:]
        # an unstructured grid (ICON's, FESOM's): the cells along one dimension, each with its longitude and latitude
        cells = None
        # (through ds.variables, as in _lonlat)
        placed_on = () if lon is None else ds.variables[lon].dims
        if lon is not None and placed_on == ds.variables[lat].dims and len(placed_on) == 1 and placed_on[0] in others:
            cells = placed_on[0]
            horizontal = [cells]
        elif lon is not None and _in_tiles(ds, lon, lat, others):
            # one in tiles (MITgcm's LLC, a cubed sphere): all of them are one map, of cells along three dimensions
            horizontal = [dim for dim in others if dim in placed_on]
            cells = horizontal[0]
        # a mesh whose cells' corners are known, which is drawn as them, and need have no longitudes
        faces = next((mesh for mesh in meshes if mesh["dim"] in others), None)
        if faces is not None:
            cells = faces["dim"]
            horizontal = [cells]
        levels = int(variable.sizes[vertical]) if vertical else 1
        labels, surface = None, 0
        # (values that are no depths: ROMS's s, a share of the water)
        if vertical and vertical not in shares:
            shares[vertical] = viewer_roms.surface_end(ds, vertical)
        # the variable with their depths: the dimension's own, or another along it
        along = _depths_along(ds, vertical) if vertical and shares[vertical] is None else None
        values = _level_values(ds, along or vertical) if vertical and not shares[vertical] else list(range(levels))
        if along not in (None, vertical):
            # (Delft3D 4 has them for all its layers, and can write some)
            values = viewer_levels.values_along(ds, vertical, along) or values
        if vertical and levels > 1 and along is None:
            if vertical not in deep:
                deep[vertical] = _sources(ds, vertical, time_dims)
            if vertical not in ends:
                ends[vertical] = shares[vertical] or viewer_levels.surface_end(ds, vertical, deep[vertical], time_dims) or _ends(
                    ds, name, vertical, next(iter(time_dims), None),
                )
            if ends[vertical]:
                labels, surface = _labels(levels, ends[vertical], values)
        elif along is not None:
            surface = viewer_levels.surface_of(values, _attr(ds.variables[along], "units"))
        if vertical and vertical not in ways:
            ways[vertical] = _positive(ds, along) if along else None
        found[name] = {
            "long_name": _attr(variable, "long_name") or _attr(variable, "standard_name"),
            "units": _attr(variable, "units"),
            "dims": dims,
            "shape": [int(variable.sizes[dim]) for dim in dims],
            "time_dims": time_dims,
            "vertical": vertical,
            "levels": levels,
            "level_values": values if vertical else None,
            # (a depth that says no units is in those of its standard name)
            "level_units": "" if along is None else _attr(ds.variables[along], "units") or ("m" if along != vertical else ""),
            # which way the levels' own depths run, None if they have none (their values are then only numbers)
            "level_positive": ways[vertical] if vertical else None,
            # named only when the levels have no depths and which end is the surface could be told
            "level_labels": labels,
            "surface_level": surface,
            "horizontal": horizontal,
            # what it says itself of how deep the levels are, for others on them (viewer_levels.Source)
            "gives": next((source for source in deep.get(vertical, ()) if source.name == name), None),
            "lon": lon,
            "lat": lat,
            "cells": cells,
            # the mesh it is on, by the UGRID conventions (one of viewer_places.meshes_in)
            "faces": faces,
            # whether the longitudes and latitudes are not in the file as they are given (viewer_places), or nothing in it
            # says that they are the variable's
            "nominal": lon is not None and any(viewer_places.nominal(ds.variables[key]) for key in (lon, lat)),
            "placed": lon is not None and (viewer_places.ADDED in ds.variables[lon].attrs or lon not in coords),
        }
        # what says how deep its levels are at each place, if they have no depths (None: nothing in the file does)
        found[name]["deep"] = next((source for source in deep.get(vertical, ()) if viewer_levels.fits(source, found[name])), None)
    return found


def _depths_along(ds, dim):
    try:
        return viewer_levels.depths_along(ds, dim)
    except Exception:  # noqa: BLE001 - the depths of a level must never stop a stream being described
        return dim if _has_depths(ds, dim) else None


def _sources(ds, dim, time_dims):
    try:
        return viewer_levels.sources(ds, dim, time_dims)
    except Exception:  # noqa: BLE001 - as above
        return []


def _in_tiles(ds, lon, lat, dims):
    """Whether the longitudes and latitudes named lon and lat are of a grid in tiles: along three of dims (a variable's
    but for its times and depths), and not the same in each, as those of a grid that is written again for each of
    something else are."""
    lon, lat = ds.variables[lon], ds.variables[lat]
    if lon.ndim != 3 or lon.dims != lat.dims or not set(lon.dims) <= set(dims) or min(lon.shape) < 2:
        return False
    tiles = lon.dims[0]
    return any(
        not np.array_equal(each.isel({tiles: 0}).values, each.isel({tiles: 1}).values, equal_nan=True) for each in (lon, lat)
    )


def describe_fvcom(ds, times):
    """describe_variables for FVCOM output: a variable on the mesh's nodes or
    elements has that as its one horizontal dimension ("mesh": "node" or
    "nele"), and its sigma layers (siglay, siglev) as its vertical, named
    by number from the surface, as a layer is at no one depth. The mesh's
    own variables, and those of whole numbers, are left out."""
    found = {}
    for name, variable in ds.data_vars.items():
        dims = list(variable.dims)
        mesh = fvcom.mesh_location(dims)
        if name in fvcom.MESH_VARIABLES or variable.dtype.kind not in "fc" or mesh is None:
            continue
        vertical = next((dim for dim in dims if dim in ("siglay", "siglev")), None)
        levels = int(variable.sizes[vertical]) if vertical else 1
        found[name] = {
            "long_name": _attr(variable, "long_name") or _attr(variable, "standard_name"),
            "units": _attr(variable, "units"),
            "dims": dims,
            "shape": [int(variable.sizes[dim]) for dim in dims],
            "time_dims": _time_dims(dims, times),
            "vertical": vertical,
            "levels": levels,
            "level_values": list(range(1, levels + 1)) if vertical else None,
            "level_labels": [
                f"Layer {number}" + (" (surface)" if number == 1 else " (bottom)" if number == levels else "")
                for number in range(1, levels + 1)
            ] if vertical else None,
            "surface_level": 0,
            "level_units": "",
            "level_positive": None,
            "horizontal": [mesh],
            "mesh": mesh,
            "lon": None,
            "lat": None,
        }
    return found


# at most this many values are read to tell the surface from the bottom
_ENDS_VALUES = 200_000
# values this large are a model's own land value (GETM's -1e20 beside a _FillValue of -2e20), not heights
_ABSURD = 1e10


def _has_depths(ds, dim):
    return dim in ds.variables and ds[dim].ndim == 1


def _positive(ds, dim):
    """Which way the depths of a vertical dimension run: "down" (depths) or
    "up" (heights, and depths written below 0), or None if it has none."""
    if not _has_depths(ds, dim):
        return None
    positive = _attr(ds[dim], "positive").lower()
    if positive in ("up", "down"):
        return positive
    standard = _attr(ds[dim], "standard_name").lower()
    values = np.asarray(_level_values(ds, dim), dtype="float64")
    values = values[np.isfinite(values)]
    heights = "height" in standard or "altitude" in standard
    return "up" if heights or (values.size and values.min() < 0 and values.max() <= 0) else "down"


def _small_slice(variable, keep, time_dim):
    """{dim: index or slice} reading variable at its first time (and index 0
    of any other dim but those in keep), with the last two of the others
    strided so that about _ENDS_VALUES values are read for each of the kept."""
    step = _ENDS_VALUES
    select = {}
    for dim in variable.dims:
        if dim not in keep:
            select[dim] = 0
    rest = [dim for dim in variable.dims if dim not in keep and dim != time_dim][-2:]
    cells = int(np.prod([variable.sizes[dim] for dim in rest])) if rest else 1
    stride = max(1, int(np.ceil(np.sqrt(cells / step))))
    for dim in rest:
        select[dim] = slice(None, None, stride)
    return select


def _vertical_coordinate(ds, name, vertical):
    """The name of a coordinate of variable name that spans vertical and says
    it is vertical, and whether it is positive "up" or "down", or Nones."""
    variable = ds[name]
    candidates = [word for word in _attr(variable, "coordinates").split() if word in ds.variables]
    candidates += [key for key in variable.coords if key not in candidates]
    for key in candidates:
        if key == vertical or vertical not in ds[key].dims:
            continue
        attrs = ds[key].attrs
        positive = str(attrs.get("positive", "")).lower()
        standard = str(attrs.get("standard_name", "")).lower()
        if positive not in ("up", "down"):
            if "depth" in standard:
                positive = "down"
            elif "height" in standard or "altitude" in standard:
                positive = "up"
            elif str(attrs.get("axis", "")).upper() == "Z":
                positive = ""
            else:
                continue
        return key, positive
    return None, None


def _ends(ds, name, vertical, time_dim):
    """Which end of vertical, a dimension of variable name with no depths of
    its own, is the surface: "surface_first", "surface_last" or None if that
    cannot be told. From a vertical coordinate of the variable (GETM's zct,
    positive up, rising from the bottom) if it has one, else from the
    variable's own missing cells (a z-level model has less sea at depth).
    Only a slice of the first time step is read."""
    try:
        if vertical in (ordered := viewer_places.layers(ds)):
            return "surface_last" if ordered[vertical] else "surface_first"
        key, positive = _vertical_coordinate(ds, name, vertical)
        if key is not None:
            coordinate = ds[key]
            column = coordinate.isel(_small_slice(coordinate, {vertical}, time_dim)).transpose(vertical, ...)
            values = np.asarray(column.values, dtype="float64")
            values = np.where(np.isfinite(values) & (np.abs(values) < _ABSURD), values, np.nan)
            steps = np.diff(values.reshape(values.shape[0], -1), axis=0)
            steps = steps[np.isfinite(steps)]
            if steps.size:
                rising = float(np.median(steps))
                if rising and not positive:
                    # no direction given: values below 0 are heights, above it depths
                    middle = float(np.nanmedian(values))
                    positive = "up" if middle < 0 else "down" if middle > 0 else ""
                if rising and positive:
                    return "surface_last" if (rising > 0) == (positive == "up") else "surface_first"
            return None
        variable = ds[name]
        levels = int(variable.sizes[vertical])
        if levels < 2:
            return None
        counts = []
        for level in (0, levels - 1):
            select = _small_slice(variable, {vertical}, time_dim)
            select[vertical] = level
            values = np.asarray(variable.isel(select).values, dtype="float64")
            counts.append(int((np.isfinite(values) & (np.abs(values) < _ABSURD)).sum()))
        first, last = counts
        if first > last * 1.01:
            return "surface_first"
        if last > first * 1.01:
            return "surface_last"
    except Exception:  # noqa: BLE001 - a label must never stop a stream being described
        pass
    return None


def _labels(levels, ends, values=None):
    """The level list's names, the numbers the file gives them (values) or else
    0..levels-1, with the surface and bottom named, and the index of the surface."""
    whole = values is not None and all(float(value).is_integer() for value in values)
    numbers = [int(value) for value in values] if whole else range(levels)
    surface = 0 if ends == "surface_first" else levels - 1
    bottom = levels - 1 - surface
    labels = [
        str(number) + (" (surface)" if index == surface else " (bottom)" if index == bottom else "")
        for index, number in enumerate(numbers)
    ]
    return labels, surface


def _level_values(ds, dim):
    if dim in ds.variables and ds[dim].ndim == 1:
        try:
            return [float(value) for value in np.asarray(ds[dim].values, dtype="float64")]
        except (TypeError, ValueError):
            pass
    return list(range(int(ds.sizes[dim])))


def open_dataset(path, grid=None):
    """An xarray Dataset of path, with times left as numbers (they are read
    by oceanval.viewer_times, for any calendar). FVCOM's siglay and siglev,
    2-D variables named after one of their dimensions, which xarray refuses,
    are left out (as OceanVal opens FVCOM output). It has the places of the cells
    that the file gives in a way of its own (viewer_places), and those in grid, from another file. The caller holds LOCK.

    The file is opened afresh each time. From 2026.12 xarray gives a path that
    is still open the file it has, though another was put in its place since,
    unless it is given a lock that is not its default: this one is made of the
    same locks, so it protects as much."""
    options = {"decode_times": False, "cache": False, "lock": combine_locks([NETCDFC_LOCK, HDF5_LOCK])}
    try:
        ds = xr.open_dataset(path, **options)
    except ValueError:
        ds = xr.open_dataset(path, **options, drop_variables=["siglay", "siglev"])
    ds = viewer_places.with_places(ds)
    return viewer_places.with_grid(ds, grid) if grid else ds


def file_variables(path):
    """The variables of one file, {name: {"long_name", "units", "levels"}},
    as the viewer lists them (describe_variables: no bounds, crs or other
    scalars, coordinates, a mesh's longitudes, latitudes and connectivity,
    or text), or, for a file xarray cannot open, as CDO lists them
    (nctoolkit's contents). None if neither can read it. The one reading of a
    file's variables that Analyze, Compare simulations, the monitor and the
    recipes window (validate) all use. The caller holds LOCK."""
    import gc

    try:
        read = file_times.file_times(path)
        times = [axis.get("dims") or [] for axis in (read, *read.get("others", ()))]
        with open_dataset(path) as ds:
            return {
                str(name): {"long_name": about["long_name"], "units": about["units"], "levels": int(about["levels"])}
                for name, about in describe_variables(ds, times).items()
            }
    except Exception:  # noqa: BLE001 - CDO is asked instead
        pass
    try:
        import warnings

        import pandas as pd

        from oceanval.quiet_nc import nc

        with warnings.catch_warnings(record=True):
            contents = nc.open_data(path, checks=False).contents
        return {
            str(row.variable): {
                "long_name": "" if pd.isna(row.long_name) else str(row.long_name),
                "units": "" if pd.isna(row.unit) else str(row.unit),
                "levels": int(row.nlevels),
            }
            for row in contents.itertuples()
        }
    except Exception:  # noqa: BLE001 - a file neither can read
        return None
    finally:
        # nctoolkit's contents leaves the file open until it is collected, which
        # stops its folder being removed on NFS
        gc.collect()


# ---- the scan ----

def _read_times(paths, report, stopped, cores=None, read=None, reading=None):
    """{path: times} of every one of paths: those in read (by default those
    kept in the cache from before) and the rest, read in a process of their
    own (a viewer_times.Reading, reading, which can be cancelled from another
    thread) when there are many, else here, under LOCK, one file at a time, as
    other threads are reading files. report(done) is told how many of paths
    are in, and stopped() is asked whether to give up (raising Stopped). What
    is read is kept in the cache even if this is stopped, as it is not read
    again."""
    read = dict(file_times.load_cache(paths) if read is None else read)
    todo = [path for path in paths if path not in read]
    report(sum(path in read for path in paths))
    fresh = {}

    def found(path, times):
        fresh[path] = times
        report(len(paths) - len(todo) + len(fresh))

    def found_there(path, times):
        found(path, times)
        if stopped():
            reading.cancel()

    try:
        if len(todo) >= PARALLEL_FROM:
            reading = reading or file_times.Reading(cores)
            reading.run(todo, found_there)
            if stopped():
                raise Stopped()
        for path in todo:
            if path in fresh:
                continue
            if stopped():
                raise Stopped()
            with LOCK:
                times = file_times.file_times(path)
            found(path, times)
    finally:
        file_times.save_cache(fresh)
    read.update(fresh)
    return read


def resolution(times):
    """How often the output is, from its times (ISO strings): "hourly",
    "3-hourly", "daily", "5-daily", "monthly", "annual", or "" if there is
    one time or none. Only times in the same day, month or year are compared,
    so any calendar works."""
    stamps = sorted(set(times), key=file_times.order)
    if len(stamps) < 2:
        return ""
    steps = np.diff(file_times.parts(stamps), axis=0)
    months = 12 * steps[:, 0] + steps[:, 1]
    same_month = months == 0
    same_day = same_month & (steps[:, 2] == 0)

    def usual(gaps):
        return int(np.sort(gaps)[len(gaps) // 2])

    def every(gap, one, several):
        return one if gap <= 1 else f"{gap}-{several}"

    if same_day.sum() > len(stamps) / 3:
        # more than one and a half a day
        seconds = usual(steps[same_day, 3:] @ (3600, 60, 1))
        return "sub-hourly" if seconds < 3570 else every(round(seconds / 3600), "hourly", "hourly")
    if same_month.any():
        return every(usual(steps[same_month, 2]), "daily", "daily")
    gap = usual(months)
    return every(gap, "monthly", "monthly") if gap < 12 else every(round(gap / 12), "annual", "yearly")


def is_url(text):
    """Whether text is the address of one netCDF file on a THREDDS/OPeNDAP
    server (http or https, ending in .nc), which is viewed as one file."""
    text = str(text or "").strip()
    return text.lower().startswith(("http://", "https://")) and text.lower().split("?")[0].endswith(".nc")


def relative(path, root):
    """path as named relative to root: a web address by its file name."""
    return path.rsplit("/", 1)[-1] if is_url(path) else os.path.relpath(path, root)


def viewer_paths(simdir, ndown, exclude=None, require=None):
    """The output files to look at: simdir itself if it is a file, used as it
    is (whatever its name, not filtered, with no directories down), else those
    ndown directories below it that pass the file filters. Files still being
    written are left out only when there are more than unfinished.FEW files."""
    if is_url(simdir):
        return [simdir.strip()]
    if os.path.isfile(simdir):
        return [simdir]
    return simulation_paths(simdir, ndown, exclude, require, few=unfinished.FEW)


def scan(simdir, ndown, exclude="", require="", progress=lambda **_: None, stopped=lambda: False,
         wait=True, paths=None):
    """The Catalogue of the output files ndown directories below simdir (or
    simdir, if it is a file) that pass the file filters. progress(phase=, done=, total=) is told how far it
    has got, and stopped() is asked whether to give up (raising Stopped).
    With wait, the times of every file are read first. Without, only those of
    the first file of each file type are (and any the cache has), so that
    the Catalogue is there at once: each stream says how many of its files
    are "pending", and Catalogue.read_times reads the rest.

    paths, if given, are those files, found already (the window's live check
    keeps them, see app.App._simulation_files): only the walk of the
    directories is skipped, simdir still being the root the files are named
    relative to."""
    simdir = simdir.strip() if is_url(simdir) else os.path.abspath(os.path.expanduser(simdir.strip()))
    if paths is None:
        paths = viewer_paths(simdir, int(ndown or 0), exclude.split() or None, require.split() or None)
    if not paths:
        raise ValueError("No netCDF files were found.")
    groups = OrderedDict()
    for path in sorted(paths, key=natural_key):
        groups.setdefault(_file_pattern(path), []).append(path)

    if wait:
        progress(phase="times", done=0, total=len(paths))
        read = _read_times(
            paths, lambda done: progress(phase="times", done=done, total=len(paths)), stopped
        )
    else:
        read = file_times.load_cache(paths)

    # pattern -> its streams
    described = {}
    progress(phase="variables", done=0, total=len(groups))
    for number, (pattern, members) in enumerate(groups.items()):
        if stopped():
            raise Stopped()
        if members[0] not in read:
            # the first file's times give the time variable, which the variables are told by
            with LOCK:
                read[members[0]] = file_times.file_times(members[0])
        described[pattern] = _streams(pattern, members, read)
        progress(phase="variables", done=number + 1, total=len(groups))
    grids = _grids_beside(described, groups, simdir)
    for pattern, grid in grids.items():
        described[pattern] = _streams(pattern, groups[pattern], read, grid)
    streams = [stream for pattern in groups for stream in described[pattern]]
    # the files are named relative to the directory they are in
    root = os.path.dirname(simdir) if is_url(simdir) or os.path.isfile(simdir) else simdir
    found = Catalogue(root, int(ndown or 0), [dict(stream, id=number) for number, stream in enumerate(streams)], read)
    found.grids = {path: grid for pattern, grid in grids.items() for path in groups[pattern]}
    found.nemo = any(stream["nemo"] for stream in streams)
    viewer_roms.share(found.streams)
    if found.nemo and not stopped():
        found.beside = _thickness_beside(found, groups, simdir)
    return found


def _unplaced(about):
    """The dimensions, but for time and depth, of a variable whose cells the file does not say the places of (or only
    nominally: viewer_places.nominal), or None if it does, or there is nothing to place: it has a value for each time or
    depth only."""
    if about.get("mesh") or (about["lon"] is not None and not about["nominal"]) or about.get("faces"):
        return None
    dims = [dim for dim in about["dims"] if dim not in about["time_dims"] and dim != about["vertical"]]
    return dims or None


def _grids_beside(described, groups, simdir):
    """{pattern: {name: coordinates}} of the file types with variables whose cells have no places, where another file
    has them: another of the output's, or one beside it that is named as a grid's is."""
    lacking = {}
    for pattern, streams in described.items():
        for stream in streams:
            for about in stream["variables"].values():
                dims = _unplaced(about)
                if dims:
                    sizes = dict(zip(about["dims"], about["shape"]))
                    lacking.setdefault(pattern, set()).add(
                        (tuple(dims), tuple(sizes[dim] for dim in dims), about["nominal"])
                    )
    if not lacking:
        return {}
    firsts = [members[0] for members in groups.values()]
    folders = [] if is_url(simdir) else {os.path.dirname(groups[pattern][0]) for pattern in lacking}
    folders = sorted({*folders, *([] if is_url(simdir) or os.path.isfile(simdir) else [simdir])})
    named = []
    for folder in folders:
        try:
            named += [os.path.join(folder, name) for name in sorted(os.listdir(folder)) if viewer_places.GRID_FILE.search(name)]
        except OSError:
            continue
    # (those named as a grid's are first)
    paths = list(dict.fromkeys([*named, *sorted(firsts, key=lambda path: not viewer_places.GRID_FILE.search(path))]))[:viewer_places.GRID_FILES]
    grids = []
    for path in paths:
        try:
            with LOCK, open_dataset(path) as ds:
                grids += [(*grid, path) for grid in viewer_places.grids_in(ds)]
        except Exception:  # noqa: BLE001 - it has no grid that can be read
            continue
    found, read = {}, {}
    for pattern, wanted in lacking.items():
        for dims, sizes, nominal in sorted(wanted):
            for on, shape, lon, lat, path in viewer_places.matching(dims, sizes, grids, by_name=nominal):
                if nominal and len(shape) < 2:
                    # (its own nominal ones again)
                    continue
                key = (path, lon, lat)
                if key not in read:
                    with LOCK, open_dataset(path) as ds:
                        read[key] = viewer_places.read_grid(ds, on, lon, lat)
                if read[key] is not None:
                    own = on if set(on) <= set(dims) else dims[-len(shape):]
                    found.setdefault(pattern, {}).update(viewer_places.beside(own, read[key]))
                    break
    return found


def _thickness_beside(found, groups, simdir):
    """A Catalogue of the files beside NEMO output that have the thickness of its cells (a mesh_mask, a domain_cfg, an
    e3t.nc), or None if there are none, or the output has it already: that of each time, for all its variables with depths."""
    sizes = {_grid_sizes(about) for stream in found.streams for about in stream["variables"].values()} - {None}
    have = {
        thickness.sizes for stream in found.streams for thickness in stream["thickness"].values() if thickness.moves
    }
    if sizes <= have or is_url(simdir):
        return None
    folders = [os.path.dirname(members[0]) for members in groups.values()]
    if not os.path.isfile(simdir):
        folders.append(simdir)
    streams, read = [], {}
    for path in nemo.files_beside(folders, leave=[path for members in groups.values() for path in members]):
        try:
            with LOCK:
                read[path] = file_times.file_times(path)
            made = _streams(path, [path], read)
        except Exception:  # noqa: BLE001 - it has no thickness that can be read
            continue
        for stream in made:
            of = [thickness.sizes for thickness in stream["thickness"].values()]
            if stream["steps_thickness"]:
                of.append(stream["steps_thickness"].sizes)
            if sizes & set(of):
                streams.append(dict(stream, id=len(streams)))
    return Catalogue(found.simdir, 0, streams, read) if streams else None


def _grid_sizes(about):
    """The sizes of the grid of a variable, (depths, y, x), or None if it has not those three."""
    if not about["vertical"] or about["levels"] < 2 or len(about["horizontal"]) != 2 or about.get("mesh"):
        return None
    sizes = dict(zip(about["dims"], about["shape"]))
    return (about["levels"], *(sizes[dim] for dim in about["horizontal"]))


def _thickness_in(variables, thicknesses):
    """Those of the thicknesses found in a file ({point: nemo.Thickness, or None}) that are among variables. One whose file
    is of one time changes too, though it has no dimension of times."""
    found = {}
    for point, thickness in thicknesses.items():
        if thickness is not None and thickness.name in variables:
            moves = thickness.moves or (variables[thickness.name]["timed"] and not thickness.rest)
            found[point] = thickness._replace(moves=moves)
    return found


def _streams(pattern, members, read, grid=None):
    """The streams of the files of a pattern: one for each time axis their variables are on, those on none (a
    bathymetry) being with the first. grid: the places of their cells, from another file (see _grids_beside)."""
    first = members[0]
    axes = [read[first], *read[first].get("others", ())]
    variables, error, is_fvcom, is_nemo, thicknesses, steps, of_roms = {}, None, False, False, {}, None, None
    try:
        with LOCK:
            with open_dataset(first, grid) as ds:
                variables = describe_variables(ds, [axis.get("dims") or [] for axis in axes])
                timed = _timed_by_file(ds, variables, axes[0], len(members))
                is_fvcom = fvcom.looks_like_fvcom(ds)
                is_nemo = bool(nemo.signs(ds, first))
                # (looked for in any file, as one of NEMO's can have lost all that says so)
                thicknesses = {} if is_fvcom else {point: nemo.thickness(ds, point) for point in "tuv"}
                steps = nemo.partial_steps(ds)
                of_roms = viewer_roms.described(ds, first)
                for name, about in variables.items():
                    if about["vertical"] and not is_fvcom:
                        about["point"] = nemo.point_of(ds, name, about["vertical"], first)
        for name, about in variables.items():
            # whether it has another value at each step
            about["timed"] = bool(about["time_dims"]) or name in timed
    except Exception as problem:  # noqa: BLE001 - a stream that cannot be read is reported
        error = f"{os.path.basename(first)} could not be read: {problem}"
    streams = []
    for axis in axes:
        dims = axis.get("dims")
        mine = {
            name: about for name, about in variables.items()
            if about["time_dims"] == (dims or []) or (axis is axes[0] and not about["time_dims"])
        }
        if mine or axis is axes[0]:
            streams.append({
                "pattern": pattern,
                "files": members,
                "variables": mine,
                "time_name": axis["name"],
                "time_dims": dims,
                "error": error,
                "fvcom": is_fvcom,
                # whether it is NEMO's, and the thickness of its cells: {point: nemo.Thickness}, and its nemo.Steps
                "nemo": is_nemo,
                "thickness": _thickness_in(mine, thicknesses),
                "steps_thickness": steps,
                # how deep ROMS's levels are, as far as it says (viewer_roms.Found), or None: it is not ROMS's
                "roms": of_roms,
                **_timeline(members, read, dims),
            })
    return streams


def _timed_by_file(ds, variables, axis, files):
    """The variables that have the one time of the whole of each file, so that the files are the steps: where none has a
    dimension of times and the file has one time (axis), those that name it as a coordinate (all of them, if none does);
    where it has none, all of them if there are several files."""
    if any(about["time_dims"] for about in variables.values()) or len(axis["index"]) > 1 or axis.get("labels"):
        return set()
    if not axis["index"]:
        return set(variables) if files > 1 else set()
    named = {
        name for name in variables
        if axis["name"] in f"{ds[name].encoding.get('coordinates', '')} {_attr(ds[name], 'coordinates')}".split()
    }
    return named or set(variables)


def _steps_of(members, read, dims=None):
    """The steps of a stream's files that are in read ({path: times}), on the
    time axis along dims: every step of the stream in order, as what it is
    called (its time, as ISO text) and the file and index it is at ("steps"),
    what they are called ("times"), whether that is dates ("has_times"), the
    calendar, how many files could not be read (which have
    no steps), and how many are not in read yet ("pending", which are left out:
    they are not files with no times). Steps that are not dates are in the order
    of the files, and "undated" is {"title" (what they are), "values" (their
    numbers, None if those do not rise), "months" (of each, where they are the
    months of one year that is not said, else None)}: a file with no times at
    all is one, called by its name."""
    steps, values, titles, months, dated = [], [], [], [], True
    calendar = None
    unreadable = pending = 0
    for index, path in enumerate(members):
        if path not in read:
            pending += 1
            continue
        found = file_times.axis(read[path] or {}, dims)
        if found.get("error"):
            unreadable += 1
            continue
        calendar = calendar or found.get("calendar")
        if found.get("times"):
            steps += [(stamp, index, at) for stamp, at in zip(found["times"], found["index"])]
            continue
        names, file, title = found.get("labels") or [], os.path.basename(path), found.get("title")
        if not found.get("dims") or (len(members) > 1 and len(names) == 1 and found.get("numbered")):
            names, title = [file], "File"
        elif len(members) > 1:
            # (the same months, or numbers, are in every file)
            names = [f"{name}, {file}" for name in names]
        if names:
            dated = False
            steps += [(name, index, at) for at, name in enumerate(names)]
            values += found.get("values") or [np.nan]
            months += found.get("months") or [None] * len(names)
            titles.append(title)
    if dated:
        # (texts of dates in years of four digits are in the order of their times as they are, which is quicker)
        plain = all(name[4] == "-" and name[0] != "-" for name, _, _ in steps)
        steps.sort(key=None if plain else lambda step: (file_times.order(step[0]), step[1]))
    dated = dated and bool(steps)
    # (there is always one to look at)
    steps = steps or [(os.path.basename(members[0]), 0, 0)]
    rising = len(values) == len(steps) and bool((np.diff(values) > 0).all())
    # (they are numbered where their own numbers start again in each file)
    known = len(set(titles)) == 1 and (rising or len(members) == 1 or titles[0] == "File")
    return {
        "calendar": calendar,
        "steps": steps,
        "times": [name for name, _, _ in steps],
        "has_times": dated,
        "undated": None if dated else {
            "title": titles[0] if known else "Step", "values": [float(value) for value in values] if rising else None,
            "months": months if len(months) == len(steps) and None not in months and len(set(months)) == len(months) else None,
        },
        "unreadable": unreadable,
        "pending": pending,
    }


def _timeline(members, read, dims):
    """The steps of a stream (_steps_of), with how often they are ("resolution")."""
    made = _steps_of(members, read, dims)
    return {**made, "resolution": resolution(made["times"]) if made["has_times"] else ""}


class Catalogue:
    """The streams of a simulation's output (see scan), and the reading of
    the slices of its variables that the viewer plots."""

    def __init__(self, simdir, ndown, streams, read=None):
        self.simdir = simdir
        self.ndown = ndown
        self.streams = streams
        # {path: times} of the files read so far (see read_times)
        self._read = read if read is not None else {}
        self.times_complete = all(stream["pending"] == 0 for stream in streams)
        self._stop = threading.Event()
        # the process reading the times, while it runs (see stop_times)
        self._reading = None
        self._open = OrderedDict()
        # path -> the places of its cells, where another file has them (see _grids_beside)
        self.grids = {}
        # stream -> its FVCOM mesh (see mesh)
        self._meshes = {}
        # whether any of it is NEMO's (oceanval.nemo), and a Catalogue of the files beside it that have the thickness of its
        # cells, if there are any
        self.nemo = False
        self.beside = None

    # ---- the times of the files not read yet ----

    def read_times(self, progress=lambda done, total: None, stopped=lambda: False, cores=None):
        """Read the times of the files scan(wait=False) did not (in a process
        of their own, with a pool of cores workers, by default half the
        machine's, when there are many) and give each stream all its times: its steps, times, resolution and
        the rest are made again and put in place at the end, all of them at
        once (streams is a new list, so what reads one stream sees it whole,
        as it was or as it is). progress(done, total) is told how many of the
        files are in, and stopped() is asked whether to give up (raising
        Stopped, as stop_times and close do)."""
        if self.times_complete:
            return
        # (a file can be in more than one stream)
        paths = self.files()
        self._reading = file_times.Reading(cores or default_cores())
        if self._stop.is_set():
            self._reading.cancel()
        try:
            read = _read_times(
                paths, lambda done: progress(done, len(paths)), lambda: stopped() or self._stop.is_set(),
                read=self._read, reading=self._reading,
            )
        finally:
            self._reading = None
        streams = []
        for stream in self.streams:
            made = dict(stream)
            made.update(_timeline(stream["files"], read, stream["time_dims"]))
            streams.append(made)
        self._read = read
        self.streams = streams
        self.times_complete = True

    # ---- what the viewer is told ----

    def files(self):
        """Every file, once."""
        return list(dict.fromkeys(path for stream in self.streams for path in stream["files"]))

    def summary(self):
        """What the viewer page shows: each stream and each variable name
        that can be mapped, with the streams it can be mapped in (as
        analysis_app's picker merges them)."""
        streams = []
        variables = {}
        patterns = set()
        for stream in self.streams:
            times = stream["times"]
            streams.append({
                "id": stream["id"],
                "pattern": stream["pattern"],
                "files": len(stream["files"]),
                "first_file": relative(stream["files"][0], self.simdir),
                "steps": len(times),
                "first": times[0] if times else None,
                "last": times[-1] if times else None,
                "times": times,
                "has_times": stream["has_times"],
                "months": stream["undated"] and stream["undated"]["months"],
                "calendar": stream["calendar"],
                "resolution": stream["resolution"],
                # (of the files of two streams, told once)
                "unreadable": 0 if stream["pattern"] in patterns else stream["unreadable"],
                "pending": stream["pending"],
                # the file (its number in the stream) each step is in, to say how many files some of the steps are in
                "step_files": [index for _, index, _ in stream["steps"]],
                "error": stream["error"],
                "fvcom": stream.get("fvcom", False),
                "nemo": self.nemo,
                "roms": stream.get("roms") is not None,
            })
            patterns.add(stream["pattern"])
            for name, about in stream["variables"].items():
                if not mappable(about):
                    continue
                entry = variables.setdefault(name, {"long_name": "", "units": "", "streams": []})
                entry["long_name"] = entry["long_name"] or about["long_name"]
                entry["units"] = entry["units"] or about["units"]
                entry["streams"].append({
                    "stream": stream["id"],
                    "dims": about["dims"],
                    "shape": about["shape"],
                    "time": about["timed"],
                    "vertical": about["vertical"],
                    "levels": about["levels"],
                    "level_values": about["level_values"],
                    "level_units": about["level_units"],
                    "horizontal": about["horizontal"],
                    "mesh": about.get("mesh"),
                    "level_labels": about.get("level_labels"),
                    "surface_level": about.get("surface_level", 0),
                    # where the thickness of NEMO's cells is, "" if it was not found, None if it is not asked
                    "thickness": viewer_nemo.words(self, stream["id"], name),
                    # and where the depths of ROMS's levels are from, or of any others that have none of their own, else None
                    "depths_from": viewer_roms.words(self, stream["id"], about) or viewer_levels.words(self, stream["id"], about),
                })
        return {
            "simdir": self.simdir,
            "ndown": self.ndown,
            "files": len(self.files()),
            "times_complete": self.times_complete,
            "streams": streams,
            "variables": dict(sorted(variables.items(), key=lambda item: item[0].lower())),
            # whether none can be mapped as nothing says where the cells of a mesh are
            "unplaced": not variables and any(
                len(_unplaced(about) or ()) == 1 for stream in self.streams for about in stream["variables"].values()
            ),
        }

    def mesh(self, stream):
        """The FVCOM mesh of the stream (read from its first file the first
        time it is asked for, and kept, with the raster it is drawn on)."""
        stream = int(stream)
        if stream not in self._meshes:
            with LOCK:
                self._meshes[stream] = fvcom.Mesh.read(self.streams[stream]["files"][0])
        return self._meshes[stream]

    def mesh_under(self, stream, about):
        """The mesh a variable of the stream (its about) is drawn on: FVCOM's (mesh), or one the UGRID conventions describe
        (a viewer_places.FaceMesh), read the first time and kept. None if it is on none."""
        if about.get("mesh"):
            return self.mesh(stream)
        if not about.get("faces"):
            return None
        key = (int(stream), about["faces"]["mesh"])
        if key not in self._meshes:
            with LOCK:
                self._meshes[key] = viewer_places.read_mesh(self._dataset(self.streams[key[0]]["files"][0]), key[1])
        return self._meshes[key]

    def about(self, stream, name):
        try:
            return self.streams[int(stream)]["variables"][name]
        except (IndexError, KeyError, ValueError):
            raise KeyError(f"{name} is not in that file type") from None

    def steps_known(self, stream, more):
        """What is known of a stream's steps (see _steps_of): those of the
        files read so far, and those in more ({path: times}), which something
        else read of files whose times are still to come."""
        stream = self.streams[int(stream)]
        return _steps_of(stream["files"], {**self._read, **more}, stream["time_dims"])

    # ---- reading ----

    def _dataset(self, path):
        """An open Dataset of path, a few kept open. The caller holds LOCK."""
        if path in self._open:
            self._open.move_to_end(path)
            return self._open[path]
        ds = open_dataset(path, self.grids.get(path))
        self._open[path] = ds
        while len(self._open) > 8:
            _, old = self._open.popitem(last=False)
            old.close()
        return ds

    def stop_times(self):
        """Stop the times being read (read_times raises Stopped), at once,
        though the process reading them is waiting on a file."""
        self._stop.set()
        reading = self._reading
        if reading is not None:
            reading.cancel()

    def close(self):
        # stops the times being read, too
        self.stop_times()
        with LOCK:
            for ds in self._open.values():
                ds.close()
            self._open.clear()
        if self.beside is not None:
            self.beside.close()

    def _step(self, stream, step):
        stream = self.streams[int(stream)]
        steps = stream["steps"]
        step = min(max(int(step), 0), len(steps) - 1)
        _, index, at = steps[step]
        return stream, stream["files"][index], at, stream["times"][step]

    def combined(self, stream, names):
        """How to draw the sum of the variables names (one name is just that
        variable): a copy of the first one's about, with the names joined
        by " + " as its long_name (and name), and "units_differ" the units,
        if they are not all the same. Raises ValueError, in words for the
        user, if they cannot be added: they have to be in the file type, and
        have the same dimensions and sizes."""
        names = [names] if isinstance(names, str) else list(names)
        if not names:
            raise ValueError("Choose a variable.")
        if len(set(names)) != len(names):
            raise ValueError("A variable can only be added once.")
        try:
            abouts = [self.about(stream, name) for name in names]
        except KeyError as error:
            raise ValueError(str(error.args[0])) from None
        first = abouts[0]
        for name, about in zip(names[1:], abouts[1:]):
            if about["dims"] != first["dims"] or about["shape"] != first["shape"]:
                raise ValueError(
                    f"{names[0]} and {name} have different dimensions, so they cannot be added."
                )
        found = dict(first)
        units = [about["units"] for about in abouts]
        if len(names) > 1:
            found["name"] = " + ".join(names)
            found["long_name"] = " + ".join(about["long_name"] or name for name, about in zip(names, abouts))
            found["units"] = units[0] if len(set(units)) == 1 else ""
            found["units_differ"] = sorted(set(units)) if len(set(units)) > 1 else None
        else:
            found["name"] = names[0]
            found["units_differ"] = None
        return found

    def field(self, stream, names, step=0, level=0, missing=()):
        """The 2-D slice at time step and level of the variable names, or of
        the sum of them (see combined), as a loaded DataArray with its
        longitude/latitude as coords, and the time it is at. The sum is made
        here in xarray: missing is a list of (low, high) ranges (see
        missing_mask) that are set to NaN in each variable before it is
        added, and a cell that is missing in any of them is missing in the
        sum. How many cells were set missing is in attrs["n_missing"]."""
        names = [names] if isinstance(names, str) else list(names)
        about = self.combined(stream, names)
        _, path, at, when = self._step(stream, step)
        select = {}
        if about["vertical"]:
            select[about["vertical"]] = min(max(int(level), 0), about["levels"] - 1)
        total = None
        n_missing = 0
        for name in names:
            with LOCK:
                ds = self._dataset(path)
                # the files of a file type are told by their names, so one can lack what the first has
                if name not in ds.variables or 0 in ds[name].shape:
                    raise ValueError(f"{os.path.basename(path)} has no values of {name}.")
                data = ds[name].isel({**select, **_step_at(ds, about["time_dims"], at)})
                # anything else that is not horizontal is taken at its first index
                extra = {dim: 0 for dim in data.dims if dim not in about["horizontal"]}
                data = data.isel(extra).load()
                for key in (about["lon"], about["lat"]):
                    if key is not None and key not in data.coords and key in ds.variables:
                        data = data.assign_coords({key: ds[key].load()})
            if data.dtype.kind == "f":
                # what is far too large to be anything but a fill value is one, whether the file says so or not
                data = data.where(np.abs(data) < viewer_places.ABSURD)
            mask = missing_mask(data, missing)
            data = data.where(~mask)
            n_missing += int(mask.sum())
            total = data if total is None else total + data
        total = self.put_right(stream, total)
        total.attrs = {"n_missing": n_missing}
        return total, (when if about["timed"] else None)

    def notes(self, step, level):
        """What the page says of a map at a time step and level (nothing, of a simulation's: see viewer_store)."""
        return []

    def steps_at(self, stream, level):
        """The numbers of the steps that there is a level at: all of them, in a simulation."""
        return range(len(self.streams[int(stream)]["steps"]))

    def put_right(self, stream, values, cell=None):
        """What is shown for values as they are in the files: those of a slice (a DataArray, see field) or, if a cell is
        given ({dimension: index}), an array of that cell's. They are shown as they are, but by a catalogue that says
        otherwise (store_viewer's)."""
        return values

    def reached(self, stream, names, cell):
        """Where a cell ({dimension: index}) is read, if it is not at the same place of every file (viewer_store.Reached), or
        None: it is, in a simulation's."""
        return None

    def position(self, stream, names, cell):
        """The longitude and latitude the file has for one cell of the grid ({dimension: index}) of the variables
        names, or (None, None) if it has none."""
        about = self.combined(stream, names)
        found = []
        with LOCK:
            variables = self._dataset(self.streams[int(stream)]["files"][0]).variables
            for key in (about["lon"], about["lat"]):
                if key is None or key not in variables:
                    return None, None
                variable = variables[key]
                found.append(float(variable.isel({dim: cell.get(dim, 0) for dim in variable.dims}).values))
        return tuple(found)

    def nearest(self, stream, names, lon, lat, within):
        """The cell of the grid ({dimension: index}) of the variables names that the file has nearest a longitude and
        latitude, or None if it is more than so many degrees from it, or the file has no longitudes and latitudes."""
        about = self.combined(stream, names)
        if lon is None or lat is None:
            return None
        with LOCK:
            variables = self._dataset(self.streams[int(stream)]["files"][0]).variables
            if about["lon"] not in variables or about["lat"] not in variables:
                return None
            places = [variables[about[key]] for key in ("lon", "lat")]
            # an array of every cell's, whether the grid's are along one dimension each or along both
            sizes = {dim: variables[names[0]].sizes[dim] for dim in about["horizontal"]}
            lons, lats = (np.asarray(place.set_dims(sizes).transpose(*sizes).values, dtype="float64") for place in places)
        # (a longitude can be a turn away)
        apart = np.maximum(np.abs((lons - lon + 180) % 360 - 180), np.abs(lats - lat))
        if not np.isfinite(apart).any() or np.nanmin(apart) > within:
            return None
        return {dim: int(at) for dim, at in zip(sizes, np.unravel_index(int(np.nanargmin(apart)), apart.shape))}

    def limits(self, stream, names, level=0, missing=(), samples=12, first=0, last=None):
        """The range of the variable names (or their sum) over the run (or
        the steps first to last of it: the years chosen) at level, from up to
        samples time steps spread evenly through it (one
        slice is read for each, so a long run costs a few reads, not one for
        every step): (low, high, symmetric), symmetric being whether the
        values span 0 (as plotting.colour_limits says). None if every
        sampled slice is missing."""
        from oceanval.viewer_plots import colour_limits

        ends = self.ends(stream, names, level, missing, samples, first, last)
        if not ends:
            return None
        (low, high), symmetric = colour_limits(ends)
        return low, high, symmetric

    def ends(self, stream, names, level=0, missing=(), samples=12, first=0, last=None, box=None, centre=None, convert=None):
        """The least, greatest and least positive value (viewer_plots.ends) that limits is of. box: only of what the map has
        there (viewer_plots.values_in; centre: the longitude it is about). convert: makes each slice's values those wanted."""
        from oceanval import viewer_plots

        count = len(self.streams[int(stream)]["steps"])
        last = count - 1 if last is None else min(max(int(last), 0), count - 1)
        first = min(max(int(first), 0), last)
        steps = [step for step in self.steps_at(stream, level) if first <= step <= last]
        if len(steps) > samples:
            steps = [steps[at] for at in sorted({round(i * (len(steps) - 1) / (samples - 1)) for i in range(samples)})]
        found = []
        for step in steps:
            data, _ = self.field(stream, names, step, level, missing)
            if box is None:
                values = data.values
            else:
                about = self.combined(stream, names)
                values = viewer_plots.values_in(data, about, about["name"], box, self.mesh_under(stream, about), centre)
            found += viewer_plots.ends(values if convert is None else convert(values))
        return viewer_plots.ends(found)


def _step_at(ds, dims, step):
    """{dimension: index} of a step along dimensions of times: its number, where there is one of them, and where there are
    several, that of all their steps, those of the last of them being next to each other."""
    if not dims:
        return {}
    return {dim: int(at) for dim, at in zip(dims, np.unravel_index(step, [ds.sizes[dim] for dim in dims]))}


def _bound(value, dtype):
    """value as the data's own type, so that 1e20 matches a float32 1e20
    (which is not the float64 1e20), and a value too big for the type is
    infinite instead of an error."""
    if np.issubdtype(dtype, np.floating):
        limit = float(np.finfo(dtype).max)
        if abs(value) > limit:
            return np.inf if value > 0 else -np.inf
        return dtype.type(value)
    return value


def missing_mask(data, ranges):
    """A boolean DataArray, True where data (an xarray DataArray) has a value
    the user says is missing: ranges is a list of (low, high), a single
    number being (x, x), and both ends are included. NaN never matches."""
    mask = xr.zeros_like(data, dtype=bool)
    for low, high in ranges:
        if low > high:
            low, high = high, low
        low, high = _bound(low, data.dtype), _bound(high, data.dtype)
        mask = mask | ((data >= low) & (data <= high))
    return mask


def mappable(about):
    """Whether a variable can be drawn as a map: it has two horizontal
    dimensions, is on an FVCOM mesh, or on an unstructured grid of cells
    with places (see oceanval.viewer_grid), and none of
    its dimensions but time (which other files can have) is empty."""
    if any(size == 0 for dim, size in zip(about["dims"], about["shape"]) if dim not in about["time_dims"]):
        return False
    return len(about["horizontal"]) >= 2 or bool(about.get("mesh")) or bool(about.get("cells"))
