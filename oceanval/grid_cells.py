"""Matching casts with the model's water column nearest each, by the index of its cell.

Stratification matches each cast with the model's nearest water column. nctoolkit's
match_points does that with CDO's remapnn, one day at a time. Where the levels have land
masks of their own, as an ocean model's do, CDO works the weights out again for each
level and keeps every set: for NEMO's eORCA025 (75 levels of 1442 by 1207 cells) that is
7 GB and over 30 s for each day matched, and the time steps chosen are first written out
whole (32 GB for a month of temperature and salinity).

remapnn gives each point the value of the nearest cell, whatever that cell's mask, and
nothing where that cell is missing. So here the nearest cell of each place is found once
(nearest: CDO's remapnn of a field of the cells' numbers, one level with one mask, so that
a place exactly between cells, as EN4's often are, gets the cell CDO gives it) and those
columns are cut out by CDO's reducegrid in the one pass that selects the variables and time
steps: about
2.5 GB and 6 s a day of eORCA025's temperature and salinity. The values are then
interpolated to the observed depths (interpolate) as match_points did: linearly between
the levels, and missing outside them (its max_extrap=0).

first_columns cuts the first time step of a model's columns, and of OceanVal's depths and
thickness of its cells, at the places' cells in the same way, for the model's top and bottom
cells and water depth there (matchall._column_cells): worked out over the whole grid, CDO's
expr held 9 GB for eORCA025's temperature and salinity.

Only the model's coordinates are read with xarray, and the small files CDO writes here.
"""

import os
import shutil
import subprocess
import tempfile

import numpy as np
import pandas as pd
import xarray as xr

from oceanval import extent
from oceanval.netcdf_lock import LOCK
from oceanval.quiet_nc import nc

# the columns of the places matched
PLACE = ["lon", "lat"]
TIME = ["year", "month", "day"]
# the most values on a line of what CDO's input operator reads (it stops reading a
# line of millions of them)
PER_LINE = 1000


class Unsupported(Exception):
    """The model's cells cannot be found here: match_points is used instead."""


def _degrees(ds, units):
    """The one variable or coordinate of ds in units (degrees_east or degrees_north)."""
    found = [ds[x].values for x in list(ds.coords) + list(ds.data_vars) if ds[x].attrs.get("units") == units]
    if len(found) != 1:
        raise Unsupported(f"no single coordinate in {units}")
    return np.asarray(found[0], dtype=float).ravel()


def _run(command):
    """Run a CDO command, quietly; Unsupported if it fails."""
    done = subprocess.run(command, shell=True, capture_output=True, text=True)
    if done.returncode != 0:
        raise Unsupported(f"CDO failed: {done.stderr.strip()[-300:]}")


def _lines(values, f, fmt=str):
    """Write values to the open file f, PER_LINE of them a line."""
    for i in range(0, len(values), PER_LINE):
        f.write(" ".join(fmt(x) for x in values[i:i + PER_LINE]) + "\n")


