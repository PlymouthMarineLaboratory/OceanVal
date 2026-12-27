"""EN4 profiles: quality controlled temperature and salinity profiles of the
global ocean, from the Met Office Hadley Centre.

EN.4.2.2 (Good, Martin and Rayner, 2013; https://www.metoffice.gov.uk/hadobs/en4/)
gathers the profiles of the World Ocean Database, GTSPP, Argo and ASBO, from
1900 to the present, quality controlled. Its profiles come as one zip a year,
for the whole ocean, of twelve monthly netCDF files: the server cannot cut a
region out, so a year is downloaded whole, 0.5 to 0.9 GB a year since 2012
(MB_PER_YEAR). The profiles with Gouretski and Reseghetti (2010) XBT and
Gouretski and Cheng (2020) MBT corrections (g10) are used.

A level is kept when the profile's position and its temperature profile are
accepted (QC '1', not '4' reject), and the level's depth and temperature are
too; its salinity is kept when the salinity profile and level are accepted,
and is missing otherwise. A profile that EN4 flags as a duplicate of a better
one nearby (bit 2 of QC_FLAGS_PROFILES) is left out. The temperature is
potential temperature (POTM_CORRECTED), the salinity practical
(PSAL_CORRECTED), the depth in metres (DEPH_CORRECTED).

Each year is downloaded once per process, and only the profiles in the box
asked for are kept from it, thinned as each month is read (oceanval.thinning:
so many profiles in each cell each month, those that cover the water column,
their levels at standard depths), so that the whole of a year is never held
as rows. What is kept of a year is put in a temporary folder, not in memory.
A run tells what it will ask of EN4 first (expect), so that a year's zip is
read once for all of it.

Years kept in the data store (they are only if asked for in the window: see
data_store.en4) are read from there, and not downloaded. Those files are the
store's, and are never removed here.
"""

import atexit
import contextlib
import os
import shutil
import tempfile
import threading
import zipfile

import numpy as np
import pandas as pd

from oceanval import thinning as thinning_mod

VERSION = "EN.4.2.2"
CORRECTIONS = "g10"
SITE = "https://www.metoffice.gov.uk/hadobs/en4/"
# the address said to be failing when a download does, for the window
API_BASE = SITE
TIMEOUT = 600
FIRST_YEAR = 1900

# the columns of a year's profiles: the point format, ices.POINT_COLUMNS, with
# the temperature as the observation, and the salinity beside it
POINT_COLUMNS = ["lon", "lat", "year", "month", "day", "depth", "observation"]
COLUMNS = POINT_COLUMNS + ["salinity"]
# whether a thinned profile's salinity covers the water column too (oceanval.thinning), beside its rows
WITH_SALINITY = "with_salinity"

# the size of each year's zip, in MB, as the server gave it on 2026-11-17 (the
# current year's grows each month); a year not here is taken to be as big as
# the last one that is
MB_PER_YEAR = {
    1900: 0, 1901: 0, 1902: 0, 1903: 0, 1904: 0, 1905: 0, 1906: 0, 1907: 0, 1908: 0, 1909: 0,
    1910: 0, 1911: 1, 1912: 0, 1913: 0, 1914: 0, 1915: 0, 1916: 0, 1917: 0, 1918: 0, 1919: 0,
    1920: 0, 1921: 0, 1922: 0, 1923: 0, 1924: 1, 1925: 1, 1926: 1, 1927: 1, 1928: 1, 1929: 1,
    1930: 1, 1931: 1, 1932: 1, 1933: 1, 1934: 1, 1935: 2, 1936: 2, 1937: 2, 1938: 2, 1939: 2,
    1940: 1, 1941: 2, 1942: 2, 1943: 3, 1944: 6, 1945: 7, 1946: 5, 1947: 8, 1948: 10, 1949: 12,
    1950: 18, 1951: 18, 1952: 24, 1953: 21, 1954: 19, 1955: 16, 1956: 18, 1957: 21, 1958: 24, 1959: 23,
    1960: 26, 1961: 28, 1962: 31, 1963: 36, 1964: 35, 1965: 37, 1966: 40, 1967: 43, 1968: 43, 1969: 49,
    1970: 42, 1971: 48, 1972: 52, 1973: 51, 1974: 59, 1975: 46, 1976: 44, 1977: 50, 1978: 62, 1979: 57,
    1980: 56, 1981: 62, 1982: 55, 1983: 68, 1984: 71, 1985: 79, 1986: 87, 1987: 100, 1988: 92, 1989: 87,
    1990: 129, 1991: 148, 1992: 164, 1993: 221, 1994: 225, 1995: 245, 1996: 205, 1997: 211, 1998: 221, 1999: 207,
    2000: 195, 2001: 194, 2002: 166, 2003: 185, 2004: 260, 2005: 308, 2006: 288, 2007: 346, 2008: 378, 2009: 381,
    2010: 396, 2011: 388, 2012: 528, 2013: 692, 2014: 780, 2015: 727, 2016: 869, 2017: 838, 2018: 925, 2019: 894,
    2020: 699, 2021: 667, 2022: 681, 2023: 683, 2024: 690, 2025: 720, 2026: 571,
}

