"""A gridded dataset of the observational datastore as one of the simulation viewer's panels has it.

PanelCatalogue is a StoredGrid (see oceanval.store_viewer: the files the store holds of a dataset, which need not be of the
same area or depths) as a viewer_catalogue.Catalogue of one file type, with every time there is, and one variable, called as
the reports call it. So whatever the viewer does with a simulation it does with the dataset: its maps, an animation, a click
and its plots, other units, and the maps moving together.

Its grid is that of every area together (see _axis), with nothing where a time is not held. A cell of it is elsewhere, or
nowhere, in each file: reached says where, for the plots of a click (viewer_point.CellData). The months of a climatology have
no year, as those of a simulation's that has none.

The store is only read. Which dataset is wanted is said by its key (StoredGrid.key), never by a path.
"""

from typing import NamedTuple

import numpy as np
import xarray as xr

from oceanval import store_view, viewer_catalogue
from oceanval.cf_times import MONTHS
from oceanval.netcdf_lock import LOCK
from oceanval.store_viewer import OPEN_WATER

TIME, DEPTH, LAT, LON = "time", "depth", "lat", "lon"
# places nearer each other than this share of a cell are one
SAME_CELL = 0.25
# an axis this near to one of even steps, as a share of a step, is one (the places are stored as 32 bit numbers)
EVEN = 1e-3


class Reached(NamedTuple):
    """Where a cell of the panel's grid is read: the name of the variable in the files, what each of its dimensions is there, for
    each file (viewer_point_read's "axes"; None: the cell is not in it), which of the file's levels each of the dataset's is (files by
    levels; -1: it does not have it), the steps, each in the file that has the most of the cell, and a time with the most levels (the
    file, and its index there)."""

    name: str
    axes: list
    levels: np.ndarray
    steps: list
    deepest: tuple


def _axis(each):
    """One rising axis with the places of each of several (each an array), and where on it those of each are. What is between
    areas that do not meet is filled with places as far apart as theirs."""
    gaps = [np.abs(np.diff(one)) for one in each if one.size > 1]
    step = float(np.median(np.concatenate(gaps))) if gaps else 1.0
    every = np.sort(np.concatenate(each))
    places = every[np.r_[True, np.diff(every) > SAME_CELL * step]]

    def at(axis):
        return [np.abs(axis[None, :] - one[:, None]).argmin(axis=1) if axis.size < 2 else _nearest(axis, one) for one in each]

    beside = np.zeros(max(places.size - 1, 0), dtype=bool)
    for mine in at(places):
        mine = np.sort(mine)
        beside[mine[:-1][np.diff(mine) == 1]] = True
    wide = np.round(np.diff(places) / step).astype(int)
    more = [
        np.linspace(places[gap], places[gap + 1], wide[gap] + 1)[1:-1] for gap in np.flatnonzero((wide > 1) & ~beside)
    ]
    axis = np.sort(np.concatenate([places, *more]))
    even = np.linspace(axis[0], axis[-1], axis.size)
    if np.abs(even - axis).max() < EVEN * step:
        axis = even
    return axis, at(axis)


def _nearest(axis, places):
    after = np.clip(np.searchsorted(axis, places), 1, axis.size - 1)
    return np.where(places - axis[after - 1] < axis[after] - places, after - 1, after)


def _whole(at, size):
    """The slice that puts values along an axis in its order, where they are all of it and only the other way round at most;
    else None."""
    if at.size != size:
        return None
    if size == 1 or (np.diff(at) == 1).all():
        return slice(None)
    return slice(None, None, -1) if (np.diff(at) == -1).all() else None