class Grid:
    """The cells of variable's grid in path, as CDO numbers them: their lon
    and lat, and a file of the grid (its first level and time step) to make
    masks on. close() removes the files made."""

    def __init__(self, path, variable):
        self.folder = tempfile.mkdtemp(prefix="oceanval_cells_")
        try:
            self.template = os.path.join(self.folder, "grid.nc")
            # where the cells are, if CDO would not find them (oceanval.extent.place)
            try:
                places = extent.grid_file(path, variable)
            except extent.NoPlaces as why:
                raise Unsupported(str(why))
            placed = "" if places is None else f"-setgrid,{places} "
            _run(f"cdo -s -L {placed}-select,name={variable},levidx=1,timestep=1 {path} {self.template}")
            cells = os.path.join(self.folder, "cells.nc")
            # as unstructured, the cells' coordinates are listed in CDO's order of the cells, whatever the grid
            _run(f"cdo -s -L -setgridtype,unstructured {self.template} {cells}")
            with LOCK, xr.open_dataset(cells, decode_times=False) as ds:
                self.lon = _degrees(ds, "degrees_east")
                self.lat = _degrees(ds, "degrees_north")
            if len(self.lon) != len(self.lat) or len(self.lon) == 0:
                raise Unsupported("the cells' coordinates do not match")
            self._numbers = None
        except Exception:
            self.close()
            raise

    def _field(self, values, name):
        """A file of the grid holding values (one a cell, in CDO's order), in float64."""
        text = os.path.join(self.folder, f"{name}.txt")
        with open(text, "w") as f:
            _lines(values, f)
        path = os.path.join(self.folder, f"{name}.nc")
        _run(f"cdo -s -f nc -b F64 input,{self.template} {path} < {text}")
        return path

    def nearest(self, lon, lat):
        """The index (from 0) of the cell nearest each lon and lat, whatever
        its mask, as CDO's remapnn chooses it (asked of remapnn itself, of a
        field of the cells' numbers): none is too far away, even outside a
        regional grid, and a place exactly between cells gets the one CDO
        gives it."""
        lon, lat = np.asarray(lon, dtype=float), np.asarray(lat, dtype=float)
        if self._numbers is None:
            self._numbers = self._field(np.arange(len(self.lon)), "numbers")
        places = os.path.join(self.folder, "places.txt")
        with open(places, "w") as f:
            f.write(f"gridtype = unstructured\ngridsize = {len(lon)}\n")
            for name, values in (("xvals", lon), ("yvals", lat)):
                f.write(f"{name} =\n")
                _lines(values.tolist(), f, fmt=repr)
        found = os.path.join(self.folder, "nearest.nc")
        _run(f"cdo -s -b F64 -remapnn,{places} {self._numbers} {found}")
        with LOCK, xr.open_dataset(found, decode_times=False) as ds:
            numbers = ds[list(ds.data_vars)[0]].values.ravel()
        os.remove(found)
        if len(numbers) != len(lon) or not np.isfinite(numbers).all():
            raise Unsupported("remapnn did not give every place a cell")
        return np.rint(numbers).astype(np.int64)

    def mask(self, cells):
        """A file of the grid that is 1 at cells (indices from 0) and 0 elsewhere,
        for reducegrid, which keeps the cells in the order of their indices.
        The cells it keeps are checked to be those asked for."""
        values = np.zeros(len(self.lon), dtype=np.int8)
        values[cells] = 1
        path = self._field(values, f"mask_{len(os.listdir(self.folder))}")
        kept = os.path.join(self.folder, "kept.nc")
        _run(f"cdo -s -L -reducegrid,{path},nobounds {self.template} {kept}")
        with LOCK, xr.open_dataset(kept, decode_times=False) as ds:
            lon, lat = _degrees(ds, "degrees_east"), _degrees(ds, "degrees_north")
        os.remove(kept)
        chosen = np.sort(np.unique(cells))
        if not (
            len(lon) == len(chosen)
            and np.allclose(lon, self.lon[chosen], atol=1e-6)
            and np.allclose(lat, self.lat[chosen], atol=1e-6)
        ):
            raise Unsupported("reducegrid did not keep the cells asked for")
        return path

    def close(self):
        shutil.rmtree(self.folder, ignore_errors=True)


def _first_step(da):
    """da (of a file CDO wrote) as (levels, cells): its first time step, if it
    has times; a single level is one level."""
    # times decode to datetime64, or to cftime objects in other calendars
    times = [
        x for x in da.dims
        if x in da.coords and (
            da[x].dtype.kind in "MmO" or da[x].attrs.get("axis") == "T" or da[x].attrs.get("standard_name") == "time"
        )
    ]
    if times:
        da = da.isel({times[0]: 0})
    if da.ndim == 1:
        da = da.expand_dims("level", axis=0)
    if da.ndim != 2:
        raise Unsupported(f"{da.name} is not of level and cell")
    return da


def _same_grid(a, b):
    """Whether the Grids a and b have the same cells in the same order."""
    return (
        len(a.lon) == len(b.lon)
        and np.allclose(a.lon, b.lon, atol=1e-6)
        and np.allclose(a.lat, b.lat, atol=1e-6)
    )


