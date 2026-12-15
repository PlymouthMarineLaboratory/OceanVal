"""The times of the simulation monitor's rows (see oceanval.sim_monitor), as
it keeps them, "YYYY-MM-DDTHH:MM:SS", read whatever the model's calendar (so
30 February is read): for putting them in order, drawing them as years with a
fraction, and saying them as dates.
"""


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
