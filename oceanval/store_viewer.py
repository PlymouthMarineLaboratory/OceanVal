"""View the observational datastore: the oceanval window's maps of it, which oceanval.app.App takes on:
the observations the data store holds, straight from its files.

The page with the two tiles (App.view "datastore") says what is held (see
oceanval.store_view). Each tile has a view of its own:

    "store_maps"      a gridded dataset (StoredGrid): its map at one time and
                      depth, and a click's plots of a place
    "store_points"    a point dataset (stored_points): the map of point
                      matchups (oceanval.matchup_map), of the observations alone

What draws an existing validation (oceanval.matchup_viewer) draws these too. A
dataset is named by its variable and recipe, as "nitrate/woa23" (and by its
decade, where it has several: "temperature/woa23/2005-2014"), never by a path:
the files are those data_store.pieces gives of the folder in the settings. They
are only read: nothing in the store is written, locked or removed.

The files of one gridded dataset need not cover the same area or depths, as
expanding the store widens only the years asked for. So files that do are read
together, as one file type (Part), and a time is a list of the places it can be
read from, the widest first. Every map is in the frame of all the areas together,
and a place is found in each Part by its longitude and latitude: its time series
has a gap at a time that does not cover it.
"""

import itertools
import json
import threading
from collections import OrderedDict
from typing import NamedTuple

import numpy as np

from oceanval import data_store, figure_labels, skill, store_expand, store_view, viewer_catalogue, viewer_point
from oceanval.matchup_viewer import (
    KINDS, MONTHS, NOTHING, SAME_PLACE, SCALE_TIMES, answer, answered_of, cell_clicked, depths_asked, limits, no_scale,
    time_words, years_asked,
)
from oceanval.netcdf_lock import LOCK
from oceanval.viewer_linked import _ends, _number

# the page with a tile for each kind, and the view of each
MENU = "datastore"
VIEWS = {"gridded": "store_maps", "point": "store_points"}
# the gridded datasets kept open: the one shown, and that looked at just before it
KEPT = 2
# the colour scale kept for all times is made from fewer of them where each is of more cells than this
SCALE_CELLS = 5_000_000
# the depths a point dataset's map starts with: from the surface, with no limit below (the user's choice, 2026-12-27)
ALL_DEPTHS = 0.0, None
# OISST's land-sea mask, which the store has once a matchup has needed it: its variable
SEA_MASK = "lsmask"
OPEN_WATER = "Open water has no value in OISST's files. A validation takes it as 0, once OceanVal has downloaded OISST's land-sea mask."


def units_of(row):
    """A dataset's units as the page writes them ("" for none)."""
    return row["display_units"] if row["display_units"] != "dimensionless" and figure_labels.units(row["units"]) else ""


# ---- a gridded dataset ----


class SeaIce(NamedTuple):
    """What a matchup does to sea-ice concentrations (oceanval.sea_ice), for what is shown of them: the highest there can
    be (None: any), and the longitudes, latitudes and values (1 sea, 0 land) of the mask that says where an empty cell is
    open water (None: none is filled)."""

    highest: float = None
    mask: tuple = None

    def at_sea(self, lon, lat):
        """Whether each of lat by lon is sea, by the mask's nearest cell."""
        lons, lats, sea = self.mask
        across = np.abs((lons[:, None] - np.atleast_1d(lon) + 180) % 360 - 180).argmin(axis=0)
        up = np.abs(lats[:, None] - np.atleast_1d(lat)).argmin(axis=0)
        return sea[np.ix_(up, across)] > 0.5


def _sea_mask(held):
    """OISST's land-sea mask as SeaIce has it, or None if the store does not have it."""
    path = next((p["path"] for p in held if p["dataset"] == "oisst" and p["variable"] == SEA_MASK and p["path"]), None)
    if path is None:
        return None
    try:
        with LOCK, viewer_catalogue.open_dataset(path) as ds:
            names = {str(name).lower(): name for name in ds.variables}
            lon, lat = (np.asarray(ds[names[key]].values, dtype="float64") for key in ("lon", "lat"))
            return lon, lat, np.asarray(ds[SEA_MASK].squeeze().values, dtype="float64")
    except Exception:  # noqa: BLE001 - open water is left empty, and the page says so
        return None


