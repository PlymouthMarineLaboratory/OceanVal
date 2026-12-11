"""Compare simulations: compare_simulations().

Up to five simulations of the same variables are analysed with everything
analyze() can do (climatologies, phenology, long-term and seasonal series,
map changes and transects), and shown side by side in one HTML report, a
colour for each simulation.

Each simulation is analysed by the code analyze() uses, into a folder of its own:

    oceanval_simulation_comparison/report.html     a link to the report
    oceanval_simulation_comparison/results/        comparison.json, which says what
                                                   is in the results, a folder for
                                                   each simulation (named as its
                                                   name is in variable_key), and
                                                   unify, with what the simulations
                                                   share if their grids are unified
    oceanval_simulation_comparison/report/         the report's book

The simulations can be put on one grid (see oceanval.sim_unify), with a cell
missing in any of them missing in all, and masked to part of the domain by a
netCDF file (see oceanval.domain_mask), which is then the grid they all end on.

The oceanval window (see oceanval.sim_compare_app) writes a script calling
compare_simulations() and runs it.
"""

import datetime
import json
import os
import warnings
import webbrowser

from oceanval.quiet_nc import nc
import numpy as np

from oceanval import domain_mask as domain_mask_mod
from oceanval import analysis_community, extent, netcdf_lock, sim_fvcom, sim_unify
from oceanval.analysis import (
    BOTTOM,
    KINDS,
    LAYERED,
    SURFACE,
    WATER_COLUMN,
    INFO_FILE as INFO_FILE_OF_ANALYSIS,
    _remove,
    _say,
    _work_out,
    check_arguments,
    check_area,
    check_as_missing,
    community_page,
    first_step_of,
    locate_rows,
    require_thickness,
    second_step_of,
    save_info,
    tell_analyses,
    tell_community,
    tell_stage,
    tell_variable,
    thickness_data,
    variable_key,
)
from oceanval.matchall import _restores_nctoolkit_options

# the folder compare_simulations() puts everything in, in its out_dir, and what is in it
FOLDER = "oceanval_simulation_comparison"
RESULTS = "results"
REPORT = "report"
REPORT_LINK = "report.html"
UNIFY = "unify"
# where FVCOM output regridded to the grid of another simulation is kept (see oceanval.sim_fvcom)
FVCOM_REGRIDDED = "fvcom_regridded"
# the file in RESULTS that says what is in it
INFO_FILE = "comparison.json"
# the report's first page
LANDING = "000_overview"

MOST_SIMULATIONS = 5
# the colour of each simulation in the figures, in the order of the simulations:
# the Okabe-Ito colours, which can be told apart with any colour vision
COLOURS = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00"]
# the layer of a transect's vertical section (see analysis_transects)
LEVELS = "levels"

SIMULATION_KEYS = (
    "name", "sim_dir", "n_dirs_down", "exclude", "require", "time_shift", "thickness", "as_missing", "times_index"
)


def _listing(names):
    return ", ".join(repr(name) for name in names)


