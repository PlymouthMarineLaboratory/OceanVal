"""How a mean, or a total, over the model's domain was worked out: a record of the
route that was taken, made where it is taken (analysis_series.robust_spatial_mean,
fvcom.domain_mean, totals._areas_expr), and what the reports say of it. The words are here only.

A record is a dict, kept in the analysis's INFO_FILE:

- "route": one of the routes below, which say where the areas of the cells came from;
- "cells" and "area_km2": how many cells the mean is of, and the area they cover, [least, most] over the times;
- "times": how many times those are of, if not of all ("first": only the first was looked at);
- "no_values": the grid's cells with no value (land, say) at the first time;
- "left_out": of those with a value, how many are not counted, {"copies", "no_position", "no_area"};
- "res": for one that was regridded, the regular grid's resolution, [longitude, latitude];
- "why": for one that could not be worked out, the reason;
- "projection": True if the corners were not in the files, but worked out by OceanVal from the grid's projection;
- "first_regridded": True if the simulation was put on a grid shared with others before anything was worked out.
"""

import warnings

import numpy as np
import xarray as xr

from oceanval import netcdf_lock, surface

AREAS = "file areas"
CORNERS = "cell corners"
AXES = "longitudes and latitudes"
PROJECTION = "projection"
CENTRES = "cell centres"
MESH = "mesh cells"
REGRIDDED = "regridded"
NONE = "not calculated"

# where the areas came from: the end of "... by the areas of its cells"
_FROM = {
    AREAS: ", which are given in the model's files.",
    CORNERS: ", worked out from the cell corners in the model's files.",
    AXES: ", worked out from the longitudes and latitudes of the model's regular grid.",
    PROJECTION: ", worked out from the map projection of the model's grid.",
    CENTRES: ", worked out from the positions of the cell centres because the model's files have no cell areas or corners that can be read.",
    MESH: ", worked out from the triangles of the model's mesh.",
}
FIRST_REGRIDDED = " The simulation was regridded to the grid shared by all the simulations first."
NOT_RECORDED = "How the {what} was worked out was not recorded, as it was made with an earlier version of OceanVal."
# what the regions' means are, which are not worked out as the domain's is
REGIONS = (
    "The region means are worked out in another way: the model's field is first regridded by bilinear interpolation to the "
    "regions' own regular {res}longitude-latitude grid, and weighted by the areas of its cells. They are approximate, as "
    "model cells beside land can be lost."
)
REGIONS_MESH = (
    "The region means are worked out in another way: the model's field is first interpolated within the triangles of its mesh to "
    "the regions' own regular {res}longitude-latitude grid, and weighted by the areas of its cells."
)
DIFFERENT = "The simulations' means were not all worked out in the same way, so part of a difference between them can be due to the method."
MESH_ADVICE = (
    "On a mesh, the files must have the corners of its cells or, for FVCOM output, the variables that describe the mesh: "
    "keep nv, lon and lat (and lonc and latc) when you cut or combine the files."
)


def _degrees(res):
    return f"{res[0]:.3g} by {res[1]:.3g} degree "


def _number(value):
    return f"{value:,.0f}" if value >= 1000 else f"{value:.4g}"


def _range(pair):
    low, high = (_number(value) for value in pair)
    return low if low == high else f"{low} to {high}"


def approximate(record):
    return bool(record) and record["route"] == REGRIDDED


def speak_up(record):
    """What the terminal says of a mean while it is worked out: nothing, unless the user should know."""
    if record["route"] in (REGRIDDED, NONE):
        return statement(record)
    return ""


def statement(record, what="domain mean"):
    """How what ("domain mean" or "total") was worked out, in one plain sentence."""
    if not record:
        return NOT_RECORDED.format(what=what)
    if record["route"] == NONE:
        return f"There is no {what}: {record['why']}"
    verb = "sums each value multiplied by the area of its cell" if what == "total" else "is weighted by the areas of the model's cells"
    if record["route"] == REGRIDDED:
        text = (
            f"The {what} is approximate: the areas of the model's cells could not be worked out, so the output was regridded to a "
            f"regular {_degrees(record['res'])}longitude-latitude grid, which can lose cells beside land."
        )
    elif record["route"] == CORNERS and record.get("projection"):
        text = f"The {what} {verb}{_FROM[PROJECTION]}"
    else:
        text = f"The {what} {verb}{_FROM[record['route']]}"
    return text + (FIRST_REGRIDDED if record.get("first_regridded") else "")


