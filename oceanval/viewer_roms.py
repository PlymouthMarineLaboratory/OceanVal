"""The levels of ROMS output (and CROCO's) in the viewer: which end of them is the surface, and how deep they are at one
place, for its plots of a location (oceanval.viewer_point).

ROMS's levels are at no one depth. What a file has for them is s, a number from -1 at the sea bed to 0 at the surface,
which is neither a depth nor a height and is never shown as one: on a map the levels are numbered, as FVCOM's layers are. At
a place they are as deep as ROMS's own equations say (myroms.org/wiki/Vertical_S-coordinate), from how the levels are
stretched (s, Cs, hc and Vtransform), the depth of the sea bed (h) and the height of the sea surface (zeta), as
oceanval.roms has it for matchups. Either of its two equations puts a level at a share of the depth of the water, h + zeta,
below the surface: the share is of h alone, so that the mean depth of a level over some times is its share of the mean depth
of the water, and only zeta is read at each time.

A level (s_rho) is the middle of its cell, midway between the edges the file gives (Cs_w), or where the file itself puts it
(Cs_r) if it has only that. The velocities are between the cells of the grid, and as deep as the mean of the cells round
them, without any that are land.
"""

import os
import re
from typing import NamedTuple

import numpy as np

from oceanval import roms, viewer_point_read
from oceanval.netcdf_lock import LOCK

# the dimensions of ROMS's levels: the middles of the cells, and their edges
MIDDLES, EDGES = roms.LEVELS, "s_w"
# the names of what is at the middles, as roms._NAMES has those at the edges: ROMS's, then CROCO's
_S, _STRETCHED = ("s_rho", "sc_r"), ("Cs_r",)
# coordinates that are a share of the depth of the water, by their standard names (CF's Appendix D), whatever the model
_SHARE = re.compile(r"ocean_(s|sigma|double_sigma)_coordinate(_g[12])?")

STILL_THERE = "The sea surface height (zeta) is missing there, so the depths are those of the water at rest."


# ---- which way the levels run ----

def surface_end(ds, dim):
    """Which end of a vertical dimension of an open file is the surface ("surface_first" or "surface_last"), if its values
    are s or sigma, which are no depths: None if they are not. ROMS counts its levels from the bottom whether or not the file
    says so (see roms.bottom_first)."""
    held = ds.variables.get(dim)
    ours = dim in (MIDDLES, EDGES) and roms.is_roms(ds)
    if not ours and (held is None or not _SHARE.fullmatch(str(held.attrs.get("standard_name", "")).strip().lower())):
        return None
    values = np.asarray(held.values, dtype="float64") if held is not None and held.ndim == 1 and held.dtype.kind in "iuf" else np.zeros(0)
    if len(values) > 1 and np.isfinite(values).all() and values[0] != values[-1]:
        falling = bool(values[0] > values[-1])
        if values.max() <= 0:
            return "surface_first" if falling else "surface_last"
        if not ours:
            # from 0 at the surface down, unless it is said to be up from the bed
            up = str(held.attrs.get("positive", "")).lower() == "up"
            return "surface_last" if up != falling else "surface_first"
    return "surface_last"


# ---- what the files say ----

class Stretch(NamedTuple):
    """Where the levels of a dimension are between the surface and the sea bed: the s and the stretching (Cs) of each, in
    the file's order, hc, and which of ROMS's two equations they go by (Vtransform)."""

    s: tuple
    stretched: tuple
    hc: float
    transform: int

    def shares(self, h):
        """How far down the water each level is, from 0 at the surface to 1 at the sea bed, where that is h deep: an array of
        levels by the places in h."""
        s, stretched, h = np.array(self.s)[:, None], np.array(self.stretched)[:, None], np.asarray(h, dtype="float64")[None]
        with np.errstate(divide="ignore", invalid="ignore"):
            if self.transform == 2:
                return -(self.hc * s + h * stretched) / (self.hc + h)
            return -(self.hc * s + (h - self.hc) * stretched) / h


class Found(NamedTuple):
    """What a file of ROMS output says of how deep its levels are: the Stretch of each dimension of levels ({dimension: it, or a
    list of what is missing}), how many levels each has, the sizes of the grid (rows, columns; None: not known), the file
    with h on that grid (None: there is none), and the dimensions of zeta (None: there is none, or it is on another grid)."""

    levels: dict
    counts: dict
    sizes: tuple
    bed: str
    zeta: tuple


def _values(ds, names):
    """The values of the first of some names that a file has, as a variable or in its header (CROCO's), or None."""
    for name in names:
        held = ds.variables[name].values if name in ds.variables else ds.attrs.get(name)
        try:
            values = None if held is None else np.asarray(held, dtype="float64").ravel()
        except (TypeError, ValueError):
            continue
        if values is not None and len(values) and np.isfinite(values).all():
            return values
    return None