def check_simulations(simulations, thickness=None, time_shift=None, as_missing=None):
    """simulations, checked, as a list of

        {"name", "key", "sim_dir", "n_dirs_down", "exclude", "require",
         "time_shift", "thickness", "as_missing"}

    in order. simulations is a list of dicts, each with a "name" and a "sim_dir"
    (and "n_dirs_down", "exclude", "require", "time_shift", "thickness" and
    "as_missing", as analyze() has them), or a dict of those by name. Anything a
    simulation does not give is thickness, time_shift and as_missing here, 2
    directories down, and no filters. Raises ValueError saying what is wrong."""
    from oceanval import time_stamps

    if isinstance(simulations, dict):
        simulations = [{"name": name, **(given if isinstance(given, dict) else {"sim_dir": given})} for name, given in simulations.items()]
    if not isinstance(simulations, (list, tuple)) or not all(isinstance(x, dict) for x in simulations):
        raise ValueError(
            "simulations must be a list of dicts, each with a name and a sim_dir, "
            'e.g. [{"name": "Baseline", "sim_dir": "/data/base"}, {"name": "Warm", "sim_dir": "/data/warm"}].'
        )
    if len(simulations) < 2:
        raise ValueError("Give at least two simulations to compare.")
    if len(simulations) > MOST_SIMULATIONS:
        raise ValueError(f"At most {MOST_SIMULATIONS} simulations can be compared, and {len(simulations)} were given.")
    checked = []
    names = {}
    keys = {}
    for given in simulations:
        unknown = set(given) - set(SIMULATION_KEYS)
        if unknown:
            raise ValueError(f"A simulation has {', '.join(sorted(unknown))}, which is not something it can have.")
        name = given.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Each simulation needs a name.")
        name = name.strip()
        key = variable_key(name)
        if not key:
            raise ValueError(f"{name!r} needs a letter or a digit in it, to name its files.")
        if name in names or key in keys:
            raise ValueError(
                f"Two simulations are called {name!r}, or would name their files the same: "
                "give them names that differ by more than case and punctuation."
            )
        names[name] = True
        keys[key] = name
        sim_dir = given.get("sim_dir")
        if sim_dir is None or not str(sim_dir).strip():
            raise ValueError(f"Give the sim_dir of {name!r}, the directory its output is in.")
        sim_dir = os.path.abspath(os.path.expanduser(str(sim_dir)))
        if not os.path.isdir(sim_dir):
            raise ValueError(f"There is no directory {sim_dir}, the sim_dir of {name!r}.")
        try:
            n_dirs_down = int(given.get("n_dirs_down", 2))
            if n_dirs_down < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError(f"The n_dirs_down of {name!r} must be a whole number, 0 or more.") from None
        lists = {}
        for filtered in ("exclude", "require"):
            value = given.get(filtered)
            lists[filtered] = [value] if isinstance(value, str) else list(value or [])
        own_shift = given.get("time_shift", time_shift)
        if not time_stamps.valid(own_shift):
            raise ValueError(f"The time_shift of {name!r} must be None or a whole number of days, e.g. -1.")
        try:
            own_missing = check_as_missing(given.get("as_missing", as_missing))
        except ValueError as error:
            raise ValueError(f"{name!r}: {error}") from None
        times_index = given.get("times_index")
        if times_index is not None and not isinstance(times_index, (str, os.PathLike)):
            raise ValueError(f"The times_index of {name!r} must be the path of a file, or left out.")
        times_index = None if times_index is None else os.path.abspath(os.fspath(times_index))
        checked.append(
            {
                "name": name,
                "key": key,
                "sim_dir": sim_dir,
                "n_dirs_down": n_dirs_down,
                "exclude": lists["exclude"],
                "require": lists["require"],
                "time_shift": own_shift,
                "thickness": given.get("thickness", thickness),
                "as_missing": own_missing,
                "times_index": times_index,
            }
        )
    return checked


def check_variables(variables, names):
    """variables, as {variable name: {simulation name: model variable}},
    checked against the names of the simulations; a model variable alone, for a
    variable with the same one in every simulation, is taken to be that. Returns
    {simulation name: {variable name: model variable}}. Raises ValueError
    saying what is wrong."""
    if not isinstance(variables, dict) or not variables:
        raise ValueError(
            "variables must be a dict of the names to give the variables and, for each, the model variable "
            'holding it in each simulation, e.g. {"Temperature": {"Base": "thetao", "Warm": "votemper"}}.'
        )
    by_sim = {name: {} for name in names}
    problems = []
    for variable, given in variables.items():
        if isinstance(given, str):
            given = {name: given for name in names}
        if not isinstance(given, dict):
            problems.append(f"{variable!r} needs its model variable in each simulation, as a dict by simulation name.")
            continue
        unknown = [name for name in given if name not in names]
        if unknown:
            problems.append(f"{variable!r} has {_listing(unknown)}, which is not one of the simulations ({_listing(names)}).")
        absent = [name for name in names if not isinstance(given.get(name), str) or not given[name].strip()]
        if absent:
            problems.append(f"{variable!r} needs a model variable in {_listing(absent)}.")
        for name in names:
            if isinstance(given.get(name), str):
                by_sim[name][variable] = given[name]
    if problems:
        raise ValueError("\n".join(problems))
    return by_sim


