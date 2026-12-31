"""Where a model's cells are, for the viewer, when its files say so in a way of their own and not with longitudes and
latitudes that CF would find. with_places gives an open file those it lacks:

* a mesh described by the UGRID conventions (Delft3D-FM, SCHISM): the places of its nodes, faces and edges, which the
  mesh's own variable names, not those on it. In metres, they are turned into longitudes and latitudes by the map
  projection the file gives. If it gives none (SCHISM's), the map is in metres, and has no coastline. The mesh is drawn as
  the cells it says it has (meshes_in, read_mesh), as FVCOM's is;
* longitudes and latitudes in radians (MPAS-Ocean, ICON), put in degrees;
* rows and columns that only their long names say are longitudes and latitudes ("Longitude (deg)", in deg, of an X);
* rows and columns along the axes of a map projection or of a rotated pole (MET Norway's, CORDEX's), which are not
  longitudes and latitudes though they can be called so (on_a_projection): the file's own, if it has them, are found by
  viewer_catalogue, and otherwise they are worked out from its grid mapping.

A model's grid can also be in a file of its own beside the output (FESOM's mesh, MOM6's ocean_static, NEMO's mesh_mask):
grids_in finds the longitudes and latitudes in a file, and matching those that are on the dimensions of a variable that
has none. viewer_catalogue.scan looks for them only when some variable has none.

Nothing here opens a file, or takes the lock that reading one needs: the caller holds it.
"""

import hashlib
import re
from collections import OrderedDict

import numpy as np
import xarray as xr

from oceanval import viewer_mesh

# values as large as this are a model's fill value, whether its file says so or not: MPAS's -1e34, netCDF's own 9.97e36,
# HYCOM's 2**100, ROMS's 1e37
ABSURD = 1e29

LON_UNITS = ("degrees_east", "degree_east", "degrees_e", "degree_e", "degreee")
LAT_UNITS = ("degrees_north", "degree_north", "degrees_n", "degree_n", "degreen")

# the attribute of places that are not in the file as they are given here
ADDED = "oceanval_added"

# the meshes whose places on the globe are kept (see _on_the_globe)
KEPT = 8
_projected = OrderedDict()

# a grid in another file is taken for a variable's by its sizes alone only if it has at least this many cells
FEWEST_CELLS = 100

# files beside the output whose names say they can hold its grid, and how many files at most are looked in for one
GRID_FILE = re.compile(r"(mesh|grid|static|mask|coord|geo|hgr|topo|bathy)[^/]*\.nc4?$", re.IGNORECASE)
GRID_FILES = 40

# the longitudes and latitudes of the middles of a grid's cells, as the models call them, the first there is being taken:
# a grid's file can have those of its cells' edges and corners on the same dimensions (NEMO's glamu, glamf)
_GRID_NAMES = (
    ("glamt", "gphit"), ("nav_lon", "nav_lat"), ("geolon", "geolat"), ("geolon_t", "geolat_t"), ("tlong", "tlat"),
    ("lon_rho", "lat_rho"), ("loncell", "latcell"), ("xc", "yc"), ("lon", "lat"), ("longitude", "latitude"),
    # (those of MOM's edges and corners are on dimensions of their own)
    ("geolon_u", "geolat_u"), ("geolon_v", "geolat_v"), ("geolon_c", "geolat_c"),
)


def _text(variable, name):
    return str(variable.attrs.get(name, "") or "")


def without_fill(values):
    """values with those that can only be a fill value (ABSURD) missing."""
    if values.dtype.kind != "f":
        return values
    with np.errstate(invalid="ignore"):
        return np.where(np.abs(values) < ABSURD, values, np.nan)


# ---- radians ----

