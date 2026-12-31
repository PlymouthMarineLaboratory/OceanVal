"""Where a model's cells are, and the extent of its field: the longitudes and
latitudes of the cells that have values, never those of the whole grid.

A model's grid can have cells far from its domain. NEMO puts the cells of the
land processors it leaves out at lon -1, lat -1 (36 thousand of AMM7's 111
thousand), so the minimum and maximum of a whole grid of the north-west
European shelf run from latitude -1 to 65. The cells of those processors have
no values, so the extent of the cells with values is the model's domain.

find is the one place the longitudes and latitudes of a variable's cells are
looked for (CF chapters 4, 5 and 8). They are, in this order:

- what the variable's coordinates attribute names, or its mesh's (UGRID);
- the axes it is on, if those are longitudes and latitudes, by their
  standard_name, units, or failing those their names. The axes of a rotated pole
  (rlon, rlat) or of a map projection are not, whatever they are called;
- variables of the file on the same dimensions that nothing points at (MET
  Norway's rotated grids have their true ones so). They come before axes that
  say they are nominal (see below);
- worked out, from a rotated or projected grid's axes and its grid mapping, or
  from the list of the cells kept of a grid compressed by gathering.

If a file says none of these, there is no extent: rotated coordinates and
metres are never taken for longitudes and latitudes. Nor are nominal axes, which
only call a curvilinear grid's rows and columns by a longitude and latitude (MOM6's
xh and yh, up to 700 km from the cells of its regional grids, whose true places are
in a file of their own): find gives them only if asked to (nominal), for what needs
no more than to tell one grid from another or to draw a map at all.

CDO, which does the processing, only knows the first two, and what it writes has
lost the rest: a rotated grid can come out as a longitude-latitude one with the
rotated coordinates. So place, which surface.choose and first_slice call as a
model file is first cut down, gives CDO the cells' positions whenever it would
not find them itself, and everything after works on the true ones.
"""

import contextlib
import os
import re
import warnings
from collections import namedtuple

from oceanval.quiet_nc import nc
import numpy as np
import xarray as xr

from oceanval import grid_beside, netcdf_lock, viewer_places

# the units CF allows for longitudes and latitudes (udunits' spellings), in lower case
_UNITS = {
    "lon": ("degrees_east", "degree_east", "degree_e", "degrees_e", "degreee", "degreese"),
    "lat": ("degrees_north", "degree_north", "degree_n", "degrees_n", "degreen", "degreesn"),
}
_STANDARD = {"lon": "longitude", "lat": "latitude"}
_RADIANS = ("radian", "radians", "rad")
_DEGREES = ("", "deg", "degs", "degree", "degrees")
# longitudes and latitudes that have neither word in their names (NEMO's, MITgcm's)
_NAMES = {"lon": ("glamt", "xc"), "lat": ("gphit", "yc")}
_METRES = {"m": 1.0, "meter": 1.0, "meters": 1.0, "metre": 1.0, "metres": 1.0,
           "km": 1000.0, "kilometer": 1000.0, "kilometers": 1000.0, "kilometre": 1000.0, "kilometres": 1000.0}

# where a variable's cells are: lon and lat are DataArrays in degrees, how is how they were found
# (NAMED, AXES, BESIDE, WORKED_OUT), sure whether their units or standard_names say what they are, and
# corners those of the cells, if they were worked out with them, as (dimensions, longitudes, latitudes), else None
Places = namedtuple("Places", "lon lat how sure corners")
NAMED, AXES, BESIDE, WORKED_OUT = "named", "axes", "beside", "worked out"


class NoPlaces(ValueError):
    """The file does not say where the cells are, in words for the user."""


def _attribute(variable, name):
    """An attribute of a variable, wherever xarray keeps it (coordinates is
    moved to its encoding), as text."""
    return str(variable.attrs.get(name, variable.encoding.get(name, "")) or "")


def _says(name, variable):
    """("lon" or "lat", whether its attributes say so) of a variable, or None if
    it is neither a longitude nor a latitude."""
    if viewer_places.on_a_projection(variable) or variable.dtype.kind not in "fiu":
        return None
    low, standard, units = name.lower(), _attribute(variable, "standard_name").lower(), _attribute(variable, "units").lower()
    for axis in ("lon", "lat"):
        if standard == _STANDARD[axis] or units in _UNITS[axis]:
            return axis, True
    if standard or any(word in low for word in ("bnds", "bounds", "vertices")) or units not in (*_DEGREES, *_RADIANS):
        return None
    words = _attribute(variable, "long_name").lower()
    for axis in ("lon", "lat"):
        named = (axis in low and "along" not in low and low not in ("rlon", "rlat")) or low in _NAMES[axis]
        if named or (units and words.startswith(_STANDARD[axis])):
            return axis, False
    return None


def _in_degrees(variable):
    """A longitude or latitude in degrees: MPAS's and ICON's are in radians,
    which MPAS's say only in words."""
    units = _attribute(variable, "units").lower()
    if units in _RADIANS or (not units and "radian" in _attribute(variable, "long_name").lower()):
        axis = "lon" if (_says(variable.name, variable) or ("lon",))[0] == "lon" else "lat"
        attrs = {**variable.attrs, "units": _UNITS[axis][0]}
        variable = variable.copy(data=np.degrees(np.asarray(variable.values, dtype="float64")))
        variable.attrs = attrs
    return variable


def _is_time(data, dim):
    if dim.lower() in ("time", "time_counter", "ocean_time", "t"):
        return True
    return dim in data.variables and (
        " since " in str(data.variables[dim].attrs.get("units", "")) or data.variables[dim].dtype.kind in "mM"
        or str(data.variables[dim].attrs.get("standard_name", "")) == "time"
    )


def _leading(data, variable, field):
    """The dimensions of a longitude or latitude of field before its last two,
    without a time. One that is one cell long is before them wherever it is
    unless it is one of field's last two: a NEMO mesh_mask can have its level last (y, x, z)."""
    dims = [dim for dim in variable.dims if not _is_time(data, dim)]
    short = [dim for dim in dims if variable.sizes[dim] == 1 and dim not in field.dims[-2:]][: max(len(dims) - 2, 0)]
    dims = [dim for dim in dims if dim not in short]
    return short + dims[:-2]


def _at_one_time(data, variable, field):
    """A longitude or latitude of field without a time, or any other dimension but its last two: the first of each."""
    drop = {dim: 0 for dim in variable.dims if _is_time(data, dim)}
    drop.update({dim: 0 for dim in _leading(data, variable, field)})
    return variable.isel(drop, drop=True) if drop else variable


