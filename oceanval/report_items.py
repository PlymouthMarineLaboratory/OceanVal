"""The figures and analyses of a validation report, which validate()'s omit
leaves out.

Each item is a figure or table (with the text that leads up to it) on one
kind of page: a gridded matchup's, a point matchup's or the summary's. Its
id is unique across the three, so a list of ids is never ambiguous. The
report's notebooks ask for each by wanted("id") (chunk_start.pytemplate),
or, in an R cell, by a show_... flag set from it.

An item that is left out is only not shown: everything another page reads
(the annual means, the temporal correlations, the regional and depth
summaries) is still written, so the summary and compare() are unchanged.

The oceanval window shows the items as boxes the user can remove (the
report pages of view-validate), from as_json().
"""

from collections import namedtuple

from oceanval import selection

# the pages a report has for each matchup, and the summary page
GRIDDED = "gridded"
POINT = "point"
SUMMARY = "summary"
PAGES = (GRIDDED, POINT, SUMMARY)

# omit's key for the summary page, beside the matchups' keys
SUMMARY_KEY = "summary"

# omit as a list is normalised to a dict with this key, for every page
EVERY_PAGE = "*"

# when an item can be on its page, each of its conditions (none for always):
# seasonal (the observations have more than one month), subregions
# (validate's subregions), vertical (the matchup is through the water
# column), transect (validate's transect), all_layer (a point matchup
# through the water column), gridded (the report has a gridded matchup),
# depths (a point or gridded matchup through the water column).
# And what the variable and dataset allow (oceanval.option_profiles): seasonal
# is also false for observations of one annual value (GLODAP), series is for
# months of many years (not a climatology), in a matchup of more than one year
# (its years, or more than 12 time steps), flux is for a flux per area (which
# has a total over the cells), and totals is for a flux, or a concentration
# through the water column (an inventory)
# stratification is a stratification matchup (whose page is its own, of the
# measures of each cast: oceanval.stratification), and values any other point
# matchup, whose page is of the values matched. iron is a dissolved iron matchup
# (its page is a point page with figures of its own: data/iron_template.ipynb).
WHEN = ("seasonal", "subregions", "vertical", "transect", "all_layer", "gridded", "depths",
        "series", "flux", "totals", "stratification", "values", "iron")

Item = namedtuple("Item", ["id", "page", "label", "text", "when"])

