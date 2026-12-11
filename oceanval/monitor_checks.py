"""Whether a variable of the simulation monitor looks to be running away.

The checks are made on what the monitor keeps of each time step (see
oceanval.monitor_read): the surface mean, the minimum and maximum over every
level and cell, the number of cells with a value, and how many of those are not
finite. They read no model output. Each gives a finding or none, and a variable
is as bad as its worst finding:

    RUNNING_AWAY   something is wrong now: values that are not finite, values a
                   sea cannot have, extremes far beyond anything in the first
                   year, a surface mean that has left its seasonal cycle behind
    WATCH          the same, by less, or not seen for more than a year of
                   output: worth a look
    OK             nothing found
    WAITING        nothing has been read yet

The thresholds are the constants below. They were set on runs known to be
sound, so that those are found OK (see docs/dev/monitor.md).
"""

import math

import numpy as np
import pandas as pd

from oceanval.monitor_read import HUGE

OK = "ok"
WATCH = "watch"
RUNNING_AWAY = "running_away"
WAITING = "waiting"
# worst last
ORDER = (WAITING, OK, WATCH, RUNNING_AWAY)
TITLES = {OK: "OK", WATCH: "Watch", RUNNING_AWAY: "Running away", WAITING: "Waiting for output"}

# the checks, as the report names them
NOT_FINITE = "Values that are not finite"
CELLS = "Cells with values"
LIMITS_CHECK = "Physical limits"
BOUNDS_CHECK = "Credible bounds"
EXTREMES = "New extremes"
DRIFT = "Drift of the surface mean"
CHECKS = (NOT_FINITE, CELLS, LIMITS_CHECK, BOUNDS_CHECK, EXTREMES, DRIFT)

# what a check says when there is too little output for it
NEEDS_MORE = "needs more output"

# ---- the thresholds ----

# values no sea has, by the variable the monitor knows it as: (lowest, highest),
# None for no limit. Temperatures are in degrees C (kelvin is told by the units). The temperature's
# limits are wide of what sound runs hold in their shallowest cells: a model with no sea ice gets well
# below freezing in winter (-7.8 in COMFORT AMM7, 1982), and SE-NEMO reaches 41.2
LIMITS = {
    "temperature": (-15.0, 60.0),
    "salinity": (0.0, 60.0),
    "ssh": (-30.0, 30.0),
    "uo": (-30.0, 30.0),
    "vo": (-30.0, 30.0),
    "ph": (4.0, 11.0),
}
# variables that cannot be below zero: concentrations, depths, thicknesses and fractions. Oxygen
# (and its saturation) is not among them: ERSEM's goes below zero where there is none, as a debt
# (-14.6 mmol/m3 in COMFORT AMM7, a sound run)
NOT_NEGATIVE = frozenset(
    {
        "alkalinity", "ammonium", "chlorophyll", "dic", "doc", "iron", "kd490", "macrobenthos",
        "mesozooplankton", "nitrate", "omegaaragonite", "omegacalcite", "pco2",
        "phosphate", "poc", "silicate", "diatoms", "picophytoplankton", "microzooplankton", "bacteria",
        "mld", "sithick", "siconc",
    }
)
# how far below zero, as a share of the largest value read, such a variable may go before it is
# looked at (advection schemes undershoot a little), and before it is running away
NEGATIVE_WATCH = 0.01
NEGATIVE_RUNNING_AWAY = 0.1
# sea-ice concentration is a fraction or a percentage: at most this many times its scale
FRACTION_MOST = 1.01

# how far beyond a credible bound (see oceanval.monitor_bounds), as a share of the bounds' range
# (highest less lowest), a minimum or maximum is before it is looked at, and before it is running away
BOUNDS_WATCH = 0.1
BOUNDS_RUNNING_AWAY = 1.0

# the first stretch of the output that later extremes are compared with, in years, and the
# least output, in years, before they are
BASELINE_YEARS = 1.0
EXTREMES_FROM_YEARS = 2.0
# how far beyond the baseline's range (its lowest minimum to its highest maximum), in
# units of that range, a later extreme is before it is looked at, and before it is running away
EXTREME_WATCH = 1.0
EXTREME_RUNNING_AWAY = 5.0

