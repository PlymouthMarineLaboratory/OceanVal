"""FVCOM output in the viewer: an unstructured mesh of triangles, with values on its nodes
(node) or on its elements (nele), the triangles' nodes in nv (three, nele,
1-based), and sigma layers (siglay, siglev) as the vertical.

Which output is FVCOM's is told as oceanval.fvcom.has_mesh tells
it: the mesh's dimensions and nv.

The plotting uses pyfvcom2's approach
(https://github.com/PlymouthMarineLaboratory/pyfvcom2, plotting/plot.py,
FVCOMPlotter): the triangles are nv transposed, less 1 (its
Triangulation(x, y, nv.T - 1)), on the nodes' longitudes and latitudes, and
a field is coloured over them as its tripcolor colours it: a value on the
nodes shaded linearly across each triangle, a value on the elements filling
its triangle. As Bokeh cannot draw a mesh of many triangles quickly, that is
done here onto a regular grid (Raster) and drawn as an image, pixels outside
the mesh missing. Which triangle each pixel
is in, and its weights, are worked out once for a mesh, so each map after
the first costs one weighted sum. Only numpy is needed.

A sigma layer is a share of the depth of the water, so it is at a depth of its
own at each place: Layers has the shares, and the bathymetry, which with the
sea surface height (zeta) give the depths at one node or element.
"""

from typing import NamedTuple

import numpy as np

# the variables that describe the mesh rather than the ocean, which are not mapped
MESH_VARIABLES = {
    "nv", "nbe", "nbve", "nbsn", "ntve", "ntsn", "partition", "lon", "lat", "lonc", "latc",
    "x", "y", "xc", "yc", "siglay", "siglev", "siglay_center", "siglev_center", "Itime", "Itime2",
    "Times", "time", "iint", "a1u", "a2u", "aw0", "awx", "awy", "art1", "art2",
}

# the longest side of a map's image, in pixels
MAX_SIDE = 1000
# triangle-pixel pairs looked at at once, as the raster is made
PAIRS_AT_ONCE = 4_000_000
# the layers of a mesh are kept in memory up to this many bytes, else those of a place are read when it is asked for
LAYERS_MOST = 64 * 2**20


def looks_like_fvcom(ds):
    """Whether an open dataset (xarray, netCDF4 or anything with .dims and
    .variables) is raw FVCOM output: the unstructured mesh, which output
    that has been regridded no longer has (create_recipes' rule)."""
    from oceanval.fvcom import has_mesh

    dims = ds.dimensions if hasattr(ds, "dimensions") else ds.dims
    return has_mesh(dims, ds.variables)


def mesh_location(dims):
    """"node" or "nele", whichever of the mesh's dimensions dims has, or None."""
    return "node" if "node" in dims else "nele" if "nele" in dims else None


def _array(handle, name):
    variable = handle.variables[name]
    variable.set_auto_maskandscale(True)
    return np.ma.filled(np.ma.asarray(variable[:]).astype("float64"), np.nan)


class Column(NamedTuple):
    """The layers (or their edges) at one place: how far down the water each is, from 0 at the surface to 1 at the
    bottom; the depth of the undisturbed water (h), in m; and the nodes whose zeta, averaged, is the sea surface there."""

    shares: np.ndarray
    h: float
    nodes: list

    # (of ROMS's levels too, see viewer_roms.Column: why there are no depths there, and whether zeta is missing there)
    failed = None
    still = False

    @property
    def beside(self):
        """What is read with the values, for the sea surface at their times (see viewer_point_read)."""
        return {"name": "zeta", "axes": ["t", self.nodes]}

    def load(self):
        """(it has been read, with the mesh)"""

    def water(self, surface):
        """The mean depth of the water over some times, for zeta at each of the nodes then (times by nodes, NaN: missing, which
        is taken as 0), or None if there is none. A layer is always the same share of it, so its mean depth is that share of
        this."""
        water = self.h + np.where(np.isfinite(surface), surface, 0.0).mean(axis=1)
        water = water[water > 0]
        return float(water.mean()) if len(water) else None

    def depths(self, water):
        """The depth of each below the sea surface, in m, where the water is so deep."""
        return self.shares * water

    def rest(self):
        """The depth of each where the sea is at rest, in m."""
        return self.depths(self.h)


