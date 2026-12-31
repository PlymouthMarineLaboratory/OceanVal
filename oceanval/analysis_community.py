"""The phytoplankton community composition of analyze() and compare_simulations():
the share of each type of phytoplankton in their total, at the surface.

Each type is given as a model variable (its chlorophyll, for ERSEM P1_Chl to
P4_Chl, which ersem_types finds) and is worked out as a variable of its own is
(see oceanval.analysis): its surface climatology, and its seasonal series over
the domain, the regions and the stations. The shares are
the shares of those means (the share of the means, not the mean of the
shares, as Ciavatta et al. 2019 map them), so a month of little chlorophyll
counts for as little as it holds:

- maps: the share of each type in the annual mean and in each month's mean,
  and the dominant type, the one with the largest annual share;
- series: the share of each type in each month of the mean seasonal cycle
  (from the seasonal series), over the domain, each region and at each station.

The types' own results are kept beside the shares, as community_<type>_*.
"""

import os

import pandas as pd

from oceanval.quiet_nc import nc

# the report's page, and the key of the community in the oceanval window's grid of the run
KEY = "community"
TITLE = "Phytoplankton community composition"
# the variable of each file of shares, and of the file of the dominant type
SHARE = "share"
DOMINANT = "dominant"
# the netCDF files and CSV files of the shares
SHARE_FILE = "{key}_share_{period}.nc"
DOMINANT_FILE = "community_dominant_annual.nc"
SERIES_FILE = "community_{kind}.csv"

# ERSEM's four phytoplankton types and the names of their chlorophyll: FABM's, then those of ERSEM in
# NEMO before FABM and of its post-processing (see oceanval.variable_identify)
ERSEM_TYPES = (
    ("Diatoms", ("P1_Chl", "P1Chl", "P1chl")),
    ("Nanophytoplankton", ("P2_Chl", "P2Chl", "P2chl")),
    ("Picophytoplankton", ("P3_Chl", "P3Chl", "P3chl")),
    ("Microphytoplankton", ("P4_Chl", "P4Chl", "P4chl")),
)

# the colour of each type in the maps of the dominant type and in the series, in turn: safe for colour-blind
# readers. The hues are published colour-blind-safe ones (Paul Tol's red, blue, wine, indigo, teal, green and
# purple; Okabe and Ito's orange), wine and indigo moved into OKLCH lightness 0.44-0.77 with their hue
# kept; the sixth is a sky blue, as Tol's teal was too close to the land's grey (2026-12-28). They were chosen by measuring them (OKLab distance x100, under normal vision and protanopia,
# deuteranopia and tritanopia as Machado et al. 2009 simulate them), not by eye:
# - the first four (ERSEM's types) are the four of those hues furthest apart in every pair, as a map needs:
#   at least 15 under every kind of colour vision (ColorBrewer's Dark2, before, had 1.7 under deuteranopia);
# - in this order neighbours in the stacked series are at least 19 apart, and at least 13 for all eight;
# - each stands apart from the land (map_land.LAND) and the white around the maps by at least 15;
# - blue first, as the first type (ERSEM's diatoms) often covers most of a map.
# A colour bar or legend names each, as the light orange is under 3:1 contrast on white.
COLOURS = ("#0077BB", "#CC3311", "#E69F00", "#8B2557", "#493FA6", "#6699FF", "#117733", "#AA4499")


def colours(types):
    """The colour of each of types, in turn (COLOURS, starting again after the eighth).
    The figures take them from here, not from the results, so that a report made
    again from older results is drawn in these colours too."""
    return [COLOURS[number % len(COLOURS)] for number in range(len(types))]


def ersem_types(available):
    """ERSEM's phytoplankton types, {name: model variable}, if the output holds
    the chlorophyll of all four (in one of the ways ERSEM names it), else None."""
    available = set(available or ())
    for spelling in range(len(ERSEM_TYPES[0][1])):
        names = {name: options[spelling] for name, options in ERSEM_TYPES}
        if set(names.values()) <= available:
            return names
    return None


