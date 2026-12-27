"""The validation report's "Map of point matchups" page: one page, for every
variable and source of point observations, with an interactive map of where
the model and the observations were matched up.

A row of buttons picks the matchup shown. Its locations are coloured by their
mean bias (model minus observation), and a click on one plots what was matched
there (the user's choices, 2026-12-26):

    PROFILE  some time has two or more depths: a pop-out of the model and the
             observations against depth, with arrows (and the left and right
             keys) and a list to go through the times
    SERIES   several times, but never more than one depth at once: a pop-out
             of the model and the observations against time
    VALUE    one depth and one time: there is nothing to plot, and a click does
             nothing

If the matchup has more than one calendar month, a drop-down at the top has a
tick box for each, and one for all of them, as it starts (the user's wishes,
2026-12-26 and 2026-12-27); each matchup keeps its own ticks. The map then has
the locations matched up in the ticked months, of whichever year, coloured by
their bias over those months, and a click shows their times only. The line above
the map counts what is in the area it shows, as it is zoomed and moved. The colours
are on one scale whatever is ticked, so months can be compared. There are too
many sets of months to work each out here, so the data are of each month, and
the script puts those ticked together.

A location is a longitude and latitude rounded to PLACES decimals (about 11 m),
so that the noise of the last digits does not split a station.

The page is written straight from the matchups' csv files, with no notebook, so
the PDF and Word reports, which are made from the notebooks, do not have it. It
is drawn by Bokeh, whose scripts are copied beside it, so it needs no network.
A page opened from disk cannot fetch a file, but can load a script, so the data
are scripts too, in DATA_FOLDER: one for each matchup (its map, and what there
is at each location) and its rows in files of ROWS_MOST or so, each loaded only
once it is needed. A page of a million rows opens as quickly as a small one.

A stratification matchup is of measures, not depths: its pop-out shows the
temperature of the cast, from the profiles kept beside the matchup, with the
measures under it, and its map is of the bias of the surface minus bottom
temperature.

The oceanval window has the same map of the observations its data store holds, with no model
(write_observations; see oceanval.store_viewer): the points are then coloured by the mean of their values, and the
pop-out has one line.

validate() saves which matchups are in the report as CONFIG in the report's
folder (save_config); the report's builder, which rebuild() uses too, writes the
page if that is there (write). data/matchup_map.js is the page's script and
data/matchup_map.css its style.
"""

import base64
import html
import importlib.resources
import json
import os
import shutil
from collections import namedtuple

import numpy as np
import pandas as pd

# in the report's folder: the matchups in the report, and its limits
CONFIG = "matchup_map.json"
# beside the report's pages: the page, and the folder of its data
PAGE = "matchup_map.html"
DATA_FOLDER = "matchup_map_data"
TITLE = "Map of point matchups"
# the heading the sidebar has it under, after Summaries (the user's wish, 2026-12-26)
SECTION = "Interactive maps"

TIME_COLUMNS = ("year", "month", "day")
VALUES = ("model", "observation")
# the decimals a location's longitude and latitude are rounded to
PLACES = 4
# the most rows a file has, unless one location has more
ROWS_MOST = 50_000
# what a click on a location shows (see above)
VALUE, SERIES, PROFILE = 0, 1, 2
# with more locations than this the map's points are drawn by WebGL
WEBGL_FROM = 5_000
# the time axis of a SERIES: dates, the months of a year, or neither
DATES, MONTHS, NUMBERS = "dates", "months", "numbers"
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
    "November", "December",
)
# the font of the text of the report's other pages (nbconvert's --jp-content-font-family), for the page and its figures
FONT = "system-ui, -apple-system, blinkmacsystemfont, 'Segoe UI', helvetica, arial, sans-serif"
SEA, SHORE, GRID = "#f2f6f8", "#b4bcc1", "#e2e8eb"
# a location with no bias to show (a cast with no surface minus bottom temperature)
NO_BIAS = "#8a8f94"
# the map's tool buttons, in pixels: Bokeh's own are 30, and these are twice that less a fifth (the user's wishes,
# 2026-12-27)
TOOL_SIZE = 48
# (Bokeh has no setting for the size or the side of a toolbar: this is its stylesheet. Bokeh keeps them at the right)
TOOL_STYLE = (
    ":host(.bk-below){justify-content:flex-start}"
    f":host > *{{--button-width:{TOOL_SIZE}px;--button-height:{TOOL_SIZE}px}}"
    f":host(.bk-below) .bk-divider{{height:{TOOL_SIZE // 3}px}}"
)

# every month, as a view of a matchup (views); the others are 1 to 12
ALL_MONTHS = 0

# (the model is left out where there are observations alone)
# locations: a row for each (lon, lat, start, count), whose rows are rows[start:start + count]; times: a row for each time
# (label, its place x on the time axis, month, 0 if it has none, and year, if they have them); rows: location, time,
# depth, model and observation, by location, time and depth
Prepared = namedtuple("Prepared", ["locations", "times", "rows", "axis", "has_depth"])


# ---- the matchups in the report ----


def save_config(book_dir, matchups, lon_lim=None, lat_lim=None):
    """Save which point matchups the report in book_dir has: matchups are
    dicts of path (the matchup's csv), variable, source and layer. Nothing is
    saved, and the report has no map, if there are none."""
    if not matchups:
        return
    config = {
        "matchups": [{key: str(m[key]) for key in ("path", "variable", "source", "layer")} for m in matchups],
        "lon_lim": None if lon_lim is None else [float(x) for x in lon_lim],
        "lat_lim": None if lat_lim is None else [float(x) for x in lat_lim],
    }
    with open(os.path.join(book_dir, CONFIG), "w") as file:
        json.dump(config, file, indent=1)


