"""Maps of a variable that is only in the polar regions, sea ice, drawn as an
Arctic and an Antarctic map side by side instead of one map of the globe, on
which the two would be thin strips along its top and bottom edges.

panels() cuts a DataSet to each polar region and gives nctoolkit's panel_plot
its panels: cut to one pole, a panel is drawn on that pole's polar
stereographic projection, which panel_plot picks itself. A region the
matchup has no data in (e.g. the Antarctic for a regional Arctic model) gets
no panel.
"""

import math

import numpy as np
import xarray as xr

# the variables whose maps are of the polar regions
POLAR_VARIABLES = frozenset({"siconc"})
# each region's latitudes: sea ice never reaches further from the poles than
# these (the Bohai Sea's, at 38-40N, is the furthest in the north). 55S, not
# 50S: NSIDC's Antarctic grid, a square on its projection, reaches only 55S at
# the middle of its sides, and a circle cut at 50S made its maps octagons
POLES = (("Arctic", [40.0, 90.0]), ("Antarctic", [-90.0, -55.0]))


def is_polar(variable):
    """Whether variable's maps are drawn of the polar regions."""
    return variable in POLAR_VARIABLES


def note(variable):
    """The sentence a figure caption ends with when its maps are of the polar
    regions, or "" for any other variable."""
    if not is_polar(variable):
        return ""
    (north, north_lat), (south, south_lat) = POLES
    return (
        f" The {north} (north of {north_lat[0]:g}°N) and the {south} (south of "
        f"{abs(south_lat[1]):g}°S) are drawn on maps of their own."
    )


def _has_data(ds, names):
    """Whether any of the variables names in the DataSet ds (one file) has a value."""
    with xr.open_dataset(ds[0]) as found:
        return any(bool(np.isfinite(found[name].values).any()) for name in names if name in found)


def panels(ds, names):
    """panel_plot's panels and var of ds cut to each polar region it has data
    in: names is {title: variable} of the maps of each region, e.g.
    {"Model": "model", "Observation": "observation"}, or {"": "bias"} for one
    map of each. Returns (panels, var), or None if ds has data in neither."""
    found, variables = {}, []
    for pole, lat in POLES:
        part = ds.copy()
        part.crop(lat=lat)
        part.run()
        try:
            if not _has_data(part, names.values()):
                continue
        except Exception:
            continue
        for title, name in names.items():
            found[f"{title}, {pole}" if title else pole] = part
            variables.append(name)
    return (found, variables) if found else None


def layout(found):
    """panel_plot's ncol and size for the panels panels() gave: two columns, each
    map about 4.5 by 4.6 inches. Left to itself, panel_plot makes polar maps
    side by side a wide, short figure of small maps far apart."""
    ncol = min(2, len(found))
    nrow = math.ceil(len(found) / ncol)
    return {"ncol": ncol, "size": [4.5 * ncol, 4.6 * nrow]}
