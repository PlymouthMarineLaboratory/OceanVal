"""The levels of any model's output in the viewer, but for those with rules of their own (FVCOM's, ROMS's and NEMO's, see
viewer_mesh, viewer_roms and viewer_nemo): which end of them is the surface, and how deep they are at one place, for its
plots of a location (oceanval.viewer_point).

Many models write no depths along the dimension of their levels, only a number for each (GETM, GOTM, HBM, SYMPHONIE), as a level
is at another depth in each cell, and at each time. How deep it is is in another variable, one of (Source):

- the depth of each cell, or its height, which is below 0 under the surface (GOTM's z, SCHISM's zcor, HBM's depth),
- the thickness of each cell (GETM's hn, HBM's cell_thickness): a level is under half its own and all of those above it,
- the terms of a formula of the CF conventions (its Appendix D: Delft3D-FM's sigma layers), with the sea surface and the bed.

They are told by their units and what they say of themselves, and by the names those models give them. Nothing is guessed: if a
file has none of them its levels are numbered, and the user is told. GETM and GOTM write the level at the bed first.

What changes in time is read with the values, at the same times (see beside in viewer_point_read), so that a profile over some
times is at the mean depth of each level over them.
"""

import os
import re
from typing import NamedTuple

import numpy as np

from oceanval import viewer_point_read
from oceanval.netcdf_lock import LOCK

# how many m the units of a depth are
_METRES = {
    **dict.fromkeys(("m", "metre", "metres", "meter", "meters"), 1.0), **dict.fromkeys(("cm", "centimeter", "centimeters", "centimetres"), 0.01),
}
_PRESSURE = ("dbar", "decibar", "decibars")
# the names of dimensions of levels that are not told by how they begin: NEMO 4's in its mesh_mask and restarts, xmitgcm's,
# SYMPHONIE's, Delft3D 4's, those of older Delft3D-FM, and the edges of its layers
DIMENSIONS = re.compile(r"nav_lev.*|k|k_[lu]|k_p1|nk(_[tw])?|kmax(out)?(_restr)?|laydim|wdim|.*interfaces?")
# standard names of depths and heights
_DEPTHS = ("depth", "depth_below_geoid", "depth_below_sea_surface")
_HEIGHTS = ("height", "altitude", "height_above_mean_sea_level", "height_above_geopotential_datum", "height_above_reference_ellipsoid")
# the names models give them, for those that say no more
_DEPTH_NAMES = re.compile(r"depth(_?[tc])?|z|zc|zct|zcor|zcoordinates?|z_?rho|zcc|.*_flowelem_zcc|.*_layer_z", re.I)
_THICK_NAMES = re.compile(r"hn|hnt|h|dz|dzt|dht|thkcello|cell_thickness|layer_thickness", re.I)
_THICKNESS = re.compile(r"(cell|layer|level)s?[ _]+thickness|thickness[ _]+of[ _]+(the[ _]+)?(cell|layer|level)", re.I)
# a depth of the water that has the height of the sea surface in it
_WHOLE = re.compile(r"sea_floor_depth_below_sea_surface|water[ _]?depth", re.I)
# CF's Appendix D: those this works out
_FORMULAS = (
    "ocean_sigma_coordinate", "ocean_s_coordinate", "ocean_s_coordinate_g1", "ocean_s_coordinate_g2", "ocean_sigma_z_coordinate",
)
# values this large are a model's own land value
_ABSURD = 1e10
# at most about this many cells are looked at to tell the surface from the bottom
_SAMPLE = 40

NOT_FOUND = "The levels are numbered, as the files do not say how deep they are."


class Source(NamedTuple):
    """What says how deep the levels of a variable are: how ("depth", "height", "thickness" or "formula"), the name of the
    variable that does and its dimensions, how many m its units are, what a formula goes by (its standard name, s, the stretching
    and the depth its terms change at, see _shares; its metres are -1 where the bed is a height), and the names of the bed and the sea surface in it, with the dimensions
    of each."""

    how: str
    name: str
    dims: tuple
    metres: float = 1.0
    formula: tuple = ()
    bed: tuple = ()
    surface: tuple = ()
    # of what is between the cells of a mesh: (the variable with the cells on each side of an edge, the edges' dimension, the
    # cells', the number of the first cell, how many cells there are)
    link: tuple = ()

    def whole(self):
        """Whether the depth in a formula is that of the whole water at each time, the height of the sea surface in it already."""
        return bool(self.surface) and self.surface[0] == self.bed[0]


