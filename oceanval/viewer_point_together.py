"""The figures of a location of several simulations at once (the viewer's linked maps, see oceanval.viewer_linked), or of
a matchup's model and observations: what oceanval.viewer_point_plots draws of one, with each of them in it.

What is over time or down the depths has a line for each (a Model), at its own times and depths. Several depths have a
panel each, with those lines in it. A heatmap has a panel for each on one colour scale and, if there are two, one of the
first minus the second (style's "difference"). A figure is what viewer_point_plots.draw gives, whose models are named as
there: the page puts the numbers of a later one in the one shown.

One with a single year that no other has, or with months and no years, goes with the others by the month (Model.by_month, as
the page says): over time it is drawn in every year they have (in_every_year).
"""

import copy
import os
import re
from typing import NamedTuple

import numpy as np

from oceanval import viewer_point_plots as plots
from oceanval.viewer_point import depth_text, in_metres
from oceanval.viewer_point_plots import Made

# up to this many panels are one above the other; more are in two columns
STACKED_MOST = 4
# how many letters of a simulation's name there is room for: in a legend, over a panel as wide as the figure, and over
# one of two or of three side by side
NAME_MOST = {"legend": 44, 1: 52, 2: 40, 3: 26}
# and of a legend's row, with what is beside each name in it
ROW_MOST, BESIDE = 120, 7
# a time or a depth of two simulations is one place for a tooltip if it is in the cell of the other, which is this many of
# its steps wide (a little more than one, as months are not of one length)
CELL = 1.1
# depths this close (as a share, and in the axis' units) are the same
ALIKE, LEAST = 0.01, 0.01
# the plots that a single year is repeated in: those over time
REPEATED = ("series", "depths", "monthyear", "section")
# what two simulations with one resolution share at one time: its month, its day or its year (as TIME_PARTS of the page)
TIME_PARTS = ((r"monthly$", r"-?\d+-\d+"), (r"^daily$", r"-?\d+-\d+-\d+"), (r"^annual$|yearly$", r"-?\d+"))


class Model(NamedTuple):
    """One of the simulations of a plot: a key for its parts, what it is called, its colour, the viewer_point.State of its
    reading and what is known of its variable (both in the units they share), the CellData.span of its values, for a plot of
    one time, how often its output is (viewer_catalogue.resolution), what is said beside its name (its own depth, or units), whether
    it goes with the others by the month, whatever the year, and State.drawn of its state (see draw)."""

    key: str
    name: str
    colour: str
    state: object
    about: dict
    span: tuple = None
    resolution: str = ""
    beside: str = ""
    by_month: bool = False
    values: np.ndarray = None

    @property
    def times(self):
        return self.state.steps.times


# ---- what they are called ----

def fitted(names, most):
    """Names of simulations, no longer than most: what they all start and end with, which tells none of them apart, is left out of
    those of a longer one, and then their middles."""
    if max(map(len, names)) <= most:
        return list(names)
    cut = list(names)
    if len(set(names)) > 1:
        start = os.path.commonprefix(names)
        end = os.path.commonprefix([name[len(start):][::-1] for name in names])[::-1]
        # (whole words of them)
        start, end = re.match(r".*[^A-Za-z0-9]|", start).group(), re.search(r"[^A-Za-z0-9].*|$", end).group()
        kept = [name[len(start):len(name) - len(end)] for name in names]
        if all(kept):
            cut = [f"{'…' if len(start) > 1 else start}{one}{'…' if len(end) > 1 else end}" for one in kept]
    head = most * 3 // 5
    cut = [name if len(name) <= most else f"{name[:head]}…{name[head + 1 - most:]}" for name in cut]
    return cut if len(set(cut)) == len(set(names)) else list(names)


def _fitted(models, room):
    """The Models with names that fit a legend, or a panel of so many side by side."""
    names = fitted([model.name for model in models], NAME_MOST[room])
    return [model._replace(name=name + model.beside) for model, name in zip(models, names)]


def _minus_called(one, two, across):
    """What the panel of a difference is called, in two lines if there is no room for one."""
    apart = "\n" if len(one.name) + len(two.name) + 7 > {1: 120, 2: 62, 3: 32}[across] else " "
    return f"{one.name} minus{apart}{two.name}"


# ---- a single year beside others ----

def in_every_year(models):
    """The Models with those that go by_month in every year of the others."""
    others = [model for model in models if model.times.dated and not model.by_month] or [model for model in models if model.times.dated][:1]
    if not others:
        return models
    keys = {model.key for model in others}
    found = [_repeated(model, others) if model.by_month and model.key not in keys else model for model in models]
    return [model for model in found if len(model.times)]