def _tiles(data, variable, field):
    """The dimension of the tiles (or faces) of a grid that is cut up into
    several (a cubed sphere's, MITgcm's LLC), from the longitude or latitude
    variable of field, or None: each tile has places of its own, so the first one's are not where the model is."""
    for dim in _leading(data, variable, field):
        if variable.sizes[dim] > 1:
            first = variable.isel({dim: 0})
            if not all(np.array_equal(first, variable.isel({dim: k}), equal_nan=True) for k in (1, -1)):
                return dim
    return None


def _pair(data, variable, names):
    """The first longitude and latitude of names that are on variable's
    dimensions and on the same ones (or each on its own), as (lon, lat,
    whether their attributes say so), or None. Those that say so come first."""
    found = {"lon": [], "lat": []}
    for name in dict.fromkeys(names):
        if name not in data.variables or name == variable.name or not set(data.variables[name].dims) <= set(variable.dims):
            continue
        said = _says(name, data.variables[name])
        if said is not None:
            found[said[0]].append((name, said[1]))
    for sure in (True, False):
        for lon, lon_sure in found["lon"]:
            for lat, lat_sure in found["lat"]:
                one, other = data.variables[lon].dims, data.variables[lat].dims
                if (lon_sure and lat_sure) >= sure and (set(one) == set(other) or len(one) == len(other) == 1):
                    return lon, lat, lon_sure and lat_sure
    return None


def _middles_first(names):
    """names with those of the middles of cells first: a grid's file can have
    its edges' and corners' on the same dimensions (NEMO's glamu, glamf)."""
    order = [name for pair in viewer_places._GRID_NAMES for name in pair]
    return sorted(names, key=lambda name: order.index(name.lower()) if name.lower() in order else len(order))


def _of_its_mesh(data, variable):
    """The longitudes and latitudes a variable's UGRID mesh names for where it is."""
    mesh, location = _attribute(variable, "mesh"), _attribute(variable, "location")
    if mesh not in data.variables or not location:
        return []
    return _attribute(data.variables[mesh], f"{location}_coordinates").split()


def _mapping(data, variable):
    """The attributes of a variable's grid mapping, or None: the one it names
    (of several, the first that is not of longitudes and latitudes), or the
    file's only one, if it names none."""
    words = [word.rstrip(":") for word in _attribute(variable, "grid_mapping").split()]
    names = [word for word in words if word in data.variables and _attribute(data.variables[word], "grid_mapping_name")]
    if not words:
        names = [name for name, other in data.variables.items() if _attribute(other, "grid_mapping_name")]
        names = names if len(names) == 1 else []
    names = [name for name in names if _attribute(data.variables[name], "grid_mapping_name") != "latitude_longitude"]
    return dict(data.variables[names[0]].attrs) if names else None


def _projected_axes(data, variable, mapping):
    """The names of a rotated or projected grid's two axes, across and up, or
    None if variable is not on such a grid. Their standard_names say, or, on a
    grid with a mapping, their axis attributes or being told apart by name."""
    names = [name for name in _attribute(variable, "coordinates").split() if name in data.variables]
    names += [dim for dim in variable.dims if dim in data.variables]
    names = [name for name in names if data.variables[name].ndim and set(data.variables[name].dims) <= set(variable.dims)]
    across, up = (
        [name for name in names if _attribute(data.variables[name], "standard_name") in standard]
        for standard in (viewer_places._ACROSS, viewer_places._UP)
    )
    if across and up:
        return across[0], up[0]
    axes = [dim for dim in variable.dims if dim in data.variables and data.variables[dim].dims == (dim,)]
    rotated = [dim for dim in axes if viewer_places.on_a_projection(data.variables[dim]) or dim.lower() in ("rlon", "rlat")]
    if mapping is None and len(rotated) != 2:
        return None
    for ends in (("x", "y"), ("rlon", "rlat")):
        found = [
            [dim for dim in axes if _attribute(data.variables[dim], "axis").lower() == end or dim.lower() == end]
            for end in ends
        ]
        if len(found[0]) == len(found[1]) == 1:
            return found[0][0], found[1][0]
    return None


def _on_the_globe(mapping, x, y, rotated):
    """The longitudes and latitudes of places on a map projection, or a globe
    with its pole moved, by its CF grid mapping (Appendix F), with pyproj: on the
    mapping's own globe, as the convention has it. None if it does not say enough."""
    import pyproj

    code = re.fullmatch(r"(?:EPSG:)?(\d{4,6})", str(mapping.get("epsg", mapping.get("EPSG_code", ""))).strip())
    try:
        try:
            crs = pyproj.CRS.from_cf(mapping)
            globe = crs.source_crs
        except Exception:  # noqa: BLE001 - Delft3D FM's names no mapping of CF's, but gives its EPSG code
            if code is None:
                return None
            crs, globe = pyproj.CRS.from_epsg(int(code.group(1))), "EPSG:4326"
        if globe is None or crs.is_projected == rotated:
            return None
        lon, lat = pyproj.Transformer.from_crs(crs, globe, always_xy=True).transform(x, y)
    except Exception:  # noqa: BLE001 - a mapping pyproj does not know, or with a parameter missing
        return None
    # what is off the globe is infinite
    lon, lat = (np.where(np.isfinite(values), values, np.nan) for values in (lon, lat))
    return (lon, lat) if np.isfinite(lon).any() else None


def _edges(values):
    """The edges of the cells whose middles are values: halfway between them."""
    if values.size < 2:
        return None
    middles = (values[1:] + values[:-1]) / 2
    return np.concatenate([[2 * values[0] - middles[0]], middles, [2 * values[-1] - middles[-1]]])


def _off_the_mapping(data, variable, corners=True):
    """The longitudes and latitudes, and corners, of the cells of a rotated or
    projected grid, from its axes and grid mapping, as (dimensions, lon, lat,
    corners or None), or None."""
    mapping = _mapping(data, variable)
    axes = _projected_axes(data, variable, mapping)
    if axes is None or mapping is None:
        return None
    rotated = str(mapping.get("grid_mapping_name", "")) == "rotated_latitude_longitude"
    across, up = (data.variables[name] for name in axes)
    scales = [1.0, 1.0] if rotated else [_METRES.get(_attribute(axis, "units").lower()) for axis in (across, up)]
    if None in scales:
        return None
    x, y = (np.asarray(axis.values, dtype="float64") * scale for axis, scale in zip((across, up), scales))
    if across.dims == up.dims:
        # the cells of a mesh, or places given one by one
        found = _on_the_globe(mapping, x, y, rotated)
        return None if found is None else (across.dims, *found, None)
    if x.ndim != 1 or y.ndim != 1:
        return None
    found = _on_the_globe(mapping, *np.meshgrid(x, y), rotated)
    if found is None:
        return None
    around = None
    edges = (_edges(x), _edges(y)) if corners else (None, None)
    if edges[0] is not None and edges[1] is not None:
        ends = _on_the_globe(mapping, *np.meshgrid(*edges), rotated)
        if ends is not None:
            around = ((up.dims[0], across.dims[0]), *(
                np.stack([v[:-1, :-1], v[:-1, 1:], v[1:, 1:], v[1:, :-1]], axis=-1).astype("float32") for v in ends
            ))
    return (up.dims[0], across.dims[0]), *found, around