class Layers:
    """Where the sigma layers of an FVCOM file are. The middle of a layer is siglay, and its edges are siglev, both
    shares of the depth of the water, h + zeta. They can differ from place to place."""

    # the variables they are told by: those ending in _center are the elements' own, which not every file has
    NAMES = ("siglay", "siglev", "h", "siglay_center", "siglev_center", "h_center")

    def __init__(self, path, handle):
        self.path = path
        self._kept, self._left = {}, set()
        for name in self.NAMES:
            variable = handle.variables.get(name)
            if variable is None:
                continue
            if int(np.prod(variable.shape)) * 4 > LAYERS_MOST:
                self._left.add(name)
                continue
            variable.set_auto_maskandscale(False)
            self._kept[name] = np.asarray(variable[:], dtype="float32")

    def _at(self, name, places):
        """A variable at some nodes or elements, averaged over them, or None if the file has none."""
        values = self._kept.get(name)
        if values is None and name in self._left:
            import netCDF4

            from oceanval.netcdf_lock import LOCK

            with LOCK, netCDF4.Dataset(self.path) as handle:
                variable = handle.variables[name]
                variable.set_auto_maskandscale(False)
                return np.mean([np.asarray(variable[..., place], dtype="float64") for place in places], axis=0)
        if values is None:
            return None
        # (a sigma that is the same everywhere can be written once)
        if values.ndim == 1 and not name.startswith("h"):
            return values.astype("float64")
        return values[..., places].astype("float64").mean(axis=-1)

    def column(self, vertical, location, place, corners):
        """The Column of vertical ("siglay" or "siglev") at a place, the number of a node or an element (location:
        "node" or "nele"), or None if the file does not say. corners: the nodes of an element."""
        nodes = [int(place)] if location == "node" else sorted(int(node) for node in corners)

        def found(name):
            own = self._at(f"{name}_center", [int(place)]) if location == "nele" else None
            return self._at(name, nodes) if own is None else own

        h, shares = found("h"), found(vertical)
        if shares is None and vertical == "siglay":
            edges = found("siglev")
            shares = None if edges is None else (edges[1:] + edges[:-1]) / 2
        if h is None or shares is None or not np.isfinite(h) or not np.isfinite(shares).all():
            return None
        # (they are written below 0, from the surface down)
        shares = np.abs(shares)
        return Column(shares, float(h), nodes) if (np.diff(shares) > 0).all() and shares[-1] <= 1.001 else None


class Mesh:
    """The mesh of an FVCOM file: where its nodes are (x, y: longitude and
    latitude, or metres when the file has no longitudes), its triangles
    (nele, 3), 0-based, and its Layers (None if they were not read)."""

    def __init__(self, x, y, triangles, cartesian=False, layers=None):
        self.x = np.asarray(x, dtype="float64")
        self.y = np.asarray(y, dtype="float64")
        self.triangles = np.asarray(triangles, dtype="int64")
        self.cartesian = cartesian
        self.layers = layers
        self._raster = None

    @classmethod
    def read(cls, path):
        """The mesh of the FVCOM file at path. The caller holds
        oceanval.netcdf_lock.LOCK."""
        import netCDF4

        with netCDF4.Dataset(path) as handle:
            nv = np.asarray(handle.variables["nv"][:]).astype("int64")
            lon = _array(handle, "lon") if "lon" in handle.variables else None
            lat = _array(handle, "lat") if "lat" in handle.variables else None
            cartesian = lon is None or lat is None or not (np.nanmax(np.abs(lon)) > 0 or np.nanmax(np.abs(lat)) > 0)
            if cartesian:
                if "x" not in handle.variables or "y" not in handle.variables:
                    raise ValueError("The FVCOM mesh has neither longitudes and latitudes nor x and y.")
                x, y = _array(handle, "x"), _array(handle, "y")
            else:
                x, y = np.where(lon > 180, lon - 360, lon), lat
            layers = Layers(path, handle)
        # nv is (three, nele) and counts from 1
        triangles = (nv.T if nv.shape[0] == 3 else nv) - 1
        return cls(x, y, triangles, cartesian, layers)

    def column(self, vertical, location, place):
        """The Column of the layers at a node or an element (see Layers.column), or None."""
        if self.layers is None:
            return None
        return self.layers.column(vertical, location, place, self.triangles[place] if location == "nele" else ())

    @property
    def nodes(self):
        return len(self.x)

    @property
    def elements(self):
        return len(self.triangles)

    def raster(self):
        """The Raster of this mesh (made the first time it is asked for)."""
        if self._raster is None:
            self._raster = Raster(self)
        return self._raster