def check_unit_conversions(unit_conversions, variables, names):
    """unit_conversions, as {variable name: {simulation name: (multiplier,
    adder)}}, checked against the variables and the simulations. It is given as
    {variable name: {simulation name: {"multiplier": m, "adder": a}}}, either
    left out for 1 and 0, and turns that simulation's values of the variable into
    the units of the first simulation's, as value x multiplier + adder. The first
    simulation is the one the others are converted into, so it has none. A
    conversion of 1 and 0 says that the units, though written otherwise, are the
    first simulation's. Raises ValueError saying what is wrong."""
    if unit_conversions is None:
        return {}
    if not isinstance(unit_conversions, dict):
        raise ValueError(
            "unit_conversions must be a dict of the variables to convert and, for each, the simulations whose values "
            'are converted into the first simulation\'s units, e.g. {"Temperature": {"Warm": {"multiplier": 1, '
            '"adder": -273.15}}}.'
        )
    checked = {}
    problems = []
    for variable, by_sim in unit_conversions.items():
        if variable not in variables:
            problems.append(f"unit_conversions has {variable!r}, which is not one of the variables ({_listing(variables)}).")
            continue
        if not isinstance(by_sim, dict):
            problems.append(f"The unit_conversions of {variable!r} must be a dict by simulation name.")
            continue
        for name, conversion in by_sim.items():
            if name not in names:
                problems.append(
                    f"The unit_conversions of {variable!r} have {name!r}, which is not one of the simulations ({_listing(names)})."
                )
                continue
            if name == names[0]:
                problems.append(
                    f"The unit_conversions of {variable!r} have {name!r}, the first simulation, whose units the others "
                    "are converted into: it cannot be converted itself."
                )
                continue
            unknown = set(conversion) - {"multiplier", "adder"} if isinstance(conversion, dict) else None
            if unknown is None or unknown:
                problems.append(f"The unit conversion of {variable!r} in {name!r} must be a dict of a multiplier and an adder.")
                continue
            values = []
            for key, default in (("multiplier", 1), ("adder", 0)):
                value = conversion.get(key, default)
                if isinstance(value, bool) or not isinstance(value, (int, float, np.integer, np.floating)) or not np.isfinite(value):
                    problems.append(f"The {key} of {variable!r} in {name!r} must be a number.")
                    break
                values.append(float(value))
            else:
                if values[0] <= 0:
                    problems.append(
                        f"The multiplier of {variable!r} in {name!r} must be more than 0: a change of units never "
                        "multiplies by 0 or a negative number."
                    )
                else:
                    # 1 and 0 too: units written otherwise, e.g. degree_Celsius for degC, that are the same
                    checked.setdefault(variable, {})[name] = tuple(values)
    if problems:
        raise ValueError("\n".join(problems))
    return checked


def describe_conversion(units, multiplier, adder, into):
    """A conversion of units as the report says it."""
    steps = []
    if multiplier != 1:
        steps.append(f"multiplied by {_number(multiplier)}")
    if adder:
        steps.append(f"{_number(abs(adder))} {'added' if adder > 0 else 'taken away'}")
    how = " and ".join(steps) if steps else "the same units, written otherwise"
    return f"from {units or 'no units'} into {into or 'no units'} ({how})"


def _number(value):
    return f"{value:g}" if value != int(value) or abs(value) >= 1e6 else str(int(value))


def layers_of(row):
    """The layers monthly_means_of (or daily_climatology_of) will be asked for
    row's variable in, in order: SURFACE, BOTTOM, the water column's, and LEVELS."""
    layers = set()
    for kind in LAYERED + ("map_changes",):
        if row[kind]:
            layers.update(row[kind]["layers"])
    if row["phenology"]:
        layers.add(SURFACE)
    for line in row["transects"]["lines"] if row["transects"] else []:
        if line["climatology"] or line["trends"]:
            layers.add(SURFACE)
        if line["vertical"] or line["vertical_trends"]:
            layers.add(LEVELS)
    order = [SURFACE, BOTTOM, *WATER_COLUMN, LEVELS]
    return [layer for layer in order if layer in layers]


def _thickness_of(thickness, thickness_for, row):
    if row["pattern"] not in thickness_for:
        thickness_for[row["pattern"]] = thickness_data(thickness, row["files"], row.get("as_missing"))
    return thickness_for[row["pattern"]]


def make_common_grid(unify, folder, sims, rows_by_sim, thickness_for):
    """Make what the simulations share, if their grids are unified: for each
    variable and layer, the mask and (for a baseline) the grid, in folder (see
    oceanval.sim_unify.prepare). Returns how many cells each variable's layers
    have in common, as {variable key: {layer: [shared cells, cells]}}."""
    cells = {}
    for number, row in enumerate(rows_by_sim[sims[0]["name"]]):
        cells[row["key"]] = {}
        tell_stage("grid", "working", row)
        for layer in layers_of(row):
            _say(f"Putting {row['name']} ({layer}) on one grid")
            fields = {}
            for sim in sims:
                own = rows_by_sim[sim["name"]][number]
                ds_thickness = _thickness_of(sim["thickness"], thickness_for[sim["name"]], own) if layer in WATER_COLUMN else None
                # the second time step, in case the first is empty (see analysis.second_step)
                fields[sim["name"]] = first_step_of(
                    own["files"], own, layer, own["levels"], ds_thickness, at=second_step_of(own)
                )
            cells[row["key"]][layer] = list(sim_unify.prepare(folder, unify, row["key"], layer, fields))
        tell_stage("grid", "done", row)
    return cells


def grid_of(path, name=None):
    """The longitudes and latitudes of model file path, as sim_unify._lonlat
    gives them, or None if they can not be told. A model file can be many GB,
    so CDO first writes one level of one time step of variable name (of every
    variable, if None) to a small file, and only that is opened: select reads
    only what it chooses."""
    data = extent.first_slice(path, name)
    return None if data is None else extent.lonlat(data)


def first_parts(rows_by_sim, sims):
    """The first file of the first variable of each simulation, and the model
    variable read from it (None if not known), by simulation name."""
    out = {}
    for sim in sims:
        row = rows_by_sim[sim["name"]][0]
        out[sim["name"]] = (row["files"][0], (row.get("parts") or [None])[0])
    return out