def _in_degrees(ds):
    for name, variable in list(ds.variables.items()):
        if _text(variable, "units").lower() not in ("radian", "radians", "rad") or not variable.ndim:
            continue
        standard, key = _text(variable, "standard_name").lower(), name.lower()
        for word, whole, units in (("lon", "longitude", LON_UNITS[0]), ("lat", "latitude", LAT_UNITS[0])):
            if standard == whole or (not standard and (key.startswith(word) or key.endswith(word))):
                degrees = xr.Variable(
                    variable.dims, np.degrees(variable.values), {**variable.attrs, "units": units, ADDED: "yes"},
                )
                ds = ds.assign_coords({name: degrees}) if name in ds.coords else ds.assign({name: degrees})
    return ds


def _in_words(ds):
    """ds with rows and columns in "deg" that only a long name says are longitudes or latitudes (an X that is
    "Longitude (deg)") given the units that say so, but for a grid's own (rotated, or by its indices)."""
    for name, variable in list(ds.variables.items()):
        words = _text(variable, "long_name").lower()
        if (
            variable.dims != (name,) or _text(variable, "units").lower() not in ("deg", "degree", "degrees")
            or _text(variable, "standard_name") or name.lower().startswith(("lon", "lat")) or "rotated" in words or "grid" in words
        ):
            continue
        said = [units for word, units in (("longitude", LON_UNITS[0]), ("latitude", LAT_UNITS[0])) if word in words]
        if len(said) == 1:
            ds = ds.assign_coords({name: (name, variable.values, {**variable.attrs, "units": said[0], ADDED: "yes"})})
    return ds


# ---- a map projection, or a rotated pole ----

_ACROSS = ("grid_longitude", "projection_x_coordinate")
_UP = ("grid_latitude", "projection_y_coordinate")
_KM = ("km", "kilometer", "kilometers", "kilometre", "kilometres")


def on_a_projection(variable):
    """Whether a variable is of places on a map projection or a globe with its pole moved, not longitudes or latitudes."""
    # (true ones on a rotated grid are 2-D, and can say that it is rotated)
    return _text(variable, "standard_name") in (*_ACROSS, *_UP) or (
        variable.ndim == 1 and "rotated" in _text(variable, "long_name").lower()
    )


def nominal(variable):
    """Whether a longitude or latitude along one dimension is only what a row or column is called by (MOM's, whose grids are
    curvilinear): NOAA's MOM6 of the north-west Atlantic has cells 6 degrees from theirs."""
    return variable.ndim == 1 and "nominal" in _text(variable, "long_name").lower()


def _from_projections(ds):
    """ds with the longitudes and latitudes of rows and columns along a projection's axes, where it has none on them and
    says what the projection is (CF's grid mapping)."""
    axes = [
        [name for name, variable in ds.variables.items() if variable.dims == (name,) and _text(variable, "standard_name") in names]
        for names in (_ACROSS, _UP)
    ]
    if len(axes[0]) != 1 or len(axes[1]) != 1:
        return ds
    (x,), (y,) = axes
    for variable in ds.variables.values():
        if set(variable.dims) == {x, y} and (
            _text(variable, "standard_name") == "latitude" or _text(variable, "units").lower() in LAT_UNITS
        ):
            return ds
    mapping = next((variable.attrs for variable in ds.variables.values() if _text(variable, "grid_mapping_name")), None)
    if mapping is None:
        return ds
    try:
        import pyproj

        transform = pyproj.Transformer.from_crs(pyproj.CRS.from_cf(mapping), "EPSG:4326", always_xy=True).transform
        across, up = (
            np.asarray(ds.variables[name].values, dtype="float64") * (1000 if _text(ds.variables[name], "units").lower() in _KM else 1)
            for name in (x, y)
        )
        lons, lats = transform(*np.meshgrid(across, up))
    except Exception:  # noqa: BLE001 - pyproj is not there, or does not know it
        return ds
    # (what is off the globe is infinite)
    return ds.assign_coords(beside((y, x), [np.where(np.isfinite(values), values, np.nan) for values in (lons, lats)]))