def _repeated(model, others):
    """A Model of one year, or of months of no year, with its times and values in each year from the first month to the last of
    each of others. 29 February is its 28 February if it has none, and is left out of the years without one."""
    times, wanted, leaps = model.times, set(), set()
    for other in others:
        first, last = (int(other.times.years[at]) * 12 + int(other.times.months[at]) - 1 for at in (0, -1))
        wanted.update(range(first, last + 1))
        leaps.update(year for year, text in zip(other.times.years.tolist(), other.times.text) if "-02-29" in text)
    # (a month of no year is its middle)
    stamps = [re.match(r"-?\d+-\d+-(\d+)(.*)", text).groups() if times.dated else ("16", "") for text in times.text]
    of_month = {month: np.flatnonzero(times.months == month).tolist() for month in range(1, 13)}
    february = [int(stamps[row][0]) for row in of_month[2]]
    thirty, whole = max(february, default=0) == 30, 29 in february
    rows, texts = [], []
    for at in sorted(wanted):
        year, month = at // 12, at % 12 + 1
        called = f"{'-' if year < 0 else ''}{abs(year):04d}-{month:02d}"
        some = [(row, *stamps[row]) for row in of_month[month]]
        if month == 2 and not thirty:
            if whole and not (year % 4 == 0 and (year % 100 or year % 400 == 0)):
                some = [one for one in some if one[1] != "29"]
            elif not whole and year in leaps:
                some += [(row, "29", clock) for row, day, clock in some if day == "28"]
        rows += [row for row, _, _ in some]
        texts += [f"{called}-{day}{clock}" for _, day, clock in some]
    rows, state = np.array(rows, dtype="int64"), model.state
    steps = state.steps._replace(files=state.steps.files[rows], rows=state.steps.rows[rows], times=type(times)(texts, times.calendar))
    return model._replace(
        state=state._replace(steps=steps, values=state.values[rows], had=state.had[rows]), values=model.values[rows],
        resolution=model.resolution or "monthly",
    )


# ---- depths they can share ----

def shared_depths(abouts):
    """What is known of the variables (abouts) with their levels on one axis, None for one whose levels cannot be: as they
    are if they are all alike, else in metres, or if the first has no depths, those with as many levels as it."""
    def kind(about):
        return about.get("level_positive"), about.get("level_units"), bool(about.get("level_labels"))

    first = abouts[0]
    if first.get("level_positive") is not None and all(kind(about) == kind(first) for about in abouts):
        return list(abouts)
    if in_metres(first) is not None:
        return [in_metres(about) for about in abouts]
    return [about if kind(about) == kind(first) and about["levels"] == first["levels"] else None for about in abouts]


# ---- what is where, for a tooltip ----

def _rows(places):
    """The rows of a tooltip of several simulations: (where each is, what it is called, {key: the number of the simulation's
    point there, or -1}). places: {key: (where its points are, the start and end of the cell of each, what each is called)}.
    There is a row at each point of the finest of them, and at those of the others that have none of it in their cell."""
    held = {}
    for key, (at, low, high, words) in places.items():
        if len(at):
            order = np.argsort(at, kind="stable")
            held[key] = np.asarray(at)[order], np.asarray(low)[order], np.asarray(high)[order], np.asarray(words, dtype=object)[order], order
    if not held:
        return np.empty(0), np.empty(0, dtype=object), {key: np.empty(0, dtype="int64") for key in places}
    finest = min(held, key=lambda key: float(np.median(held[key][2] - held[key][1])))
    rows, called = held[finest][0], held[finest][3]
    for key, (at, low, high, words, _) in held.items():
        alone = np.searchsorted(rows, high, side="right") <= np.searchsorted(rows, low, side="left")
        if key != finest and alone.any():
            rows, called = np.concatenate([rows, at[alone]]), np.concatenate([called, words[alone]])
            order = np.argsort(rows, kind="stable")
            rows, called = rows[order], called[order]
    found = {}
    for key in places:
        found[key] = np.full(len(rows), -1, dtype="int64")
        if key in held:
            at, low, high, _, order = held[key]
            after = np.clip(np.searchsorted(at, rows), 1, max(len(at) - 1, 1))
            nearest = np.where(rows - at[after - 1] <= at[np.minimum(after, len(at) - 1)] - rows, after - 1, np.minimum(after, len(at) - 1))
            there = (rows >= low[nearest]) & (rows <= high[nearest])
            found[key][there] = order[nearest[there]]
    return rows, called, found


def _tooltip(plot, models, places, values, log, units, along, prefix="", suffix=""):
    """The tooltip of the lines of several: what the place is called, and each one's value there, with its own place where
    that is called something else. values: {key: those at its places}."""
    rows, words, found = _rows(places)
    if not len(rows):
        return
    columns = {along: rows, "place": list(words), "flat": plots._flat(np.concatenate(list(values.values())), len(rows), log)}
    tooltips = [("", "@place")]
    for model in models:
        at, own = found[model.key], places[model.key][3]
        there = at >= 0
        column = np.full(len(rows), np.nan)
        column[there] = np.asarray(values[model.key])[at[there]]
        columns[f"{prefix}{model.key}"] = column
        beside = [f" ({own[index]})" if index >= 0 and own[index] != word else "" for index, word in zip(at, words)]
        if any(beside):
            columns[f"beside_{model.key}"] = beside
        tooltips.append((model.name, f"@{prefix}{model.key}{{value}}" + (f"@beside_{model.key}" if any(beside) else "")))
    plots._hover(plot, plots._source(f"pt-line{suffix}", columns), units, tooltips, along=along)


# ---- one plot, or a small one for each ----