def _same_grid(rows_by_sim, sims):
    """Whether the simulations are on the same horizontal grid, as the first
    file of the first variable of each says: True, False, or None if it can not
    be told."""
    first = None
    try:
        for path, name in first_parts(rows_by_sim, sims).values():
            lonlat = grid_of(path, name)
            if lonlat is None:
                return None
            if first is None:
                first = lonlat
            elif not sim_unify.same_lonlat(first, lonlat):
                return False
        return True if len(sims) > 1 else None
    except Exception:
        return None


FVCOM_TEXT = (
    "The simulations are raw FVCOM output on one mesh of triangles, which is read as it is: they were not regridded "
    "or masked, and each was analysed on its own cells, which are the same in every simulation."
)


def fvcom_problems(rows_by_sim, names, unify, domain_mask, conversions):
    """What stops raw FVCOM output being compared, as a list of sentences (empty if
    nothing does, or if none of the output is FVCOM). It is compared on its own mesh
    (unify None): only with other FVCOM output, on the same mesh, never masked by a
    lon-lat file (domain_mask) or converted (unit_conversions). With a unify, a
    lon-lat box, it is regridded to it. FVCOM output with output that is not is
    regridded onto the grid of one of the others (or a box), and what stops that
    is told by sim_fvcom.problems_of."""
    from oceanval import fvcom as fvcom_mod

    is_fvcom = {name: any(row.get("fvcom") for row in rows_by_sim[name]) for name in names}
    if not any(is_fvcom.values()):
        return []
    if not all(is_fvcom.values()):
        # regridded onto the grid of one of the others (see oceanval.sim_fvcom)
        return sim_fvcom.problems_of(rows_by_sim, names, unify, domain_mask)
    problems = []
    if unify is not None:
        # regridded to a lon-lat box (see oceanval.sim_fvcom)
        problems.extend(sim_fvcom.problems_of(rows_by_sim, names, unify, None))
    if domain_mask is not None:
        problems.append(
            "domain_mask does not work with FVCOM output: a mesh cannot be masked by a lon-lat file, "
            "and the simulations are compared on their own cells or on the lon-lat box of unify."
        )
    if conversions:
        problems.append("unit_conversions do not work with FVCOM output: give the variable in the same units in every simulation.")
    meshes = {}
    for number, row in enumerate(rows_by_sim[names[0]]):
        own = {name: rows_by_sim[name][number] for name in names}
        parts = {name: fvcom_mod.location(r["files"][0], r["parts"]) for name, r in own.items()}
        if len(set(parts.values())) > 1:
            shown = ", ".join(f"{name}: {where}" for name, where in parts.items())
            problems.append(
                f"{row['name']} must be on the same part of the FVCOM mesh in every simulation, "
                f"and it is on the nodes of one and the elements of another ({shown})."
            )
            continue
        for name, r in own.items():
            path = r["files"][0]
            if path not in meshes:
                with netcdf_lock.LOCK:
                    meshes[path] = fvcom_mod.mesh_arrays(path)
        first = meshes[own[names[0]]["files"][0]]
        different = [name for name in names[1:] if not fvcom_mod.same_mesh(first, meshes[own[name]["files"][0]])]
        if different:
            problems.append(
                f"{row['name']}: the FVCOM mesh of {', '.join(different)} is not that of {names[0]}. FVCOM "
                "output is compared on its own cells, so every simulation must be on the same mesh."
            )
    return problems


def describe_mask(kept):
    """What the domain mask does, as a sentence for the report, or None for no mask."""
    if kept is None:
        return None
    return (
        "The domain was masked with a netCDF file: each simulation was regridded to the file's grid by nearest "
        "neighbour, and only the cells with a value of 1 in the file were kept, so all the simulations were "
        "compared over those cells, on the file's grid."
    )