# ---- a mesh that UGRID describes ----

def _topologies(ds):
    return [variable for variable in ds.variables.values() if _text(variable, "cf_role") == "mesh_topology"]


def mesh_variables(ds):
    """The names of the variables that describe the file's meshes, which are not maps: where their nodes, faces and edges
    are, and which nodes each face has."""
    names = set()
    for name, variable in ds.variables.items():
        if _text(variable, "cf_role") == "mesh_topology":
            names.add(name)
            for key in variable.attrs:
                if key.endswith(("_coordinates", "_connectivity")):
                    names.update(_text(variable, key).split())
    return names


def _projection(ds):
    """What turns the file's metres into longitudes and latitudes, as (its name, a function of x and y), or None if it
    does not say."""
    asked = []
    for variable in ds.variables.values():
        if variable.size > 1:
            continue
        code = variable.attrs.get("epsg", variable.attrs.get("EPSG", None))
        if code is None:
            found = re.search(r"\d{4,6}", _text(variable, "EPSG_code"))
            code = found.group() if found else None
        if code is not None and re.fullmatch(r"\d{4,6}", str(code)):
            asked.append(f"EPSG:{code}")
        asked += [_text(variable, key) for key in ("crs_wkt", "wkt", "proj4_params", "proj4") if _text(variable, key)]
    if not asked:
        return None
    try:
        import pyproj
    except ImportError:
        return None
    for words in asked:
        try:
            crs = pyproj.CRS.from_user_input(words)
            if crs.is_projected:
                return words, pyproj.Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform
        except Exception:  # noqa: BLE001 - the next it gives is tried
            continue
    return None


def _coordinate(dims, values, what, units, **more):
    return xr.Variable(dims, values, {"standard_name": what, "units": units, ADDED: "yes", **more})


def _on_the_globe(projection, xs, ys):
    """The longitudes and latitudes of places in metres (kept for the meshes asked for last: each file of a run has the
    same, and is opened many times)."""
    key = (projection[0], hashlib.sha1(np.ascontiguousarray(xs)).hexdigest(), hashlib.sha1(np.ascontiguousarray(ys)).hexdigest())
    if key not in _projected:
        found = projection[1](xs, ys)
        _projected[key] = tuple(np.where(np.isfinite(values), values, np.nan) for values in found)
    _projected.move_to_end(key)
    while len(_projected) > KEPT:
        _projected.popitem(last=False)
    return _projected[key]


def _on_axes(topology, where, ds, project):
    """The places of a mesh's nodes, faces or edges (where), as (their dimension, x, y, whether those are longitudes and
    latitudes: they are if they are written so, or project, which gives _projection's, makes them so), or None if the
    file has none."""
    words = _text(topology, f"{where}_coordinates").split()
    if len(words) < 2 or any(word not in ds.variables for word in words[:2]):
        return None
    x, y = (ds.variables[word] for word in words[:2])
    if x.ndim != 1 or x.dims != y.dims:
        return None
    xs, ys = (without_fill(np.asarray(values.values, dtype="float64")) for values in (x, y))
    if not (np.isfinite(xs).any() and np.isfinite(ys).any()):
        return None
    metres = _text(x, "standard_name").startswith("projection_") or _text(x, "units").lower() in ("m", "metre", "meter", "metres", "meters")
    degrees = np.nanmax(np.abs(xs)) <= 361 and np.nanmax(np.abs(ys)) <= 91
    if metres and project() is not None:
        xs, ys = _on_the_globe(project(), xs, ys)
        degrees = True
    elif metres:
        degrees = False
    return x.dims[0], xs, ys, degrees


