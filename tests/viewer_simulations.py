"""Small simulations written for the viewer's tests (oceanval.viewer_*,
from ncviewer's): NEMO-like output, a file per stream per month, on a
curvilinear grid whose land cells have 0 longitude and latitude, a regular
lon-lat one, and FVCOM output on a small mesh."""

import os
import re

import netCDF4
import numpy as np
import xarray as xr


def _times(year, month, per_month, calendar):
    days = 30 if calendar == "360_day" else [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1]
    start = (year - 2000) * (360 if calendar == "360_day" else 365) + (
        (month - 1) * 30 if calendar == "360_day"
        else sum([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][: month - 1])
    )
    if per_month == 1:
        return np.array([start + days / 2])
    return start + np.arange(per_month) + 0.5


def nemo_month(path_t, path_p, year, month, per_month=1, calendar="noleap", ny=12, nx=10, nz=4):
    time = _times(year, month, per_month, calendar)
    y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
    lon = -10 + x * 0.5 + y * 0.05
    lat = 48 + y * 0.4 + x * 0.02
    land = (x < 2) & (y < 3)
    lon = np.where(land, 0.0, lon).astype("float32")
    lat = np.where(land, 0.0, lat).astype("float32")
    depth = np.array([1.0, 5.0, 20.0, 50.0][:nz])
    base = 10 + month + (year - 2000) * 0.1
    temp = base + 0.1 * y[None, None] - 0.05 * depth[None, :, None, None] + time[:, None, None, None] * 0
    temp = np.where(land[None, None], np.nan, temp).astype("float32")
    time_attrs = {"units": "days since 2000-01-01 00:00:00", "calendar": calendar, "standard_name": "time", "axis": "T"}
    coords = {
        "nav_lon": (("y", "x"), lon, {"standard_name": "longitude", "units": "degrees_east"}),
        "nav_lat": (("y", "x"), lat, {"standard_name": "latitude", "units": "degrees_north"}),
        "deptht": ("deptht", depth, {"units": "m", "positive": "down", "long_name": "Vertical T levels"}),
        "time_counter": ("time_counter", time, time_attrs),
    }
    grid_t = xr.Dataset(
        {
            "votemper": (("time_counter", "deptht", "y", "x"), temp,
                         {"long_name": "Temperature", "units": "degC", "coordinates": "nav_lon nav_lat"}),
            "sossheig": (("time_counter", "y", "x"), temp[:, 0] * 0.01,
                         {"long_name": "sea surface height", "units": "m"}),
            "time_counter_bnds": (("time_counter", "nb"), np.stack([time - 0.5, time + 0.5], axis=1)),
        },
        coords=coords,
    )
    grid_t["time_counter"].attrs["bounds"] = "time_counter_bnds"
    ptrc = xr.Dataset(
        {
            "chl": (("time_counter", "deptht", "y", "x"), temp / 10,
                    {"long_name": "Chlorophyll", "units": "mg m-3"}),
            "votemper": (("time_counter", "deptht", "y", "x"), temp,
                         {"long_name": "Temperature", "units": "degC"}),
        },
        coords=coords,
    )
    encoding = {"time_counter": {"dtype": "float64"}}
    grid_t.to_netcdf(path_t, encoding=encoding)
    ptrc.to_netcdf(path_p, encoding=encoding)


def nemo_simulation(root, years=(2000, 2001), layout="YYYY/MM", per_month=1, calendar="noleap"):
    """A NEMO-like simulation under root, its files laid out as layout says:
    "YYYY/MM" (2 down), "MM" (1 down) or "flat" (0 down). Returns root."""
    for year in years:
        for month in range(1, 13):
            if layout == "YYYY/MM":
                folder = os.path.join(root, str(year), f"{month:02d}")
            elif layout == "MM":
                folder = os.path.join(root, f"{month:02d}")
            else:
                folder = root
            os.makedirs(folder, exist_ok=True)
            stamp = f"{year}{month:02d}01_{year}{month:02d}28"
            nemo_month(
                os.path.join(folder, f"amm7_1m_{stamp}_grid_T.nc"),
                os.path.join(folder, f"amm7_1m_{stamp}_ptrc_T.nc"),
                year, month, per_month=per_month, calendar=calendar,
            )
    return root