def _text(variable, name):
    return str(variable.attrs.get(name, "") or "").strip()


# ---- the coordinate of the levels ----

def numbers_only(ds, dim):
    """Whether the coordinate of a dimension of levels only numbers them (1, 2, 3...), or is something else that is no depth: a
    density (BLOM's sigma)."""
    held = ds.variables.get(dim)
    if held is None or held.ndim != 1:
        return False
    units, standard = _text(held, "units").lower(), _text(held, "standard_name").lower()
    if units in _METRES or units in _PRESSURE:
        return False
    if units.replace(" ", "") in ("kgm-3", "kg/m3", "kg/m^3", "kgm**-3") or "density" in standard:
        return True
    if held.dtype.kind not in "iuf" or held.size < 2:
        return False
    if "number" in standard or units in ("level", "levels", "layer", "layers") or dim.lower().startswith("kmaxout"):
        return True
    said = f"{dim} {standard} {_text(held, 'long_name')}".lower()
    if any(word in said for word in ("depth", "height", "altitude", "pressure")):
        return False
    values = np.asarray(held.values, dtype="float64")
    steps = np.diff(values)
    return bool(min(values[0], values[-1]) in (0.0, 1.0) and ((steps == 1).all() or (steps == -1).all()))


def depths_along(ds, dim):
    """The name of the variable with a depth (or height) for each level of a dimension: its own coordinate, or another of the
    same dimension that says it is one (Delft3D-FM's mesh2d_layer_z), or None."""
    held = ds.variables.get(dim)
    if held is not None and held.ndim == 1:
        if not numbers_only(ds, dim):
            return dim
    chosen = _delft3d(ds, dim)
    along = [(chosen[0], ds.variables[chosen[0]], chosen[1])] if chosen else []
    along += [(name, variable, None) for name, variable in ds.variables.items() if name != dim and variable.dims == (dim,)]
    for name, variable, values in along:
        if variable.dtype.kind not in "iuf":
            continue
        standard, units = _text(variable, "standard_name").lower(), _text(variable, "units").lower()
        # (one of the levels' thickness has units of m too)
        says = standard in _DEPTHS + _HEIGHTS or (units in _METRES and (
            _text(variable, "positive").lower() in ("up", "down") or _text(variable, "axis").upper() == "Z"
        ))
        if says and (units in _METRES or not units) and not _THICKNESS.search(f"{standard} {_text(variable, 'long_name')}"):
            values = np.asarray(variable.values, dtype="float64") if values is None else values
            steps = np.diff(values)
            if np.isfinite(values).all() and ((steps > 0).all() or (steps < 0).all()):
                return name
    return None


def _delft3d(ds, dim):
    """(name, values) of what Delft3D 4 has the levels of a dimension at: those of its sigma or z layers (or of their edges)
    that were chosen for output, which the dimension's own variable has the numbers of. None for any other dimension."""
    names = {"kmaxout": ("SIG_INTF", "ZK"), "kmaxout_restr": ("SIG_LYR", "ZK_LYR")}.get(dim.lower(), ())
    name = next((name for name in names if name in ds.variables and ds.variables[name].ndim == 1), None)
    if name is None:
        return None
    values = _numbers(ds.variables[name])
    numbers = np.asarray(ds.variables[dim].values, dtype="int64") if dim in ds.variables else np.arange(ds.sizes[dim])
    # (they can be counted from 1)
    numbers = numbers - 1 if numbers.max() >= len(values) else numbers
    return (name, values[numbers]) if 0 <= numbers.min() and numbers.max() < len(values) else None


def values_along(ds, dim, name):
    """The depths of the levels of a dimension, where depths_along gave the name of another variable, or None: they are its."""
    chosen = _delft3d(ds, dim)
    return chosen[1].tolist() if chosen and chosen[0] == name else None


def surface_of(values, units):
    """The index of the level nearest the surface, of levels at these depths or heights: 0 if that cannot be told."""
    values = np.asarray(values, dtype="float64")
    steps = np.diff(values)
    if str(units).strip().lower() not in {"", *_METRES, *_PRESSURE} or not len(steps) or not ((steps > 0).all() or (steps < 0).all()):
        return 0
    return int(np.abs(values).argmin())


# ---- the variable that says how deep they are ----

