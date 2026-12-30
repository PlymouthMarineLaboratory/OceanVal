"""The real depths of NEMO's levels at one place, for the viewer's plots of a
location (oceanval.viewer_point): the middle of each cell, from the thickness of
the cells (e3t, however it is called: see oceanval.nemo).

A level's nominal depth (deptht) is not where its cells are: the cells follow
the sea bed in many models, and all of them stretch as the sea surface goes up
and down. The middle of a cell is under the thickness of those above it and half
its own. In NEMO every cell of a column stretches by the same share (e3t is e3t_0
of the cell times one number for the whole column), so the thickness of a whole
column is read once, and after that only the top cell's says how deep all of them
are at a time. That is checked at two other times, and if it does not hold (cells
that go up and down with internal tides, "z-tilde") the column is read at each
time that is needed.

The thickness is read as a variable's values are, by a CellData of its own
(partner), from wherever it is (Source): the variable's own file, another file
type of the run at the nearest time, or a file beside the output (mesh_mask.nc,
domain_cfg.nc, e3t.nc). Nothing of it is read on the click.
"""

import os
from typing import NamedTuple

import numpy as np

from oceanval import viewer_point_read
from oceanval.netcdf_lock import LOCK
from oceanval.nemo import Steps

# the times, as well as the one shown, at which the top cell is looked at for the depths that are only names
SAMPLES = 4
# and those of them at which the other cells are, to see that a column stretches as one
CHECKED = 2
# how far from it the thickness of a cell can be, as a share: files can have it to a few figures only
ALIKE = 0.005
# a longitude or latitude of the same cell in two files differs by less than this, and of a cell beside it than the other
SAME_PLACE, NEAR_PLACE = 0.05, 2.5


# ---- where the thickness is ----

class Source(NamedTuple):
    """Where the thickness of the cells of a variable is: the catalogue, its file type there, the variable's name (or, for
    old partial steps, the nemo.Steps), whether it is that of each time, whether it is in the variable's own files, and
    whether it is that of the variable's own point (a U cell's, not that of the T cell beside it)."""

    catalogue: object
    stream: int
    name: object
    moves: bool
    same: bool
    own: bool

    def file(self):
        return os.path.basename(self.catalogue.streams[self.stream]["files"][0])


def source(catalogue, stream, name):
    """The Source of the thickness of the cells of a variable of NEMO output, or None if there is none, or the variable has
    no levels on a grid of NEMO's. That of each time is taken over that of the water at rest, that of the variable's own
    point over a T cell's, and that of its own files over another's: one written as often, if there are several."""
    from oceanval.viewer_catalogue import _grid_sizes

    about = catalogue.about(stream, name)
    sizes = _grid_sizes(about)
    if not catalogue.nemo or sizes is None or about.get("cells"):
        return None
    record = catalogue.streams[int(stream)]
    point = about.get("point", "t")
    found = []
    for where in filter(None, (catalogue, catalogue.beside)):
        for other in where.streams:
            same = other is record
            for of in {point, "t"} & set(other["thickness"]):
                thickness = other["thickness"][of]
                if thickness.sizes != sizes:
                    continue
                own = of == point or (of == "t" and point == "w")
                alike = other["resolution"] == record["resolution"], -abs(len(other["files"]) - len(record["files"]))
                rank = thickness.moves, len(other["steps"]) > 1 or other["pending"] > 0, own, same, where is catalogue, *alike
                found.append((rank, Source(where, other["id"], thickness.name, thickness.moves, same, own)))
            steps = other["steps_thickness"]
            if steps is not None and steps.sizes == sizes:
                rank = False, False, point != "u" and point != "v", same, where is catalogue, True, 0
                found.append((rank, Source(where, other["id"], steps, False, same, point not in "uv")))
    return max(found, key=lambda each: each[0])[1] if found else None


