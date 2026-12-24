"""The dates of a netCDF time axis, from its numbers, its units ("days since
1990-01-01") and its calendar.

Everything the CF conventions allow is read (section 4.4 of version 1.13): any
of UDUNITS' units of time, the date after them written in any way UDUNITS
reads, with a time zone or without, and every calendar, utc with its leap
seconds and those a file defines itself among them. cftime, which the rest of
OceanVal reads times with, refuses months and years in most calendars (the
World Ocean Atlas' times are months since 1965), weeks and a file's own
calendar, and passes over a time zone written "-6:00" and an hour on its own.

A month or a year is the calendar's, as CDO and nctoolkit have it: 1.5 months
since 1 January is half way through February. (UDUNITS' month is a twelfth of
365.2422 days, by which the times of two months can be in one.)

It imports nothing of OceanVal: viewer_times, which uses it, is run as a script.
"""

import re
from typing import NamedTuple

import numpy as np

DAY = 86_400
# a year this far from year 0 is no date: the numbers are not what the units say
YEARS_MOST = 1_000_000
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")

# UDUNITS' units of time in seconds, but for the month and the year, which are the calendar's
_SECONDS = {
    "s": 1, "sec": 1, "second": 1, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600, "d": DAY, "day": DAY,
    "week": 7 * DAY, "fortnight": 14 * DAY, "common_year": 365 * DAY, "leap_year": 366 * DAY, "julian_year": 365.25 * DAY,
    "gregorian_year": 365.2425 * DAY, "tropical_year": 3.15569259747e7, "sidereal_year": 3.155815e7,
    "lunar_month": 29.530589 * DAY, "tropical_month": 27.321582 * DAY, "sidereal_month": 27.321661 * DAY,
    "sidereal_day": 8.616409e4, "sidereal_hour": 3.590170e3, "sidereal_minute": 5.983617e1, "sidereal_second": 0.9972696,
    "jiffy": 0.01, "jiffie": 0.01, "shake": 1e-8,
}
_MONTHS = {"month": 1, "mon": 1, "year": 12, "yr": 12}
# what can be put before them, by its name and its symbol
_PREFIXES = {
    "tera": ("T", 1e12), "giga": ("G", 1e9), "mega": ("M", 1e6), "kilo": ("k", 1e3), "hecto": ("h", 1e2), "deka": ("da", 1e1),
    "deca": ("da", 1e1), "deci": ("d", 1e-1), "centi": ("c", 1e-2), "milli": ("m", 1e-3), "micro": ("u", 1e-6),
    "nano": ("n", 1e-9), "pico": ("p", 1e-12), "femto": ("f", 1e-15), "atto": ("a", 1e-18),
}

_SINCE = re.compile(r"(.*?)(?:\b(?:since|after|from|ref)\b|@)(.*)", re.I | re.S)
_UNIT = re.compile(r"\(?\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)?[\s.*]*([a-z_\u00b5\u03bc]+)\s*\)?", re.I)
# a date (or a year, or a year and month), an hour with or without what comes after it, and a time zone
_DATE = re.compile(r"\s*([+-]?\d+)(?:[-/.](\d{1,2})(?:[-/.](\d+))?(?!\d))?(.*)", re.S)
_CLOCK = re.compile(r"[t_,\s]*(\d{1,2})(?::(\d{1,2})(?::(\d{1,2}(?:\.\d*)?))?|(\d\d)(\d\d(?:\.\d*)?)?)?(?![\d:])(.*)", re.I | re.S)
_ZONE = re.compile(r"[\s,]*(?:z|utc|gmt)?\s*([+-]?)(\d{1,2}):?(\d\d)?(?![\d:])", re.I)
# CDO's other way of writing times: the digits of the date itself
_DIGITS = re.compile(r"\s*(?:day|month|year)s?\s+as\s+%Y(%m)?(%d)?(?:\.%f)?\s*", re.I)

