"""A data store made up for the tests of View the observational datastore (oceanval.store_viewer): files as OceanVal keeps
them, of values worked out from their place and time, so that what is shown of them can be checked. Nothing is
downloaded."""

import numpy as np
import pandas as pd
import xarray as xr

from oceanval import data_store, store_view

# COBE2's years, whose areas (west, east, south, north) are not the same: 2000's and 2001's overlap from 0 to 5 E and 50 to
# 60 N, and 2002's is the globe, whose file has its longitudes from 0 to 360
AREAS = {2000: (-10, 5, 45, 60), 2001: (0, 20, 50, 65), 2002: (-180, 180, -90, 90)}
DEPTHS = np.array([0.0, 5.0, 10.0, 50.0, 100.0])
# WOA23 nitrate: the months held of the whole water column, and those of the surface alone
DEEP, SHALLOW = (1, 2, 3), (4, 5)
WOA_AREA = (-10, 5, 45, 60)
DECADES = ((1995, 2004), (2005, 2014))


def value_at(lon, lat, month, depth=0.0, year=2000):
    """What every made-up field and observation is there: a gradient, a seasonal cycle, a trend and a change with depth."""
    return 12 + lon / 30 + lat / 30 + 2 * np.cos(2 * np.pi * (month - 1) / 12) + 0.5 * (year - 2000) + depth / 20


def centres(area):
    """The longitudes and latitudes of the 1 degree cells of an area."""
    west, east, south, north = area
    return np.arange(west + 0.5, east), np.arange(south + 0.5, north)


def field(area, when, variable, depths=None, turned=False, value=value_at, missing=None):
    """The dataset of an area at some times; turned: its longitudes from 0 to 360. missing(lon, lat): the cells with none."""
    lon, lat = centres(area)
    lons, lats = np.meshgrid(lon, lat)
    table = np.stack([np.stack([value(lons, lats, t.month, d, t.year) for d in (depths if depths is not None else [0.0])]) for t in when])
    if missing is not None:
        table = np.where(missing(lons, lats), np.nan, table)
    order = np.argsort(lon % 360) if turned else slice(None)
    coords = {"time": when, "lat": ("lat", lat, {"units": "degrees_north"}),
              "lon": ("lon", (lon % 360 if turned else lon)[order], {"units": "degrees_east"})}
    dims = ("time", "lat", "lon")
    if depths is not None:
        dims = ("time", "depth", "lat", "lon")
        coords["depth"] = ("depth", depths, {"units": "meters", "positive": "down", "axis": "Z"})
    else:
        table = table[:, 0]
    return xr.Dataset({variable: (dims, table[..., order].astype("float32"))}, coords=coords)


def keep(root, entry, write, extension):
    assert data_store._save(root, entry, write, extension, lambda old: False)


def gridded(root, name, recipe, unit, ds, area, levels="all"):
    """Keep ds as the piece of a gridded dataset's unit (see store_view.periods)."""
    url, year = unit
    entry = dict(kind="gridded", dataset=recipe, url=url, variable=store_view._recipe(name, recipe)[0], year=year,
                 levels=levels, box=list(area))
    keep(root, entry, ds.to_netcdf, ".nc")


def cobe2(root, years=tuple(AREAS)):
    for year in years:
        when = pd.DatetimeIndex([f"{year}-{month:02d}-01" for month in range(1, 13)])
        gridded(root, "temperature", "cobe2", (None, year), field(AREAS[year], when, "sst", turned=year == 2002), AREAS[year])


def woa23(root, deep=DEEP, shallow=SHALLOW):
    """WOA23 nitrate: the later months first, as they need not have been downloaded in order."""
    units = dict(store_view.periods("nitrate", "woa23")[1])
    for month in sorted([*deep, *shallow], reverse=True):
        depths = DEPTHS if month in deep else DEPTHS[:1]
        when = pd.DatetimeIndex([f"1965-{month:02d}-16"])
        gridded(root, "nitrate", "woa23", units[month][0],
                field(WOA_AREA, when, store_view._recipe("nitrate", "woa23")[0], depths, value=lambda lon, lat, month, depth, year: value_at(lon, lat, month, depth)),
                WOA_AREA, "all" if month in deep else "top")