class PanelCatalogue(viewer_catalogue.Catalogue):
    """A StoredGrid, grid, as the catalogue of a viewer's panel."""

    def __init__(self, grid):
        self.grid = grid
        self.name = grid.name
        self._lay_out()
        super().__init__(grid.catalogue.simdir, 0, [self._stream()], grid.catalogue._read)

    # ---- its grid, files and times ----

    def _lay_out(self):
        """The grid of every area together, and where each Part's cells are on it, and levels in its files."""
        grid = self.grid
        lons, lats = [], []
        for part in grid.parts:
            about = grid.about_of(part)
            with LOCK:
                variables = grid.catalogue._dataset(grid.catalogue.streams[part.stream]["files"][0]).variables
                lon, lat = (np.asarray(variables[about[key]].values, dtype="float64") for key in ("lon", "lat"))
            # (the same place whether its file goes from 0 to 360 or not)
            lons.append((lon - grid.centre + 180) % 360 - 180 + grid.centre)
            lats.append(lat)
        self.lon, across = _axis(lons)
        self.lat, up = _axis(lats)
        # {file type of the grid's: (where its latitudes are, where its longitudes are)}
        self._at = {part.stream: (up[number], across[number]) for number, part in enumerate(grid.parts)}
        # the files of every part one after another, and the first of each
        self._first, files = {}, []
        for part in grid.parts:
            self._first[part.stream] = len(files)
            files += grid.catalogue.streams[part.stream]["files"]
        self._files = files

    def _file(self, part, own):
        """(the number of the file a step of a Part's is in, its index there)."""
        _, index, row = self.grid.catalogue.streams[part.stream]["steps"][own]
        return self._first[part.stream] + index, row

    def _stream(self):
        """The one file type (see viewer_catalogue.Catalogue.streams)."""
        grid, about = self.grid, self.grid.about
        texts, months = [time.text for time in grid.times], None
        undated = grid.undated
        if undated is None and grid.climatology:
            found = [int(text[5:7]) for text in texts]
            if len(set(found)) == len(found) and (len(found) > 1 or grid.what is not None):
                # (the year its files give them is no year)
                texts, months = [MONTHS[month - 1] for month in found], found
                undated = {"title": "Month", "values": None, "months": months}
        # one mean over time is of any time
        self.timed = len(texts) > 1 or months is not None or not (grid.climatology or grid.undated is not None)
        levels = about["levels"] if about["vertical"] else 1
        # the one with the most levels, for the steps: another map of the time can be of a wider area (see field)
        steps = [
            (text, *self._file(*max(time.at, key=lambda one: len(one[0].levels))))
            for text, time in zip(texts, grid.times)
        ]
        dims = [*([TIME] if self.timed else []), *([DEPTH] if levels > 1 else []), LAT, LON]
        sizes = {TIME: len(texts), DEPTH: levels, LAT: self.lat.size, LON: self.lon.size}
        variable = {
            "long_name": "", "units": grid.units, "dims": dims, "shape": [int(sizes[dim]) for dim in dims],
            "time_dims": [TIME] if self.timed else [], "timed": self.timed,
            "vertical": DEPTH if levels > 1 else None, "levels": levels,
            "level_values": about["level_values"] if levels > 1 else None, "level_units": about["level_units"] if levels > 1 else "",
            "level_positive": about["level_positive"] if levels > 1 else None, "level_labels": None,
            "surface_level": grid.order[0] if levels > 1 else 0,
            "horizontal": [LAT, LON], "lon": LON, "lat": LAT, "cells": None, "faces": None, "gives": None, "deep": None, "nominal": False,
            # its slices are those of field, which are not in the files as they are
            "placed": True,
            # what its units are converted by (see viewer_units): those of the files, and what OceanVal calls it
            "units_read": grid.row["units"], "quantity": grid.row["name"],
        }
        return {
            "id": 0, "pattern": "", "files": self._files, "variables": {self.name: variable}, "error": None,
            "unreadable": sum(stream["unreadable"] for stream in grid.catalogue.streams), "pending": 0,
            "steps": steps, "times": texts, "has_times": undated is None, "undated": undated, "calendar": grid.calendar,
            "resolution": viewer_catalogue.resolution(texts) if undated is None else "",
            "time_dims": [TIME] if self.timed else [], "time_name": None,
        }

    # ---- what the page is told ----

    def summary(self):
        """As a simulation's, with "store": what the dataset is (StoredGrid.state). Its variable has "levels_at", the depths each
        time has, if they do not all have them all."""
        found = super().summary()
        state = self.grid.state()
        (entry,) = found["variables"][self.name]["streams"]
        levels = [sorted({level for part, _ in time.at for level in part.levels}) for time in self.grid.times]
        if entry["levels"] > 1 and len({tuple(one) for one in levels}) > 1:
            entry["levels_at"] = levels
        # (the one time or depth there is, as there is then no choice of them that says it)
        only = [words[0] for words in (state["times"], [one["text"] for one in state["levels"]]) if len(words) == 1]
        about = " ".join([state["about"], *(f"{text}." for text in only if text not in ("", "Surface"))]).strip()
        return dict(found, store=dict({key: state[key] for key in ("key", "name", "source", "decades", "log")}, about=about))

    def notes(self, step, level):
        """What the page says of a map: the area it is of, if the times are not all of one, and that open water is empty."""
        grid, notes = self.grid, []
        level = int(level) if self.about(0, self.name)["vertical"] else grid.order[0]
        parts = [part for part, _ in grid.times[grid._step(step)].at if level in part.levels]
        if grid.frame is not None and parts:
            areas = [
                store_view._box_of_file(grid.catalogue.streams[part.stream]["files"][0], "gridded") or part.box for part in parts
            ]
            notes.append(
                f"{grid.words[grid._step(step)]} is held for {store_view.extent_text(areas)}. "
                "The area held is not the same at every time."
            )
        if grid.water_is_empty:
            notes.append(OPEN_WATER)
        return notes

    # ---- its values ----

    def field(self, stream, names, step=0, level=0, missing=()):
        """The map at a time and depth (see viewer_catalogue.Catalogue.field), of every area there is then, as a matchup has the
        values. Raises ValueError, in words for the user, if the time is not held at that depth."""
        grid = self.grid
        about = self.combined(stream, names)
        step = grid._step(step)
        level = min(max(int(level), 0), about["levels"] - 1) if about["vertical"] else grid.order[0]
        # (that raises, if there are none)
        grid.at(step, level)
        values, filled = None, None
        for part, own in grid.times[step].at:
            if level not in part.levels:
                continue
            up, across = self._at[part.stream]
            if filled is not None and filled[np.ix_(up, across)].all():
                # (a wider area has all of it)
                continue
            found, _ = grid.catalogue.field(part.stream, [grid.variable], own, part.levels[level])
            theirs = grid.about_of(part)
            found = found.transpose(*(found[theirs[key]].dims[0] for key in ("lat", "lon"))).values
            whole = _whole(up, self.lat.size), _whole(across, self.lon.size)
            if values is None and None not in whole:
                values = found[whole]
                break
            if values is None:
                values = np.full((self.lat.size, self.lon.size), np.nan, dtype=found.dtype)
                filled = np.zeros(values.shape, dtype=bool)
            place = np.ix_(up, across)
            values[place] = np.where(filled[place], values[place], found)
            filled[place] = True
        # (with what CDO knows longitudes and latitudes by, for a difference)
        data = xr.DataArray(values, dims=(LAT, LON), name=self.name, coords={
            LAT: (LAT, self.lat, {"units": "degrees_north", "standard_name": "latitude"}),
            LON: (LON, self.lon, {"units": "degrees_east", "standard_name": "longitude"}),
        })
        if missing:
            data = data.where(~viewer_catalogue.missing_mask(data, missing))
        data.attrs = {"n_missing": 0}
        return data, (self.streams[0]["times"][step] if self.timed else None)

    def steps_at(self, stream, level):
        level = int(level) if self.about(stream, self.name)["vertical"] else self.grid.order[0]
        return [step for step, time in enumerate(self.grid.times) if any(level in part.levels for part, _ in time.at)]

    def position(self, stream, names, cell):
        return float(self.lon[cell.get(LON, 0)]), float(self.lat[cell.get(LAT, 0)])

    def nearest(self, stream, names, lon, lat, within):
        if lon is None or lat is None:
            return None
        apart = [np.abs((self.lon - lon + 180) % 360 - 180), np.abs(self.lat - lat)]
        if max(one.min() for one in apart) > within:
            return None
        return {LAT: int(apart[1].argmin()), LON: int(apart[0].argmin())}

    # ---- a cell ----

    def _cells(self, cell):
        """Where a cell is in each Part that has it: {file type of the grid's: {dimension: index}}."""
        found = {}
        for part in self.grid.parts:
            about = self.grid.about_of(part)
            where = [np.flatnonzero(at == cell.get(dim, 0)) for at, dim in zip(self._at[part.stream], (LAT, LON))]
            if all(len(one) for one in where):
                up, across = about["horizontal"] if self._up_first(part) else reversed(about["horizontal"])
                found[part.stream] = {up: int(where[0][0]), across: int(where[1][0])}
        return found

    def _up_first(self, part):
        """Whether the first of a Part's two horizontal dimensions is that of its latitudes."""
        about = self.grid.about_of(part)
        with LOCK:
            variables = self.grid.catalogue._dataset(self.grid.catalogue.streams[part.stream]["files"][0]).variables
            return variables[about["lat"]].dims[0] == about["horizontal"][0]

    def reached(self, stream, names, cell):
        """Where a cell is read (Reached)."""
        grid, cells = self.grid, self._cells(cell)
        levels = self.about(stream, self.name)["levels"]
        axes, own = [None] * len(self._files), np.full((len(self._files), levels), -1, dtype="int64")
        for part in grid.parts:
            if part.stream not in cells:
                continue
            about, mine = grid.about_of(part), range(self._first[part.stream], self._first[part.stream] + len(grid.catalogue.streams[part.stream]["files"]))
            here = [
                "t" if dim in about["time_dims"] else "z" if dim == about["vertical"] else int(cells[part.stream].get(dim, 0))
                for dim in about["dims"]
            ]
            for file in mine:
                axes[file] = here
                for level, at in part.levels.items():
                    # (a dataset of one depth has one level, whichever of the file's it is)
                    own[file, level if levels > 1 else 0] = at
        # (the widest of those with the most levels is first: see StoredGrid._times)
        best = [
            max(time.at, key=lambda one: (one[0].stream in cells, len(one[0].levels))) for time in grid.times
        ]
        steps = [(text, *self._file(*found)) for text, found in zip(self.streams[0]["times"], best)]
        there = [number for number, (part, _) in enumerate(best) if part.stream in cells]
        deepest = max(there, key=lambda number: len(best[number][0].levels), default=0)
        return Reached(grid.variable, axes, own, steps, steps[deepest][1:])

    def put_right(self, stream, values, cell=None):
        """(a slice is put right as it is read)"""
        if cell is None or self.grid.catalogue.sea_ice is None:
            return values
        for part, own in self._cells(cell).items():
            return self.grid.catalogue.put_right(part, values, own)
        return values

    # ---- the files ----

    def close(self):
        super().close()
        self.grid.close()


def title_of(row, grid=None):
    """What a panel with a dataset (a row of app.BUILTIN_DATASETS) is called, as the datastore's page does: with its decade, where
    it has several. (grid, its StoredGrid, if anything of it is held, has a shorter name for the variable.)"""
    source = row["dataset"]
    if grid is not None and len(grid.decades) > 1:
        source += ", {}\N{EN DASH}{}".format(*grid.period)
    return f"{row['variable'] if grid is None else grid.name} ({source})"