ITEMS = [
    # a gridded matchup's page
    Item("clim_map", GRIDDED, "Annual mean maps",
         "Maps of the annual mean in the model and the observations.", ()),
    Item("bias_map", GRIDDED, "Annual bias map",
         "A map of the annual mean bias, model minus observations.", ()),
    Item("density_scatter", GRIDDED, "Density scatter plot of model vs. observations",
         "Every matched grid cell and month, and each cell's annual means, modelled against observed, as the "
         "number of values in each bin, with r, the bias and the RMSD; and each month of the year, with 12 months.",
         ()),
    Item("spatial_cor_table", GRIDDED, "Spatial correlation table",
         "The spatial correlation of the model and observations, for the annual mean and each month.",
         ()),
    Item("seasonal_cor_map", GRIDDED, "Seasonal correlation between model and observations map",
         "The correlation of the model's and observations' monthly climatologies in each grid cell.",
         ("seasonal",)),
    Item("monthly_maps", GRIDDED, "Monthly maps of models vs. observations",
         "Model, observation and difference maps for each month.", ("seasonal",)),
    Item("peak_month", GRIDDED, "Month of the peak map",
         "Maps of the month of the climatological maximum (for oxygen, the annual low) in the model and the "
         "observations, and how many months apart they are (with 12 months).", ("seasonal",)),
    Item("zonal_lines", GRIDDED, "Zonal means of annual means of model vs. observations",
         "The annual mean averaged over longitude, model and observations, against latitude.", ()),
    Item("hovmoller_clim", GRIDDED, "Zonal means of monthly model vs. observations heatmaps",
         "The zonal mean in each month of the climatology, by latitude (with 12 months).", ("seasonal",)),
    Item("hovmoller_years", GRIDDED, "Zonal means of model vs. observations across all timesteps",
         "The zonal mean in every month matched up, by latitude (for matchups of more than 12 months).",
         ("seasonal", "series")),
    Item("global_series", GRIDDED, "Total over the area matched",
         "The flux summed over the grid cells matched up in each month, with published ranges of the global "
         "total where known.", ("flux",)),
    Item("regional_map", GRIDDED, "Map of the regions",
         "A map of each region the matchup is summarised in.", ("subregions",)),
    Item("regional_cycle", GRIDDED, "Regional seasonal cycles",
         "The seasonal cycle of the model and observations in each region.", ("subregions", "seasonal")),
    Item("regional_table", GRIDDED, "Regional summary table",
         "Bias, RMSD and correlation in each region.", ("subregions",)),
    Item("zonal_sections", GRIDDED, "Depth-latitude sections",
         "Zonal mean sections through the water column, and their bias.", ("vertical",)),
    Item("depth_level_table", GRIDDED, "Statistics at each depth",
         "Bias, RMSD, correlation and the normalised standard deviation at up to ten depth levels of the "
         "observations, from the surface to the deepest.",
         ("vertical",)),
    Item("mean_profiles", GRIDDED, "Mean profiles",
         "The area-weighted mean profile of the model and the observations, for the domain and each region.",
         ("vertical",)),
    Item("depth_maps", GRIDDED, "Maps at depth",
         "Maps of the annual mean and its bias at fixed depths (validate's map_depths).", ("vertical",)),
    Item("transect_map", GRIDDED, "Transect map",
         "A map of the transect.", ("transect",)),
    Item("transect_surface", GRIDDED, "Values along the transect",
         "The monthly climatology of the model and observations along the transect.", ("transect", "seasonal")),
    Item("transect_section", GRIDDED, "Section along the transect",
         "The annual mean through the water column along the transect.", ("transect", "vertical")),
    # a point matchup's page
    Item("locations_map", POINT, "Map of the matchups",
         "Where the observations matched up with the model are.", ("values",)),
    Item("mean_map", POINT, "Map of average values",
         "The average model and observed values at each place, if the data have no months.", ("values",)),
    Item("point_bias_map", POINT, "Bias map",
         "The model's bias at each observation, for each month.", ("values",)),
    Item("scatter", POINT, "Model versus observations",
         "Scatter plots of the model against the observations, overall and for each month.", ("values",)),
    Item("stats_table", POINT, "Summary statistics table",
         "Bias, RMSD, correlation and the number of observations, overall and for each month.",
         ("values",)),
    Item("regression_table", POINT, "Regression table",
         "A linear regression of the observations on the model, overall and for each month.", ("values",)),
    Item("depth_locations_map", POINT, "Map of the matchups at each depth",
         "Where the observations are, in each depth range.", ("all_layer", "values")),
    Item("depth_table", POINT, "Depth summary table",
         "Bias, RMSD and correlation in each depth range.", ("all_layer", "values")),
    Item("point_profiles", POINT, "Mean profiles",
         "The mean of the model and the observations in each depth range.", ("all_layer", "values")),
    # a dissolved iron matchup's page (data/iron_template.ipynb), after the point page's own
    Item("iron_sampling", POINT, "When the observations were taken",
         "The number of observations each year, by source, and in each calendar month, by hemisphere.", ("iron",)),
    Item("iron_profiles", POINT, "Regional median profiles",
         "The median of the model and the observations at each depth, and their 25-75 % range, in each ocean "
         "region, the shelf left out.", ("iron",)),
    Item("iron_layer_maps", POINT, "Depth-layer maps",
         "The median of the observations and of the model in each 2° cell of four depth layers, on a log scale, "
         "the shelf left out.", ("iron",)),
    # a stratification matchup's page (oceanval.stratification)
    Item("strat_locations_map", POINT, "Map of the casts",
         "Where the casts compared with the model are (the detailed report only).", ("stratification",)),
    Item("strat_seasonal", POINT, "Seasonal cycle of stratification",
         "The mean of each measure (surface minus bottom temperature, potential energy anomaly, mixed layer depth) "
         "over the casts of each month, observed and modelled.", ("stratification",)),
    Item("strat_maps", POINT, "Summer stratification maps",
         "Maps of the summer's surface minus bottom temperature in the model and the observations, and the bias.",
         ("stratification",)),
    Item("strat_scatter", POINT, "Model versus observations, cast by cast",
         "Each cast's measures in the model against those observed.", ("stratification",)),
    Item("strat_table", POINT, "Statistics and agreement tables",
         "The bias, RMSD and correlation of each measure, and how often the model and the observations agree on "
         "whether a cast is stratified.", ("stratification",)),
    # the summary page
    Item("taylor", SUMMARY, "Taylor diagram",
         "A Taylor diagram of the gridded matchups' annual means at the sea surface.", ("gridded",)),
    Item("bias_table", SUMMARY, "Bias table",
         "The model and observed spatial means of each gridded matchup, and the bias.", ("gridded",)),
    Item("spatial_table", SUMMARY, "Spatial performance table",
         "The spatial correlation and RMSD of each gridded matchup.", ("gridded",)),
    Item("temporal_maps", SUMMARY, "Temporal correlation maps",
         "Maps of the seasonal correlation of each gridded matchup.", ("gridded", "seasonal")),
    Item("temporal_table", SUMMARY, "Temporal correlation table",
         "The spatial mean of each gridded matchup's seasonal correlation.", ("gridded", "seasonal")),
    Item("global_totals", SUMMARY, "Totals table",
         "Each gridded matchup's flux or inventory summed over the cells matched up, with published ranges "
         "of the global total.", ("gridded", "totals")),
    Item("depth_performance", SUMMARY, "Performance across depths",
         "A map of the point matchups at each depth range, and RMSD, bias and correlation tables of the point and "
         "gridded matchups through the water column.",
         ("depths",)),
]

