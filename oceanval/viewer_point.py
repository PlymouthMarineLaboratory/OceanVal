"""The plots of one grid cell that a click on the viewer's map opens: which
plots the cell's data allow, the reading of the cell, and how far that has got.

The cell is the one drawn under the pointer, which what the map was drawn with
says (oceanval.viewer_cells). Nothing is regridded or averaged, and nothing is
taken from a cell beside it: the cell is read by its indices, of the variables,
depths and times a plot needs and nothing else (oceanval.viewer_point_read).

A click reads the depth and the time shown (CellData.look), and a depth beside
it, which is enough to say which plots there can be. A plot's reading (Job)
goes on in a process of its own, as that of the files' times does
(viewer_times.Reading), in the order of the files' names, which is that of their
times, whether or not the times of every file have been read yet. The page asks
for the plot again and again meanwhile (Points.follow): it is drawn from what has
been read of it so far, from the earliest time on, with how much that is. What
has been read is kept, so another plot of the cell, or another depth, reads
only what it lacks.

The figures are oceanval.viewer_point_plots'. The reading in the window's
process holds oceanval.netcdf_lock.LOCK, for one reading of a block at a time.
"""

import base64
import contextlib
import itertools
import json
import os
import re
import threading
import time
import traceback
from collections import OrderedDict
from typing import NamedTuple

import numpy as np
import xarray as xr

from oceanval import viewer_catalogue, viewer_levels, viewer_nemo, viewer_places, viewer_point_read, viewer_roms, viewer_times
from oceanval.netcdf_lock import LOCK
from oceanval.transects import format_lat, format_lon
from oceanval.unit_display import _SUPERSCRIPT

# the most depths of a plot of several, which are told apart by their colours
DEPTHS_MOST = 8


NO_SURFACE = "The files have no sea surface height (zeta), so the depths are those of the water at rest."


class Plot(NamedTuple):
    """A plot there can be: what it is called (the pop-out can move to other times and depths, so none is named); the
    times ("one" or "all") and the depths ("one", "some" or "all") it is of; whether it compares years; and whether it
    has a colour bar."""

    title: str
    times: str
    depths: str
    yearly: bool = False
    coloured: bool = False


# the plots, in the order they are offered
PLOTS = {
    "series": Plot("Time series", "all", "one"),
    "seasonal": Plot("Seasonal cycle", "all", "one", yearly=True),
    "monthyear": Plot("Month by year", "all", "one", yearly=True, coloured=True),
    "profile": Plot("Depth profile", "one", "all"),
    "meanprofile": Plot("Mean depth profile", "all", "all"),
    "depths": Plot("Time series at several depths", "all", "some"),
    "section": Plot("Depth and time", "all", "all", coloured=True),
}


def offered(kinds):
    """The plots of these kinds (CellData.plots), each a dict of its "kind" and what a Plot has. A plot of the one depth or
    time says that it is the selected one where the cell has others, which is where the plot of them all is offered too."""
    selected = {"series": ("depths", "depth"), "profile": ("meanprofile", "time")}
    found = [{"kind": kind, **PLOTS[kind]._asdict()} for kind in kinds]
    for plot in found:
        other, what = selected.get(plot["kind"], (None, None))
        if other in kinds:
            plot["title"] += f" at selected {what}"
    return found


# a cell blank at the time shown is looked at at up to this many others, for at most this long, before it is said to
# have no data
OTHER_TIMES = 12
OTHER_SECONDS = 1.0
# the times (as well as the one shown) at which the depths with data are looked for
DEPTH_TIMES = 4
# the depths past the last with data are looked at too, for one that is below a gap, where no more than this is unpacked
# for it (bytes; the size and not the time it takes, so that what is found does not change from one time to the next)
PAST_BYTES = 32_000_000
# where reading the cell's column takes longer than this, its depths are read (and counted) in parts of about it
PART_SECONDS = 0.5
# how long, in seconds, the page's question waits for the reading to end before it is answered with what there is
NEWS = 0.25
# a reading nobody has asked after for this long is stopped (a hidden tab asks once a minute)
FORGOTTEN = 120
# the maps whose cells are kept for a panel (an animation's are drawn ahead, for each tab that shows the panel), and
# the cells whose data are
MAPS_KEPT = 32
# of how many linked maps, which can be large, the values are kept
VALUES_KEPT = 3
CELLS_KEPT = 6


class CellReading(viewer_times.Reading):
    """The reading of a cell in a process of its own (see viewer_times.Reading.answers)."""

    script = os.path.abspath(viewer_point_read.__file__)
    marker = viewer_point_read.RESULT_MARKER


# ---- the times of a plot ----

class Times:
    """The times of a plot in order: the text of each, and its place on an
    axis (at). Dates are ISO texts (viewer_times'), of any calendar, and are at
    their milliseconds since 1970, each with its year and its month. Steps that
    have none (undated: what viewer_catalogue says of them) are at their
    numbers, of what title says, or if they have none one after another. Those
    that are months of no year have their months."""

    def __init__(self, text, calendar=None, undated=None):
        self.text, self.calendar = list(text), calendar
        self.dated, self.title = undated is None, None
        if undated is not None:
            self.title, values = undated["title"], undated["values"]
            self.at = np.arange(1.0, len(self.text) + 1) if values is None else np.array(values, dtype="float64")
            self.years = self.months = np.zeros(len(self.text), dtype="int64")
            if undated.get("months"):
                self.months = np.array(undated["months"], dtype="int64")
            return
        try:
            dates = np.array(self.text, dtype="datetime64[ms]")
        except ValueError:
            # a date the axis does not have: 30 February, of a calendar whose months are all of 30 days
            self._by_part(calendar)
            return
        self.at = dates.astype("int64").astype("float64")
        self._months(dates.astype("datetime64[M]"))

    def _months(self, months):
        months = months.astype("int64")
        self.years, self.months = months // 12 + 1970, months % 12 + 1

    def _by_part(self, calendar):
        """Each time put as far through the axis' month as it is through its own."""
        year, month, day, hour, minute, second = viewer_times.parts(self.text).T
        first = ((year - 1970) * 12 + month - 1).astype("datetime64[M]")
        after = (first + np.timedelta64(1, "M")).astype("datetime64[D]")
        days = (after - first.astype("datetime64[D]")).astype("int64")
        own = np.maximum(30 if calendar == "360_day" else days, day)
        share = (day - 1 + (hour + (minute + second / 60) / 60) / 24) / own
        self.at = first.astype("datetime64[ms]").astype("int64") + share * days * 86_400_000.0
        self._months(first)

    def __len__(self):
        return len(self.text)

    def seasonal(self):
        """Whether there is a seasonal cycle in them, and years to compare: a month of the year in two years or
        more, and two months or more."""
        if len(np.unique(self.months)) < 2:
            return False
        pairs = np.unique(self.years * 12 + self.months)
        return bool(np.unique(pairs % 12, return_counts=True)[1].max() > 1)