def _groups(models, style, across=1):
    """The figures of a plot of lines, [(the Models in it, the end of the names of its parts)]: one of all of them, or one for
    each (style's "apart"), so many across. Their names fit a legend, or over those."""
    if not style.get("apart"):
        return [(_fitted(models, "legend"), "")]
    return [([model], f"-{model.key}") for model in _fitted(models, across)]


def _look(style, key):
    """The style of one of them: its own "log" and "cmap", and no limits, if their variables are not the same (style's "own", by
    key), so that they have units and a scale each."""
    return dict(style, vmin=None, vmax=None, **style["own"][key]) if style.get("own") else style


def _logs(style, values):
    """Whether the axis of the values of each ({key: them}) is logarithmic: of all alike, unless their variables are not the
    same."""
    if style.get("own"):
        return {key: plots._logarithmic(_look(style, key)["log"], found) for key, found in values.items()}
    return dict.fromkeys(values, plots._logarithmic(style["log"], np.concatenate(list(values.values()))))


def _panels(figures, groups, style, dimension, across=None):
    """The figure of a plot of lines: the one there is, or a grid of those of each, with its name over each (and the units its
    values are in, if that is not along an axis: "y"). The axis of the values ("x" or "y") is one that all share, of all that is
    drawn in any, unless their variables are not the same."""
    from bokeh.models import DataRange1d

    if not style.get("apart"):
        return figures[0]
    called = []
    for plot, ([model], _) in zip(figures, groups):
        units = plots._named(model.about)[1]
        name = f"{model.name} ({units[1:]})" if units and dimension == "y" and style.get("own") else model.name
        called.append(_called(plot, name, f"panel {model.key}"))
    if not style.get("own"):
        ranges = [getattr(plot, f"{dimension}_range") for plot in figures]
        drawn = [one for one in ranges if isinstance(one, DataRange1d) and one.renderers != "auto" and one.renderers]
        # (one that is of a span is already of all of them)
        shared = ranges[0]
        if drawn:
            shared = DataRange1d(renderers=[each for one in drawn for each in one.renderers], range_padding=0.06)
            shared.default_span = max((one.default_span for one in drawn if one.default_span is not None), default=None)
        for plot in figures:
            setattr(plot, f"{dimension}_range", shared)
    return _grid(called, across)


# ---- lines ----