def facts(record):
    """What a mean is of, for a user to check it: its cells, their area, and what was left out. "" if it was not looked at."""
    if not record or not record.get("cells"):
        return ""
    cells, area = record["cells"], record["area_km2"]
    varies = cells[0] != cells[1]
    text = f"It is of {_range(cells)} cells covering {_range(area)} km<sup>2</sup>"
    if record.get("times") == "first":
        text += " at the first time"
    elif varies:
        text += ", depending on which cells have values at each time"
    text += "."
    left = record.get("left_out") or {}
    parts = [
        f"{left[key]:,} {words}" for key, words in (
            ("copies", "repeat other cells, at the edges or the fold of the grid"),
            ("no_position", "have no position of their own in the files"), ("no_area", "have no area"),
        ) if left.get(key)
    ]
    if parts:
        text += f" Cells with values that were left out: {'; '.join(parts)}."
    if record.get("no_values"):
        text += f" {record['no_values']:,} cells have no value, such as those on land."
    return text


def text(record, what="domain mean"):
    """The statement and the facts."""
    return " ".join(x for x in (statement(record, what), facts(record)) if x)


def layers_text(records, what="domain mean"):
    """text of the records of several layers or types, {title: record}: once if they are all the same, else the statement once
    if that is, with the facts of each."""
    given = list(records.values())
    if not given:
        return ""
    if all(record == given[0] for record in given):
        return text(given[0], what)
    said = {statement(record, what) for record in given}
    if len(said) == 1:
        return " ".join([said.pop(), *(f"{title}: {facts(record)}" for title, record in records.items() if facts(record))])
    return " ".join(f"{title}: {text(record, what)}" for title, record in records.items())


def simulations_text(records, what="domain mean"):
    """What a comparison says: records is {simulation: {title: record}}."""
    ways = {statement(record, what) for layers in records.values() for record in layers.values()}
    out = [DIFFERENT] if len(ways) > 1 else []
    out.extend(f"**{sim}**: {layers_text(layers, what)}" for sim, layers in records.items() if layers)
    return " ".join(out)


def series_text(analyses, region=False):
    """What a page says of the means of a long-term or seasonal series: analyses is what INFO_FILE says of it, or
    {simulation: that} in a comparison."""
    def records(analysis):
        return {saved["title"]: saved.get("mean_method") for saved in analysis["layers"].values()}

    one = "layers" in analyses
    out = layers_text(records(analyses)) if one else simulations_text({sim: records(each) for sim, each in analyses.items()})
    first = analyses if one else next(iter(analyses.values()))
    meshes = {(record or {}).get("route") for each in ([analyses] if one else analyses.values()) for record in records(each).values()}
    return out + (" " + regions_text(first.get("regions_res"), meshes == {MESH}) if first["regions"] else "")


def community_text(series):
    """The same of a community's shares: series is what INFO_FILE says of them, or {simulation: that}."""
    one = "mean_method" in series or "seasonal" in series
    all_ = [series] if one else list(series.values())
    if one:
        out = layers_text(series.get("mean_method") or {"": None})
    else:
        out = simulations_text({sim: each.get("mean_method") or {"": None} for sim, each in series.items()})
    if not all_[0].get("regions"):
        return out
    meshes = {(record or {}).get("route") for each in all_ for record in (each.get("mean_method") or {"": None}).values()}
    return f"{out} {regions_text(all_[0].get('regions_res'), meshes == {MESH})}"


def overview_text(entries):
    """The paragraph of the overview's methods: entries is {what it is of (a variable, or a variable in a simulation): what
    INFO_FILE says of it}. "" if there are no means over the domain."""
    ways = {}
    for name, entry in entries.items():
        for kind in ("long_term", "seasonal"):
            for saved in ((entry.get(kind) or {}).get("layers") or {}).values():
                names = ways.setdefault(statement(saved.get("mean_method")), [])
                if name not in names:
                    names.append(name)
    if not ways and not any(entry.get("phenology") for entry in entries.values()):
        return ""
    text = (
        "**Domain means.** A mean over the domain counts each cell by its area, so that small cells do not count for as much as "
        "big ones. The areas are those in the model's files, or are worked out from what the files say of the grid. Each "
        "variable's page says how it was done, how many cells were used and the area they cover."
    )
    if len(ways) == 1:
        return f"{text} {next(iter(ways))}"
    return text + "".join(f" **{', '.join(names)}**: {way}" for way, names in ways.items())


