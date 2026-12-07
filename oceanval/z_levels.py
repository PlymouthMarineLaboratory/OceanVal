"""
Output on z-levels (thickness="z_level"): the levels are depths, positive
down, and each stands for a layer from halfway to the level above (the
surface, 0 m, for the first) to halfway to the level below (the last as thick
as the gap above it), as skill.layer_thickness weights the observations'
levels.

CDO weights its vertical mean and integral by the layer bounds of the file's
vertical axis, and a file without them is averaged with equal weights (CDO
says "Layer bounds not available, using constant vertical weights"), so
with_bounds gives such a file those layers first. A file's own bounds are
kept (CDO's genlevelbounds would replace them).
"""
import subprocess

import numpy as np


def layer_bounds(levels):
    """The (tops, bottoms) of the layers of levels (depths, sorted, positive
    down), as arrays."""
    levels = np.asarray(sorted(levels), dtype="float64")
    if levels.size == 1:
        return np.array([min(0.0, levels[0])]), np.array([max(levels[0], 0.0) + 1.0])
    mid = (levels[1:] + levels[:-1]) / 2
    tops = np.concatenate([[min(0.0, levels[0])], mid])
    bottoms = np.concatenate([mid, [levels[-1] + (levels[-1] - levels[-2]) / 2]])
    return tops, bottoms


def _axes_have_bounds(path):
    """Whether every vertical axis of more than one level in path has layer
    bounds, as CDO's zaxisdes describes them."""
    out = subprocess.run(["cdo", "-s", "zaxisdes", path], capture_output=True, text=True)
    blocks = [x for x in out.stdout.split("zaxisID") if "size" in x]
    for block in blocks:
        size = next(
            (int(line.split("=")[1]) for line in block.splitlines() if line.strip().startswith("size")), 1
        )
        if size > 1 and "lbounds" not in block:
            return False
    return True


def with_bounds(ds):
    """Give the levels of ds (a DataSet of z-level output, run) layer bounds
    (see layer_bounds), if its file has none, so CDO's vertical mean and
    integral weight each level by its layer. ds is changed in place."""
    ds.run()
    if _axes_have_bounds(ds[0]):
        return
    levels = sorted(set(float(x) for x in ds.levels))
    if len(levels) < 2:
        return
    tops, bottoms = layer_bounds(levels)
    # CDO reads ztop=0 as a syntax error: floats are written with a point
    ds.cdo_command(f"genlevelbounds,zbot={float(bottoms[-1])!r},ztop={float(tops[0])!r}")
    ds.run()


def range_weights_expr(levels, depth_range, variable):
    """A CDO expr giving each cell of variable (z-level output, levels its
    depths) the thickness of its layer (see layer_bounds) within depth_range
    ([top, bottom], metres), as weight: 0 for a layer outside it."""
    levels = sorted(set(float(x) for x in levels))
    top, bottom = depth_range
    tops, bottoms = layer_bounds(levels)
    inside = np.clip(np.minimum(bottoms, bottom) - np.maximum(tops, top), 0.0, None)
    # the level is told by the halfway depths, not by equality, so a level
    # written in float32 is still found
    expr = f"{float(inside[-1])!r}"
    for share, edge in zip(inside[-2::-1], bottoms[-2::-1]):
        expr = f"(_z<{float(edge)!r})?{float(share)!r}:({expr})"
    # clev is one number per level, and CDO 2.6.5 gets a ternary of it beside a
    # field wrong below the first level, so the depth is made a field first (CDO's
    # 0*missing is 0); the weight is missing where variable is
    return f"_z=clev({variable})+0*{variable};weight=isMissval({variable})?missval({variable}):({expr})"
