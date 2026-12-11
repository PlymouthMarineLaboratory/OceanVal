"""Thinning profiles: which of many profiles are matched with the model, and
which of their levels.

Profile datasets such as EN4 hold far more than a validation needs, unevenly:
a glider or a mooring gives hundreds of profiles in one place, an XBT stops
far above the sea bed, and a CTD cast of 400 levels makes as many rows to
match as twenty bottle casts. Matching all of it takes more memory than there
is, and the statistics are then mostly of the places and casts sampled most.

So profiles are thinned as they are read (the user's design, 2026-12-10), by
four options (DEFAULTS):

    cell          the size of the cells the ocean is cut into, in degrees
    max_profiles  the most profiles kept in each cell in each month of each
                  year (None for all of them)
    coverage      the share of the water column a profile must reach: its
                  deepest sample must be at least this share of the model's
                  water depth there, or of 2000 m where the sea is deeper
                  (COVERAGE_MAX_DEPTH: Argo floats stop there). 0 for any
    levels        whether a kept profile's levels are thinned to standard
                  depths

A profile covers the water column when it also has MIN_SAMPLES samples, the
shallowest within TOP_WITHIN of the surface. Profiles where the model gives
no water depth are left out. A surface matchup asks only for a sample in the
top SURFACE_DEPTH, which is all it reads.

In each cell and month the profiles are put in one order, and the first
max_profiles are kept: those whose temperature and salinity both cover the
water column before those with temperature alone; then spread over the days
(each day's best profile before any day's second best, so that one mooring
cannot fill a cell); then the greater share of the water column, the more
samples, the earlier time, and the position. Nothing is random: the same
profiles are always chosen. As the profiles with salinity come first, those
chosen for a matchup that needs salinity are those chosen for one that does
not, less the ones without it, so the two share one reading of the files.

A kept profile's levels are thinned to the World Ocean Atlas's standard depths
(STANDARD_DEPTHS): for each, the sample nearest it, as it was measured (one
with salinity before one without). Its shallowest and deepest samples are
always kept, so the profile reaches as far as it did.

Only numpy and pandas are used here: the profiles are arrays, not netCDF.
"""

import numpy as np
import pandas as pd

# the fewest samples of a profile that covers the water column (stratification.MIN_SAMPLES)
MIN_SAMPLES = 3
# how far below the surface its shallowest sample may be (m)
TOP_WITHIN = 10.0
# the depth the share of the water column is of, where the sea is deeper (m)
COVERAGE_MAX_DEPTH = 2000.0
# the samples of a surface matchup (m), as matchall keeps them
SURFACE_DEPTH = 5.0

DEFAULTS = {"cell": 1.0, "max_profiles": 5, "coverage": 0.8, "levels": True}
# what the window offers for each (None: every profile)
CELLS = (0.25, 0.5, 1.0, 2.0)
MAX_PROFILES = (1, 2, 5, 10, 20, None)
COVERAGES = (0.0, 0.5, 0.8, 0.9)
LARGEST_CELL = 30.0

# the standard depths of the World Ocean Atlas (m): every 5 m to 100 m, 25 m to 500 m, 50 m to 2000 m and 100 m to 5500 m
STANDARD_DEPTHS = np.concatenate(
    [np.arange(0, 100, 5), np.arange(100, 500, 25), np.arange(500, 2000, 50), np.arange(2000, 5501, 100)]
).astype(float)


