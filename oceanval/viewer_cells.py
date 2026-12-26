"""Which cell of the grid a map shows at a point of it, for the viewer's click
(see oceanval.viewer_point).

Nothing is searched for and nothing is nearest: each kind of map
viewer_plots draws has a class here that undoes how it was drawn, so the cell
found is the one whose colour is under the pointer:

    AxisCells    an image, or a rectilinear mesh: a column and a row, each found
                 along its own axis
    QuadCells    a curvilinear mesh: the quadrilateral drawn that the point is in
    RasterCells  a grid drawn on a regular one (viewer_grid.Raster): the cell the
                 map took the pixel's colour from
    MovedCells   any of the others, on a map drawn 360 degrees from its file's
                 longitudes, all of it or in part (viewer_plots.moved_to)
    MeshCells    an FVCOM mesh (viewer_mesh.Raster): the triangle the pixel is
                 in, or for values on the nodes, which are shaded across it, the
                 one of its corners that weighs most at the pixel

at(x, y), in the map's own coordinates, gives {dimension: index} of the
variable in the file, or None off the grid. centre(cell, lon, lat) is where the
map has the cell, to mark it (lon and lat are its longitude and latitude in the
file, which only RasterCells needs). axes is what the map's own coordinates are:
"lonlat", "metres", or None where they are only the grid's indices. One of these
is kept for each of the maps drawn last, so none holds a grid's coordinates of
its own (QuadCells). Only numpy is needed.
"""

from collections import OrderedDict

import numpy as np

from oceanval.viewer_grid import _wrap, kept_for

# the coordinates of the curvilinear grids drawn last, which every map of a grid shares
_kept = OrderedDict()


def _pixel(axis, value):
    """The pixel along an image's evenly spaced axis (the pixels' centres) that value is in, or None."""
    count = len(axis)
    if count < 2:
        return 0 if count else None
    # as an image is drawn: its outer edges half a pixel past the outer centres, and every pixel as wide
    share = (value - axis[0]) / (axis[-1] - axis[0]) * (count - 1) + 0.5
    return int(share) if 0 <= share < count else None


def _breaks(values, axis=0):
    """The edges of cells centred at values, as HoloViews draws a mesh's: half way between neighbours, and the outer
    ones as far out again."""
    values = np.asarray(values, dtype="float64")
    if values.shape[axis] < 2:
        return np.concatenate([values - 0.5, values + 0.5], axis=axis)
    half = 0.5 * np.diff(values, axis=axis)
    first = np.take(values, [0], axis=axis) - np.take(half, [0], axis=axis)
    last = np.take(values, [-1], axis=axis) + np.take(half, [-1], axis=axis)
    return np.concatenate([first, np.take(values, range(values.shape[axis] - 1), axis=axis) + half, last], axis=axis)


def _between(edges, value):
    """Which of the cells between edges value is in, or None: the last of them, which is drawn on top, where the axis
    turns back on itself (longitudes that go from 180 to -180 part way)."""
    first, second = edges[:-1], edges[1:]
    found = np.flatnonzero((np.minimum(first, second) <= value) & (value <= np.maximum(first, second)))
    return int(found[-1]) if found.size else None