# bit 2 of QC_FLAGS_PROFILES: another profile within 0.2 degrees and 1 hour looks better
DUPLICATE_BIT = 1 << 2
ACCEPT = b"1"


def url(year):
    """The address of a year's zip of profiles: those to 2020 are in a folder
    of their own, the later ones beside it."""
    name = f"{VERSION}.profiles.{CORRECTIONS}.{int(year)}.zip"
    if int(year) <= 2020:
        return f"{SITE}data/en4-2-1/{VERSION}/{name}"
    return f"{SITE}data/en4-2-1/{name}"


def year_mb(year):
    """The size of a year's zip, in MB (see MB_PER_YEAR)."""
    year = int(year)
    if year in MB_PER_YEAR:
        return MB_PER_YEAR[year]
    known = [x for x in MB_PER_YEAR if x <= year]
    return MB_PER_YEAR[max(known)] if known else 0


def total_gb(start_year, end_year, held=()):
    """Roughly how many GB downloading the years start_year to end_year takes,
    but for those held."""
    if start_year is None or end_year is None or int(start_year) > int(end_year):
        return 0.0
    return sum(year_mb(x) for x in range(int(start_year), int(end_year) + 1) if x not in held) / 1000


def sizes():
    """MB_PER_YEAR as a dict of str years, for the window."""
    return {str(year): mb for year, mb in MB_PER_YEAR.items()}


def _accepted(flags):
    """Whether each of an array of QC characters is accepted."""
    return np.asarray(flags) == ACCEPT


def _rows_of(variable, index):
    """The rows index of a variable, which is read whole first: netCDF reads
    a list of rows one run at a time, unpacking a chunk for each, which took
    minutes for a month of the whole ocean, where reading it all takes under
    a second."""
    return variable[:][index]


def _filled(variable, index):
    """A 2D variable's rows index, as floats with NaN for missing."""
    return np.ma.filled(np.ma.asarray(_rows_of(variable, index)).astype(float), np.nan)


def _accepted_profiles(f, lon_lim=None, lat_lim=None):
    """The lon and lat of every profile of the open monthly file f, and the
    index of those that pass quality control in the box."""
    f.set_auto_mask(True)
    lon = np.asarray(f["LONGITUDE"][:], dtype=float)
    lon = np.where(lon > 180, lon - 360, lon)
    lat = np.asarray(f["LATITUDE"][:], dtype=float)
    keep = _accepted(f["POSITION_QC"][:]) & _accepted(f["PROFILE_POTM_QC"][:])
    keep &= (np.asarray(f["QC_FLAGS_PROFILES"][:]) & DUPLICATE_BIT) == 0
    keep &= np.asarray(f["PROFILE_DEPH_QC"][:]) != b"4"
    keep &= np.isfinite(lon) & np.isfinite(lat)
    if lon_lim is not None:
        keep &= (lon >= lon_lim[0]) & (lon <= lon_lim[1])
    if lat_lim is not None:
        keep &= (lat >= lat_lim[0]) & (lat <= lat_lim[1])
    return lon, lat, np.flatnonzero(keep)