def _gathered(data, variable):
    """The longitudes and latitudes of the cells of a grid compressed by
    gathering (CF 8.2): variable is on a list of the cells kept, which gives
    each one's number in the whole grid. As (dimensions, lon, lat), or None."""
    for dim in variable.dims:
        whole = _attribute(data.variables[dim], "compress").split() if dim in data.variables else []
        if len(whole) < 2:
            continue
        # each may be along one of the dimensions left out, or both
        pair = _pair(data, xr.DataArray(np.empty([1] * len(whole)), dims=whole, name=""), [*whole, *data.variables])
        if pair is None:
            continue
        cells = np.unravel_index(np.asarray(data.variables[dim].values, dtype="int64"), [data.sizes[d] for d in whole])
        where = dict(zip(whole, cells))
        lon, lat = (_in_degrees(data[name]) for name in pair[:2])
        return (dim,), *(np.asarray(one.values, dtype="float64")[tuple(where[d] for d in one.dims)] for one in (lon, lat))
    return None


def _made(data, dims, lon, lat):
    """DataArrays of longitudes and latitudes worked out here."""
    made = []
    for axis, values in (("lon", lon), ("lat", lat)):
        name = axis if axis not in data.variables else f"true_{axis}"
        attrs = {"standard_name": _STANDARD[axis], "units": _UNITS[axis][0]}
        made.append(xr.DataArray(values, dims=dims, name=name, attrs=attrs))
    return made


def _nominal(data, pair):
    return any(viewer_places.nominal(data.variables[key]) for key in pair[:2])


# the share of a grid's cells that has to be at one position for it to be no place but a placeholder
_PLACEHOLDER = 0.01