def _within(df, lon_lim, lat_lim):
    """The rows of df in the report's limits, as the matchups' own pages take them."""
    if lon_lim is not None:
        df = df[(df.lon >= lon_lim[0]) & (df.lon <= lon_lim[1])]
    if lat_lim is not None:
        df = df[(df.lat >= lat_lim[0]) & (df.lat <= lat_lim[1])]
    return df


def between_depths(df, depths):
    """The rows of df between two depths in metres (from, to), both of which are in it; None at an end is no limit there,
    and None for depths none at all. From 0 is from the surface, so it leaves nothing out."""
    low, high = depths or (None, None)
    if low:
        df = df[df.depth >= low]
    if high is not None:
        df = df[df.depth <= high]
    return df


def depth_words(depths, first="from", then="to"):
    """Those depths in words, after a space, or "" for all of them: " from 0 to 5 m"."""
    low, high = depths or (None, None)
    if not low and high is None:
        return ""
    if low is None:
        return f" down to {high:.10g} m"
    if high is None:
        return f" from {low:.10g} m down"
    return f" at {low:.10g} m" if low == high else f" {first} {low:.10g} {then} {high:.10g} m"


def _casts_between(df, depths):
    """The rows of the casts (a place at a time) of df that have a value between depths, each with all its depths."""
    valued = df.dropna(subset=[x for x in ("lon", "lat", *TIME_COLUMNS, "depth", *VALUES) if x in df.columns])
    there = valued.index.isin(between_depths(valued, depths).index)
    cast = [valued.lon.round(PLACES), valued.lat.round(PLACES), *(valued[x] for x in TIME_COLUMNS if x in valued.columns)]
    return valued[pd.Series(there, index=valued.index).groupby(cast).transform("any")]


def _time_label(when):
    """A time ({"year", "month", "day"}, or some of them) in words: 3 March 2005, March 2005, March."""
    parts = []
    if "day" in when:
        parts.append(str(when["day"]) if "month" in when else f"Day {when['day']}")
    if "month" in when:
        parts.append(MONTH_NAMES[when["month"] - 1])
    if "year" in when:
        parts.append(str(when["year"]))
    return " ".join(parts)


def _time_table(times):
    """Each of times (their year, month and day, or those of them there are) in words and as its place on the time
    axis, and what that axis is of. A month with no day is at its start, where the axis has its tick, and so is a year."""
    columns = [x for x in TIME_COLUMNS if x in times.columns]
    records = times.loc[:, columns].astype(int).to_dict("records")
    label = [_time_label(record) for record in records]
    if "year" in columns:
        year = times.year.astype(int).to_numpy()
        month = times.month.astype(int).to_numpy() if "month" in columns else np.ones(len(times), dtype=int)
        day = times.day.astype(int).to_numpy() if "day" in columns else np.ones(len(times), dtype=int)
        # a model's own calendar can have a 30 February, which goes on into March
        dates = (year - 1970).astype("datetime64[Y]").astype("datetime64[M]") + (month - 1)
        dates = dates.astype("datetime64[D]") + (day - 1)
        return pd.DataFrame({"label": label, "x": dates.astype("datetime64[ms]").astype("int64").astype(float)}), DATES
    if "month" in columns:
        x = times.month.astype(float).to_numpy()
        if "day" in columns:
            x = x + (times.day.to_numpy() - 1) / 31
        return pd.DataFrame({"label": label, "x": x}), MONTHS
    x = times.day.astype(float) if "day" in columns else np.zeros(len(times))
    return pd.DataFrame({"label": label, "x": np.asarray(x, dtype=float)}), NUMBERS


def prepare(df):
    """The matched table df (lon, lat, model, observation, and those there are of year, month, day and depth) by
    location, as Prepared. With no model, it is of observations alone."""
    has_depth = "depth" in df.columns
    columns = [x for x in TIME_COLUMNS if x in df.columns]
    values = [x for x in VALUES if x in df.columns]
    df = df.loc[:, ["lon", "lat", *columns, *(["depth"] if has_depth else []), *values]].dropna()
    # (+ 0.0: a rounded -0.00001 is -0.0, which is not written as 0)
    df = df.assign(lon=df.lon.round(PLACES) + 0.0, lat=df.lat.round(PLACES) + 0.0)
    if not has_depth:
        df["depth"] = np.nan
    df["location"] = df.groupby(["lon", "lat"], sort=True).ngroup()
    df["time"] = df.groupby(columns, sort=True).ngroup() if columns else 0
    keys = ["location", "time", "depth"]
    if df.duplicated(keys).any():
        # two places the rounding made one
        means = df.groupby(keys, dropna=False)[values].transform("mean")
        df = df.assign(**{x: means[x] for x in values}).drop_duplicates(keys)
    df = df.sort_values(keys, kind="stable").reset_index(drop=True)

    if columns:
        first = df.drop_duplicates("time").sort_values("time")
        first = first.reset_index(drop=True)
        times, axis = _time_table(first)
        times["month"] = first.month.astype(int) if "month" in columns else ALL_MONTHS
        if "year" in columns:
            times["year"] = first.year.astype(int)
    else:
        times, axis = pd.DataFrame({"label": [""], "x": [0.0], "month": [ALL_MONTHS]}), NUMBERS

    locations = df.groupby("location").agg(lon=("lon", "first"), lat=("lat", "first"), count=("time", "size"))
    locations["start"] = locations["count"].cumsum() - locations["count"]
    return Prepared(
        locations.reset_index(drop=True), times, df.loc[:, [*keys, *values]], axis, has_depth
    )


