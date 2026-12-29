"""The figures of the viewer's location plots (oceanval.viewer_point), as Bokeh
json_items.

A figure is drawn from what has been read of its plot so far, and drawn again as
more is. The page keeps the first of them, and gives it the numbers of the
later ones, so that it does not flicker and stays as the user has zoomed it:
"parts" names the models they are in (those called "pt-"), and "layout" is the same for as long as
they fit the figure there is. The axes start as long as the plot will be.

Colours follow the map: its colour map and its logarithmic scale. The limits of a
heatmap's are the pop-out's own, which start as the map's. Levels with depths of their own are at them, the surface on
top whichever way the file has them; others are only numbered. Where the output
has nothing, a line is broken and a heatmap blank.

bokeh is imported when the first figure is drawn, not with this module, which
the window imports (see viewer_plots).
"""

import json
import re
from typing import NamedTuple

import numpy as np

from oceanval.viewer_cells import _breaks
from oceanval.viewer_plots import colour_limits
from oceanval.viewer_point import depth_text, from_surface
from oceanval.viewer_times import cf_times

FONT = "Inter, Segoe UI, Helvetica Neue, Roboto, Arial, sans-serif"
INK, MUTED, RULE, GRID = "#123044", "#56717d", "#c5d7da", "#ecf3f4"
LINE = "#087f8c"
# where a heatmap has nothing: grey enough to be told from the white that is 0 on a scale of two colours
BLANK = "#d9dde0"
# the depths of a plot of several, in the order they were picked (each keeps its colour while it is shown). Any two
# next to each other are told apart with any colour vision
DEPTH_COLOURS = ("#1c6ff0", "#d93b8c", "#b98600", "#c0392b", "#0899ba", "#dd6a0c", "#17a05a", "#7c4ddb")
# the units of levels that are pressures, not depths
PRESSURE = ("pa", "hpa", "kpa", "mb", "mbar", "millibar", "millibars", "bar", "dbar", "decibar", "decibars")
# a step that is called by a number, alone or with its units or its file after it
_NUMBERED = re.compile(r"(Step )?-?[\d.]+([ ,].*)?")
# the most letters the names of steps can have together to be written along an axis
TICKS_MOST = 110
MONTHS = tuple(name[:3] for name in cf_times.MONTHS)
DAY = 86_400_000.0
# with up to this many times each has a dot; with more, only those with none beside them, which a line does not show
DOTS_MOST = 60
# with more depths than this their dots are small ones, as those near the surface are drawn on top of each other
DEPTH_DOTS_MOST = 20
# the longest name and units an axis has room for
LABEL_MOST = 60
# How the page writes a number of so many significant digits: very small and very large ones (as the largest of those
# beside it is) as so many of a power of ten. Bokeh's own would write 0.05 as 5.000e-2 and 2300.5 as 2.300e+3
NUMBER = """
const number = (value, largest, digits) => {
  const rounded = Number(value.toPrecision(digits));
  if (rounded === 0) return "0";
  if (largest >= 1e-3 && largest < 1e6) return rounded.toLocaleString("en-GB", { maximumFractionDigits: 12 }).replace("-", "\u2212");
  const power = Math.floor(Math.log10(largest) + 1e-9);
  const raised = [...String(power)].map((digit) => "\u207b\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079"["-0123456789".indexOf(digit)]);
  return `${Number((rounded / 10 ** power).toPrecision(digits))}\u00d710${raised.join("")}`.replace("-", "\u2212");
};
"""
# a line of more times than this is drawn from the lowest and highest of each few, which looks the same (from fewer
# while they are still being read, as here it is drawn again and again)
POINTS_MOST = 100_000
POINTS_READING = 20_000
# a heatmap of depth and time is drawn cell by cell up to this many, and as an image of so many columns from there on
CELLS_MOST = 20_000
COLUMNS_MOST = 12_000
COLUMNS_READING = 2_000


class Made(NamedTuple):
    """A figure; what has to be the same, beside the names of its models, for a later one's numbers to fit it; whether its
    scale is logarithmic; the limits of its colours (None: it has none); and what to say of it."""

    plot: object
    fits: list
    log: bool = False
    clim: list = None
    notes: tuple = ()


# ---- the figure and its axes ----

def _figure(x_label, y_label, x_range=None, y_range=None, when=False, log=None):
    """An empty figure with OceanVal's axes: when, the x axis is of dates; log, which axis ("x" or "y") is
    logarithmic."""
    from bokeh.plotting import figure

    ranges = {key: value for key, value in (("x_range", x_range), ("y_range", y_range)) if value is not None}
    plot = figure(
        sizing_mode="stretch_both", tools="pan,wheel_zoom,box_zoom,reset,save", active_scroll="wheel_zoom",
        x_axis_type="datetime" if when else "log" if log == "x" else "linear",
        y_axis_type="log" if log == "y" else "linear",
        x_axis_label=x_label, y_axis_label=y_label, min_border_right=16, **ranges,
    )
    plot.toolbar.logo = None
    plot.outline_line_color = None
    plot.grid.grid_line_color = GRID
    for axis in plot.axis:
        axis.axis_line_color = axis.major_tick_line_color = RULE
        axis.minor_tick_line_color = None
        axis.major_label_text_font = axis.axis_label_text_font = FONT
        axis.major_label_text_font_size, axis.axis_label_text_font_size = "12px", "13px"
        axis.major_label_text_color, axis.axis_label_text_color = MUTED, INK
        axis.axis_label_text_font_style = "normal"
    return plot