def _without_placeholders(lon, lat):
    """A pair of longitudes and latitudes on the same dimensions, with those of
    the cells at a placeholder missing: a position a file gives to cells that it
    has no place for (-1, -1 or 0, 0 in NEMO's for the land its processors leave
    out, 0, 0 for Delft3D 4's inactive cells). It is one that at least 1% of the
    cells, and ten, are at exactly: a grid's halo and folded rows repeat a cell a
    few times at most. At 0, 0 three are enough. A row of cells at a pole is
    left, and so are cells that are all in one place (a single column's).

    This is for the model's extent, and finding a cell. CDO is given the places
    as the file has them: such cells mostly have no values, and those of Delft3D
    4 and of a NEMO restart that do would be put among the real ones."""
    if lon.dims != lat.dims or lon.ndim == 0 or lon.size < 4:
        return lon, lat
    x, y = (np.asarray(one.values, dtype="float64") for one in (lon, lat))
    # the positions held by many cells are found among some of them, and then counted
    step = max(x.size // 50000, 1)
    some, times = np.unique(np.stack([x.ravel()[::step], y.ravel()[::step]]), axis=1, return_counts=True)
    placeholder = np.zeros(x.shape, dtype=bool)
    for x0, y0 in [(0.0, 0.0), *some[:, times >= max(0.002 * times.sum(), 3)].T]:
        if not np.isfinite(x0 + y0) or abs(y0) > 89:
            continue
        # (one file has 5e-324 for 0)
        here = (np.abs(x - x0) < 1e-6) & (np.abs(y - y0) < 1e-6)
        if np.count_nonzero(here) >= (3 if x0 == y0 == 0 else max(_PLACEHOLDER * x.size, 10)):
            placeholder |= here
    if not placeholder.any() or (placeholder | ~np.isfinite(x) | ~np.isfinite(y)).all():
        return lon, lat
    return tuple(one.copy(data=np.where(placeholder, np.nan, values)) for one, values in ((lon, x), (lat, y)))


def _beyond_the_poles(lat):
    """Whether the values of a latitude are not latitudes: a file can have its
    longitudes and latitudes the wrong way round. A few odd ones, or one that
    stands for a missing value, are not that."""
    values = np.asarray(lat.values, dtype="float64")
    with np.errstate(invalid="ignore"):
        beyond = values[(np.abs(values) > _FURTHEST["lat"]) & (np.abs(values) <= 360)]
    return np.unique(beyond).size > 10


def find(data, name=None, corners=False, nominal=False):
    """Where the cells of the variable name of an xarray dataset (its field, see
    field_of, if None) are, as Places, or None if the file does not say. See the
    module for where they are looked for. With corners, those of cells worked
    out are too. With nominal, axes that say they are only nominal are taken
    if there is nothing better."""
    variable = data[name] if name is not None and name in data.variables else field_of(data, name)
    if variable is None:
        return None

    def places(pair, how):
        lon, lat = (
            _in_degrees(_at_one_time(data, data[key].reset_coords(drop=True), variable)) for key in pair[:2]
        )
        if _beyond_the_poles(lat) or _tiles(data, data[pair[1]], variable) is not None:
            return None
        return Places(lon, lat, how, pair[2], None)

    named = _attribute(variable, "coordinates").split()
    pair = _pair(data, variable, named)
    if pair is not None:
        return places(pair, NAMED)
    pair = _pair(data, variable, _of_its_mesh(data, variable))
    if pair is not None:
        return places(pair, BESIDE)
    axes = [dim for dim in variable.dims if dim in data.variables]
    # the axes of a rotated or projected grid are not longitudes and latitudes
    # if only their names say that they are
    projected = _projected_axes(data, variable, _mapping(data, variable)) or ()
    own = _pair(data, variable, axes)
    if own is not None and not own[2] and set(own[:2]) & set(projected):
        own = None
    others = [str(key) for key in data.variables if key not in axes]
    beside = _pair(data, variable, _middles_first(others))
    if own is not None and not _nominal(data, own):
        return places(own, AXES)
    if beside is not None and (beside[2] or not projected):
        return places(beside, BESIDE)
    worked_out = _off_the_mapping(data, variable, corners)
    if worked_out is None:
        gathered = _gathered(data, variable)
        worked_out = None if gathered is None else (*gathered, None)
    if worked_out is not None:
        dims, lon, lat, around = worked_out
        return Places(*_made(data, dims, lon, lat), WORKED_OUT, True, around)
    if beside is not None:
        return places(beside, BESIDE)
    return places(own, AXES) if own is not None and nominal else None


def _pieces(data, variable, pair, file):
    """What is said of a variable whose grid is cut up into tiles (see _tiles), else None."""
    tiles = None if pair is None else _tiles(data, data[pair[1]], variable)
    if tiles is None:
        return None
    return (
        f"The grid of {variable.name} in {file} is in {data.sizes[tiles]} pieces (its dimension {tiles}), which OceanVal "
        "cannot read. Use the model's output on a longitude-latitude grid, or put the pieces together first."
    )


def pieces_reason(path, name):
    """_pieces of the variable name of the file path, or None."""
    try:
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
            variable = data[name]
            others = _attribute(variable, "coordinates").split() + [str(key) for key in data.variables]
            return _pieces(data, variable, _pair(data, variable, others), os.path.basename(path))
    except (OSError, ValueError, KeyError):
        return None


def why_not(data, name=None, path=None):
    """What is said to the user of a variable whose file does not say where its
    cells are (find gives None)."""
    variable = data[name] if name is not None and name in data.variables else field_of(data, name)
    where = f" in {path}" if path else ""
    if variable is None:
        return f"There is no variable on a grid{where}, so there is no telling where the model is."
    axes = _projected_axes(data, variable, _mapping(data, variable))
    # a temporary file of nctoolkit's is the model output, to the user
    file = os.path.basename(path) if path and "nctoolkit" not in os.path.basename(path) else "the model output"
    start = f"OceanVal cannot tell where the cells of {variable.name} are: "
    others = _attribute(variable, "coordinates").split() + [str(key) for key in data.variables]
    pair = _pair(data, variable, others)
    if pair is not None and _beyond_the_poles(_in_degrees(data[pair[1]])):
        return (
            f"The latitudes of {variable.name} in {file}, {pair[1]}, go beyond the poles, so there is no telling where its cells "
            f"are. Are {pair[0]} and {pair[1]} the wrong way round?"
        )
    pieces = _pieces(data, variable, pair, file)
    if pieces is not None:
        return pieces
    own = _pair(data, variable, [dim for dim in variable.dims if dim in data.variables])
    if own is not None and _nominal(data, own):
        return (
            f"{start}{own[0]} and {own[1]} in {file} are only nominal longitudes and latitudes, which can be hundreds of km "
            "from the true ones. Put the model's grid file (MOM6's ocean_static.nc, which has them as geolon and geolat) in "
            "the same folder."
        )
    if axes is not None:
        rotated = any(_attribute(data.variables[key], "standard_name").startswith("grid_") or key.lower() in ("rlon", "rlat")
                      for key in axes)
        what, need = (
            ("coordinates of a rotated pole", "grid_north_pole_latitude and grid_north_pole_longitude") if rotated
            else ("on a map projection", "the projection's parameters")
        )
        return (
            f"{start}{axes[0]} and {axes[1]} in {file} are {what}, not longitudes and latitudes. Put the model's grid file, "
            "with the longitude and latitude of each cell, in the same folder, or add them to the output, or a CF grid "
            f"mapping OceanVal can use ({need})."
        )
    return (
        f"{start}{file} has no longitudes and latitudes for them. If they are in another file (such as a mesh_mask, "
        "ocean_static or bathymetry file), put it in the same folder."
    )


def coordinates(data, name=None, path=None, nominal=False):
    """The longitude and latitude DataArrays of variable name's cells (see
    find), without placeholders. Raises NoPlaces, in words for
    the user, if the file does not say."""
    found = find(data, name, nominal=nominal)
    if found is None:
        raise NoPlaces(why_not(data, name, path))
    return _without_placeholders(found.lon, found.lat)


def _lonlat_variables(data):
    """The longitude and latitude DataArrays of an xarray dataset's field, or
    None if they can not be told."""
    found = find(data)
    return None if found is None else (found.lon, found.lat)


def lonlat(data):
    """The longitudes and latitudes of an xarray dataset's grid, as arrays, or
    None if they can not be told. They are what tells it from another grid, so
    nominal ones do."""
    found = find(data, nominal=True)
    if found is None:
        return None
    return tuple(np.asarray(variable.values, dtype="float64") for variable in (found.lon, found.lat))


# CDO reads no more names than this of a variable's coordinates attribute, and says nothing of the rest
_CDO_NAMES = 5


def _known_to_cdo(data, variable, found):
    """Whether CDO finds the places itself: they are what the variable's
    coordinates attribute names, or its axes, and their attributes say so.
    Those named after its first five names CDO does not see: xarray writes
    ROMS output with "Cs_r lon_rho hc h Vtransform lat_rho"."""
    if found.how not in (NAMED, AXES) or not found.sure:
        return False
    if found.how == NAMED:
        read = _attribute(variable, "coordinates").split()[:_CDO_NAMES]
        if not {found.lon.name, found.lat.name} <= set(read):
            return False
    return not (found.how == AXES and any(one.name not in data.dims for one in (found.lon, found.lat)))


def _has_nan(one):
    """Whether a longitude or latitude is NaN somewhere in its file: not where
    it is another missing value that the file declares, which CDO knows."""
    declared = one.encoding.get("_FillValue", one.encoding.get("missing_value"))
    if declared is not None and not np.any(np.isnan(np.asarray(declared, dtype="float64"))):
        return False
    return one.ndim == 2 and bool(np.isnan(np.asarray(one.values, dtype="float64")).any())


def _filled(found):
    """found with the cells that have no place given that of the nearest cell,
    by row and column, that has one. CDO needs a place for every cell of a
    curvilinear grid: with some NaN its bilinear interpolation loses much of the
    sea, or all of it (eReefs, whose cells outside the model have none). Such
    cells have no values, so no value is put anywhere by it."""
    from scipy import ndimage

    lon, lat = (np.asarray(one.values, dtype="float64") for one in (found.lon, found.lat))
    missing = np.isnan(lon) | np.isnan(lat)
    if missing.all():
        return found
    nearest = tuple(ndimage.distance_transform_edt(missing, return_distances=False, return_indices=True))
    # a hair apart, for each to be a position of its own (see _without_placeholders)
    down, across = ((own - other) * 1e-5 for own, other in zip(np.indices(lon.shape), nearest))
    return found._replace(
        lon=found.lon.copy(data=lon[nearest] + across), lat=found.lat.copy(data=np.clip(lat[nearest] + down, -90, 90))
    )


# (path, its modification time, variable) -> the grid file of place, or None if CDO needs none
_grids = {}
# the grids whose places CDO knows and are not NaN: (folder, variable, coordinates, sizes), so that they are read of
# the first file of a simulation alone
_whole = set()
# the file beside the output it is read from (oceanval.grid_beside), and the variable's sizes -> the grid file of place
_beside = {}
# the grid files of place with corners worked out from the grid's projection
_projected = set()


def grid_file(path, name=None):
    """A file of the grid of variable name (the field, if None) in the
    model file path, for CDO's setgrid, or None if CDO finds the cells'
    longitudes and latitudes itself (every one of them: see _filled), or there are none to find. Only the header
    is read, and the coordinates if they are needed. If it has none, or only
    nominal ones, they are read from a grid file beside it, if there is one (see
    oceanval.grid_beside), which is said. Raises NoPlaces if the
    axes are a rotated pole's or a projection's, or only nominal, which CDO
    could take for longitudes and latitudes, and no file says where the cells
    are, or if several files beside it could and differ."""
    try:
        key = (os.path.abspath(path), os.stat(path).st_mtime_ns, name)
    except OSError:
        return None
    if key in _grids and (_grids[key] is None or os.path.exists(_grids[key])):
        return _grids[key]
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        variable = data[name] if name is not None and name in data.variables else field_of(data)
        _grids[key] = None
        if variable is None:
            return None
        found = find(data, variable.name, corners=True)
        nothing = found is not None and _places_nothing(found)
        if found is None or nothing:
            # not kept: a grid file can be put beside it
            del _grids[key]
            nominal = not nothing and find(data, variable.name, nominal=True) is not None
            beside, why = _from_beside(path, data, variable, nominal)
            if beside is not None:
                grid_beside.tell(beside, variable.name, nominal)
                return _beside_file(variable, beside)
            pair = _pair(data, variable, [str(key) for key in data.variables])
            tiled = pair is not None and _tiles(data, data[pair[1]], variable) is not None
            if nothing or nominal or why or tiled or _projected_axes(data, variable, _mapping(data, variable)) is not None:
                raise NoPlaces(_no_places(data, variable, path, nothing, nominal, why))
            return None
        gaps = False
        if found.lon.dims == found.lat.dims:
            grid = (os.path.dirname(key[0]), variable.name, found.lon.name, found.lat.name, found.lon.shape)
            gaps = grid not in _whole and _has_nan(found.lat)
            if not gaps:
                _whole.add(grid)
        if _known_to_cdo(data, variable, found) and not gaps:
            return None
        if gaps:
            found = _filled(found)
        # the cells' corners, which their areas are worked out from: the mapping's, if it puts the cells where they are
        corners = found.corners
        if found.how == BESIDE:
            mapped = _off_the_mapping(data, variable)
            corners = mapped[3] if mapped is not None and _close(found, mapped) else None
        _grids[key] = _write_words(variable, found) if gaps else _write_grid(variable, found, corners)
        if corners is not None and not gaps:
            _projected.add(_grids[key])
    return _grids[key]


def corners_made(path, name=None):
    """Whether place gives the cells of variable name in the model file path corners that are not in it, but worked out
    from the grid's projection."""
    try:
        return grid_file(path, name) in _projected
    except NoPlaces:
        return False


def _places_nothing(found):
    """Whether longitudes and latitudes in a file are the same in every cell (a
    NEMO restart's can be all 0): the middle row's are looked at first, as those of a big grid take long to read."""
    lon, lat = found.lon, found.lat
    if lon.ndim != 2 or lon.dims != lat.dims or min(lon.shape) < 2:
        return False

    def same(one):
        values = np.asarray(one.values, dtype="float64")
        values = values[np.isfinite(values)]
        return not values.size or values.min() == values.max()

    middle = {lon.dims[0]: lon.shape[0] // 2}
    return same(lon.isel(middle)) and same(lat.isel(middle)) and same(lon) and same(lat)


def _from_beside(path, data, variable, nominal):
    """grid_beside.find, as NoPlaces if it cannot choose. The caller holds the lock."""
    try:
        return grid_beside.find(path, data, variable, nominal)
    except grid_beside.Ambiguous as why:
        raise NoPlaces(str(why)) from None


def _beside_file(variable, beside):
    """The grid file of place for a grid read from another file (grid_beside.Beside)."""
    key = (beside.signature, beside.dims, tuple(variable.dims), variable.shape)
    if key not in _beside or not os.path.exists(_beside[key]):
        lon, lat = (
            xr.DataArray(values, dims=beside.dims, attrs={"standard_name": _STANDARD[axis], "units": _UNITS[axis][0]})
            for axis, values in zip(("lon", "lat"), beside.places)
        )
        _beside[key] = _write_grid(variable, Places(lon, lat, BESIDE, True, None), None)
    return _beside[key]


def _no_places(data, variable, path, nothing, nominal, why):
    """What is said if no file says where the cells are: nothing, the file's
    longitudes and latitudes are all the same; nominal, they are only nominal;
    why, what is wrong with the grid file there is."""
    if why.startswith("OceanVal cannot tell"):
        return why
    file = os.path.basename(path)
    if nothing:
        text = (
            f"OceanVal cannot tell where the cells of {variable.name} are: the longitudes and latitudes in {file} are "
            "all the same. Put the model's grid file (such as a mesh_mask) in the same folder."
        )
    elif why and not nominal:
        text = f"OceanVal cannot tell where the cells of {variable.name} are: {file} has no longitudes and latitudes for them."
    else:
        text = why_not(data, variable.name, path)
    return f"{text} {why}".strip()


def grid_beside_of(path, name=None):
    """The grid file beside the model file path that the places of variable name's
    cells are read from (a grid_beside.Beside), or None if the file has its own, or
    there is none to use."""
    try:
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
            variable = data[name] if name is not None and name in data.variables else field_of(data)
            if variable is None:
                return None
            found = find(data, variable.name)
            nothing = found is not None and _places_nothing(found)
            if found is not None and not nothing:
                return None
            nominal = not nothing and find(data, variable.name, nominal=True) is not None
            return grid_beside.find(path, data, variable, nominal)[0]
    except (OSError, ValueError):
        return None


def grids_beside(rows, folder=None):
    """The grid files that the places of the cells are read from, as the user is told of them and approves them: for
    rows of (a model file, the name of a variable in it), a list of {"path", "file" (path as shown: from folder, if it
    is in it), "lon", "lat", "nominal" (the output has only nominal ones of its own), "variables", "signature"}, one for
    each file. A row whose file has its own places, or has none to use, adds nothing."""
    found = {}
    for path, name in rows:
        try:
            beside = grid_beside_of(path, name)
            nominal = beside is not None and only_nominal_own(path, name)
        except Exception:  # noqa: BLE001 - a file that cannot be read is said when it is used
            continue
        if beside is None:
            continue
        shown = beside.path
        if folder is not None:
            inside = os.path.relpath(os.path.realpath(beside.path), os.path.realpath(folder))
            shown = beside.path if inside.startswith(os.pardir) else inside
        grid = found.setdefault(
            (beside.path, beside.lon, beside.lat, nominal),
            {"path": beside.path, "file": shown, "lon": beside.lon, "lat": beside.lat, "nominal": nominal,
             "variables": [], "signature": beside.signature},
        )
        if name not in grid["variables"]:
            grid["variables"].append(name)
    return list(found.values())


# grid_signature of a file that does not say where its cells are, and has no grid file beside it
NO_PLACES = "no places"


def grid_signature(path, name=None):
    """What is kept with a matchup of variable name in the model file path of where
    its cells were taken to be: "" if the file says, the signature of the grid
    file beside it (oceanval.grid_beside), or NO_PLACES if neither does."""
    if no_places_reason(path, name) is not None:
        return NO_PLACES
    beside = grid_beside_of(path, name)
    return "" if beside is None else beside.signature


def grid_kept(stored, signature, path=None, name=None, limits=False):
    """Whether a matchup made with the cells where the matchup_dict.pkl at stored says (its "grid") need not be made
    again, now that they are taken to be where signature (grid_signature) says. One made before there was a "grid" was
    made with the output's own longitudes and latitudes, as OceanVal read them then: variable name in the model file path
    is looked at (moved, with limits for a gridded matchup) to see if it reads them otherwise now. If it does not, that is
    written in the matchup's record, as looking takes minutes for a mesh of millions of cells. One made with a grid
    file that has since gone is kept."""
    import pickle

    record, made_with = None, None
    try:
        with open(stored, "rb") as f:
            record = pickle.load(f)
        made_with = record.get("grid")
    except Exception:  # noqa: BLE001 - it does not say
        record = None
    if made_with is None:
        if signature != "":
            return False
        if path is None:
            return True
        if moved(path, name, limits):
            return False
        if record is not None and (os.path.abspath(path), name, limits) not in _not_told:
            _record_grid(stored, {**record, "grid": ""})
        return True
    return made_with == signature or (signature == NO_PLACES and made_with != "")


def _record_grid(stored, record):
    """Write record as the matchup_dict.pkl at stored, whole or not at all. A folder that cannot be written in is let be:
    the matchup is only looked at again."""
    import pickle

    new = f"{stored}.{os.getpid()}.new"
    try:
        with open(new, "wb") as f:
            pickle.dump(record, f)
        os.replace(new, stored)
    except Exception:  # noqa: BLE001
        with contextlib.suppress(OSError):
            os.remove(new)


def stale(folder):
    """What is said of a matchup in folder that could not be made again, as nothing says where the cells are."""
    return (
        f"The one made before is still in {os.path.normpath(folder)}: do not use it, as it was made with the cells where OceanVal cannot tell "
        "they are."
    )


# how far, in degrees, a cell or a side of the model's extent is to have moved for moved to say so: less changes
# little, and a grid of 5 degree cells is still read as it was
_MOVED = {"cells": 0.01, "limits": 1.0}
_have_moved = {}
# those of them it could not be told of, which are looked at again by the next run
_not_told = set()


def moved(path, name=None, limits=False):
    """Whether the matchups OceanVal made before it kept a "grid" with each had the cells of variable name in the
    model file path in other places than it has them now. CDO placed them itself then, from what its select keeps: they
    have moved if it had them elsewhere, or did not have all of them. With limits (for a gridded matchup, which is cropped to
    the model's extent), also if the extent was of other coordinates: the first whose names had "lon" and "lat" in them, a
    rotated grid's rlon and rlat among them. False if it cannot be told: a matchup can have taken hours."""
    key = (os.path.abspath(path), name, limits)
    if key not in _have_moved:
        try:
            # the slow part, the same for a point matchup and a gridded one
            cells = (*key[:2], "cells")
            if cells not in _have_moved:
                _have_moved[cells] = _cells_moved(path, name)
            _have_moved[key] = _have_moved[cells] or (limits and _limits_moved(path, name))
        except Exception:  # noqa: BLE001 - the matchup is kept
            _have_moved[key] = False
            _not_told.add(key)
    return _have_moved[key]


def _cells_moved(path, name):
    grid = grid_file(path, name)
    if grid is None:
        return False
    seen = [_cells_of_cdo(path, name, placed) for placed in ("", f"-setgrid,{grid} ")]
    if seen[0] is None or seen[1] is None:
        return seen[0] is None and seen[1] is not None
    (lon, lat, held), (now_lon, now_lat, now_held) = seen
    if lon.shape != now_lon.shape:
        return True
    held = held & now_held
    apart = np.hypot((lon - now_lon + 180) % 360 - 180, lat - now_lat)[held]
    # CDO regrids wrongly from a grid with any place missing, though the cells with values have theirs
    return bool(np.isnan(lon + lat).any() or (apart > _MOVED["cells"]).any())


def _cells_of_cdo(path, name, placed):
    """(longitudes, latitudes, whether each has a value) of the cells of one slice of a variable, as CDO has them, with
    placed before its select. None if it has none."""
    chosen = f"name={name}," if name else ""
    ds = nc.open_data(path, checks=False)
    ds.cdo_command(f"-setgridtype,unstructured {placed}-select,{chosen}levidx=1,timestep=1")
    with warnings.catch_warnings(record=True):
        ds.run()
    with netcdf_lock.LOCK, xr.open_dataset(ds.current[0], decode_times=False) as data:
        variable = field_of(data, name)
        found = _lonlat_units(data)
        if variable is None or found is None:
            return None
        lon, lat = (np.asarray(one.values, dtype="float64").ravel() for one in found)
        values = np.asarray(variable.values, dtype="float64").ravel()
    return (lon, lat, np.isfinite(values)) if lon.size == lat.size == values.size else None


def _lonlat_units(data):
    """The variables of data in CDO's degrees_east and degrees_north, or None."""
    found = [
        next((one for one in data.variables.values() if one.attrs.get("units") == units), None)
        for units in ("degrees_east", "degrees_north")
    ]
    return None if any(one is None for one in found) else found


def _limits_moved(path, name):
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        found = find(data, name)
        own = None if found is None else (found.lon.name, found.lat.name)
    ds = nc.open_data(path, checks=False)
    ds.cdo_command(f"-select,{f'name={name},' if name else ''}levidx=1,timestep=1")
    with warnings.catch_warnings(record=True):
        ds.run()
    with netcdf_lock.LOCK, xr.open_dataset(ds.current[0], decode_times=False) as data:
        variable = field_of(data, name)
        pair = [next((data[one] for one in data.coords if word in one), None) for word in ("lon", "lat")]
        if variable is None or any(one is None for one in pair) or tuple(one.name for one in pair) == own:
            # the same ones: an extent that only leaves out placeholders now is no reason to make a matchup again
            return False
        horizontal = {*pair[0].dims, *pair[1].dims}
        if not horizontal <= set(variable.dims):
            return False
        first = variable.isel({dim: 0 for dim in variable.dims if dim not in horizontal})
        lon, lat = (np.asarray(one.broadcast_like(first).transpose(*first.dims).values, dtype="float64") for one in pair)
        held = np.isfinite(np.asarray(first.values, dtype="float64")) & np.isfinite(lon + lat)
    if not held.any():
        return False
    now = of_file(path, name)
    if now is None:
        return False
    lon = (lon[held] + 180) % 360 - 180
    then, now_box = (lon.min(), lon.max(), lat[held].min(), lat[held].max()), box(*now)
    # one across the dateline is of all the longitudes now, which only adds what is between its last cells and 180
    sides = range(2, 4) if now_box[:2] == (-180.0, 180.0) else range(4)
    return any(abs(then[side] - now_box[side]) > _MOVED["limits"] for side in sides)


def grid_text(signature):
    """What a report page says of a matchup's grid (its "grid"): nothing if the
    cells were where the model's output says."""
    if not signature or signature == NO_PLACES:
        return ""
    file, lon, lat, _ = signature.split("|")
    return f"The positions of the model's cells were read from its grid file, {file} ({lon} and {lat})."


def no_places_reason(path, name=None):
    """What to say of variable name in the model file path if no file says where its
    cells are, else None."""
    try:
        if grid_file(path, name) is not None:
            return None
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
            variable = data[name] if name is not None and name in data.variables else field_of(data)
            if variable is None or find(data, variable.name) is not None:
                return None
            return why_not(data, variable.name, path)
    except NoPlaces as why:
        return str(why)
    except (OSError, ValueError):
        return None


def _close(found, mapped):
    """Whether the places in a file are those of its grid mapping, to half a cell."""
    dims, lon, lat, _ = mapped
    if set(found.lon.dims) != set(dims):
        return False
    own = [np.asarray(one.transpose(*dims).values, dtype="float64") for one in (found.lon, found.lat)]
    east = ((own[0] - lon + 180) % 360 - 180) * np.cos(np.radians(lat))
    apart = np.nanmax(np.hypot(east, own[1] - lat))
    return bool(apart < 0.5 * np.nanmedian(np.hypot(np.diff(lat, axis=1), np.diff(lon, axis=1) * np.cos(np.radians(lat[:, 1:])))))


def _write_grid(variable, found, corners):
    """The grid file of grid_file: one field of nothing, on the places."""
    horizontal = {*found.lon.dims, *found.lat.dims}
    dims = [dim for dim in variable.dims if dim in horizontal]
    lon, lat = found.lon, found.lat
    if lon.ndim == 2 and lon.dims == lat.dims:
        # CDO regrids wrongly from a grid with places missing
        lon, lat = (one.copy(data=values) for one, values in zip((lon, lat), grid_beside.filled(lon.values, lat.values)))
    out = xr.Dataset()
    attrs = {axis: {"standard_name": _STANDARD[axis], "units": _UNITS[axis][0]} for axis in ("lon", "lat")}
    if lon.ndim == lat.ndim == 1 and lon.dims != lat.dims:
        # a longitude-latitude grid that only lacks the attributes that say so
        places = {"lon": ("lon", lon.values, attrs["lon"]), "lat": ("lat", lat.values, attrs["lat"])}
        dims = ["lon" if dim == lon.dims[0] else "lat" for dim in dims]
    else:
        places = {"lon": (dims, lon.transpose(*dims).values, attrs["lon"]), "lat": (dims, lat.transpose(*dims).values, attrs["lat"])}
        if corners is not None:
            for axis, values in zip(("lon", "lat"), corners[1:]):
                places[axis][2]["bounds"] = f"{axis}_bnds"
                out[f"{axis}_bnds"] = xr.DataArray(values, dims=(*corners[0], "nv")).transpose(*dims, "nv")
    sizes = [variable.sizes[dim] if dim in variable.dims else len(places[dim][1]) for dim in dims]
    out = out.assign_coords(places)
    out["cells"] = (dims, np.zeros(sizes, dtype="int8"))
    path = nc.temp_file.temp_file(".nc")
    nc.session.append_safe(path)
    out.to_netcdf(path, encoding={name: {"_FillValue": None} for name in out.variables})
    return path


def _write_words(variable, found):
    """The grid file of grid_file for places filled in, as CDO's own description
    of a grid. It takes a netCDF file of them for the grid it has, whose places
    are NaN, and keeps that one."""
    dims = [dim for dim in variable.dims if dim in found.lon.dims]
    lon, lat = (np.asarray(one.transpose(*dims).values) for one in (found.lon, found.lat))
    path = nc.temp_file.temp_file(".txt")
    nc.session.append_safe(path)
    with open(path, "w") as file:
        file.write(f"gridtype = curvilinear\ngridsize = {lon.size}\nxsize = {lon.shape[1]}\nysize = {lon.shape[0]}\n")
        for axis, units, values in (("x", "degrees_east", lon), ("y", "degrees_north", lat)):
            file.write(f'{axis}units = "{units}"\n{axis}vals =\n')
            file.writelines(" ".join(map(repr, row)) + "\n" for row in values.tolist())
    return path


def only_nominal_own(path, name=None):
    """Whether variable name in the model file path has longitudes and latitudes of
    its own in it, but only nominal ones."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        variable = data[name] if name is not None and name in data.variables else field_of(data)
        return (
            variable is not None and find(data, variable.name) is None
            and find(data, variable.name, nominal=True) is not None
        )


def only_nominal(path, name=None):
    """What to say of variable name in the model file path if its axes are only
    nominal longitudes and latitudes and neither it nor a grid file beside it
    has true ones, else None."""
    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        variable = data[name] if name is not None and name in data.variables else field_of(data)
        if variable is None or find(data, variable.name) is not None or find(data, variable.name, nominal=True) is None:
            return None
        beside, why = _from_beside(path, data, variable, True)
        return None if beside is not None else _no_places(data, variable, path, False, True, why)


def place(ds, name=None, nominal=False):
    """Give the nctoolkit dataset ds, of a model's files as they are, the
    longitudes and latitudes of the cells of variable name, if CDO would not
    find them (see the module and grid_file). It is asked for right after the
    variables are chosen, as the grid is that of one of them. With nominal, a
    grid with only nominal axes is left as it is, not an error."""
    try:
        grid = grid_file(ds.current[0], name)
    except NoPlaces:
        if nominal and only_nominal(ds.current[0], name) is not None:
            return ds
        raise
    if grid is not None:
        ds.cdo_command(f"-setgrid,{grid}")
    return ds


def field_of(data, name=None):
    """The DataArray of the field in an xarray dataset: name if it has it, else
    the data variable that is not a bounds variable or the cells' areas and has
    the most cells (of two as big, the one with more dimensions), or None if
    there is none.

    The areas are left out as they have a value in every cell, land too: once a
    NEMO file is cut to one level of one time step, its cell_area is as big as
    its temperature, and took the whole grid for the model's domain."""
    if name is not None and name in data.data_vars:
        return data[name]
    candidates = [
        variable
        for key, variable in data.data_vars.items()
        if variable.ndim >= 1
        and not any(word in key.lower() for word in ("bnds", "bounds"))
        and not any(word in dim.lower() for dim in variable.dims for word in ("bnds", "bounds"))
        and not _is_area(key, variable)
    ]
    return max(candidates, key=lambda variable: (variable.size, variable.ndim)) if candidates else None


def _is_area(key, variable):
    """Whether a data variable is the cells' areas (CF's cell_area), not a field."""
    return (
        str(variable.attrs.get("standard_name", "")).lower() == "cell_area"
        or key.lower() in ("area", "cell_area", "areacello")
    )


# no place is further round or up than this: what is, is a fill value the file does not say it has
_FURTHEST = {"lon": 720.0, "lat": 90.5}


def _on_earth(values, axis):
    """values with those that are no longitude ("lon") or latitude ("lat") missing."""
    with np.errstate(invalid="ignore"):
        return np.where(np.abs(values) <= _FURTHEST[axis], values, np.nan)


def valid_lonlat(data, name=None, nominal=False):
    """The longitudes and latitudes (flat arrays) of the cells of an xarray
    dataset's field (name, or see field_of) that have a value at its first time
    step and top level: no cell deeper or later has a value the surface lacks,
    and only that slice is read. None if they can not be told: no coordinates,
    no field, coordinates that do not fit the field (or only nominal ones,
    without nominal: see find), or no cell with a value."""
    variable = field_of(data, name)
    found = None if variable is None else find(data, variable.name, nominal=nominal)
    if found is None:
        return None
    lon, lat = _without_placeholders(found.lon, found.lat)
    horizontal = set(lon.dims) | set(lat.dims)
    # the first of every other dimension: the first time, the top level
    first = variable.isel({dim: 0 for dim in variable.dims if dim not in horizontal}).reset_coords(drop=True)
    try:
        lon = lon.reset_coords(drop=True).broadcast_like(first).transpose(*first.dims)
        lat = lat.reset_coords(drop=True).broadcast_like(first).transpose(*first.dims)
    except ValueError:
        return None
    values = np.asarray(first.values, dtype="float64")
    lon = _on_earth(np.asarray(lon.values, dtype="float64"), "lon")
    lat = _on_earth(np.asarray(lat.values, dtype="float64"), "lat")
    if not values.shape == lon.shape == lat.shape:
        return None
    valid = np.isfinite(values) & np.isfinite(lon) & np.isfinite(lat)
    if not valid.any():
        return None
    return lon[valid], lat[valid]


# degrees of longitude without a cell that a global grid does not have
_APART = 10.0


def box(lon, lat):
    """The box cells at longitudes lon and latitudes lat (arrays of any shape)
    are in, (lon_min, lon_max, lat_min, lat_max), with the longitudes in -180 to
    180. Cells on both sides of the dateline, with a wide gap (_APART) somewhere
    else, are of a regional domain that crosses it: the box is then of all the
    longitudes, as one from -180 to 180 cannot be narrower, and stopping at the
    last cells' middles would leave out what is between them and 180. A global
    grid's is that of its cells' middles."""
    lon = np.asarray(lon, dtype="float64").ravel()
    lat = np.asarray(lat, dtype="float64").ravel()
    lon, lat = lon[np.isfinite(lon)], lat[np.isfinite(lat)]
    lon = (lon + 180) % 360 - 180
    west, east = float(lon.min()), float(lon.max())
    apart = np.diff(np.unique(lon))
    if apart.size and apart.max() > _APART and 360 - (east - west) < apart.max() - 1e-6:
        west, east = -180.0, 180.0
    return west, east, float(lat.min()), float(lat.max())


def first_slice(path, name=None, as_missing=None):
    """One level of one time step of variable name (every variable, if None)
    of the model file path, loaded, with as_missing (as matchup takes it) made
    missing, or None if it can not be read. A model file can be many GB, so CDO
    writes that slice to a small file first, and only that is opened: select
    reads only what it chooses."""
    chosen = f"name={name}," if name else ""
    # a variable with no times has no first time step to choose
    for choice in (f"-select,{chosen}levidx=1,timestep=1", f"-select,{chosen}levidx=1"):
        try:
            with warnings.catch_warnings(record=True):
                ds = nc.open_data(path, checks=False)
                ds.cdo_command(choice)
                # before anything else is done to it: CDO keeps only the places it knows
                place(ds, name, nominal=True)
                if as_missing is not None:
                    ds.as_missing(as_missing)
                ds.run()
            # the window reads files in threads of its own
            with netcdf_lock.LOCK, xr.open_dataset(ds.current[0], decode_times=False) as data:
                return data.load()
        except Exception:
            continue
    return None


def of_file(path, name=None, as_missing=None, nominal=False):
    """valid_lonlat of variable name in the model file path (see first_slice),
    or None."""
    data = first_slice(path, name, as_missing)
    return None if data is None else valid_lonlat(data, name, nominal)