# the complete years of output the drift check needs
DRIFT_FROM_YEARS = 3
# how far the annual mean of the surface mean has moved from the first year's, in units of
# the seasonal cycle's size, before it is looked at, and before it is running away
DRIFT_WATCH = 1.0
DRIFT_RUNNING_AWAY = 3.0
# the share of the year-on-year changes that must go the way of the drift
DRIFT_ONE_WAY = 0.7

# the fall in the number of cells with values, as a share, that is looked at
CELLS_WATCH = 0.01

# how long ago, in years of output, something was last seen before it is no longer the simulation
# running away now, but worth a look (a first file with bad values in it, a shock as the run began)
STILL_YEARS = 1.0


# ---- the times ----


def parts_of(time):
    """(year, month, day, hour) of a time as the monitor keeps it,
    "YYYY-MM-DDTHH:MM:SS", whatever the calendar (so 30 February is read)."""
    date, _, clock = str(time).partition("T")
    sign = -1 if date.startswith("-") else 1
    year, month, day = date.lstrip("-").split("-")[:3]
    hour = clock.split(":")[0] if clock else "0"
    return sign * int(year), int(month), int(day), int(hour or 0)


def decimal_year(time):
    """A time as a year with a fraction, months of equal length: for putting
    times in order and measuring the years between them, not for dates."""
    year, month, day, hour = parts_of(time)
    return year + (month - 1) / 12 + (day - 1 + hour / 24) / (12 * 31)


def day_of(time):
    return str(time).partition("T")[0]


def date_of(time):
    """A time the monitor keeps as the report says it: "5 March 1998"."""
    import calendar

    year, month, day, _ = parts_of(time)
    return f"{day} {calendar.month_name[month]} {year}"


def with_times(frame):
    """frame (the monitor's rows of one variable) in time order, with "year",
    "month" and "when" (see decimal_year), a time read from two files kept once
    (the later file's)."""
    frame = frame.copy()
    if not len(frame):
        return frame.assign(year=[], month=[], when=[])
    parts = [parts_of(time) for time in frame["time"]]
    frame["year"] = [part[0] for part in parts]
    frame["month"] = [part[1] for part in parts]
    frame["when"] = [decimal_year(time) for time in frame["time"]]
    frame = frame.sort_values(["when", "file", "step"], kind="stable")
    return frame.drop_duplicates("time", keep="last").reset_index(drop=True)


# ---- the checks ----


def _number(value):
    """A number as a finding says it."""
    if value is None or not math.isfinite(value):
        return "no value"
    if value == 0:
        return "0"
    if abs(value) >= 1e5 or abs(value) < 1e-3:
        return f"{value:.3g}"
    return f"{value:.4g}"


def times(count, what):
    """count times what, in words: "that range" for once, "5 times that range"."""
    return what if count == 1 else f"{count:g} times {what}"


def _finding(level, check, text, since=None, last=None):
    """since is the day it was first seen, last the time it was last seen
    (None for a finding that is about the output as it stands)."""
    return {"level": level, "check": check, "text": text, "since": since, "last": last}


def _settled(finding, frame):
    """finding, lowered to WATCH if it was RUNNING_AWAY and was last seen more
    than STILL_YEARS of output ago: the simulation is not running away now."""
    last = finding["last"]
    if finding["level"] != RUNNING_AWAY or last is None:
        return finding
    if frame["when"].iloc[-1] - decimal_year(last) <= STILL_YEARS:
        return finding
    return dict(finding, level=WATCH, text=f"{finding['text']} Not since {date_of(last)}.")