def _cut_first_step(path, names, grid, kept, setup=None):
    """The first time step of the variables names in path at the cells kept
    (sorted indices, from 0, of grid, path's grid), cut out by reducegrid in
    the one select, as ({name: (levels, kept)}, the values of the levels'
    coordinate in the file's order after setup, or None if it has none)."""
    ds = nc.open_data(path, checks=False)
    ds.cdo_command(f"-select,name={','.join(names)},timestep=1")
    ds.cdo_command(f"-reducegrid,{grid.mask(kept)},nobounds")
    if setup is not None:
        setup(ds)
    try:
        ds.run()
    except ValueError as why:
        # nctoolkit's error for a CDO command that failed
        raise Unsupported(f"CDO failed: {str(why)[-300:]}")
    values, levels = {}, None
    with LOCK, xr.open_dataset(ds[0]) as found:
        for name in names:
            da = _first_step(found[name])
            if da.shape[1] != len(kept):
                raise Unsupported(f"{name} was not cut to the cells asked for")
            values[name] = da.values
            if levels is None and da.dims[0] in found.coords:
                levels = np.asarray(found[da.dims[0]].values, dtype=float)
    return values, levels


def first_columns(path, names, lon, lat, setup=None, more=()):
    """The first time step of the variables names in path at the cells
    nearest each lon and lat (the cells CDO's remapnn gives them), cut out by
    reducegrid in the one select. setup(ds), if given, is done to the
    nctoolkit dataset before it is read (missing values, inverting). A file
    without times is one time step, as CDO takes it. more are other files
    of the same grid (OceanVal's depths and thickness of the cells), whose
    one variable is cut at the same cells, as it is.

    Returns (cells, values, levels, others): the cell (from 0) of each place,
    each variable as an array of (places, levels), the values of the levels'
    coordinate in the file's order after setup (None if it has none), and
    the variable of each of more as an array of (places, levels)."""
    grid = Grid(path, names[0])
    try:
        cells = grid.nearest(lon, lat)
        kept = np.unique(cells)
        # the kept cells are in the order of their indices: each place's position among them
        where = np.searchsorted(kept, cells)
        found, levels = _cut_first_step(path, names, grid, kept, setup)
        values = {name: found[name][:, where].T for name in names}
        others = []
        for other in more:
            name = nc.open_data(other, checks=False).variables[0]
            other_grid = Grid(other, name)
            try:
                if not _same_grid(other_grid, grid):
                    raise Unsupported(f"{os.path.basename(other)} is on another grid")
                found, _ = _cut_first_step(other, [name], other_grid, kept)
            finally:
                other_grid.close()
            others.append(found[name][:, where].T)
        return cells, values, levels, others
    finally:
        grid.close()


def interpolate(depths, values, wanted):
    """The values at the depths wanted, a row for each: depths and values are
    (rows, levels), each row the depths of its column's levels and its values
    there. Linear between the levels, as scipy's interp1d is (in float64 and
    in the same order of operations, so the values are those match_points
    gave), and missing above the shallowest level and below the deepest with
    a depth, or where a level used is missing."""
    wanted = np.asarray(wanted, dtype=float)
    if len(wanted) == 0:
        return np.zeros(0)
    depths = np.where(np.isfinite(depths), depths, np.inf)
    values = np.asarray(values, dtype=np.float64)
    order = np.argsort(depths, axis=1, kind="stable")
    depths = np.take_along_axis(depths, order, axis=1)
    values = np.take_along_axis(values, order, axis=1)
    rows = np.arange(len(wanted))
    n = np.isfinite(depths).sum(axis=1)
    hi = np.clip((depths < wanted[:, None]).sum(axis=1), 1, np.maximum(n - 1, 1))
    lo = hi - 1
    x0, x1 = depths[rows, lo], depths[rows, hi]
    y0, y1 = values[rows, lo], values[rows, hi]
    with np.errstate(invalid="ignore", divide="ignore"):
        found = (y1 - y0) / (x1 - x0) * (wanted - x0) + y0
    outside = (n < 2) | ~(wanted >= depths[:, 0]) | ~(wanted <= depths[rows, np.maximum(n - 1, 0)])
    return np.where(outside, np.nan, found)


