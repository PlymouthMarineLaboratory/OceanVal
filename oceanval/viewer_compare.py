"""The difference between two simulations' maps in the viewer, and its mean and
RMSD over the area on the screen (see oceanval.viewer_linked, which gives them
to the page).

A Side is one map of one simulation: a time step and level of a variable, or of
the sum of several, of what has been read of its files (a
viewer_catalogue.Catalogue). difference(one, two) is one minus two, worked out
by nctoolkit on the coarser of the two grids, so that nothing finer than either
simulation has is made up: the other is regridded bilinearly, as Compare
simulations does unless told otherwise. Two simulations on one grid are not
regridded. FVCOM output, whose nodes are on no grid, is put on the other's by the
nearest node, and two runs on one mesh are subtracted node by node.

Differences keeps the last few, so that zooming in on a difference, which asks
for its statistics again, does not work it out again.
"""

import os
import tempfile
import threading
import warnings
from collections import OrderedDict
from typing import NamedTuple

import numpy as np
import xarray as xr

from oceanval import analysis_series, extent, grid_align, netcdf_lock, sim_unify, surface, unit_conversion, viewer_catalogue
from oceanval.quiet_nc import nc

NAME = "difference"
# how many differences are kept
KEPT = 6
# how many cells a mesh's difference is given along its longer side, to weight its mean by area
MESH_SIDE = 300


class Side(NamedTuple):
    """One simulation's map: its Catalogue, the file type, the variables (summed, if several), the time step and
    level, the (low, high) ranges that are missing, and what the simulation is called."""

    catalogue: object
    stream: int
    names: tuple
    step: int
    level: int
    missing: tuple = ()
    label: str = ""

    @property
    def about(self):
        return self.catalogue.combined(self.stream, self.names)

    @property
    def mesh(self):
        return self.catalogue.mesh(self.stream) if self.about.get("mesh") else None

    def file(self):
        """The file the time step is in, and which of its time steps it is."""
        _, path, at, _ = self.catalogue._step(self.stream, self.step)
        return path, at

    def key(self):
        """What tells this map from any other, its file having been written again included."""
        path, at = self.file()
        try:
            written = os.path.getmtime(path)
        except OSError:
            written = None
        return path, written, at, tuple(self.names), self.level, tuple(map(tuple, self.missing))


class Conversion(NamedTuple):
    """How a simulation's values are put in the other's units: x multiplier + adder, and a note for the user ("" where
    there is nothing to say). possible is whether they can be: note then says why not."""

    multiplier: float = 1
    adder: float = 0
    note: str = ""
    possible: bool = True

    @property
    def changes(self):
        return (self.multiplier, self.adder) != (1, 0)


def conversion(units, about, label):
    """The Conversion of a map (about: see Catalogue.combined), of the simulation label, to units."""
    own = about["units"]
    if str(own).strip() == str(units).strip():
        return Conversion()
    if not str(own).strip() or not str(units).strip():
        return Conversion(note=f"{label} is compared as it is, as the units are not given for both simulations.")
    words = f"{about['name']} {about['long_name']}".lower()
    # (a unit of salinity can be a bare 1, 0.001 or psu)
    variable = "salinity" if "salinity" in words else about["name"]
    found = unit_conversion.suggest(variable, own, units, model_description=about["long_name"], obs_description=about["long_name"])
    if found["multiplier"] is None:
        return Conversion(note=f"{label} is in {own}, which cannot be converted to {units}.", possible=False)
    if (found["multiplier"], found["adder"]) == (1, 0):
        return Conversion()
    return Conversion(found["multiplier"], found["adder"], f"{label} is converted from {own} to {units}.")


# ---- the two maps, as nctoolkit's ----

def _selectable(about):
    """Whether CDO's select can choose a variable's slice: it has one time dimension at most, and nothing else besides
    its levels and its cells, which are where the file says in a way CDO knows, and not in tiles."""
    if about.get("placed") or len(about["horizontal"]) > 2:
        return False
    others = [dim for dim in about["dims"] if dim not in (*about["time_dims"], about["vertical"], *about["horizontal"])]
    return not others and len(about["time_dims"]) <= 1