# the days a leap second was added at the end of the day before
_LEAPS = (
    "1972-07-01", "1973-01-01", "1974-01-01", "1975-01-01", "1976-01-01", "1977-01-01", "1978-01-01", "1979-01-01", "1980-01-01",
    "1981-07-01", "1982-07-01", "1983-07-01", "1985-07-01", "1988-01-01", "1990-01-01", "1991-01-01", "1992-07-01", "1993-07-01",
    "1994-07-01", "1996-01-01", "1997-07-01", "1999-01-01", "2006-01-01", "2009-01-01", "2012-07-01", "2015-07-01", "2017-01-01",
)


# ---- the units ----

class Since(NamedTuple):
    """What the units of a time axis say: how long one of them is, in seconds or, if monthly, in months, and the date they
    are counted from: its month (counted from January of year 0), its day, and the seconds into it."""

    size: float
    monthly: bool
    month: int
    day: int
    seconds: float


def unit(text):
    """(how long a unit of time is, whether that is in months of the calendar and not in seconds), or None if text is
    not one."""
    found = _UNIT.fullmatch(text.strip())
    if found is None:
        return None
    number, name = float(found[1] or 1), found[2]

    def known(word):
        # (a symbol has no plural: ds is a tenth of a second)
        for word in (word, word[:-1] if word.endswith("s") and len(word) > 2 else word):
            if word in _SECONDS:
                return number * _SECONDS[word], False
            if word in _MONTHS:
                return number * _MONTHS[word], True
        return None

    whole = known(name.lower())
    if whole is not None:
        return whole
    name = name.replace("\u00b5", "u").replace("\u03bc", "u")
    for long, (short, factor) in _PREFIXES.items():
        # (a symbol's capitals matter: ms is not Ms)
        rest = name[len(long):] if name.lower().startswith(long) else name[len(short):] if name.startswith(short) else ""
        size = known(rest.lower())
        if size is not None:
            return size[0] * factor, size[1]
    return None


def reference(text):
    """(the month counted from January of year 0, the day, the seconds into it) of a date and time, or None if text does
    not start with one. The seconds are those of the time zone with no offset, so they can be of the day before or
    after."""
    # (1-JAN-1990)
    text = re.sub(r"[a-z]{3,9}", _month_number, text.strip("\0 \t\r\n"), flags=re.I)
    found = _DATE.match(text)
    if found is None:
        return None
    year, month, day, rest = found.groups()
    if month is None:
        digits = year.lstrip("+-")
        if len(digits) < 4 or re.match(r"[-/.]\d", rest):
            return None
        if len(digits) in (6, 8):
            year, month, day = year[:-len(digits) + 4], digits[4:6], digits[6:] or None
    year, month, day = int(year), max(1, int(month or 1)), max(1, int(day or 1))
    if day > 31 and 0 < year <= 31:
        # the year last
        year, day = day, year
    if month > 12 or day > 31:
        return None
    seconds = 0.0
    clock = _CLOCK.match(rest)
    if clock is not None:
        hour, minute, second, minute_too, second_too, rest = clock.groups()
        seconds = 3600 * int(hour) + 60 * int(minute or minute_too or 0) + float(second or second_too or 0)
    zone = _ZONE.match(rest)
    if zone is not None and int(zone[2]) <= 15:
        ahead = 3600 * int(zone[2]) + 60 * int(zone[3] or 0)
        seconds -= -ahead if zone[1] == "-" else ahead
    return 12 * year + month - 1, day, seconds


def _month_number(found):
    names = [name[:3].lower() for name in MONTHS]
    start = found[0][:3].lower()
    return str(names.index(start) + 1) if start in names else found[0]


def parse(units):
    """The Since of units, or None if they are not "something since a date"."""
    found = _SINCE.fullmatch(units)
    size = unit(found[1]) if found else None
    date = reference(found[2]) if size else None
    return Since(*size, *date) if date else None


def dated(units):
    """Whether units are those of dates."""
    return parse(units) is not None or _DIGITS.fullmatch(units) is not None