def _month_places(source, lon_lim=None, lat_lim=None):
    """Where the profiles of one monthly profile file that pass quality
    control in the box are: a dataframe of lon and lat, each place once."""
    import netCDF4

    from oceanval.netcdf_lock import LOCK

    in_memory = isinstance(source, (bytes, bytearray))
    with LOCK, (netCDF4.Dataset("en4", memory=source) if in_memory else netCDF4.Dataset(source)) as f:
        lon, lat, index = _accepted_profiles(f, lon_lim, lat_lim)
    return pd.DataFrame({"lon": lon[index], "lat": lat[index]}).drop_duplicates()


def _water_at(places, lon, lat):
    """The water depth at each lon and lat, from places (a dataframe of lon,
    lat and water_depth, each place once): NaN where it has none."""
    asked = pd.DataFrame({"lon": lon, "lat": lat})
    return asked.merge(places, on=["lon", "lat"], how="left").water_depth.to_numpy()


def _month_arrays(source, lon_lim=None, lat_lim=None):
    """The profiles of one monthly profile file that pass quality control, in
    the box lon_lim, lat_lim (None for all), as a dict of arrays: lon, lat
    and juld (days since 1950) of each profile, and depth, temperature,
    salinity (NaN where it is not accepted) and good (whether the level is
    kept) of its levels, a row for each profile. None if there are none.
    source is the file's path or its bytes."""
    import netCDF4

    from oceanval.netcdf_lock import LOCK

    in_memory = isinstance(source, (bytes, bytearray))
    with LOCK, (netCDF4.Dataset("en4", memory=source) if in_memory else netCDF4.Dataset(source)) as f:
        lon, lat, index = _accepted_profiles(f, lon_lim, lat_lim)
        if len(index) == 0:
            return None
        juld = np.asarray(_rows_of(f["JULD"], index), dtype=float)
        depth = _filled(f["DEPH_CORRECTED"], index)
        temperature = _filled(f["POTM_CORRECTED"], index)
        salinity = _filled(f["PSAL_CORRECTED"], index)
        good_t = _accepted(_rows_of(f["POTM_CORRECTED_QC"], index)) & (
            np.asarray(_rows_of(f["DEPH_CORRECTED_QC"], index)) != b"4"
        )
        good_s = _accepted(_rows_of(f["PSAL_CORRECTED_QC"], index)) & _accepted(_rows_of(f["PROFILE_PSAL_QC"], index))[:, None]
    good_t &= np.isfinite(depth) & np.isfinite(temperature) & (depth >= 0)
    salinity = np.where(good_s & np.isfinite(salinity), salinity, np.nan)
    return {
        "lon": lon[index], "lat": lat[index], "juld": juld,
        "depth": depth, "temperature": temperature, "salinity": salinity, "good": good_t,
    }


def _month_rows(arrays, thin=None, water=None, surface_only=False):
    """The levels of a month's profiles (from _month_arrays) as a dataframe
    of COLUMNS, and how many profiles they are of. With thin (the options of
    oceanval.thinning.check), only those of the profiles chosen, of which
    WITH_SALINITY says whether the salinity covers the water column too:
    water is the model's water depth at each profile (NaN where it has no
    sea; None if it is not known) and surface_only is for a surface matchup,
    which only the top thinning.SURFACE_DEPTH is given of."""
    empty = pd.DataFrame(columns=COLUMNS + ([WITH_SALINITY] if thin is not None else []))
    if arrays is None:
        return empty, 0
    lon, lat, juld = arrays["lon"], arrays["lat"], arrays["juld"]
    depth, temperature, salinity, good = (arrays[x] for x in ("depth", "temperature", "salinity", "good"))
    when = np.datetime64("1950-01-01T00:00") + np.round(juld * 1440).astype("timedelta64[m]")
    with_salinity = None
    if thin is not None:
        salty = good & np.isfinite(salinity)
        dates = pd.DatetimeIndex(when)
        keep, with_salinity = thinning_mod.choose(
            thin, lon, lat, dates.year * 12 + dates.month, when.astype("datetime64[D]").astype(np.int64),
            when.astype(np.int64), thinning_mod.spans(depth, good), thinning_mod.spans(depth, salty),
            water_depth=water, surface_only=surface_only,
        )
        chosen = np.flatnonzero(keep)
        if len(chosen) == 0:
            return empty, 0
        lon, lat, when, with_salinity = lon[chosen], lat[chosen], when[chosen], with_salinity[chosen]
        depth, temperature, salinity, good, salty = (x[chosen] for x in (depth, temperature, salinity, good, salty))
        if surface_only:
            good = good & (depth <= thinning_mod.SURFACE_DEPTH)
            salty = salty & good
        if thin["levels"]:
            good = thinning_mod.standard_levels(depth, good, salty)
    rows, levels = np.nonzero(good)
    if len(rows) == 0:
        return empty, 0
    dates = pd.DatetimeIndex(when[rows])
    frame = pd.DataFrame(
        {
            "lon": lon[rows],
            "lat": lat[rows],
            "year": dates.year.astype(int),
            "month": dates.month.astype(int),
            "day": dates.day.astype(int),
            "depth": depth[rows, levels],
            "observation": temperature[rows, levels],
            "salinity": salinity[rows, levels],
        }
    )
    if with_salinity is not None:
        frame[WITH_SALINITY] = with_salinity[rows]
    return frame, len(np.unique(rows))