def _one_variable(side, name):
    """The nctoolkit dataset of one of a side's variables, called NAME."""
    about = side.catalogue.about(side.stream, name)
    path, at = side.file()
    if _selectable(about):
        ds = grid_align.field_for_cdo(path, name, side.level, side.missing, at)
        ds.rename({name: NAME})
    else:
        data, _ = side.catalogue.field(side.stream, [name], side.step, side.level, side.missing)
        data.attrs = {}
        if len(about["horizontal"]) > 2:
            # CDO knows no tiles: their cells one after another, as an unstructured grid's
            data = data.stack(cell=about["horizontal"]).reset_index("cell", drop=True)
        # (only its longitudes and latitudes: a rotated grid has its own rows and columns too)
        data = data.drop_vars([key for key in data.coords if key not in (about["lon"], about["lat"])])
        ds = nc.from_xarray(data.to_dataset(name=NAME))
    ds.run()
    return ds


def field(side):
    """The nctoolkit dataset of a side's map (called NAME), on its simulation's own grid."""
    if side.mesh is not None:
        data, _ = side.catalogue.field(side.stream, side.names, side.step, side.level, side.missing)
        ds = grid_align.fvcom_field(side.mesh, data)
        ds.rename({grid_align.NAME: NAME})
        ds.run()
        return ds
    total = _one_variable(side, side.names[0])
    for name in side.names[1:]:
        total.add(_one_variable(side, name))
        total.run()
    return total


def _spacing(lon, lat):
    """How far apart a grid's cells are, in degrees along a great circle: the median distance between neighbours."""
    def apart(axis):
        lon0, lon1 = (np.radians(np.take(lon, take, axis=axis)) for take in (range(lon.shape[axis] - 1), range(1, lon.shape[axis])))
        lat0, lat1 = (np.radians(np.take(lat, take, axis=axis)) for take in (range(lat.shape[axis] - 1), range(1, lat.shape[axis])))
        half = np.sin((lat1 - lat0) / 2) ** 2 + np.cos(lat0) * np.cos(lat1) * np.sin((lon1 - lon0) / 2) ** 2
        found = 2 * np.degrees(np.arcsin(np.sqrt(np.clip(half, 0, 1))))
        found = found[np.isfinite(found) & (found > 0)]
        return float(np.median(found)) if found.size else np.nan

    return float(np.sqrt(np.prod([apart(axis) for axis in range(lon.ndim) if lon.shape[axis] > 1] or [np.nan])))