def regular_file(path, nt=3):
    lon = np.linspace(-20, 10, 31)
    lat = np.linspace(40, 65, 26)
    time = np.arange(nt) * 30.0 + 15
    values = np.sin(lon[None, None] / 10) + np.cos(lat[None, :, None] / 10) + time[:, None, None] / 100
    ds = xr.Dataset(
        {"sst": (("time", "lat", "lon"), values.astype("float32"), {"long_name": "Sea surface temperature", "units": "K"}),
         "station_temp": (("time",), values[:, 5, 5], {"units": "K"})},
        coords={
            "lon": ("lon", lon, {"units": "degrees_east"}),
            "lat": ("lat", lat, {"units": "degrees_north"}),
            "time": ("time", time, {"units": "days since 1990-01-01", "calendar": "standard"}),
        },
    )
    ds.to_netcdf(path)
    return path


def levels_file(path, nz=5, nt=2, height=None, stacking="even", land=-1e20, depth_name="depth"):
    """Output whose levels have no depths of their own (a dimension z with no
    variable), as GETM writes: temp(time, z, y, x). With height "up", temp's
    coordinates name zc(time, z, y, x), a height positive up rising from the
    bottom (GETM's, level 0 the bottom), with land as GETM's land value; with
    "down", a depth positive down rising from the surface, with the
    standard_name depth_name; None, no vertical coordinate. stacking says
    where the sea is: "even" every level of every sea cell, "surface_first"
    fewer cells at each later level (a z-level model), "surface_last" the
    reverse."""
    ny, nx = 12, 10
    lon, lat = np.meshgrid(np.linspace(-4, 8, nx), np.linspace(50, 58, ny))
    sea = np.ones((ny, nx), bool)
    sea[:2, :3] = False
    temp = np.empty((nt, nz, ny, nx))
    for level in range(nz):
        wet = sea.copy()
        cut = level if stacking == "surface_first" else nz - 1 - level if stacking == "surface_last" else 0
        wet[:, nx - cut:] = False
        temp[:, level] = np.where(wet, 10.0 + level, np.nan)
    variables = {
        "temp": (("time", "z", "y", "x"), temp, {"units": "degC", "long_name": "temperature", "coordinates": "lon lat"}),
        "lon": (("y", "x"), lon, {"units": "degrees_east", "standard_name": "longitude"}),
        "lat": (("y", "x"), lat, {"units": "degrees_north", "standard_name": "latitude"}),
    }
    if height is not None:
        bottom = -30.0
        steps = (np.arange(nz) + 0.5) / nz
        column = bottom * (1 - steps) if height == "up" else -bottom * steps
        zc = np.broadcast_to(column[None, :, None, None], (nt, nz, ny, nx)).copy()
        zc[:, :, ~sea] = land
        attrs = {"units": "m", "positive": height, "axis": "Z",
                 "standard_name": "height_above_mean_sea_level" if height == "up" else depth_name}
        variables["zc"] = (("time", "z", "y", "x"), zc, attrs)
        variables["temp"][2]["coordinates"] = "lon lat zc"
    ds = xr.Dataset(
        {name: (dims, values, attrs) for name, (dims, values, attrs) in variables.items()},
        coords={"time": ("time", np.arange(nt) * 30.0 + 15, {"units": "days since 1990-01-01", "calendar": "standard"})},
    )
    ds.to_netcdf(path)
    return path


def many_variables_file(path, count=300, placed=False):
    """A file with count variables on (time_counter, z, y, x) and, unless
    placed, nothing that says where its cells are: no "coordinates" attribute
    and no nav_lon/nav_lat, as NEMO restart files and post-processed
    timeseries files are written. That is the shape that made
    viewer_catalogue.describe_variables quadratic: every variable sent it
    looking through every other for a longitude and a latitude.

    With placed, nav_lon and nav_lat are there but nothing points at them, so
    each variable can only be placed by that same search through the file.
    """
    nt, nz, ny, nx = 2, 3, 6, 5
    values = np.arange(nt * nz * ny * nx, dtype="float32").reshape(nt, nz, ny, nx)
    variables = {
        f"var{number:03d}": (
            ("time_counter", "z", "y", "x"), values + number,
            {"units": "mmol/m3", "long_name": f"Variable {number}"},
        )
        for number in range(count)
    }
    if placed:
        lon, lat = np.meshgrid(np.linspace(-4, 8, nx), np.linspace(50, 58, ny))
        variables["nav_lon"] = (("y", "x"), lon, {"standard_name": "longitude", "units": "degrees_east"})
        variables["nav_lat"] = (("y", "x"), lat, {"standard_name": "latitude", "units": "degrees_north"})
    ds = xr.Dataset(
        {name: (dims, data, attrs) for name, (dims, data, attrs) in variables.items()},
        coords={
            "time_counter": ("time_counter", np.arange(nt) * 30.0 + 15,
                             {"units": "days since 1990-01-01", "calendar": "standard"}),
            "z": ("z", np.arange(nz, dtype="float32"), {"axis": "Z", "positive": "down", "units": "m"}),
        },
    )
    ds.to_netcdf(path)
    return str(path)