def read_month(source, lon_lim=None, lat_lim=None, thin=None, water_depth=None, surface_only=False):
    """The levels of one monthly profile file that pass quality control, in
    the box lon_lim, lat_lim (None for all), as a dataframe of COLUMNS. source
    is the file's path or its bytes. With thin (the options of
    oceanval.thinning.check) the profiles and their levels are thinned (see
    _month_rows): water_depth(lon, lat) gives the model's water depth at
    each profile."""
    arrays = _month_arrays(source, lon_lim, lat_lim)
    water = None
    if arrays is not None and thin is not None and water_depth is not None and not surface_only:
        water = water_depth(arrays["lon"], arrays["lat"])
    return _month_rows(arrays, thin, water, surface_only)[0].loc[:, COLUMNS]


def _use(thin, surface_only):
    """What is asked of a year: the thinning (None for none) and whether it is
    for a surface matchup, which only matters to a thinned one."""
    return thin, bool(surface_only) and thin is not None


def _use_key(use):
    return thinning_mod.key(use[0]), use[1]


def _needs_water(use):
    """Whether a use asks a share of the water column, which needs the model's water depth."""
    return use[0] is not None and not use[1]


def read_zip(path, lon_lim=None, lat_lim=None, on_month=None, uses=None, water_depth=None):
    """The levels of a year's zip that pass quality control in the box, as
    one dataframe of COLUMNS. on_month(done, total) is told after each month.
    With uses, a list of (thin, surface_only) as read_month takes them, a
    list of (dataframe, the profiles it is of, the profiles read) instead,
    one for each use, the dataframes with WITH_SALINITY where thinned: the
    zip is read once for them all. water_depth(lon, lat), the model's water
    depth, is asked once, for the places of the whole year: each time it is
    asked the model's grid is searched, which takes far longer than the
    places do."""
    several = uses is not None
    uses = [_use(None, False)] if uses is None else list(uses)
    frames = [[] for _ in uses]
    counts = [0 for _ in uses]
    total = 0
    with zipfile.ZipFile(path) as archive:
        names = sorted(x for x in archive.namelist() if x.endswith(".nc"))
        places = None
        if water_depth is not None and any(_needs_water(x) for x in uses):
            places = [_month_places(archive.read(name), lon_lim, lat_lim) for name in names]
            places = pd.concat(places, ignore_index=True).drop_duplicates(ignore_index=True)
            depths = water_depth(places.lon.to_numpy(), places.lat.to_numpy()) if len(places) > 0 else None
            # None if the model's water depth cannot be worked out: no share is then asked
            places = None if depths is None else places.assign(water_depth=np.asarray(depths, dtype=float))
        for i, name in enumerate(names):
            arrays = _month_arrays(archive.read(name), lon_lim, lat_lim)
            if arrays is not None:
                total += len(arrays["lon"])
                water = None
                if places is not None:
                    water = _water_at(places, arrays["lon"], arrays["lat"])
                for j, (thin, surface_only) in enumerate(uses):
                    frame, count = _month_rows(arrays, thin, water, surface_only)
                    counts[j] += count
                    if len(frame) > 0:
                        frames[j].append(frame)
            del arrays
            if on_month is not None:
                on_month(i + 1, len(names))
    found = []
    for (thin, _), parts, count in zip(uses, frames, counts):
        columns = COLUMNS + ([WITH_SALINITY] if thin is not None else [])
        frame = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=columns)
        found.append((frame, count, total))
    return found if several else found[0][0]