class Steps(NamedTuple):
    """The times wanted, in order: the file each is in (its number in the file type), its index there, and when it is."""

    files: np.ndarray
    rows: np.ndarray
    times: Times


class Want(NamedTuple):
    """What a plot is of: its kind, the time shown on the map (the file it is in, and its index there: a step's number
    changes as more of the files' times are read) and the depth, the first and last steps of the years chosen (None: all
    of them), and the depths picked, for a plot of some (none: those it starts with)."""

    kind: str
    at: tuple
    level: int
    first: int = None
    last: int = None
    depths: tuple = ()

    @property
    def plot(self):
        return PLOTS[self.kind]

# an axis' units that are lengths, in m
LENGTHS = (("cm|centim.*", 0.01), ("km|kilom.*", 1000.0), ("|m|met(er|re)s?", 1.0))


class Look(NamedTuple):
    """What a click finds: whether the cell has data at the depth shown, at two depths or more, and at the time shown;
    the value at that depth and time (NaN: none); and a (file, index in it, depth) with data."""

    here: bool
    deep: bool
    now: bool
    value: float
    place: tuple
    # a place with data at a time that has two depths or more, where the one found has not and the files are not all of the same
    # depths, else None
    later: tuple = None


def depth_text(about, level):
    """What a level is called: its depth, or its number where it has none (GETM's levels, FVCOM's layers, ROMS's)."""
    if about.get("level_texts"):
        return about["level_texts"][level]
    names = about.get("level_labels")
    if names:
        return f"Level {names[level]}" if names[level][0].isdigit() else names[level]
    value, units = about["level_values"][level], about["level_units"]
    if about.get("level_positive") is None:
        return f"Level {value:g}"
    return f"{value:.6g} {units}".strip()


def at_depths(about, depths):
    """What is known of a variable on the levels of FVCOM, ROMS or NEMO (about), with these depths (m, one for each) in place
    of their numbers or their nominal depths."""
    # to the cm near the surface, or as finely as it takes to tell them apart
    fine = int(np.clip(np.ceil(-np.log10(np.abs(np.diff(depths)).min())), 0, 4)) if len(depths) > 1 else 0
    return dict(
        about, level_values=[float(depth) for depth in depths], level_units="m", level_positive="down", level_labels=None,
        level_texts=[f"{depth:.{max(fine, 2 if depth < 10 else 1)}f} m" for depth in depths],
    )


def in_metres(about):
    """What is known of a variable with its levels at their depths in metres, or None: they have none (or
    none that is known of)."""
    values, units = about.get("level_values"), str(about.get("level_units") or "").strip().lower()
    metres = next((each for pattern, each in LENGTHS if re.fullmatch(pattern, units)), None)
    if about.get("level_positive") is None or about.get("level_labels") or metres is None:
        return None
    values = np.asarray(values, dtype="float64") * metres
    if not np.isfinite(values).all():
        return None
    if about["level_positive"] == "up":
        # (to a tenth of a mm: none is a rounding error from 0)
        values = np.round(-values, 4) + 0.0
        if (values < -1).any() and -values.min() > values.max():
            # (heights above the sea bed; those above the sea can go a little way above it)
            return None
    elif (values < -1).any():
        return None
    if about["level_positive"] == "down" and units == "m":
        return about
    return dict(about, level_values=[float(value) for value in values], level_units="m", level_positive="down", level_texts=None)


def profile_about(about):
    """What is known of a variable with the depths of its levels in m, whatever unit of length the file has them in, for the
    plots of a location. As it is if they are not depths, or have no units (which can be numbers)."""
    return (in_metres(about) if str(about.get("level_units") or "").strip() else None) or about


def from_surface(about, levels):
    """Levels from the surface down, whichever way the file has them."""
    values, positive = about["level_values"], about.get("level_positive")
    if positive is None:
        bottom_first = (about.get("surface_level") or 0) == about["levels"] - 1
    else:
        bottom_first = (values[0] > values[-1]) == (positive == "down")
    return sorted(levels, reverse=bottom_first)


def value_text(value, units):
    """A value and its units, in words; None if there is none."""
    if not np.isfinite(value):
        return None
    digits, _, power = f"{value:.6g}".replace("-", "\N{MINUS SIGN}").partition("e")
    if power:
        raised = str(int(power.replace("\N{MINUS SIGN}", "-"))).translate(_SUPERSCRIPT)
        digits += f"×10{raised}"
    return f"{digits} {units}".strip()


def place_text(cells, cell, x, y):
    """Where a cell is, for the title of its plots: at x and y of the map (viewer_cells' centre), or else its indices."""
    if cells.axes == "metres":
        return f"x {x:,.0f} m, y {y:,.0f} m"
    if cells.axes is None or not np.isfinite([x, y]).all():
        return ", ".join(f"{dim} {index}" for dim, index in reversed(list(cell.items())))
    return f"{format_lon(x, 3)}, {format_lat(y, 3)}"


def decoded(raw, attributes, missing):
    """Numbers as a file stores them, as the map has them: what the attributes of the variable say they mean (by
    xarray, which reads the maps), without those the user says are missing."""
    known = {}
    for name, (dtype, value) in attributes.items():
        known[name] = value if dtype is None else np.asarray(value, dtype=dtype)[()]
    if raw.dtype.kind == "f" and {"_FillValue", "missing_value"} <= set(known):
        # the same number, one of them stored more exactly (as in much CMIP6 output), which xarray would warn of each time
        fills = [np.asarray(known[name], dtype=raw.dtype) for name in ("_FillValue", "missing_value")]
        if np.array_equal(*fills):
            del known["missing_value"]
    variable = xr.conventions.decode_cf_variable(
        "cell", xr.Variable(("row", "level"), raw, known), decode_times=False, decode_timedelta=False,
    )
    data = xr.DataArray(variable).load()
    if data.dtype.kind == "f":
        # a fill value the file does not say is one (see viewer_catalogue.Catalogue.field)
        data = data.where(np.abs(data) < viewer_places.ABSURD)
    return data.where(~viewer_catalogue.missing_mask(data, missing)).values


def _unpacked(packed):
    """An array as viewer_point_read sends it."""
    return np.frombuffer(base64.b64decode(packed[1]), dtype=packed[0])


# ---- what has been read of a cell ----

class Drawn(NamedTuple):
    """What viewer_point_plots.draw asks of a cell's data, for one whose values are not as they were read: in other units, or
    of several file types together."""

    about: dict
    reach: tuple

    def span(self):
        return self.reach