def _cloud_spacing(lon, lat):
    """The same of cells along one dimension, which have no neighbours: the median distance to the nearest."""
    from scipy.spatial import cKDTree

    lon, lat = np.radians(lon), np.radians(lat)
    points = np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    points = points[np.isfinite(points).all(axis=1)]
    away = cKDTree(points).query(points[:: max(1, len(points) // 5000)], k=2)[0][:, 1]
    return float(np.degrees(np.median(away)))


def spacing(side, lonlat):
    """How far apart the cells of a side's grid are, in degrees (lonlat: as extent.lonlat gives them)."""
    lon, lat = lonlat
    if side.about.get("cells"):
        return _cloud_spacing(lon, lat)
    if lon.ndim == 1:
        lon, lat = np.meshgrid(lon, lat)
    return _spacing(lon, lat)


def _placed(side):
    """Raises ValueError, in words for the user, if a side's cells have no longitudes and latitudes."""
    about = side.about
    if about.get("mesh"):
        if side.mesh.cartesian:
            raise ValueError(f"{side.label}'s mesh is in metres, with no longitudes and latitudes, so it cannot be compared.")
    elif about["lon"] is None or about["lat"] is None:
        raise ValueError(f"{side.label}'s grid has no longitudes and latitudes, so it cannot be compared.")


def _same_mesh(one, two):
    return all(
        a.shape == b.shape and np.allclose(a, b, atol=1e-6)
        for a, b in ((one.x, two.x), (one.y, two.y), (one.triangles, two.triangles))
    )


class _Difference(NamedTuple):
    """A difference worked out: the nctoolkit dataset, the mesh it is on (None: a grid), and how it was, in words."""

    ds: object
    mesh: object
    note: str


def _regridded(moved, onto, method, coarser=False):
    """How a side was put on another's grid, in words."""
    which = ", the coarser of the two," if coarser else ""
    return f"{moved.label} is regridded to {onto.label}'s grid{which} by {method}."


def _subtract(one, two, convert):
    """The _Difference of two sides (see difference)."""
    fields = [field(one), field(two)]
    if convert.changes:
        if convert.multiplier != 1:
            fields[1].multiply(convert.multiplier)
        if convert.adder != 0:
            fields[1].add(convert.adder)
        fields[1].run()
    meshes = [one.mesh, two.mesh]
    sides = [one, two]
    mesh, note = None, ""
    if meshes[0] is not None and meshes[1] is not None:
        if not _same_mesh(*meshes) or one.about["mesh"] != two.about["mesh"]:
            raise ValueError("The two simulations are on different FVCOM meshes, so their difference cannot be mapped.")
        mesh = meshes[0]
    else:
        with netcdf_lock.LOCK:
            places = [None if at is not None else extent.lonlat(ds.to_xarray()) for ds, at in zip(fields, meshes)]
        if any(place is None and at is None for place, at in zip(places, meshes)):
            raise ValueError("The two grids have no longitudes and latitudes to compare them by.")
        if meshes[0] is not None or meshes[1] is not None:
            moved = 0 if meshes[0] is not None else 1
            target = fields[1 - moved]
            sim_unify.crop_to(target, grid_align._mesh_box({"mesh": meshes[moved]}))
            grid = target.copy()
            grid.run()
            with netcdf_lock.LOCK:
                fields[moved] = grid_align._fvcom_on_a_grid(
                    fields[moved], meshes[moved], lambda ds: ds.regrid(grid, method=grid_align.FVCOM_METHOD)
                )
            fields[moved].rename({grid_align.NAME: NAME})
            note = _regridded(sides[moved], sides[1 - moved], "the nearest node")
        elif not sim_unify.same_lonlat(*places):
            sizes = [spacing(side, place) for side, place in zip(sides, places)]
            # the finer is moved to the coarser
            moved = 1 if not sizes[0] < sizes[1] else 0
            target = fields[1 - moved]
            with netcdf_lock.LOCK:
                found = extent.valid_lonlat(target.to_xarray(), NAME)
            sim_unify.crop_to(fields[moved], None if found is None else sim_unify.padded_box(*found))
            # CDO regrids cells along one dimension by the nearest only
            method = "nn" if sides[moved].about.get("cells") else sim_unify.DEFAULT_METHOD
            surface.finite_missing(fields[moved])
            fields[moved].regrid(target, method=method)
            note = _regridded(
                sides[moved], sides[1 - moved], "the nearest cell" if method == "nn" else "bilinear interpolation",
                coarser=sizes[1 - moved] > sizes[moved] and not np.isclose(*sizes, rtol=1e-3),
            )
    if note:
        note += f" The difference is then {one.label} minus {two.label}. The maps of each simulation are on their own grids."
    out = fields[0]
    out.run()
    fields[1].run()
    out.subtract(fields[1])
    # what follows needs a finite missing value too: a spatial mean is nan without one
    surface.finite_missing(out)
    out.run()
    return _Difference(out, mesh, note)


class Difference:
    """One simulation's map less another's: data, its slice (a loaded DataArray), with the about and mesh that draw it
    (see viewer_plots.draw_map), and note, how it was worked out in words. The file it was written to is path."""

    def __init__(self, path, about, mesh, note):
        self.path = path
        self.mesh = mesh
        self.note = note
        self._gridded = None
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as ds:
            data = sim_unify.field_variable(ds, NAME).load()
            for key in ("lon", "lat"):
                if about is None and key in ds.variables and key not in data.coords:
                    data = data.assign_coords({key: ds[key].load()})
        if about is None:
            # (the time and the level are both one)
            horizontal = viewer_catalogue.describe_variables(data.to_dataset(name=NAME), None)[NAME]["horizontal"]
            data = data.isel({dim: 0 for dim in data.dims if dim not in horizontal}, drop=True)
            about = viewer_catalogue.describe_variables(data.to_dataset(name=NAME), None)[NAME]
        else:
            data = xr.DataArray(np.asarray(data.values).reshape(-1), dims=about["horizontal"], name=NAME)
        self.data, self.about = data, about

    def _on_a_grid(self):
        """The file, or for a mesh, whose nodes have no areas, one of the difference on a longitude-latitude grid over
        it."""
        if self.mesh is None:
            return self.path
        if self._gridded is None:
            lon, lat = [float(self.mesh.x.min()), float(self.mesh.x.max())], [float(self.mesh.y.min()), float(self.mesh.y.max())]
            step = max(lon[1] - lon[0], lat[1] - lat[0]) / MESH_SIDE
            ds = grid_align.fvcom_field(self.mesh, self.data)
            with netcdf_lock.LOCK:
                ds = grid_align._fvcom_on_a_grid(
                    ds, self.mesh, lambda one: one.to_latlon(lon=lon, lat=lat, res=[step, step], method=grid_align.FVCOM_METHOD)
                )
            ds.rename({grid_align.NAME: NAME})
            surface.finite_missing(ds)
            path = self.path + ".grid.nc"
            ds.to_nc(path, zip=False, overwrite=True)
            self._gridded = path
        return self._gridded

    def statistics(self, box=None):
        """{"mean", "rmsd"} of the difference, weighted by the cells' areas, in box (west, east, south, north; None:
        everywhere), or None if there is no value there. West can be more than east less 360, or either past 180."""
        with _working, warnings.catch_warnings(record=True):
            path = self._on_a_grid()
            ds = nc.open_data(path, checks=False)
            if box is not None:
                west, east, south, north = (float(value) for value in box)
                if east - west >= 360:
                    west, east = -180, 180
                south, north = max(south, -90), min(north, 90)
                ds.cdo_command(f"sellonlatbox,{west},{east},{south},{north}")
            try:
                ds.run()
                with netcdf_lock.LOCK:
                    values = np.asarray(sim_unify.field_variable(ds.to_xarray(), NAME).values, dtype="float64")
            except Exception:  # noqa: BLE001 - CDO finds no cell in the box
                return None
            if not np.isfinite(values).any():
                return None
            squared = ds.copy()
            squared.cdo_command("sqr")
            squared.run()
            mean, square = (
                float(np.ravel(analysis_series.robust_spatial_mean(one, NAME, 1)[0])[0]) for one in (ds, squared)
            )
        return {"mean": mean, "rmsd": float(np.sqrt(square))}


# nctoolkit's work here is done one piece at a time: each starts CDO, and its session's files are shared
_working = threading.RLock()


class Differences:
    """The differences worked out last, each in a file of a folder of its own, which close() removes."""

    def __init__(self):
        self._lock = threading.Lock()
        self._folder = None
        self._made = 0
        self._kept = OrderedDict()

    def get(self, one, two):
        """The Difference one - two (two Sides), in one's units. Raises ValueError, in words for the user, if there can
        be none."""
        for side in (one, two):
            _placed(side)
        convert = conversion(one.about["units"], two.about, two.label)
        if not convert.possible:
            raise ValueError(convert.note)
        key = (one.key(), two.key(), convert.multiplier, convert.adder)
        with _working:
            with self._lock:
                if key in self._kept:
                    self._kept.move_to_end(key)
                    return self._kept[key]
                if self._folder is None:
                    self._folder = tempfile.TemporaryDirectory(prefix="oceanval-difference-")
                self._made += 1
                path = os.path.join(self._folder.name, f"{self._made}.nc")
            netcdf_lock.silence_hdf5()
            try:
                with warnings.catch_warnings(record=True):
                    found = _subtract(one, two, convert)
                    found.ds.to_nc(path, zip=False, overwrite=True)
            except ValueError:
                raise
            except Exception as error:  # noqa: BLE001 - CDO's, said to the user
                raise ValueError(f"The difference could not be worked out: {error}") from None
            made = Difference(path, one.about if found.mesh is not None else None, found.mesh, found.note)
            with self._lock:
                self._kept[key] = made
                while len(self._kept) > KEPT:
                    _, old = self._kept.popitem(last=False)
                    for gone in (old.path, old._gridded):
                        if gone is not None and os.path.exists(gone):
                            os.remove(gone)
        return made

    def statistics(self, one, two, box=None):
        """Difference.statistics of the Difference one - two, whose file is not removed for later ones meanwhile."""
        with _working:
            return self.get(one, two).statistics(box)

    def close(self):
        with _working, self._lock:
            self._kept.clear()
            folder, self._folder = self._folder, None
        if folder is not None:
            folder.cleanup()