def _view(rows, bias):
    """What there is at each location that has any of rows: its mean bias (of bias, a value for each location, time or
    row: a frame of location and bias) and how many values that is the mean of (n), how many depths, times and rows, and
    what a click shows."""
    by_location = rows.groupby("location")
    view = by_location.agg(depths=("depth", "nunique"), times=("time", "nunique"), count=("time", "size"))
    # the most depths there are at any one time
    at_once = rows.groupby(["location", "time"]).size().groupby("location").max()
    view["kind"] = np.where(at_once >= 2, PROFILE, np.where(view.times >= 2, SERIES, VALUE))
    found = bias.groupby("location").bias
    view["bias"] = found.mean().reindex(view.index)
    view["n"] = found.count().reindex(view.index, fill_value=0)
    return view.reset_index()


def views(prepared, bias=None):
    """The matchup as the map can show it: {ALL_MONTHS: _view} and, if it has more than one calendar month, that of
    each month there is, of whichever year. bias (a frame of location, time and bias) is what the map's colours are the
    mean of, if not the model minus the observation of every row."""
    rows = prepared.rows
    if bias is None:
        bias = rows.loc[:, ["location", "time"]].assign(bias=rows.model - rows.observation)
    found = {ALL_MONTHS: _view(rows, bias)}
    month = prepared.times.month.to_numpy()
    months = sorted(set(month.tolist()) - {ALL_MONTHS})
    if len(months) > 1:
        for number in months:
            found[number] = _view(rows[month[rows.time] == number], bias[month[bias.time] == number])
    return found


def levels(rows, depths):
    """The depths at each location of rows, by location: each as its number among depths (a pandas Index of all the
    matchup's). The script needs which they are, not only how many, to count those of several months, so every month's
    are numbered alike."""
    codes = rows.loc[:, ["location"]].assign(depth=depths.get_indexer(rows.depth))
    return codes.drop_duplicates().sort_values(["location", "depth"]).depth.to_numpy()


def split(counts, most=ROWS_MOST):
    """Which file each location's rows are in (0, 1, ...), and each location's first row in its file, for locations of
    these counts of rows: files of at most `most` rows, but for a location with more, which has one of its own. A
    location is never in two."""
    files, starts = [], []
    file = used = 0
    for count in np.asarray(counts, dtype=int):
        if used and used + count > most:
            file, used = file + 1, 0
        files.append(file)
        starts.append(used)
        used += int(count)
    return np.array(files, dtype=int), np.array(starts, dtype=int)


# ---- writing it down ----


def packed(values, kind="f4"):
    """An array as the page's script reads it: base64 of little-endian numbers, 32 bit floats ("f4") or integers ("i4"),
    or 64 bit floats ("f8")."""
    return base64.b64encode(np.asarray(values).astype(f"<{kind}").tobytes()).decode("ascii")


def _script(path, function, *arguments):
    """Write a script that gives the page's own script the arguments."""
    text = ",".join(json.dumps(x, separators=(",", ":"), allow_nan=False) for x in arguments)
    with open(path, "w", encoding="utf-8") as file:
        file.write(f"OceanValMap.{function}({text});\n")


# ---- the rows selected on a map ----


def selected(path, months=None, lon_lim=None, lat_lim=None, depths=None):
    """The rows of the matchup's csv that its map shows, with all their columns: those with a model value and an
    observation, in the months (1 to 12; None for all of them) and within the longitudes and latitudes ([low, high]; None
    for all), which are compared with the locations as the map draws them, rounded to PLACES, and between the depths
    (between_depths). The rows of a stratification matchup are of measures."""
    return selected_rows(pd.read_csv(path), months, lon_lim, lat_lim, depths)


def selected_rows(df, months=None, lon_lim=None, lat_lim=None, depths=None):
    """The rows of a table that its map shows, as selected has them."""
    needed = [x for x in ("lon", "lat", *TIME_COLUMNS, "depth", *VALUES) if x in df.columns]
    df = df.dropna(subset=needed)
    if months is not None and "month" in df.columns:
        df = df[df.month.isin(months)]
    if "depth" in df.columns:
        df = between_depths(df, depths)
    drawn = df.assign(lon=df.lon.round(PLACES) + 0.0, lat=df.lat.round(PLACES) + 0.0)
    return df.loc[_within(drawn, lon_lim, lat_lim).index]


# ---- the figures ----


def _figure(x_label, y_label, **options):
    """An empty Bokeh figure that fills its box, in the look of the report's other figures."""
    from bokeh.plotting import figure

    from oceanval import plotnine_figures

    plot = figure(
        sizing_mode="stretch_both", tools="pan,wheel_zoom,box_zoom,reset,save", active_scroll="wheel_zoom",
        x_axis_label=x_label, y_axis_label=y_label, min_border_right=14, **options,
    )
    plot.toolbar.logo = None
    plot.outline_line_color = plotnine_figures.BAND
    plot.grid.grid_line_color = GRID
    for axis in plot.axis:
        axis.axis_line_color = axis.major_tick_line_color = plotnine_figures.BAND
        axis.minor_tick_line_color = None
        axis.major_label_text_font = axis.axis_label_text_font = FONT
        axis.major_label_text_font_size, axis.axis_label_text_font_size = "13px", "14px"
        axis.major_label_text_color, axis.axis_label_text_color = plotnine_figures.MUTED, plotnine_figures.INK
        axis.axis_label_text_font_style = "normal"
    return plot


def _range(name, start, end, **options):
    from bokeh.models import Range1d

    return Range1d(float(start), float(end), name=name, **options)