def type_key(name):
    """The key of a type's own results: community_<its variable_key>."""
    from oceanval.analysis import variable_key

    key = variable_key(name)
    return f"{KEY}_{key}" if key else ""


def check(community, simulations=None):
    """community, as analyze() (or compare_simulations(), of simulations, their
    names) is given it, checked: {"types": [{"name", "key", "model_variable"}],
    "start", "end"}, where model_variable is one model variable, or with
    simulations a dict of one for each. Raises ValueError saying what is wrong."""
    from oceanval.analysis import _year

    if not isinstance(community, dict):
        raise ValueError(
            'community must be a dict of "types" (the name of each type of phytoplankton and the model variable '
            'holding it), "start" and "end", e.g. {"types": {"Diatoms": "P1_Chl", "Nanophytoplankton": "P2_Chl"}, '
            '"start": 2000, "end": 2009}.'
        )
    unknown = sorted(set(community) - {"types", "start", "end"})
    if unknown:
        raise ValueError(f"community has {', '.join(repr(x) for x in unknown)}: give only types, start and end.")
    for part in ("start", "end"):
        if part not in community:
            raise ValueError(f"community has no {part} year.")
    start = _year(community["start"], "The start of community")
    end = _year(community["end"], "The end of community")
    if end < start:
        raise ValueError(f"The end of community, {end}, is before its start, {start}.")
    types = community.get("types")
    if not isinstance(types, dict) or len(types) < 2:
        raise ValueError(
            'community["types"] must be a dict of at least two types of phytoplankton, the name of each and the '
            'model variable holding it, e.g. {"Diatoms": "P1_Chl", "Nanophytoplankton": "P2_Chl"}.'
        )
    checked = []
    keys = {}
    for name, given in types.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError('Each type in community["types"] needs a name.')
        key = type_key(name)
        if not key:
            raise ValueError(f"The type {name!r} needs a letter or a digit in it, to name its files.")
        if key in keys:
            raise ValueError(
                f"The types {keys[key]!r} and {name!r} would name their files the same: give them names that differ "
                "by more than case and punctuation."
            )
        keys[key] = name
        if simulations is None and (not isinstance(given, str) or not given.strip()):
            raise ValueError(f"Give the model variable holding the type {name!r}.")
        checked.append({"name": name.strip(), "key": key, "model_variable": given})
    return {"types": checked, "start": start, "end": end}


def rows(community, variables_of=None):
    """The rows (as analysis.check_arguments makes them) that work out each type
    of a checked community as a variable: the surface climatology, and the
    seasonal series at the surface, of its years. variables_of
    gives each type's model variable, {type name: model variable}, if it is not
    the community's own (one simulation's of a comparison). Each row has
    "community": True, and its key is the type's."""
    from oceanval.analysis import check_arguments

    years = {"start": community["start"], "end": community["end"], "surface": True}
    variables = variables_of or {kind["name"]: kind["model_variable"] for kind in community["types"]}
    names = [kind["name"] for kind in community["types"]]
    made = check_arguments(
        {name: variables[name] for name in names},
        climatology={name: dict(years) for name in names},
        seasonal={name: dict(years) for name in names},
        defer_thickness=True,
    )
    for row, kind in zip(made, community["types"]):
        row["key"] = kind["key"]
        row["community"] = True
    return made


def check_rows(rows_of):
    """What is wrong with the located rows of the types (see rows), as lines:
    types in different units, whose shares would mean nothing, or some raw FVCOM
    output (on its own mesh) and some not."""
    problems = []
    if len({bool(row.get("fvcom")) for row in rows_of}) > 1:
        problems.append(
            "The types of phytoplankton of community must all be raw FVCOM output, or none of them."
        )
    units = {row["name"]: row.get("units") or "" for row in rows_of}
    if len(set(units.values())) > 1:
        problems.append(
            "The types of phytoplankton of community must all be in the same units, and they are not ("
            + "; ".join(f"{name}: {unit or 'none'}" for name, unit in units.items())
            + ")."
        )
    return problems


