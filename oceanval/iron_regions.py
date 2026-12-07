"""The ocean regions and the shelf that the dissolved iron report's figures split
samples by (see oceanval.iron and plotnine_figures.iron_profiles).

Each sample takes the basin of the nearest sea cell of the World Ocean Atlas 2023
1-degree basin mask (oceanval/data/woa23_basins.nc, made by scripts/make_woa_basins.py).
The Atlantic and the Pacific are split at the equator; the Indian Ocean, the Southern
Ocean (which WOA starts at 50S), the Arctic and the Mediterranean are kept whole, and
the other seas (the Baltic, the Black Sea, the Red Sea and so on) are "Marginal seas".
A sample is on the shelf where that cell's bottom is 200 m deep or less.
"""

import os

import numpy as np
import pandas as pd

from oceanval.netcdf_lock import LOCK

MASK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "woa23_basins.nc")
# WOA's basin codes
ATLANTIC, PACIFIC, INDIAN, MEDITERRANEAN, SOUTHERN, ARCTIC = 1, 2, 3, 4, 10, 11
# the regions the figures show, in order
REGIONS = (
    "North Atlantic", "South Atlantic", "North Pacific", "South Pacific",
    "Indian", "Southern Ocean", "Arctic", "Mediterranean",
)
MARGINAL = "Marginal seas"
# a bottom this deep or shallower is the shelf (m)
SHELF_DEPTH = 200.0

_cells = None


def _sea_cells():
    """The mask's sea cells: (their positions on the sphere, basin codes, bottom depths)."""
    global _cells
    if _cells is None:
        import xarray as xr

        with LOCK:
            with xr.open_dataset(MASK) as ds:
                basin = ds["basin"].values
                bottom = ds["bottom"].values
                lat = ds["lat"].values
                lon = ds["lon"].values
        lat2, lon2 = np.meshgrid(lat, lon, indexing="ij")
        sea = basin > 0
        _cells = (_xyz(lat2[sea], lon2[sea]), basin[sea].astype(int), bottom[sea].astype(float))
    return _cells


def _xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]


def label(df):
    """df (with lon and lat) with "region" (one of REGIONS, or MARGINAL) and "shelf" added."""
    from scipy.spatial import cKDTree

    df = df.copy()
    if len(df) == 0:
        df["region"] = pd.Series(dtype=str)
        df["shelf"] = pd.Series(dtype=bool)
        return df
    points, basin, bottom = _sea_cells()
    _, nearest = cKDTree(points).query(_xyz(df["lat"].to_numpy(float), df["lon"].to_numpy(float)))
    code = basin[nearest]
    north = df["lat"].to_numpy(float) >= 0
    region = np.full(len(df), MARGINAL, dtype=object)
    region[(code == ATLANTIC) & north] = "North Atlantic"
    region[(code == ATLANTIC) & ~north] = "South Atlantic"
    region[(code == PACIFIC) & north] = "North Pacific"
    region[(code == PACIFIC) & ~north] = "South Pacific"
    region[code == INDIAN] = "Indian"
    region[code == SOUTHERN] = "Southern Ocean"
    region[code == ARCTIC] = "Arctic"
    region[code == MEDITERRANEAN] = "Mediterranean"
    df["region"] = region
    df["shelf"] = bottom[nearest] <= SHELF_DEPTH
    return df