class StoreCatalogue(viewer_catalogue.Catalogue):
    """The files of a stored dataset, its sea ice as a matchup has it."""

    def __init__(self, *given):
        super().__init__(*given)
        # what is done to it (SeaIce; None: nothing), and whether each cell looked at is sea
        self.sea_ice = None
        self._sea = {}

    def put_right(self, stream, values, cell=None):
        ice = self.sea_ice
        if ice is None:
            return values
        (name, about), = self.streams[int(stream)]["variables"].items()
        if ice.mask is not None and cell is None:
            lon, lat = values[about["lon"]], values[about["lat"]]
            sea = ice.at_sea(lon.values, lat.values)
            values = values.where(values.notnull() | ~values.copy(data=sea if values.dims[0] == lat.dims[0] else sea.T), 0)
        elif ice.mask is not None:
            where = int(stream), tuple(sorted(cell.items()))
            if where not in self._sea:
                self._sea[where] = bool(ice.at_sea(*self.position(stream, [name], cell))[0, 0])
            if self._sea[where]:
                values = np.where(np.isnan(values), 0, values)
        if ice.highest is not None:
            values = values.clip(max=ice.highest) if cell is None else np.minimum(values, ice.highest)
        return values


class Part(NamedTuple):
    """The files of a dataset that are on one grid: the area asked for of them (west, east, south, north), their file type
    in the catalogue, and which of its levels each of the dataset's is ({number: number}; see StoredGrid.levels)."""

    box: tuple
    stream: int
    levels: dict


class Time(NamedTuple):
    """A time of a dataset: its text, and where it can be read, the widest area first: [(Part, step of its file type)]."""

    text: str
    at: list


