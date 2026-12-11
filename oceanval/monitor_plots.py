"""The figures of the simulation monitor's report (see oceanval.monitor_report),
drawn with plotnine from what the monitor keeps of each time step (see
oceanval.sim_monitor.load_series): the surface mean through time, the minimum and
maximum over every level and cell, and the surface means of all the variables
side by side, coloured by what the checks found.

Times are drawn as years with a fraction (oceanval.monitor_checks.decimal_year),
so a model's own calendar (360 days, no leap years) needs no dates.
"""

import calendar
import math

import pandas as pd

from oceanval import figure_labels, monitor_checks
from oceanval import plotnine_figures as pf

# the colour of a variable's line by what the checks found
STATUS_COLOURS = {
    monitor_checks.OK: pf.OBS,
    monitor_checks.WAITING: pf.BAND,
    monitor_checks.WATCH: "#d9952b",
    monitor_checks.RUNNING_AWAY: pf.MODEL,
}
EACH_STEP = "Each time step"
RUNNING_MEAN = "12-month running mean"
# the months of output a running mean is drawn from
RUNNING_MEAN_FROM = 24
# the figures' sizes in pixels: as wide as the report's column, so their text is the size it is drawn
WIDTH = 740
SERIES_HEIGHT = 320
EXTREMES_HEIGHT = 460
# a physical limit is drawn when the values come this near it, as a share of their own range
LIMIT_NEAR = 0.25
# the credible bounds (see oceanval.monitor_bounds): a solid line, always drawn where there are bounds
BOUND_COLOUR = "#2f6db5"
BOUND_SIZE = 0.8


def label_of(entry):
    """The axis title of a variable of the monitor: its name and units."""
    name = figure_labels.name(entry.get("preset") or entry["name"], entry["name"])
    return figure_labels.label(name, entry.get("units") or None)


def time_axis(first, last):
    """(breaks, labels) of a time axis from first to last (years with a
    fraction): years when there are enough of them, else months."""
    span = last - first
    if span >= 3:
        step = max(1, math.ceil(span / 8))
        years = list(range(math.ceil(first - 1e-9), math.floor(last + 1e-9) + 1, step))
        return [float(year) for year in years], [str(year) for year in years]
    step = 1 if span <= 0.75 else 3 if span <= 1.75 else 6
    breaks, labels = [], []
    year, month = math.floor(first), 1
    while year + (month - 1) / 12 <= last + 1e-9:
        when = year + (month - 1) / 12
        if when >= first - 1 / 12 - 1e-9 and (month - 1) % step == 0:
            breaks.append(when)
            labels.append(f"{calendar.month_abbr[month]} {year}" if month == 1 or not breaks[:-1] else calendar.month_abbr[month])
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return breaks, labels


def _time_scale(frame):
    from plotnine import scale_x_continuous

    first, last = float(frame["when"].min()), float(frame["when"].max())
    breaks, labels = time_axis(first, last)
    pad = max((last - first) * 0.02, 1 / 24)
    return scale_x_continuous(breaks=breaks, labels=labels, limits=(first - pad, last + pad), name="")


def running_mean(frame):
    """The 12-month running mean of the surface mean, at the middle of each
    twelve months: a frame of when and mean, empty with too little output."""
    values = frame.dropna(subset=["mean"])
    monthly = values.groupby(["year", "month"], as_index=False)["mean"].mean().sort_values(["year", "month"])
    if len(monthly) < RUNNING_MEAN_FROM:
        return pd.DataFrame({"when": [], "mean": []})
    index = monthly["year"] * 12 + monthly["month"] - 1
    whole = pd.Series(monthly["mean"].to_numpy(), index=index).reindex(range(int(index.min()), int(index.max()) + 1))
    rolled = whole.rolling(12).mean().dropna()
    # twelve months ending with month i are centred on the start of month i - 5
    return pd.DataFrame({"when": [(i - 5) / 12 for i in rolled.index], "mean": rolled.to_numpy()})


