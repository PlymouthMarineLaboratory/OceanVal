"""The oceanval window's Existing validation steps of View simulation output,
which oceanval.app.App takes on: the matchups of a validation already made,
seen as maps, straight from the files matchup() wrote.

View simulation output asks what to view (App.view "viewer_menu"): netCDF files
(oceanval.viewer_app), or an existing validation, whose page ("matchups_menu")
asks which directory it was made in and has a tile for each kind of matchup:

    "matchup_maps"      a gridded matchup (GriddedMatchup): the maps of the model
                        and of the observations at one time and depth, on one
                        colour scale, their difference, and a click's plots of
                        the two together
    "matchup_points"    a point matchup: the map of the report's Map of point
                        matchups page (oceanval.matchup_map), whose data are
                        written to a temporary folder as they are asked for

Nothing is saved but those, which go when the page is left. The gridded matchups
are read as the viewer reads a simulation's files (viewer_catalogue), one slice
or one cell at a time, and drawn and subtracted by what draws and subtracts the
linked maps (viewer_linked, viewer_compare). Both of a matchup's variables are on
one grid, with the same cells missing, and in one unit, whatever units the file
says they have: so the files' own units are never compared (see GriddedMatchup).

The depth shown is a number of the page's: SURFACE for the matchup at the
surface, which the report's maps are of, and else a level of the matchup through
the water column, which is a file of its own (_vertical.nc).
"""

import functools
import itertools
import json
import os
import re
import tempfile
import threading
import traceback
from collections import OrderedDict

import numpy as np

from oceanval import skill, viewer_catalogue, viewer_cells, viewer_compare, viewer_point
from oceanval.viewer_linked import _ends, _number

# the action of these steps
MATCHUPS = "matchup_viewer"
# what is viewed: netCDF files, or an existing validation
VIEWER_MENU = "viewer_menu"
MATCHUPS_MENU = "matchups_menu"
# the view of each kind of matchup
VIEWS = {"gridded": "matchup_maps", "point": "matchup_points"}
# what the page is told of each matchup (see selection.on_disk)
RECORD = ("kind", "variable", "source", "layer", "vertical", "title", "key")
# the variables of a gridded matchup's files, in the order of the maps, and what they are called
NAMES = {"model": "Model", "observation": "Observations"}
# the depth that is the matchup at the surface
SURFACE = -1
# the colour scale kept for all times is made from this many of them, spread evenly
SCALE_TIMES = 24
# the gridded matchups kept open: the one shown, and those looked at just before it
KEPT = 3
# the plots a click can have
KINDS = ("series", "seasonal", "profile", "meanprofile")
# the one plot of a click on the map of the difference
BIAS_TITLE = "Time series of the bias"
# how far apart, in degrees, a cell of the surface's file and of the depths' can be and be the same
SAME_PLACE = 1e-3
# a file of a point matchup's data, as matchup_map.write_matchup names them
_DATA_FILE = re.compile(r"m\d+(_\d+)?\.js")
MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
    "December",
)


def time_words(times, resolution, climatology=False):
    """What the times (ISO texts) of a matchup are called: their months, for the monthly climatology of one, whose year is
    only the file's; or as much of their dates as tells them apart."""
    parts = [re.match(r"(-?\d+)-(\d+)-(\d+)", stamp) for stamp in times]
    if not all(parts):
        return list(times)
    dates = [tuple(int(part) for part in found.groups()) for found in parts]
    if climatology:
        if len(times) == 1:
            return ["Mean over time"]
        if len({month for _, month, _ in dates}) == len(times):
            return [MONTHS[month - 1] for _, month, _ in dates]
    if resolution.endswith("monthly") or len(times) == 1:
        return [f"{MONTHS[month - 1]} {year}" for year, month, _ in dates]
    if resolution == "annual" or resolution.endswith("yearly"):
        return [str(year) for year, _, _ in dates]
    if resolution.endswith("daily"):
        return [f"{day} {MONTHS[month - 1]} {year}" for year, month, day in dates]
    return list(times)


class Layer:
    """One of a gridded matchup's maps, as the viewer's drawing has a panel (viewer_app.ViewerSlot): its name for a number,
    and which cell is where on the maps drawn last."""

    def __init__(self, name):
        self.number = name
        self.missing = []
        self.points = viewer_point.Points()