def _not_finite(frame):
    """(finding, note): cells whose value is not finite, or is huge (see
    oceanval.monitor_read.HUGE), beyond those every time step has. The same
    cells at every time step are not the simulation running away: they are
    cells of no value that the files do not declare as missing (land written
    as NaN, a second missing value), which the note says."""
    counts = frame["nonfinite"].astype("int64")
    usual = int(counts.min())
    note = None
    if usual:
        note = f"{usual:,} cell{'' if usual == 1 else 's'} at every time step, taken as missing"
    bad = frame[counts > usual]
    if not len(bad):
        return None, note
    most = int(counts.max()) - usual
    return _finding(
        RUNNING_AWAY,
        NOT_FINITE,
        f"Values that are not finite (NaN, infinity, or {HUGE:g} or more in size) from {date_of(bad['time'].iloc[0])}: "
        f"{most:,} cell{'' if most == 1 else 's'} at most"
        + (f", besides the {usual:,} at every time step" if usual else "")
        + f", in {len(bad)} of {len(frame)} time steps.",
        day_of(bad["time"].iloc[0]),
        str(bad["time"].iloc[-1]),
    ), note


def _cells(frame):
    """The number of cells with values was the same throughout the first year,
    and has since fallen (to none: running away)."""
    cells = frame["cells"].astype("float64")
    none = frame[cells == 0]
    if len(none) and (cells > 0).any():
        return _finding(
            RUNNING_AWAY, CELLS,
            f"No cell has a value from {date_of(none['time'].iloc[0])}.", day_of(none["time"].iloc[0]),
        )
    start = frame["when"].iloc[0]
    baseline = cells[frame["when"] < start + BASELINE_YEARS]
    if frame["when"].iloc[-1] - start < BASELINE_YEARS or baseline.min() != baseline.max() or baseline.iloc[0] <= 0:
        return None
    usual = float(baseline.iloc[0])
    fewer = frame[cells < usual * (1 - CELLS_WATCH)]
    if not len(fewer):
        return None
    least = float(fewer["cells"].min())
    return _finding(
        WATCH,
        CELLS,
        f"Fewer cells have a value from {date_of(fewer['time'].iloc[0])}: {int(least):,} at the least, of "
        f"{int(usual):,} in the first year.",
        day_of(fewer["time"].iloc[0]),
    )


def is_kelvin(units):
    text = str(units or "").strip().lower()
    return text in ("k", "kelvin", "degk", "deg_k", "degree_kelvin", "degrees_kelvin")


def limits_of(preset, units, frame=None):
    """(lowest, highest) a variable known as preset can be, in its units; None
    for a limit it has none of."""
    low, high = LIMITS.get(preset, (None, None))
    if preset == "temperature" and is_kelvin(units):
        low, high = low + 273.15, high + 273.15
    if preset == "siconc":
        percent = "%" in str(units or "") or "percent" in str(units or "").lower()
        if not percent and frame is not None and len(frame):
            # a percentage is told from a fraction by its size where the units do not say
            percent = float(frame["max"].quantile(0.5)) > 1.5
        high = FRACTION_MOST * (100.0 if percent else 1.0)
    return low, high


def _limits(frame, preset, units):
    if preset is None:
        return []
    found = []
    low, high = limits_of(preset, units, frame)
    values = frame.dropna(subset=["min", "max"])
    if not len(values):
        return found
    if high is not None:
        over = values[values["max"] > high]
        if len(over):
            found.append(_finding(
                RUNNING_AWAY, LIMITS_CHECK,
                f"Maximum above {_number(high)} from {date_of(over['time'].iloc[0])}: "
                f"{_number(float(over['max'].max()))} at the most.",
                day_of(over["time"].iloc[0]),
                str(over["time"].iloc[-1]),
            ))
    if low is not None:
        under = values[values["min"] < low]
        if len(under):
            found.append(_finding(
                RUNNING_AWAY, LIMITS_CHECK,
                f"Minimum below {_number(low)} from {date_of(under['time'].iloc[0])}: "
                f"{_number(float(under['min'].min()))} at the least.",
                day_of(under["time"].iloc[0]),
                str(under["time"].iloc[-1]),
            ))
    elif preset in NOT_NEGATIVE:
        scale = float(values["max"].abs().max())
        if scale > 0:
            for level, share in ((RUNNING_AWAY, NEGATIVE_RUNNING_AWAY), (WATCH, NEGATIVE_WATCH)):
                under = values[values["min"] < -share * scale]
                if len(under):
                    found.append(_finding(
                        level, LIMITS_CHECK,
                        f"Below zero from {date_of(under['time'].iloc[0])}: {_number(float(under['min'].min()))} "
                        f"at the least, more than {share:.0%} of the largest value read ({_number(scale)}).",
                        day_of(under["time"].iloc[0]),
                        str(under["time"].iloc[-1]),
                    ))
                    break
    return found