def series_plot(frame, label):
    """The surface mean at each time step, with its 12-month running mean
    once there are two years of output."""
    from plotnine import aes, geom_line, geom_point, ggplot, labs, scale_colour_manual, scale_size_manual, theme

    each = frame.dropna(subset=["mean"])[["when", "mean"]].assign(series=EACH_STEP)
    rolled = running_mean(frame).assign(series=RUNNING_MEAN)
    data = pd.concat([each, rolled], ignore_index=True) if len(rolled) else each
    data["series"] = pd.Categorical(data["series"], [EACH_STEP, RUNNING_MEAN])
    plot = (
        ggplot(data, aes("when", "mean", colour="series", size="series"))
        + geom_line()
        + scale_colour_manual(values={EACH_STEP: pf.BAND if len(rolled) else pf.OBS, RUNNING_MEAN: pf.MODEL}, name="")
        + scale_size_manual(values={EACH_STEP: 0.6, RUNNING_MEAN: 1.1}, name="")
        + _time_scale(frame)
        + labs(y=label)
        + pf.theme_oceanval(11)
        + theme(legend_position="top" if len(rolled) else "none")
    )
    if len(each) < 3:
        plot = plot + geom_point(size=2)
    return plot


def _near(values, limit, above):
    """Whether values come near limit (or pass it): within LIMIT_NEAR of their own range."""
    low, high = float(values.min()), float(values.max())
    reach = LIMIT_NEAR * max(high - low, abs(limit) * 0.01, 1e-12)
    return high >= limit - reach if above else low <= limit + reach


def limits_drawn(frame, limits=(None, None)):
    """The physical limits (limits: lowest, highest) drawn in extremes_plot:
    [{"what": "Maximum" or "Minimum", "limit": its value}], each only where
    the values come near it."""
    values = frame.dropna(subset=["min", "max"])
    low, high = limits
    lines = []
    if high is not None and len(values) and _near(values["max"], high, True):
        lines.append({"what": "Maximum", "limit": high})
    if low is not None and len(values) and _near(values["min"], low, False):
        lines.append({"what": "Minimum", "limit": low})
    return lines


def bounds_drawn(bounds):
    """The credible bounds ((lowest, highest), or None) drawn in extremes_plot:
    [{"what": "Maximum" or "Minimum", "bound": its value}], the highest on the
    maximum's panel and the lowest on the minimum's."""
    if bounds is None:
        return []
    low, high = bounds
    return [{"what": "Maximum", "bound": float(high)}, {"what": "Minimum", "bound": float(low)}]


def extremes_plot(frame, label, limits=(None, None), bounds=None):
    """The maximum and the minimum over every level and cell at each time
    step, one above the other, each on its own scale, with the physical limit
    of the variable (limits, lowest and highest) as a dashed line where the
    values come near it, and its credible bounds (bounds, (lowest, highest), or
    None) as solid lines: the highest with the maximum, the lowest with the
    minimum."""
    from plotnine import aes, facet_wrap, geom_hline, geom_line, geom_point, ggplot, labs, theme

    values = frame.dropna(subset=["min", "max"])
    data = pd.concat(
        [
            values[["when"]].assign(value=values["max"], what="Maximum"),
            values[["when"]].assign(value=values["min"], what="Minimum"),
        ],
        ignore_index=True,
    )
    data["what"] = pd.Categorical(data["what"], ["Maximum", "Minimum"])
    plot = (
        ggplot(data, aes("when", "value"))
        + geom_line(colour=pf.OBS, size=0.7)
        + facet_wrap("what", ncol=1, scales="free_y")
        + _time_scale(frame)
        + labs(y=label)
        + pf.theme_oceanval(11)
        + theme(legend_position="none")
    )
    if len(values) < 3:
        plot = plot + geom_point(colour=pf.OBS, size=2)
    lines = limits_drawn(frame, limits)
    if lines:
        marks = pd.DataFrame(lines)
        marks["what"] = pd.Categorical(marks["what"], ["Maximum", "Minimum"])
        plot = plot + geom_hline(aes(yintercept="limit"), data=marks, colour=pf.MODEL, linetype="dashed", size=0.7)
    credible = bounds_drawn(bounds)
    if credible:
        marks = pd.DataFrame(credible)
        marks["what"] = pd.Categorical(marks["what"], ["Maximum", "Minimum"])
        plot = plot + geom_hline(aes(yintercept="bound"), data=marks, colour=BOUND_COLOUR, size=BOUND_SIZE)
    return plot