class GriddedMatchup:
    """A gridded matchup's files, open. record is what selection.on_disk says of it; folder, the one with
    oceanval_matchups. Raises ValueError, in words for the user, if they cannot be read."""

    def __init__(self, folder, record):
        variable, source = record["variable"], record["source"]
        stem = os.path.join(folder, "oceanval_matchups", "gridded", variable, f"{source}_{variable}")
        surface, vertical = f"{stem}_surface.nc", f"{stem}_vertical.nc"
        if not os.path.exists(surface):
            raise ValueError(f"{surface} is not there. Match the variable up again.")
        self.record = record
        self.written = self.files_written(folder, record)
        paths = [path for path in (surface, vertical) if os.path.exists(path)]
        self.catalogue = viewer_catalogue.scan(os.path.dirname(surface), 0, paths=paths)
        self.surface = self._stream(surface)
        self.vertical = self._stream(vertical) if vertical in paths else None
        self._name(stem)
        self.words = time_words(self._record(self.surface)["times"], self._record(self.surface)["resolution"], self.climatology)
        self._deep = self._deep_steps()
        self.layers = {name: Layer(name) for name in (*NAMES, "difference")}
        self.differences = viewer_compare.Differences()
        # the data of the cells clicked, and the reading of the plot each page shows
        self.points = viewer_point.Points()
        self._scales = {}

    @staticmethod
    def files_written(folder, record):
        """When a matchup's files were written, by which one made again is told from the one that is open."""
        stem = os.path.join(folder, "oceanval_matchups", "gridded", record["variable"], f"{record['source']}_{record['variable']}")
        return tuple(
            os.path.getmtime(path) if os.path.exists(path) else None for path in (f"{stem}_surface.nc", f"{stem}_vertical.nc")
        )

    # ---- what is in the files ----

    def _record(self, stream):
        return self.catalogue.streams[stream]

    def _stream(self, path):
        """The file type of a file that has both variables."""
        for stream in self.catalogue.streams:
            if stream["files"] == [path] and set(NAMES) <= set(stream["variables"]):
                return stream["id"]
        error = next((stream["error"] for stream in self.catalogue.streams if stream["files"] == [path] and stream["error"]), None)
        raise ValueError(error or f"{path} does not have the model and the observations. Match the variable up again.")

    def _name(self, stem):
        """Name the variable as the report does, and have both variables in the one unit the matchup is in: the files'
        attributes can differ (the observations' are of their own file), though their values were converted."""
        from oceanval import matchup_map

        variable, source = self.record["variable"], self.record["source"]
        definition = matchup_map._definition(f"{stem}_surface.nc", variable)
        self.title, self.name, units = matchup_map._names(variable, definition)
        made = (getattr(definition, "gridded_comparisons", None) or {}).get(source) or {}
        self.climatology = bool(made.get("climatology"))
        self.years = [made.get("start"), made.get("end")]
        depths = made.get("depth_mean")
        self.top = "Surface" if not depths else f"Mean of {depths[0]:g} to {depths[1]:g} m"
        first = self.catalogue.about(self.surface, "model")["units"] or self.catalogue.about(self.surface, "observation")["units"]
        self.units = units or matchup_map.written_units(first)
        for stream in (self.surface, self.vertical):
            for name in NAMES if stream is not None else ():
                self.catalogue.about(stream, name).update(units=self.units, long_name=self.name)

    def _deep_steps(self):
        """The step of the depths' file at each of the surface's: that of the same date (or, of a climatology, the same
        month), or None."""
        if self.vertical is None:
            return []
        here, deep = (self._record(stream)["times"] for stream in (self.surface, self.vertical))
        part = slice(5, 7) if self.climatology else slice(0, 10)
        at = {stamp[part]: step for step, stamp in reversed(list(enumerate(deep)))}
        if len(here) == len(deep) == 1:
            return [0]
        return [at.get(stamp[part]) for stamp in here]

    def levels(self):
        """The depths there are to choose from, from the surface down."""
        found = [{"level": SURFACE, "text": self.top}]
        if self.vertical is not None:
            about = self.catalogue.about(self.vertical, "model")
            found += [
                {"level": level, "text": viewer_point.depth_text(about, level)}
                for level in viewer_point.from_surface(about, range(about["levels"]))
            ]
        return found

    def state(self):
        """What the page needs to show it."""
        return {
            "ok": True, "key": self.record["key"], "title": self.title, "name": self.name, "units": self.units,
            "source": self.record["source"], "times": self.words, "levels": self.levels(), "about": self.about(),
            "log": skill.is_log(self.record["variable"]),
        }

    def about(self):
        """What the maps are of, where their times do not say it: the years of the model's climatology."""
        first, last = self.years
        if not self.climatology or first is None or last is None:
            return ""
        years = f"{int(first)}" if first == last else f"{int(first)} to {int(last)}"
        return f"Climatology. Model years: {years}."

    # ---- the maps ----

    def at(self, step, level):
        """Where a time and depth of the page's are: (the file type, its step, its level)."""
        step = min(max(int(step), 0), len(self.words) - 1)
        if int(level) == SURFACE or self.vertical is None:
            return self.surface, step, 0
        deep = self._deep[step]
        if deep is None:
            raise ValueError(f"There are no depths for {self.words[step]}.")
        return self.vertical, deep, min(max(int(level), 0), self.catalogue.about(self.vertical, "model")["levels"] - 1)

    def sides(self, step, level):
        """The two maps at a time and depth, the model's first."""
        stream, at, depth = self.at(step, level)
        return [
            (self.layers[name], viewer_compare.Side(self.catalogue, stream, (name,), at, depth, (), called))
            for name, called in NAMES.items()
        ]

    def scale(self, level, log):
        """(the limits of the colours at a depth over the matchup's times, of both maps, or None if there is nothing; the
        largest difference between the two there)."""
        stream, _, depth = self.at(next((step for step, deep in enumerate(self._deep) if deep is not None), 0), level)
        if (stream, depth) not in self._scales:
            steps = len(self._record(stream)["steps"])
            ends, top = [], 0.0
            for step in np.unique(np.linspace(0, steps - 1, min(steps, SCALE_TIMES)).round().astype(int)).tolist():
                shown = [np.asarray(self.catalogue.field(stream, [name], step, depth)[0].values) for name in NAMES]
                for values in shown:
                    ends += _ends(values)
                apart = np.abs(shown[0].astype("float64") - shown[1])
                top = max(top, float(np.nanmax(apart)) if np.isfinite(apart).any() else 0.0)
            self._scales[stream, depth] = ends, top
        ends, top = self._scales[stream, depth]
        return limits(ends, log), top

    # ---- a click ----

    def data(self, name, stream, cell):
        return self.points.data(self.catalogue, stream, [name], cell, [])

    def cells(self, stream, cell):
        """Where a cell of a file type's grid is in both files: {file type: cell}, without that of the depths' if it is not
        in there, as each file is cut to where it has data."""
        found = {stream: cell}
        other = self.vertical if stream == self.surface else self.surface
        if other is not None:
            beside = self.catalogue.nearest(other, ["model"], *self.catalogue.position(stream, ["model"], cell), SAME_PLACE)
            if beside is not None:
                found[other] = beside
        return found

    def kinds(self, cells, step, level):
        """(the plots that the cell can have, the first of what a click finds: viewer_point.Look, or None)."""
        def looked(stream, at, depth):
            data = self.data("model", stream, cells[stream])
            want = viewer_point.Want("series", data.shown(at), depth)
            return data.look(want), data.plots(want)

        stream, at, depth = self.at(step, level)
        look, found = looked(stream, at, depth)
        if look is None:
            return [], None
        kinds = {kind for kind in found if kind in ("series", "seasonal")}
        if "series" in kinds and self.climatology:
            # one year of months, which is the seasonal cycle
            kinds = {"seasonal"}
        deep = self._deep[min(max(int(step), 0), len(self.words) - 1)] if self.vertical in cells else None
        if deep is not None:
            _, found = looked(self.vertical, deep, depth if stream == self.vertical else 0)
            kinds |= {kind for kind in found if kind in ("profile", "meanprofile")}
        return [kind for kind in KINDS if kind in kinds], look

    def close(self):
        """Let go of the files. It waits for whatever is being read."""
        for points in (self.points, *(layer.points for layer in self.layers.values())):
            points.close()
        self.catalogue.close()
        self.differences.close()