def woa23_temperature(root, decades=DECADES):
    """WOA23 temperature, of the surface, in two of its decades."""
    units = dict(store_view.periods("temperature", "woa23")[1])
    for decade in decades:
        for month, unit in enumerate(units[decade], 1):
            when = pd.DatetimeIndex([f"{decade[0]}-{month:02d}-16"])
            gridded(root, "temperature", "woa23", unit, field(WOA_AREA, when, store_view._recipe("temperature", "woa23")[0], DEPTHS[:1]),
                    WOA_AREA, "top")


def nsbc(root):
    """All of NSBC nitrate: one file, of all its area and twelve months."""
    area = tuple(data_store.DOMAINS["nsbc"])
    when = pd.DatetimeIndex([f"2000-{month:02d}-16" for month in range(1, 13)])
    unit = store_view.periods("nitrate", "nsbc")[1][0][1][0]
    gridded(root, "nitrate", "nsbc", unit, field(area, when, store_view._recipe("nitrate", "nsbc")[0]), area)


def casts(places, years, months, depths):
    """Observations at places ([(lon, lat)]) and times, as a point dataset's file has them."""
    rows = [(lon, lat, year, month, 10, depth) for lon, lat in places for year in years for month in months for depth in depths]
    df = pd.DataFrame(rows, columns=["lon", "lat", "year", "month", "day", "depth"])
    return df.assign(observation=value_at(df.lon, df.lat, df.month, df.depth, df.year))


def whole_file(root, kind, name, df):
    keep(root, dict(kind=kind, dataset=kind, url="u", variable=name, year=None, box=list(data_store.GLOBAL), rows=len(df)),
         lambda path: df.to_csv(path, index=False, compression="gzip"), ".csv.gz")


def glodapv3_rows():
    """Nitrate of three kinds of place: casts in two months, one of a single time, and one with nothing in the top 5 m."""
    return pd.concat([
        casts([(-20.0, 40.0), (-20.0, 42.0)], [2001, 2003], [2, 8], [2.0, 4.0, 50.0, 400.0]),
        casts([(-30.0, 45.0)], [2002], [2], [3.0]),
        casts([(-40.0, 50.0)], [2002], [2], [100.0, 200.0]),
    ], ignore_index=True)


def nsbs_rows():
    return casts([(1.0, 54.0), (2.0, 55.0), (3.0, 56.0)], [1986], [4], [30.0]).drop(columns="depth")


def ices(root, years=(1999, 2001)):
    """ICES's CTD exports, a year each: temperature and salinity, with one value in each that failed its check."""
    for year in years:
        df = casts([(-4.0, 50.0), (2.0, 56.0)], [year], [3, 9], [1.0, 30.0])
        good = np.where(np.arange(len(df)) == 0, 1, 0)
        raw = pd.DataFrame({
            "Longitude [degrees_east]": df.lon, "Latitude [degrees_north]": df.lat,
            "yyyy-mm-ddThh:mm:ss.sss": [f"{a}-{b:02d}-{c:02d}T11:00:00" for a, b, c in zip(df.year, df.month, df.day)],
            "Depth (ADEPZZ01_ULAA) [m]": df.depth,
            "QV:ODV:Depth (ADEPZZ01_ULAA) [m]": 0,
            "Temperature (TEMPPR01_UPAA) [degC]": df.observation,
            "QV:ODV:Temperature (TEMPPR01_UPAA) [degC]": good,
            "Practical salinity (PSALPR01_UUUU) [1]": df.observation + 20,
            "QV:ODV:Practical salinity (PSALPR01_UUUU) [1]": good,
        })
        keep(root, dict(kind="ices", dataset="CTD", year=year, box=[-4, 2, 50, 56], rows=len(raw)),
             lambda path, raw=raw: raw.to_csv(path, index=False), ".csv.gz")


def fill(folder):
    """All of the above in a store in folder: its root."""
    root = data_store.prepare(str(folder))
    cobe2(root)
    woa23(root)
    woa23_temperature(root)
    nsbc(root)
    ices(root)
    whole_file(root, "glodapv3", "nitrate", glodapv3_rows())
    whole_file(root, "nsbs", "macrobenthos", nsbs_rows())
    return root