def months_in(path):
    """How many monthly files a year's zip has."""
    with zipfile.ZipFile(path) as archive:
        return sum(name.endswith(".nc") for name in archive.namelist())


def map_rows(path):
    """The levels of a year's zip that the window's maps show, as a dataframe
    of COLUMNS: those of the whole ocean's profiles, thinned by the defaults
    (oceanval.thinning) with no model to give the water depth, as a year can
    have 30 million levels. A matchup reads the zip itself."""
    ((rows, _, _),) = read_zip(path, uses=[(thinning_mod.check(None), False)])
    return rows.loc[:, COLUMNS]


def fetch(year, path):
    """Download a year's zip to path, showing the MB downloaded."""
    import requests
    from tqdm import tqdm

    with requests.get(url(year), stream=True, timeout=TIMEOUT, headers={"User-Agent": "oceanval"}) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0)) or None
        with open(path, "wb") as out, tqdm(
            total=total, unit="B", unit_scale=True, desc=f"EN4 {int(year)}", leave=False
        ) as bar:
            for chunk in response.iter_content(chunk_size=1 << 20):
                out.write(chunk)
                bar.update(len(chunk))


# what was kept of the years read in this run, as {(year, box, use key): the file of its rows}, in a
# temporary folder; the zips of the years not yet read for every use the run expects; and those uses
_kept = {}
_zips = {}
_expected = []
_lock = threading.Lock()
_folder = []


def clear_kept():
    """Forget the years read (a new run, or a test)."""
    _kept.clear()
    _zips.clear()
    del _expected[:]
    for folder in _folder:
        shutil.rmtree(folder, ignore_errors=True)
    del _folder[:]


atexit.register(clear_kept)


def expect(uses):
    """Tell what a run will ask of EN4: uses is a list of (thinning,
    surface_only), the thinning as oceanval.thinning.check gives it (None for
    none) and surface_only whether it is for a surface matchup. A year's zip
    is then read once for all of them, whichever is asked for first. What an
    earlier run kept of the profiles that cover the water column is
    forgotten, as that was by another model's water depth."""
    with _lock:
        found = []
        for thin, surface_only in uses:
            use = _use(thin, surface_only)
            if _use_key(use) not in [_use_key(x) for x in found]:
                found.append(use)
        _expected[:] = found
        for kept in [x for x in _kept if x[2][0] != thinning_mod.key(None) and not x[2][1]]:
            with contextlib.suppress(OSError):
                os.remove(_kept.pop(kept))


def _drop_zip(year):
    """Remove the zip downloaded for a year, if there is one."""
    path = _zips.pop(year, None)
    if path is not None:
        with contextlib.suppress(OSError):
            os.remove(path)


def _stored(year):
    """The path of a year's zip in the data store, if the run is to use it
    before downloading, else None."""
    from oceanval import data_store

    store, found = data_store.active(), data_store.en4_zip(year)
    return found[0] if found is not None and store["use"] != "fallback" else None


def _download(year):
    """(the path of a year's zip, whether it is the data store's): downloaded to
    this run's folder, or if that fails, the one the store has."""
    from oceanval import data_store

    path = os.path.join(_folder[0], f"en4_{year}.zip")
    print(f"Downloading EN4 profiles for {year} (about {year_mb(year)} MB, the whole ocean)")
    try:
        fetch(year, path)
    except BaseException as error:
        with contextlib.suppress(OSError):
            os.remove(path)
        found = data_store.en4_zip(year) if isinstance(error, Exception) else None
        if found is None:
            raise
        data_store._fallen_back(f"EN4 profiles for {year}", error, [found[1]])
        return found[0], True
    return path, False