def _folder(text, cwd):
    """The full path of a directory typed into the page, which is relative to the one the app works in."""
    return os.path.normpath(os.path.join(cwd, os.path.expanduser(str(text or "").strip() or ".")))


def limits(ends, log):
    """The limits of a colour scale of values whose least, greatest and least positive are among ends, or None if there are
    none. They are the values' own where those are either side of 0 too, as the report's maps of values have them."""
    from oceanval.viewer_plots import colour_limits

    shown = [value for value in ends if value > 0] if log else ends
    if not shown:
        return None
    low, high = min(shown), max(shown)
    return [low, high] if low < high else list(colour_limits(shown, log=log)[0])


def _answered(reply):
    """What an endpoint of a gridded matchup answers the page with: reply(self, found, query), of the GriddedMatchup the
    query names, or what went wrong, in words."""
    @functools.wraps(reply)
    def answered(self, query):
        try:
            return reply(self, self._matchup(query.get("key", "")), query)
        except (ValueError, KeyError) as error:
            return {"ok": False, "error": str(error.args[0]) if error.args else str(error)}
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}
    return answered


class MatchupSteps:
    """The Existing validation steps of oceanval.app.App: its lock, _notify, view, action and the rest are the App's own."""

    def _init_matchups(self):
        # the directory the matchups were made in (None: none chosen yet), kept for the page to start from, and what is in
        # it, by kind (selection.on_disk)
        self.matchups_dir = None
        self.matchups_there = {kind: [] for kind in VIEWS}
        # the gridded matchups open, by what they are of and when their files were written; one is opened at a time
        self._matchups_open = OrderedDict()
        self._matchup_opening = threading.Lock()
        # the folder the point matchups' data are written to, what is written, and the numbers its files are named for,
        # which start again with the window alone, as the page keeps what it has loaded by its name
        self._points_folder = None
        self._points_written = {}
        self._points_numbers = getattr(self, "_points_numbers", None) or itertools.count(1)

    def _matchups_state(self):
        return {"data_dir": self.matchups_dir, **self.matchups_there}

    def open_matchups(self, kind, data_dir):
        """Show the matchups of a kind that were made in a directory: whether there are any. The steps' reply."""
        found = self.matchups_found(str(data_dir or "")) if kind in VIEWS else {"matchups": []}
        there = {
            one: [{key: record[key] for key in RECORD} for record in found["matchups"] if record["kind"] == one] for one in VIEWS
        }
        with self._lock:
            if self.view != MATCHUPS_MENU or not there.get(kind):
                return False
            old = self._matchups_drop()
            self.matchups_dir = _folder(data_dir, self.cwd)
            self.matchups_there = there
            self.view = VIEWS[kind]
            self._notify()
        self._matchups_close(old)
        return True

    def _matchups_drop(self):
        """Let go of the matchups open: what _matchups_close closes, once the lock, which is held, is let go of."""
        opened, self._matchups_open = list(self._matchups_open.values()), OrderedDict()
        folder, self._points_folder = self._points_folder, None
        self._points_written = {}
        return opened, folder

    @staticmethod
    def _matchups_close(old):
        """Close what _matchups_drop gave, without waiting for what is being read or worked out of it."""
        def close():
            opened, folder = old
            for found in opened:
                found.close()
            if folder is not None:
                folder.cleanup()

        if old[0] or old[1] is not None:
            threading.Thread(target=close, name="oceanval-matchups-close", daemon=True).start()

    def _matchup_record(self, kind, key):
        """(the directory, the record) of a matchup of the page's, by its key."""
        with self._lock:
            folder = self.matchups_dir
            record = next((one for one in self.matchups_there[kind] if one["key"] == key), None)
            if record is None or self.view != VIEWS[kind]:
                raise ValueError("That matchup is not there.")
        return folder, record

    def _matchup(self, key):
        """The GriddedMatchup with this key, opened if it is not, or if its files have been written again."""
        folder, record = self._matchup_record("gridded", key)
        with self._matchup_opening:
            written = GriddedMatchup.files_written(folder, record)
            name = folder, key, written
            with self._lock:
                found = self._matchups_open.get(name)
                if found is not None:
                    self._matchups_open.move_to_end(name)
                    return found
            found = GriddedMatchup(folder, record)
            gone = []
            with self._lock:
                left = self.view != VIEWS["gridded"] or self.matchups_dir != folder
                if not left:
                    self._matchups_open[name] = found
                    while len(self._matchups_open) > KEPT:
                        gone.append(self._matchups_open.popitem(last=False)[1])
            self._matchups_close(([found] if left else gone, None))
        if left:
            raise ValueError("That matchup is not there.")
        return found

    # ---- a gridded matchup ----

    @_answered
    def matchup_open(self, found, query):
        """What a gridded matchup is of (GriddedMatchup.state), for the page's boxes."""
        return found.state()

    @_answered
    def matchup_limits(self, found, query):
        """The limits of the colours at a depth over all the times, of both maps, and the largest difference between them (None:
        there is none): {"ok", "vmin", "vmax", "dmax"}."""
        got, top = found.scale(int(query.get("level") or SURFACE), query.get("log") == "1")
        if got is None:
            return {"ok": False, "error": "There are no values above 0, so the scale cannot be logarithmic." if query.get("log") == "1"
                    else "There is no data at this depth."}
        return {"ok": True, "vmin": got[0], "vmax": got[1], "dmax": top or None}

    @_answered
    def matchup_maps(self, found, query):
        """The maps at a time and depth, on one colour scale, as viewer_linked gives them ("maps", by "model" and
        "observation"), and, if "difference" is 1, the model less the observations."""
        sides = found.sides(int(query.get("step") or 0), int(query.get("level") or SURFACE))
        reply, centre = self._linked_maps(sides, query, limits)
        if query.get("difference") == "1":
            try:
                reply["difference"] = self._linked_difference(
                    tuple(side for _, side in sides), centre, query, found.differences, found.layers["difference"].points,
                )
            except (ValueError, KeyError) as error:
                reply["difference"] = {"ok": False, "error": str(error.args[0])}
        return reply

    @_answered
    def matchup_values(self, found, query):
        """What the maps have at x and y of them, as viewer_linked_values."""
        return self._linked_values(query, lambda name: found.layers[name].points)

    @_answered
    def matchup_point(self, found, query):
        """What a click at x and y of the maps finds, as viewer_point: the "cell" is where it is in each of the files. "of"
        is "difference" for a click on the map of that, which has one plot: the bias over time."""
        from oceanval import viewer_plots

        nothing = {"ok": True, "found": False, "text": "There is no data there."}
        step, level = int(query.get("step") or 0), int(query.get("level") or SURFACE)
        stream, at, depth = found.at(step, level)
        x, y = _number(query.get("x")), _number(query.get("y"))
        if x is None or y is None:
            return nothing
        about = found.catalogue.combined(stream, ["model"])
        # both maps, and their difference, have the same cells in the same places
        cells = found.layers["model"].points.cells_of(int(query.get("drawn") or 0))
        if cells is None:
            data, _ = found.catalogue.field(stream, ["model"], at, depth)
            cells = viewer_plots.cells_of(data, about, "model")
        cell = cells.at(x, y)
        if cell is None:
            return nothing
        there = found.cells(stream, cell)
        kinds, look = found.kinds(there, step, level)
        if look is None:
            return nothing
        kind = getattr(cells, "inner", cells)
        mark = cells.centre(cell, *(found.catalogue.position(stream, ["model"], cell) if isinstance(kind, viewer_cells.RasterCells) else ()))
        bias = query.get("of") == "difference"
        if bias:
            kinds = [kind for kind in ("series", "seasonal") if kind in kinds][:1]
        looks = {}
        for name in NAMES if bias or not kinds else ():
            data = found.data(name, stream, there[stream])
            looks[name] = data.look(viewer_point.Want("series", data.shown(at), depth))
        plots = viewer_point.offered(kinds)
        if bias:
            apart = looks["model"].value - looks["observation"].value if all(looks.values()) else float("nan")
            if not all(looks.values()) or not (kinds or np.isfinite(apart)):
                return nothing
            value = f"Bias {'+' if apart > 0 else ''}{viewer_point.value_text(apart, found.units)}"
            plots = [dict(plot, title=BIAS_TITLE) for plot in plots]
        else:
            value = ", ".join(
                f"{NAMES[name]} {(viewer_point.value_text(seen.value, found.units) if seen else None) or 'no value'}"
                for name, seen in looks.items()
            )
        return {
            "ok": True, "found": True, "cell": {str(one): where for one, where in there.items()}, "mark": mark,
            "place": viewer_point.place_text(cells, cell, *mark), "title": f"{found.name} bias" if bias else found.name,
            "units": found.units, "plots": plots, "value": value, "depths_most": 1, "pending": False,
        }

    @_answered
    def matchup_point_plot(self, found, query):
        """A plot of the model and the observations of a cell, or of their difference (matchup_point's "of"), as viewer_point_plot: "depths" are the page's."""
        from oceanval import viewer_point_plots

        kind, page = query.get("kind"), query.get("page", "")
        bias = query.get("of") == "difference"
        if kind not in (("series", "seasonal") if bias else KINDS):
            return {"ok": False, "error": "There is nothing to plot there."}
        there = {int(stream): cell for stream, cell in json.loads(query.get("cell") or "{}").items()}
        step, level = int(query.get("step") or 0), int(query.get("level") or SURFACE)
        plot = viewer_point.PLOTS[kind]
        if plot.depths == "all":
            deep = found._deep[min(max(step, 0), len(found.words) - 1)] if found.vertical is not None else None
            if deep is None:
                raise ValueError(f"There are no depths for {found.words[step]}.")
            stream, at, depth = found.vertical, deep, 0
        else:
            stream, at, depth = found.at(step, level)
        if stream not in there:
            raise ValueError("There is no data there.")
        states, read, complete, problems, seen = {}, {}, True, [], []
        for name in NAMES:
            data = found.data(name, stream, there[stream])
            state, over, error = found.points.follow(f"{page} {name}", data, viewer_point.Want(kind, data.shown(at), depth))
            states[name], read[name] = state, data
            complete = complete and over
            seen.append(str(state.version))
            problems += [error] if error else []
        progress = [state.progress() for state in states.values()]
        reply = {
            "ok": True, "complete": complete, "seen": " ".join(seen), "error": problems[0] if problems else None,
            "item": None, "notes": [], "clim": None, "unit": progress[0]["unit"] or progress[1]["unit"],
            "done": sum(one["done"] for one in progress), "total": sum(one["total"] for one in progress),
            "share": sum(one["share"] for one in progress) / len(progress),
        }
        if plot.depths == "one" and found.vertical in there:
            reply["depths"] = self._matchup_depths(found, there, at if stream == found.vertical else found._deep[step])
        if query.get("seen") == reply["seen"] and not complete:
            return reply
        with self._viewer_drawing:
            drawn = viewer_point_plots.draw_bias(states, read) if bias else viewer_point_plots.draw_pair(states, read, query.get("log") == "1")
        reply.update(drawn or {})
        return reply

    @staticmethod
    def _matchup_depths(found, there, at):
        """The depths of a cell that have data, with the surface's, for the pop-out's list of them."""
        data = found.data("model", found.vertical, there[found.vertical])
        want = viewer_point.Want("series", data.shown(at or 0), 0)
        with viewer_point._Here(data) as here:
            data.find_depths(want, here)
        low, high = data.depths or (0, -1)
        return [
            one for one in found.levels()
            if (one["level"] == SURFACE and found.surface in there) or low <= one["level"] <= high
        ]

    def matchup_point_close(self, page):
        """The plot a page shows is no longer wanted: its reading is stopped."""
        with self._lock:
            opened = list(self._matchups_open.values())
        for found in opened:
            for name in NAMES:
                found.points.close(f"{page or ''} {name}")
        return True

    # ---- a point matchup ----

    def matchup_points(self, query):
        """Write the data of a point matchup's map, if they are not written: {"ok", "id" (what its files are named for),
        "label"}, or what went wrong, in words."""
        from oceanval import matchup_map

        try:
            folder, record = self._matchup_record("point", query.get("key", ""))
            path = os.path.join(
                folder, "oceanval_matchups", "point", record["layer"], record["variable"], record["source"],
                f"{record['source']}_{record['layer']}_{record['variable']}.csv",
            )
            with self._matchup_opening:
                name = path, os.path.getmtime(path)
                with self._lock:
                    if name in self._points_written:
                        return self._points_written[name]
                    if self._points_folder is None:
                        self._points_folder = tempfile.TemporaryDirectory(prefix="oceanval-points-")
                    into, number = self._points_folder.name, next(self._points_numbers)
                entry = matchup_map.write_matchup(into, number, dict(record, path=path))
                if entry is None:
                    raise ValueError("There is nothing in this matchup.")
                reply = {"ok": True, **entry}
                with self._lock:
                    if self._points_folder is not None and self._points_folder.name == into:
                        self._points_written[name] = reply
                return reply
        except FileNotFoundError:
            return {"ok": False, "error": "That matchup is not there."}
        except ValueError as error:
            return {"ok": False, "error": str(error)}
        except Exception as error:  # noqa: BLE001 - told to the page
            traceback.print_exc()
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}

    def matchup_points_file(self, name):
        """The path of a file of a point matchup's data, by its name, or None if there is none of that name."""
        with self._lock:
            folder = self._points_folder.name if self._points_folder is not None else None
        if folder is None or not _DATA_FILE.fullmatch(name):
            return None
        path = os.path.join(folder, name)
        return path if os.path.isfile(path) else None