class Raster:
    """A regular grid over a mesh, at most MAX_SIDE pixels on its longest
    side, and for each pixel inside the mesh the triangle it is in and the
    weights of the triangle's three nodes there (barycentric coordinates)."""

    def __init__(self, mesh, max_side=MAX_SIDE):
        self.mesh = mesh
        x, y, triangles = mesh.x, mesh.y, mesh.triangles
        used = np.unique(triangles)
        x0, x1 = float(np.nanmin(x[used])), float(np.nanmax(x[used]))
        y0, y1 = float(np.nanmin(y[used])), float(np.nanmax(y[used]))
        width, height = max(x1 - x0, 1e-12), max(y1 - y0, 1e-12)
        if not mesh.cartesian:
            # a degree of longitude is shorter than one of latitude
            width *= max(np.cos(np.radians((y0 + y1) / 2)), 0.05)
        if width >= height:
            nx, ny = max_side, max(2, round(max_side * height / width))
        else:
            nx, ny = max(2, round(max_side * width / height)), max_side
        self.shape = (ny, nx)
        dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
        # the centres of the pixels
        self.x_axis = x0 + (np.arange(nx) + 0.5) * dx
        self.y_axis = y0 + (np.arange(ny) + 0.5) * dy

        corners_x, corners_y = x[triangles], y[triangles]
        # the pixels whose centres are in each triangle's bounding box
        i_low = np.ceil((corners_x.min(axis=1) - x0) / dx - 0.5).astype("int64").clip(0, nx - 1)
        i_high = np.floor((corners_x.max(axis=1) - x0) / dx - 0.5).astype("int64").clip(-1, nx - 1)
        j_low = np.ceil((corners_y.min(axis=1) - y0) / dy - 0.5).astype("int64").clip(0, ny - 1)
        j_high = np.floor((corners_y.max(axis=1) - y0) / dy - 0.5).astype("int64").clip(-1, ny - 1)
        widths = np.maximum(i_high - i_low + 1, 0)
        counts = widths * np.maximum(j_high - j_low + 1, 0)
        counts[~np.isfinite(corners_x).all(axis=1) | ~np.isfinite(corners_y).all(axis=1)] = 0

        pixels, owners, weights = [], [], []
        start = 0
        ends = np.cumsum(counts)
        while start < len(triangles):
            # triangles enough for PAIRS_AT_ONCE pairs (at least one)
            done = ends[start - 1] if start else 0
            stop = max(start + 1, int(np.searchsorted(ends, done + PAIRS_AT_ONCE, side="right")))
            chunk = np.arange(start, min(stop, len(triangles)))
            start = chunk[-1] + 1
            chunk = chunk[counts[chunk] > 0]
            if not chunk.size:
                continue
            owner = np.repeat(chunk, counts[chunk])
            offsets = np.repeat(np.cumsum(counts[chunk]) - counts[chunk], counts[chunk])
            k = np.arange(owner.size) - offsets
            ii = i_low[owner] + k % widths[owner]
            jj = j_low[owner] + k // widths[owner]
            px, py = x0 + (ii + 0.5) * dx, y0 + (jj + 0.5) * dy
            ax, ay = corners_x[owner, 0], corners_y[owner, 0]
            bx, by = corners_x[owner, 1], corners_y[owner, 1]
            cx, cy = corners_x[owner, 2], corners_y[owner, 2]
            denominator = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
            with np.errstate(divide="ignore", invalid="ignore"):
                wa = ((by - cy) * (px - cx) + (cx - bx) * (py - cy)) / denominator
                wb = ((cy - ay) * (px - cx) + (ax - cx) * (py - cy)) / denominator
            wc = 1 - wa - wb
            eps = -1e-9
            inside = (denominator != 0) & (wa >= eps) & (wb >= eps) & (wc >= eps)
            pixels.append((jj * nx + ii)[inside])
            owners.append(owner[inside])
            weights.append(np.stack([wa, wb, wc], axis=1)[inside].clip(0, 1))
        pixels = np.concatenate(pixels) if pixels else np.zeros(0, "int64")
        owners = np.concatenate(owners) if owners else np.zeros(0, "int64")
        weights = np.concatenate(weights) if weights else np.zeros((0, 3))
        # a pixel on an edge two triangles share goes to the first
        pixels, first = np.unique(pixels, return_index=True)
        self.pixels = pixels
        self.elements = owners[first]
        self.weights = weights[first]

    def image(self, values, location="node"):
        """The values of the mesh (one for each node, or for each element:
        location) as a (ny, nx) float64 array: NaN outside the mesh, and
        where any of a triangle's nodes is missing."""
        values = np.asarray(values, dtype="float64").ravel()
        out = np.full(self.shape[0] * self.shape[1], np.nan)
        if location == "nele":
            out[self.pixels] = values[self.elements]
        else:
            corners = values[self.mesh.triangles[self.elements]]
            out[self.pixels] = (corners * self.weights).sum(axis=1)
        return out.reshape(self.shape)
