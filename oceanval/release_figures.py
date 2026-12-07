"""Which report figures and analyses are in this release of OceanVal.

``release_figures.csv`` (beside this file) has one row per item of
``oceanval.report_items.ITEMS``: Kind (gridded, point or summary), Figure name
(the item's id) and In release (Y or N). To stage a release, set a figure to N:
the OceanVal app then does not offer it and the app's reports do not draw it.
A figure that is Y is offered, on a tile marked amber as in development.

A row of Kind "variable" stages a whole variable of the catalogues (Figure name is
the variable, e.g. stratification). One that is N is hidden: the windows do not
offer it, create_recipes() writes no recipe of it, the Info panel does not list it,
and the figures of its own page (those whose report_items condition is the
variable) are not offered. It is hidden, not disabled: a script that names one of
its recipes still runs.

The figures in ALWAYS were in OceanVal before the phased release, or have since
left development: they are not in the file, are always offered, and are never
amber. Those in DETAILED_ONLY are among them but only the detailed report has them.
"""

import csv
import functools
import importlib.resources

from oceanval import report_items

FILE = "release_figures.csv"

# the figures OceanVal had before the release was staged, and those out of development
# since: always in, never in the file
ALWAYS = (
    "clim_map", "bias_map", "density_scatter", "seasonal_cor_map", "monthly_maps", "spatial_cor_table",
    "taylor", "bias_table", "spatial_table", "temporal_maps", "temporal_table",
    "locations_map", "mean_map", "point_bias_map", "scatter", "stats_table", "regression_table",
    "depth_locations_map", "depth_table", "point_profiles", "depth_performance",
    "mean_profiles", "transect_map", "transect_surface", "transect_section", "global_totals",
    "depth_maps", "zonal_lines", "hovmoller_clim", "regional_cycle",
    "peak_month", "regional_map", "regional_table", "zonal_sections",
    "depth_level_table", "hovmoller_years", "global_series",
)

# the figures of ALWAYS out of development since the release was staged that a concise
# report still leaves out, as it did while they were in development
DETAILED_ONLY = ("density_scatter", "mean_profiles", "transect_map", "transect_surface", "transect_section",
                 "global_totals", "depth_maps", "zonal_lines",
                 "hovmoller_clim", "regional_cycle", "peak_month",
                 "regional_map", "regional_table", "zonal_sections", "depth_level_table",
                 "hovmoller_years", "global_series")


# the Kind of a row that stages a whole variable, not a figure
VARIABLE = "variable"


@functools.lru_cache(maxsize=1)
def _rows():
    path = importlib.resources.files("oceanval").joinpath(FILE)
    with open(path, newline="", encoding="utf-8") as file:
        return tuple(
            (row["Kind"].strip().lower(), row["Figure name"].strip(), row["In release"].strip().upper())
            for row in csv.DictReader(file)
        )


def _table():
    """The figures' rows: {id: (kind, flag)}."""
    return {name: (kind, flag) for kind, name, flag in _rows() if kind != VARIABLE}


def _variables():
    """The variables' rows: {variable: flag}."""
    return {name: flag for kind, name, flag in _rows() if kind == VARIABLE}


def hidden_variables():
    """The variables marked N: nothing offers them (see the module's docstring)."""
    return {name for name, flag in _variables().items() if flag == "N"}


def problems():
    """What is wrong with the file, as a list of sentences (empty if it is right)."""
    found = []
    table = _table()
    for name, (kind, flag) in table.items():
        if name not in report_items.BY_ID:
            found.append(f"{name} is not a figure of the report")
        elif name in ALWAYS:
            found.append(f"{name} is always in the release: take it out of {FILE}")
        elif kind != report_items.BY_ID[name].page:
            found.append(f"{name} is {report_items.BY_ID[name].page}, not {kind}")
        if flag not in ("Y", "N"):
            found.append(f"{name}: In release must be Y or N, not {flag!r}")
    found += [f"{item} is not in {FILE}" for item in report_items.ids() if item not in table and item not in ALWAYS]
    # not "from oceanval import create_recipes": that name is the function, and it imports this module
    from oceanval.create_recipes import RECIPE_VARIABLES

    for name, flag in _variables().items():
        if name not in RECIPE_VARIABLES:
            found.append(f"{name} is not a variable of the catalogues")
        if flag not in ("Y", "N"):
            found.append(f"{name}: In release must be Y or N, not {flag!r}")
    return found


def in_release():
    """The ids of the figures marked Y, and those always in, but those of the page of a
    variable that is hidden. One missing from the file is not in the release."""
    marked = {name for name, (_, flag) in _table().items() if flag == "Y" and name in report_items.BY_ID}
    hidden = hidden_variables()
    return {name for name in marked | set(ALWAYS) if not hidden.intersection(report_items.BY_ID[name].when)}


def in_development():
    """The ids of the figures in the release that are still in development (amber): those marked Y."""
    return in_release() - set(ALWAYS)


def not_released():
    """The ids of the figures that are not in the release, in the order of report_items.ids()."""
    released = in_release()
    return [item for item in report_items.ids() if item not in released]


# the figures of a page OceanVal did not have before the phased release (the
# stratification page), which a concise report keeps: without them the page
# would be empty. Its map of the casts is the detailed report's, as a point
# page's map of the matchups is. Dissolved iron's own figures are kept too, as
# they are what its page is for
CONCISE_NEW_PAGES = ("strat_seasonal", "strat_maps", "strat_scatter", "strat_table",
                     "iron_sampling", "iron_profiles", "iron_layer_maps")


def detailed_only():
    """The ids of the figures a concise report leaves out: those OceanVal did not
    have before the phased release (the others in ALWAYS are the concise report's),
    but for those of a page that is new since (CONCISE_NEW_PAGES), and those out of
    development that are the detailed report's alone (DETAILED_ONLY)."""
    return [
        item for item in report_items.ids()
        if (item not in ALWAYS and item not in CONCISE_NEW_PAGES) or item in DETAILED_ONLY
    ]