def _save(ds, path, units, long_name, variable):
    if os.path.exists(path):
        os.remove(path)
    ds.set_units({variable: units})
    ds.set_longnames({variable: long_name})
    ds.to_nc(path, zip=True)


def _merged(paths):
    """The files at paths, one variable each, merged into one dataset."""
    ds = nc.open_data(list(paths), checks=False)
    ds.merge()
    ds.run()
    return ds


def _pending_mesh(entries):
    """Whether the types are raw FVCOM output, whose climatologies analysis._work_out
    left as nctoolkit's open_fvcom worked them out (on CDO's unstructured grid), for
    their shares to be worked out with nctoolkit before all of them are put on the mesh."""
    return bool(entries[0]["climatology"]["layers"]["surface"].get("mesh_pending"))


def _put_on_mesh(results_dir, entries, names):
    """Put the types' climatologies and the files of names (the shares and the dominant
    type) on the FVCOM mesh, as OceanVal keeps raw FVCOM output's results (see
    oceanval.fvcom.on_mesh, which finds the FVCOM file each came from in its attributes)."""
    from oceanval import fvcom

    where = None
    for entry in entries:
        saved = entry["climatology"]["layers"]["surface"]
        for period in ("monthly", "annual"):
            where = fvcom.on_mesh(os.path.join(results_dir, saved[period]))
        saved.pop("mesh_pending", None)
        saved["mesh"] = where
    for name in names:
        fvcom.on_mesh(os.path.join(results_dir, name))
    return where


def share_maps(results_dir, types, entries, period):
    """Save the share of each type in the climatology's annual mean (period
    "annual") or each month's mean (period "monthly"): 100 times the type's
    mean over the sum of all the types' (missing where that is 0), each in a
    file of its own with the variable SHARE. Returns {type key: file name}."""
    paths = [os.path.join(results_dir, entry["climatology"]["layers"]["surface"][period]) for entry in entries]
    total = "+".join(kind["key"] for kind in types)
    saved = {}
    for kind in types:
        ds = _merged(paths)
        # CDO makes a division by 0 missing
        ds.cdo_command(f"-expr,'{SHARE}=100*{kind['key']}/({total});'")
        name = SHARE_FILE.format(key=kind["key"], period=period)
        _save(ds, os.path.join(results_dir, name), "%", f"{kind['name']}, % of the total", SHARE)
        saved[kind["key"]] = name
    return saved


def dominant_map(results_dir, types, entries):
    """Save the dominant type in each cell: the number (1 for the first of
    types, and so on) of the type with the largest share of the annual mean,
    the first of them if more than one, missing where every type is. Returns
    the file's name."""
    paths = [os.path.join(results_dir, entry["climatology"]["layers"]["surface"]["annual"]) for entry in entries]
    keys = [kind["key"] for kind in types]
    # the largest so far (_m), and which it is (_d), type by type
    lines = [f"_m1={keys[0]};", f"_d1=1+0*{keys[0]};"]
    for number, key in enumerate(keys[1:], start=2):
        lines.append(f"_d{number}=({key}>_m{number - 1})?{number}:_d{number - 1};")
        lines.append(f"_m{number}=({key}>_m{number - 1})?{key}:_m{number - 1};")
    lines.append(f"{DOMINANT}=_d{len(keys)};")
    ds = _merged(paths)
    ds.cdo_command("-expr,'" + "".join(lines) + "'")
    _save(ds, os.path.join(results_dir, DOMINANT_FILE), "1", "Dominant type of phytoplankton", DOMINANT)
    return DOMINANT_FILE