def with_places(ds):
    """ds (an open file) with the places of its cells, where it has them in a way of its own (see the module)."""
    given = ds
    ds = _from_projections(_in_words(_in_degrees(ds)))
    found = {}
    meshes = _topologies(ds)
    if not meshes:
        return _closing(ds, given)
    # only of the nodes, faces or edges that something other than the mesh is on
    own = mesh_variables(ds)
    used = {dim for name, variable in ds.data_vars.items() if name not in own for dim in variable.dims}
    for topology in meshes:
        for where in ("node", "face", "edge"):
            place = _on_axes(topology, where, ds, lambda: _projection(ds))
            if place is not None and place[0] in used and place[3]:
                dim, lons, lats, _ = place
                found[f"{dim}_lon"] = _coordinate((dim,), lons, "longitude", LON_UNITS[0])
                found[f"{dim}_lat"] = _coordinate((dim,), lats, "latitude", LAT_UNITS[0])
    return _closing(ds.assign_coords(found) if found else ds, given)


def with_grid(ds, grid):
    """ds with the coordinates grid ({name: variable}, beside's) from another file."""
    return _closing(ds.assign_coords(grid), ds)


def _closing(ds, given):
    """ds, made from the open file given, which closes it."""
    if ds is not given:
        ds.set_close(given.close)
    return ds


def layers(ds):
    """{dimension: whether its last is at the surface} of the layers of the file's meshes. Delft3D-FM and SCHISM number
    theirs from the bed up."""
    found = {}
    for topology in _topologies(ds):
        for key in ("layer_dimension", "interface_dimension"):
            if _text(topology, key):
                found[_text(topology, key)] = True
    found.update({dim: True for dim in map(str, ds.dims) if "schism_vgrid" in dim.lower()})
    return found


def _faces_of(ds, topology):
    """The variable of the nodes of each face of a mesh, and the dimension its faces are along, or Nones."""
    table = ds.variables.get(_text(topology, "face_node_connectivity") or None)
    if table is None or table.ndim != 2:
        return None, None
    # (faces by corners, or, if the mesh says so, the other way)
    along = _text(topology, "face_dimension")
    return table, along if along in table.dims else table.dims[0] if table.shape[0] >= table.shape[1] else table.dims[1]


def meshes_in(ds):
    """[{"mesh": its name, "on": "node" or "face", "dim": the dimension those are along}] of each mesh whose cells the file
    gives the corners of."""
    found = []
    for name, topology in ds.variables.items():
        if _text(topology, "cf_role") != "mesh_topology":
            continue
        table, faces = _faces_of(ds, topology)
        words = _text(topology, "node_coordinates").split()
        if table is None or len(words) < 2 or any(word not in ds.variables for word in words[:2]):
            continue
        nodes = ds.variables[words[0]].dims
        if len(nodes) == 1:
            found += [{"mesh": str(name), "on": on, "dim": dim} for on, dim in (("node", nodes[0]), ("face", faces))]
    return found


class FaceMesh(viewer_mesh.Mesh):
    """A mesh of cells of three corners or more, as the triangles that make them up: faces has the cell each is of, and
    count how many cells there are."""

    def __init__(self, x, y, corners, cartesian):
        """corners: (cells, the most corners one has), the numbers of its nodes from 0, those it has not below 0."""
        triangles, faces = [], []
        for last in range(2, corners.shape[1]):
            whole = np.flatnonzero((corners[:, [0, last - 1, last]] >= 0).all(axis=1) & (corners[:, [0, last - 1, last]] < len(x)).all(axis=1))
            triangles.append(corners[whole][:, [0, last - 1, last]])
            faces.append(whole)
        super().__init__(x, y, np.concatenate(triangles), cartesian)
        self.faces = np.concatenate(faces)
        self.count = len(corners)