def _source(name, columns):
    from bokeh.models import ColumnDataSource

    return ColumnDataSource(columns, name=name)


def _range(name, start, end):
    from bokeh.models import Range1d

    return Range1d(float(start), float(end), name=name)


def _fit(plot, dimension, values, log, *renderers):
    """Has an axis ("x" or "y") of a figure follow the values drawn by renderers, and nothing else in it."""
    from bokeh.models import DataRange1d

    span = {}
    if not log:
        plot.axis[0 if dimension == "x" else 1].formatter = _numbers()
        # where they are all the same: a tenth of it either side
        largest = float(np.nanmax(np.abs(values)))
        span = {"default_span": 0.2 * largest} if largest > 0 else {}
    setattr(plot, f"{dimension}_range", DataRange1d(renderers=list(renderers), range_padding=0.06, **span))


def _named(about):
    """The variable, by its description if that is short enough for an axis (the pop-out's heading always has it), and
    its units as they follow a value ("" if it has none)."""
    units = f" {about['units']}" if about["units"] else ""
    name = about["long_name"] or about["name"]
    return name if len(name) + len(units) <= LABEL_MOST else about["name"], units


def _titled(about):
    """The variable and its units, for an axis."""
    name, units = _named(about)
    return f"{name} ({units[1:]})" if units else name


def _numbers():
    """The numbers of an axis of values."""
    from bokeh.models import CustomJSTickFormatter

    return CustomJSTickFormatter(code=NUMBER + "return number(tick, Math.max(...ticks.map(Math.abs)), 12);")


def _hovering(units, renderers, tooltips, **settings):
    """A tooltip, of whose fields those with the format "value" are values: written as numbers with their units, and with
    a + if they are above 0 where it is "signed"."""
    from bokeh.models import CustomJSHover, HoverTool

    value = CustomJSHover(args={"units": units}, code=NUMBER + """
        if (!Number.isFinite(value)) return "no data";
        const size = Math.abs(value);
        return (format === "signed" && value > 0 ? "+" : "") + number(value, size, Math.max(5, size > 0 ? Math.floor(Math.log10(size)) + 1 : 0)) + units;
    """)
    fields = re.findall(r"(@\w+){(?:value|signed)}", " ".join(text for _, text in tooltips))
    formatters = {**dict.fromkeys(fields, value), **settings.pop("formatters", {})}
    return HoverTool(renderers=renderers, tooltips=tooltips, formatters=formatters, **settings)


def _logarithmic(log, values):
    """Whether values can have the logarithmic scale asked for: it shows nothing of those that are not above 0."""
    return bool(log and (values > 0).any())


# ---- lines ----

def _broken(values, breaks):
    """Values with a NaN put in at the breaks, which are after some of them (all but the last can have one)."""
    return np.insert(np.asarray(values, dtype="float64"), np.flatnonzero(breaks) + 1, np.nan)


def _line(plot, source, x, y, colour=LINE):
    return plot.line(x, y, source=source, line_color=colour, line_width=2, line_join="round", line_cap="round")


def _dots(plot, source, x, y, colour=LINE, small=False):
    ring = {"size": 4.5, "line_color": None} if small else {"size": 8, "line_color": "#ffffff", "line_width": 1.5}
    return plot.scatter(x, y, source=source, fill_color=colour, **ring)


def _hover(plot, source, units, tooltips, along="x"):
    """The tooltip of the point nearest the pointer along an axis, wherever the pointer is on the other: that of a line
    nobody sees at one value ("flat"), as one through the values is broken where there are none."""
    from bokeh.models import CrosshairTool

    upright = along == "x"
    unseen = plot.line("x" if upright else "flat", "flat" if upright else "y", source=source, line_alpha=0)
    plot.add_tools(
        _hovering(units, [unseen], tooltips, mode="vline" if upright else "hline", line_policy="nearest"),
        CrosshairTool(dimensions="height" if upright else "width", line_color=MUTED, line_alpha=0.5),
    )


def _flat(values, count, log):
    """The value of the unseen line of _hover at each of count points: in the middle of those shown."""
    shown = values[values > 0] if log else values[np.isfinite(values)]
    return np.full(count, (shown.min() + shown.max()) / 2)


def _band(along, mean, low, high, breaks, log, name="pt-band", colour=LINE):
    """The ranges low to high at the points along an axis, shaded, in as many pieces as the breaks leave. On a
    logarithmic scale those from 0 or less start at the least there is above it."""
    if log:
        shown = np.concatenate([mean, low, high])
        low, high = (np.maximum(values, shown[shown > 0].min()) for values in (low, high))
    ends = np.r_[0, np.flatnonzero(breaks) + 1, len(low)]
    pieces = [slice(start, stop) for start, stop in zip(ends[:-1], ends[1:]) if stop - start > 1]
    source = _source(name, {
        "across": [np.r_[low[piece], high[piece][::-1]].tolist() for piece in pieces],
        "along": [np.r_[along[piece], along[piece][::-1]].tolist() for piece in pieces],
    })
    return {"source": source, "fill_color": colour, "fill_alpha": 0.14, "line_color": None}