def _hover(renderers, rows, code, **options):
    """A tooltip of rows ([name, what the page's script is asked for]) about the point under the pointer: code is the
    call, of the point's index and what is asked for."""
    from bokeh.models import CustomJSHover, HoverTool

    # each row is given a column of its own, as a tooltip's formats are by column
    tooltips, formatters = [], {}
    for column, name, what in rows:
        tooltips.append((name, f"@{column}{{custom}}"))
        formatters[f"@{column}"] = CustomJSHover(args={"what": what}, code=code)
    tool = HoverTool(renderers=renderers, tooltips=tooltips, formatters=formatters, **options)
    if "limit" in tool.properties():
        # one point's, where they are on top of each other
        tool.limit = 1
    return tool


def land_box(lon, lat):
    """The longitudes and latitudes the land is drawn for, about the locations and half as far again beyond them, so
    that the map can be moved: (lon_min, lat_min, lon_max, lat_max), whole degrees."""
    west, east, south, north = (float(x) for x in (lon.min(), lon.max(), lat.min(), lat.max()))
    pad = max(2.0, 0.5 * max(east - west, north - south))
    return (
        int(max(np.floor(west - pad), -180)), int(max(np.floor(south - pad), -90)),
        int(min(np.ceil(east + pad), 180)), int(min(np.ceil(north + pad), 90)),
    )


def map_box(lon, lat):
    """The longitudes and latitudes the map starts at: the locations' and a margin, and never less than 1° either way."""
    ranges = []
    for values, most in ((lon, 180.0), (lat, 90.0)):
        low, high = float(values.min()), float(values.max())
        pad = max(0.06 * (high - low), (1.0 - (high - low)) / 2, 0.02)
        ranges.append((max(low - pad, -most), min(high + pad, most)))
    return ranges


def _land(box):
    """The land in box as Bokeh's multi_polygons take it: the longitudes and the latitudes of its polygons, each its
    outline and its holes."""
    from oceanval import plotnine_figures

    land = plotnine_figures._land(box)
    xs, ys = [], []
    if land is None:
        return xs, ys
    for shape in land.geometry.explode(index_parts=False):
        if shape.geom_type != "Polygon" or shape.is_empty:
            continue
        rings = [np.round(np.asarray(ring.coords)[:, :2], 3) for ring in (shape.exterior, *shape.interiors)]
        xs.append([[ring[:, 0].tolist() for ring in rings]])
        ys.append([[ring[:, 1].tolist() for ring in rings]])
    return xs, ys


def _point_size(count):
    return 11 if count <= 300 else 8 if count <= 3_000 else 6 if count <= 30_000 else 4


def bias_colours(bias):
    """The colours of a bias like bias, every one there is: 0 in the middle."""
    from bokeh.models import LinearColorMapper
    from matplotlib import colormaps
    from matplotlib.colors import to_hex

    from oceanval import plotnine_figures

    span = plotnine_figures.bias_span(bias)
    colours = colormaps[plotnine_figures.BIAS_COLOURS]
    return LinearColorMapper(
        palette=[to_hex(colours(x)) for x in np.linspace(0, 1, 256)], low=-span, high=span, nan_color=NO_BIAS,
    )


def value_colours(values, log=False):
    """The colours of observations like values, every one there is, but for the lowest and the highest hundredth of them,
    which a mistake can be among: those have the colours of the ends. log: on a logarithmic scale, if any is above 0."""
    from bokeh.models import LinearColorMapper, LogColorMapper
    from matplotlib import colormaps
    from matplotlib.colors import to_hex

    values = np.asarray(values, dtype="float64")
    values = values[np.isfinite(values)]
    log = log and bool((values > 0).any())
    low, high = np.percentile(values[values > 0] if log else values, (1, 99))
    if low == high:
        low, high = (low * 0.99, high * 1.01) if low > 0 else (low - 0.5, high + 0.5)
    colours = colormaps["viridis"]
    palette = [to_hex(colours(x)) for x in np.linspace(0, 1, 256)]
    return (LogColorMapper if log else LinearColorMapper)(palette=palette, low=float(low), high=float(high), nan_color=NO_BIAS)