def panel_title(entry):
    """A variable's panel in the summary's figure: its name, and what was found if anything was."""
    if entry["status"] in (monitor_checks.WATCH, monitor_checks.RUNNING_AWAY):
        return f"{entry['name']}: {monitor_checks.TITLES[entry['status']].lower()}"
    return entry["name"]


def overview_columns(count):
    return 1 if count == 1 else 2 if count <= 4 else 3


# what the summary's figures draw of each variable: the column of its rows, and the axis title
OVERVIEWS = {"mean": "Surface mean", "max": "Maximum", "min": "Minimum"}


def overview_bounds(entries, column):
    """The credible bound drawn in each panel of overview_plot of column ("max":
    the highest, "min": the lowest; none for "mean"): {key: value}."""
    from oceanval import monitor_bounds

    if column not in ("max", "min"):
        return {}
    drawn = {}
    for entry in entries:
        pair = monitor_bounds.usable(entry.get("bounds"))
        if pair is not None:
            drawn[entry["key"]] = pair[1] if column == "max" else pair[0]
    return drawn


def overview_plot(entries, frames, column="mean"):
    """One number of every variable through time (column: its surface
    "mean", or its "max" or "min" over every level and cell), a panel each on
    its own scale, its line coloured by what the checks found. entries are the
    variables (of monitor.json), frames their rows by key. The panels of the
    maximum and the minimum have the variable's credible upper or lower bound
    as a solid line, where it has one."""
    from plotnine import aes, facet_wrap, geom_hline, geom_line, ggplot, labs, scale_colour_manual, theme

    bound_of = overview_bounds(entries, column)
    marks = []
    parts = []
    titles = []
    for entry in entries:
        frame = frames.get(entry["key"])
        if frame is None or not len(frame.dropna(subset=[column])):
            continue
        title = panel_title(entry)
        titles.append(title)
        parts.append(frame.dropna(subset=[column])[["when"]].assign(
            value=frame.dropna(subset=[column])[column], panel=title, status=entry["status"]
        ))
        if entry["key"] in bound_of:
            marks.append({"panel": title, "bound": bound_of[entry["key"]]})
    if not parts:
        return None
    data = pd.concat(parts, ignore_index=True)
    data["panel"] = pd.Categorical(data["panel"], titles)
    plot = (
        ggplot(data, aes("when", "value", colour="status"))
        + geom_line(size=0.7)
        + facet_wrap("panel", ncol=overview_columns(len(titles)), scales="free_y")
        + scale_colour_manual(values=STATUS_COLOURS)
        + _time_scale(data)
        + labs(y=OVERVIEWS[column])
        + pf.theme_oceanval(10)
        + theme(legend_position="none")
    )
    if marks:
        lines = pd.DataFrame(marks)
        lines["panel"] = pd.Categorical(lines["panel"], titles)
        plot = plot + geom_hline(aes(yintercept="bound"), data=lines, colour=BOUND_COLOUR, size=BOUND_SIZE, inherit_aes=False)
    return plot


def overview_size(count):
    """(width, height) in pixels of the summary's figure of count variables."""
    columns = overview_columns(count)
    rows = math.ceil(count / columns)
    return WIDTH, max(240, 170 * rows + 50)


def show(plot, width=WIDTH, height=SERIES_HEIGHT):
    """Draw plot in the page (see oceanval.plotnine_figures.show). Nothing is
    returned: a page shows what each line of a cell gives."""
    pf.show(plot, width, height)


def table(frame, wide=None, right=()):
    """frame as a table of the report: its text read from the left (the
    columns named in right, numbers, from the right), and the column wide, of
    sentences, wrapped."""
    styled = frame.style.hide(axis="index")
    styled = styled.set_properties(**{"text-align": "left"})
    styled = styled.set_table_styles([{"selector": "th", "props": [("text-align", "left")]}])
    if right:
        styled = styled.set_properties(subset=list(right), **{"text-align": "right"})
    if wide:
        styled = styled.set_properties(subset=[wide], **{"white-space": "normal"})
    return styled