def _legend(plot, items, place):
    """The names of the lines, [(name, its line)], beside a figure ("right") or over it ("above")."""
    from bokeh.models import Legend, LegendItem

    legend = Legend(
        items=[LegendItem(label=name, renderers=[line]) for name, line in items], border_line_color=None, glyph_width=18,
        spacing=4 if place == "right" else 18, padding=4, orientation="vertical" if place == "right" else "horizontal",
    )
    legend.label_text_font, legend.label_text_font_size, legend.label_text_color = FONT, "12px", INK
    plot.add_layout(legend, place)


def _alone(values, breaks):
    """Which values have none beside them, so that a line does not show them."""
    has = np.isfinite(values)
    joined = has[:-1] & has[1:] & ~breaks
    return has & ~np.r_[False, joined] & ~np.r_[joined, False]


# ---- times ----

def _daily(times):
    """Whether the times are a day or more apart, so that their dates say which is which."""
    return len(times.at) < 2 or bool(np.diff(times.at).min() >= DAY * 0.99)


def _called(times, chosen=slice(None)):
    """What the times chosen are called where the pointer is: as much of their dates as says which is which, or what steps
    with none are."""
    text = np.array(times.text, dtype=object)[chosen].tolist()
    if not times.dated:
        return text
    if _daily(times):
        return [stamp.split(" ")[0] for stamp in text]
    return text if np.diff(times.at).min() < 60_000 else [":".join(stamp.split(":")[:2]) for stamp in text]


def _gaps(times):
    """(which of the times next to each other have a hole in the output between them, how far apart they usually are):
    where most are as far apart as each other, those that are farther."""
    gaps, one = np.diff(times.at), DAY if times.dated else 1.0
    if not len(gaps):
        return np.zeros(0, dtype=bool), one
    usual = float(np.median(gaps))
    regular = (np.abs(gaps - usual) <= 0.2 * usual).mean() > 0.6
    return gaps > 1.5 * usual if regular else np.zeros(len(gaps), dtype=bool), usual or one


def _span(times):
    """An axis of times, all of the plot's."""
    start, end, usual = float(times.at[0]), float(times.at[-1]), _gaps(times)[1]
    room = max((end - start) * 0.015, min(usual, DAY) / 2)
    return _range("pt-x", start - room, end + room)


def _mark_steps(axis, times):
    """The ticks of an axis of steps that have no dates: what those are called, if there is room for that and it is more
    than a number, and else their numbers (without commas, as they can be years)."""
    from bokeh.models import BasicTicker, BasicTickFormatter, FixedTicker

    if times.dated:
        return
    axis.axis_label = times.title
    axis.formatter = BasicTickFormatter(use_scientific=False)
    axis.ticker = BasicTicker(min_interval=1 if (times.at == times.at.round()).all() else 0, num_minor_ticks=0)
    if sum(len(name) + 2 for name in times.text) <= TICKS_MOST and not all(_NUMBERED.fullmatch(name) for name in times.text):
        axis.ticker = FixedTicker(ticks=times.at.tolist())
        axis.major_label_overrides = dict(zip(times.at.tolist(), times.text))


def _when_there(times):
    """(the field, its formatter) of the time where the pointer is, for a tooltip."""
    from bokeh.models import CustomJSHover

    if times.dated:
        return "$x{%F}" if _daily(times) else "$x{%F %H:%M}", "datetime"
    nearest = """
        let near = 0;
        at.forEach((place, step) => { if (Math.abs(place - value) < Math.abs(at[near] - value)) near = step; });
        return names[near];
    """
    return "$x{custom}", CustomJSHover(args={"at": times.at.tolist(), "names": times.text}, code=nearest)