def _legend(plot, models, lines):
    """The names of the simulations over a figure, in as many rows as they need."""
    called = [(model.name, lines[model.key]) for model in models if model.key in lines]
    plots._legend(plot, called, "above")
    across = max(1, ROW_MOST // (max((len(name) for name, _ in called), default=0) + BESIDE))
    if across < len(called):
        # (four are two and two, not three and one)
        plot.above[-1].ncols = 2 if len(called) == 4 and across == 3 else across


def _lines(plot, models, places, found, log, along, small=False):
    """Draw found, {key: (the values, their lowest and highest or None)}, along an axis ("x" or "y") at places, {key: (where
    each is, numbers that are next to each other if they are)}. Returns the renderers and the lines, by key."""
    shown, lines = [], {}
    across = "y" if along == "x" else "x"
    for key, colour in ((model.key, model.colour) for model in models):
        (at, index), (values, ends) = places[key], found[key]
        has = np.flatnonzero(np.isfinite(values))
        where, values = np.asarray(at, dtype="float64")[has], values[has]
        breaks = np.abs(np.diff(np.asarray(index)[has])) > 1
        if ends is not None and len(has):
            band = plots._band(where, values, ends[0][has], ends[1][has], breaks, log, f"pt-band-{key}", colour)
            shown.append(plot.patches(*(("along", "across") if along == "x" else ("across", "along")), **band))
        drawn = plots._source(f"pt-drawn-{key}", {along: plots._broken(where, breaks), across: plots._broken(values, breaks)})
        dots = plots._source(f"pt-dots-{key}", {along: where, across: values})
        lines[key] = plots._line(plot, drawn, "x", "y", colour)
        shown += [lines[key], plots._dots(plot, dots, "x", "y", colour, small=small)]
    return shown, lines


def _time_words(models, chosen):
    """What the times chosen of each ({key: their numbers}) are called: by their months or years, if all are of those."""
    part = {resolution: pattern for resolution, pattern in (("monthly", r"-?\d+-\d+"), ("annual", r"-?\d+"))}.get(
        models[0].resolution if len({model.resolution for model in models}) == 1 else None,
    )
    if part is None or not all(model.times.dated for model in models):
        return {model.key: plots._called(model.times, chosen[model.key]) for model in models}
    return {
        model.key: [re.match(part, model.times.text[at]).group() for at in chosen[model.key].tolist()] for model in models
    }


def _time_range(models):
    """An axis of the times of all of them."""
    spans = [plots._span(model.times) for model in models]
    start, end = min(span.start for span in spans), max(span.end for span in spans)
    # (one that is a single time, or a few, is far from the ends of its own axis only)
    room = 0.015 * (end - start)
    first, last = min(float(model.times.at[0]) for model in models), max(float(model.times.at[-1]) for model in models)
    return plots._range("pt-x", min(start, first - room), max(end, last + room))


def _over_time(plot, models, columns, log, suffix=""):
    """The values of each at one depth ({key: those at its times}) as lines over time. Returns the lines, by key."""
    complete = all(model.state.complete() for model in models)
    most = (plots.POINTS_MOST if complete else plots.POINTS_READING) // len(models)
    chosen, shown, lines = {}, [], {}
    for model in models:
        times, column = model.times, columns[model.key]
        has = np.flatnonzero(np.isfinite(column))
        # as far as anything has been read
        stop = int(has[-1]) + 1 if len(has) else 0
        at = chosen[model.key] = plots._thin(column[:stop], most) if stop else np.zeros(0, dtype="int64")
        holes = plots._gaps(times)[0][:max(stop - 1, 0)]
        # (a hole between two of the times drawn, whatever is left out between them)
        breaks = np.diff(np.r_[0, np.cumsum(holes)][at]) > 0 if len(at) else holes
        drawn = plots._source(f"pt-drawn-{model.key}{suffix}", {
            "x": plots._broken(times.at[at], breaks), "y": plots._broken(column[at], breaks),
        })
        lines[model.key] = plots._line(plot, drawn, "x", "y", model.colour)
        dotted = np.flatnonzero(np.isfinite(column[:stop]) if len(times) <= plots.DOTS_MOST else plots._alone(column[:stop], holes))
        dots = plots._source(f"pt-dots-{model.key}{suffix}", {"x": times.at[dotted], "y": column[dotted]})
        shown += [lines[model.key], plots._dots(plot, dots, "x", "y", model.colour)]
    values = np.concatenate([columns[key][at] for key, at in chosen.items()])
    if not np.isfinite(values).any():
        return lines
    plots._fit(plot, "y", values, log, *shown)
    words, places = _time_words(models, chosen), {}
    for model in models:
        at, half = model.times.at[chosen[model.key]], CELL * plots._gaps(model.times)[1] / 2
        places[model.key] = at, at - half, at + half, words[model.key]
    _tooltip(
        plot, models, places, {key: columns[key][at] for key, at in chosen.items()}, log,
        plots._named(models[0].about)[1], "x", prefix="v", suffix=suffix,
    )
    return lines


def _series(models, style):
    """The values at one depth over time."""
    columns = {model.key: model.values[:, 0] for model in models}
    logs, x_range, first, figures = _logs(style, columns), _time_range(models), models[0], []
    groups, apart = _groups(models, style), bool(style.get("apart"))
    for group, suffix in groups:
        log = logs[group[0].key]
        plot = plots._figure(
            None, None if apart else plots._titled(first.about), x_range=x_range, when=first.times.dated, log="y" if log else None,
        )
        plots._mark_steps(plot.xaxis[0], first.times)
        lines = _over_time(plot, group, columns, log, suffix)
        if not apart:
            _legend(plot, group, lines)
        figures.append(plot)
    return Made(_panels(figures, groups, style, "y"), [list(logs.values())], any(logs.values()))


def _several(models, style):
    """The values at several depths over time: a panel for each, style's "panels" ([(what it is called, {key: the
    simulation's own level, None: it has none there})]), with a line for each simulation; or a panel for each simulation, with a
    line for each depth."""
    if style.get("apart"):
        return _several_apart(models, style)
    models = _fitted(models, "legend")
    x_range, figures, logs = _time_range(models), [], []
    for number, (called, levels) in enumerate(style["panels"]):
        columns = {
            model.key: model.values[:, model.state.levels.index(levels[model.key])]
            if levels.get(model.key) in model.state.levels else np.full(len(model.values), np.nan) for model in models
        }
        logs.append(plots._logarithmic(style["log"], np.concatenate(list(columns.values()))))
        plot = plots._figure(None, None, x_range=x_range, when=models[0].times.dated, log="y" if logs[-1] else None)
        plots._mark_steps(plot.xaxis[0], models[0].times)
        lines = _over_time(plot, models, columns, logs[-1], f"-{number}")
        figures.append(_called(plot, called, f"panel {called}"))
        if number == 0:
            _legend(plot, models, lines)
    return Made(_grid(figures), [[called for called, _ in style["panels"]], logs], any(logs))


def _several_apart(models, style):
    """_several, with a panel for each simulation: its lines are called by its own depths."""
    groups, x_range, figures, columns = _groups(models, style), _time_range(models), [], {}
    for (model,), _ in groups:
        levels = list(dict.fromkeys(at[model.key] for _, at in style["panels"] if at.get(model.key) in model.state.levels))
        columns[model.key] = {level: model.values[:, model.state.levels.index(level)] for level in levels}
    logs = _logs(style, {key: np.concatenate([*of.values(), np.empty(0)]) for key, of in columns.items()})
    for (model,), suffix in groups:
        # (each depth keeps its colour from one panel to the next)
        places = {at.get(model.key): place for place, (_, at) in reversed(list(enumerate(style["panels"])))}
        depths = [
            model._replace(key=f"{model.key}-{level}", name=depth_text(model.about, level),
                           colour=plots.DEPTH_COLOURS[places[level] % len(plots.DEPTH_COLOURS)]) for level in columns[model.key]
        ]
        log = logs[model.key]
        plot = plots._figure(None, None, x_range=x_range, when=models[0].times.dated, log="y" if log else None)
        plots._mark_steps(plot.xaxis[0], models[0].times)
        if depths:
            lines = _over_time(plot, depths, {each.key: column for each, column in zip(depths, columns[model.key].values())}, log, suffix)
            _legend(plot, depths, lines)
        figures.append(plot)
    called = [[each.name for each in models], [list(of) for of in columns.values()], list(logs.values())]
    return Made(_panels(figures, groups, style, "y"), called, any(logs.values()))


# ---- months, and depths ----

def _seasonal(models, style):
    """The mean of each month of the year over the years, and the range of the years' means if there are several."""
    made = {model.key: plots.monthly(model.times, model.values[:, 0]) for model in models}
    found = np.unique(np.concatenate([months for _, months, _ in made.values()]))
    several = any(len(np.unique(months)) < len(months) for _, months, _ in made.values())
    each = {}
    for key, (_, months, means) in made.items():
        these = [means[months == month] for month in found]
        mean, low, high = (
            np.array([pick(some) if len(some) else np.nan for some in these]) for pick in (np.mean, np.min, np.max)
        )
        each[key] = mean, (low, high) if several else None
    values = {key: mean for key, (mean, _) in each.items()}
    at, words = found.astype("float64"), [plots.MONTHS[month - 1] for month in found]
    places, x_range = dict.fromkeys(values, (at, at - 0.5, at + 0.5, words)), plots._range("pt-x", 0.6, 12.4)
    across, apart = _beside(models), bool(style.get("apart"))
    logs, groups, figures = _logs(style, values), _groups(models, style, across), []
    for group, suffix in groups:
        about, log, these = group[0].about, logs[group[0].key], {model.key: values[model.key] for model in group}
        plot = plots._figure(None, None if apart else plots._titled(about), x_range=x_range, log="y" if log else None)
        shown, lines = _lines(plot, group, dict.fromkeys(values, (found, found)), each, log, "x")
        plots._month_axis(plot.xaxis[0])
        every = np.concatenate(list(these.values()))
        if np.isfinite(every).any():
            plots._fit(plot, "y", every, log, *shown)
            _tooltip(plot, group, places, these, log, plots._named(about)[1], "x", suffix=suffix)
        if not apart:
            _legend(plot, group, lines)
        figures.append(plot)
    return Made(_panels(figures, groups, style, "y", across), [list(logs.values())], any(logs.values()))


def _beside(models):
    """How many small plots there are across, of those that are as well beside each other as not."""
    return 2 if len(models) > 3 else len(models)


def _depth_range(axes, room=0.0):
    """An axis of the depths of all of them (viewer_point_plots._Depths)."""
    down = axes[0].bottom > axes[0].top
    bottom = (max if down else min)(axis.bottom for axis in axes)
    top = (min if down else max)(axis.top for axis in axes)
    room *= top - bottom
    return plots._range("pt-y", bottom - room, top + room)


def _down(models, style):
    """The values at each depth, at one time, or their mean over time with their range."""
    axes = {model.key: plots._Depths(model.about, model.state.levels) for model in models}
    each = {}
    for model in models:
        has = np.isfinite(model.values)
        count = has.sum(axis=0)
        mean = np.where(count, np.where(has, model.values, 0).sum(axis=0) / np.where(count, count, 1), np.nan)
        ends = np.where(has, model.values, np.inf).min(axis=0), np.where(has, model.values, -np.inf).max(axis=0)
        each[model.key] = mean, ends if len(model.values) > 1 else None
    values = {key: mean for key, (mean, _) in each.items()}
    places = {key: (one.at, one.low, one.high, one.text()) for key, one in axes.items()}
    y_range, across, apart = _depth_range(list(axes.values()), 0.02), _beside(models), bool(style.get("apart"))
    logs, groups, figures = _logs(style, values), _groups(models, style, across), []
    for group, suffix in groups:
        first, axis, log = group[0], axes[group[0].key], logs[group[0].key]
        plot = plots._figure(plots._titled(first.about), axis.label, y_range=y_range, log="x" if log else None)
        shown, lines = _lines(
            plot, group, {key: (one.at, one.levels) for key, one in axes.items()}, each, log, "y",
            small=max(len(one.levels) for one in axes.values()) > plots.DEPTH_DOTS_MOST,
        )
        these = {model.key: values[model.key] for model in group}
        every = np.concatenate(list(these.values()))
        if np.isfinite(every).any():
            plots._fit(plot, "x", every, log, *shown)
            _tooltip(plot, group, places, these, log, plots._named(first.about)[1], "y", suffix=suffix)
        # (of those whose axis it is)
        spans = [model.span for model in (group if style.get("own") else models) if model.span is not None]
        if first.state.want.plot.times == "one" and spans:
            above = [span[2] for span in spans if span[2] is not None]
            ends = [min(span[0] for span in spans), max(span[1] for span in spans), min(above) if above else None]
            plots._keep_axis(plot, ends, log, "pt-values" + (suffix if style.get("own") else ""))
        axis.mark(plot.yaxis[0])
        if not apart:
            _legend(plot, group, lines)
        figures.append(plot)
    labels = [axes[group[0].key].label for group, _ in groups]
    return Made(_panels(figures, groups, style, "x", across), [labels, list(logs.values())], any(logs.values()))


# ---- heatmaps ----

def _called(plot, called, name):
    """A panel with its name over it, which the page tells it from the others by."""
    from bokeh.models import Title

    # (not the figure's own title, which would be above a legend)
    plot.name = name
    plot.add_layout(Title(
        text=called, text_font=plots.FONT, text_font_size="13px", text_font_style="bold", text_color=plots.INK, standoff=6,
    ), "above")
    # (so that the frames are one above the other)
    plot.min_border_left = 64
    return plot


def _panel_ranges(spans):
    """The time axis of each panel, given where each one's times start and end ({key: (start, end)}): one that all share,
    unless more than half of it would be empty (runs of centuries far apart), when each has its own."""
    start, end = min(first for first, _ in spans.values()), max(last for _, last in spans.values())
    covered, reached = 0, start
    for first, last in sorted(spans.values()):
        covered += max(0, last - max(first, reached))
        reached = max(reached, last)
    if covered < (end - start) / 2:
        return {key: plots._range(f"pt-x-{key}", *span) for key, span in spans.items()}
    return dict.fromkeys(spans, plots._range("pt-x", start, end))


def _grid(figures, across=None):
    """Panels in rows of so many (by default one above the other, or two across if they are many), with one toolbar. An
    axis they share is marked on the outer ones alone."""
    from bokeh.layouts import gridplot

    across = across or (1 if len(figures) <= STACKED_MOST else 2)
    shared = all(plot.x_range is figures[0].x_range for plot in figures)
    for number, plot in enumerate(figures):
        plot.xaxis.visible = not shared or number + across >= len(figures)
    grid = gridplot(
        figures, ncols=across, sizing_mode="stretch_both", toolbar_location="right", merge_tools=True, toolbar_options={"logo": None},
    )
    # (a figure is white all over, its toolbar too, on a dark page as on a light one)
    grid.styles = {"background-color": "white"}
    return grid


def _difference_mapper(values):
    """The colours of a difference: blue below 0 and red above it, as far either way."""
    top = float(np.nanmax(np.abs(values))) or 1.0
    return plots._mapper(values, {"log": False, "vmin": -top, "vmax": top, "cmap": "RdBu_r"}, "pt-colours-difference")[0]


def _mappers(values, style):
    """The colours of the values of each ({key: them}): ({key: (its mapper, whether that is logarithmic)}, the limits, what has to be the
    same for later ones to fit): one for all of them, or if their variables are not the same one each, with no limits to tell."""
    if not style.get("own"):
        mapper, clim, log, fits = plots._mapper(np.concatenate(list(values.values())), style)
        return dict.fromkeys(values, (mapper, log)), clim, fits
    made = {
        key: plots._mapper(found if np.isfinite(found).any() else np.zeros(1), _look(style, key), f"pt-colours-{key}")
        for key, found in values.items()
    }
    return {key: (mapper, log) for key, (mapper, _, log, _) in made.items()}, None, [[log, *fits] for _, _, log, fits in made.values()]


def _with_units(model, style):
    """What the panel of a heatmap is called: with the units of its colours, if each has its own."""
    units = plots._named(model.about)[1] if style.get("own") else ""
    return f"{model.name} ({units[1:]})" if units else model.name


def _minus(style, models):
    """The two Models of the difference, or None if there is none to show."""
    asked = [next((model for model in models if model.key == key), None) for key in style.get("difference") or ()]
    return asked if len(asked) == 2 and None not in asked else None


def _month_by_year(models, style):
    """The mean of each month of each year of each, and their difference in the months that both have."""
    made = {model.key: plots.monthly(model.times, model.values[:, 0]) for model in models}
    ranges = _panel_ranges({model.key: (model.times.years[0] - 0.5, model.times.years[-1] + 0.5) for model in models})
    y_range = plots._range("pt-y", 12.5, 0.5)
    colours, clim, fits = _mappers({key: means for key, (_, _, means) in made.items()}, style)
    figures, notes = [], []
    pair = _minus(style, models)
    months = [made[model.key][0] * 12 + made[model.key][1] for model in pair or ()]
    shared = np.intersect1d(*months, return_indices=True)[1:] if pair else None
    if pair and not len(shared[0]):
        notes.append("There is no month that both have, so there is no difference to show.")
        pair = None
    count = len(models) + (pair is not None)
    across = 2 if count > 3 else count
    models = _fitted(models, across)

    def panel(called, key, found, about, colours, log=False, written="value"):
        # (where there is a difference there are times that both have, so one axis)
        plot = plots._figure(None, None, x_range=ranges.get(key) or ranges[models[0].key], y_range=y_range)
        plots._month_cells(plot, f"pt-cells-{key}", *found, colours, plots._named(about)[1], called, written)
        plots._colour_bar(plot, colours, log)
        figures.append(_called(plot, called, f"panel {key}"))

    for model in models:
        panel(_with_units(model, style), model.key, made[model.key], model.about, *colours[model.key])
    if pair is not None:
        (one, two), (first, second) = _minus(style, models), shared
        less = made[one.key][2][first] - made[two.key][2][second]
        panel(_minus_called(one, two, across), "difference", (made[one.key][0][first], made[one.key][1][first], less), one.about,
              _difference_mapper(less), written="signed")
    return Made(_grid(figures, across), fits, any(log for _, log in colours.values()), clim, notes)


def _monthly(model):
    """Whether a Model has a time for a month (or the one time it has)."""
    return not model.resolution or model.resolution.endswith("monthly")


def _month_numbers(times):
    """The month each of the times is in, counted from year 0."""
    return times.years * 12 + times.months


def _month_means(model):
    """A Model with the mean of its values in each month of its times."""
    _, first, which = np.unique(_month_numbers(model.times), return_index=True, return_inverse=True)
    order = np.argsort(first)
    which = np.argsort(order)[which]
    has, count, total = np.isfinite(model.values), *(np.zeros((len(first), model.values.shape[1])) for _ in range(2))
    np.add.at(count, which, has)
    np.add.at(total, which, np.where(has, model.values, 0))
    values = np.where(count, total / np.where(count, count, 1), np.nan)
    steps = model.state.steps._replace(times=_some(model.times, first[order]))
    return model._replace(state=model.state._replace(steps=steps), values=values, resolution="monthly")


def same_times(one, two):
    """The numbers of the times that two Models share, (the first's, the second's), or in words why there are none: by the
    month, the day or the year where both have output as often, as the page matches the maps, else by the nearest. Of two that
    go by the month, each time of the finer goes with the month of the other."""
    none = "There is no time that both have, so there is no difference to show."
    ours, theirs = one.times, two.times
    unlike = one.resolution and two.resolution and one.resolution != two.resolution
    if unlike and not (one.by_month or two.by_month):
        return f"{one.name} is {one.resolution} and {two.name} is {two.resolution}, so there is no difference to show."
    if unlike and _monthly(one) != _monthly(two):
        months = [_month_numbers(times) for times in (ours, theirs)]
        coarse = 0 if _monthly(one) else 1
        whole, first = np.unique(months[coarse], return_index=True)
        place = np.minimum(np.searchsorted(whole, months[1 - coarse]), len(whole) - 1)
        fine = np.flatnonzero(whole[place] == months[1 - coarse])
        found = [fine, first[place[fine]]]
        return (found[::-1] if coarse == 0 else found) if len(fine) else none
    part = None if unlike else next((part for name, part in TIME_PARTS if re.search(name, one.resolution or two.resolution or "monthly")), None)
    if not (ours.dated and theirs.dated):
        part = r".*" if ours.dated == theirs.dated else None
        if part is None:
            return none
    if part is not None:
        firsts = []
        for times in (ours, theirs):
            found = {}
            for number, text in enumerate(times.text):
                found.setdefault(re.match(part, text).group(), number)
            firsts.append(found)
        shared = [key for key in firsts[0] if key in firsts[1]]
        found = [np.array([each[key] for key in shared], dtype="int64") for each in firsts]
    else:
        after = np.clip(np.searchsorted(theirs.at, ours.at), 1, max(len(theirs) - 1, 1))
        after = np.minimum(after, len(theirs) - 1)
        before = np.maximum(after - 1, 0)
        nearest = np.where(np.abs(theirs.at[before] - ours.at) <= np.abs(theirs.at[after] - ours.at), before, after)
        near = np.abs(theirs.at[nearest] - ours.at) <= 0.51 * max(plots._gaps(ours)[1], plots._gaps(theirs)[1])
        found = [np.flatnonzero(near), nearest[near]]
    return found if len(found[0]) else none


def _some(times, chosen):
    """A Times of some of another's."""
    found = copy.copy(times)
    found.text = [times.text[number] for number in chosen.tolist()]
    found.at, found.years, found.months = times.at[chosen], times.years[chosen], times.months[chosen]
    return found


def at_depths_of(axis, values, wanted):
    """Values (times by the depths of axis, a _Depths) at the depths of another, between those of its own: (times by those,
    whether any is). One above the highest has its value, as one in the lowest cell has that of the lowest; below that is
    none."""
    # (as numbers that go up downwards)
    down = 1.0 if axis.bottom > axis.top else -1.0
    order = np.argsort(down * axis.at)
    at, sought = (down * axis.at)[order], down * wanted.at
    near = np.maximum(ALIKE * np.abs(sought), LEAST)
    place = np.interp(sought, at, np.arange(len(at)))
    whole = np.rint(place).astype("int64")
    place = np.where(np.abs(at[whole] - sought) <= near, whole, place)
    before, share = np.floor(place).astype("int64"), place % 1
    after = np.minimum(before + 1, len(at) - 1)
    values = values[:, order]
    found = np.where(share > 0, values[:, before] * (1 - share) + values[:, after] * share, values[:, before])
    inside = sought <= down * axis.bottom + near
    return np.where(inside, found, np.nan), bool((inside & (share > 0)).any())


def _less(one, two, axes):
    """The first's values less the second's at every depth, over the times that both have, at the depths of the one with fewer:
    (its Times, the _Depths, the values, what to say of it), or in words why there is none."""
    notes = []
    if (one.by_month or two.by_month) and _monthly(one) != _monthly(two):
        # (a year of days beside months: the mean of each of its months)
        single = one if one.by_month else two
        if not _monthly(single):
            one, two = (_month_means(model) if model is single else model for model in (one, two))
            notes.append(f"For the difference, {single.name} is averaged over each month.")
    pairs = same_times(one, two)
    if isinstance(pairs, str):
        return pairs
    coarse, fine = sorted((one, two), key=lambda model: len(axes[model.key].levels))
    axis = axes[coarse.key]
    values = {model.key: model.values[numbers] for model, numbers in zip((one, two), pairs)}
    values[fine.key], between = at_depths_of(axes[fine.key], values[fine.key], axis)
    if between:
        notes.append(f"For the difference, {fine.name} is interpolated to the depths of {coarse.name}.")
    # (each time once: the months of one can be there for many days of the other)
    clock = 0 if len(np.unique(pairs[0])) == len(pairs[0]) else 1
    return _some((one, two)[clock].times, pairs[clock]), axis, values[one.key].astype("float64") - values[two.key], notes


def _section(models, style):
    """The values at every depth over time of each, and their difference."""
    across = 2 if len(models) > 3 else 1
    models = _fitted(models, across)
    axes = {model.key: plots._Depths(model.about, model.state.levels) for model in models}
    reach = {model.key: plots._reach(model.times) for model in models}
    ranges = _panel_ranges({key: (left[0], right[-1]) for key, (left, right) in reach.items()})
    y_range = _depth_range(list(axes.values()))
    scales, clim, fits = _mappers({model.key: model.values.ravel() for model in models}, style)
    figures, ways, notes = [], [], []

    def panel(called, key, times, axis, values, about, colours, log=False, complete=True, each=1.0, written="value"):
        plot = plots._figure(None, axis.label, x_range=ranges.get(key) or ranges[models[0].key], y_range=y_range, when=times.dated)
        plots._mark_steps(plot.xaxis[0], times)
        named = called, plots._named(about)[1]
        way, said = plots._section_cells(plot, f"pt-cells-{key}", times, axis, values, colours, named, complete, each, written)
        plots._colour_bar(plot, colours, log)
        axis.mark(plot.yaxis[0])
        ways.append(way)
        notes.extend(note for note in said if note not in notes)
        figures.append(_called(plot, called, f"panel {key}"))

    for model in models:
        state = model.state
        each = state.files / max(1, state.files - len(state.waiting))
        panel(_with_units(model, style), model.key, model.times, axes[model.key], model.values, model.about, *scales[model.key], state.complete(), each)
    pair = _minus(style, models)
    if pair is not None:
        less, complete = _less(*pair, axes), all(model.state.complete() for model in pair)
        if isinstance(less, str) or not np.isfinite(less[2]).any():
            if complete:
                notes.append(less if isinstance(less, str) else "There is no place where both have a value, so there is no difference to show.")
        else:
            times, axis, values, said = less
            panel(_minus_called(*pair, across), "difference", times, axis, values, pair[0].about, _difference_mapper(values), complete=complete, written="signed")
            notes.extend(said)
    return Made(_grid(figures, across), [ways, axes[models[0].key].label, *fits], any(log for _, log in scales.values()), clim, notes)


BUILDERS = {
    "series": _series, "depths": _several, "seasonal": _seasonal, "monthyear": _month_by_year,
    "profile": _down, "meanprofile": _down, "section": _section,
}


def draw(models, style):
    """The figure of a plot of several Models from what has been read of them, as viewer_point_plots.draw gives one, or None
    while there is nothing to draw. style: "log", the "cmap", "vmin" and "vmax" of a heatmap (as there), the keys of the two of
    its "difference", if it is to have one, the "panels" of several depths (_several), the "months" of the year that a mean
    is over (none: all of them), whether lines are "apart", in a small plot for each, and, if their variables are not the same,
    the "log" and "cmap" of each, "own" ({key: them}): they are then apart, with units and a scale each."""
    if any(model.state.levels is None or not len(model.state.steps.files) for model in models):
        return None
    models = [model._replace(values=model.state.drawn()) for model in models]
    if not models or not any(np.isfinite(model.values).any() for model in models):
        return None
    kind = models[0].state.want.kind
    if kind in REPEATED:
        models = in_every_year(models)
    if style.get("months"):
        models = [
            model._replace(values=np.where(np.isin(model.times.months, style["months"])[:, None], model.values, np.nan)) for model in models
        ]
    made = BUILDERS[kind](models, style)
    return plots._finished(made, kind, [model.state.levels for model in models], style["log"])


def pair_of(states, read):
    """The Models of a matchup's observations and model, from the viewer_point.State of each and its CellData, by
    "observation" and "model", in the colours of the report's figures."""
    from oceanval.plotnine_figures import LINES

    about, one = read["model"].about, states["model"].want.plot.times == "one"
    return [
        Model(key, name, LINES[name], states[key], about, read[key].span() if one else None)
        for key, name in (("observation", "Observations"), ("model", "Model"))
    ]

