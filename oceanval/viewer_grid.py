"""Grids the viewer cannot draw as they are, drawn on a regular longitude-latitude
grid instead: an unstructured grid (ICON's or FESOM's cells along one dimension,
with a longitude and latitude each) and a curvilinear one (a rotated regional
grid, or a global ocean one, with a seam, where the longitudes jump by 360
degrees, and the north fold of a tripolar one, where two rows of cells are in
the same places, as the native grids of the CMIP6 ocean models are). A quadmesh
of these has a line round each cell, and is pulled out of shape by a seam or fold.

Each pixel of the image takes the value of the cell whose centre is nearest
(on the sphere, so the seam and the fold do not matter), if it is near enough
to be in that cell: within its radius, times RADIUS_FACTOR (half the diagonal
of a square cell is 0.71 of its side). A curvilinear grid's cell's radius is
the distance to the farthest of its neighbours along the rows and columns; an
unstructured grid's, the distance to its fourth nearest other cell. Cells with
no longitude or latitude, or piled up at one place (NEMO puts the cells of the
land processors it leaves out at one point; more than the two cells of a north
fold or a repeated column), are left out. A pixel whose cell has no value
takes the next nearest cell it is in that has one (OWNERS are looked at), on
a grid folded over itself only (has_folds: a ROMS grid's lines crossing),
which can put land cells over sea cells. Where that is much of the grid (layered:
a ROMS grid squashed over land, layers of its land cells lying over its sea) only the cells with values are placed, as if
there were no others (of_values). A pixel in no cell, though it has a cell's centre in it or is a hole between
pixels that are in one, takes its nearest (_fill). Which cell each pixel takes is worked out once for a grid (Raster) and
kept (raster_for), so each map after the first costs one take. The cells'
corners (CMIP's vertices) are not needed.
"""

import hashlib
import threading
import warnings
from collections import OrderedDict

import numpy as np

# the longest side of the image, in pixels (a quarter of a degree, round the globe)
MAX_SIDE = 1440
# the pixels are about this fraction of the cells' narrowest side (the median of the nearest neighbours)
PIXEL_FACTOR = 0.5
# a pixel is in its nearest cell if within this times the distance from that cell to its 4th nearest
RADIUS_FACTOR = 0.75
# how many of a cell's nearest others are looked at for its radius (piled-up cells are skipped)
NEIGHBOURS = 8
# a pixel's cells looked at, nearest first: the first with a value that the pixel is in gives it its value
OWNERS = 16
# a grid with more than this share of its cells turned over is layered over itself (a tripolar grid's fold is under 0.003)
LAYERED = 0.02
# rasters kept, for the grids drawn last
KEPT = 4
_kept = OrderedDict()
# held to look in what is kept (see kept_for)
_lock = threading.Lock()


def _xyz(lon, lat):
    lon, lat = np.radians(lon), np.radians(lat)
    return np.column_stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])


def _wrap(lon):
    """lon in [-180, 180)."""
    return (np.asarray(lon, dtype="float64") + 180) % 360 - 180


def has_seam(lon):
    """Whether neighbouring cells of a 2-D longitude are more than 180 degrees
    apart (the seam of a global grid, or a regional one across the dateline)."""
    lon = _wrap(lon)
    if lon.ndim != 2:
        return False
    with np.errstate(invalid="ignore"):
        return bool(
            (np.abs(np.diff(lon, axis=0)) > 180).any() or (np.abs(np.diff(lon, axis=1)) > 180).any()
        )


def fold_share(lon, lat):
    """The share of the cells of a 2-D grid that are turned over: the
    quadrilateral of four neighbouring centres goes round the other way from
    most (a ROMS grid's lines crossing over land), which a quadmesh draws as
    spikes across the map."""
    lon, lat = np.asarray(lon, dtype="float64"), np.asarray(lat, dtype="float64")
    if lon.ndim != 2 or min(lon.shape) < 2:
        return 0.0
    # longitudes as steps from a neighbour, so a seam is no fold
    along = _wrap(lon[:-1, 1:] - lon[:-1, :-1]), lat[:-1, 1:] - lat[:-1, :-1]
    across = _wrap(lon[1:, :-1] - lon[:-1, :-1]), lat[1:, :-1] - lat[:-1, :-1]
    with np.errstate(invalid="ignore"):
        turn = along[0] * across[1] - along[1] * across[0]
        turn = turn[np.isfinite(turn) & (turn != 0)]
    if not turn.size:
        return 0.0
    return float(min((turn > 0).sum(), (turn < 0).sum()) / turn.size)