def read_mesh(ds, name):
    """The FaceMesh of the mesh called name of an open file, or None if it cannot be drawn as one: one that goes round the
    globe has cells across the map's edge, whichever longitude that is."""
    topology = ds.variables[name]
    _, x, y, degrees = _on_axes(topology, "node", ds, lambda: _projection(ds))
    table, faces = _faces_of(ds, topology)
    corners = np.asarray(table.transpose(faces, ...).values, dtype="float64")
    start = table.attrs.get("start_index", None)
    if start is None:
        # (UGRID's own is 0, but one that never has a node 0, and has as many as there are, counts from 1)
        start = 1 if np.nanmin(np.where(corners >= 0, corners, np.nan)) == 1 and np.nanmax(corners) == len(x) else 0
    corners = np.where(np.isfinite(corners) & (corners >= int(start)), corners - int(start), -1).astype("int64")
    if corners.shape[1] < 3:
        return None
    if not degrees:
        return FaceMesh(x, y, corners, True)
    for lons in (np.where(x > 180, x - 360, x), x % 360):
        mesh = FaceMesh(lons, y, corners, False)
        if mesh.elements and np.nanmax(np.ptp(lons[mesh.triangles], axis=1)) < 180:
            return mesh
    return None


# ---- a grid in a file of its own ----

def grids_in(ds):
    """[(dimensions, sizes, name of the longitudes, of the latitudes)] of an open file: those that can be of the middles of
    its cells, the likeliest first. Nothing is read of them (see read_grid)."""
    by_name = {str(name).lower(): name for name in ds.variables}
    found = []
    for lon, lat in _GRID_NAMES:
        if lon not in by_name or lat not in by_name:
            continue
        lon, lat = by_name[lon], by_name[lat]
        dims = _spread_over(ds.variables[lon])
        if dims and dims == _spread_over(ds.variables[lat]):
            found.append((dims, tuple(ds.sizes[dim] for dim in dims), lon, lat))
    return found


def _spread_over(variable):
    """The dimensions of a longitude or latitude, without one of a single step (a mesh_mask has one time)."""
    if variable.ndim < 3:
        return variable.dims
    return tuple(dim for dim in variable.dims if variable.sizes[dim] > 1)


def read_grid(ds, dims, lon, lat):
    """The longitudes and latitudes of an open file named lon and lat (grids_in), as arrays on dims, or None if they place
    nothing (all 0, as a restart's can be, or in metres). Two that are each called the other (FESOM's in one archive) are
    put right: no latitude is over 90."""
    places = []
    for name in (lon, lat):
        variable = ds.variables[name]
        values = without_fill(np.asarray(variable.isel({dim: 0 for dim in variable.dims if dim not in dims}).values, dtype="float64"))
        if not np.isfinite(values).any() or np.nanmin(values) == np.nanmax(values):
            return None
        places.append(values)
    if np.nanmax(np.abs(places[1])) > 91:
        places.reverse()
    return places if np.nanmax(np.abs(places[0])) <= 361 and np.nanmax(np.abs(places[1])) <= 91 else None


def matching(dims, sizes, grids, by_name=False):
    """Those of grids ([(dimensions, sizes, ...)]) that can be of a variable whose dimensions, but for time and depth, are
    dims, of sizes: those on dimensions of the same names, or, if there is none and not by_name, of the same sizes in the
    same order (each file of a model can have its own names for them), the likeliest first."""
    known = dict(zip(dims, sizes))
    named = [grid for grid in grids if all(known.get(dim) == size for dim, size in zip(grid[0], grid[1]))]
    if named or by_name:
        return sorted(named, key=lambda grid: -len(grid[0]))
    return [grid for grid in grids if tuple(sizes[-len(grid[1]):]) == tuple(grid[1]) and np.prod(grid[1]) >= FEWEST_CELLS]


def beside(dims, places):
    """{name: variable} of the longitudes and latitudes places (read_grid) of a variable's cells on dims."""
    name = "_".join(dims)
    (lons, lats) = places
    return {
        f"{name}_lon": _coordinate(dims, lons, "longitude", LON_UNITS[0]),
        f"{name}_lat": _coordinate(dims, lats, "latitude", LAT_UNITS[0]),
    }