# 2012-01-01 in FVCOM's modified julian days
MJD_2012 = 55927


def fvcom_mesh(cartesian=False):
    """The mesh of tests/test_fvcom.py: 0.1 degree squares over
    5-4W, 50-51N, each two triangles, with the north-east corner cut out.
    Returns the nodes' lon, lat and nv (three, nele), 1-based."""
    lons = np.round(np.arange(-5.0, -3.95, 0.1), 6)
    lats = np.round(np.arange(50.0, 51.05, 0.1), 6)
    glon, glat = np.meshgrid(lons, lats)
    keep = ~((glon > -4.45) & (glat > 50.55))
    index = np.full(glon.shape, -1)
    index[keep] = np.arange(keep.sum())
    triangles = []
    for j in range(len(lats) - 1):
        for i in range(len(lons) - 1):
            a, b = index[j, i], index[j, i + 1]
            c, d = index[j + 1, i], index[j + 1, i + 1]
            if min(a, b, c, d) >= 0:
                triangles += [[a, b, d], [a, d, c]]
    return glon[keep], glat[keep], np.array(triangles).T + 1


def fvcom_file(path, first_day=0, n_times=3, cartesian=False, offset=0.0, trend=0.0):
    """An FVCOM file of the mesh above, written as FVCOM writes them (with
    netCDF4, as xarray will not write a 2-D variable named after one of its
    dimensions): temp on the nodes (5 sigma layers) equal to 10 + lon + the
    layer + the day, zeta on the nodes, u on the elements equal to the
    element's number and v to minus it, h, and FVCOM's times, with FVCOM's
    standard_names (v's with its capital N). cartesian: lon and lat are 0,
    and the positions are x and y in metres. offset is added to temp, and
    trend for each year after 2012."""
    lon, lat, nv = fvcom_mesh()
    n_node, n_nele = len(lon), nv.shape[1]
    days = first_day + np.arange(n_times)
    siglay = np.repeat((-(np.arange(5) + 0.5) / 5)[:, None], n_node, axis=1)
    siglev = np.repeat((-np.arange(6) / 5)[:, None], n_node, axis=1)
    import datetime

    years_on = np.array([(datetime.date(2012, 1, 1) + datetime.timedelta(days=int(day))).year - 2012 for day in days])
    temp = 10 + lon[None, None, :] + np.arange(5)[None, :, None] + days[:, None, None] + offset + trend * years_on[:, None, None]
    lonc, latc = lon[nv - 1].mean(axis=0), lat[nv - 1].mean(axis=0)
    with netCDF4.Dataset(path, "w") as ds:
        for name, size in (("node", n_node), ("nele", n_nele), ("three", 3), ("siglay", 5), ("siglev", 6), ("time", None)):
            ds.createDimension(name, size)

        def add(name, dims, values, dtype="f4", **attrs):
            variable = ds.createVariable(name, dtype, dims)
            variable[:] = values
            variable.setncatts(attrs)

        add("x", ("node",), (lon + 5) * 70000, units="meters", long_name="nodal x-coordinate")
        add("y", ("node",), (lat - 50) * 111000, units="meters", long_name="nodal y-coordinate")
        add("lon", ("node",), lon * (0 if cartesian else 1), units="degrees_east", long_name="nodal longitude")
        add("lat", ("node",), lat * (0 if cartesian else 1), units="degrees_north", long_name="nodal latitude")
        add("lonc", ("nele",), lonc * (0 if cartesian else 1), units="degrees_east", long_name="zonal longitude")
        add("latc", ("nele",), latc * (0 if cartesian else 1), units="degrees_north", long_name="zonal latitude")
        add("nv", ("three", "nele"), nv, dtype="i4", long_name="nodes surrounding element")
        add("siglay", ("siglay", "node"), siglay, long_name="Sigma Layers", positive="up")
        add("siglev", ("siglev", "node"), siglev, long_name="Sigma Levels", positive="up")
        add("h", ("node",), 20 + 200 * (lon + 5), units="m", long_name="Bathymetry")
        add("time", ("time",), MJD_2012 + days, units="days since 1858-11-17 00:00:00", format="modified julian day (MJD)")
        add("Itime", ("time",), MJD_2012 + days, dtype="i4", units="days since 1858-11-17 00:00:00")
        # FVCOM's integer time has units xarray cannot decode
        add("Itime2", ("time",), np.zeros(n_times), dtype="i4", units="msec since 00:00:00")
        add("zeta", ("time", "node"), np.zeros((n_times, n_node)) + 0.5, units="meters", long_name="Water Surface Elevation",
            standard_name="sea_surface_height_above_geoid")
        add("temp", ("time", "siglay", "node"), temp, units="degrees_C", long_name="temperature", coordinates="time lat lon",
            standard_name="sea_water_temperature")
        add("u", ("time", "siglay", "nele"), np.broadcast_to(np.arange(n_nele, dtype="f4"), (n_times, 5, n_nele)),
            units="meters s-1", long_name="Eastward Water Velocity", standard_name="eastward_sea_water_velocity")
        add("v", ("time", "siglay", "nele"), np.broadcast_to(-np.arange(n_nele, dtype="f4"), (n_times, 5, n_nele)),
            units="meters s-1", long_name="Northward Water Velocity", standard_name="Northward_sea_water_velocity")
    return path