def _year_rows(year, lon_lim, lat_lim, thin=None, surface_only=False, water_depth=None):
    """A year's levels in the box, downloaded once per process for each box,
    thinned as read_month does it."""
    box = tuple(float(x) for x in (*lon_lim, *lat_lim))
    asked = _use(thin, surface_only)
    with _lock:
        if (year, box, _use_key(asked)) in _kept:
            return pd.read_pickle(_kept[(year, box, _use_key(asked))])
        if not _folder:
            _folder.append(tempfile.mkdtemp(prefix="oceanval_en4_"))
        # (_zips has only what was downloaded here, as those files are removed: never the data store's)
        path = _zips.get(year)
        if path is None:
            path = _stored(year)
            if path is not None:
                print(f"EN4 profiles for {year}: taken from your data store")
            else:
                path, stores = _download(year)
                if not stores:
                    _zips[year] = path
        # with what else the run expects of this year, where it can be made now
        uses = [asked] + [
            x for x in _expected
            if _use_key(x) != _use_key(asked)
            and (year, box, _use_key(x)) not in _kept
            and (water_depth is not None or not _needs_water(x))
        ]
        try:
            found = read_zip(
                path, lon_lim, lat_lim, uses=uses, water_depth=water_depth,
                on_month=lambda done, total: print(f"EN4 {year}: {done}/{total} months read"),
            )
        except BaseException:
            _drop_zip(year)
            raise
        for use, (rows, count, total) in zip(uses, found):
            kept = os.path.join(_folder[0], f"en4_{year}_{len(_kept)}.pkl")
            rows.to_pickle(kept)
            _kept[(year, box, _use_key(use))] = kept
            if use[0] is not None:
                print(
                    f"EN4 {year}: {count} of {total} profiles kept{' for the surface' if use[1] else ''}: "
                    f"{thinning_mod.describe(use[0], surface=use[1])}"
                )
        # the zip is kept only while something expected of the year is still to be read from it
        if all((year, box, _use_key(x)) in _kept for x in _expected):
            _drop_zip(year)
        return found[0][0]


def download_point_data(
    recipe, start_year, end_year, lon_lim, lat_lim, thinning=None, water_depth=None, layer=None, salinity_needed=False
):
    """The EN4 levels in the years and box, as ices.download_point_data gives
    ICES's. For stratification (recipe["variable"]), the temperature as the
    observation with the salinity beside it (COLUMNS); for temperature or
    salinity, that alone as the observation (POINT_COLUMNS).

    thinning is how the profiles are thinned (the options of
    oceanval.thinning.check; None for every profile and level), by the
    model's water depth water_depth(lon, lat) at each (NaN where it has no
    sea), for the matchup of layer ("surface" or "all"). salinity_needed, for
    stratification, leaves out the thinned profiles whose salinity does not
    cover the water column: those that what is measured cannot use."""
    variable = recipe.get("variable", "stratification")
    df = _levels(start_year, end_year, lon_lim, lat_lim, thinning, layer == "surface", water_depth)
    if WITH_SALINITY in df.columns:
        if variable == "stratification" and salinity_needed:
            df = df.loc[df[WITH_SALINITY].astype(bool)].reset_index(drop=True)
        df = df.drop(columns=WITH_SALINITY)
    if variable == "temperature":
        df = df.loc[:, POINT_COLUMNS]
    elif variable == "salinity":
        df = (
            df.drop(columns="observation")
            .rename(columns={"salinity": "observation"})
            .dropna(subset=["observation"])
            .loc[:, POINT_COLUMNS]
            .reset_index(drop=True)
        )
    print(f"{len(df)} EN4 {variable} observations passed quality control")
    return df


def _levels(start_year, end_year, lon_lim, lat_lim, thin=None, surface_only=False, water_depth=None):
    """The EN4 levels in the years and box, with the temperature and the salinity (COLUMNS)."""
    if start_year > end_year:
        return pd.DataFrame(columns=COLUMNS)
    start_year = max(int(start_year), FIRST_YEAR)
    years = range(start_year, int(end_year) + 1)
    held = {year for year in years if _stored(year) is not None}
    if len(held) < len(years):
        print(
            f"EN4 is downloaded a year at a time, for the whole ocean: about {total_gb(start_year, end_year, held):.1f} GB "
            f"for {start_year}-{int(end_year)}" + (f" ({len(held)} of the years are in your data store)" if held else "")
        )
    frames = [_year_rows(year, lon_lim, lat_lim, thin, surface_only, water_depth) for year in years]
    frames = [x for x in frames if len(x) > 0]
    if len(frames) == 0:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat(frames, ignore_index=True)