def map_figure(locations, mapper, bar_title, coloured="Mean bias", counted="Matched up", around=None, other=None):
    """The map the locations are drawn on (by the page, which fills it with those of the month looked at), with the land
    under them and the colours of mapper (bias_colours, value_colours); and the height its frame needs for its width, for
    its distances to be right. coloured and counted: what a point's tooltip calls what it is coloured by, and how much
    there is at it. around: the places (lon and lat) the map is wide enough for, if not the locations alone. other: another
    mapper the page can change to, whose colour bar is hidden until then."""
    from bokeh.events import DoubleTap, Tap
    from bokeh.models import (
        ColorBar, ColumnDataSource, CustomJS, CustomJSTickFormatter, FixedTicker, InlineStyleSheet, LinearAxis,
        LogColorMapper,
    )

    from oceanval import plotnine_figures
    from oceanval.viewer_plots import frame_aspect

    around = locations if around is None else around
    x_range, y_range = map_box(around.lon, around.lat)
    box = land_box(around.lon, around.lat)
    plot = _figure(
        "", "",
        x_range=_range("mm-x", *x_range, bounds=(box[0], box[2])), y_range=_range("mm-y", *y_range, bounds=(box[1], box[3])),
        output_backend="webgl" if len(locations) > WEBGL_FROM else "canvas",
        # the tools are under the map (the user's wish, 2026-12-27), and not stuck to the frame, over the longitudes
        toolbar_location="below", toolbar_sticky=False,
    )
    plot.toolbar.stylesheets = [InlineStyleSheet(css=TOOL_STYLE)]
    # Bokeh keeps only 30 pixels for a toolbar, whatever its size, and starts it half way down the room under the map:
    # twice the buttons' height holds the longitudes and all of them
    plot.min_border_bottom = 2 * TOOL_SIZE
    plot.background_fill_color = SEA
    for axis, letters in ((plot.xaxis, "EW"), (plot.yaxis, "NS")):
        axis.formatter = CustomJSTickFormatter(args={"letters": letters}, code="return OceanValMap.tick(tick, letters);")

    xs, ys = _land(box)
    if xs:
        plot.multi_polygons(xs, ys, fill_color=SHORE, line_color=None)

    # (a tooltip takes a column for each of its rows: depths and kind are only that)
    source = ColumnDataSource({"lon": [], "lat": [], "bias": [], "depths": [], "kind": []}, name="mm-locations")
    points = plot.scatter(
        "lon", "lat", source=source, size=_point_size(len(locations)), fill_color={"field": "bias", "transform": mapper},
        line_color="#203047", line_width=0.7, line_alpha=0.65, name="mm-points",
    )
    # the location clicked
    picked = ColumnDataSource({"lon": [], "lat": []}, name="mm-picked")
    plot.scatter("lon", "lat", source=picked, size=_point_size(len(locations)) + 9, fill_color=None, line_color="#0b0b0b",
                 line_width=2.5)
    plot.add_tools(_hover(
        [points], [("lon", "Location", "place"), ("bias", coloured, "bias"), ("depths", counted, "counts"),
                   ("kind", "Click for", "click")],
        "return OceanValMap.about(special_vars.index, what);",
    ))
    # (Bokeh takes two clicks in 0.3 s for a double one, wherever they are, and gives no Tap for the second)
    for event in (Tap, DoubleTap):
        plot.js_on_event(event, CustomJS(code="OceanValMap.tapped(cb_obj.x, cb_obj.y);"))

    # on the right, 80% as tall as the map and in the middle of it, its title on its right reading downwards
    for one in (mapper, other):
        if one is None:
            continue
        plot.add_layout(ColorBar(
            color_mapper=one, width=14, height=300, location="center", title=None, bar_line_color=None,
            major_label_text_font=FONT, major_label_text_font_size="13px", major_label_text_color=plotnine_figures.MUTED,
            major_tick_line_color=plotnine_figures.MUTED, background_fill_color=None, padding=10, visible=one is mapper,
            name="mm-bar-log" if isinstance(one, LogColorMapper) else "mm-bar",
        ), "right")
    # (the title is an axis with nothing but its name, which Bokeh writes in the middle, reading downwards. It has no
    # ticks, or it would have the latitudes: Safari writes them even at a text size of 0)
    plot.add_layout(LinearAxis(
        ticker=FixedTicker(ticks=[]), axis_label=bar_title, axis_label_text_font=FONT, axis_label_text_font_size="14px",
        axis_label_text_font_style="normal", axis_label_text_color=plotnine_figures.INK, axis_label_standoff=0,
        axis_line_color=None, major_tick_line_color=None, minor_tick_line_color=None,
    ), "right")
    aspect = frame_aspect(x_range, y_range, "lonlat")
    return plot, float(np.clip(aspect or 0.6, 0.42, 1.1))


def _lines(plot, source, x, y):
    """The observations' line and, if the source has one, the model's, with a dot at each value; and with both, their
    legend above the plot."""
    from bokeh.models import Legend, LegendItem

    from oceanval import plotnine_figures

    items, dots = [], []
    both = "model" in source.data
    for name, column in (("Observations", "observation"), ("Model", "model"))[:2 if both else 1]:
        colour = plotnine_figures.LINES[name]
        across, up = (column if x is None else x), (column if y is None else y)
        line = plot.line(across, up, source=source, line_color=colour, line_width=2)
        dot = plot.scatter(across, up, source=source, size=7, fill_color=colour, line_color="#ffffff", line_width=1)
        items.append(LegendItem(label=name, renderers=[line, dot]))
        dots.append(dot)
    if not both:
        return dots
    plot.add_layout(Legend(
        items=items, orientation="horizontal", border_line_color=None, label_text_font=FONT, label_text_font_size="14px",
        label_text_color=plotnine_figures.INK, location="center", padding=4,
    ), "above")
    return dots


ROW_HOVER = "return OceanValMap.row(special_vars.index, what);"


# the values in a pop-out's tooltip
VALUE_ROWS = [("observation", "Observation", "observation"), ("model", "Model", "model")]


def profile_figure(label, columns=VALUES):
    """The pop-out's plot against depth, which the page fills with a location's values (columns: the observations' alone,
    or with the model's) at one time."""
    from bokeh.models import ColumnDataSource

    plot = _figure(label, "Depth (m)", x_range=_range("mm-x", 0, 1), y_range=_range("mm-y", 1, 0))
    source = ColumnDataSource({"depth": [], **{x: [] for x in columns}}, name="mm-rows")
    dots = _lines(plot, source, None, "depth")
    plot.add_tools(_hover(dots, [("depth", "Depth", "depth"), *(x for x in VALUE_ROWS if x[0] in columns)], ROW_HOVER))
    return plot