def _columns(path, variables, level_depths=None):
    """The reduced file path's values as {variable: (times, levels, cells)},
    its time steps' dates (year, month, day) and its levels' depths: those
    given (an array for each cell, (levels, cells)), else the file's levels."""
    with LOCK, xr.open_dataset(path) as ds:
        first = ds[variables[0]]
        if first.ndim != 3:
            raise Unsupported(f"{variables[0]} is not of time, level and cell")
        time_dim, level_dim, _ = first.dims
        times = ds[time_dim]
        dates = pd.DataFrame({
            "year": times.dt.year.values.astype(int),
            "month": times.dt.month.values.astype(int),
            "day": times.dt.day.values.astype(int),
        })
        values = {}
        for name in variables:
            found = ds[name].transpose(time_dim, level_dim, ...)
            values[name] = found.values
        levels = ds[level_dim].values.astype(float) if level_dim in ds.coords else None
    if level_depths is None:
        if levels is None:
            raise Unsupported("the levels have no depths")
        level_depths = np.repeat(levels[:, None], values[variables[0]].shape[2], axis=1)
    return values, dates, level_depths


def _depths_of(depths_path, grid, cells):
    """The depths of the levels of the columns of cells (sorted indices,
    from 0, of grid) from depths_path (OceanVal's depths of the cells'
    centres, of one time), as (levels, cells)."""
    found = nc.open_data(depths_path, checks=False)
    found.cdo_command(f"-reducegrid,{grid.mask(cells)},nobounds")
    found.run()
    name = found.variables[0]
    with LOCK, xr.open_dataset(found[0]) as ds:
        depth = ds[name]
        if depth.ndim == 3:
            depth = depth.isel({depth.dims[0]: 0})
        if depth.ndim != 2:
            raise Unsupported("the depths are not of level and cell")
        return depth.values.astype(float)


class Cut:
    """The columns of a model file nearest the places of locs (lon, lat,
    year, month, day and depth): command, a CDO operator keeping only those
    cells, goes in the command that reads the file, and match then gives the
    values at locs from what it wrote. depths_path is OceanVal's depths of
    the cells' centres, if the levels are not depths themselves. Everything
    that can stop it is found here, before the file is read. close()
    removes the files made."""

    def __init__(self, path, variable, locs, depths_path=None):
        missing = [x for x in PLACE + TIME + ["depth"] if x not in locs.columns]
        if missing:
            raise Unsupported(f"the places have no {', '.join(missing)}")
        self.grid = Grid(path, variable)
        try:
            places = locs.loc[:, PLACE].drop_duplicates().reset_index(drop=True)
            self.places = places.assign(cell=self.grid.nearest(places.lon, places.lat))
            self.cells = np.sort(self.places.cell.unique())
            self.command = f"-reducegrid,{self.grid.mask(self.cells)},nobounds"
            self.level_depths = None
            if depths_path is not None:
                depths_grid = Grid(depths_path, nc.open_data(depths_path, checks=False).variables[0])
                try:
                    if not _same_grid(depths_grid, self.grid):
                        raise Unsupported("the depths are on another grid")
                    self.level_depths = _depths_of(depths_path, depths_grid, self.cells)
                finally:
                    depths_grid.close()
        except Exception:
            self.close()
            raise

    def match(self, path, variables, locs):
        """The model's variables in path (what command cut out, the levels
        surface first) at locs, as match_points gives them: lon, lat, year,
        month, day, depth and the variables, a row for each of locs whose
        date is in path (its first time step of that date), missing where the
        model is."""
        values, dates, level_depths = _columns(path, variables, self.level_depths)
        n_levels = values[variables[0]].shape[1]
        if level_depths.shape != (n_levels, len(self.cells)):
            raise ValueError(
                f"The model has {n_levels} levels at {len(self.cells)} places, and its depths "
                f"{level_depths.shape[0]} at {level_depths.shape[1]}"
            )

        # each place's column, and each date's first time step
        steps = dates.assign(step=np.arange(len(dates))).drop_duplicates(TIME)
        rows = (
            locs.loc[:, PLACE + TIME + ["depth"]]
            .drop_duplicates()
            .merge(self.places, on=PLACE, how="inner")
            .merge(steps, on=TIME, how="inner")
            .reset_index(drop=True)
        )
        column = np.searchsorted(self.cells, rows.cell.to_numpy())
        step = rows.step.to_numpy()
        depths = level_depths[:, column].T
        found = rows.loc[:, PLACE + TIME + ["depth"]].copy()
        for name in variables:
            found[name] = interpolate(depths, values[name][step, :, column], rows.depth.to_numpy())
        return found

    def close(self):
        self.grid.close()