def _stretch(ds, dim):
    """The Stretch of a dimension of levels, or a list of what is missing."""
    count = ds.sizes[dim]
    cells = count - (dim == EDGES)
    hc, transform = roms._numbers(ds, "hc"), roms._transform(ds)
    s_w, edges = roms._numbers(ds, "s_w"), roms._numbers(ds, "Cs_w")
    if s_w is None:
        # evenly spaced from -1 to 0, whatever the stretching: that is what s is
        s_w = np.arange(cells + 1) / max(cells, 1) - 1
    s = stretched = None
    if edges is not None and len(edges) == len(s_w) == cells + 1:
        s, stretched = np.array(s_w), np.array(edges)
        if dim == MIDDLES:
            s, stretched = (s[1:] + s[:-1]) / 2, (stretched[1:] + stretched[:-1]) / 2
    elif dim == MIDDLES:
        middles = _values(ds, _STRETCHED)
        if middles is not None and len(middles) == count:
            own = _values(ds, _S)
            s = own if own is not None and len(own) == count and own.max() <= 0 else (np.arange(count) + 0.5) / count - 1
            stretched = middles
    lacking = [name for name, held in (("Cs_w", stretched), ("hc", hc), ("Vtransform", transform)) if held is None]
    if lacking:
        return lacking
    # bottom first, as ROMS has them, and then as the file has them
    order = np.argsort(s, kind="stable")
    if surface_end(ds, dim) == "surface_first":
        order = order[::-1]
    return Stretch(tuple(s[order].tolist()), tuple(stretched[order].tolist()), float(hc[0]), transform)


def described(ds, path):
    """The Found of an open file, or None if it is not ROMS output. Only its header, the coordinates of its levels and the
    header of a grid file beside it are read. The caller holds netcdf_lock.LOCK."""
    if not roms.is_roms(ds):
        return None
    levels = {dim: _stretch(ds, dim) for dim in (MIDDLES, EDGES) if ds.sizes.get(dim, 0) > 1}
    sizes = tuple(ds.sizes[dim] for dim in ("eta_rho", "xi_rho") if dim in ds.sizes)
    sizes = sizes if len(sizes) == 2 else None
    bed = zeta = None
    if levels and sizes is not None:
        if "h" in ds.variables and ds.variables["h"].shape == sizes:
            bed = path
        elif not viewer_point_read.is_address(path):
            try:
                bed = roms._with_depth(path, sizes)
            except OSError:
                bed = None
        if "zeta" in ds.variables and ds.variables["zeta"].shape[-2:] == sizes:
            zeta = tuple(str(dim) for dim in ds.variables["zeta"].dims)
    return Found(levels, {dim: ds.sizes[dim] for dim in levels}, sizes, bed, zeta)


def share(streams):
    """Give the file types of a simulation that do not say how deep their levels are what another on the same grid says."""
    for stream in streams:
        mine = stream.get("roms")
        if mine is None or mine.sizes is None:
            continue
        others = [each["roms"] for each in streams if each is not stream and each.get("roms") and each["roms"].sizes == mine.sizes]
        levels = {
            dim: held if isinstance(held, Stretch) else next(
                (each.levels[dim] for each in others if isinstance(each.levels.get(dim), Stretch) and each.counts[dim] == mine.counts[dim]), held,
            )
            for dim, held in mine.levels.items()
        }
        bed = mine.bed or next((each.bed for each in others if each.bed), None)
        stream["roms"] = mine._replace(levels=levels, bed=bed)


# ---- of a variable ----

def _of(catalogue, stream, about):
    """(the Found of a variable's file type, how many more rows and columns the cells have than it, what is missing, in words
    (None: nothing)), or None if it is not on ROMS's levels."""
    found = catalogue.streams[int(stream)].get("roms")
    if found is None or about["vertical"] not in found.levels or about["levels"] < 2 or len(about["horizontal"]) != 2:
        return None
    sizes = dict(zip(about["dims"], about["shape"]))
    more = tuple(all_of - sizes[dim] for all_of, dim in zip(found.sizes or (-1, -1), about["horizontal"]))
    held = found.levels[about["vertical"]]
    lacking = [] if isinstance(held, Stretch) else list(held)
    if found.bed is None or not set(more) <= {0, 1}:
        lacking.append("h")
    return found, more, " or ".join([", ".join(lacking[:-1]), lacking[-1]] if len(lacking) > 1 else lacking) or None


def words(catalogue, stream, about):
    """What the page says of where the depths of a variable's levels are from, or None if it is not on ROMS's levels."""
    of = _of(catalogue, stream, about)
    if of is None:
        return None
    found, _, lacking = of
    if lacking:
        return f"not found: no {lacking}"
    own = found.bed in catalogue.streams[int(stream)]["files"]
    names = ["the s levels", "h" if own else f"h (in {os.path.basename(found.bed)})", *(["zeta"] if found.zeta else [])]
    return f"worked out from {', '.join(names[:-1])} and {names[-1]}"