def series_figure(label, axis, has_depth, daily=True, columns=VALUES):
    """The pop-out's plot against time (an axis of DATES, MONTHS or NUMBERS), which the page fills with a location's
    values (columns, as profile_figure has them). Dates that are not daily, of months or years, have no day on their axis:
    the page puts its ticks at months."""
    from bokeh.models import ColumnDataSource, CustomJSTickFormatter, FixedTicker

    x_range = _range("mm-x", 0.5, 12.5) if axis == MONTHS else _range("mm-x", 0, 1)
    plot = _figure("Month" if axis == MONTHS else "Date" if axis == DATES else "Time", label, x_range=x_range,
                   y_range=_range("mm-y", 0, 1), x_axis_type="datetime" if axis == DATES else "linear")
    if axis == MONTHS:
        plot.xaxis.ticker = FixedTicker(ticks=list(range(1, 13)))
        plot.xaxis.major_label_overrides = {i + 1: name[:3] for i, name in enumerate(MONTH_NAMES)}
    if axis == DATES and not daily:
        plot.xaxis.ticker = FixedTicker(ticks=[], name="mm-ticks")
        plot.xaxis.formatter = CustomJSTickFormatter(code="return OceanValMap.monthOf(tick);")
    source = ColumnDataSource({"x": [], "depth": [], **{x: [] for x in columns}}, name="mm-rows")
    dots = _lines(plot, source, "x", None)
    rows = [("x", "Time", "time"), *(x for x in VALUE_ROWS if x[0] in columns)]
    if has_depth:
        rows.insert(1, ("depth", "Depth", "depth"))
    plot.add_tools(_hover(dots, rows, ROW_HOVER))
    return plot


# ---- one matchup ----


def _definition(path, variable):
    """What the matchup of variable, whose file (a csv, or a gridded one's nc) is path, was made with, or None if it cannot
    be read."""
    import dill

    try:
        with open(os.path.splitext(path)[0] + "_definitions.pkl", "rb") as file:
            return dill.load(file)[variable]
    except Exception:  # noqa: BLE001 - it is only named less well
        return None


def written_units(unit):
    """A unit as the page writes it, as plain text ("" for none)."""
    from oceanval import figure_labels, unit_display
    from oceanval.tidiers import celsius

    if unit is None or not figure_labels.units(unit):
        return ""
    unit = str(unit)
    if unit.endswith("/d"):
        # as the matchup's own page has it
        unit = unit[:-2] + "/day"
    return unit_display.plain(celsius(unit)).strip()


def _names(variable, definition):
    """The variable's short title, its name on the figures and its units, as plain text ("" for none)."""
    from oceanval import figure_labels

    title = getattr(definition, "short_title", None) or str(variable).title()
    name = figure_labels.name(variable, getattr(definition, "long_name", None))
    return title, name, written_units(getattr(definition, "model_unit", None))


def _with_units(text, units):
    return f"{text} ({units})" if units else text


def _stratification(path, lon_lim, lat_lim):
    """The stratification matchup path (its csv, of measures): the temperature of its casts, as the matched table of a
    variable; and its measures, by location and time."""
    from oceanval import strat_match

    measures = _within(pd.read_csv(path), lon_lim, lat_lim)
    profiles = pd.read_csv(strat_match.profile_path(path))
    keys = ["lon", "lat"] + [x for x in TIME_COLUMNS if x in measures.columns]
    # only the casts that could be compared
    return profiles.merge(measures.loc[:, keys].drop_duplicates(), on=keys), measures


def _measures_of(prepared, measures):
    """The measures of a stratification matchup's casts (prepared): what the map's colours are the mean of, the bias of
    each cast's surface minus bottom temperature (location, time, bias); and all of them, by location and time:
    {location: {time: [[label, units, observation, model], ...]}}."""
    from oceanval import stratification, unit_display

    columns = [x for x in TIME_COLUMNS if x in measures.columns]
    measures = measures.assign(lon=measures.lon.round(PLACES) + 0.0, lat=measures.lat.round(PLACES) + 0.0)
    locations = prepared.locations
    measures = measures.merge(locations.loc[:, ["lon", "lat"]].assign(location=np.arange(len(locations))), on=["lon", "lat"])
    times = {label: i for i, label in enumerate(prepared.times.label)}
    measures["time"] = (
        [times[_time_label(x)] for x in measures.loc[:, columns].astype(int).to_dict("records")] if columns else 0
    )
    difference = measures[measures.measure == "dt"]
    bias = difference.loc[:, ["location", "time"]].assign(bias=difference.model - difference.observation)
    found = {}
    order = {measure: i for i, measure in enumerate(stratification.MEASURES)}
    for row in measures.assign(order=measures.measure.map(order)).sort_values(["location", "time", "order"]).itertuples():
        found.setdefault(int(row.location), {}).setdefault(int(row.time), []).append([
            stratification.LABELS[row.measure], unit_display.plain(stratification.UNITS[row.measure]),
            float(row.observation), float(row.model),
        ])
    return bias, found


def write_matchup(folder, number, matchup, lon_lim=None, lat_lim=None, most=ROWS_MOST, depths=None):
    """Write the data of one matchup (as save_config takes it) in folder, its files named for number, and return what
    the page's button of it needs (its id, label, source and layer), or None if nothing of it is in the limits.

    depths: the two the map is of (between_depths), for a matchup with depths: it is then of the casts with a value
    between them, coloured by their mean bias there, and a click still plots every depth."""
    path, variable = matchup["path"], matchup["variable"]
    measures = bias = None
    stratified = variable == "stratification"
    if stratified:
        df, table = _stratification(path, lon_lim, lat_lim)
    else:
        df = pd.read_csv(path)
    df = around = _within(df, lon_lim, lat_lim)
    if depths is not None:
        around = df.dropna(subset=["lon", "lat", *VALUES])
        df = _casts_between(df, depths)
    if len(df) == 0:
        return None
    prepared = prepare(df)
    if len(prepared.rows) == 0:
        return None
    title, name, units = _names(variable, _definition(path, variable))
    # (the page's words for what the map's colours are of)
    bias_of, bar_title = "Mean bias", _with_units("Model bias", units)
    if stratified:
        from oceanval import stratification

        bias, measures = _measures_of(prepared, table)
        name, units = "Temperature", "°C"
        bias_of = "Mean bias, surface minus bottom temperature"
        bar_title = _with_units(f"Model bias, {stratification.LABELS['dt'].lower()}", units)
    seen = views(prepared, bias) if depths is None else _views_between(prepared, depths)
    # one scale of colours for every month
    colours = bias_colours(np.concatenate([view.bias for view in seen.values()]))
    key = _write(
        folder, number, prepared, seen, map_figure(prepared.locations, colours, bar_title, around=None if depths is None else around),
        _with_units(name, units),
        {
            # the words of the line above the map for where in the water column
            "where": {"surface": " at the surface", "bottom": " at the bottom"}.get(matchup["layer"], depth_words(depths)),
            "name": name, "units": units, "bias": bias_of,
        },
        "day" in df.columns, measures, most,
    )
    return {"id": key, "label": title, "source": matchup["source"], "layer": matchup["layer"]}