BY_ID = {item.id: item for item in ITEMS}


def ids(page=None):
    """The items' ids, in the order of their pages, or of one page."""
    return [item.id for item in ITEMS if page is None or item.page == page]


def as_json():
    """The items, as the oceanval window takes them."""
    return [item._asdict() for item in ITEMS]


def _check_ids(value, name):
    if isinstance(value, str):
        value = [value]
    if isinstance(value, dict) or not hasattr(value, "__iter__"):
        raise ValueError(f"{name} must be a list of figure ids, e.g. ['monthly_maps']")
    found = []
    for item in value:
        if item not in BY_ID:
            raise ValueError(
                f"{name}: {item!r} is not a figure or analysis of the report. The ids are "
                f"{', '.join(ids())}"
            )
        if item not in found:
            found.append(item)
    return found


def check_omit(omit):
    """omit, validate's, checked: None for nothing left out, or a dict of
    each key (EVERY_PAGE for a list, a matchup's key as variables takes it,
    or SUMMARY_KEY) and the ids it leaves out. Raises ValueError if it
    cannot be used. What the keys pick is checked with check_against, once
    the matchups are there."""
    if omit is None:
        return None
    if not isinstance(omit, dict):
        found = sorted(_check_ids(omit, "omit"), key=ids().index)
        return {EVERY_PAGE: found} if found else None
    checked = {}
    for key, value in omit.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError(f'omit\'s keys must be matchups ("variable/source") or "summary", not {key!r}')
        key = key.strip()
        if key == EVERY_PAGE:
            name = "omit"
        elif key.lower() == SUMMARY_KEY:
            key = SUMMARY_KEY
            name = "omit['summary']"
        else:
            # a matchup, as variables takes it
            key = selection.check_variables([key], name="omit")[0]
            name = f"omit[{key!r}]"
        found = _check_ids(value, name)
        if key == SUMMARY_KEY:
            wrong = [item for item in found if BY_ID[item].page != SUMMARY]
            if wrong:
                raise ValueError(
                    f"{name}: {', '.join(wrong)} are not on the summary page, whose figures "
                    f"are {', '.join(ids(SUMMARY))}"
                )
        elif key != EVERY_PAGE:
            wrong = [item for item in found if BY_ID[item].page == SUMMARY]
            if wrong:
                raise ValueError(
                    f"{name}: {', '.join(wrong)} are on the summary page: give them under 'summary'"
                )
        checked[key] = sorted(set(checked.get(key, [])) | set(found), key=ids().index)
    checked = {key: value for key, value in checked.items() if value}
    return checked or None


def with_ids(omit, extra):
    """omit (as check_omit gives it, or None) with the ids in extra also left
    out of every page."""
    if not extra:
        return omit
    omit = dict(omit or {})
    omit[EVERY_PAGE] = sorted(set(omit.get(EVERY_PAGE, [])) | set(extra), key=ids().index)
    return omit


def check_against(omit, matchups):
    """Raises ValueError if a key of omit (as check_omit gives it) picks none
    of the matchups (as selection.on_disk gives them), or leaves out an item
    that none of the pages it picks has."""
    if not omit:
        return
    for key, found in omit.items():
        if key in (EVERY_PAGE, SUMMARY_KEY):
            continue
        picked = selection.check_against([key], matchups, name="omit")
        kinds = {m["kind"] for m in picked}
        wrong = [item for item in found if BY_ID[item].page not in kinds]
        if wrong:
            raise ValueError(
                f"omit[{key!r}]: {', '.join(wrong)} are not on the {' or '.join(sorted(kinds))} "
                f"page of {key}"
            )


def removed_for(omit, page, variable=None, source=None, layer=None):
    """The ids omit (as check_omit gives it) leaves out of one page: a
    matchup's, of variable with source (at layer, for a point matchup), or
    the summary's (page SUMMARY)."""
    if not omit:
        return set()
    removed = set()
    for key, found in omit.items():
        if key == EVERY_PAGE:
            picks = True
        elif key == SUMMARY_KEY:
            picks = page == SUMMARY
        else:
            picks = page != SUMMARY and selection.wanted([key], variable, source, layer)
        if picks:
            removed |= {item for item in found if BY_ID[item].page == page}
    return removed