def _shares(frame, by, types):
    """frame of the series of each type (its "type" column, its "value"),
    as the share of each type, at each of by, in the sum of the types there:
    columns by + each type's name. A sum of 0, or one missing in any type,
    is missing."""
    wide = frame.drop_duplicates(by + ["type"]).set_index(by + ["type"])["value"].unstack("type")
    names = [kind["name"] for kind in types]
    wide = wide.reindex(columns=names)
    total = wide.sum(axis=1, min_count=len(names))
    total = total.where(total != 0)
    shares = wide.mul(100).div(total, axis=0)
    return shares.reset_index()


def share_series(results_dir, types, entries):
    """Save the share of each type in the mean seasonal cycle (each month of the
    year's mean over the years of the seasonal series), over the domain, each
    region and at each station. Returns {"seasonal": csv name, or None for output
    with one time a year, "regions": [...], "stations": {...}, "notes": [...],
    "mean_method": {type: how its domain means were worked out}, "regions_res"}."""
    found = {"seasonal": None, "regions": [], "stations": {}, "notes": [], "mean_method": {}, "regions_res": None}
    for kind in ("seasonal",):
        frames = []
        for spec, entry in zip(types, entries):
            saved = (entry.get(kind) or {}).get("layers", {}).get("surface")
            if not saved:
                break
            frame = pd.read_csv(os.path.join(results_dir, saved["csv"]))
            frame["type"] = spec["name"]
            frames.append(frame)
            found["regions"] = entry[kind]["regions"]
            found["regions_res"] = entry[kind].get("regions_res")
            found["mean_method"][spec["name"]] = saved.get("mean_method")
            found["stations"].update(entry[kind]["stations"])
            found["notes"] = sorted(set(found["notes"]) | set(entry[kind].get("notes") or []))
        if len(frames) != len(types):
            continue
        frame = pd.concat(frames, ignore_index=True)
        # the mean of each month of the year over the years of the series, then the shares of those means
        frame = frame.groupby(["kind", "name", "month", "type"], sort=False).value.mean().reset_index()
        by = ["kind", "name", "month"]
        order = list(dict.fromkeys(zip(frame.kind, frame.name)))
        out = _shares(frame, by, types)
        # the series in the order the types' were (the domain, the regions, the stations)
        out["_order"] = [order.index((k, n)) for k, n in zip(out.kind, out.name)]
        out = out.sort_values(["_order", by[-1]]).drop(columns="_order")
        name = SERIES_FILE.format(kind=kind)
        out.to_csv(os.path.join(results_dir, name), index=False)
        found[kind] = name
    return found


def work_out(community, entries, results_dir):
    """The shares of a checked community, whose types' entries (what
    analysis._work_out returned for each of their rows) are saved in
    results_dir. Returns what the analysis's info file says of the community."""
    types = community["types"]
    first = entries[0]
    climatology = first["climatology"]
    info = {
        "title": TITLE,
        "start": community["start"],
        "end": community["end"],
        "types": [
            {
                "name": kind["name"],
                "key": kind["key"],
                "model_variable": entry["model_variable"],
                "long_name": entry["long_name"],
                "colour": colour,
            }
            for kind, entry, colour in zip(types, entries, colours(types))
        ],
        "units": first["units"],
        "pattern": first["pattern"],
        "files": climatology["files"],
        "dates": climatology["dates"],
        "time_res_text": first["time_res_text"],
        "first": first["first"],
        "last": first["last"],
        "months": climatology["layers"]["surface"]["months"],
        "annual": share_maps(results_dir, types, entries, "annual"),
        "monthly": share_maps(results_dir, types, entries, "monthly"),
        "dominant": dominant_map(results_dir, types, entries),
        # the types' own results, as analyze() saves a variable's
        "entries": entries,
    }
    info["series"] = share_series(results_dir, types, entries)
    # raw FVCOM output: the shares were worked out by nctoolkit as for any grid, and are kept, and mapped, on its mesh
    info["mesh"] = None
    if _pending_mesh(entries):
        info["mesh"] = _put_on_mesh(
            results_dir, entries, [*info["annual"].values(), *info["monthly"].values(), info["dominant"]]
        )
    return info