def check(value):
    """The thinning asked for, as a dict of every option (DEFAULTS), or None
    for no thinning. value is None or True (the defaults), False (none) or a
    dict of some of the options. ValueError if it is anything else."""
    if value is None or value is True:
        return dict(DEFAULTS)
    if value is False:
        return None
    if not isinstance(value, dict):
        raise ValueError("thinning must be a dict of options, True for the defaults or False for no thinning")
    unknown = [x for x in value if x not in DEFAULTS]
    if unknown:
        raise ValueError(
            f"thinning has no option {', '.join(repr(x) for x in unknown)}: its options are "
            f"{', '.join(repr(x) for x in DEFAULTS)}"
        )
    found = dict(DEFAULTS, **value)
    cell = found["cell"]
    if isinstance(cell, bool) or not isinstance(cell, (int, float)) or not 0 < cell <= LARGEST_CELL:
        raise ValueError(f"thinning's cell is a size in degrees, more than 0 and at most {LARGEST_CELL:g}, not {cell!r}")
    most = found["max_profiles"]
    if most is not None and (isinstance(most, bool) or not isinstance(most, int) or most < 1):
        raise ValueError(f"thinning's max_profiles is a whole number of 1 or more, or None for all, not {most!r}")
    coverage = found["coverage"]
    if isinstance(coverage, bool) or not isinstance(coverage, (int, float)) or not 0 <= coverage <= 1:
        raise ValueError(f"thinning's coverage is a share from 0 to 1, not {coverage!r}")
    if not isinstance(found["levels"], bool):
        raise ValueError(f"thinning's levels is True or False, not {found['levels']!r}")
    return {"cell": float(cell), "max_profiles": most, "coverage": float(coverage), "levels": found["levels"]}


def key(options):
    """A name for the thinning options (check's), which tells any two apart: "off" for None."""
    if options is None:
        return "off"
    most = "all" if options["max_profiles"] is None else options["max_profiles"]
    return f"cell{options['cell']:g}_most{most}_coverage{options['coverage']:g}_levels{int(options['levels'])}"


def is_default(options):
    """Whether options (check's) are the defaults."""
    return options == DEFAULTS


def describe(options, surface=False):
    """What the thinning options (check's) do, as the end of a sentence
    starting "The profiles were thinned: ". surface for a surface matchup,
    which no share of the water column is asked of."""
    if options is None:
        return "every profile and level is used"
    cell = f"{options['cell']:g}° cell"
    if options["max_profiles"] is None:
        parts = [f"every profile in each {cell}"]
    else:
        count = options["max_profiles"]
        parts = [f"at most {count} profile{'' if count == 1 else 's'} in each {cell} in each month"]
    if not surface and options["coverage"] > 0:
        parts.append(
            f"each reaching at least {options['coverage'] * 100:g}% of the water column "
            f"(of its top {COVERAGE_MAX_DEPTH:g} m, where it is deeper)"
        )
    if options["levels"]:
        parts.append("their levels thinned to standard depths")
    return ", ".join(parts)


def report_text(record, source, surface=False):
    """What a report page says of how the profiles of source were thinned,
    from the record of its matchup (matchup_dict.pkl); None if they were not.
    surface for a surface matchup."""
    options = (record or {}).get("thinning")
    if not isinstance(options, dict):
        return None
    text = f"The {source} profiles compared are a subset of those available: {describe(options, surface=surface)}."
    if record.get("salinity_needed"):
        text += " Profiles without salinity were left out."
    return text


def spans(depth, good):
    """How many samples each profile has, and the depths of its shallowest and
    deepest, as three arrays: depth is the depths of the profiles' levels (a
    row for each profile) and good whether each is a sample. A profile with
    none has inf and -inf."""
    count = good.sum(axis=1)
    top = np.where(good, depth, np.inf).min(axis=1)
    deep = np.where(good, depth, -np.inf).max(axis=1)
    return count, top, deep


def _covers(span, options, limit, surface_only):
    """Whether each profile's samples (span, from spans) cover the water
    column, whose share is of limit (the water depth, to COVERAGE_MAX_DEPTH;
    None if it is not known), or for a surface matchup have one in its top."""
    count, top, deep = span
    if surface_only:
        return (count > 0) & (top <= SURFACE_DEPTH)
    if options["coverage"] <= 0:
        return count > 0
    covers = (count >= MIN_SAMPLES) & (top <= TOP_WITHIN)
    if limit is not None:
        covers &= deep >= options["coverage"] * limit
    return covers