def _views_between(prepared, depths):
    """views, coloured by the mean of the values between depths, or of the biases if there is a model; the line above the
    map counts those values."""
    rows = between_depths(prepared.rows, depths)
    value = rows.model - rows.observation if "model" in rows.columns else rows.observation
    seen = views(prepared, rows.loc[:, ["location", "time"]].assign(bias=value))
    for view in seen.values():
        view["count"] = view.n
    return seen


def write_observations(folder, number, df, name, units, title, source, depths=None, log=False, most=ROWS_MOST):
    """Write the data of a map of observations alone, as write_matchup does of a matchup: df has lon, lat, observation,
    and those there are of year, month, day and depth. name, units, title and source are what they are of, in
    words.

    The points are coloured by the mean of their values (log: on a logarithmic scale to start with), or of those between
    two depths, as write_matchup's are. The index has the limits of each scale the page can choose: "scales", whose
    logarithmic is None if no mean is above 0."""
    from bokeh.models import LogColorMapper

    around = df.dropna(subset=["lon", "lat", "observation"])
    if depths is not None:
        df = _casts_between(df, depths)
    prepared = prepare(df)
    if len(prepared.rows) == 0:
        return None
    seen = _views_between(prepared, depths)
    means = np.concatenate([view.bias for view in seen.values()])
    regular, logarithmic = value_colours(means), value_colours(means, log=True)
    if not isinstance(logarithmic, LogColorMapper):
        logarithmic = None
    log = log and logarithmic is not None
    first, other = (logarithmic, regular) if log else (regular, logarithmic)
    label = _with_units(name, units)
    key = _write(
        folder, number, prepared, seen, map_figure(prepared.locations, first, label, "Mean value", "Observed", around, other), label,
        {"where": depth_words(depths), "name": name, "units": units, "bias": "Mean value", "alone": True,
         "scales": {"log": log, "regular": [regular.low, regular.high],
                    "logarithmic": logarithmic and [logarithmic.low, logarithmic.high]}},
        "day" in df.columns, None, most,
    )
    return {"id": key, "label": title, "source": source}


def _write(folder, number, prepared, seen, drawn, label, words, daily, measures, most):
    """Write a map's files, named for number: its rows (prepared), and its index, of what there is at each location in
    each of the views seen (views), the map drawn (map_figure's figure and aspect) and the pop-out's figures, whose axis
    is label. words are the index's, as the page's script has them; measures those of a stratification matchup. Returns
    its id."""
    from bokeh.embed import json_item

    columns = [x for x in VALUES if x in prepared.rows.columns]
    locations, times, rows = prepared.locations, prepared.times, prepared.rows
    files, starts = split(locations["count"], most)
    key = f"m{number:02d}"
    for file in range(int(files.max()) + 1):
        mine = np.flatnonzero(files == file)
        first = int(locations.start.iloc[mine[0]])
        part = rows.iloc[first:first + int(locations["count"].iloc[mine].sum())]
        data = {"time": packed(part.time, "i4"), **{x: packed(part[x]) for x in columns}}
        if prepared.has_depth:
            data["depth"] = packed(part.depth)
        if measures is not None:
            data["measures"] = {str(i): measures[i] for i in mine.tolist() if i in measures}
        _script(os.path.join(folder, f"{key}_{file:04d}.js"), "rows", key, file, data)

    plot, aspect = drawn
    kinds = {kind for view in seen.values() for kind in view.kind}
    month_of = times.month.to_numpy()[rows.time]
    year_of = times.year.to_numpy()[rows.time] if "year" in times.columns else None
    location_of = rows.location.to_numpy()
    depths = pd.Index(np.unique(rows.depth)) if prepared.has_depth else None
    shown = {}
    for month, view in seen.items():
        mine = slice(None) if month == ALL_MONTHS else month_of == month
        shown[str(month)] = entry = {
            "location": packed(view.location, "i4"), "bias": packed(view.bias), "n": packed(view.n, "i4"),
            "kind": packed(view.kind, "i4"), "depths": packed(view.depths, "i4"), "times": packed(view.times, "i4"),
            "rows": packed(view["count"], "i4"),
        }
        if prepared.has_depth:
            entry["levels"] = packed(levels(rows[mine], depths), "i4")
        if year_of is not None:
            # each location's first and last, as the line above the map is of those in the area shown
            years = pd.Series(year_of[mine]).groupby(location_of[mine]).agg(["min", "max"])
            entry["first"], entry["last"] = packed(years["min"], "i4"), packed(years["max"], "i4")
    index = {
        "views": shown, **words, "hasDepth": prepared.has_depth, "aspect": aspect,
        "map": json_item(plot),
        "profile": json_item(profile_figure(label, columns)) if PROFILE in kinds else None,
        "series": json_item(series_figure(label, prepared.axis, prepared.has_depth, daily, columns)) if SERIES in kinds else None,
        "axis": prepared.axis,
        "times": {"label": times.label.tolist(), "x": times.x.tolist(), "month": times.month.tolist()},
        "lon": packed(locations.lon, "f8"), "lat": packed(locations.lat, "f8"),
        "file": packed(files, "i4"), "start": packed(starts, "i4"), "count": packed(locations["count"], "i4"),
    }
    _script(os.path.join(folder, f"{key}.js"), "index", key, index)
    return key