def _how(name, variable, dim):
    """How a variable says how deep the levels along dim are ("depth", "thickness"; which way a depth runs is looked for in its
    values), or None."""
    units = _text(variable, "units").lower()
    standard, long_name = _text(variable, "standard_name").lower(), _text(variable, "long_name")
    if variable.dtype.kind not in "iuf" or (units and units not in _METRES):
        return None
    if standard == "cell_thickness" or (units and (_THICKNESS.search(long_name) or _THICKNESS.search(standard))):
        return "thickness"
    if standard in _DEPTHS + _HEIGHTS:
        return "depth"
    if not units and not _DEPTH_NAMES.fullmatch(name):
        return None
    if _DEPTH_NAMES.fullmatch(name) or name == dim:
        return "depth"
    if _text(variable, "positive").lower() in ("up", "down") or _text(variable, "axis").upper() == "Z":
        return "depth"
    return "thickness" if units and _THICK_NAMES.fullmatch(name) else None


def _sample(variable, dim, times):
    """The values of a variable at its first time in some of its columns: levels by columns, NaN where it has none."""
    rest = [other for other in variable.dims if other != dim and other not in times][-2:]
    select = {other: 0 for other in variable.dims if other != dim}
    for other in rest:
        select[other] = slice(None, None, max(1, -(-variable.sizes[other] // (_SAMPLE if len(rest) > 1 else _SAMPLE**2))))
    values = np.asarray(variable.isel(select).transpose(dim, ...).values, dtype="float64")
    values = values.reshape(values.shape[0], -1)
    return np.where(np.isfinite(values) & (np.abs(values) < _ABSURD), values, np.nan)


def _runs(values):
    """(whether they are heights, whether the last level is nearest the surface) of some columns of depths, or None if that
    cannot be told. Those of no more than a value written where there is no sea (0 below the bed) are left out."""
    values = np.where(values == 0, np.nan, values)
    steps = np.diff(values, axis=0)
    steps = steps[np.isfinite(steps) & (steps != 0)]
    if not steps.size:
        return None
    middle, step = float(np.nanmedian(values)), float(np.median(steps))
    if not middle or not step:
        return None
    heights = middle < 0
    return heights, (step > 0) == heights


def gives(ds, name, dim, times):
    """The Source that a variable itself is of the depths of levels along dim, or None."""
    variable = ds.variables[name]
    how = _how(name, variable, dim)
    if how is None or variable.ndim < 2 or dim not in variable.dims:
        return None
    if how == "depth":
        runs = _runs(_sample(variable, dim, times))
        if runs is None:
            return None
        how = "height" if runs[0] else "depth"
    return Source(how, name, tuple(map(str, variable.dims)), _METRES.get(_text(variable, "units").lower(), 1.0))


def sources(ds, dim, times):
    """Every Source in a file of the depths of the levels along dim, the best first: depths, then thicknesses (which are below
    the sea surface wherever it is), then heights and formulas. The caller holds LOCK."""
    found = [gives(ds, name, dim, times) for name, variable in ds.variables.items() if variable.ndim > 1 and dim in variable.dims]
    found = sorted(filter(None, found), key=lambda each: ("depth", "thickness", "height").index(each.how))
    formula = _formula(ds, dim)
    return found + ([formula, *_beside(ds, formula)] if formula else [])


def _beside(ds, formula):
    """The Sources of what is between the cells, as velocities are, where a formula is of the cells: Delft3D 4's have the bed
    there (DPU0, DPV0), with the sea surface of the cell with the same numbers. On a mesh they are at the mean of the cells on
    each side of the edge."""
    found = []
    for name in ("DPU0", "DPV0") if formula.bed[0] == "DPS0" else ():
        if name in ds.variables and ds.variables[name].shape == ds.variables["DPS0"].shape:
            dims = tuple(map(str, ds.variables[name].dims))
            surface = (formula.surface[0], (*formula.surface[1][:-2], *dims)) if formula.surface else ()
            found.append(formula._replace(bed=(name, dims), surface=surface))
    cells = formula.bed[1][-1]
    for name, variable in ds.variables.items():
        role = _text(variable, "cf_role").lower()
        if variable.ndim != 2 or variable.shape[1] != 2 or variable.dtype.kind not in "iuf":
            continue
        # (older Delft3D-FM's FlowLink says no more than its name)
        old = name == "FlowLink" and cells == "nFlowElem"
        if not old and not (role == "edge_face_connectivity" and _of_mesh(ds, name, cells)):
            continue
        edges = str(variable.dims[0])
        between = lambda dims: tuple(edges if dim == cells else dim for dim in dims)  # noqa: E731
        first = int(_text(variable, "start_index") or (1 if old else 0))
        found.append(formula._replace(
            bed=(formula.bed[0], between(formula.bed[1])), link=(name, edges, cells, first, int(ds.sizes[cells])),
            surface=(formula.surface[0], between(formula.surface[1])) if formula.surface else (),
        ))
    return found


def _of_mesh(ds, name, cells):
    """Whether a variable is the edges' cells of the mesh whose cells are along the dimension cells."""
    for mesh in ds.variables.values():
        if _text(mesh, "edge_face_connectivity") == name:
            faces = ds.variables.get(_text(mesh, "face_node_connectivity"))
            return cells in (_text(mesh, "face_dimension"), *(map(str, faces.dims) if faces is not None else ()))
    return False


def _numbers(variable):
    """The values of a small variable, NaN where it has none (or netCDF's own fill value, which a file need not name)."""
    values = np.asarray(variable.values, dtype="float64").ravel()
    return np.where(np.abs(values) < _ABSURD, values, np.nan)


def _coordinates(ds, dim):
    """(name, variable, its values) of each variable along a dimension of levels (Delft3D 4's: see _delft3d)."""
    found = [(name, variable, _numbers(variable)) for name, variable in ds.variables.items()
             if variable.dims == (dim,) and variable.dtype.kind in "iuf"]
    chosen = _delft3d(ds, dim)
    if chosen:
        found.append((chosen[0], ds.variables[chosen[0]], chosen[1]))
    return found


def _formula(ds, dim):
    """The Source of levels on a coordinate that is a share of the water, by the formula of the CF conventions the file has for
    it. None if any of its terms is missing, but for the sea surface."""
    for name, variable, s in _coordinates(ds, dim):
        standard = _text(variable, "standard_name").lower()
        if standard not in _FORMULAS:
            continue
        words = _text(variable, "formula_terms").replace(":", ": ").split()
        terms = {key[:-1].lower(): value for key, value in zip(words[::2], words[1::2]) if key.endswith(":")}
        # (older Delft3D-FM has the height of the bed, and shares of the water from the bed up)
        rises = "depth" not in terms and "bedlevel" in terms
        bed, eta = terms.get("bedlevel" if rises else "depth"), terms.get("eta")
        if standard == "ocean_sigma_coordinate" and np.isfinite(s).all() and s.min() >= 0 and rises:
            s = s - 1
        if bed not in ds.variables:
            continue
        numbers = {}
        for key in ("sigma", "zlev", "c", "depth_c", "a", "b"):
            held = ds.variables.get(terms.get(key))
            numbers[key] = None if held is None or held.size > len(s) or held.dtype.kind not in "iuf" else _numbers(held)
        stretched, hc = numbers["c"], numbers["depth_c"]
        if standard == "ocean_sigma_z_coordinate":
            # shares of the water down to a depth, and depths below it (Delft3D-FM's): each level is on one or the other
            s, stretched = numbers["sigma"], numbers["zlev"]
            if any(each is None or len(each) != ds.sizes[dim] for each in (s, stretched)) or hc is None:
                continue
            if not (np.isfinite(s) | np.isfinite(stretched)).all() or not np.isfinite(hc[0]):
                continue
        elif not np.isfinite(s).all():
            continue
        elif standard != "ocean_sigma_coordinate":
            if stretched is None and standard == "ocean_s_coordinate" and numbers["a"] is not None and numbers["b"] is not None:
                a, b = numbers["a"][0], numbers["b"][0]
                stretched = (1 - b) * np.sinh(a * s) / np.sinh(a) + b * (np.tanh(a * (s + 0.5)) / (2 * np.tanh(a / 2)) - 0.5)
            if stretched is None or len(stretched) != len(s) or hc is None or not np.isfinite([*stretched, hc[0]]).all():
                continue
        numbers = (
            standard, tuple(s.tolist()), tuple(stretched.tolist()) if stretched is not None else (),
            float(hc[0]) if hc is not None else 0.0,
        )
        held = ds.variables[bed]
        if not rises and _WHOLE.search(f"{_text(held, 'standard_name')} {_text(held, 'long_name')}"):
            # (Delft3D-FM's mesh2d_waterdepth)
            eta = bed
        surface = (eta, tuple(map(str, ds.variables[eta].dims))) if eta in ds.variables else ()
        return Source("formula", name, (dim,), -1.0 if rises else 1.0, numbers, (bed, tuple(map(str, ds.variables[bed].dims))), surface)
    return None


def _shares(formula, bed):
    """(A, B) of each level where the bed is so deep: a level is A + B x the height of the sea surface below the surface."""
    standard, s, stretched, hc = formula
    s, stretched = np.array(s), np.array(stretched)
    if standard == "ocean_sigma_coordinate":
        return -s * bed, -s
    if standard == "ocean_sigma_z_coordinate":
        shared = np.isfinite(s)
        return np.where(shared, -s * min(hc, bed), -stretched), np.where(shared, -s, 1.0)
    if standard == "ocean_s_coordinate_g2":
        share = (hc * s + bed * stretched) / (hc + bed)
        return -share * bed, -share
    at_rest = hc * s + (bed - hc) * stretched
    return -at_rest, -(at_rest / bed if standard.endswith("_g1") else s)


def fits(source, about):
    """Whether a Source can say how deep the levels of a variable are: it is on its cells, and at its times or none."""
    own = {*about["horizontal"], about["vertical"], *about["time_dims"]}
    for dims in (source.dims, source.bed[1] if source.bed else ()):
        times = [dim for dim in dims if dim in about["time_dims"]]
        if not set(dims) <= own | ({dims[0]} if source.bed and dims == source.bed[1] and len(dims) > len(about["horizontal"]) else set()):
            return False
        if times and (times != about["time_dims"] or list(dims[:len(times)]) != times):
            return False
    return True


def surface_end(ds, dim, found, times):
    """Which end of the levels is the surface ("surface_first" or "surface_last"), or None if the file does not say: from their
    depths, or their number's own direction, or as the model writes them."""
    for source in found:
        if source.how in ("depth", "height"):
            runs = _runs(_sample(ds.variables[source.name], dim, times))
            if runs is not None:
                return "surface_last" if runs[1] else "surface_first"
        elif source.how == "formula":
            down = _shares(source.formula, 1000.0)[0]
            return "surface_last" if down[0] > down[-1] else "surface_first"
    held = ds.variables.get(dim)
    if held is not None and held.ndim == 1 and numbers_only(ds, dim):
        positive, values = _text(held, "positive").lower(), np.asarray(held.values, dtype="float64")
        if positive in ("up", "down"):
            return "surface_last" if (values[-1] > values[0]) == (positive == "up") else "surface_first"
    if dim.lower().startswith("nav_lev"):
        return "surface_first"
    if held is not None and _text(held, "long_name").lower() == "general vertical coordinates":
        # GETM's, from the bed up
        return "surface_last"
    return None


# ---- of a variable ----

class Of(NamedTuple):
    """The Source of a variable's levels, and the file type it is in, where that is another ({its files: the other's})."""

    source: Source
    stream: int
    same: bool


def _of(catalogue, stream, about):
    """The Of of a variable, or None if nothing says how deep its levels are."""
    if about.get("level_positive") is not None or not about["vertical"] or about["levels"] < 2 or about.get("mesh") in ("node", "nele"):
        return None
    if about.get("deep") is not None:
        return Of(about["deep"], int(stream), True) if _placed(about["deep"], about) else None
    record = catalogue.streams[int(stream)]
    sizes = dict(zip(about["dims"], about["shape"]))
    wanted = [about["vertical"], *about["horizontal"]]
    for other in catalogue.streams:
        # (SCHISM writes each variable in files of its own, zCoordinates too)
        for held in other["variables"].values():
            source = held.get("gives")
            if source is None or other is record or not _placed(source, about):
                continue
            theirs = dict(zip(held["dims"], held["shape"]))
            if any(theirs.get(dim) != sizes[dim] for dim in wanted):
                continue
            if held["time_dims"] and (
                held["time_dims"] != about["time_dims"] or len(other["files"]) != len(record["files"])
                or (not other["pending"] and not record["pending"] and other["times"] != record["times"])
            ):
                continue
            return Of(source, other["id"], False)
    return None


def _placed(source, about):
    """Whether a Source fits a variable, and, if it is a thickness, which end of the levels is the surface is known."""
    return fits(source, about) and (source.how != "thickness" or about.get("level_labels") is not None)


def words(catalogue, stream, about):
    """What the page says of where the depths of a variable's levels are from, or None if they have depths of their own or rules
    of their own."""
    if _ruled(catalogue, stream, about):
        return None
    of = _of(catalogue, stream, about)
    if of is None:
        return "not in the files: the levels are numbered"
    source = of.source
    if source.how == "formula":
        names = list(dict.fromkeys([source.name, source.bed[0], *source.surface[:1]]))
        return f"worked out from {', '.join(names[:-1])} and {names[-1]}"
    said = f"worked out from {source.name}" if source.how == "thickness" else source.name
    return said if of.same else f"{said}, in {os.path.basename(catalogue.streams[of.stream]['files'][0])}"


def _ruled(catalogue, stream, about):
    """Whether the levels of a variable are not this module's: it has none, or depths of its own, or is FVCOM's, ROMS's or NEMO's."""
    record = catalogue.streams[int(stream)]
    return (
        not about["vertical"] or about["levels"] < 2 or about.get("level_positive") is not None
        or record.get("fvcom") or record.get("roms") is not None or catalogue.nemo
    )


def not_found(catalogue, stream, about):
    """What the user is told of a plot down levels that nothing says the depths of, else None."""
    return NOT_FOUND if not _ruled(catalogue, stream, about) and _of(catalogue, stream, about) is None else None


def column(catalogue, stream, about, cell):
    """The Column of a variable at a cell ({dimension: index}), or None if it has none. Nothing is read."""
    if _ruled(catalogue, stream, about):
        return None
    of = _of(catalogue, stream, about)
    if of is None:
        return None
    files = catalogue.streams[of.stream]["files"]
    others = None if of.same else dict(zip(catalogue.streams[int(stream)]["files"], files))
    return Column(of.source, about, cell, files[0], others)


class Column:
    """The levels at one place, as viewer_mesh.Column has FVCOM's layers. The depth of each is found for some times at once
    (water), from what is read of the Source with the values (beside, see viewer_point_read; None: it does not change in time)."""

    def __init__(self, source, about, cell, path, others):
        self.source = source
        self._levels = about["levels"]
        self._bottom_first = (about.get("surface_level") or 0) > 0
        self._path = path
        self._cell = cell
        self._vertical = about["vertical"]
        self._fixed = self._bed = None
        # why there are no depths there, in words, and whether the sea surface is missing there
        self.failed = None
        self.still = False
        self.beside = None
        name, dims = (source.surface or (None, ())) if source.how == "formula" else (source.name, source.dims)
        times = about["time_dims"]
        if source.link:
            self._cell = {**cell, source.link[1]: self._sides()}
        if times and list(dims[:len(times)]) == times:
            self.beside = {"name": name, "axes": ["t"] * len(times) + self._places(dims[len(times):])}
            if others:
                self.beside["files"] = others

    def _places(self, dims):
        return [list(range(self._levels)) if dim == self._vertical else self._cell.get(dim, 0) for dim in dims]

    def _sides(self):
        """The cells on each side of an edge, in order (one, at the side of the mesh)."""
        name, edges, _, first, count = self.source.link
        with LOCK:
            file = viewer_point_read.opened(self._path, [name])
            try:
                held = np.asarray(file.variable(name)[int(self._cell[edges])], dtype="float64").ravel() - first
            finally:
                file.close()
        sides = sorted({int(each) for each in held if 0 <= each < count})
        return sides if len(sides) != 1 else sides[0]

    def load(self):
        """Read what does not change in time, the first time."""
        if self._fixed is not None or self.failed:
            return
        source = self.source
        try:
            if source.how == "formula":
                bed = self._read(*source.bed)
                bed = float(bed[np.isfinite(bed)].mean())
                # (Delft3D-FM's is the height of the bed)
                bed = -bed if source.metres < 0 or self._heights(source.bed[0]) else bed
                if not (bed >= 0 if source.whole() else bed > 0):
                    raise ValueError
                self._fixed, self._bed = _shares(source.formula, bed), bed
                if not np.isfinite(self._fixed[0]).all():
                    raise ValueError
            elif self.beside is None:
                self._fixed = self._down(self._read(source.name, source.dims) * source.metres)
                if self._fixed is None:
                    raise ValueError
        except Exception:  # noqa: BLE001 - as if it were missing
            self._fixed = None
            self.failed = self._missing(source.bed[0] if source.how == "formula" else source.name)

    @staticmethod
    def _missing(name):
        return f"The levels are numbered, as {name}, which says how deep they are, is missing there."

    def _heights(self, name):
        with LOCK:
            file = viewer_point_read.opened(self._path, [name])
            try:
                said = {key: str(value).lower() for key, (_, value) in file.attributes(file.variable(name), ("standard_name", "positive")).items()}
            finally:
                file.close()
        return said.get("positive") == "up" or said.get("standard_name") in _HEIGHTS

    def _read(self, name, dims):
        """The values of a variable at the cell, at its first time if it has any."""
        from oceanval.viewer_point import decoded

        places = [slice(None) if dim == self._vertical else self._cell.get(dim, 0) for dim in dims]
        with LOCK:
            file = viewer_point_read.opened(self._path, [name])
            try:
                variable = file.variable(name)
                raw = np.asarray(variable[tuple(places)])
                attributes = file.attributes(variable, viewer_point_read.ATTRIBUTES)
            finally:
                file.close()
        return decoded(raw.reshape(1, -1), attributes, [])[0].astype("float64")

    def _down(self, values):
        """The depth of each level, in m, from a column of depths, heights or thicknesses, or None if it has none. Levels that
        have none (below the bed) go on past the last that has, so that all are in order: they have no data."""
        values = np.where(np.abs(values) < _ABSURD, values, np.nan)
        values = values[::-1] if self._bottom_first else values
        if self.source.how == "thickness":
            thick = np.where(values > 0, values, 0.0)
            depths = np.where(thick > 0, np.cumsum(thick) - thick / 2, np.nan)
        else:
            depths = -values if self.source.how == "height" else values.copy()
        has = np.flatnonzero(np.isfinite(depths))
        if len(has) < 1:
            return None
        # as far down as they go on getting deeper (some have 0 below the bed), from the first there is
        first = last = has[0]
        while last + 1 < len(depths) and depths[last + 1] > depths[last]:
            last += 1
        if last == first and self.source.how != "thickness":
            return None
        step = depths[last] - depths[last - 1] if last > first else max(2 * depths[last], 1.0)
        depths[last + 1:] = depths[last] + step * np.arange(1, len(depths) - last)
        # (none above it: a cell whose surface is below them)
        above = depths[first] if depths[first] > 0 else 0.0
        depths[:first] = above * np.arange(1, first + 1) / (first + 1) if above else depths[first] - np.arange(first, 0, -1)
        return depths[::-1] if self._bottom_first else depths

    def water(self, surface):
        """The mean depth of each level over some times, for what was read beside the values at each of them (times by places,
        NaN: missing), or None if there is none."""
        if self.source.how == "formula":
            if self._fixed is None:
                return None
            surface = surface.mean(axis=1) if self.beside is not None else np.zeros(1)
            surface = surface[np.isfinite(surface)] - (self._bed if self.source.whole() else 0.0)
            self.still = self.beside is None or not len(surface)
            rest, rising = self._fixed
            return rest + rising * (surface.mean() if len(surface) else 0.0) + 0.0
        if self.beside is None:
            return self._fixed
        if surface.shape[1] != self._levels:
            return None
        values = np.where(np.abs(surface) < _ABSURD, surface, np.nan)
        values = values[(np.isfinite(values) & (values != 0)).any(axis=1)]
        # (one that is always missing has no mean)
        has = np.isfinite(values)
        mean = np.where(has, values, 0.0).sum(axis=0) / np.where(has.any(axis=0), has.sum(axis=0), np.nan) if len(values) else None
        found = self._down(mean * self.source.metres) if mean is not None else None
        # (told of here, as nothing else reads it)
        self.failed = self._missing(self.source.name) if found is None else None
        return found

    def depths(self, water):
        """The depth of each level, in m: water is that."""
        return water

    def rest(self):
        """The depth of each level where the sea is at rest, in m, or None if it is not known."""
        if self._fixed is None:
            return None
        if self.source.how != "formula":
            return self._fixed
        return self._fixed[0] if self._bed > 0 else None

    def note(self, none):
        """What the user is told of the depths. none: whether the files have no such sea surface at the times of the values."""
        if self.failed:
            return self.failed
        if self.source.how == "formula" and (self.still or none):
            return "The sea surface height is not in the files there, so the depths are those of the water at rest."
        return None