def not_found(catalogue, stream, about):
    """What the user is told of a plot down the levels, if they are ROMS's and nothing says how deep they are, else None."""
    of = _of(catalogue, stream, about)
    if of is None or of[2] is None:
        return None
    return f"The levels are numbered, as the files do not say how deep they are: they have no {of[2]}."


def column(catalogue, stream, about, cell):
    """The Column of a variable at a cell ({dimension: index}), or None if it has none. Nothing is read."""
    of = _of(catalogue, stream, about)
    if of is None or of[2] is not None:
        return None
    found, more, _ = of
    spans = [list(range(cell[dim], cell[dim] + extra + 1)) for dim, extra in zip(about["horizontal"], more)]
    beside = None
    if found.zeta is not None and [dim for dim in found.zeta if dim in about["time_dims"]] == about["time_dims"]:
        axes = ["t" if dim in about["time_dims"] else 0 for dim in found.zeta[:-2]]
        beside = {"name": "zeta", "axes": [*axes, *spans]}
    return Column(found.levels[about["vertical"]], found.bed, spans, beside)


class Column:
    """The levels at one place, as viewer_mesh.Column has FVCOM's layers: how deep the sea bed is at the cells round it (h: one
    cell, or the two or four a velocity is between, NaN where one is land), once it has been read (load), and what is read of
    the sea surface with the values (beside, see viewer_point_read; None: the files have none at their times)."""

    def __init__(self, stretch, bed, spans, beside):
        self.stretch, self.beside = stretch, beside
        self._bed, self._spans = bed, spans
        self.h = self.shares = None
        # why there are no depths there, in words, and whether the sea surface is missing there
        self.failed = None
        self.still = False

    def load(self):
        """Read how deep the sea bed is, the first time."""
        if self.h is not None or self.failed:
            return
        try:
            h, wet = self._read()
        except Exception:  # noqa: BLE001 - as if it were missing
            h, wet = np.full(1, np.nan), np.ones(1, dtype=bool)
        if wet.any():
            # (where all of them are land, a value there is the file's own)
            h = np.where(wet, h, np.nan)
        shares = self.stretch.shares(h)
        # in order from the surface down, and no deeper than the sea bed, or they are not what the equations say
        steps = np.diff(shares, axis=0)
        right = ((steps > 0).all(axis=0) | (steps < 0).all(axis=0)) & (shares > -1e-3).all(axis=0) & (shares < 1.001).all(axis=0)
        if not (right & np.isfinite(h)).any():
            self.failed = "The levels are numbered, as the depth of the sea bed (h) is missing there."
            return
        self.shares = shares
        self.h = np.where(right, h, np.nan)

    def _read(self):
        """(h of the cells, whether each is sea), by the file's mask if it has one."""
        from oceanval.viewer_point import decoded

        places = tuple(viewer_point_read.run_of(span) for span in self._spans)
        kept = {}
        with LOCK:
            file = viewer_point_read.opened(self._bed, ["h", "mask_rho"])
            try:
                for name in ("h", "mask_rho"):
                    try:
                        variable = file.variable(name)
                    except ValueError:
                        continue
                    if len(variable.shape) == 2:
                        kept[name] = np.asarray(variable[places]), file.attributes(variable, viewer_point_read.ATTRIBUTES)
            finally:
                file.close()
        values = {name: decoded(raw.reshape(1, -1), attributes, [])[0].astype("float64") for name, (raw, attributes) in kept.items()}
        h = values["h"]
        return h, values["mask_rho"] > 0.5 if "mask_rho" in values else np.ones(len(h), dtype=bool)

    def water(self, surface):
        """The mean depth of the water at each cell over some times, for the sea surface at each of them there (times by cells,
        NaN: missing), or None if there is none."""
        if self.h is None:
            return None
        surface = surface.reshape(len(surface), -1)
        # (a cell whose surface is always missing is land)
        sea = np.isfinite(self.h)
        has = sea & np.isfinite(surface).any(axis=0)
        self.still = not has.any()
        if self.still:
            return self.h if (self.h[sea] > 0).all() else None
        water = np.where(has, self.h + surface, np.nan)
        water = water[(water[:, has] > 0).all(axis=1)]
        return water.mean(axis=0) if len(water) else None

    def depths(self, water):
        """The depth of each level below the sea surface, in m, where the water at the cells is so deep: the mean of theirs."""
        return np.nanmean((self.shares * water)[:, np.isfinite(water)], axis=1)

    def rest(self):
        """The depth of each level where the sea is at rest, in m, or None if it is not known."""
        return self.depths(self.h) if self.h is not None and (self.h[np.isfinite(self.h)] > 0).all() else None