def choose(options, lon, lat, month, day, when, temperature, both, water_depth=None, surface_only=False):
    """Which profiles are kept, and which of those have salinity, as two
    boolean arrays.

    options are the thinning options (check's, not None). Each profile has its
    lon and lat, the month and the day it was made in (any numbers that tell
    the months and the days apart) and when (a number that orders them);
    temperature and both are its samples of temperature and of temperature and
    salinity both (from spans). water_depth is the model's water depth at
    each (NaN where it has no sea), or None if it is not known: no share of
    the water column is then asked. surface_only for a surface matchup."""
    lon = np.asarray(lon, dtype=float)
    lat = np.asarray(lat, dtype=float)
    limit = None
    sea = np.ones(len(lon), dtype=bool)
    if water_depth is not None:
        water_depth = np.asarray(water_depth, dtype=float)
        sea = np.isfinite(water_depth) & (water_depth > 0)
        limit = np.minimum(np.where(sea, water_depth, np.nan), COVERAGE_MAX_DEPTH)
    with np.errstate(invalid="ignore"):
        with_salinity = sea & _covers(both, options, limit, surface_only)
        fit = sea & (with_salinity | _covers(temperature, options, limit, surface_only))
    keep = np.zeros(len(lon), dtype=bool)
    if not fit.any():
        return keep, keep.copy()
    # how good each is: a shallower top for the surface, else the share of the water column it reaches
    count = np.where(with_salinity, both[0], temperature[0])
    if surface_only:
        best = np.where(with_salinity, both[1], temperature[1])
    else:
        deep = np.where(with_salinity, both[2], temperature[2])
        with np.errstate(invalid="ignore", divide="ignore"):
            best = -(deep if limit is None else np.minimum(deep / limit, 1.0))
    index = np.flatnonzero(fit)
    frame = pd.DataFrame(
        {
            "x": np.floor(lon[index] / options["cell"]).astype(np.int64),
            "y": np.floor(lat[index] / options["cell"]).astype(np.int64),
            "month": np.asarray(month)[index],
            "without": ~with_salinity[index],
            "day": np.asarray(day)[index],
            "best": best[index],
            "fewer": -count[index],
            "when": np.asarray(when)[index],
            "lon": lon[index],
            "lat": lat[index],
            "index": index,
        }
    )
    cell = ["x", "y", "month"]
    order = ["best", "fewer", "when", "lon", "lat"]
    # each day's profiles, best first, give the turn each is taken in
    frame = frame.sort_values(cell + ["without", "day"] + order, kind="mergesort")
    frame["turn"] = frame.groupby(cell + ["without", "day"], sort=False).cumcount()
    frame = frame.sort_values(cell + ["without", "turn"] + order, kind="mergesort")
    if options["max_profiles"] is not None:
        frame = frame.loc[frame.groupby(cell, sort=False).cumcount() < options["max_profiles"]]
    keep[frame["index"].to_numpy()] = True
    return keep, keep & with_salinity


def standard_levels(depth, good, salinity=None):
    """Which samples of each profile are kept when its levels are thinned to
    STANDARD_DEPTHS, as a boolean array shaped as depth (a row for each
    profile, good whether each level is a sample): for each standard depth
    the sample nearest it (one with salinity, where salinity says so, before
    one without; the shallower of two as near), and the profile's shallowest
    and deepest samples, and those of its salinity."""
    depth = np.asarray(depth, dtype=float)
    good = np.asarray(good, dtype=bool)
    keep = np.zeros(good.shape, dtype=bool)
    rows, levels = np.nonzero(good)
    if len(rows) == 0:
        return keep
    found = depth[rows, levels]
    after = np.clip(np.searchsorted(STANDARD_DEPTHS, found), 1, len(STANDARD_DEPTHS) - 1)
    nearest = np.where(found - STANDARD_DEPTHS[after - 1] <= STANDARD_DEPTHS[after] - found, after - 1, after)
    distance = np.abs(found - STANDARD_DEPTHS[nearest])
    without = np.zeros(len(rows), dtype=bool) if salinity is None else ~np.asarray(salinity, dtype=bool)[rows, levels]
    # the first of each profile's samples at each standard depth, in this order
    order = np.lexsort((found, distance, without, nearest, rows))
    group = rows[order] * len(STANDARD_DEPTHS) + nearest[order]
    first = np.ones(len(order), dtype=bool)
    first[1:] = group[1:] != group[:-1]
    chosen = order[first]
    keep[rows[chosen], levels[chosen]] = True
    for mask in [good] if salinity is None else [good, good & np.asarray(salinity, dtype=bool)]:
        some = mask.any(axis=1)
        index = np.flatnonzero(some)
        keep[index, np.where(mask, depth, np.inf).argmin(axis=1)[index]] = True
        keep[index, np.where(mask, depth, -np.inf).argmax(axis=1)[index]] = True
    return keep