class StoredGrid:
    """A gridded dataset of the store, open. row is that of app.BUILTIN_DATASETS, held the store's pieces, and period the
    decade wanted of a dataset that has several (None: the last held). Raises ValueError, in words for the user, if there is
    nothing to show."""

    def __init__(self, row, held, root, period=None):
        name, recipe = row["name"], row["recipe"]
        self.row = row
        self.found = found = store_view.recipe_of(name, recipe)
        self.variable = found["obs_variable"]
        self.climatology = bool(found.get("climatology"))
        self.units, self.name = units_of(row), figure_labels.name(name)
        pieces = [piece for piece in store_view.pieces_of(row, held) if piece["path"]]
        self.what, periods = store_view.periods(name, recipe)
        self.decades = []
        if self.what == "Decades":
            urls = {decade: {url for url, _ in units} for decade, units in periods}
            self.decades = [decade for decade in urls if any(piece["url"] in urls[decade] for piece in pieces)]
            if period not in self.decades and self.decades:
                period = self.decades[-1]
            pieces = [piece for piece in pieces if piece["url"] in urls.get(period, ())]
        self.period = period
        if not pieces:
            raise ValueError("Nothing of this dataset is in the data store.")
        self.paths = [piece["path"] for piece in pieces]
        self._read(pieces, root)
        self._sea_ice(held)
        self._levels()
        self._times()
        self._frame()
        # the cells clicked, of every part at once, and which cell is where on the maps drawn last
        self.points = viewer_point.Points(cells_kept=6 * len(self.parts))
        self.number = "observation"
        self.missing = []
        self._scales = {}

    @property
    def key(self):
        parts = [self.row["name"], self.row["recipe"]]
        return "/".join(parts + (["{}-{}".format(*self.period)] if self.period else []))

    # ---- what is in the files ----

    def _read(self, pieces, root):
        """The catalogue of the pieces, a file type for each area and set of levels there are, and the parts."""
        order = {url: number for number, url in enumerate(dict.fromkeys(
            url for _, units in store_view.periods(self.row["name"], self.row["recipe"])[1] for url, _ in units
        ))}
        pieces = sorted(pieces, key=lambda p: (p.get("year") or 0, order.get(p["url"], len(order))))
        alike = OrderedDict()
        for piece in pieces:
            alike.setdefault((tuple(piece["box"]), piece.get("levels")), []).append(piece["path"])
        read = viewer_catalogue._read_times(self.paths, lambda done: None, lambda: False)
        streams, boxes, problem = [], [], None
        for (box, _), paths in alike.items():
            made = viewer_catalogue._streams(self.variable, paths, read)
            mine = next((stream for stream in made if self.variable in stream["variables"]), None)
            if mine is None:
                problem = problem or next((stream["error"] for stream in made if stream["error"]), None)
                continue
            # (a file can have others, such as GLODAP's errors)
            about = dict(mine["variables"][self.variable], units=self.units, long_name=self.name)
            streams.append(dict(mine, id=len(streams), variables={self.variable: about}))
            boxes.append(box)
        if not streams:
            raise ValueError(problem or f"The files of this dataset have no {self.variable}.")
        self.catalogue = StoreCatalogue(root, 0, streams, read)
        self.parts = [Part(box, number, {}) for number, box in enumerate(boxes)]

    def about_of(self, part):
        return self.catalogue.streams[part.stream]["variables"][self.variable]

    def _sea_ice(self, held):
        mask = _sea_mask(held) if self.found.get("obs_open_water") else None
        self.water_is_empty = bool(self.found.get("obs_open_water")) and mask is None
        if mask is not None or self.found.get("obs_max") is not None:
            self.catalogue.sea_ice = SeaIce(self.found.get("obs_max"), mask)

    def _levels(self):
        """The dataset's levels, which are those of the part with the most, and which of each part's they are."""
        if self.row["recipe"] == "glodap":
            from oceanval import glodap

            for part in self.parts:
                about = self.about_of(part)
                if about["vertical"]:
                    # (they are only numbered in the file's own axis)
                    about.update(
                        level_values=glodap.mapped_depths(self.catalogue.streams[part.stream]["files"][0]), level_units="m",
                        level_positive="down", level_labels=None, surface_level=0,
                    )
        for part in self.parts:
            about = self.about_of(part)
            if about["level_units"] in ("meters", "metres"):
                about["level_units"] = "m"
        self.fullest = max(self.parts, key=lambda part: self.about_of(part)["levels"])
        self.about = about = self.about_of(self.fullest)
        many = bool(about["vertical"]) and about["levels"] > 1
        self.order = viewer_point.from_surface(about, range(about["levels"])) if many else [0]
        for part in self.parts:
            own = self.about_of(part)
            if own["levels"] == about["levels"]:
                part.levels.update({level: level for level in range(about["levels"])})
            elif own["levels"] > 1:
                at = {round(float(value), 3): level for level, value in enumerate(own["level_values"])}
                part.levels.update({
                    level: at[round(float(value), 3)] for level, value in enumerate(about["level_values"])
                    if round(float(value), 3) in at
                })
            else:
                # the surface alone
                part.levels[self.order[0]] = 0

    def _times(self):
        """The dataset's times, in order, each with where it can be read."""
        widest = sorted(self.parts, key=lambda part: -data_store.area_fraction(part.box))
        found = {}
        for part in widest:
            record = self.catalogue.streams[part.stream]
            for step, text in enumerate(record["times"]):
                # a climatology's months are the same whatever year its files give them
                same = step if not record["has_times"] else text[5:7] if self.climatology else text[:10]
                found.setdefault(same, Time(text, [])).at.append((part, step))
        dated = all(self.catalogue.streams[part.stream]["has_times"] for part in self.parts)
        self.times = [found[same] for same in sorted(found)]
        texts = [time.text for time in self.times]
        self.calendar = self.catalogue.streams[self.parts[0].stream]["calendar"]
        self.undated = None if dated else self.catalogue.streams[self.parts[0].stream]["undated"]
        if not dated:
            self.words = ["Mean over time"] if len(texts) == 1 else texts
        elif self.climatology and len(texts) == 1 and self.what is not None:
            # (one month of the twelve is held)
            self.words = [MONTHS[int(texts[0][5:7]) - 1]]
        else:
            self.words = time_words(texts, viewer_catalogue.resolution(texts), self.climatology)

    def _frame(self):
        """The longitude the maps are about, and the area of all of them together (west, east, south, north), to the edges
        of their cells: None where they are all of one area, whose maps are in the frame of their own."""
        box = data_store.union(*(part.box for part in self.parts))
        self.centre = (box[0] + box[1]) / 2
        self.frame = None
        if len({part.box for part in self.parts}) < 2:
            return
        ends = []
        for part in self.parts:
            about, sides = self.about_of(part), []
            with LOCK:
                variables = self.catalogue._dataset(self.catalogue.streams[part.stream]["files"][0]).variables
                places = [np.asarray(variables[about[key]].values, dtype="float64") for key in ("lon", "lat")]
            for values in places:
                half = np.abs(np.diff(values)).max() / 2 if values.size > 1 else 0.5
                sides += [values.min() - half, values.max() + half]
            turn = 360 * round((self.centre - (sides[0] + sides[1]) / 2) / 360)
            whole = sides[1] - sides[0] > 359
            ends.append([self.centre - 180, self.centre + 180] if whole else [sides[0] + turn, sides[1] + turn])
            ends[-1] += [max(sides[2], -90), min(sides[3], 90)]
        self.frame = [float(value) for value in data_store.union(*ends)]

    def levels(self):
        """The depths there are to choose from, from the surface down."""
        if len(self.order) == 1:
            depths = self.found.get("depth_mean")
            return [{"level": self.order[0], "text": f"Mean of {depths[0]:g} to {depths[1]:g} m" if depths else "Surface"}]
        texts = [(level, viewer_point.depth_text(self.about, level)) for level in self.order]
        return [
            {"level": level, "text": "Surface" if number == 0 and float(self.about["level_values"][level]) == 0 else text}
            for number, (level, text) in enumerate(texts)
        ]

    def state(self):
        """What the page needs to show it."""
        about = "Climatology." if self.climatology else ""
        return {
            "ok": True, "key": self.key, "name": self.name, "units": self.units, "source": self.row["dataset"],
            "times": self.words, "levels": self.levels(), "about": about, "log": skill.is_log(self.row["name"]),
            "decades": [
                {"key": f"{self.row['name']}/{self.row['recipe']}/{first}-{last}", "text": f"{first}–{last}"}
                for first, last in self.decades
            ],
        }

    # ---- the maps ----

    def _step(self, step):
        return min(max(int(step), 0), len(self.times) - 1)

    def at(self, step, level):
        """Where a time and depth of the page's are read: (the part, the step and level of its file type)."""
        step, level = self._step(step), int(level)
        for part, own in self.times[step].at:
            if level in part.levels:
                return part, own, part.levels[level]
        raise ValueError(f"Only the surface is in the data store for {self.words[step]}.")

    def said_of(self, step, level):
        """What the page says of a map: where it is, if they are not all of one area, and that open water is empty."""
        notes = []
        part, _, _ = self.at(step, level)
        if self.frame is not None:
            # (the area of the file itself, as the page's list of them has it)
            area = store_view._box_of_file(self.catalogue.streams[part.stream]["files"][0], "gridded") or part.box
            notes.append(
                f"{self.words[self._step(step)]} is held for {store_view.extent_text([area])}. "
                "The area held is not the same at every time."
            )
        if self.water_is_empty:
            notes.append(OPEN_WATER)
        return notes

    def scale(self, level, log):
        """The limits of the colours at a depth over the dataset's times, or None if there is nothing."""
        level = int(level)
        if level not in self._scales:
            steps = [step for step, time in enumerate(self.times) if any(level in part.levels for part, _ in time.at)]
            cells = int(np.prod([size for dim, size in zip(self.about["dims"], self.about["shape"]) if dim in self.about["horizontal"]]))
            most = max(4, min(SCALE_TIMES, SCALE_TIMES * SCALE_CELLS // max(cells, 1)))
            ends = []
            for number in np.unique(np.linspace(0, len(steps) - 1, min(len(steps), most)).round().astype(int)) if steps else ():
                part, own, depth = self.at(steps[number], level)
                ends += _ends(self.catalogue.field(part.stream, [self.variable], own, depth)[0].values)
            self._scales[level] = ends
        return limits(self._scales[level], log)

    # ---- a click ----

    def cells(self, part, cell):
        """Where a cell of a part's grid is in each of the parts: {file type: cell}, without those that do not cover it."""
        place = self.catalogue.position(part.stream, [self.variable], cell)
        found = {part.stream: cell}
        for other in self.parts:
            if other is not part:
                beside = self.catalogue.nearest(other.stream, [self.variable], *place, SAME_PLACE)
                if beside is not None:
                    found[other.stream] = beside
        return found

    def data(self, part, cells):
        return self.points.data(self.catalogue, part.stream, [self.variable], cells[part.stream], [])

    def _read_from(self, cells, level=None):
        """Where each time is read at a place, whose cells are cells, at a level (None: at every depth): (the part, its
        step) of each, or None where nothing held covers the place."""
        return [
            next((
                (part, step) for part, step in time.at
                if part.stream in cells and (len(part.levels) > 1 if level is None else level in part.levels)
            ), None) for time in self.times
        ]

    def kinds(self, cells, step, level):
        """(the plots there can be of a place, what a click there finds: a viewer_point.Look, or None)."""
        there, deep = self._read_from(cells, level), self._read_from(cells)
        now, under = there[self._step(step)], deep[self._step(step)]
        # the part shown first, then a time of each of the others
        tried = {} if now is None else {now[0].stream: now}
        for found in filter(None, there):
            tried.setdefault(found[0].stream, found)
        looks = {}
        for part, own in tried.values():
            data = self.data(part, cells)
            looks[part.stream] = data.look(viewer_point.Want("series", data.shown(own), part.levels[level]))
        seen = [look for look in looks.values() if look is not None]
        if not seen:
            return [], None
        shown = looks.get(now[0].stream) if now is not None else None
        here, down = any(look.here for look in seen), any(look.deep for look in seen)
        look = seen[0]._replace(here=here, deep=down, value=shown.value if shown is not None else float("nan"))
        kinds, times = set(), self._joined_times(there)
        if here and len(times) > 1:
            if self.climatology:
                # one year of months, which is the seasonal cycle
                kinds.add("seasonal")
            else:
                kinds |= {"series", "seasonal"} if times.dated and times.seasonal() else {"series"}
        if down and under is not None:
            data = self.data(under[0], cells)
            below = data.look(viewer_point.Want("series", data.shown(under[1]), under[0].levels[level]))
            if below is not None and below.deep and below.now:
                kinds.add("profile")
        if down and sum(found is not None for found in deep) > 1:
            kinds.add("meanprofile")
        return [kind for kind in KINDS if kind in kinds], look

    def _joined_times(self, there):
        """The times a place is covered at (viewer_point.Times), or None."""
        texts = [time.text for time, found in zip(self.times, there) if found is not None]
        return viewer_point.Times(texts, self.calendar, self._undated(len(texts))) if texts else None

    def _undated(self, count):
        return None if self.undated is None else dict(self.undated, values=None)

    def plot(self, kind, step, level, cells, page):
        """How far a plot of a place has got: (its viewer_point.State, over every part that has the place, a viewer_point.Drawn, whether
        that is all there will be, what went wrong)."""
        plot = viewer_point.PLOTS[kind]
        level = int(level)
        there = self._read_from(cells, level if plot.depths == "one" else None)
        if plot.times == "one":
            found = there[self._step(step)]
            if found is None:
                raise ValueError(f"There are no depths for {self.words[self._step(step)]}.")
            part, own = found
            data = self.data(part, cells)
            state, over, error = self.points.follow(f"{page} {part.stream}", data, viewer_point.Want(kind, data.shown(own), 0))
            return state, data, over, error
        used = {found[0].stream: found for found in reversed(there) if found is not None}
        if not used:
            raise ValueError("There is no data there.")
        states, read, complete, problem = {}, {}, True, None
        for stream, (part, own) in used.items():
            data = read[stream] = self.data(part, cells)
            want = viewer_point.Want(kind, data.shown(own), part.levels[level] if plot.depths == "one" else 0)
            # the parts are read one after another: that being read is asked after, the rest are left for later
            if complete:
                states[stream], complete, error = self.points.follow(f"{page} {stream}", data, want)
                problem = problem or error
            else:
                states[stream] = data.state(want)
        spans = [span for span in (data.span() for data in read.values()) if span is not None]
        above = [span[2] for span in spans if span[2] is not None]
        reach = (min(s[0] for s in spans), max(s[1] for s in spans), min(above) if above else None) if spans else None
        state = self._joined(kind, there, states, viewer_point.Want(kind, (0, 0), level))
        return state, viewer_point.Drawn(dict(self.about, name=self.variable), reach), complete, problem

    def _joined(self, kind, there, states, want):
        """The States of the parts as one, of every time of the dataset. A time that does not cover the place, or a depth
        its part does not have there, is read, and has nothing."""
        parts = {part.stream: part for part in self.parts}
        # which of the dataset's levels each part's are
        numbers = {stream: {own: level for level, own in parts[stream].levels.items()} for stream in states}
        if want.plot.depths == "one":
            levels = [want.level]
        elif all(state.levels is None for state in states.values()):
            levels = None
        else:
            levels = sorted({numbers[stream][own] for stream, state in states.items() for own in state.levels or ()})
        first = dict(zip(states, itertools.accumulate((state.files for state in states.values()), initial=0)))
        size = len(levels or ())
        values, had = np.full((len(there), size), np.nan), np.ones((len(there), size), dtype=bool)
        files, rows = np.full(len(there), -1, dtype="int64"), np.zeros(len(there), dtype="int64")
        for stream, state in states.items():
            mine = [(number, found[1]) for number, found in enumerate(there) if found is not None and found[0].stream == stream]
            at, own = (np.array(column, dtype="int64") for column in zip(*mine))
            files[at], rows[at] = first[stream] + state.steps.files[own], state.steps.rows[own]
            if state.levels is None:
                had[at] = False
                continue
            for column, level in enumerate(state.levels):
                to = levels.index(numbers[stream][level])
                values[at, to], had[at, to] = state.values[own, column], state.had[own, column]
        # (a time of no file counts with the first there is)
        files[files < 0] = files[files >= 0][0]
        times = viewer_point.Times([time.text for time in self.times], self.calendar, self._undated(len(there)))
        return viewer_point.State(
            want, levels, viewer_point.Steps(files, rows, times), values, had, np.zeros(0, dtype="int64"),
            sum(state.files for state in states.values()), sum(state.version for state in states.values()),
        )

    def depths_at(self, cells, step):
        """The depths of a place that have data, for the pop-out's list of them ([]: there is one)."""
        there = self._read_from(cells)
        found = there[self._step(step)] or next(filter(None, there), None)
        if found is None:
            return []
        part, own = found
        data = self.data(part, cells)
        want = viewer_point.Want("series", data.shown(own), 0)
        with viewer_point._Here(data) as here:
            data.find_depths(want, here)
        low, high = data.depths or (0, -1)
        return [one for one in self.levels() if low <= part.levels.get(one["level"], -1) <= high]

    def stop(self, page):
        """The plot a page shows is no longer wanted: its reading, of each part, is stopped."""
        for part in self.parts:
            self.points.close(f"{page or ''} {part.stream}")

    def close(self):
        """Let go of the files. It waits for whatever is being read."""
        self.points.close()
        self.catalogue.close()


# ---- a point dataset ----


def _en4_maps(row, held):
    """The files of EN4 its maps read, {year: path}."""
    return {
        piece["year"]: piece["path"] for piece in store_view.pieces_of(row, held)
        if piece["variable"] == "map" and piece["path"]
    }


def _en4_points(row, held, years):
    """The thinned profiles of the years of EN4 from years[0] to years[1] that are held, as stored_points gives them."""
    import pandas as pd

    column = "observation" if row["name"] == "temperature" else "salinity"
    names = ["lon", "lat", "year", "month", "day", "depth"]
    frames = [
        pd.read_csv(path, usecols=[*names, column]).rename(columns={column: "observation"}).dropna(subset=["observation"])
        for year, path in sorted(_en4_maps(row, held).items()) if years[0] <= year <= years[1]
    ]
    frames = [frame for frame in frames if len(frame)]
    if not frames:
        return pd.DataFrame(columns=[*names, "observation"])
    return pd.concat(frames, ignore_index=True)


def stored_points(row, held):
    """The observations the store holds of a point dataset, as a table of lon, lat, year, month (day, depth) and
    observation. ICES's exports are read as a matchup reads them: good quality flags alone, and no cast twice."""
    import pandas as pd

    pieces = [piece for piece in store_view.pieces_of(row, held) if piece["path"]]
    if row["recipe"] == "ices":
        from oceanval import ices

        found = store_view.recipe_of(row["name"], "ices")
        codes = found["ices_dataset"]
        frames = []
        for code in [codes] if isinstance(codes, str) else codes:
            mine = [
                ices.to_oceanval_format(data_store._read_rows(piece["path"]), found["ices_parameter"])
                for piece in pieces if piece["dataset"] == code
            ]
            mine = [frame for frame in mine if len(frame)]
            if mine:
                frames.append((code, pd.concat(mine, ignore_index=True)))
        return ices.without_repeated_stations(frames)
    frames = [pd.read_csv(piece["path"]) for piece in pieces]
    frames = [frame for frame in frames if len(frame)]
    if not frames:
        return pd.DataFrame(columns=["lon", "lat", "year", "month", "observation"])
    return pd.concat(frames, ignore_index=True)


# ---- the steps of the window ----


_answered = answered_of(lambda self, key: self._stored_grid(key))


class StoreSteps:
    """The steps of oceanval.app.App for viewing the observational datastore: its lock, _notify, view, settings and the
    rest are the App's own, and the data of a point map are written as an existing validation's are (matchup_viewer.MatchupSteps)."""

    def _init_store(self):
        # the gridded datasets open, by key; one is opened at a time
        self._stores_open = OrderedDict()
        self._store_opening = threading.Lock()
        # the observations of the point dataset shown last: (what they are of, the observations)
        self._store_points = None

    def open_store(self, kind):
        """Show the maps of the gridded or the point datasets: whether that can be done. The steps' reply."""
        with self._lock:
            if self.view != MENU or kind not in VIEWS or not self.settings.get("data_store"):
                return False
            self.view = VIEWS[kind]
            self._notify()
        return True

    def _store_drop(self):
        """Let go of the datasets open, without waiting for what is being read of them: called with the lock held."""
        opened, self._stores_open = list(self._stores_open.values()), OrderedDict()
        self._store_points = None
        self._store_close(opened)

    @staticmethod
    def _store_close(opened):
        if opened:
            threading.Thread(target=lambda: [found.close() for found in opened], name="oceanval-store-close", daemon=True).start()

    def _store_row(self, kind, key):
        """(the dataset of this key, the store's pieces, its root): the key is "variable/recipe", then "/first-last" for a
        decade. Raises ValueError for one that is not a dataset of the store's."""
        from oceanval import app

        name, recipe, *_ = [*str(key).split("/"), "", ""]
        with self._lock:
            # (a panel of the simulation viewer can have a gridded one: see oceanval.viewer_store)
            settings, there = dict(self.settings), self.view == VIEWS[kind] or (kind == "gridded" and self.view == "viewer")
        row = next((
            row for row in app.BUILTIN_DATASETS
            if (row["name"], row["recipe"]) == (name, recipe) and row["point"] == (kind == "point") and store_expand.kept(recipe)
        ), None)
        if row is None or not there:
            raise ValueError("That dataset is not there.")
        held, root, _ = store_view.store_of(settings)
        return row, held, root

    def _store_grid(self, key):
        """The StoredGrid of a key, opened."""
        row, held, root = self._store_row("gridded", key)
        period = next(iter(str(key).split("/")[2:]), "").split("-")
        period = tuple(int(year) for year in period) if len(period) == 2 and all(year.isdigit() for year in period) else None
        return StoredGrid(row, held, root, period)

    def _stored_grid(self, key, again=False):
        """The StoredGrid of this key, opened if it is not; or, if again, if what the store holds of it is not what it was."""
        with self._store_opening:
            with self._lock:
                found = self._stores_open.get(key)
                if found is not None and not again:
                    self._stores_open.move_to_end(key)
                    return found
            made = self._store_grid(key)
            gone = []
            with self._lock:
                left = self.view != VIEWS["gridded"]
                if not left:
                    # (the last decade is asked for as none)
                    gone = [old for old in (self._stores_open.pop(name, None) for name in {key, made.key}) if old is not None]
                    self._stores_open[made.key] = made
                    while len(self._stores_open) > KEPT:
                        gone.append(self._stores_open.popitem(last=False)[1])
            self._store_close([made] if left else gone)
        if left:
            raise ValueError("That dataset is not there.")
        return made

    # ---- a gridded dataset ----

    def store_open(self, query):
        """What a gridded dataset is of (StoredGrid.state), read afresh, as the store can have more of it than it had."""
        return answer(lambda: self._stored_grid(query.get("key", ""), again=True).state())

    @_answered
    def store_limits(self, found, query):
        """The limits of the colours at a depth over all the times: {"ok", "vmin", "vmax"}."""
        got = found.scale(int(query.get("level") or 0), query.get("log") == "1")
        return no_scale(query.get("log") == "1") if got is None else {"ok": True, "vmin": got[0], "vmax": got[1]}

    @_answered
    def store_map(self, found, query):
        """The map at a time and depth, as matchup_maps gives an existing validation's: "maps" has "observation" alone."""
        step, level, log = int(query.get("step") or 0), int(query.get("level") or 0), query.get("log") == "1"
        part, own, depth = found.at(step, level)
        catalogue, about = found.catalogue, found.catalogue.combined(part.stream, [found.variable])
        data, when = catalogue.field(part.stream, [found.variable], own, depth)
        given = _number(query.get("vmin")), _number(query.get("vmax"))
        made = limits(_ends(data.values), log) or (None, None)
        low, high = (one if one is not None else other for one, other in zip(given, made))
        shown = self._viewer_map(
            found, catalogue, part.stream, own, about, data, when,
            {"cmap": query.get("cmap") or "viridis", "vmin": low, "vmax": high, "log": query.get("log"), "coast": query.get("coast")},
            centre=found.centre, keep=True, frame=found.frame,
        )
        notes = found.said_of(step, level)
        if not data.notnull().any():
            notes.append("There is no data at this time.")
        return {
            "ok": True, "maps": {"observation": shown}, "clim": shown["clim"], "units": found.units, "units_text": found.units,
            "notes": notes,
        }

    @_answered
    def store_values(self, found, query):
        """What the map has at x and y of it, as viewer_linked_values."""
        return self._linked_values(query, lambda name: found.points if name == "observation" else None)

    @_answered
    def store_point(self, found, query):
        """What a click at x and y of the map finds, as matchup_point: the "cell" is where it is in each file type."""
        step, level = int(query.get("step") or 0), int(query.get("level") or 0)
        part, own, depth = found.at(step, level)
        clicked = cell_clicked(
            found.points, found.catalogue, part.stream, found.variable, own, depth, dict(query, centre=found.centre),
        )
        if clicked is None:
            return dict(NOTHING)
        cells, cell, mark = clicked
        there = found.cells(part, cell)
        kinds, look = found.kinds(there, step, level)
        if look is None:
            return dict(NOTHING)
        return {
            "ok": True, "found": True, "cell": {str(one): where for one, where in there.items()}, "mark": mark,
            "place": viewer_point.place_text(cells, cell, *mark), "title": found.name, "units": found.units,
            "plots": viewer_point.offered(kinds), "value": viewer_point.value_text(look.value, found.units) or "No value at this time",
            "depths_most": 1, "pending": False,
        }

    @_answered
    def store_point_plot(self, found, query):
        """A plot of a place, as matchup_point_plot gives one: "depths" are the page's."""
        from oceanval import viewer_point_plots

        kind = query.get("kind")
        if kind not in KINDS:
            return {"ok": False, "error": "There is nothing to plot there."}
        streams = {part.stream for part in found.parts}
        there = {int(stream): cell for stream, cell in json.loads(query.get("cell") or "{}").items() if int(stream) in streams}
        step, level = int(query.get("step") or 0), int(query.get("level") or 0)
        state, data, complete, problem = found.plot(kind, step, level, there, query.get("page", ""))
        reply = {
            "ok": True, "complete": complete, "seen": str(state.version), "error": problem, "item": None, "notes": [],
            "clim": None, **state.progress(),
        }
        if viewer_point.PLOTS[kind].depths == "one" and len(found.order) > 1:
            reply["depths"] = found.depths_at(there, step)
        if query.get("seen") == reply["seen"] and not complete:
            return reply
        style = {"cmap": "", "log": query.get("log") == "1", "vmin": None, "vmax": None, "colours": {}}
        with self._viewer_drawing:
            reply.update(viewer_point_plots.draw(state, data, style) or {})
        return reply

    def store_point_close(self, page):
        """The plot a page shows is no longer wanted: its reading is stopped."""
        with self._lock:
            opened = list(self._stores_open.values())
        for found in opened:
            found.stop(page)
        return True

    # ---- a point dataset ----

    def _store_observations(self, key, years=None):
        """(the dataset, what the observations are of, the observations, the years there are) of a point dataset, kept
        while it is looked at. Only the years asked for are read of EN4, which has millions of rows a year: the last one
        held, if none are."""
        from oceanval import matchup_map

        row, held, _ = self._store_row("point", key)
        name = key, tuple(piece["path"] for piece in store_view.pieces_of(row, held) if piece["path"])
        there = None
        if row["recipe"] == "en4":
            there = sorted(_en4_maps(row, held))
            if there:
                years = years or (there[-1], there[-1])
                name = (*name, tuple(years))
        with self._lock:
            kept = self._store_points
        if kept is None or kept[0] != name:
            kept = name, _en4_points(row, held, years) if there else stored_points(row, held)
            with self._lock:
                self._store_points = kept
        return row, *kept, matchup_map.years_of(kept[1]) if there is None else there

    def store_points(self, query):
        """Write the data of a point dataset's map, if they are not written, as matchup_points. Asked for no depths, it is
        of ALL_DEPTHS, and asked for no years, of all of them (EN4's last alone). "all_years" are the years there are to choose from, none
        where the observations have no year, and "years" the first and last of those mapped."""
        from oceanval import matchup_map

        def written():
            asked, years = depths_asked(query.get("depths")), years_asked(query.get("years"))
            with self._store_opening:
                row, name, df, there = self._store_observations(query.get("key", ""), years)
            depths = (asked or ALL_DEPTHS) if "depth" in df.columns else None
            if not there:
                years = None
            elif years is None:
                years = (there[-1] if row["recipe"] == "en4" else there[0]), there[-1]
            mapped = matchup_map.between_years(df, years)
            words = {
                "title": row["variable"], "name": figure_labels.name(row["name"]), "units": units_of(row), "source": row["dataset"],
                "log": skill.is_log(row["name"]), "depths": depths,
            }
            reply = self._points_reply(
                (name, years), depths, lambda folder, number: matchup_map.write_observations(folder, number, mapped, **words),
                f"observations{matchup_map.year_words(matchup_map.narrowed(years, there))}", "There are no observations of this dataset in the data store.",
            )
            return {**reply, "years": years, "all_years": there}

        return answer(written)

    def store_points_save(self, payload):
        """Save the observations that are selected on a point dataset's map as a csv file, as matchup_points_save."""
        def rows(*limits):
            from oceanval import matchup_map

            with self._store_opening:
                df = self._store_observations(str(payload.get("key", "")), years_asked(payload.get("years")))[2]
            return matchup_map.selected_rows(df, *limits)

        return self._save_points(payload, rows, "observations")