def has_folds(lon, lat):
    """Whether any cells of a 2-D grid are turned over (fold_share)."""
    return fold_share(lon, lat) > 0


def _grid_radius(xyz):
    """For each cell of a curvilinear grid (xyz: (ny, nx, 3), NaN where a cell
    is left out), the farthest and the nearest of its neighbours along the
    grid's rows and columns (chords on the unit sphere), 0 if it has none."""
    distances = []
    for axis in (0, 1):
        step = np.linalg.norm(np.diff(xyz, axis=axis), axis=-1)
        pad = [(0, 0), (0, 0)]
        pad[axis] = (1, 0)
        distances.append(np.pad(step, pad, constant_values=np.nan))
        pad[axis] = (0, 1)
        distances.append(np.pad(step, pad, constant_values=np.nan))
    distances = np.stack(distances)
    # a cell in the same place as its neighbour (a repeated column) is no measure of its size
    distances[distances <= 1e-7] = np.nan
    with np.errstate(invalid="ignore"), warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        radius = np.nanmax(distances, axis=0)
        nearest = np.nanmin(distances, axis=0)
    return np.nan_to_num(radius, nan=0.0), np.nan_to_num(nearest, nan=0.0)


def _cloud_radius(tree, points):
    """For each of the cells at points (an unstructured grid's, (n, 3) on the
    unit sphere, whose cKDTree is tree), the chord to its 4th nearest other
    cell (or the farthest of those looked at), and to its nearest."""
    k = min(NEIGHBOURS, len(points))
    distances, _ = tree.query(points, k=k, workers=-1)
    apart = np.where(distances > 1e-7, distances, np.nan)
    counted = np.sum(np.isfinite(apart), axis=1)
    apart.sort(axis=1)
    which = np.clip(np.minimum(counted, 4) - 1, 0, None)
    radius = np.where(counted > 0, apart[np.arange(len(apart)), which], 0.0)
    return radius, np.where(counted > 0, apart[:, 0], 0.0)


def _degrees(chord):
    return np.degrees(2 * np.arcsin(np.clip(chord / 2, 0, 1)))