def _thin(values, most):
    """Which of a long series' times to draw: the lowest and highest of each few of them, in order."""
    count = len(values)
    if count <= most:
        return np.arange(count)
    each = int(np.ceil(2 * count / most))
    padded = np.full(-(-count // each) * each, np.nan)
    padded[:count] = values
    blocks = padded.reshape(-1, each)
    low = np.where(np.isfinite(blocks), blocks, np.inf).argmin(axis=1)
    high = np.where(np.isfinite(blocks), blocks, -np.inf).argmax(axis=1)
    first = np.arange(len(blocks)) * each
    chosen = np.unique(np.concatenate([first + low, first + high]))
    return chosen[chosen < count]


def _over_time(state, about, values, style):
    """The values at each depth (times by depths) as lines over time."""
    lines = [(level, _named(about)[0], LINE) for level in state.levels]
    if state.want.plot.depths == "some":
        order, given = from_surface(about, state.levels), style.get("colours") or {}
        lines = [
            (level, depth_text(about, level), DEPTH_COLOURS[given.get(level, order.index(level)) % len(DEPTH_COLOURS)])
            for level in state.levels
        ]
        return _lines(state.steps.times, about, values, lines, style["log"], state.complete(), "right", order)
    return _lines(state.steps.times, about, values, lines, style["log"], state.complete())


def _lines(times, about, values, lines, log, complete, legend=None, order=None, written="value"):
    """The columns of values (times by lines) over time. lines: (its key, its name, its colour) of each; legend: where their
    names are (None: nowhere); order: that of the keys in it; written: how the tooltip has the values (_hovering)."""
    units = _named(about)[1]
    # as far as anything has been read
    stop = int(np.flatnonzero(np.isfinite(values).any(axis=1))[-1]) + 1
    values = values[:stop]
    most = POINTS_MOST if complete else POINTS_READING
    chosen = np.arange(stop)
    if stop > most:
        chosen = np.unique(np.concatenate([_thin(column, most // values.shape[1]) for column in values.T]))
    holes = _gaps(times)[0][:max(stop - 1, 0)]
    # (a hole between two of the times drawn, whatever is left out between them)
    breaks = np.diff(np.r_[0, np.cumsum(holes)][chosen]) > 0
    log = _logarithmic(log, values)
    fields = [f"v{key}" for key, _, _ in lines]
    columns = {"x": times.at[chosen], **{field: column[chosen] for field, column in zip(fields, values.T)}}
    source = _source("pt-line", dict(
        columns, when=_called(times, chosen), flat=_flat(values, len(chosen), log),
    ))
    drawn = _source("pt-drawn", {key: _broken(column, breaks) for key, column in columns.items()}) if breaks.any() else source
    plot = _figure(None, _titled(about), x_range=_span(times), when=times.dated, log="y" if log else None)
    _mark_steps(plot.xaxis[0], times)
    shown, items = [], {}
    for field, (key, called, colour), column in zip(fields, lines, values.T):
        line = _line(plot, drawn, "x", field, colour)
        dotted = np.flatnonzero(np.isfinite(column) if len(times) <= DOTS_MOST else _alone(column, holes))
        dots = _source(f"pt-dots-{key}", {"x": times.at[dotted], "y": column[dotted]})
        shown += [line, _dots(plot, dots, "x", "y", colour)]
        items[key] = called, line
    _fit(plot, "y", values, log, *shown)
    order = order or list(items)
    if legend:
        _legend(plot, [items[key] for key in order], legend)
    # (beside the names of several depths there is no room for the units, which the axis has)
    tooltips = [(items[key][0], f"@v{key}{{{written}}}") for key in order]
    _hover(plot, source, "" if legend == "right" else units, [("", "@when"), *tooltips])
    notes = ()
    if stop > POINTS_MOST and complete:
        notes = ("There are too many times to draw each one, so the lowest and highest of every few are drawn.",)
    return Made(plot, [[(called, colour) for _, called, colour in lines]], log, notes=notes)


# ---- months ----

def monthly(times, values):
    """The mean of the values in each month: (years, months, means), in order, without the months of none."""
    has = np.isfinite(values)
    when = times.years[has] * 12 + times.months[has] - 1
    found, which = np.unique(when, return_inverse=True)
    means = np.bincount(which, weights=values[has], minlength=len(found)) / np.bincount(which, minlength=len(found))
    return found // 12, found % 12 + 1, means


def _month_axis(axis):
    from bokeh.models import FixedTicker

    axis.ticker = FixedTicker(ticks=list(range(1, 13)))
    axis.major_label_overrides = dict(enumerate(MONTHS, 1))


def _seasonal(state, about, values, style):
    """The mean of each month of the year over the years, and the range of the years' means."""
    years, months, means = monthly(state.steps.times, values[:, 0])
    _, units = _named(about)
    found = np.unique(months)
    these = [np.flatnonzero(months == month) for month in found]
    low, high = (np.array([rows[pick(means[rows])] for rows in these]) for pick in (np.argmin, np.argmax))
    mean = np.array([means[rows].mean() for rows in these])
    log = _logarithmic(style["log"], mean)
    # (a climatology has one of each month, so there are no years to compare)
    several = any(len(rows) > 1 for rows in these)
    source = _source("pt-line", {
        "x": found.astype("float64"), "y": mean, "flat": _flat(mean, len(mean), log), "month": [MONTHS[month - 1] for month in found],
        "low": means[low], "high": means[high], "low_year": years[low], "high_year": years[high],
    })
    breaks = np.diff(found) > 1
    drawn = _source("pt-drawn", {"x": _broken(found, breaks), "y": _broken(mean, breaks)})
    plot = _figure(None, _titled(about), x_range=_range("pt-x", 0.6, 12.4), log="y" if log else None)
    shown = []
    if several:
        shown.append(plot.patches("along", "across", **_band(found.astype("float64"), mean, means[low], means[high], breaks, log)))
    _fit(plot, "y", mean, log, *shown, _line(plot, drawn, "x", "y"), _dots(plot, source, "x", "y"))
    _month_axis(plot.xaxis[0])
    _hover(plot, source, units, [
        ("", "@month"), ("Mean", "@y{value}"), ("Lowest", "@low{value} in @low_year"),
        ("Highest", "@high{value} in @high_year"),
    ] if several else [("", "@month"), (_named(about)[0], "@y{value}")])
    return Made(plot, [], log)


def _month_by_year(state, about, values, style):
    """The mean of each month of each year."""
    from bokeh.models import BasicTicker, NumeralTickFormatter

    times = state.steps.times
    years, months, means = monthly(times, values[:, 0])
    name, units = _named(about)
    plot = _figure(
        None, None, x_range=_range("pt-x", times.years[0] - 0.5, times.years[-1] + 0.5),
        y_range=_range("pt-y", 12.5, 0.5),
    )
    mapper, clim, log, fits = _colours(plot, means, style)
    source = _source("pt-cells", {
        "left": years - 0.5, "right": years + 0.5, "top": months - 0.5, "bottom": months + 0.5, "value": means,
        "month": [f"{MONTHS[month - 1]} {year}" for year, month in zip(years, months)],
    })
    _cells(plot, source, mapper, units, [("", "@month"), (name, "@value{value}")])
    plot.xaxis.ticker = BasicTicker(min_interval=1, num_minor_ticks=0)
    plot.xaxis.formatter = NumeralTickFormatter(format="0")
    _month_axis(plot.yaxis[0])
    return Made(plot, fits, log, clim)


# ---- depths ----

class _Depths:
    """The depths of a plot on its vertical axis: where each is (at), the edges of its cell (low, high), and the ends
    of the axis (bottom, top)."""

    def __init__(self, about, levels):
        self.about, self.levels = about, list(levels)
        values = np.asarray(about["level_values"], dtype="float64")
        steps = np.diff(values)
        self.own = about.get("level_positive") is not None and np.isfinite(values).all() and bool(
            (steps > 0).all() or (steps < 0).all()
        )
        if self.own:
            down = about["level_positive"] == "down"
            edges = _breaks(values)
            if values.min() >= 0:
                # nothing is above the surface, and a cell that all but reaches it does
                top = int(edges.argmin())
                if edges[top] < 0.02 * edges.max():
                    edges[top] = 0.0
            units = about["level_units"]
            name = "Pressure" if units.lower() in PRESSURE else "Depth" if down else "Height"
            self.label = f"{name} ({units})" if units else name
        else:
            # numbered, the surface on top where it is known which end it is
            down = True
            values = np.arange(about["levels"], dtype="float64")
            if (about.get("surface_level") or 0) == about["levels"] - 1:
                values = values[::-1]
            edges = _breaks(values)
            self.label = "Layer" if about.get("mesh") else "Level"
        self.at = values[self.levels]
        self.low = np.minimum(edges[:-1], edges[1:])[self.levels]
        self.high = np.maximum(edges[:-1], edges[1:])[self.levels]
        ends = float(self.low.min()), float(self.high.max())
        self.bottom, self.top = ends[::-1] if down else ends

    def text(self):
        return np.array([depth_text(self.about, level) for level in self.levels], dtype=object)

    def range(self, room=0.0):
        """The axis' range, with some room (a share of it) past both its ends."""
        room *= self.top - self.bottom
        return _range("pt-y", self.bottom - room, self.top + room)

    def mark(self, axis):
        """The levels' numbers (or their names) on an axis they have no depths for."""
        from bokeh.models import FixedTicker

        if self.own:
            return
        every = max(1, int(np.ceil(len(self.levels) / 12)))
        axis.ticker = FixedTicker(ticks=[float(at) for at in self.at[::every]])
        names = self.about.get("level_labels")
        axis.major_label_overrides = {
            float(at): names[level] if names else str(level)
            for at, level in zip(self.at[::every], self.levels[::every])
        }


def _keep_axis(plot, span, log):
    """Has the axis of the values of a plot down the depths be of a span (CellData.span), not of what is drawn."""
    if not span[1] > span[0]:
        return
    low, high = np.log10([span[2], span[1]]) if log else span[:2]
    room = 0.06 * (high - low) or 0.1
    ends = low - room, high + room
    plot.x_range = _range("pt-values", *(np.power(10.0, ends) if log else ends))


def _down(state, about, mean, style, tooltips, more=None, span=None):
    """A line through the values at each depth, and their ranges, if more ("low" and "high") has them. The axis of the
    values follows them, or is of a span (CellData.span)."""
    axis = _Depths(about, state.levels)
    has = np.flatnonzero(np.isfinite(mean))
    at, mean = axis.at[has], mean[has]
    more = {key: column[has] for key, column in (more or {}).items()}
    log = _logarithmic(style["log"], mean)
    source = _source("pt-line", dict(more, x=mean, y=at, flat=_flat(mean, len(mean), log), depth=list(axis.text()[has])))
    breaks = np.diff(has) > 1
    drawn = _source("pt-drawn", {"x": _broken(mean, breaks), "y": _broken(at, breaks)})
    plot = _figure(_titled(about), axis.label, y_range=axis.range(room=0.02), log="x" if log else None)
    shown = []
    if more:
        shown.append(plot.patches("across", "along", **_band(at, mean, more["low"], more["high"], breaks, log)))
    shown += [_line(plot, drawn, "x", "y"), _dots(plot, source, "x", "y", small=len(state.levels) > DEPTH_DOTS_MOST)]
    _fit(plot, "x", mean, log, *shown)
    if span is not None:
        _keep_axis(plot, span, log)
    axis.mark(plot.yaxis[0])
    _hover(plot, source, _named(about)[1], [("", "@depth"), *tooltips], along="y")
    return Made(plot, [axis.label], log)


def _profile(state, about, values, style):
    """The values at each depth, at one time, on an axis of all that has been read: it stays as it is from one time to the
    next, so that they can be compared."""
    return _down(state, about, values[0], style, [(_named(about)[0], "@x{value}")], span=style["span"])


def _mean_profile(state, about, values, style):
    """The mean over time of the values at each depth, and their range."""
    has = np.isfinite(values)
    count = has.sum(axis=0)
    some = np.where(count, count, 1)
    ends = {
        "low": np.where(has, values, np.inf).min(axis=0), "high": np.where(has, values, -np.inf).max(axis=0),
    }
    return _down(
        state, about, np.where(count, np.where(has, values, 0).sum(axis=0) / some, np.nan), style,
        [("Mean", "@x{value}"), ("Lowest", "@low{value}"), ("Highest", "@high{value}")], ends,
    )


# ---- heatmaps ----

def _colours(plot, values, style):
    """The colours of a heatmap and its colour bar: (the mapper, its limits, whether it is logarithmic, what has to be
    the same for another's limits to be given to it)."""
    from bokeh.models import ColorBar, LinearColorMapper, LogColorMapper, LogTicker
    from holoviews.plotting.util import process_cmap

    log = _logarithmic(style["log"], values)
    (low, high), symmetric = colour_limits(values, style["vmin"], style["vmax"], log)
    if log:
        low = max(low, float(values[values > 0].min()))
        high = max(low, high)
    colours = style["cmap"] or ("RdBu_r" if symmetric else "viridis")
    mapper = (LogColorMapper if log else LinearColorMapper)(
        palette=process_cmap(colours, 256), low=float(low), high=float(high), nan_color=BLANK, name="pt-colours",
    )
    # (its units are in the heading of the plot, as the map's are on its panel)
    bar = ColorBar(
        color_mapper=mapper, width=14, label_standoff=8, bar_line_color=None, major_tick_line_color=None,
        major_label_text_font=FONT, major_label_text_font_size="12px", major_label_text_color=MUTED,
        **({"ticker": LogTicker()} if log else {"formatter": _numbers()}),
    )
    plot.add_layout(bar, "right")
    # where there is nothing: missing, or not read yet
    plot.background_fill_color = BLANK
    plot.grid.grid_line_color = None
    return mapper, [float(low), float(high)], log, [colours]


def _cells(plot, source, mapper, units, tooltips):
    """Cells filled with the colours of their values."""
    colour = {"field": "value", "transform": mapper}
    drawn = plot.quad(
        left="left", right="right", top="top", bottom="bottom", source=source, fill_color=colour,
        # the edges in the cell's own colour, or the background shows between the cells
        line_color=colour, line_width=1.2,
    )
    plot.add_tools(_hovering(units, [drawn], tooltips))


def _section(state, about, values, style):
    """The values at every depth over time."""
    times, axis = state.steps.times, _Depths(about, state.levels)
    name, units = _named(about)
    # each time's cell reaches half way to the next, but a hole in the output is one in the plot
    holes, usual = _gaps(times)
    half = np.where(holes, usual, np.diff(times.at)) / 2
    first, last = (half[0], half[-1]) if len(half) else (usual / 2, usual / 2)
    left, right = times.at - np.r_[first, half], times.at + np.r_[half, last]
    plot = _figure(None, axis.label, x_range=_range("pt-x", left[0], right[-1]), y_range=axis.range(), when=times.dated)
    _mark_steps(plot.xaxis[0], times)
    mapper, clim, log, fits = _colours(plot, values, style)
    axis.mark(plot.yaxis[0])
    # as many as there will be, not as there are so far
    each = state.files / max(1, state.files - len(state.waiting))
    if values.size * each <= CELLS_MOST:
        when, depth = np.array(_called(times), dtype=object), axis.text()
        rows, columns = np.nonzero(np.isfinite(values))
        source = _source("pt-cells", {
            "left": left[rows], "right": right[rows], "top": axis.high[columns], "bottom": axis.low[columns],
            "value": values[rows, columns], "when": list(when[rows]), "depth": list(depth[columns]),
        })
        _cells(plot, source, mapper, units, [("", "@when"), ("", "@depth"), (name, "@value{value}")])
        return Made(plot, ["cells", axis.label, *fits], log, clim)
    # an image for each depth, one row high, of columns evenly spaced in time: each shows the time its middle is in
    span = right[-1] - left[0]
    count = int(np.clip(
        np.ceil(span / (right - left)[right > left].min()), 1000, COLUMNS_MOST if state.complete() else COLUMNS_READING,
    ))
    middles = left[0] + (np.arange(count) + 0.5) * span / count
    which = np.clip(np.searchsorted(left, middles, side="right") - 1, 0, len(left) - 1)
    images = np.where((middles < right[which])[:, None], values[which], np.nan).astype("float32")
    alike = images.shape[1]
    source = _source("pt-cells", {
        "image": [images[:, column][None, :] for column in range(alike)], "x": [left[0]] * alike, "dw": [span] * alike,
        "y": axis.low, "dh": axis.high - axis.low, "depth": list(axis.text()),
    })
    drawn = plot.image("image", x="x", y="y", dw="dw", dh="dh", source=source, color_mapper=mapper)
    when, formatter = _when_there(times)
    plot.add_tools(_hovering(
        units, [drawn], [("", when), ("", "@depth"), (name, "@image{value}")], formatters={"$x": formatter},
    ))
    notes = ()
    if state.complete() and len(times) > 1.5 * count:
        notes = (f"{count:,} of the {len(times):,} times are drawn, as there are too many to draw each one.",)
    return Made(plot, ["images", axis.label, *fits], log, clim, notes)


BUILDERS = {
    "series": _over_time, "depths": _over_time, "seasonal": _seasonal, "monthyear": _month_by_year,
    "profile": _profile, "meanprofile": _mean_profile, "section": _section,
}


# ---- the model and the observations of a matchup ----

def _pair_names():
    """The two lines of a matchup's plots, in the order they are drawn: {key: (its name, its colour)}, as in the report's
    figures."""
    from oceanval.plotnine_figures import LINES

    return {"observation": ("Observations", LINES["Observations"]), "model": ("Model", LINES["Model"])}


def _both(plot, at, index, found, log, along, small=False):
    """Draw found, {key: (the values, their "low" and "high", if they have ranges)}, at places along an axis ("x" or "y")
    which are next to each other if the numbers of index are. Returns the renderers and the lines, by key."""
    shown, lines = [], {}
    across = "y" if along == "x" else "x"
    for key, (values, ends) in found.items():
        colour = _pair_names()[key][1]
        has = np.flatnonzero(np.isfinite(values))
        places, values = np.asarray(at, dtype="float64")[has], values[has]
        breaks = np.abs(np.diff(np.asarray(index)[has])) > 1
        if ends is not None and len(has):
            band = _band(places, values, ends[0][has], ends[1][has], breaks, log, f"pt-band-{key}", colour)
            shown.append(plot.patches(*(("along", "across") if along == "x" else ("across", "along")), **band))
        drawn = _source(f"pt-drawn-{key}", {along: _broken(places, breaks), across: _broken(values, breaks)})
        dots = _source(f"pt-dots-{key}", {along: places, across: values})
        lines[key] = _line(plot, drawn, "x", "y", colour)
        shown += [lines[key], _dots(plot, dots, "x", "y", colour, small=small)]
    return shown, lines


def _pair_hover(plot, at, found, log, words, units, along):
    """The tooltip of a plot of both: the words of the place, and each one's value there."""
    values = np.concatenate([values for values, _ in found.values()])
    source = _source("pt-line", {
        along: np.asarray(at, dtype="float64"), "flat": _flat(values, len(at), log), "place": list(words),
        **{key: values for key, (values, _) in found.items()},
    })
    tooltips = [(name, f"@{key}{{value}}") for key, (name, _) in _pair_names().items()]
    _hover(plot, source, units, [("", "@place"), *tooltips], along=along)


def _pair_seasonal(states, about, values, log):
    """The mean of each month of the year over the years, and the range of the years' means if there are several."""
    made = {key: monthly(states[key].steps.times, values[key][:, 0]) for key in values}
    found = np.unique(np.concatenate([months for _, months, _ in made.values()]))
    several = any(len(np.unique(months)) < len(months) for _, months, _ in made.values())
    both = {}
    for key, (_, months, means) in made.items():
        these = [means[months == month] for month in found]
        mean, low, high = (
            np.array([pick(some) if len(some) else np.nan for some in these]) for pick in (np.mean, np.min, np.max)
        )
        both[key] = mean, (low, high) if several else None
    log = _logarithmic(log, np.concatenate([mean for mean, _ in both.values()]))
    plot = _figure(None, _titled(about), x_range=_range("pt-x", 0.6, 12.4), log="y" if log else None)
    shown, lines = _both(plot, found, found, both, log, "x")
    _fit(plot, "y", np.concatenate([mean for mean, _ in both.values()]), log, *shown)
    _month_axis(plot.xaxis[0])
    _pair_hover(plot, found, both, log, [MONTHS[month - 1] for month in found], _named(about)[1], "x")
    return Made(plot, [], log), lines


def _pair_down(states, about, values, log, spans):
    """The values at each depth, at one time, or their mean over time with their range."""
    # the depths of either, in the order the file has them
    levels = sorted(set().union(*(state.levels for state in states.values())))
    both = {}
    for key, table in values.items():
        wide = np.full((len(table), len(levels)), np.nan)
        wide[:, [levels.index(level) for level in states[key].levels]] = table
        has = np.isfinite(wide)
        count = has.sum(axis=0)
        mean = np.where(count, np.where(has, wide, 0).sum(axis=0) / np.where(count, count, 1), np.nan)
        ends = np.where(has, wide, np.inf).min(axis=0), np.where(has, wide, -np.inf).max(axis=0)
        both[key] = mean, ends if len(table) > 1 else None
    axis = _Depths(about, levels)
    log = _logarithmic(log, np.concatenate([mean for mean, _ in both.values()]))
    plot = _figure(_titled(about), axis.label, y_range=axis.range(room=0.02), log="x" if log else None)
    shown, lines = _both(plot, axis.at, levels, both, log, "y", small=len(levels) > DEPTH_DOTS_MOST)
    _fit(plot, "x", np.concatenate([mean for mean, _ in both.values()]), log, *shown)
    if spans:
        above = [span[2] for span in spans if span[2] is not None]
        _keep_axis(plot, [min(span[0] for span in spans), max(span[1] for span in spans), min(above) if above else None], log)
    axis.mark(plot.yaxis[0])
    _pair_hover(plot, axis.at, both, log, axis.text(), _named(about)[1], "y")
    return Made(plot, [], log), lines


def draw_pair(states, read, log):
    """The figure of a plot of a matchup's model and observations together, as draw gives one: states, the viewer_point.State
    of each, and read, its CellData, by "model" and "observation"."""
    names = _pair_names()
    states = {key: states[key] for key in names}
    if any(state.levels is None or not len(state.steps.files) for state in states.values()):
        return None
    values = {key: state.drawn() for key, state in states.items()}
    if not any(np.isfinite(table).any() for table in values.values()):
        return None
    first, about = states["model"], read["model"].about
    if first.want.kind == "series":
        lines = [(key, *names[key]) for key in names]
        table = np.column_stack([values[key][:, 0] for key in names])
        complete = all(state.complete() for state in states.values())
        made = _lines(first.steps.times, about, table, lines, log, complete, "above")
    else:
        if first.want.kind == "seasonal":
            made, lines = _pair_seasonal(states, about, values, log)
        else:
            spans = [read[key].span() for key in names] if first.want.plot.times == "one" else []
            made, lines = _pair_down(states, about, values, log, [span for span in spans if span is not None])
        _legend(made.plot, [(names[key][0], line) for key, line in lines.items()], "above")
    return _finished(made, first.want.kind, [state.levels for state in states.values()], log)


def draw_bias(states, read):
    """The figure of the model less the observations of a matchup's cell over time, as draw gives one: states and read are
    those of draw_pair, of a "series" or, for a climatology, of the months ("seasonal"). It is never logarithmic."""
    from bokeh.models import Span

    model, observed = states["model"], states["observation"]
    if any(state.levels is None or not len(state.steps.files) for state in (model, observed)):
        return None
    # the times are those of one file; the reading of one of the two can be ahead of the other's
    ours, theirs = model.drawn()[:, 0], observed.drawn()[:, 0]
    count = min(len(ours), len(theirs))
    bias = np.full(len(ours), np.nan)
    bias[:count] = ours[:count].astype("float64") - theirs[:count]
    if not np.isfinite(bias).any():
        return None
    about = read["model"].about
    name = f"{about['long_name'] or about['name']} bias"
    about = dict(about, name=name, long_name=name)
    if model.want.kind == "series":
        complete = model.complete() and observed.complete()
        made = _lines(model.steps.times, about, bias[:, None], [("bias", "Bias", LINE)], False, complete, written="signed")
        plot = made.plot
    else:
        _, months, means = monthly(model.steps.times, bias)
        found = np.unique(months)
        mean = np.array([means[months == month].mean() for month in found])
        plot = _figure(None, _titled(about), x_range=_range("pt-x", 0.6, 12.4))
        source = _source("pt-line", {
            "x": found.astype("float64"), "vbias": mean, "flat": _flat(mean, len(mean), False),
            "when": [MONTHS[month - 1] for month in found],
        })
        breaks = np.diff(found) > 1
        drawn = _source("pt-drawn", {"x": _broken(found, breaks), "vbias": _broken(mean, breaks)})
        shown = [_line(plot, drawn, "x", "vbias"), _dots(plot, source, "x", "vbias")]
        _fit(plot, "y", mean, False, *shown)
        _month_axis(plot.xaxis[0])
        _hover(plot, source, _named(about)[1], [("", "@when"), ("Bias", "@vbias{signed}")])
        made = Made(plot, [])
    # 0 is marked, and always on the axis
    plot.add_layout(Span(location=0, dimension="width", line_color=MUTED, line_dash="dashed", line_width=1.2))
    zero = plot.line("x", "y", source=_source("pt-zero", {"x": [plot.x_range.start, plot.x_range.end], "y": [0.0, 0.0]}), line_alpha=0)
    plot.y_range.renderers = [*plot.y_range.renderers, zero]
    return _finished(made, model.want.kind, [state.levels for state in (model, observed)], False)


def draw(state, data, style):
    """The figure of a plot from what has been read of it (viewer_point.State, CellData), as {"item": its json_item,
    "parts", "layout" (see above), "clim": the limits of its colours (None if it has none), "notes"}, or None while
    there is nothing to draw. style: the map's "cmap" (blank: automatic) and "log", "vmin" and "vmax" (None: automatic),
    and "colours", the number of each depth's colour ({depth: number}), for a plot of several."""
    if state.levels is None or not len(state.steps.files):
        return None
    values = state.drawn()
    if not np.isfinite(values).any():
        return None
    # (a plot of one time is on an axis of all of them)
    span = data.span() if state.want.plot.times == "one" else None
    made = BUILDERS[state.want.kind](state, state.about or data.about, values, dict(style, span=span))
    return _finished(made, state.want.kind, state.levels, style["log"])


def _finished(made, kind, levels, log):
    """A figure, Made of a kind of plot at these depths, as draw gives it: log, whether a logarithmic scale was asked for."""
    from bokeh.embed import json_item

    parts = sorted(model.name for model in made.plot.references() if (model.name or "").startswith("pt-"))
    notes = list(made.notes)
    if log and not made.log:
        notes.append("There are no positive values, so the scale is not logarithmic.")
    return {
        "item": json_item(made.plot), "parts": parts, "clim": made.clim, "notes": notes,
        # (at another depth the values are others, and so is their axis)
        "layout": json.dumps([kind, levels, made.log, parts, *made.fits]),
    }