class CellData:
    """What has been read of one cell of a variable (or of the sum of several)
    of a file type: its values at each depth, for the times of each file."""

    def __init__(self, catalogue, stream, names, cell, missing=(), depths=True):
        """depths: whether how deep its levels really are is found (not of what says so itself)."""
        self.catalogue = catalogue
        self.stream = int(stream)
        self.names = list(names)
        self.cell = dict(cell)
        self.missing = list(missing)
        self.about = about = profile_about(catalogue.combined(stream, names))
        record = catalogue.streams[self.stream]
        self.paths = record["files"]
        # where it is in each of the files, if that is not the same in all of them (viewer_store.Reached), else None
        self.reached = catalogue.reached(stream, names, cell)
        self.spec = {
            "names": self.names if self.reached is None else [self.reached.name],
            # any dimension that is not of the map is taken at its first index, as the map's are
            "axes": [
                "t" if dim in about["time_dims"] else "z" if dim == about["vertical"] else int(cell.get(dim, 0))
                for dim in about["dims"]
            ],
            "time_name": record["time_name"] if about["timed"] else None,
            "time_attributes": viewer_times.DECODED_BY,
        }
        # FVCOM's layers and ROMS's levels are at depths of their own at each place, which go up and down with the sea surface
        # (viewer_mesh.Column, viewer_roms.Column; None: they have no depths): it is read with the values, at the same times. So
        # are other models' where the files say how deep they are (viewer_levels.Column)
        self.column = None
        if about.get("mesh") and about["vertical"]:
            place = self.cell[about["mesh"]]
            self.column = catalogue.mesh(self.stream).column(about["vertical"], about["mesh"], place)
        elif about["vertical"]:
            self.column = viewer_roms.column(catalogue, self.stream, about, self.cell)
            if self.column is None:
                self.column = viewer_levels.column(catalogue, self.stream, about, self.cell)
        if self.column is not None:
            self.spec["beside"] = self.column.beside
        # NEMO's levels are too, where the thickness of its cells is known (viewer_nemo.Cells). It is not read on the click
        self.cells = self._thickness() if depths and self.column is None else None
        # the sea surface at every time read, as the values are, at each of the column's places (NaN: missing, or not read),
        # whether a file had none (it is taken as 0), and the depth of the water the levels are named by
        self._surface = np.empty((0, 1))
        self._no_surface = False
        self._named_water = None
        # told of whatever is read (version counts it), and held to look at it
        self.changed = threading.Condition()
        self.version = 0
        # path -> the times of the files whose times were read with the cell, and file -> what stopped it being read
        self.times = {}
        self.failed = {}
        # the first and last depth with data, once looked for, and the (file, index in it) of the times they were looked
        # for at (see find_depths)
        self.depths = None
        self._ends_at = set()
        # the times that the depths past those with data have been looked through at (see past_gaps)
        self._past_gaps = set()
        # answers not in _values yet (see _settle)
        self._answers = []
        # the values of every file are in one column for each depth: where each file's start in it (-1: not read), and
        # how many they are
        self._base = np.full(len(self.paths), -1, dtype="int64")
        self._rows = np.zeros(len(self.paths), dtype="int64")
        self._size = 0
        self._values, self._had = {}, {}
        self.looked = {}
        self._known = (None, None)
        # how long a depth takes to read (the least it has: the first read of a file can wait for the disk), and the
        # depths and times in a block of the files
        self._seconds, self._level_block, self._row_block = float("inf"), 1, 1
        self._block_bytes = None

    def _thickness(self):
        """The viewer_nemo.Cells of NEMO's cells, or None: the levels have only their nominal depths."""
        found = viewer_nemo.source(self.catalogue, self.stream, self.names[0])
        if found is None:
            return None
        if not isinstance(found.name, str):
            return viewer_nemo.Cells(self, found, None)
        # (the two of the map are in the same order in every file)
        theirs = found.catalogue.about(found.stream, found.name)["horizontal"]
        cell = {dim: self.cell[own] for dim, own in zip(theirs, self.about["horizontal"])}
        return viewer_nemo.Cells(self, found, CellData(found.catalogue, found.stream, [found.name], cell, depths=False))

    def known(self, want):
        """What is known of the variable, with its levels at their depths here as far as they are known before a plot of it
        is read (see find_depths): FVCOM's layers and ROMS's levels are at those of the water at rest."""
        if self.column is not None:
            depths = self.column.rest()
            return self.about if depths is None else at_depths(self.about, depths)
        depths = self.cells.depths(want, self.steps(want.first, want.last)) if self.cells is not None else None
        return self.about if depths is None else at_depths(self.about, depths)

    @property
    def still(self):
        """Whether its depths are those of the water at rest, as the files do not say where the sea surface is."""
        return self.column is not None and not self.column.failed and (self._no_surface or self.column.still)

    def notes(self):
        """What the user is told of the depths of its plots, in words."""
        if isinstance(self.column, viewer_levels.Column):
            return list(filter(None, [self.column.note(self._no_surface)]))
        if self.still:
            return [NO_SURFACE if self._no_surface else viewer_roms.STILL_THERE]
        if self.column is not None:
            return list(filter(None, [self.column.failed]))
        if self.cells is not None:
            return list(filter(None, [self.cells.note()]))
        if viewer_nemo.words(self.catalogue, self.stream, self.names[0]) == "":
            return [viewer_nemo.NOT_FOUND]
        return list(filter(None, [
            viewer_roms.not_found(self.catalogue, self.stream, self.about) or viewer_levels.not_found(self.catalogue, self.stream, self.about),
        ]))

    # ---- the values ----

    def _nothing(self, files, levels):
        """Which times (the files they are in) by depths there is nothing to read of: those of a file that could not be
        read, or that does not have the place, or the depth."""
        found = np.repeat(np.isin(files, list(self.failed))[:, None], len(levels), axis=1)
        if self.reached is not None and len(levels):
            found |= self.reached.levels[np.ix_(files, levels)] < 0
        return found

    def own_levels(self, file, levels):
        """A file's own numbers of some of the levels, in order."""
        return list(levels) if self.reached is None else sorted(int(self.reached.levels[file, level]) for level in levels)

    def file_spec(self, file):
        """The spec to read a file with (see viewer_point_read)."""
        return self.spec if self.reached is None else dict(self.spec, axes=self.reached.axes[file])

    def add(self, answer):
        """Take an answer of viewer_point_read's."""
        if self.reached is not None and "levels" in answer:
            # (a level of the file that is none of the dataset's is kept by a number nothing asks for)
            numbers = {int(own): level for level, own in enumerate(self.reached.levels[answer["file"]]) if own >= 0}
            answer = dict(answer, levels=[numbers.get(own, -1 - own) for own in answer["levels"]])
        if self.cells is not None and answer.get("beside"):
            answer = dict(answer)
            self.cells.take(answer, answer.pop("beside"))
        with self.changed:
            self._answers.append(answer)
            self.version += 1
            self.changed.notify_all()

    def touch(self):
        """Say that what its plots are drawn from has changed, though none of its values have."""
        with self.changed:
            self.version += 1
            self.changed.notify_all()

    def _settle(self):
        """Put the answers in their columns: those stored alike are decoded together, as thousands of files, each of
        one time, would take long one by one. Called holding changed."""
        answers, self._answers = self._answers, []
        alike = {}
        for answer in answers:
            file = answer["file"]
            if "error" in answer:
                self.failed.setdefault(file, answer["error"])
                continue
            if "times" in answer:
                times = answer["times"]
                try:
                    self.times[self.paths[file]] = viewer_times.decode(
                        self.spec["time_name"], _unpacked(times["values"]),
                        {name: value for name, (_, value) in times["attributes"].items()},
                    )
                except Exception as error:  # noqa: BLE001 - told of, as a file that cannot be read is
                    self.failed[file] = f"Its times could not be read: {error}"
                    continue
            if self._base[file] < 0:
                self._base[file], self._rows[file] = self._size, answer["rows"]
                self._size += answer["rows"]
            beside = answer.get("beside")
            stored = json.dumps([
                answer["levels"], [dtype for dtype, _ in answer["values"]], answer["attributes"],
                beside and [beside["values"][0], beside["attributes"]],
            ])
            alike.setdefault(stored, []).append(answer)
        for members in alike.values():
            levels = members[0]["levels"]
            total = None
            for number, attributes in enumerate(members[0]["attributes"]):
                raw = np.concatenate([_unpacked(answer["values"][number]) for answer in members])
                values = decoded(raw.reshape(-1, len(levels)), attributes, self.missing)
                # missing in one of them is missing in the sum, as on the map
                total = values if total is None else total + values
            total = self.catalogue.put_right(self.stream, total, self.cell)
            at = np.concatenate([
                self._base[answer["file"]] + np.arange(answer["start"], answer["stop"]) for answer in members
            ])
            for column, level in enumerate(levels):
                values, had = self._column(level)
                values[at] = total[:, column]
                had[at] = True
            if self.column is not None:
                self._add_surface(at, [answer.get("beside") for answer in members])

    def _add_surface(self, at, answers):
        """Put the sea surface read with some values in its column, at each of the places it is read at."""
        values = np.zeros((len(at), 1))
        if answers[0] is None:
            self._no_surface = True
        else:
            raw = np.concatenate([_unpacked(answer["values"]) for answer in answers])
            values = decoded(raw.reshape(len(at), -1), answers[0]["attributes"], [])
        held, places = self._surface, max(self._surface.shape[1], values.shape[1])
        if len(held) < self._size or held.shape[1] < places:
            self._surface = np.full((max(self._size, 2 * len(held)) if len(held) < self._size else len(held), places), np.nan)
            self._surface[:len(held)] = held
        self._surface[at] = values

    def _water(self, files, rows):
        """The mean depth of the water over those of the times that have been read, as the column has it, or None if there is
        none. Called holding changed, the answers settled."""
        if self.column is None or not len(self._surface):
            return None
        base = self._base[files]
        seen = (base >= 0) & (rows < self._rows[files])
        return self.column.water(self._surface[(base + rows)[seen]]) if seen.any() else None

    def _about(self, want, steps, complete):
        """What is known of the variable, for a plot (None: nothing more): the levels of FVCOM, ROMS and NEMO are at their
        depths, at the time it is of or on average over those read so far. Where the depths are only names (of a plot of one
        or several of them), they stay as they are until all of it has been read, as a figure is drawn again for another
        name."""
        if self.cells is not None:
            depths = self.cells.depths(want, steps)
            return None if depths is None else at_depths(self.about, depths)
        water = self._water(steps.files, steps.rows)
        if water is None:
            return None
        if want.plot.depths != "all":
            if complete or self._named_water is None:
                self._named_water = water
            water = self._named_water
        return at_depths(self.about, self.column.depths(water))

    def _column(self, level):
        """The values at a depth, and which of them have been read, of every file read so far."""
        values, had = self._values.get(level), self._had.get(level)
        if values is None or len(values) < self._size:
            room = max(self._size, 2 * (0 if values is None else len(values)))
            grown = np.full(room, np.nan), np.zeros(room, dtype=bool)
            if values is not None:
                grown[0][:len(values)], grown[1][:len(had)] = values, had
            self._values[level], self._had[level] = values, had = grown
        return values, had

    def _table(self, files, rows, levels):
        """(the values, whether each has been read) at the times and depths: arrays of times by depths. Called holding
        changed, the answers settled."""
        base = self._base[files]
        seen = (base >= 0) & (rows < self._rows[files])
        at = np.where(seen, base + rows, 0)
        values = np.full((len(at), len(levels)), np.nan)
        had = np.zeros(values.shape, dtype=bool)
        if self._size:
            for column, level in enumerate(levels):
                here, read = self._column(level)
                had[:, column] = read[at] & seen
                values[:, column] = np.where(had[:, column], here[at], np.nan)
        return values, had

    def value(self, file, row, level):
        """The value at a time and depth, or None if it has not been read (NaN where the file could not be)."""
        with self.changed:
            self._settle()
            if self._nothing(np.array([file]), [level])[0, 0]:
                return float("nan")
            values, had = self._table(np.array([file]), np.array([row]), [level])
        return float(values[0, 0]) if had[0, 0] else None

    # ---- the times ----

    def pending(self):
        """Whether the times of some of the files are still to be read."""
        return self.catalogue.streams[self.stream]["pending"] > 0

    def steps(self, first=None, last=None):
        """The Steps known, from the step first to last of the file type (None: from its first, to its last), or all of
        them while there are more to come."""
        record = self.catalogue.streams[self.stream]
        # what they go by, beside the record
        asked = len(self.times) if record["pending"] else (first, last)
        known, steps = self._known
        if known is None or known[0] is not record or known[1] != asked:
            some, of = slice(first or 0, None if last is None else last + 1), record
            if record["pending"]:
                some, of = slice(None), self.catalogue.steps_known(self.stream, self.times)
            # (each in a file that has the place, of those that have the time)
            steps = of["steps"] if self.reached is None else self.reached.steps
            found, undated = steps[some] if self.about["timed"] else [], of["undated"]
            if undated is not None:
                # (one for each of the steps, where there are any)
                undated = {key: each[some][:len(found)] if isinstance(each, list) else each for key, each in undated.items()}
            steps = Steps(
                np.array([file for _, file, _ in found], dtype="int64"),
                np.array([row for _, _, row in found], dtype="int64"),
                Times([name for name, _, _ in found], of["calendar"], undated),
            )
            self._known = ((record, asked), steps)
        return steps

    def shown(self, step, when=None):
        """Where a step of the file type is: (file, index in it). when is what the page has as its time: it says which
        step is meant if the times have been numbered again since the page was told of them."""
        record = self.catalogue.streams[self.stream]
        steps, times = record["steps"], record["times"]
        if self.reached is not None:
            steps = self.reached.steps
        step = min(max(int(step), 0), len(steps) - 1)
        if when and times[step] != when and when in times:
            step = times.index(when)
        _, file, row = steps[step]
        return file, row if self.about["timed"] else 0

    def _spread(self, want, count):
        """The (file, index in it) of up to count times spread over those of the plot."""
        steps = self.steps(want.first, want.last)
        if not len(steps.files):
            return []
        chosen = np.unique(np.linspace(0, len(steps.files) - 1, count).round().astype("int64"))
        return [(int(steps.files[at]), int(steps.rows[at])) for at in chosen]

    # ---- the click ----

    def look(self, want):
        """What the cell has at the time and depth shown (Look), or None if it has no data: at the depth shown, the
        surface or the bottom, at the time shown or any of a few others."""
        # (whatever plot it is for)
        key = want.at, want.level, want.first, want.last
        if key not in self.looked:
            with _Here(self) as here:
                self.looked[key] = self._look(want, here)
        return self.looked[key]

    def _look(self, want, here):
        count = self.about["levels"]
        shown = want.at
        ends = (self.about.get("surface_level") or 0, 0, count - 1)
        levels = list(dict.fromkeys(level for level in (want.level, *ends) if level < count))
        place = next(((*shown, level) for level in levels if here.has(*shown, level)), None)
        now = place is not None
        until = time.monotonic() + OTHER_SECONDS
        for time_of in () if now else self._spread(want, OTHER_TIMES):
            place = next(((*time_of, level) for level in levels if here.has(*time_of, level)), None)
            if place is not None or time.monotonic() > until:
                break
        if place is None:
            return None
        beside = [level for level in (place[2] - 1, place[2] + 1) if 0 <= level < count]
        value = self.value(*shown, want.level)
        deep, later = any(here.has(*place[:2], level) for level in beside), None
        if not deep and self.reached is not None and count > 1:
            # (the time shown can be one of those with the surface alone)
            under = ends[0] + 1 if ends[0] == 0 else ends[0] - 1
            later = next(((*self.reached.deepest, level) for level in (under,) if here.has(*self.reached.deepest, level)), None)
        return Look(
            here=place[2] == want.level or self._ever(want.level), deep=deep, now=now, value=value, place=place, later=later,
        )

    def _ever(self, level):
        """Whether any of the values read at a depth is one."""
        with self.changed:
            self._settle()
            return level in self._values and bool(np.isfinite(self._values[level]).any())

    def plots(self, want):
        """The plots the cell can have (keys of PLOTS), given what a click found: none if it has only one value."""
        look = self.look(want)
        if look is None:
            return []
        many = seasonal = False
        if self.about["timed"]:
            steps = self.steps(want.first, want.last)
            many, seasonal = len(steps.files) > 1, steps.times.seasonal() if len(steps.files) else False
            if self.pending():
                many = many or len(self.paths) > 1
                seasonal = seasonal or self._will_be_seasonal()

        def possible(plot):
            if not (look.here if plot.depths == "one" else look.deep or (look.later and plot.times == "all")):
                return False
            return look.now if plot.times == "one" else many and (seasonal or not plot.yearly)

        return [kind for kind, plot in PLOTS.items() if possible(plot)]

    def read_ends(self):
        """While the times are still being read, those of the second file and the last: how long the files go on for,
        and how often they are."""
        for file in sorted({min(1, len(self.paths) - 1), len(self.paths) - 1}):
            path = self.paths[file]
            if path not in self.times and not any(step[1] == file for step in self.catalogue.streams[self.stream]["steps"]):
                with LOCK:
                    times = viewer_times.file_times(path)
                if not times.get("error"):
                    self.times[path] = times

    def _will_be_seasonal(self):
        """Whether the times will be seasonal (Times.seasonal), from those of the first files and the last."""
        times = self.steps().times
        if len(times) < 2 or len(np.unique(times.months)) < 2:
            return False
        year = 360 * 86_400_000.0
        return bool(times.at[-1] - times.at[0] >= year and np.diff(times.at).min() < year / 2)

    # ---- the depths ----

    def find_depths(self, want, here, read=None):
        """Find the depths with data: at a time with some, the run of them round one that has it, found by halving
        (about 8 of 75 are read), then at a few other times, as the depths of a cell can change. Once they are known, those
        at the ends are looked at for the time wanted. Then how deep they are, where NEMO's cells say it: a level with data
        but no cell (values that are not marked as missing below the sea bed) is left out. here: the _Here to read them
        with. read: what reads the thickness of the cells (see Job.read; by default, this process)."""
        if self.column is not None:
            self.column.load()
        if self.depths_found(want):
            return
        look = self.look(want) if self.depths is None else None
        if look is None and self.depths is None:
            return
        last = self.about["levels"] - 1
        found = look and (look.later or look.place)

        def edge(end):
            file, row, level = found
            if here.has(file, row, end):
                return end
            inside, outside = level, end
            while abs(outside - inside) > 1:
                middle = (inside + outside) // 2
                inside, outside = (middle, outside) if here.has(file, row, middle) else (inside, middle)
            return inside

        low, high = self.depths or (edge(0), edge(last))
        times = [want.at] if self.depths else [want.at, *self._spread(want, DEPTH_TIMES)]
        if self.reached is not None and not self.depths:
            times.append(self.reached.deepest)
        for time_of in times:
            while low > 0 and here.has(*time_of, low - 1):
                low -= 1
            while high < last and here.has(*time_of, high + 1):
                high += 1
        if self.cells is not None:
            self.cells.find(want, (low, high), read or read_here)
            low, high = self.cells.within(low, high)
        with self.changed:
            self.depths = low, high
            self._ends_at.update(times)
            self.version += 1
            self.changed.notify_all()

    def depths_found(self, want):
        """Whether the depths with data are known, as far as a plot needs them: those of one time are of its time."""
        if self.depths is None or (want.plot.times == "one" and want.at not in self._ends_at):
            return False
        return self.cells is None or self.cells.found(want)

    def gaps(self, state):
        """Whether there may be data past the depths found (find_depths) for a plot of every depth. A model's go from the
        surface to the sea bed, but a mean of observations can have gaps, and values below them that halving did not find.
        They are looked for where that is quick (PAST_BYTES), and wherever the plot has a gap in it."""
        want = state.want
        if self.cells is not None or state.levels is None or want is None or want.plot.depths != "all":
            return False
        low, high = self.depths or (0, 0)
        past = [low, self.about["levels"] - 1 - high]
        if not any(past) or self._gap_time(want) in self._past_gaps:
            return False
        blocks = sum(-(-count // self._level_block) for count in past)
        if self._block_bytes is not None and blocks * self._block_bytes <= PAST_BYTES:
            return True
        has = np.isfinite(state.values)
        above = np.logical_or.accumulate(has, axis=1)
        below = np.logical_or.accumulate(has[:, ::-1], axis=1)[:, ::-1]
        return bool((above & below & ~has).any())

    def _gap_time(self, want):
        """The time that the depths past a gap are looked for at: that of a plot of one, or one with data."""
        look = self.look(want) if want.plot.times == "all" else None
        return look.place[:2] if look else want.at

    def past_gaps(self, want, here):
        """Take the depths with data to the first and the last of all that have some."""
        place = self._gap_time(want)
        low, high = self.depths
        low = next((level for level in range(low) if here.has(*place, level)), low)
        high = next((level for level in range(self.about["levels"] - 1, high, -1) if here.has(*place, level)), high)
        with self.changed:
            self.depths = low, high
            self._past_gaps.add(place)
            self.version += 1
            self.changed.notify_all()

    def read_profile(self, want, here):
        """Read what is left of the profile at a time in this process, if that is quick: a process of its own takes longer
        to start than most take to read."""
        if self.depths is None:
            return
        with self.changed:
            levels = self.levels(want)
            left = [level for level, had in zip(levels, self.state(want).had[0]) if not had]
        if left and len(self._parts(np.array(left))) == 1:
            here.read(*want.at, left)

    def span(self):
        """The least and most of all that has been read of the cell, and the least above 0 (None: nothing has)."""
        with self.changed:
            self._settle()
            values = [column[np.isfinite(column)] for column in self._values.values()]
        values = np.concatenate(values) if values else np.empty(0)
        if not len(values):
            return None
        above = values[values > 0]
        return float(values.min()), float(values.max()), float(above.min()) if len(above) else None

    def first_depths(self):
        """The depth a plot of some starts with: the surface, or the level with data nearest it."""
        low, high = self.depths
        return (int(min(max(self.about.get("surface_level") or 0, low), high)),)

    def levels(self, want):
        """The depths a plot is of, or None until the depths with data have been looked for."""
        depths = want.plot.depths
        if depths == "one":
            return [want.level]
        if depths == "some" and want.depths:
            return sorted(want.depths)
        if self.depths is None:
            return None
        if depths == "some":
            return list(self.first_depths())
        return list(range(self.depths[0], self.depths[1] + 1))

    # ---- how far a plot has got, and what is left of it ----

    def state(self, want):
        """How far the reading of a plot has got (State)."""
        with self.changed:
            self._settle()
            levels = self.levels(want)
            one = want.plot.times == "one"
            if one:
                steps = Steps(*(np.array([index]) for index in want.at), None)
            else:
                steps = self.steps(want.first, want.last)
            values, had = self._table(steps.files, steps.rows, levels or [])
            # a file that cannot be read is not waited for
            had |= self._nothing(steps.files, levels or [])
            waiting = np.zeros(0, dtype="int64")
            # (steps with no dates are known once every file's are)
            if not one and self.pending() and self.spec["time_name"]:
                # the files whose times are not known yet
                known = np.array([path in self.times for path in self.paths])
                known[steps.files] = True
                known[list(self.failed)] = True
                waiting = np.flatnonzero(~known)
            state = State(want, levels, steps, values, had, waiting, len(self.paths), self.version)
            if self.column is None and self.cells is None:
                return state
            return state._replace(about=self._about(want, steps, state.complete()))

    def spec_for(self, want):
        """The spec to read a plot with (see viewer_point_read): with the thickness of NEMO's top cell, if it is of every depth
        at every time, whose depths are the average over them."""
        if self.cells is None or want.plot.times == "one" or want.plot.depths != "all":
            return self.spec
        return dict(self.spec, beside=self.cells.beside())

    def lacking(self, files, rows, levels, wanted=None):
        """The State of what is still to be read of these times and depths (wanted: which of them, an array of times by depths;
        None: all), or None if nothing is. Called holding changed, the answers settled."""
        values, had = self._table(files, rows, levels)
        had |= self._nothing(files, levels)
        if wanted is not None:
            had |= ~wanted
        steps = Steps(files, rows, None)
        state = State(None, list(levels), steps, values, had, np.zeros(0, dtype="int64"), len(self.paths), self.version)
        return None if state.complete() else state

    def request(self, state):
        """What is left to read of a plot, as the files of a viewer_point_read request: in the order of the times,
        or, while some of them are not known, of the files' names."""
        levels = np.array(state.levels, dtype="int64")
        parts = self._parts(levels)
        entries = []
        left = np.flatnonzero(~state.had.all(axis=1))
        files, rows, lacks = state.steps.files[left], state.steps.rows[left], ~state.had[left]
        # where each file comes: by its number, or where its first time is
        rank = np.arange(len(self.paths))
        if not len(state.waiting):
            rank = np.full(len(self.paths), len(state.had) + 1)
            np.minimum.at(rank, files, left)
        order = np.lexsort((rows, rank[files]))
        files, rows, lacks = files[order], rows[order], lacks[order]
        # the times next to each other in a file that lack the same depths are read together, unless a part of them
        # is as much as is read at a time
        same = (np.diff(files) == 0) & (np.diff(rows) == 1) & (lacks[1:] == lacks[:-1]).all(axis=1)
        if len(parts) > 1:
            same &= rows[1:] // self._row_block == rows[:-1] // self._row_block
        starts = np.flatnonzero(np.r_[True, ~same]) if len(files) else np.zeros(0, dtype="int64")
        for start, stop in zip(starts, np.r_[starts[1:], len(files)]):
            for part in parts:
                wanted = [int(level) for level in levels[lacks[start]] if level in part]
                if wanted:
                    entries.append((rank[files[start]], int(files[start]), int(rows[start]), int(rows[stop - 1]) + 1, wanted))
        for file in state.waiting:
            entries += [(rank[file], int(file), 0, None, sorted(part)) for part in parts]
        entries.sort(key=lambda entry: entry[0])
        return [
            {"file": file, "path": self.paths[file], "start": start, "stop": stop, "levels": wanted}
            for _, file, start, stop, wanted in entries
        ]

    def sent(self, request):
        """The entries of a request as viewer_point_read has them: each by the file's own places and levels."""
        if self.reached is None:
            return request
        return [
            dict(entry, axes=self.reached.axes[entry["file"]], levels=self.own_levels(entry["file"], entry["levels"]))
            for entry in request
        ]

    def _parts(self, levels):
        """The depths to read, in as many parts as keep the reading of one to about PART_SECONDS, each of whole blocks."""
        size = max(1, int(PART_SECONDS / self._seconds)) * self._level_block
        parts = {}
        for level in levels.tolist():
            parts.setdefault(level // size, set()).add(level)
        return list(parts.values())

    def give_up(self, request):
        """Say of the files of a request that has ended which were not answered for, as the reading of them died."""
        with self.changed:
            self._settle()
            # (there can be thousands, but few of other depths than the rest)
            alike = {}
            for entry in request:
                alike.setdefault(tuple(entry["levels"]), []).append(entry)
            for levels, entries in alike.items():
                files, starts = (np.array([entry[key] for entry in entries], dtype="int64") for key in ("file", "start"))
                for at in np.flatnonzero(~self._table(files, starts, levels)[1].all(axis=1)):
                    file = entries[at]["file"]
                    # (one whose times were asked for, and came, has none)
                    if entries[at]["stop"] is not None or self.paths[file] not in self.times:
                        self.failed.setdefault(file, "It could not be read.")
            self.version += 1
            self.changed.notify_all()


class _Here:
    """The reading of a few values of a cell in this process, at once: the file read last is kept open."""

    def __init__(self, data):
        self.data = data
        self.file = self.cell = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with LOCK:
            self._close()

    def _close(self):
        if self.cell is not None:
            self.cell.close()
        self.file = self.cell = None

    def has(self, file, row, level):
        """Whether there is a value at a time and depth."""
        value = self.data.value(file, row, level)
        if value is None:
            self.read(file, row, [level])
            value = self.data.value(file, row, level)
        return value is not None and bool(np.isfinite(value))

    def read(self, file, row, levels):
        """Read a time at some depths, and the times in the same block."""
        self.data.add(self._read(file, row, levels))

    def _read(self, file, row, levels):
        data = self.data
        with LOCK:
            try:
                if self.file != file:
                    self._close()
                    self.cell = viewer_point_read.Cell(data.paths[file], data.file_spec(file))
                    self.file = file
                began = time.perf_counter()
                block = self.cell.rows_a_block()
                start = row // block * block
                answer = self.cell.read(start, start + block, data.own_levels(file, levels))
                data._seconds = min(data._seconds, max(time.perf_counter() - began, 1e-9) / len(levels))
                data._row_block, data._level_block = block, self.cell.levels_a_block()
                data._block_bytes = self.cell.block_bytes()
                return {"file": file, **answer}
            except Exception as error:  # noqa: BLE001 - told of, as the other files' are
                return {"file": file, "error": str(error) or type(error).__name__}


def read_here(data, state):
    """Read what a State lacks in this process."""
    with _Here(data) as here:
        for entry in data.request(state):
            for row in range(entry["start"], entry["stop"]):
                left = [level for level in entry["levels"] if data.value(entry["file"], row, level) is None]
                if left:
                    here.read(entry["file"], row, left)


class State(NamedTuple):
    """How far the reading of a plot has got: the plot, its depths (None: not known yet), its Steps, the values and
    whether each has been read (times by depths), the files whose times are not known yet, how
    many files there are, the version of the data, and, for the levels of FVCOM, ROMS and NEMO, what is known of the variable
    with the depths they are at (None: as CellData.about has it)."""

    want: Want
    levels: list
    steps: Steps
    values: np.ndarray
    had: np.ndarray
    waiting: np.ndarray
    files: int
    version: int
    about: dict = None

    def complete(self):
        return self.levels is not None and bool(self.had.all()) and not len(self.waiting)

    def drawn(self):
        """The values to draw: of each depth, those from the first time on as far as the reading of it has got (NaN
        from there), so that a plot grows with time and has no holes that are filled in later."""
        had = self.had
        if len(self.waiting):
            # not past the first file still to come: until the times are known, the files are in the order of their names
            had = had & (self.steps.files < self.waiting[0])[:, None]
        return np.where(np.logical_and.accumulate(had, axis=0), self.values, np.nan)

    def progress(self):
        """{"done", "total", "unit"}: how many of the files (or the times of the one file, or the depths) are in, and
        "share", how much of all there is to read is."""
        if self.levels is None:
            return {"done": 0, "total": 0, "unit": "", "share": 0.0}
        done = self.had.all(axis=1)
        if self.want.plot.times == "one":
            count, total, unit = int(self.had.sum()), self.had.size, "depth"
            share = count / total
        else:
            files = np.unique(self.steps.files)
            unread = np.unique(self.steps.files[~done])
            waiting = len(self.waiting)
            count, total, unit = len(files) - len(unread), len(files) + waiting, "file"
            share = float(self.had.mean()) if self.had.size else 1.0
            if waiting:
                share *= len(files) / total
            elif total == 1:
                count, total, unit = int(done.sum()), len(done), "time"
        return {"done": count, "total": total, "unit": unit, "share": 1.0 if self.complete() else min(share, 0.999)}


# ---- the reading of a plot ----

class Job:
    """The reading of what a plot lacks, in a thread, until there is nothing left to read, or it is cancelled."""

    def __init__(self, data, want):
        self.data = data
        self.want = want
        self.error = None
        self.over = False
        self.asked = time.monotonic()
        self.reading = CellReading()
        self.thread = threading.Thread(target=self._run, name="oceanval-viewer-point", daemon=True)
        self.thread.start()

    def covers(self, data, want):
        """Whether this is the reading of the values that a plot is of."""
        return data is self.data and self._needs(want) == self._needs(self.want)

    def _needs(self, want):
        if want.plot.times == "one":
            return "one time", want.at
        depths = {"one": want.level, "some": want.depths, "all": "all"}[want.plot.depths]
        return depths, want.first, want.last

    def cancel(self):
        self.reading.cancel()

    def _read(self, data, state, spec):
        """Read what a State of some data lacks in a process of its own, telling of it as it comes."""
        request = data.request(state)
        asked = {"spec": spec, "files": data.sent(request), "workers": self.reading.workers}
        with contextlib.closing(self.reading.answers(asked)) as answers:
            for answer in answers:
                data.add(answer)
                if data is not self.data:
                    # (what is drawn depends on it too)
                    self.data.touch()
                if time.monotonic() - self.asked > FORGOTTEN:
                    self.cancel()
        if not self.reading.cancelled:
            data.give_up(request)

    def read(self, data, state):
        """Read what a State of the thickness of the cells lacks: here if that is quick, as read_profile does."""
        if len(state.had) > 1 or state.had.all(axis=1).any():
            quick = int((~state.had).sum()) * data._seconds < PART_SECONDS
        else:
            # (one level of it says how long the others take)
            first = state.had.copy()
            first[0, 1:] = True
            read_here(data, state._replace(had=first))
            quick = int((~state.had).sum()) * data._seconds < PART_SECONDS
        if quick:
            read_here(data, state)
        elif not self.reading.cancelled:
            self._read(data, state, data.spec)

    def _run(self):
        data = self.data
        try:
            if not data.looked:
                # (the click's was let go of: this also tells how long the cell takes to read)
                data.look(self.want)
            if data.column is not None:
                data.column.load()
            one = self.want.plot.times == "one"
            if one or data.levels(self.want) is None:
                with _Here(data) as here:
                    data.find_depths(self.want, here, self.read)
                    if one:
                        data.read_profile(self.want, here)
            while not self.reading.cancelled:
                state = data.state(self.want)
                if state.levels is None or state.complete():
                    # (the depths there are to choose from do not keep a plot of one waiting)
                    with _Here(data) as here:
                        data.find_depths(self.want, here, self.read)
                        if data.gaps(state):
                            data.past_gaps(self.want, here)
                            continue
                    # (the thickness of NEMO's cells, where it was not read with the values)
                    left = data.cells.left(self.want) if data.cells is not None and data.depths is not None else None
                    if left is not None:
                        self._read(*left, left[0].spec)
                    return
                self._read(data, state, data.spec_for(self.want))
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            self.error = f"{type(error).__name__}: {error}"
        finally:
            with data.changed:
                self.over = True
                data.changed.notify_all()


class Points:
    """What a panel of the viewer keeps for the clicks on its map: which cell is where on the maps drawn last, the
    data of the cells clicked last (as many as cells_kept), and the reading of the plot each page (a browser tab) is
    showing."""

    def __init__(self, cells_kept=CELLS_KEPT):
        self._cells_kept = cells_kept
        self._lock = threading.Lock()
        self._numbers = itertools.count(1)
        self._drawn = OrderedDict()
        # the values of the linked maps drawn last (see viewer_linked), by the same numbers
        self._values = OrderedDict()
        self._cells = OrderedDict()
        self._jobs = {}

    def drew(self, cells, values=None):
        """Keep the viewer_cells of a map, and its values (a DataArray) if they are given: returns the number the page
        names the map by."""
        with self._lock:
            number = next(self._numbers)
            self._drawn[number] = cells
            while len(self._drawn) > MAPS_KEPT:
                self._drawn.popitem(last=False)
            if values is not None:
                self._values[number] = values
                while len(self._values) > VALUES_KEPT:
                    self._values.popitem(last=False)
        return number

    def value_at(self, number, x, y):
        """The value of a map drawn, whose values were kept, at x and y of it: None where it has none, or if they are no
        longer kept."""
        with self._lock:
            cells, values = self._drawn.get(number), self._values.get(number)
        cell = None if cells is None or values is None else cells.at(x, y)
        if cell is None:
            return None
        value = float(values.isel({dim: at for dim, at in cell.items() if dim in values.dims}).values)
        return value if np.isfinite(value) else None

    def cells_of(self, number):
        """The viewer_cells of a map drawn, or None if they are no longer kept."""
        with self._lock:
            return self._drawn.get(number)

    def data(self, catalogue, stream, names, cell, missing):
        """The CellData of a cell ({dimension: index}), made the first time."""
        key = json.dumps([int(stream), list(names), sorted(cell.items()), list(missing)])
        with self._lock:
            found = self._cells.pop(key, None)
            if found is None or found.catalogue is not catalogue:
                found = CellData(catalogue, stream, names, cell, missing)
            self._cells[key] = found
            while len(self._cells) > self._cells_kept:
                self._cells.popitem(last=False)
        return found

    def follow(self, page, data, want, wait=True):
        """The State of the plot a page shows, its reading started if there is anything left to read of it, once it is
        all in or a moment has passed (wait: else at once): (state, whether it is all there will be, what went wrong). What
        the page showed before is no longer read."""
        with self._lock:
            job = self._jobs.get(page)
            if job is not None and not job.covers(data, want):
                job.cancel()
                del self._jobs[page]
                job = None
        # (whether the depths are all known is asked before the state is made: the last of them can come in between, and a
        # state made without it is not all there will be)
        found = data.depths_found(want)
        state = data.state(want)
        if state.complete() and found and not data.gaps(state):
            return state, True, None
        with self._lock:
            if job is None:
                job = self._jobs[page] = Job(data, want)
            job.asked = time.monotonic()
        with data.changed:
            over = data.changed.wait_for(lambda: job.over, NEWS if wait else 0)
        found = data.depths_found(want)
        state = data.state(want)
        return state, over or (state.complete() and found and not data.gaps(state)), job.error

    def close(self, page=None):
        """Stop the reading of the plot a page shows (None: every page's, and let go of everything)."""
        with self._lock:
            jobs = list(self._jobs.values()) if page is None else [self._jobs[page]] if page in self._jobs else []
            if page is None:
                self._jobs.clear()
                self._drawn.clear()
                self._values.clear()
                self._cells.clear()
            else:
                self._jobs.pop(page, None)
        for job in jobs:
            job.cancel()


def follow_all(asked):
    """The reading of a plot of several cells at once. asked: {key: (the Points it is kept in, the page, the CellData, the
    Want)}. Returns ({key: State}, how far it has got, as the page is told of it: "complete", "seen", "error", and "done",
    "total", "unit" and "share" as State.progress has them, of them all)."""
    # (each is started before any is waited for)
    for points, page, data, want in asked.values():
        points.follow(page, data, want, wait=False)
    followed = {key: points.follow(page, data, want) for key, (points, page, data, want) in asked.items()}
    states = {key: state for key, (state, _, _) in followed.items()}
    progress = [state.progress() for state in states.values()]
    return states, {
        "complete": all(over for _, over, _ in followed.values()),
        "seen": " ".join(str(state.version) for state in states.values()),
        "error": next((error for _, _, error in followed.values() if error), None),
        "unit": next((one["unit"] for one in progress if one["unit"]), ""),
        "done": sum(one["done"] for one in progress), "total": sum(one["total"] for one in progress),
        "share": sum(one["share"] for one in progress) / len(progress),
    }