class Raster:
    """For the cells at lon, lat (arrays of one shape: a curvilinear grid's 2-D
    ones, an unstructured grid's 1-D ones, or the 3-D ones of a grid in tiles, whose
    cells are taken as an unstructured grid's are), a regular longitude-latitude
    grid (x_axis, y_axis: the pixels' centres) over them, at most max_side
    pixels on its longest side, and for each pixel the cell it is in, if any."""

    def __init__(self, lon, lat, max_side=MAX_SIDE):
        lon = np.asarray(lon, dtype="float64")
        lat = np.asarray(lat, dtype="float64")
        self.cells = lon.size
        self.grid_shape = lon.shape
        usable = np.isfinite(lon) & np.isfinite(lat) & (np.abs(lat) <= 90)
        # cells piled up in one place (more than the two of a fold or a grid's repeated columns): fill values
        rounded = np.where(usable, np.round(_wrap(lon), 5) + 1j * np.round(lat, 5), np.nan)
        _, where, counts = np.unique(rounded.ravel(), return_inverse=True, return_counts=True)
        piled = usable & (counts[where] > 2).reshape(lon.shape)
        # not shown, whatever their values: a model's filler (CESM's land processors at -1, -1 have tos -1)
        self.piled = piled.ravel()
        usable &= ~piled
        xyz = np.full(lon.shape + (3,), np.nan)
        xyz[usable] = _xyz(lon[usable], lat[usable])
        tree = None
        if lon.ndim == 2:
            radius, nearest = _grid_radius(xyz)
        else:
            radius, nearest = np.zeros(lon.shape), np.zeros(lon.shape)
            if usable.sum() >= 2:
                from scipy.spatial import cKDTree

                tree = cKDTree(xyz[usable])
                radius[usable], nearest[usable] = _cloud_radius(tree, xyz[usable])
        # the two cells in one place (across a fold) are as big as the bigger: the nearest of them is either
        group = where.reshape(lon.shape)[usable]
        largest = np.zeros(counts.size)
        np.maximum.at(largest, group, radius[usable])
        radius[usable] = largest[group]
        keep = (usable & (radius > 0)).ravel()
        if keep.sum() < 2:
            raise ValueError("The grid's longitudes and latitudes place too few cells.")
        placed = np.flatnonzero(keep)
        points, radius = xyz.reshape(-1, 3)[keep], radius.ravel()[keep]
        lon, lat = lon.ravel(), lat.ravel()
        self.kept = placed
        # the cells' size (the farthest neighbour), for the margin; their narrowest side (the nearest), for the
        # pixels, so a cell narrow one way (near a pole) still has a pixel of its own, MAX_SIDE allowing
        self.spacing = float(_degrees(np.median(radius)))
        narrowest = nearest.ravel()[keep]
        self.narrowest = float(_degrees(np.median(narrowest[narrowest > 0]))) if (narrowest > 0).any() else self.spacing
        radius = radius * RADIUS_FACTOR

        lons, lats = _wrap(lon[self.kept]), lat[self.kept]
        # longitudes from -180 or from 0, whichever covers the cells in less (a grid across the dateline),
        # -180 unless 0 saves more than a cell
        shifted = lons % 360
        if np.ptp(shifted) < np.ptp(lons) - self.spacing:
            lons = shifted
        pad = self.spacing / 2
        x0, x1 = float(lons.min()) - pad, float(lons.max()) + pad
        y0, y1 = max(float(lats.min()) - pad, -90.0), min(float(lats.max()) + pad, 90.0)
        if x1 - x0 > 360 - self.spacing:
            # round the globe
            x0, x1 = (-180.0, 180.0) if lons.min() < 0 else (0.0, 360.0)
        step = max(self.narrowest * PIXEL_FACTOR, max(x1 - x0, y1 - y0) / max_side)
        nx, ny = max(2, int(np.ceil((x1 - x0) / step))), max(2, int(np.ceil((y1 - y0) / step)))
        self.shape = (ny, nx)
        self.step = step
        self.x_axis = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx
        self.y_axis = y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny

        # only a grid folded over itself looks past a pixel's nearest cell: elsewhere a coast's sea would spread
        # into its land cells
        folded = fold_share(lon.reshape(self.grid_shape), lat.reshape(self.grid_shape))
        self.layered = folded > LAYERED
        self.pixels, owners = self._place(
            points, radius, lons, lats, OWNERS if folded and not self.layered else 1,
            tree if tree is not None and tree.n == len(points) else None,
        )
        # for each pixel, the cells it is in, nearest first (-1: no more); the first is its own cell
        owners = np.where(owners >= 0, self.kept[owners], -1).astype("int32" if self.cells < 2**31 else "int64")
        # no more columns than the most cells a pixel is in
        self.candidates = owners[:, : max(1, int((owners >= 0).sum(axis=1).max()))]
        self.owners = self.candidates[:, 0]
        self._of_values = None
        if self.layered:
            self._xyz, self._places = xyz, (lons, lats)

    def _place(self, points, radius, lons, lats, k=1, tree=None):
        """(pixels, cells): the pixels (of the flattened image) in some cell of those at points (on the unit sphere, and
        at lons, lats as the map has them), a pixel being in one within its radius, and which of the points they are in: up
        to k of them, nearest first, then -1."""
        from scipy.spatial import cKDTree

        tree = cKDTree(points) if tree is None else tree
        px, py = np.meshgrid(self.x_axis, self.y_axis)
        k = min(k, len(points))
        # pixels farther than any cell's radius from every cell are in none: the search stops there (without the
        # bound, a pixel far from a dense mesh, on land, searches most of the tree)
        distance, nearest = tree.query(
            _xyz(px.ravel(), py.ravel()), k=k, workers=-1, distance_upper_bound=float(radius.max()) * (1 + 1e-9)
        )
        distance, nearest = distance.reshape(-1, k), nearest.reshape(-1, k)
        found = nearest < len(points)
        inside = np.zeros(found.shape, dtype=bool)
        inside[found] = distance[found] <= radius[nearest[found]]
        self._fill(inside, distance, nearest, radius, lons, lats)
        pixels = np.flatnonzero(inside.any(axis=1))
        cells = np.where(inside, nearest, -1)[pixels]
        # each pixel's cells in order, those it is in first
        order = np.argsort(cells < 0, axis=1, kind="stable")
        return pixels, np.take_along_axis(cells, order, axis=1)

    def _fill(self, inside, distance, nearest, radius, lons, lats):
        """Puts in their nearest cell (in inside and nearest, (pixels, cells looked at)) the pixels that are in none
        by the cells' radii, but have the centre of one in them (cells far smaller than the pixels, or long and thin, as
        a coastal mesh's are along a channel), or are a hole between four that are in one, not farther from the
        nearest than its own neighbours are (a mesh whose cells change in size)."""
        ny, nx = self.shape
        blank = ~inside.any(axis=1)
        column, row = (
            np.clip(((values - axis[0]) / (axis[-1] - axis[0]) * (len(axis) - 1) + 0.5).astype("int64"), 0, len(axis) - 1)
            for values, axis in ((lons, self.x_axis), (lats, self.y_axis))
        )
        within = np.full(ny * nx, -1, dtype="int64")
        within[row * nx + column] = np.arange(len(radius))
        held = np.flatnonzero(blank & (within >= 0))
        # (one farther than any cell's radius from its nearest has none found)
        nearest[held, 0] = np.where(nearest[held, 0] < len(radius), nearest[held, 0], within[held])
        inside[held, 0] = True
        covered = np.pad(inside.any(axis=1).reshape(ny, nx), 1)
        hole = covered[1:-1, :-2] & covered[1:-1, 2:] & covered[:-2, 1:-1] & covered[2:, 1:-1] & ~covered[1:-1, 1:-1]
        hole = np.flatnonzero(hole.ravel() & (nearest[:, 0] < len(radius)))
        inside[hole, 0] = distance[hole, 0] <= radius[nearest[hole, 0]] / RADIUS_FACTOR

    def of_values(self, valued):
        """(pixels, cells) of a layered grid's cells that have a value (valued: whether each has): the pixels in one of
        them, and which. Kept for the cells asked about last, as they are the same at every time."""
        key = hashlib.sha1(np.packbits(valued)).hexdigest()
        kept = self._of_values
        if kept is None or kept[0] != key:
            some = valued[self.kept]
            if not some.any():
                return np.zeros(0, dtype="int64"), np.zeros(0, dtype="int64")
            xyz = np.where(valued.reshape(self.grid_shape)[..., None], self._xyz, np.nan)
            # a cell's size is by its neighbours with values: those squashed over land are far off, or in the same place
            radius = _grid_radius(xyz)[0].ravel()[self.kept[some]]
            if (radius > 0).any():
                radius = np.where(radius > 0, radius, np.median(radius[radius > 0]))
            pixels, cells = self._place(
                xyz.reshape(-1, 3)[self.kept[some]], radius * RADIUS_FACTOR, *(place[some] for place in self._places)
            )
            kept = self._of_values = (key, pixels, self.kept[some][cells[:, 0]])
        return kept[1:]

    def image(self, values):
        """The values of the cells (of the grid's shape, or flattened) as a
        (ny, nx) float64 array: NaN where no cell is, or where its value is
        missing. A pixel whose cell's value is missing takes that of the next
        nearest cell it is in that has one (a grid folded over itself puts
        land cells over sea cells, which they would hide)."""
        values = np.asarray(values, dtype="float64").ravel()
        if values.size != self.cells:
            raise ValueError("The values are not of the grid they are drawn on.")
        if self.layered:
            pixels, cells = self.of_values(np.isfinite(values))
            out = np.full(self.shape[0] * self.shape[1], np.nan)
            out[pixels] = values[cells]
            return out.reshape(self.shape)
        taken = values[self.owners]
        for column in range(1, self.candidates.shape[1]):
            missing = ~np.isfinite(taken)
            if not missing.any():
                break
            cells = self.candidates[missing, column]
            taken[missing] = np.where(cells >= 0, values[np.maximum(cells, 0)], np.nan)
        out = np.full(self.shape[0] * self.shape[1], np.nan)
        out[self.pixels] = taken
        return out.reshape(self.shape)

    def placed_share(self, values):
        """The share of the cells with values that the image shows (some, at
        least, of its pixels), cells piled up in one place left out."""
        values = np.asarray(values, dtype="float64").ravel()
        valued = np.isfinite(values) & ~self.piled
        if not valued.any():
            return 1.0
        shown = np.zeros(values.size, dtype=bool)
        shown[self.kept] = True
        return float((shown & valued).sum() / valued.sum())


def kept_for(kept, make, x, y):
    """make(x, y) for the grid at x, y, made the first time and put in kept (an OrderedDict of this make's own), which has
    that of the KEPT grids asked for last."""
    x, y = (np.ascontiguousarray(values, dtype="float64") for values in (x, y))
    key = (x.shape, hashlib.sha1(x).hexdigest(), hashlib.sha1(y).hexdigest())
    with _lock:
        found = kept.pop(key, None)
    if found is None:
        # (not holding the lock, as it can take a while)
        found = make(x, y)
    with _lock:
        kept[key] = found
        while len(kept) > KEPT:
            kept.popitem(last=False)
    return found


def raster_for(lon, lat):
    """The Raster of the grid at lon, lat, made the first time and kept."""
    return kept_for(_kept, Raster, lon, lat)