@_restores_nctoolkit_options
def compare_simulations(
    simulations=None,
    variables=None,
    climatology=None,
    phenology=None,
    long_term=None,
    seasonal=None,
    transects=None,
    map_changes=None,
    stations=None,
    subregions=None,
    lon_lim=None,
    lat_lim=None,
    unify=None,
    domain_mask=None,
    unit_conversions=None,
    thickness=None,
    time_shift=None,
    as_missing=None,
    out_dir=".",
    cores=None,
    figure_code=False,
    view=True,
    name=None,
    community=None,
    skip_unfinished=True,
):
    """
    Compare up to five simulations of the same variables, with everything
    analyze() can do, in one HTML report: the simulations side by side, with a
    colour for each in the time series.

    Parameters
    -------------
    simulations : list
        The simulations, two to five, each a dict of "name" and "sim_dir" (the
        directory its output is in), and, if they are not the same as for the
        others, "n_dirs_down" (how many directories below sim_dir the output
        files are; default 2), "exclude", "require", "time_shift", "thickness"
        and "as_missing", as in analyze(), e.g.
        [{"name": "Base", "sim_dir": "/data/base"}, {"name": "Warm", "sim_dir": "/data/warm", "n_dirs_down": 1}].
        A simulation can also have a "times_index": the path of the times of its files already read, which
        the window's check of the dates leaves for the run so that the files' times are read once; any file
        that has changed since is read again, and a path that is not there means all are.
    variables : dict
        The variables to compare: the name to give each, and for each, the model
        variable holding it in each simulation, several summed as "a+b", e.g.
        {"Temperature": {"Base": "thetao", "Warm": "votemper"}}. A model variable
        alone is for a variable with the same one in every simulation. The
        simulations must give the variable in the same units as the first
        simulation, or be converted into them by unit_conversions.
    climatology, phenology, long_term, seasonal, transects, map_changes, stations, subregions, lon_lim, lat_lim :
        As in analyze(). Everything is the same for every simulation, and the
        years must be years that every simulation has.
    unify : dict or None
        What to do about the simulations being on different grids. None leaves
        each on its own. {"lon": [west, east], "lat": [south, north], "res":
        degrees} puts all of them on a lon-lat grid of that box and
        resolution (with nctoolkit's to_latlon). {"baseline": name} puts the
        others on the grid of simulation name (with nctoolkit's regrid). Either
        can also have "regrid": how they are regridded, one of "bil"
        (bilinear, the default), "nn" (nearest neighbour), "dis"
        (distance-weighted) or "con" (conservative), e.g. {"baseline": "Base",
        "regrid": "nn"}. In both, a cell with no value in any one simulation is
        missing in all of them (judged from each one's second time step, or its first
        if it has only one), so
        every simulation is compared over exactly the same cells. Raw FVCOM
        output, a mesh of triangles, is regridded (nearest neighbour, as matchup
        does) when unify is given, and is then ordinary output: onto the lon-lat
        box, or onto the grid of the baseline you name, which cannot be FVCOM. If
        every simulation is FVCOM, leaving unify out compares them on their
        own mesh (which must be the same), and only the lon-lat box can be
        given. Beside output on a grid, FVCOM must be regridded: if unify is left
        out, onto the grid of the first simulation that is not FVCOM (cropped to
        the mesh).
    domain_mask : str or None
        Compare only part of the domain: the path of a netCDF file with a single
        variable at a single time step, 1 in the cells wanted and 0 or missing
        elsewhere. Every simulation is regridded to the file's grid by nearest
        neighbour (after unify, if that is given) and only the cells of 1 are
        kept, so all the simulations end on the file's grid. A copy of the mask
        is kept in the results.
    unit_conversions : dict or None
        How to turn a simulation's values of a variable into the units the first
        simulation gives it in, as value x multiplier + adder, for each variable
        and simulation that needs it, e.g. {"Temperature": {"Warm": {"multiplier":
        1, "adder": -273.15}}} for a simulation in K compared with one in degC.
        The multiplier (default 1) must be more than 0, and the adder defaults to
        0: {"multiplier": 1, "adder": 0} says units written otherwise (e.g.
        degree_Celsius) are the first simulation's. The first simulation is never converted: its units are the ones the
        comparison is in. The values are converted as they are read, so every
        analysis (and a water column's integral) is of the converted values, and
        as_missing is in the simulation's own units.
    thickness, time_shift, as_missing :
        As in analyze(), for the simulations that do not give their own.
    out_dir : str
        The directory to save the comparison in: everything goes in a folder
        called oceanval_simulation_comparison in it, which replaces any already
        there.
    cores : int
        The number of cores nctoolkit may use. There is no default: you must
        say how many.
    figure_code : bool
        Give each figure in the report a "Copy code to reproduce figure"
        button. Default is False.
    view : bool
        Open the report in a web browser once it is built.
    name : str
        A name for this comparison, to add it to your OceanVal history, where the
        window's Tools & info > View previous work lists it with a link to its
        report. It must not be the name of another comparison of simulations
        there. Left out, the comparison is not added to the history.
    community : dict
        The phytoplankton community composition, as in analyze(), in every
        simulation, on a page of its own: "types", the name of each type of
        phytoplankton and the model variable holding it, one for every
        simulation or a dict of one for each (as in variables), and "start" and
        "end" years that every simulation has, e.g. {"types": {"Diatoms":
        "P1_Chl", "Nanophytoplankton": "P2_Chl"}, "start": 2000, "end": 2009}.
        With community, variables may be left out.
    skip_unfinished : bool
        If True (the default), files still being written by a simulation that
        is running are left out, as in analyze(), so runs can be compared while
        they are going. Set to False to read every file.

    Returns
    -------------
    str
        The path of the report's first page.
    """
    from oceanval import user_cache

    if isinstance(cores, bool) or not isinstance(cores, (int, np.integer)) or cores < 1:
        raise ValueError("Give cores, the number of cores OceanVal may use, a whole number of 1 or more.")
    if not isinstance(figure_code, (bool, np.bool_)):
        raise ValueError("figure_code must be True or False.")
    if not isinstance(skip_unfinished, (bool, np.bool_)):
        raise ValueError("skip_unfinished must be True or False.")
    # the cores the user gave are the ones nctoolkit uses for everything that follows
    nc.options(cores=int(cores))
    if simulations is None:
        raise ValueError("Give simulations, the two to five simulations to compare.")
    sims = check_simulations(simulations, thickness, time_shift, as_missing)
    names = [sim["name"] for sim in sims]
    if community is not None:
        community = analysis_community.check(community, simulations=names)
        # each type's model variable in each simulation, as a variable's is given
        community_by_sim = check_variables({kind["name"]: kind["model_variable"] for kind in community["types"]}, names)
    by_sim = check_variables(variables, names) if variables or community is None else {name: {} for name in names}
    conversions = check_unit_conversions(unit_conversions, variables or {}, names)
    unify = sim_unify.check_unify(unify, names)
    domain_mask = domain_mask_mod.check(domain_mask)
    out_dir = os.path.abspath(out_dir or ".")
    if os.path.isfile(out_dir):
        raise ValueError(f"out_dir, {out_dir}, is a file, not a directory.")
    user_cache.require_free_history_name("simcompare", name, os.path.join(out_dir, FOLDER, REPORT_LINK))

    # the same analyses of the same variables in every simulation, so the rows are the same in each
    rows_by_sim = {}
    for sim in sims:
        try:
            rows = check_arguments(
                by_sim[sim["name"]],
                climatology,
                phenology,
                sim["thickness"],
                sim["time_shift"],
                long_term,
                seasonal,
                transects,
                map_changes,
                # raw FVCOM output's is worked out from its mesh, so it is checked once the output is found
                defer_thickness=True,
                community=community is not None,
            )
        except ValueError as error:
            if "thickness" in str(error):
                raise ValueError(f"{sim['name']}: {error}") from None
            raise
        # the types of the community, worked out as variables are, after them
        if community is not None:
            rows = rows + analysis_community.rows(community, community_by_sim[sim["name"]])
        for row in rows:
            row["as_missing"] = sim["as_missing"]
        rows_by_sim[sim["name"]] = rows
    area = check_area(rows_by_sim[names[0]], subregions, lon_lim, lat_lim, stations)

    problems = []
    # the grid of the variables is shown from here, and each stage fills it
    tell_analyses(
        rows_by_sim[names[0]],
        simulations=len(sims),
        stages=("files", "grid") if unify is not None else ("files",),
    )
    tell_stage("files", "working")
    for sim in sims:
        try:
            locate_rows(
                rows_by_sim[sim["name"]],
                sim["sim_dir"],
                sim["n_dirs_down"],
                sim["exclude"],
                sim["require"],
                sim["time_shift"],
                sim["times_index"],
                skip_unfinished=bool(skip_unfinished),
            )
            require_thickness([row for row in rows_by_sim[sim["name"]] if not row.get("fvcom")], sim["thickness"])
        except ValueError as error:
            problems.extend(f"{sim['name']}: {line}" for line in str(error).splitlines())
        else:
            types = [row for row in rows_by_sim[sim["name"]] if row.get("community")]
            found = analysis_community.check_rows(types) if types else []
            problems.extend(f"{sim['name']}: {line}" for line in found)
            tell_stage("files", "done")
    if not problems:
        problems.extend(fvcom_problems(rows_by_sim, names, unify, domain_mask, conversions))
    fvcom_sims = sim_fvcom.names_on_mesh(rows_by_sim, names)
    # some of the simulations are FVCOM output and some are not: it is regridded to the grid of one of the others
    # (or to a box), and FVCOM output on its own is regridded to the box of unify, if there is one
    mixed = not problems and sim_fvcom.is_mixed(rows_by_sim, names)
    regridded = not problems and bool(fvcom_sims) and (mixed or unify is not None)
    fvcom = not problems and not regridded and any(row.get("fvcom") for row in rows_by_sim[names[0]])
    if regridded:
        unify = sim_fvcom.unify_of(unify, rows_by_sim, names)
    if not problems:
        for number, row in enumerate(rows_by_sim[names[0]]):
            # a community's shares are the same whatever the units of its types (one simulation's are checked alike)
            if row.get("community"):
                continue
            # a simulation converted is in the first one's units once it is read (see analysis._model_data)
            for name, (multiplier, adder) in conversions.get(row["name"], {}).items():
                own = rows_by_sim[name][number]
                own["convert"] = (multiplier, adder)
                own["units_given"] = own["units"]
                own["units"] = row["units"]
            units = {name: rows_by_sim[name][number]["units"] for name in names}
            if len({value for value in units.values() if value}) > 1:
                shown = "; ".join(f"{name}: {value or 'none'}" for name, value in units.items())
                problems.append(
                    f"{row['name']} is not in the same units in every simulation ({shown}): give unit_conversions "
                    f"to convert it into the units of {names[0]}."
                )
    if unify is not None and not problems:
        for number, row in enumerate(rows_by_sim[names[0]]):
            counts = {
                name: rows_by_sim[name][number]["levels"]
                for name in names
                if not (regridded and name in fvcom_sims)
            }
            if LEVELS in layers_of(row) and len(set(counts.values())) > 1:
                problems.append(
                    f"The vertical transects of {row['name']} need the same number of levels in every simulation to "
                    f"share a grid, and they have {', '.join(f'{name}: {count}' for name, count in counts.items())}."
                )
    if problems:
        raise ValueError("\n".join(problems))

    # any comparison there before is replaced, as analyze() replaces its analysis
    folder = os.path.join(out_dir, FOLDER)
    _remove(folder)
    results_dir = os.path.join(folder, RESULTS)
    os.makedirs(results_dir)

    thickness_for = {name: {} for name in names}
    cells = None
    if regridded:
        # regridding the FVCOM output is the first of putting each variable on one grid
        tell_stage("grid", "working")
        sim_fvcom.regrid_rows(
            rows_by_sim, sims, unify, os.path.join(results_dir, FVCOM_REGRIDDED), layers_of, int(cores)
        )
    if unify is not None:
        unify_dir = os.path.join(results_dir, UNIFY)
        os.makedirs(unify_dir)
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r".* missing in the dataset")
            cells = make_common_grid(unify, unify_dir, sims, rows_by_sim, thickness_for)
        for sim in sims:
            for row in rows_by_sim[sim["name"]]:
                row["unify"] = sim_unify.row_unify(unify, unify_dir, sim["name"])
    # the mask is kept with the results, and every simulation ends on its grid
    mask_kept = domain_mask_mod.keep(domain_mask, results_dir)
    if mask_kept is not None:
        mask_kept["variable"] = domain_mask_mod.inspect(mask_kept["path"])[0].name
        for sim in sims:
            for row in rows_by_sim[sim["name"]]:
                row["domain_mask"] = mask_kept
    # raw FVCOM output has been checked to be on one mesh
    same_grid = True if unify is not None or mask_kept is not None or fvcom else _same_grid(rows_by_sim, sims)

    from oceanval import __version__, analysis_report, sim_report

    created = datetime.datetime.now().isoformat(timespec="seconds")
    # each simulation's results are laid out as analyze()'s are, so that the figures of analysis_plots can draw them
    sim_infos = {
        sim["name"]: {
            "version": 1,
            "oceanval": __version__,
            "created": created,
            "sim_dir": sim["sim_dir"],
            "n_dirs_down": sim["n_dirs_down"],
            "exclude": sim["exclude"],
            "require": sim["require"],
            "thickness": sim["thickness"],
            "time_shift": sim["time_shift"] or 0,
            "as_missing": sim["as_missing"],
            "subregions": area["subregions"],
            "lon_lim": area["lon_lim"],
            "lat_lim": area["lat_lim"],
            "stations": {name: {"lon": lon, "lat": lat} for name, (lon, lat) in area["stations"].items()},
            "figure_code": bool(figure_code),
            # whether any variable is raw FVCOM output, mapped on its own mesh
            "fvcom": any(row.get("fvcom") for row in rows_by_sim[sim["name"]]),
            # each variable's, as it is worked out
            "variables": [],
            "community": None,
        }
        for sim in sims
    }
    colours = {name: COLOURS[number] for number, name in enumerate(names)}
    variables_info = []
    info = {
        "version": 1,
        "oceanval": __version__,
        "created": created,
        "simulations": [{k: v for k, v in sim.items()} for sim in sims],
        "colours": colours,
        "unify": unify,
        "unit_conversions": {
            variable: {name: {"multiplier": m, "adder": a} for name, (m, a) in by_sim.items()}
            for variable, by_sim in conversions.items()
        },
        "unify_text": FVCOM_TEXT
        if fvcom
        else sim_unify.describe(unify) + (" " + sim_fvcom.describe(fvcom_sims, unify, mixed) if regridded else ""),
        "domain_mask": None if mask_kept is None else os.path.relpath(mask_kept["path"], results_dir),
        "domain_mask_text": describe_mask(mask_kept),
        "same_grid": same_grid,
        "shared_cells": cells,
        "subregions": area["subregions"],
        "lon_lim": area["lon_lim"],
        "lat_lim": area["lat_lim"],
        "stations": {name: {"lon": lon, "lat": lat} for name, (lon, lat) in area["stations"].items()},
        "figure_code": bool(figure_code),
        "fvcom": fvcom,
        "fvcom_regridded": fvcom_sims if regridded else [],
        "variables": variables_info,
        # the phytoplankton community composition, once it is worked out
        "community": None,
    }

    # each variable's page is built as soon as every simulation's is worked
    # out, while the next is (see oceanval.analysis_report); the types of the
    # community are after the variables, and its page is the last
    rows = [row for row in rows_by_sim[names[0]] if not row.get("community")]
    book = analysis_report.InterimBook(
        folder, len(rows) + (1 if community is not None else 0), sim_report.templates(), what="comparison"
    )
    book.start()
    # each analysis is told once for each simulation
    for sim in sims:
        os.makedirs(os.path.join(results_dir, sim["key"]))
    masks_for = {}
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r".* missing in the dataset")
            # a variable at a time, in each simulation, so that its page can be built
            for number, row in enumerate(rows):
                tell_variable(row, "working")
                entries = {}
                for sim in sims:
                    _say(f"Working out {row['name']} in the simulation {sim['name']}")
                    # a comparison also shows the vertical climatology of each month
                    rows_by_sim[sim["name"]][number]["monthly_sections"] = True
                    entries[sim["name"]] = _work_out(
                        rows_by_sim[sim["name"]][number],
                        os.path.join(results_dir, sim["key"]),
                        sim["thickness"],
                        thickness_for[sim["name"]],
                        sim["time_shift"],
                        area,
                        masks_for,
                    )
                tell_variable(row, "done")
                first = entries[names[0]]
                variables_info.append(
                    {
                        "name": row["name"],
                        "key": row["key"],
                        "long_name": first["long_name"],
                        "units": first["units"],
                        "kinds": [kind for kind in KINDS if first.get(kind)],
                        "model_variables": {name: rows_by_sim[name][number]["model_variable"] for name in names},
                        # the simulations whose values were converted into the first's units
                        "conversions": {
                            name: {
                                "from": rows_by_sim[name][number]["units_given"],
                                "multiplier": rows_by_sim[name][number]["convert"][0],
                                "adder": rows_by_sim[name][number]["convert"][1],
                                "text": describe_conversion(
                                    rows_by_sim[name][number]["units_given"],
                                    *rows_by_sim[name][number]["convert"],
                                    first["units"],
                                ),
                            }
                            for name in names
                            if rows_by_sim[name][number].get("convert")
                        },
                        "sims": entries,
                    }
                )
                # what the variable's page, and the overview, read
                for sim in sims:
                    sim_infos[sim["name"]]["variables"].append(entries[sim["name"]])
                    save_info(os.path.join(results_dir, sim["key"]), INFO_FILE_OF_ANALYSIS, sim_infos[sim["name"]])
                save_info(results_dir, INFO_FILE, info)
                book.add(number + 1, variables_info[-1])
            if community is not None:
                tell_community("working")
                own = {}
                for sim in sims:
                    _say(f"Working out the phytoplankton community composition in the simulation {sim['name']}")
                    sim_folder = os.path.join(results_dir, sim["key"])
                    entries = [
                        _work_out(row, sim_folder, sim["thickness"], thickness_for[sim["name"]], sim["time_shift"], area, masks_for)
                        for row in rows_by_sim[sim["name"]][len(rows):]
                    ]
                    own[sim["name"]] = analysis_community.work_out(community, entries, sim_folder)
                    sim_infos[sim["name"]]["community"] = own[sim["name"]]
                    save_info(sim_folder, INFO_FILE_OF_ANALYSIS, sim_infos[sim["name"]])
                first = own[names[0]]
                info["community"] = {
                    "title": first["title"],
                    "start": first["start"],
                    "end": first["end"],
                    "units": first["units"],
                    "types": [{k: kind[k] for k in ("name", "key", "colour")} for kind in first["types"]],
                    "sims": own,
                }
                tell_community("done", simulations=len(sims))
                save_info(results_dir, INFO_FILE, info)
                book.add(len(rows) + 1, community_page())
    except BaseException as error:
        # the pages of the variables worked out are kept
        book.stop(now=not isinstance(error, Exception))
        raise

    _say("Finishing the report")
    landing = book.finish()
    for sim in sims:
        user_cache.record_sim_dir(sim["sim_dir"])
    user_cache.keep_work("simcompare", name, os.path.join(folder, REPORT_LINK), landing)
    _say(f"The comparison is in {folder}: open {os.path.join(folder, REPORT_LINK)} to see the report")
    if view:
        webbrowser.open("file://" + os.path.abspath(landing))
    return landing


def load(results_dir):
    """What compare_simulations() saved in results_dir (see INFO_FILE)."""
    with open(os.path.join(results_dir, INFO_FILE)) as file:
        return json.load(file)
