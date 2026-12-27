"""A validation's folder of matchups made up for the tests of View simulation output's existing validation
(oceanval.matchup_viewer): files as matchup() writes them, of values worked out from their place and time, so that what is
shown of them can be checked."""

import os
import pickle

import dill
import numpy as np
import pandas as pd
import xarray as xr

# the grid of the surface's files: 10 degrees, whole globe, with land where longitude and latitude are both under -40
LON, LAT = np.arange(-175.0, 180, 10), np.arange(-75.0, 80, 10)
DEPTHS = np.array([5.0, 50.0, 200.0, 1000.0])


class Definition:
    """What a matchup was made with, as its _definitions.pkl has it."""

    def __init__(self, **values):
        self.__dict__.update(values)


def model_at(lon, lat, month, depth=0.0, year=0):
    """The model's value there: a gradient, a seasonal cycle, a trend and a decrease with depth."""
    return 10 + lon / 60 + lat / 30 + 2 * np.cos(2 * np.pi * (month - 1) / 12) + 0.5 * year - depth / 200


def observed_at(lon, lat, month, depth=0.0, year=0):
    """The observations' value there: 1 less than the model's in the north, 0.5 more in the south, and more so deeper."""
    return model_at(lon, lat, month, depth, year) + np.where(lat > 0, -1.0, 0.5) + depth / 1000


def grid(lon=LON, lat=LAT):
    """The longitude and latitude of every cell."""
    return np.meshgrid(lon, lat) if np.ndim(lon) == 1 else (lon, lat)


def times_of(years, months=range(1, 13)):
    return pd.DatetimeIndex([f"{year}-{month:02d}-16" for year in years for month in months])


def fields(times, first, lon=LON, lat=LAT, depths=None):
    """(model, observations): times (by depths) by the grid. The sea bed is at 200 m in the eastern half."""
    lons, lats = grid(lon, lat)
    land = (lons < -40) & (lats < -40)
    out = []
    for value in (model_at, observed_at):
        table = np.stack([
            np.stack([np.where(land | ((lons > 0) & (depth > 200)), np.nan, value(lons, lats, when.month, depth, when.year - first))
                      for depth in (depths if depths is not None else [0.0])])
            for when in times
        ])
        out.append(table if depths is not None else table[:, 0])
    return out


def write(path, times, model, observed, lon=LON, lat=LAT, depths=None, units=("mmol N/m^3", "micromoles_per_kilogram"), scale=1.0):
    """A matchup's file, its two variables with units of their own though their values are in one, as real ones have. The
    observations have a depth of one level at the surface, as WOA's do."""
    rows = ("lat", "lon") if np.ndim(lon) == 1 else ("y", "x")
    coords = {"time": ("time", np.asarray((times - pd.Timestamp("1900-01-01")).days, dtype="float64"),
                       {"units": "days since 1900-01-01", "calendar": "standard", "axis": "T"})}
    coords["lon"] = (rows[-1:] if np.ndim(lon) == 1 else rows, lon, {"units": "degrees_east", "standard_name": "longitude"})
    coords["lat"] = (rows[:1] if np.ndim(lat) == 1 else rows, lat, {"units": "degrees_north", "standard_name": "latitude"})
    dims = ("time", *rows)
    level = {"units": "m", "positive": "down", "axis": "Z"}
    if depths is None:
        coords["depth"] = ("depth", [0.0], level)
        data = {"model": (dims, model), "observation": (("time", "depth", *rows), observed[:, None])}
    else:
        coords["depth"] = ("depth", depths, level)
        dims = ("time", "depth", *rows)
        data = {"model": (dims, model), "observation": (dims, observed)}
    ds = xr.Dataset({name: (over, (values * scale).astype("float32")) for name, (over, values) in data.items()}, coords=coords)
    for name, unit in zip(("model", "observation"), units):
        ds[name].attrs.update(units=unit, long_name=f"the {name} of the file")
        if np.ndim(lon) == 2:
            ds[name].encoding["coordinates"] = "lon lat"
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # put in the place of any there, as a window can have that open
    ds.to_netcdf(path + ".part", encoding={name: {"_FillValue": np.float32(1e20)} for name in data})
    os.replace(path + ".part", path)


def gridded(folder, variable="nitrate", source="WOA23", years=(1993,), months=range(1, 13), climatology=True, depths=None,
            unit="mmol/m^3", depth_mean=None, lon=LON, lat=LAT, scale=1.0, model_years=(2000, 2004), title=None, **kwargs):
    """A gridded matchup, and with depths, one through the water column too, whose file is cut to where all of its columns
    are: here, without the southernmost row and the westernmost column."""
    stem = os.path.join(folder, "oceanval_matchups", "gridded", variable, f"{source}_{variable}")
    times = times_of(years, months)
    write(f"{stem}_surface.nc", times, *fields(times, years[0], lon, lat), lon, lat, scale=scale, **kwargs)
    if depths is not None:
        inner = {"lon": lon[1:], "lat": lat[1:]}
        write(f"{stem}_vertical.nc", times, *fields(times, years[0], depths=depths, **inner), depths=depths, scale=scale, **inner, **kwargs)
    made = Definition(
        gridded_comparisons={source: {
            "climatology": climatology, "depth_mean": depth_mean, "start": model_years[0], "end": model_years[1],
        }},
        model_unit=unit, long_name=f"{variable} concentration", short_title=title or variable.title(),
    )
    for end in ("surface", "vertical") if depths is not None else ("surface",):
        with open(f"{stem}_{end}_definitions.pkl", "wb") as file:
            dill.dump({variable: made}, file)
    finish(folder, {variable: made.short_title})
    return f"{stem}_surface.nc"


def point(folder, df, variable="temperature", source="ICES", layer="all", unit="degC"):
    """A point matchup of the rows of df."""
    path = os.path.join(folder, "oceanval_matchups", "point", layer, variable, source, f"{source}_{layer}_{variable}.csv")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.to_csv(path, index=False)
    made = Definition(model_unit=unit, short_title=variable.title(), long_name=variable)
    with open(path.replace(".csv", "_definitions.pkl"), "wb") as file:
        dill.dump({variable: made}, file)
    finish(folder, {variable: made.short_title})
    return path


def finish(folder, titles):
    """What a matchup() that has finished leaves beside the matchups."""
    there = os.path.join(folder, "oceanval_matchups")
    path = os.path.join(there, "short_titles.pkl")
    known = {}
    if os.path.exists(path):
        with open(path, "rb") as file:
            known = pickle.load(file)
    for name, what in (("short_titles.pkl", {**known, **titles}), ("variables_matched.pkl", sorted({**known, **titles}))):
        with open(os.path.join(there, name), "wb") as file:
            pickle.dump(what, file)