# ---- the page ----


def _data_file(name):
    return importlib.resources.files("oceanval").joinpath(f"data/{name}").read_text(encoding="utf-8")


def _labelled(entries):
    """The buttons' words: the variable and its source, and the layer where that is not enough."""
    names = [f"{x['label']} ({x['source']})" for x in entries]
    layers = {"all": "all depths"}
    return [
        f"{x['label']} ({x['source']}, {layers.get(x['layer'], x['layer'])})" if names.count(name) > 1 else name
        for x, name in zip(entries, names)
    ]


def page(entries):
    """The page of the matchups entries (as write_matchup returns them), to which the report adds its navigation."""
    from oceanval import report_gallery

    buttons = "".join(
        f'<button type="button" class="ov-map-pick" data-id="{x["id"]}" aria-pressed="false">{html.escape(label)}</button>'
        for x, label in zip(entries, _labelled(entries))
    )
    chevron = (
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" '
        'stroke-linejoin="round" aria-hidden="true"><path d="{}"/></svg>'
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{TITLE}</title>
{report_gallery.style()}<style>:root{{--ov-map-font:{FONT}}}{_data_file("matchup_map.css")}</style>
<script src="{DATA_FOLDER}/bokeh.min.js"></script><script src="{DATA_FOLDER}/bokeh-gl.min.js"></script>
</head><body><main class="ov-map-page" data-folder="{DATA_FOLDER}">
<h1>{TITLE}</h1>
<p class="ov-map-lede">Each point is a location where the model and point observations were matched up, coloured by the mean model bias
(model minus observation). Click a point with more than one depth or time to plot its values.</p>
<div class="ov-map-picks" role="group" aria-label="Variable and source">{buttons}</div>
<div class="ov-map-month" id="ov-map-month" hidden>Month <button type="button" id="ov-map-months" aria-expanded="false" aria-controls="ov-map-month-list"></button>
<div class="ov-map-month__list" id="ov-map-month-list" role="group" aria-label="Months" hidden></div></div>
<p class="ov-map-about" id="ov-map-about" aria-live="polite"></p>
<div class="ov-map-box" id="ov-map-box" tabindex="-1"><div class="ov-map-figure" id="ov-map-figure"></div>
<div class="ov-map-busy" id="ov-map-busy" role="status"><span class="ov-map-spinner"></span><span id="ov-map-busy-text">Reading the matchups</span></div></div>
</main>
<div class="ov-dialog" id="ov-map-dialog" role="dialog" aria-modal="true" aria-labelledby="ov-map-dialog-title" hidden>
<button type="button" class="ov-dialog__nav ov-dialog__nav--prev" id="ov-map-prev" aria-label="Previous time" title="Previous time (←)">{chevron.format("M15 5l-7 7 7 7")}</button>
<div class="ov-dialog__card"><div class="ov-dialog__head"><div class="ov-dialog__heading"><h2 id="ov-map-dialog-title"></h2>
<p class="ov-dialog__section" id="ov-map-dialog-when"></p></div>
<label class="ov-map-time" id="ov-map-time">Time <select id="ov-map-times"></select></label>
<span class="ov-dialog__count" id="ov-map-count"></span>
<button type="button" class="ov-dialog__close" id="ov-map-close" aria-label="Close">×</button></div>
<div class="ov-dialog__body"><div class="ov-map-plot" id="ov-map-plot"></div><div id="ov-map-measures"></div></div></div>
<button type="button" class="ov-dialog__nav ov-dialog__nav--next" id="ov-map-next" aria-label="Next time" title="Next time (→)">{chevron.format("M9 5l7 7-7 7")}</button>
</div>
<script>{_data_file("matchup_map.js")}</script>
</body></html>
"""


def write(book_dir, pages_dir):
    """Write the page of the report in book_dir, and its data, in pages_dir, the folder of the report's pages. Returns
    the page's path, or None if the report has no point matchups (it has no CONFIG, or none is there to be read)."""
    from oceanval.viewer_app import bokeh_js

    config_path = os.path.join(book_dir, CONFIG)
    if not os.path.exists(config_path):
        return None
    with open(config_path) as file:
        config = json.load(file)
    folder = os.path.join(pages_dir, DATA_FOLDER)
    # an earlier build's
    if os.path.exists(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)
    matchups = sorted(config["matchups"], key=lambda m: (m["variable"].lower(), m["source"].lower(), m["layer"]))
    entries = []
    for number, matchup in enumerate(matchups, 1):
        if not os.path.exists(matchup["path"]):
            continue
        entry = write_matchup(folder, number, matchup, config["lon_lim"], config["lat_lim"])
        if entry is not None:
            entries.append(entry)
    path = os.path.join(pages_dir, PAGE)
    if not entries:
        shutil.rmtree(folder)
        if os.path.exists(path):
            os.remove(path)
        return None
    script = bokeh_js()
    for name in ("bokeh.min.js", "bokeh-gl.min.js"):
        shutil.copyfile(os.path.join(os.path.dirname(script), name), os.path.join(folder, name))
    with open(path, "w", encoding="utf-8") as file:
        file.write(page(entries))
    return path