def words(catalogue, stream, name):
    """What the page says of where the thickness is: "e3t", "e3t, in mesh_mask.nc", "" if it was not found, or None if the
    variable is not on NEMO's levels."""
    from oceanval.viewer_catalogue import _grid_sizes

    if not catalogue.nemo or _grid_sizes(catalogue.about(stream, name)) is None:
        return None
    found = source(catalogue, stream, name)
    if found is None:
        return ""
    called = found.name if not isinstance(found.name, Steps) else found.name.levels
    return called if found.same else f"{called}, in {found.file()}"


# ---- the depths at a place ----

class Cells:
    """The thickness of the cells of a column, for a viewer_point.CellData (data): what is still to be read of it for a
    plot (left), and the depths of the levels at the times that a plot is of (depths)."""

    def __init__(self, data, found, partner):
        self.data = data
        self.source = found
        # the CellData of the thickness (None: old partial steps, which are read at once)
        self.partner = partner
        # its levels from the surface down, and the variable's
        from oceanval.viewer_point import from_surface

        self.order = from_surface(data.about, range(data.about["levels"]))
        self.theirs = from_surface(partner.about, range(partner.about["levels"])) if partner is not None else None
        self.edges = data.about.get("point") == "w"
        # what is known once the column has been read: the thickness of each cell from the surface down (NaN: none), where
        # each level is in top cells, and whether the column stretches as one
        self.column = self.shares = None
        self.elastic = True
        # why it cannot be used, in words
        self.failed = None
        self._read_at = None
        # the highest and lowest of the variable's levels with data, once they are known
        self._ends = None
        self._checked_place = found.same
        self._axis = None

    # ---- its times ----

    def beside(self):
        """What is read of it in the same opening of the variable's own files (see viewer_point_read), or None."""
        axes = self.partner.spec["axes"] if self.partner is not None else []
        if not (self.source.same and self.source.moves) or axes[:1] != ["t"] or axes.count("t") > 1:
            return None
        return {"name": self.source.name, "axes": [self.theirs[0] if axis == "z" else axis for axis in axes]}

    def take(self, answer, beside):
        """Take what was read beside an answer of the variable's (see beside)."""
        self.partner.add({
            **{key: answer[key] for key in ("file", "start", "stop", "rows")},
            "levels": [self.theirs[0]], "values": [beside["values"]], "attributes": [beside["attributes"]],
        })

    def _constant(self):
        return not self.source.moves or len(self.source.catalogue.streams[self.source.stream]["steps"]) < 2

    def _when(self, files, rows):
        """When each of the variable's times is, on the axis (NaN: not known)."""
        record = self.data.catalogue.streams[self.data.stream]
        known = record, len(self.data.times)
        if self._axis is None or self._axis[0][0] is not record or self._axis[0][1] != known[1]:
            steps = self.data.steps()
            keys = steps.files * 2**32 + steps.rows
            order = np.argsort(keys)
            self._axis = known, keys[order], np.asarray(steps.times.at, dtype="float64")[order]
        _, keys, at = self._axis
        if not len(keys):
            return np.full(len(files), np.nan)
        wanted = files * 2**32 + rows
        where = np.minimum(np.searchsorted(keys, wanted), len(keys) - 1)
        return np.where(keys[where] == wanted, at[where], np.nan)

    def there(self, files, rows):
        """The (files, rows) of the thickness for those of the variable: the same, or those at the nearest time."""
        files, rows = np.asarray(files, dtype="int64"), np.asarray(rows, dtype="int64")
        if self.source.same and self.source.moves:
            return files, rows
        partner = self.partner
        if (self.data.pending() or partner.pending()) and len(partner.paths) == len(self.data.paths) and self.source.moves:
            # (until the times are known: files written as often as each other are in the same order)
            return files, rows
        steps = partner.steps()
        if self._constant() or not len(steps.files):
            first = (int(steps.files[0]), int(steps.rows[0])) if len(steps.files) else (0, 0)
            return np.full(len(files), first[0]), np.full(len(files), first[1])
        at, mine = np.asarray(steps.times.at, dtype="float64"), self._when(files, rows)
        after = np.clip(np.searchsorted(at, mine), 1, len(at) - 1)
        nearest = np.where(mine - at[after - 1] <= at[after] - mine, after - 1, after)
        nearest = np.where(np.isfinite(mine), nearest, 0)
        return steps.files[nearest], steps.rows[nearest]

    def _apart(self):
        """Whether the thickness is of other times than the variable's are."""
        if self.source.same or not self.source.moves or self.partner.pending() or self.data.pending():
            return False
        mine, theirs = self.data.steps(), self.partner.steps()
        if not len(mine.files) or not len(theirs.files) or not (mine.times.dated and theirs.times.dated):
            return False
        if len(theirs.files) == 1:
            return len(mine.files) > 1 or abs(mine.times.at[0] - theirs.times.at[0]) > 31 * 86_400_000.0
        step = max(np.median(np.diff(each.times.at)) if len(each.files) > 1 else 0.0 for each in (mine, theirs))
        ends = theirs.times.at[0] - mine.times.at[0], mine.times.at[-1] - theirs.times.at[-1]
        return bool(max(ends) > 1.5 * step)

    # ---- what is to be read ----

    def left(self, want, every=True):
        """(the partner, the viewer_point.State of what is still to be read of it) for a plot, or None if nothing is: the
        column at the time shown, the cells it is checked by at others, and, if every, the top cell at each time of a plot
        that is of all of them, and of all the depths."""
        if self.failed or self.partner is None:
            return None
        partner = self.partner
        shown = tuple(int(at[0]) for at in self.there([want.at[0]], [want.at[1]]))
        if self.column is None:
            self._read_at = self._read_at or shown
            return self._lacking([self._read_at], [self._levels()])
        if self._constant():
            return None
        some = self._sampled(want)
        # the top cell at each of them, and at the first few the ends of the rest: the one in the middle, and the lowest
        wet = np.flatnonzero(np.isfinite(self.column))
        check = [self.theirs[level] for level in dict.fromkeys((0, int(wet[len(wet) // 2]), int(wet[-1])))]
        wanted = [check if number < CHECKED else check[:1] for number in range(len(some))]
        found = self._lacking([*some, shown], [*wanted, check[:1]])
        if found is not None:
            return found
        self._check(some[:CHECKED], check)
        if not self.elastic:
            whole = [self._levels()] * (len(some) + 1)
            return self._lacking([*some, shown], whole)
        if not every or want.plot.times == "one" or want.plot.depths != "all":
            return None
        steps = self.data.steps(want.first, want.last)
        if not len(steps.files):
            return None
        files, rows = self.there(steps.files, steps.rows)
        places = np.unique(np.stack([files, rows], axis=1), axis=0)
        with partner.changed:
            partner._settle()
            state = partner.lacking(places[:, 0], places[:, 1], [self.theirs[0]])
        return None if state is None else (partner, state)

    def _levels(self):
        """The levels of a column to read: down to the lowest with data."""
        return self.theirs[:max(self.order.index(level) for level in self._ends) + 1]

    def _sampled(self, want):
        """The times (of the thickness) it is looked at at, as well as the one shown."""
        spread = self.data._spread(want, SAMPLES)
        if not spread:
            return []
        files, rows = self.there(*zip(*spread))
        found = dict.fromkeys(zip(files.tolist(), rows.tolist()))
        # (the ends first: they are the most likely to be of another state of the tide)
        found = [at for at in found if at != self._read_at]
        return [*found[-1:], *found[:-1]]

    def _lacking(self, times, levels):
        """left, for the levels wanted at each of some times."""
        partner, asked = self.partner, {}
        for time, some in zip(times, levels):
            asked.setdefault(time, set()).update(some)
        times, levels = zip(*asked.items())
        every = sorted(set().union(*levels))
        wanted = np.array([[level in some for level in every] for some in levels])
        with partner.changed:
            partner._settle()
            state = partner.lacking(np.array([file for file, _ in times]), np.array([row for _, row in times]), every, wanted)
        return None if state is None else (partner, state)

    def _values(self, files, rows, levels):
        """The thickness at some times and levels (NaN: none, or not read), in m."""
        with self.partner.changed:
            self.partner._settle()
            values, _ = self.partner._table(np.asarray(files), np.asarray(rows), list(levels))
        return np.where(values > 0, values, np.nan)

    # ---- what was found ----

    def find(self, want, ends, read):
        """Read what is needed of the thickness (left, but for that of every time), with read(partner, state), and make the
        column of it. ends: the first and last of the variable's levels with data."""
        if self.failed:
            return
        if self._ends is not None and self.column is not None and (ends[0] < self._ends[0] or ends[1] > self._ends[1]):
            # (deeper than was read)
            self.column = None
        self._ends = ends
        if self.partner is None:
            if self.column is None:
                self._settled(self._partial_steps())
            return
        if not self._checked_place:
            self._checked_place = True
            if not self._same_place():
                self.failed = "is of another grid"
                return
        if self.column is None:
            lacking = self.left(want, every=False)
            if lacking is not None:
                read(*lacking)
            self._settled(self._values([self._read_at[0]], [self._read_at[1]], self._levels())[0])
        # (once for the cells it is checked by, and once for whole columns, if they do not stretch as one. What a file that
        # cannot be read lacks is not asked for again)
        for _ in range(2):
            lacking = self.left(want, every=False)
            if lacking is not None:
                read(*lacking)

    def found(self, want):
        """Whether nothing is left to be read for a plot."""
        return self.failed is not None or (self.column is not None and self.left(want) is None)

    def _settled(self, column):
        """Make the depths of the levels from the thickness of the cells, from the surface down."""
        wet = np.flatnonzero(np.isfinite(column))
        if not len(wet) or wet[0] > 0:
            # none, or none at the top: under an ice shelf, whose depth it does not say
            self.failed = "has none there"
            return
        # (what is below the first gap is not in this column of water)
        gap = np.flatnonzero(np.diff(wet) > 1)
        column = np.where(np.arange(len(column)) <= (wet[gap[0]] if len(gap) else wet[-1]), column, np.nan)
        self.column, self.shares = column, self._down(column) / column[0]

    def _down(self, column):
        """The depth of each of the variable's levels (as the file has them) for a column of thicknesses from the surface
        down. Those it has none for go on below it as the last one that has, so that all are in order: they have no data."""
        whole = np.full(len(self.order), column[np.isfinite(column)][-1])
        whole[:len(column)] = np.where(np.isfinite(column), column, whole[:len(column)])
        under = np.cumsum(whole) - whole
        found = np.empty(len(whole))
        found[self.order] = under if self.edges else under + whole / 2
        return found

    def _check(self, times, levels):
        """Whether the cells looked at at other times stretched as the top one did."""
        places = [self.theirs.index(level) for level in levels]
        for file, row in times:
            other = self._values([file], [row], levels)[0]
            before = self.column[places]
            both = np.isfinite(other) & np.isfinite(before)
            if both[0] and np.abs(other[both] / other[0] / (before[both] / before[0]) - 1).max() > ALIKE:
                self.elastic = False

    def _partial_steps(self):
        """The thickness of the cells of a column of an old mesh file: that of the levels, the lowest cell's its own."""
        steps, catalogue = self.source.name, self.source.catalogue
        *_, rows, columns = steps.sizes
        # (its dimensions are in the same order, y and x, as the map's)
        at = [self.data.cell[dim] for dim in self.data.about["horizontal"]]
        path = catalogue.streams[self.source.stream]["files"][0]
        try:
            with LOCK:
                file = viewer_point_read.opened(path, steps[:3])
                try:
                    levels, lowest, count = (file.variable(name) for name in steps[:3])
                    column = np.asarray(levels[(0,) * (len(levels.shape) - 1)], dtype="float64")
                    lowest, count = (
                        np.asarray(each[(*(0,) * (len(each.shape) - 2), *at)]).item() for each in (lowest, count)
                    )
                finally:
                    file.close()
        except Exception:  # noqa: BLE001 - as if there were none
            return np.full(steps.sizes[0], np.nan)
        count = int(count)
        column[max(count, 0):] = np.nan
        if count > 0 and np.isfinite(lowest) and lowest > 0:
            column[count - 1] = lowest
        return np.where(column > 0, column, np.nan)

    def _same_place(self):
        """Whether the cell is at the same place in the file the thickness is in, as far as both say."""
        mine = self.data.catalogue.position(self.data.stream, self.data.names, self.data.cell)
        theirs = self.source.catalogue.position(self.source.stream, [self.source.name], self.partner.cell)
        if None in (*mine, *theirs) or not np.isfinite([*mine, *theirs]).all() or theirs == (0.0, 0.0):
            return True
        most = SAME_PLACE if self.source.own else NEAR_PLACE
        apart = abs((mine[0] - theirs[0] + 180) % 360 - 180) * np.cos(np.radians(mine[1])), abs(mine[1] - theirs[1])
        return max(apart) <= most

    # ---- the depths ----

    def depths(self, want, steps):
        """The depth of each level, in m, at the time a plot is of, or on average over its times (steps) as far as they have
        been read, or None: the thickness is not known (yet). The depths that are only names (of a plot of one or several of
        them) are the average of a few times."""
        if self.failed or self.column is None:
            return None
        if self.partner is None or self._constant():
            return self.shares * self.column[0]
        if want.plot.times == "one":
            times = [tuple(int(at[0]) for at in self.there([want.at[0]], [want.at[1]]))]
        else:
            times = list(dict.fromkeys([self._read_at, *self._sampled(want)]))
        if not self.elastic:
            files, rows = zip(*times)
            columns = self._values(files, rows, self._levels())
            columns = [self._down(column) for column in columns if np.isfinite(column[0])]
            return np.mean(columns, axis=0) if columns else self.shares * self.column[0]
        if want.plot.times != "one" and want.plot.depths == "all" and len(steps.files):
            files, rows = self.there(steps.files, steps.rows)
        else:
            files, rows = zip(*times)
        tops = self._values(files, rows, [self.theirs[0]])[:, 0]
        # (until that of the time wanted has been read, that of the time the column is of)
        return self.shares * (float(np.nanmean(tops)) if np.isfinite(tops).any() else self.column[0])

    def within(self, low, high):
        """Of the variable's levels from low to high, the first and last that have a thickness."""
        if self.column is None:
            return low, high
        lowest = int(np.flatnonzero(np.isfinite(self.column))[-1])
        wet = [level for level in self.order[:lowest + 1] if low <= level <= high]
        return (min(wet), max(wet)) if wet else (low, high)

    def note(self):
        """What the user is told of the depths, or None if they are those of the times plotted, of the variable's cells."""
        if self.failed:
            return f"The depths are the model's nominal ones, as the thickness of the cells{self._where()} {self.failed}."
        if self.column is None:
            return None
        if not self.source.moves:
            return f"The depths are those of the water at rest, from the thickness of the cells{self._where()}."
        if self._apart():
            return f"The depths are from the thickness of the cells at another time{self._where()}."
        if not self.source.own:
            return f"The depths are those of the T cell beside it{self._where()}."
        return None

    def _where(self):
        name = self.source.name if not isinstance(self.source.name, Steps) else self.source.name.levels
        return f" ({name})" if self.source.same else f" ({name} in {self.source.file()})"


NOT_FOUND = "The depths are the model's nominal ones, as no thickness of the cells (e3t) was found."