def regions_text(res, mesh=False):
    return (REGIONS_MESH if mesh else REGIONS).format(res="" if not res else _degrees(res))


def columns(record):
    """The columns a results csv has of a record: how it was worked out in a word or two, the cells and their area (the most
    of any time)."""
    if not record:
        return {"method": "", "cells": np.nan, "area_km2": np.nan}
    route = record["route"]
    if route == CORNERS and record.get("projection"):
        route = PROJECTION
    if route == REGRIDDED:
        route = f"regridded to {_degrees(record['res']).strip()} grid"
    known = record.get("cells")
    return {"method": route, "cells": known[1] if known else np.nan, "area_km2": record["area_km2"][1] if known else np.nan}


# ---- making the record ----

# more values than this (cells times times) and only the first time's cells are counted
MOST_VALUES = 3e8


def route_of_cdo(path, key):
    """Where CDO found the areas of the cells of key's grid in path, a file it worked the mean out from without a warning."""
    from oceanval import extent

    with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
        variable = data[key]
        if any(word in data.variables for word in extent._attribute(variable, "cell_measures").split()):
            return AREAS
        found = extent.find(data, key)
        if found is None:
            return PROJECTION
        if found.lon.dims != found.lat.dims:
            return AXES
        bounds = [extent._attribute(one, "bounds") for one in (found.lon, found.lat)]
        if data.attrs.get("nctoolkit_fvcom"):
            # what nctoolkit's open_fvcom made of raw FVCOM output (see oceanval.fvcom)
            return MESH
        return CORNERS if all(name in data.variables for name in bounds) else PROJECTION


def count(ds, key, n_times, areas=None):
    """The facts of a record: what the mean of key in ds at its n_times is of, weighted by the areas in the file areas if it is
    given, else by CDO's (with nctoolkit, as the mean is). {} if they cannot be told, which costs the mean nothing."""
    from oceanval import cell_areas

    try:
        path = ds[0]
        with netcdf_lock.LOCK, xr.open_dataset(path, decode_times=False) as data:
            variable = data[key]
            values = int(np.prod(variable.shape))
        size = values // n_times
        work = ds.copy()
        with warnings.catch_warnings(record=True):
            warnings.simplefilter("always")
            few = n_times == 1 or values <= MOST_VALUES
            if not few:
                work.cdo_command("seltimestep,1")
            surface.finite_missing(work)
            work.cdo_command("setctomiss,nan")
            # on its own: in one chain, CDO 2.4.1's isMissval does not see what setctomiss made missing after a setmissval
            work.run()
            if areas is not None:
                work.cdo_command(f"setgridarea,{areas}")
            # each starts from _v: CDO keeps what starts from the areas the same at every time
            work.cdo_command(
                f"expr,'_v=isMissval({key})?missval({key}):1;_a=gridarea({key});area=_v*_a;"
                f"cells=_v*(_a>0);held=_v;'"
            )
            work.spatial_sum()
            work.set_precision("F64")
            work.run()
        with netcdf_lock.LOCK, xr.open_dataset(work[0], decode_times=False) as sums:
            area, cells, held = (np.nan_to_num(np.asarray(sums[name].values, dtype="float64").ravel()) for name in ("area", "cells", "held"))
        out = {
            "cells": [int(cells.min()), int(cells.max())],
            "area_km2": [float(area.min() / 1e6), float(area.max() / 1e6)],
            "no_values": int(max(size - held[0], 0)),
        }
        if not few:
            out["times"] = "first"
        dropped = int(held[0] - cells[0])
        if dropped > 0:
            out["left_out"] = cell_areas.left_out(path, key, dropped) if areas is not None else {"no_area": dropped}
        return out
    except Exception:  # noqa: BLE001 - the mean stands without them
        return {}