def words(units):
    """What units are of, without the date they are since."""
    found = _SINCE.fullmatch(units)
    return (found[1] if found else units).strip("\0 \t\r\n")


# ---- the calendars ----

class _Calendar:
    """A calendar whose years go round: the days of the months of so many years, from year 0, and then again. A month is
    counted from January of year 0, and a day from its first."""

    def __init__(self, lengths=(31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31), years=1, leap=lambda year: False, leap_month=2):
        months = [
            length + (month == leap_month and leap(year)) for year in range(years) for month, length in enumerate(lengths, 1)
        ]
        self.starts = np.r_[0, np.cumsum(months)]

    def first(self, months):
        """The first day of months."""
        cycles, months = np.divmod(months, len(self.starts) - 1)
        return cycles * self.starts[-1] + self.starts[months]

    def day(self, month, day):
        """The day that is a month's."""
        return self.first(month) + day - 1

    def date(self, days):
        """(the months days are in, their numbers in them)."""
        cycles, days = np.divmod(days, self.starts[-1])
        months = np.searchsorted(self.starts, days, side="right") - 1
        return cycles * (len(self.starts) - 1) + months, days - self.starts[months] + 1


_GREGORIAN = _Calendar(years=400, leap=lambda year: year % 4 == 0 and (year % 100 != 0 or year % 400 == 0))
_JULIAN = _Calendar(years=4, leap=lambda year: year % 4 == 0)


class _Standard:
    """Gregorian from 15 October 1582, and Julian up to the day before it, which was the 4th."""

    month = 12 * 1582 + 9
    start = _GREGORIAN.day(month, 15)
    # by how many the Julian calendar's count of a day is more
    more = _JULIAN.day(month, 5) - start

    def first(self, months):
        return np.where(months > self.month, _GREGORIAN.first(months), _JULIAN.first(months) - self.more)

    def day(self, month, day):
        calendar, more = (_JULIAN, self.more) if (month, day) < (self.month, 15) else (_GREGORIAN, 0)
        return calendar.day(month, day) - more

    def date(self, days):
        new, old = _GREGORIAN.date(days), _JULIAN.date(days + self.more)
        return tuple(np.where(days >= self.start, one, other) for one, other in zip(new, old))


_CALENDARS = {
    "standard": _Standard(), "proleptic_gregorian": _GREGORIAN, "julian": _JULIAN, "utc": _GREGORIAN, "tai": _GREGORIAN,
    "noleap": _Calendar(), "all_leap": _Calendar(leap=lambda year: True), "360_day": _Calendar([30] * 12),
    # no dates: the time of year is always the same
    "none": None,
}
# the other names of some of them, without what is not a letter or a number
_SAME = {
    "": "standard", "gregorian": "standard", "365": "noleap", "365day": "noleap", "365days": "noleap",
    "366": "all_leap", "366day": "all_leap", "366days": "all_leap", "360": "360_day", "360days": "360_day",
}
_SAME.update({name.replace("_", ""): name for name in _CALENDARS})


def calendar_of(name, month_lengths=None, leap_year=None, leap_month=None):
    """(what CF calls a calendar, its _Calendar: None if it has no dates). One that is none of CF's is the file's own if
    the lengths of its months are given (its leap years are every fourth from leap_year), and else read as the standard
    one, as CDO does."""
    known = _SAME.get(re.sub(r"[\W_]+", "", str(name or "")).lower())
    if month_lengths is None or np.size(month_lengths) != 12 or (known is not None and name):
        known = known or "standard"
        return known, _CALENDARS[known]
    lengths = [int(length) for length in np.ravel(month_lengths)]
    if leap_year is None:
        return name or "its own", _Calendar(lengths)
    leap_year, leap_month = int(np.ravel(leap_year)[0]), int(np.ravel(2 if leap_month is None else leap_month)[0])
    return name or "its own", _Calendar(lengths, 4, lambda year: (year - leap_year) % 4 == 0, leap_month)


# ---- the dates ----