def fvcom_simulation(root, files=4, cartesian=False):
    """FVCOM output under root: files files of three days each."""
    os.makedirs(root, exist_ok=True)
    for number in range(files):
        fvcom_file(os.path.join(root, f"estuary_{number + 1:04d}.nc"), first_day=3 * number, cartesian=cartesian)
    return root


def fvcom_months(root, months=((2012, 1), (2012, 2), (2012, 3), (2012, 4), (2013, 1), (2013, 2)), offset=0.0, trend=0.0):
    """Daily FVCOM output under root, a file for each of months ((year,
    month)), filed as root/<year>/estuary_<year><month>.nc: the files of
    fvcom_file, whose surface temp is 10 + lon + the days since 2012-01-01
    (+ offset, + trend for each year after 2012). Returns root."""
    import calendar
    import datetime

    for year, month in months:
        folder = os.path.join(root, str(year))
        os.makedirs(folder, exist_ok=True)
        first = (datetime.date(year, month, 1) - datetime.date(2012, 1, 1)).days
        fvcom_file(
            os.path.join(folder, f"estuary_{year}{month:02d}.nc"),
            first_day=first,
            n_times=calendar.monthrange(year, month)[1],
            offset=offset,
            trend=trend,
        )
    return root


def land_simulation(root, land=0.0, files=3, names=("thetao",)):
    """A flat directory of files (a regular lon-lat grid, one time) whose
    variables vary from file to file in the sea and are `land` in the same 30
    cells of every file, as output with no missing value marked in it has them.
    Returns root."""
    os.makedirs(root, exist_ok=True)
    for number in range(files):
        rng = np.random.default_rng(number)
        data = {}
        for name in names:
            values = rng.random((10, 10)) + 5
            values.flat[:30] = land
            data[name] = (("time", "lat", "lon"), values[None].astype("float32"), {"units": "degC"})
        ds = xr.Dataset(
            data,
            coords={
                "lon": ("lon", np.arange(10.0), {"units": "degrees_east"}),
                "lat": ("lat", np.arange(10.0), {"units": "degrees_north"}),
                "time": ("time", [number * 30.0 + 15], {"units": "days since 2000-01-01", "calendar": "standard"}),
            },
        )
        ds.to_netcdf(os.path.join(root, f"land_{number:02d}.nc"), encoding={name: {"_FillValue": None} for name in names})
    return root


def axes_visible(item):
    """The "visible" of each axis of a json_item's figure, as text ("False": an
    axis is there for every map, but none is drawn)."""
    return re.findall(r"'name': '[A-Za-z]*Axis', 'id': '[a-z0-9]+', 'attributes': \{'visible': (\w+)", str(item))


# ---- NEMO output with the thickness of its cells ----

# the grid of nemo_cells: levels, rows, columns
CELLS = (6, 8, 9)
# the thickness of its levels, where they are the same everywhere (nemo_column's steps "z")
FLAT = np.array([5.0, 10.0, 20.0, 50.0, 200.0, 300.0])