def _bounds(frame, bounds):
    """A maximum above the credible upper bound, or a minimum below the lower,
    by more than BOUNDS_WATCH of the bounds' range (BOUNDS_RUNNING_AWAY:
    running away). bounds is (lowest, highest) in the variable's units, or None."""
    if bounds is None:
        return []
    low, high = bounds
    span = high - low
    values = frame.dropna(subset=["min", "max"])
    if span <= 0 or not len(values):
        return []
    found = []
    for column, edge, sign, word, side in (("max", high, 1, "Maximum", "above"), ("min", low, -1, "Minimum", "below")):
        beyond = sign * (values[column] - edge) / span
        for level, share in ((RUNNING_AWAY, BOUNDS_RUNNING_AWAY), (WATCH, BOUNDS_WATCH)):
            over = values[beyond > share]
            if len(over):
                worst = float(over[column].max() if sign > 0 else over[column].min())
                found.append(_finding(
                    level, BOUNDS_CHECK,
                    f"{word} {side} the credible bound of {_number(edge)} by more than "
                    f"{'the bounds’ range' if share == 1 else f'{share:.0%} of the bounds’ range'} ({_number(low)} to "
                    f"{_number(high)}) from {date_of(over['time'].iloc[0])}: {_number(worst)} at the "
                    f"{'most' if sign > 0 else 'least'}.",
                    day_of(over["time"].iloc[0]),
                    str(over["time"].iloc[-1]),
                ))
                break
    return found


def _extremes(frame):
    """A later minimum or maximum far beyond the range of the first year's.
    Returns (findings, NEEDS_MORE or None)."""
    values = frame.dropna(subset=["min", "max"])
    if not len(values) or values["when"].iloc[-1] - values["when"].iloc[0] < EXTREMES_FROM_YEARS:
        return [], NEEDS_MORE
    start = values["when"].iloc[0]
    baseline = values[values["when"] < start + BASELINE_YEARS]
    later = values[values["when"] >= start + BASELINE_YEARS]
    low, high = float(baseline["min"].min()), float(baseline["max"].max())
    span = high - low
    if span <= 0 or not len(later):
        return [], None
    found = []
    for column, edge, sign, word in (("max", high, 1, "Maximum"), ("min", low, -1, "Minimum")):
        beyond = sign * (later[column] - edge) / span
        for level, limit in ((RUNNING_AWAY, EXTREME_RUNNING_AWAY), (WATCH, EXTREME_WATCH)):
            over = later[beyond > limit]
            if len(over):
                worst = float(over[column].max() if sign > 0 else over[column].min())
                found.append(_finding(
                    level, EXTREMES,
                    f"{word} beyond the first year's range ({_number(low)} to {_number(high)}) by more than "
                    f"{times(limit, 'that range')} from {date_of(over['time'].iloc[0])}: {_number(worst)} at the "
                    f"{'most' if sign > 0 else 'least'}.",
                    day_of(over["time"].iloc[0]),
                    str(over["time"].iloc[-1]),
                ))
                break
    return found, None


def annual_means(frame):
    """The mean of the surface mean in each complete year (one with all
    twelve months), each month counting the same, and the size of the seasonal
    cycle in each (its largest monthly mean less its smallest, once the year's
    own trend is taken out): a frame of year, mean and cycle."""
    values = frame.dropna(subset=["mean"])
    if not len(values):
        return pd.DataFrame({"year": [], "mean": [], "cycle": []})
    monthly = values.groupby(["year", "month"], as_index=False)["mean"].mean()
    complete = [(int(year), months.sort_values("month")) for year, months in monthly.groupby("year") if len(months) == 12]
    means = np.array([float(months["mean"].mean()) for _, months in complete])
    # how much each year's mean changes in a year: taken out of its months, so
    # that a mean that is drifting is not read as a large seasonal cycle
    slopes = np.gradient(means) if len(means) > 1 else np.zeros(len(means))
    rows = []
    for (year, months), mean, slope in zip(complete, means, slopes):
        level = months["mean"].to_numpy() - slope * (months["month"].to_numpy() - 6.5) / 12
        rows.append({"year": year, "mean": float(mean), "cycle": float(level.max() - level.min())})
    return pd.DataFrame(rows, columns=["year", "mean", "cycle"])