def decode(values, units, calendar="", month_lengths=None, leap_year=None, leap_month=None):
    """The date and time each of values is, as ISO text ("1990-01-16 12:00:00", with a fraction of a second only if it has
    one), or None if the units and the calendar (and what the file says of its own calendar) give no dates. None of values
    is missing."""
    since = parse(units)
    name, rule = calendar_of(calendar, month_lengths, leap_year, leap_month)
    if rule is None or (since is None and not _DIGITS.fullmatch(units)):
        return None
    stored = np.asarray(values).ravel()
    count = stored.astype("float64")
    # the most a number can be from the one meant, as a file keeps only so many digits of it
    error = np.spacing(np.abs(stored)).astype("float64") if stored.dtype.kind == "f" else np.zeros(len(stored))
    leap = np.zeros(len(stored), dtype=bool)
    if since is None:
        days, seconds = _from_digits(count, units, rule)
    elif since.monthly:
        # (within a few seconds of the start of a month is its start: 13 months as 1.083333 years)
        months = since.month + _whole(count * since.size, np.maximum(1e-6, 2 * error * since.size))
        days, seconds = _through(months, rule)
        days, seconds = days + since.day - 1, since.seconds + seconds
    else:
        days, seconds = rule.day(since.month, since.day), since.seconds + count * since.size
        if name == "utc":
            seconds, leap = _by_the_clock(days * DAY + since.seconds, count * since.size)
            days = 0
        # a time is a whole second if it is as near to one as can be told
        seconds = _whole(seconds, np.maximum(1e-3, error * since.size))
    more = np.floor(seconds / DAY)
    months, day = rule.date(days + more.astype("int64"))
    if (np.abs(months) > 12 * YEARS_MOST).any():
        return None
    return _text(months, day, seconds - more * DAY, leap)


def _whole(numbers, error):
    """Numbers, those no farther from a whole one than error being it."""
    near = np.round(numbers)
    return np.where(np.abs(numbers - near) <= error, near, numbers)


def _through(months, rule):
    """(the first day of months, the seconds that the fractions of them are into it, to the nearest)."""
    whole = np.floor(months)
    first = rule.first(whole.astype("int64"))
    length = rule.first(whole.astype("int64") + 1) - first
    return first, np.round((months - whole) * length * DAY)


def _from_digits(count, units, rule):
    """(the days, the seconds into them) of numbers that are the digits of dates: 19900115.5 is noon."""
    has_month, has_day = _DIGITS.fullmatch(units).groups()
    whole = np.floor(count)
    part, whole = count - whole, whole.astype("int64")
    if has_day:
        return rule.first(whole // 10000 * 12 + whole // 100 % 100 - 1) + whole % 100 - 1, np.round(part * DAY)
    return _through(whole // 100 * 12 + whole % 100 - 1 + part if has_month else count * 12, rule)


def _by_the_clock(start, elapsed):
    """The seconds from the first day of year 0 by the clock, in the utc calendar, that are elapsed after start, and which
    of them are leap seconds: the clock's last second of the day, a second time."""
    days = np.array(_LEAPS, dtype="datetime64[D]").astype("int64") + _GREGORIAN.day(12 * 1970, 1)
    leaps = days * float(DAY)
    at = start + np.searchsorted(leaps, start, side="right") + elapsed
    leaps += np.arange(len(leaps))
    count = np.searchsorted(leaps, at, side="right")
    return at - count, (count > 0) & (at < leaps[count - 1] + 1)


def _text(months, day, seconds, leap):
    whole = np.floor(seconds)
    micro = np.minimum(np.round((seconds - whole) * 1e6), 999_999).astype("int64")
    whole = whole.astype("int64")
    parts = (months // 12, months % 12 + 1, day, whole // 3600, whole // 60 % 60, whole % 60 + leap, micro)
    return [
        f"{'-' if year < 0 else ''}{abs(year):04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"
        + (f".{micro:06d}" if micro else "")
        for year, month, day, hour, minute, second, micro in zip(*(part.tolist() for part in parts))
    ]