def nemo_column(days, steps="sigma", tide=1.5):
    """(the depth of the water at rest (y, x), the thickness of the cells at rest (z, y, x), and at each of some days
    (t, z, y, x)) of a small NEMO grid, whose cells stretch with the sea surface as NEMO's do: e3t = e3t_0 (1 + ssh / H).
    steps "sigma": every place has every level, thinnest at the top; "z": levels of the same thickness everywhere, the
    lowest cut to the sea bed, and none (NaN) below it."""
    nz, ny, nx = CELLS
    y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
    deep = 12.0 + 40.0 * x + 3.0 * y
    if steps == "sigma":
        share = np.arange(1, nz + 1, dtype="float64")
        rest = (share / share.sum())[:, None, None] * deep[None]
    else:
        above = np.concatenate([[0.0], np.cumsum(FLAT)[:-1]])
        rest = np.minimum(FLAT[:, None, None], deep[None] - above[:, None, None])
        rest = np.where(rest > 0, rest, np.nan)
    ssh = tide * np.sin(np.asarray(days, dtype="float64"))[:, None, None] * (1 + x[None] / nx)
    return deep, rest, rest[None] * (1 + ssh / deep[None])[:, None]


def nemo_cells(path, variables, days, thickness=None, name="e3t", described=None, vertical="deptht", place=0.0, time=True, **column):
    """A NEMO file of some days since 2000-01-01 with variables {name: its dimensions, "tzyx" or "tyx"}, whose values are
    100 t + 10 z + the row + the column / 10 (NaN where there is no cell), and, with thickness, that of its cells: "moves"
    (e3t of each time), "rest" (e3t_0, with no time), "steps" (as an old mesh file has it: e3t_1d, e3t_ps and mbathy), or
    an array of its own. place is added to its longitudes. time: whether its variables have a dimension of times."""
    nz, ny, nx = CELLS
    y, x = np.meshgrid(np.arange(ny), np.arange(nx), indexing="ij")
    deep, rest, moving = nemo_column(days, **column)
    values = np.arange(len(days))[:, None, None, None] * 100.0 + np.arange(nz)[None, :, None, None] * 10.0 + y + x / 10
    values = np.where(np.isfinite(rest)[None], values, np.nan)
    if name == "e3u":
        # (another point's: twice as thick, to tell them apart)
        moving = moving * 2
    dims = {"tzyx": ("time_counter", vertical, "y", "x"), "tyx": ("time_counter", "y", "x")}
    made = {
        key: (dims[on], (values if on == "tzyx" else values[:, 0]).astype("float32"),
              {"units": "degC", "long_name": f"The {key}", "coordinates": "nav_lon nav_lat"})
        for key, on in variables.items()
    }
    described = {"units": "m", "long_name": "T-cell thickness", "standard_name": "cell_thickness"} if described is None else described
    if isinstance(thickness, np.ndarray):
        made[name] = (dims["tzyx"], thickness, described)
    elif thickness == "moves":
        made[name] = (dims["tzyx"], moving, described)
    elif thickness == "rest":
        made["e3t_0"] = ((vertical, "y", "x"), rest, {"units": "m"})
    elif thickness == "steps":
        made["e3t_1d"] = (("t", vertical), FLAT[None])
        count = np.isfinite(rest).sum(axis=0)
        made["mbathy"] = (("t", "y", "x"), count[None].astype("int16"))
        made["e3t_ps"] = (("t", "y", "x"), np.take_along_axis(rest, count[None] - 1, axis=0))
    if thickness in ("rest", "steps") if isinstance(thickness, str) else False:
        made["tmask"] = ((vertical, "y", "x"), np.isfinite(rest).astype("int8"))
    ds = xr.Dataset(
        {key: value for key, value in made.items()},
        coords={
            "nav_lon": (("y", "x"), -10 + place + x * 0.5, {"standard_name": "longitude", "units": "degrees_east"}),
            "nav_lat": (("y", "x"), 48 + y * 0.4, {"standard_name": "latitude", "units": "degrees_north"}),
            vertical: (vertical, np.array([2.0, 500.0, 1000.0, 2000.0, 3000.0, 4000.0]),
                       {"units": "m", "positive": "down", "long_name": f"Vertical {vertical[-1].upper()} levels"}),
        },
    )
    if variables:
        ds = ds.assign_coords(time_counter=("time_counter", np.asarray(days, dtype="float64"), {
            "units": "days since 2000-01-01 00:00:00", "calendar": "standard", "standard_name": "time", "axis": "T",
        }))
        if not time:
            ds = ds.isel(time_counter=0)
            for key in variables:
                # (or it would say that the time is not theirs)
                del ds[key].attrs["coordinates"]
    ds.to_netcdf(path)
    return str(path)