def _drift(frame):
    """The annual mean of the surface mean has moved from the first year's
    by more than the seasonal cycle's size, the years between mostly going the
    same way. Returns (finding or None, NEEDS_MORE or None)."""
    years = annual_means(frame)
    if len(years) < DRIFT_FROM_YEARS:
        return None, NEEDS_MORE
    cycle = float(years["cycle"].median())
    means = years["mean"].to_numpy()
    moved = means - means[0]
    scale = max(cycle, 1e-12 * max(1.0, float(np.abs(means).max())))
    steps = np.diff(means)
    for level, limit in ((RUNNING_AWAY, DRIFT_RUNNING_AWAY), (WATCH, DRIFT_WATCH)):
        beyond = np.abs(moved) / scale > limit
        if not beyond[-1]:
            # a mean that came back is not drifting
            continue
        direction = np.sign(moved[-1])
        one_way = float(np.mean(np.sign(steps) == direction)) if len(steps) else 0.0
        if one_way < DRIFT_ONE_WAY:
            continue
        since = int(years["year"].to_numpy()[np.argmax(beyond)])
        return _finding(
            level, DRIFT,
            f"The annual surface mean has {'risen' if direction > 0 else 'fallen'} from {_number(float(means[0]))} "
            f"in {int(years['year'].iloc[0])} to {_number(float(means[-1]))} in {int(years['year'].iloc[-1])}, "
            f"{abs(moved[-1]) / scale:.1f} times the size of its seasonal cycle ({_number(cycle)}), beyond "
            f"{times(limit, 'its size')} since {since}.",
            str(since),
        ), None
    return None, None


def assess(frame, preset=None, units="", bounds=None):
    """What the checks find in frame, the monitor's rows of one variable
    (columns file, step, time, mean, min, max, cells, nonfinite). preset is the
    variable OceanVal knows it as ("temperature", ...), None for one of the
    user's own, which has no physical limits; units its units; bounds its
    credible (lowest, highest) in those units (see oceanval.monitor_bounds), or
    None. Returns

        {"status": the worst level found, "findings": [{"level", "check",
         "text", "since", "last"}], worst first, "checks": {check: its level, or
         NEEDS_MORE}, "steps", "first", "latest": the first and last times}
    """
    frame = with_times(frame)
    if not len(frame):
        return {
            "status": WAITING, "findings": [], "checks": {check: NEEDS_MORE for check in CHECKS},
            "steps": 0, "first": None, "latest": None,
        }
    findings = []
    notes = {}
    finding, note = _not_finite(frame)
    if note:
        notes[NOT_FINITE] = note
    for finding in (finding, _cells(frame)):
        if finding is not None:
            findings.append(finding)
    findings += _limits(frame, preset, units)
    findings += _bounds(frame, bounds)
    if bounds is None:
        notes[BOUNDS_CHECK] = "none given"
    extremes, note = _extremes(frame)
    findings += extremes
    if note:
        notes[EXTREMES] = note
    drift, note = _drift(frame)
    if drift is not None:
        findings.append(drift)
    if note:
        notes[DRIFT] = note
    if preset is None or (preset not in LIMITS and preset not in NOT_NEGATIVE and preset != "siconc"):
        notes[LIMITS_CHECK] = "none known for this variable"
    findings = [_settled(finding, frame) for finding in findings]
    checks = {}
    for check in CHECKS:
        levels = [finding["level"] for finding in findings if finding["check"] == check]
        checks[check] = max(levels, key=ORDER.index) if levels else notes.get(check, OK)
    findings.sort(key=lambda finding: -ORDER.index(finding["level"]))
    status = max((finding["level"] for finding in findings), key=ORDER.index, default=OK)
    return {
        "status": status,
        "findings": findings,
        "checks": checks,
        "steps": int(len(frame)),
        "first": str(frame["time"].iloc[0]),
        "latest": str(frame["time"].iloc[-1]),
    }
