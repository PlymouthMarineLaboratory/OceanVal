"""Make oceanval/data/woa23_basins.nc, the ocean basins and bottom depths that
oceanval.iron_regions labels dissolved iron samples with.

It is the World Ocean Atlas 2023 1-degree basin mask (the basin of each cell at the
surface) and land/sea mask (the standard level of each cell's bottom, given here in
metres), from NCEI (public domain):

    python scripts/make_woa_basins.py

downloads them, or give the folder they are already in:

    python scripts/make_woa_basins.py /path/to/woa23_masks

Basin codes are WOA's: 1 Atlantic, 2 Pacific, 3 Indian, 4 Mediterranean, 5 Baltic,
6 Black Sea, 7 Red Sea, 8 Persian Gulf, 9 Hudson Bay, 10 Southern Ocean, 11 Arctic,
12 Sea of Japan, and others for smaller seas. Land is 0, with a missing bottom depth.
"""

import os
import sys
import tempfile
import urllib.request

import numpy as np
import pandas as pd
import xarray as xr

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "oceanval", "data", "woa23_basins.nc")
MASKS = "https://www.ncei.noaa.gov/data/oceans/woa/WOA23/MASKS"
FILES = ("basinmask_01.msk", "landsea_01.msk")

# WOA's standard depths (m), level 1 the first
STANDARD_DEPTHS = (
    list(range(0, 101, 5)) + list(range(125, 501, 25)) + list(range(550, 2001, 50)) + list(range(2100, 5501, 100))
)


def main(folder=None):
    if folder is None:
        folder = tempfile.mkdtemp(prefix="woa23_masks_")
        for name in FILES:
            urllib.request.urlretrieve(f"{MASKS}/{name}", os.path.join(folder, name))
    basins = pd.read_csv(os.path.join(folder, "basinmask_01.msk"), skiprows=1, usecols=[0, 1, 2])
    basins.columns = ["lat", "lon", "basin"]
    levels = pd.read_csv(os.path.join(folder, "landsea_01.msk"), skiprows=1)
    levels.columns = ["lat", "lon", "level"]
    cells = basins.merge(levels, on=["lat", "lon"], how="outer")
    lat = np.arange(-89.5, 90, 1.0)
    lon = np.arange(-179.5, 180, 1.0)
    i = np.rint(cells["lat"].to_numpy() + 89.5).astype(int)
    j = np.rint(cells["lon"].to_numpy() + 179.5).astype(int)
    basin = np.zeros((lat.size, lon.size), np.int8)
    bottom = np.full((lat.size, lon.size), np.nan, np.float32)
    code = cells["basin"].to_numpy()
    wet = np.isfinite(code)
    basin[i[wet], j[wet]] = code[wet].astype(np.int8)
    level = cells["level"].to_numpy()
    # level 1 is the surface: a cell whose bottom is at level 1 is land
    sea = np.isfinite(level) & (level > 1) & (level <= len(STANDARD_DEPTHS))
    bottom[i[sea], j[sea]] = np.array(STANDARD_DEPTHS, np.float32)[level[sea].astype(int) - 1]
    ds = xr.Dataset(
        {
            "basin": (("lat", "lon"), basin, {"long_name": "WOA23 basin at the surface (0 for land)"}),
            "bottom": (("lat", "lon"), bottom, {"long_name": "WOA23 bottom depth", "units": "m"}),
        },
        coords={"lat": ("lat", lat, {"units": "degrees_north"}), "lon": ("lon", lon, {"units": "degrees_east"})},
        attrs={"source": "World Ocean Atlas 2023 basinmask_01.msk and landsea_01.msk, NOAA NCEI", "url": MASKS},
    )
    encoding = {name: {"zlib": True, "complevel": 9} for name in ("basin", "bottom")}
    ds.to_netcdf(OUT, encoding=encoding)
    print(f"Written {os.path.abspath(OUT)}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