class AxisCells:
    """A map of dims (its rows, its columns) at y_axis and x_axis, the positions drawn: every stride-th of the grid's."""

    def __init__(self, dims, y_axis, x_axis, even=True, stride=1, axes="lonlat"):
        self.dims = tuple(dims)
        self.axes = axes
        self.centres = (np.asarray(y_axis, dtype="float64"), np.asarray(x_axis, dtype="float64"))
        self.stride = stride
        self.edges = None if even else tuple(_breaks(centres) for centres in self.centres)

    def at(self, x, y):
        found = [
            _pixel(centres, value) if self.edges is None else _between(self.edges[number], value)
            for number, (centres, value) in enumerate(zip(self.centres, (y, x)))
        ]
        if None in found:
            return None
        return {dim: index * self.stride for dim, index in zip(self.dims, found)}

    def centre(self, cell, lon=None, lat=None):
        row, column = (cell[dim] // self.stride for dim in self.dims)
        return float(self.centres[1][column]), float(self.centres[0][row])


def _corners(values):
    """The x (or y) of the four corners, in order, of the quadrilaterals that cells centred at values (2-D) are drawn as."""
    edges = _breaks(_breaks(values, axis=1), axis=0)
    return np.stack([edges[:-1, :-1], edges[:-1, 1:], edges[1:, 1:], edges[1:, :-1]])


class QuadCells:
    """A map of a grid at x and y (2-D, on dims, every stride-th cell of the grid's), each cell the quadrilateral
    between its corners."""

    axes = "lonlat"

    def __init__(self, dims, x, y, stride=1):
        self.dims = tuple(dims)
        self.stride = stride
        self.x, self.y = kept_for(_kept, lambda x, y: (x, y), x, y)

    def at(self, x, y):
        xs, ys = _corners(self.x), _corners(self.y)
        rows, columns = np.nonzero(
            (xs.min(axis=0) <= x) & (x <= xs.max(axis=0)) & (ys.min(axis=0) <= y) & (y <= ys.max(axis=0))
        )
        # the last drawn is on top
        for row, column in zip(rows[::-1], columns[::-1]):
            if _inside(xs[:, row, column], ys[:, row, column], x, y):
                return {dim: int(index) * self.stride for dim, index in zip(self.dims, (row, column))}
        return None

    def centre(self, cell, lon=None, lat=None):
        row, column = (cell[dim] // self.stride for dim in self.dims)
        return float(self.x[row, column]), float(self.y[row, column])


def _inside(xs, ys, x, y):
    """Whether a point is in (or on the edge of) the polygon with corners xs, ys."""
    inside = False
    for here in range(len(xs)):
        x0, y0, x1, y1 = xs[here - 1], ys[here - 1], xs[here], ys[here]
        across = (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0)
        if across == 0 and min(x0, x1) <= x <= max(x0, x1) and min(y0, y1) <= y <= max(y0, y1):
            return True
        if (y0 > y) != (y1 > y) and (across > 0) == (y1 > y0):
            inside = not inside
    return inside


class _Pixels:
    """What maps drawn on a raster (viewer_grid's or viewer_mesh's) share."""

    axes = "lonlat"

    def __init__(self, dims, raster):
        self.dims = tuple(dims)
        self.raster = raster

    def _place(self, x, y):
        """The place of a point's pixel in the raster's list of pixels with something in them, or None."""
        row, column = _pixel(self.raster.y_axis, y), _pixel(self.raster.x_axis, x)
        if row is None or column is None:
            return None
        pixel = row * self.raster.shape[1] + column
        place = int(np.searchsorted(self.raster.pixels, pixel))
        return place if place < len(self.raster.pixels) and self.raster.pixels[place] == pixel else None


class RasterCells(_Pixels):
    """A map of values (of the grid's shape, on dims) drawn on a viewer_grid.Raster."""

    def __init__(self, dims, raster, values):
        super().__init__(dims, raster)
        # only on a grid folded over itself does a pixel take a value from a cell other than its nearest: the first of
        # its cells that has one (Raster.image), so which have one is kept
        self.valued = None
        if raster.candidates.shape[1] > 1:
            self.valued = np.packbits(np.isfinite(np.asarray(values, dtype="float64").ravel()))

    def _has_value(self, cell):
        return bool(self.valued[cell >> 3] >> (7 - (cell & 7)) & 1)

    def at(self, x, y):
        place = self._place(x, y)
        if place is None:
            return None
        cells = [int(cell) for cell in self.raster.candidates[place] if cell >= 0]
        found = cells[0]
        if self.valued is not None:
            found = next((cell for cell in cells if self._has_value(cell)), found)
        return {dim: int(index) for dim, index in zip(self.dims, np.unravel_index(found, self.raster.grid_shape))}

    def centre(self, cell, lon=None, lat=None):
        # the longitude as the map has it: -180 to 180, or 0 to 360
        x = float(_wrap(lon))
        low = self.raster.x_axis[0] - (self.raster.x_axis[1] - self.raster.x_axis[0]) / 2
        return (x + 360 if x < low else x), float(lat)


class MeshCells(_Pixels):
    """A map of values on an FVCOM mesh's nodes or elements (dim, "node" or "nele") drawn on its viewer_mesh.Raster."""

    def __init__(self, dim, raster):
        super().__init__((dim,), raster)
        if raster.mesh.cartesian:
            self.axes = "metres"

    def at(self, x, y):
        place = self._place(x, y)
        if place is None:
            return None
        element = int(self.raster.elements[place])
        if self.dims == ("nele",):
            return {"nele": element}
        corner = int(np.argmax(self.raster.weights[place]))
        return {"node": int(self.raster.mesh.triangles[element, corner])}

    def centre(self, cell, lon=None, lat=None):
        mesh = self.raster.mesh
        if "nele" in cell:
            corners = mesh.triangles[cell["nele"]]
            return float(mesh.x[corners].mean()), float(mesh.y[corners].mean())
        return float(mesh.x[cell["node"]]), float(mesh.y[cell["node"]])


class MovedCells:
    """The cells of a map whose longitudes are moved by whole turns to be about the longitude centre, as linked maps are
    so that all are on one map's longitudes: inner is what the cells were before."""

    def __init__(self, inner, centre):
        self.inner = inner
        self.middle = centre
        self.axes = inner.axes
        self.dims = inner.dims

    def at(self, x, y):
        # the longitude the file's own way of having them has: this one, or a turn either way
        for turn in (0, 360, -360, 720, -720):
            cell = self.inner.at(x + turn, y)
            if cell is not None:
                return cell
        return None

    def centre(self, cell, lon=None, lat=None):
        x, y = self.inner.centre(cell, lon, lat)
        return x + 360 * float(np.floor((self.middle + 180 - x) / 360)), y
