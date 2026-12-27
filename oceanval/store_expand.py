"""Filling the data store on purpose: the window's "Expand" on the pages of View
the observational datastore.

What is asked for is a set of built-in datasets, a range of years, an area
and whether to keep the water column. It is fetched by data_store.gridded,
data_store.ices, data_store.wod and data_store.glodapv3 with the arguments a matchup gives them, so the store grows by
the same rules (areas are widened to cover what is held, a piece is replaced
only by one that covers it, what is held is not downloaded again).

check() is the window's: it says what is wrong with a form. run() is done in a
process of its own (oceanval.app_child, "expand"), as matchup is, as CDO and
nctoolkit's pools are not for the window's own process.
"""

import contextlib
import datetime

from oceanval import data_store, prompts, server_trouble
from oceanval.create_recipes import _WOA23_PERIODS, RECIPE_CATALOGUE
from oceanval.parsers import find_recipe
from oceanval.recipes_gui import check_limits

# the datasets kept a year at a time, or by the files of a year
YEARLY = ("cobe2", "oisst", "coraltemp", "ostia", "occci", "ices", "wod", "en4")
# whose files have levels, so that only the top may be kept (as a matchup does)
LEVELLED = ("woa23",)
# a plain file, which is downloaded and kept whole, whatever the area: the
# GLODAPv3 and Hansell bottle data are one file of every variable, kept a variable at a time,
# the North Sea Benthos Survey one archive, and NSIDC's sea ice both polar regions in one file. EN4's years
# are each a file of the whole ocean
WHOLE = ("glodap", "glodapv3", "hansell", "nsbs", "geotraces", "mpisom", "socat", "copepod", "nsidc", "en4")

# the first year ICES and the World Ocean Database are asked for, when no first year is given
FIRST_POINT_YEAR = 1900
# how many years of the World Ocean Database are downloaded before they are saved
WOD_YEARS = 5

_decadal = {(e["variable"], e["recipe"]) for e in RECIPE_CATALOGUE if e.get("decadal")}


def needs_years(name, recipe):
    """Whether the years asked for make a difference to a dataset: WOA23's
    temperature and salinity are for decades, which the years choose between."""
    return recipe in YEARLY or (name, recipe) in _decadal


def needs_levels(recipe):
    return recipe in LEVELLED


def needs_area(recipe):
    return recipe not in WHOLE


def kept(recipe):
    """Whether the data store keeps a built-in recipe's data. (EN4's is kept only when it is asked for here: a matchup
    does not add it.)"""
    return recipe in data_store.GRIDDED + data_store.POINT_KINDS


def check(form, builtin):
    """What the Expand form asks for, as (request, errors): request is the
    arguments of run(), None if errors, {box name: what is wrong}, is not
    empty. builtin is the built-in datasets (app.BUILTIN_DATASETS).

    An empty box is no limit, so a form with the datasets alone asks for all
    there is of them: "years" is [first, last], either of them None for no
    limit (None if neither is given), "lon_lim" and "lat_lim" None for the
    whole globe, and "levels" "all" but where the surface alone is asked for."""
    errors = {}
    text = lambda name: str(form.get(name) if form.get(name) is not None else "").strip()  # noqa: E731
    known = {(x["name"], x["recipe"]) for x in builtin if kept(x["recipe"])}
    chosen, seen = [], set()
    given = form.get("datasets")
    for item in given if isinstance(given, list) else []:
        key = (item.get("name"), item.get("recipe")) if isinstance(item, dict) else None
        if key in known and key not in seen:
            seen.add(key)
            chosen.append({"name": key[0], "recipe": key[1]})
    if not chosen:
        errors["datasets"] = "Choose at least one dataset."

    years = None
    if any(needs_years(x["name"], x["recipe"]) for x in chosen):
        years = _check_years(text, errors)
        if years and all(needs_years(x["name"], x["recipe"]) for x in chosen):
            # with none that has any of them, there would be nothing to do
            problems = []
            for x in chosen:
                try:
                    years_of(x["name"], x["recipe"], years)
                except ValueError as error:
                    problems.append(str(error))
            if len(problems) == len(chosen):
                errors["start"] = problems[0] if len(chosen) == 1 else "None of these datasets has any of those years."

    lon_lim = lat_lim = None
    if any(needs_area(x["recipe"]) for x in chosen) and any(text(name) for name in _GLOBE):
        limits = check_limits(lambda name: text(name) or _GLOBE[name], errors)
        if limits is not None:
            lon_lim, lat_lim = limits
            if lon_lim[0] < -180 or lon_lim[1] > 180:
                errors["lon_min"] = "The data store keeps longitudes between -180 and 180."
            elif data_store.snap(lon_lim, lat_lim) is None:
                errors["lon_min"] = "That area is not one the data store can keep."

    levels = None
    if any(needs_levels(x["recipe"]) for x in chosen):
        levels = "top" if text("water_column").lower() == "no" else "all"

    if errors:
        return None, errors
    return {"datasets": chosen, "years": years, "lon_lim": lon_lim, "lat_lim": lat_lim, "levels": levels}, errors


# what an empty box of the area is
_GLOBE = {"lon_min": "-180", "lon_max": "180", "lat_min": "-90", "lat_max": "90"}


def _check_years(text, errors):
    """The years in the boxes, as [first, last], either None if its box is
    empty; None if both are, or errors says what is wrong."""
    years = [None, None]
    for at, name in enumerate(("start", "end")):
        if text(name):
            try:
                years[at] = int(text(name))
            except ValueError:
                errors[name] = "Years must be whole numbers."
    first, last = years
    now = datetime.date.today().year
    if first is not None and first > now:
        errors["start"] = "The first year cannot be in the future."
    if last is not None and last > now:
        errors["end"] = "The last year cannot be in the future."
    if first is not None and last is not None and last < first:
        errors["end"] = "Last year must not be before the first year."
    return None if errors.keys() & {"start", "end"} or years == [None, None] else years


def _years_said(years):
    first, last = years
    if first is None:
        return f"up to {last}"
    if last is None:
        return f"from {first}"
    return str(first) if first == last else f"{first}–{last}"


def _limits_said(request):
    """The limits of a request, as text for each: none if it is for everything."""
    parts = []
    if request["years"]:
        parts.append(_years_said(request["years"]))
    if request["lon_lim"]:
        (west, east), (south, north) = request["lon_lim"], request["lat_lim"]
        parts.append(f"lon {west:g} to {east:g}, lat {south:g} to {north:g}")
    if request["levels"] == "top":
        parts.append("the surface only")
    return parts


def describe(request, builtin):
    """What a request is for, in a line the window lists it by."""
    names = [_label(x["name"], x["recipe"], builtin) for x in request["datasets"]]
    shown = ", ".join(names[:2]) + (f" and {len(names) - 2} more" if len(names) > 2 else "")
    return "; ".join([shown] + (_limits_said(request) or ["everything"]))


def summary(request):
    """What will be fetched, in the sentence the form shows above its button."""
    limits = _limits_said(request)
    if limits:
        return f"Only part will be fetched: {'; '.join(limits)}."
    if len(request["datasets"]) > 1:
        return "Everything will be fetched: every year, area and depth each dataset has."
    name, recipe = request["datasets"][0]["name"], request["datasets"][0]["recipe"]
    parts = []
    if needs_years(name, recipe):
        first, last = years_of(name, recipe, None)
        parts.append(f"{first}–{last}")
    if recipe in data_store.DOMAINS:
        parts.append("all of its area")
    elif needs_area(recipe):
        parts.append("the whole globe")
    if needs_levels(recipe):
        parts.append("all depths")
    return "Everything will be fetched" + (f": {', '.join(parts)}." if parts else ".")


def years_of(name, recipe, asked):
    """The (first, last) year to fetch of a dataset, for the years asked for
    ([first, last], either None for no limit, or None for all): those it has,
    which are the ones it must be held for to be complete (store_view.periods).
    Raises ValueError if it has none of them."""
    from oceanval import store_view

    if recipe in ("ices", "wod"):
        # ICES says no first year: its database has little before the World Ocean Database's
        first, last = FIRST_POINT_YEAR, datetime.date.today().year
    elif recipe == "en4":
        every = store_view.en4_years()
        first, last = every[0], every[-1]
    else:
        every = [period for period, _ in store_view.periods(name, recipe)[1]]
        first, last = every[0], every[-1]
        if isinstance(first, tuple):
            first, last = first[0], last[1]
    start, end = asked or (None, None)
    start = first if start is None else max(start, first)
    end = last if end is None else min(end, last)
    if start > end:
        raise ValueError(f"It has {first} to {last}: there is nothing for {_years_said(asked)}.")
    return start, end


# --------------------------------------------------------------------------
# how much there is to fetch

# the cells over the globe, the depths and the months of a file of a gridded
# dataset kept uncompressed, or of a year of one kept compressed (about half)
_GRID = {
    "cobe2": (360 * 180, 1, 12, 0.5),
    "oisst": (1440 * 720, 1, 12, 0.5),
    "coraltemp": (7200 * 3600, 1, 12, 0.5),
    "ostia": (7200 * 3600, 1, 12, 0.5),
    "occci": (8640 * 4320, 1, 1, 1),
    "woa23": (360 * 180, 57, 1, 1),
}
# the nutrients of WOA23 have fewer depths
_NUTRIENT_LEVELS = 43
# files kept whole, in bytes, as they were in a store
_WHOLE_BYTES = {"glodap": 103e6, "mpisom": 6.3e6, "glodapv3": 47e6, "geotraces": 0.5e6}


def _unit_bytes(name, recipe, box, levels):
    """Roughly how much a piece of a gridded dataset is, in box."""
    cells, depths, months, kept_as = _GRID[recipe]
    if recipe == "woa23" and name in ("nitrate", "phosphate", "silicate"):
        depths = _NUTRIENT_LEVELS
    if levels == "top":
        depths = 1
    share = (box[1] - box[0]) / 360 * (box[3] - box[2]) / 180
    return cells * share * depths * months * 4 * kept_as


def size_of(request, held, builtin):
    """Roughly how much of a request is still to be fetched into a store that
    has held (data_store.pieces), as {"bytes", "unknown"}: unknown is the
    labels of the datasets whose size is not known before they are fetched.
    A dataset with pieces held is sized by those."""
    from oceanval import store_view

    rows = {(x["name"], x["recipe"]): x for x in builtin}
    total, unknown, whole = 0, [], set()
    if any(x["recipe"] == "en4" for x in request["datasets"]):
        # one zip a year has all of its variables
        from oceanval import en4

        with contextlib.suppress(ValueError):
            first, last = years_of(None, "en4", request["years"])
            total += int(en4.total_gb(first, last, data_store.en4_years(held)) * 1e9)
    for each in request["datasets"]:
        name, recipe = each["name"], each["recipe"]
        if recipe == "en4":
            continue
        mine = store_view.pieces_of(rows[name, recipe], held)
        if store_view._stored(rows[name, recipe], mine, extent=False)[4]:
            continue
        if recipe not in _GRID:
            if recipe not in _WHOLE_BYTES:
                unknown.append(_label(name, recipe, builtin))
            elif recipe == "glodap" or recipe not in whole:
                # the point data are one download of every variable
                whole.add(recipe)
                total += _WHOLE_BYTES[recipe]
            continue
        try:
            first, last = years_of(name, recipe, request["years"]) if needs_years(name, recipe) else (None, None)
        except ValueError:
            continue
        levels = (request["levels"] or "all") if needs_levels(recipe) else "all"
        box = _box_of(request)
        by_year = recipe in data_store.BY_YEAR
        by_unit = {}
        for piece in mine:
            by_unit.setdefault((None, piece["year"]) if by_year else (piece["url"], None), []).append(piece)
        ratios = [
            piece["bytes"] / _unit_bytes(name, recipe, piece["box"], piece["levels"]) for piece in mine
            if piece.get("bytes") and data_store.area_fraction(piece["box"]) > 0
        ]
        scale = sorted(ratios)[len(ratios) // 2] if ratios else 1
        for period, units in store_view.periods(name, recipe)[1]:
            if first is not None and not (
                period[0] <= last and first <= period[1] if isinstance(period, tuple) else first <= period <= last
            ):
                continue
            for unit in units:
                pieces = by_unit.get(unit, [])
                if any(data_store.contains(p["box"], box) and data_store._levels_cover(p.get("levels"), levels)
                       for p in pieces):
                    continue
                wanted = data_store.union(box, *[p["box"] for p in pieces])
                total += scale * _unit_bytes(name, recipe, wanted, levels)
    return {"bytes": int(total), "unknown": unknown}


def _box_of(request):
    if request["lon_lim"] is None:
        return list(data_store.GLOBAL)
    return data_store.snap(request["lon_lim"], request["lat_lim"])


def _amount(n):
    if n >= 1e9:
        return f"{n / 1e9:.0f} GB" if n >= 10e9 else f"{n / 1e9:.1f} GB"
    return f"{max(1, round(n / 1e6))} MB"


def size_said(size, free):
    """(the line on how much a request is, whether it is clearly more than
    there is room for). free is the bytes free, None if not known. The size is
    rough, so only twice the room is clearly too much."""
    n, unknown = size["bytes"], size["unknown"]
    if not n and not unknown:
        return "The data store has all of this already.", False
    if n:
        line = f"About {_amount(n)} to download"
        if unknown:
            line += f", and {unknown[0] if len(unknown) == 1 else f'{len(unknown)} datasets'} of a size not known until downloaded"
    else:
        line = "The size is not known until it is downloaded"
    if free is not None:
        line += f"; {_amount(free)} free on the data store's disk"
    too_much = free is not None and n / 2 > free
    if free is not None and n > free and not too_much:
        line += ". It may not fit"
    return line + ".", too_much


# --------------------------------------------------------------------------
# what is done


def _label(name, recipe, builtin):
    for row in builtin:
        if (row["name"], row["recipe"]) == (name, recipe):
            return f"{row['variable']} ({row['dataset']})"
    return f"{name}, {recipe}"


def _decades(first, last):
    """WOA23's periods with any of first to last in them."""
    return [(a, b) for a, b in _WOA23_PERIODS if a <= last and first <= b]


def _gridded_jobs(name, recipe, years, levels):
    """The calls to data_store.gridded that fetch a dataset: [{"files",
    "thredds", "variable", "years", "levels", "total"}]. They are as a matchup
    makes them from find_recipe: OCCCI's files are picked by their years, and
    WOA23's temperature and salinity are one call for each decade."""
    if needs_years(name, recipe):
        years = years_of(name, recipe, years)
    if (name, recipe) in _decadal:
        found = [find_recipe({name: recipe}, start=a, end=b) for a, b in _decades(*years)]
    else:
        found = [find_recipe({name: recipe})]
    jobs = []
    for each in found:
        files = each["obs_path"]
        wanted = list(range(years[0], years[1] + 1)) if years else None
        if recipe == "occci":
            from oceanval.gridded import _filter_occci_paths

            files = _filter_occci_paths(list(files), set(wanted), range(1, 13))
        by_year = recipe in data_store.BY_YEAR
        if not by_year:
            groups = [None]
        elif data_store.server_cut(recipe) is not None:
            # large, and saved once all that was asked for is there: a year at a
            # time, so that what is done is kept if it is stopped or fails
            groups = [[year] for year in wanted]
        else:
            groups = [wanted]
        for group in groups:
            jobs.append({
                "builtin": each["builtin"], "files": files, "thredds": bool(each.get("thredds")),
                "variable": each["obs_variable"], "years": group,
                "levels": (levels or "all") if recipe in LEVELLED else "all",
                "total": len(group) if by_year else (1 if isinstance(files, str) else len(files)),
            })
    return jobs


def _ices_codes(name):
    codes = find_recipe({name: "ices"})["ices_dataset"]
    return [codes] if isinstance(codes, str) else list(codes)


def _problem(error, files=None):
    """What went wrong, as text."""
    answer = server_trouble.answer_of(error)
    if answer is not None:
        return " ".join(server_trouble.explain(answer, server_trouble.host_of(files)))
    return f"{type(error).__name__}: {error}"


def run(datasets, years, lon_lim, lat_lim, levels, builtin=None, progress=None):
    """Fetch what check() made a request of into the data store saved in the
    settings, telling progress (prompts.tell, by default) how each is going: a
    first {"kind": "expand", "items": [{key, label, total}]}, then one
    {"kind": "expand", "item": key, "status": "working" | "done" | "failed",
    "done", "total", "saved", "held", "error"} as each goes on. Returns
    whether every one was fetched."""
    tell = progress or prompts.tell
    if builtin is None:
        from oceanval import app

        builtin = app.BUILTIN_DATASETS
    store = data_store.config(None)
    if store is None:
        raise ValueError("There is no data store: set a folder in Tools & info, Preferences, first.")
    # held data is not fetched again, whichever way the store is used for matchups
    data_store.start(dict(store, use="always"))
    if data_store.active() is None:
        raise ValueError("The data store could not be used: see the message above.")
    box = tuple(data_store.GLOBAL)
    if lon_lim is not None:
        box = (lon_lim[0], lon_lim[1], lat_lim[0], lat_lim[1])
    # ICES's and the World Ocean Database's years: the same for every variable of them
    point_years, point_problem = None, None
    try:
        point_years = years_of(None, "wod", years)
    except ValueError as error:
        point_problem = _problem(error)
    n_point = point_years[1] - point_years[0] + 1 if point_years else 0

    items, codes, glodapv3, hansell_names, nsbs_names, iron_names, wod_names = [], {}, [], [], [], [], []
    en4_asked = any(x["recipe"] == "en4" for x in datasets)
    for each in datasets:
        name, recipe = each["name"], each["recipe"]
        if recipe == "ices":
            for code in _ices_codes(name):
                codes.setdefault(code, []).append(name)
            continue
        if recipe == "glodapv3":
            # one file has them all, so they are all kept at once
            glodapv3.append(name)
            continue
        if recipe == "hansell":
            hansell_names.append(name)
            continue
        if recipe == "wod":
            # each year's file is read once for all of them
            wod_names.append(name)
            continue
        if recipe == "en4":
            # each year's zip has all of its variables
            continue
        if recipe == "nsbs":
            nsbs_names.append(name)
            continue
        if recipe == "geotraces":
            iron_names.append(name)
            continue
        item = {"key": f"{name}/{recipe}", "label": _label(name, recipe, builtin), "name": name, "recipe": recipe}
        try:
            item["jobs"] = _gridded_jobs(name, recipe, years, levels)
            item["total"] = sum(j["total"] for j in item["jobs"])
        except Exception as error:
            item["jobs"], item["total"], item["error"] = [], 0, _problem(error)
        items.append(item)
    for code, names in codes.items():
        items.append({"key": f"ices/{code}", "label": f"ICES {code} export", "code": code,
                      "total": n_point, "jobs": [], "error": point_problem})
    if glodapv3:
        from oceanval.glodap import VARIABLES

        items.append({"key": "glodapv3", "label": "GLODAPv3 bottle data (every variable)",
                      "glodapv3": glodapv3, "total": len(VARIABLES), "jobs": []})
    if wod_names:
        items.append({"key": "wod", "label": "World Ocean Database bottle data", "wod": wod_names,
                      "total": n_point * len(wod_names), "jobs": [], "error": point_problem})
    if en4_asked:
        item = {"key": "en4", "label": "EN4 temperature and salinity profiles", "jobs": [], "total": 0}
        try:
            item["en4"] = years_of(None, "en4", years)
            item["total"] = item["en4"][1] - item["en4"][0] + 1
        except ValueError as error:
            item["error"] = _problem(error)
        items.append(item)
    if hansell_names:
        from oceanval.hansell import VARIABLES as HANSELL_VARIABLES

        items.append({"key": "hansell", "label": "Hansell et al. DOM compilation (every variable)",
                      "hansell": hansell_names, "total": len(HANSELL_VARIABLES), "jobs": []})
    if nsbs_names:
        from oceanval.nsbs import VARIABLES as NSBS_VARIABLES

        items.append({"key": "nsbs", "label": "North Sea Benthos Survey",
                      "nsbs": nsbs_names, "total": len(NSBS_VARIABLES), "jobs": []})
    if iron_names:
        from oceanval.iron import VARIABLES as IRON_VARIABLES

        items.append({"key": "geotraces", "label": "GEOTRACES and Tagliabue et al. dissolved iron",
                      "geotraces": iron_names, "total": len(IRON_VARIABLES), "jobs": []})
    tell({"kind": "expand", "items": [{"key": i["key"], "label": i["label"], "total": i["total"]} for i in items]})

    def reporter(item):
        state = {"done": 0, "saved": 0, "held": 0}

        def news(status, **more):
            tell(dict({"kind": "expand", "item": item["key"], "status": status, "total": item["total"],
                       "done": state["done"], "saved": state["saved"], "held": state["held"]}, **more))

        def on_piece(what, status):
            state["done"] += 1
            if status == "saved":
                state["saved"] += 1
            elif status == "held":
                state["held"] += 1
            news("working")

        return state, news, on_piece

    everything = True
    ices_done = False
    ices_reports = {x["code"]: reporter(x) for x in items if "code" in x}
    for item in items:
        if "code" in item and ices_done:
            continue
        state, news, on_piece = reporter(item)

        if item.get("error"):
            news("failed", error=item["error"])
            everything = False
            continue
        news("working")
        try:
            failed = 0
            if "glodapv3" in item:
                counts = data_store.glodapv3(
                    item["glodapv3"], _glodapv3_download(), store_only=True, on_piece=on_piece,
                )
                if counts is None:
                    raise ValueError("The data store could not be used for it.")
                failed += counts["failed"]
            elif "wod" in item:
                counts = data_store.wod(
                    item["wod"], point_years[0], point_years[1], box[:2], box[2:], _wod_download(),
                    store_only=True, on_piece=on_piece, failed={}, waves=_wod_waves,
                )
                if counts is None:
                    raise ValueError("The data store could not keep that area.")
                # the years downloaded are kept, whichever others could not be
                failed += sum(x["failed"] for x in counts.values())
            elif "en4" in item:
                counts = data_store.en4(*item["en4"], _en4_download(), on_piece=on_piece)
                if counts is None:
                    raise ValueError("The data store could not be used for it.")
                said = []
                if counts["failed"]:
                    said.append(f"{counts['failed']} of the years could not be downloaded, and the others were kept. "
                                f"{_problem(counts['error'], _en4_site())}")
                if counts["incomplete"]:
                    said.append(f"{', '.join(map(str, counts['incomplete']))} does not have all of its months yet, so it was not kept.")
                if said:
                    news("failed", error=" ".join(said))
                    everything = False
                    continue
            elif "hansell" in item:
                counts = data_store.hansell(
                    item["hansell"], _hansell_download(), store_only=True, on_piece=on_piece,
                )
                if counts is None:
                    raise ValueError("The data store could not be used for it.")
                failed += counts["failed"]
            elif "nsbs" in item:
                counts = data_store.nsbs(
                    item["nsbs"], _nsbs_download(), store_only=True, on_piece=on_piece,
                )
                if counts is None:
                    raise ValueError("The data store could not be used for it.")
                failed += counts["failed"]
            elif "geotraces" in item:
                counts = data_store.geotraces(
                    item["geotraces"], _iron_download(), store_only=True, on_piece=on_piece,
                )
                if counts is None:
                    raise ValueError("The data store could not be used for it.")
                failed += counts["failed"]
            elif "code" in item:
                # every ICES dataset together: their years are asked for in groups that mix
                # them, so the slow CTD export does not hold up the others
                ices_done = True
                for _, news_of, _ in ices_reports.values():
                    news_of("working")

                def told(what, status):
                    ices_reports[what[0]][2](what, status)

                data_store_counts = data_store.ices(
                    list(ices_reports), point_years[0], point_years[1], box[:2], box[2:], _ices_download(),
                    store_only=True, on_piece=told, waves=_ices_waves(),
                )
                if data_store_counts is None:
                    raise ValueError("The data store could not keep that area.")
                for x in items:
                    if "code" in x:
                        ices_reports[x["code"]][0]["done"] = x["total"]
                        ices_reports[x["code"]][1]("done")
                continue
            else:
                for job in item["jobs"]:
                    counts = data_store.gridded(
                        {"builtin": job["builtin"], "obs_variable": job["variable"]}, job["files"],
                        job["thredds"], box, job["levels"], years=job["years"],
                        label=item["label"], store_only=True, on_piece=on_piece,
                    )
                    if counts is None:
                        raise ValueError("The data store could not be used for it.")
                    failed += counts["failed"]
            if failed:
                news("failed", error=f"{failed} could not be downloaded: the server did not answer, so what the store has was kept.")
                everything = False
            else:
                state["done"] = item["total"]
                news("done")
        except Exception as error:
            files = item["jobs"][0]["files"] if item["jobs"] else None
            if "code" in item:
                # they were downloaded together, so they failed together
                for _, news_of, _ in ices_reports.values():
                    news_of("failed", error=_problem(error, files))
            else:
                news("failed", error=_problem(error, files))
            everything = False
    return everything


def _glodapv3_download():
    from oceanval import glodap

    return glodap.download_all


def _wod_download():
    """wod.download_years, but once no year of a wave could be read because the
    server did not answer, the waves after it are not asked for."""
    from oceanval import wod

    down = []

    def download(wanted):
        if down:
            return [{year: down[0] for year in range(first, last + 1)} for _, first, last, _ in wanted]
        found = wod.download_years(wanted)
        errors = [rows for years in found for rows in years.values()]
        if errors and all(isinstance(x, BaseException) and wod._worth_retrying(x) for x in errors):
            down.append(errors[-1])
        return found

    return download


def _wod_waves(requests):
    """requests, [(variable, first, last, box)], in groups of WOD_YEARS years,
    each saved before the next is asked for. The variables of a year are kept
    together, as its file is read once for them."""
    each = sorted(
        ((name, year, year, box) for name, first, last, box in requests for year in range(first, last + 1)),
        key=lambda x: x[1],
    )
    years = sorted({x[1] for x in each})
    groups = [set(years[i:i + WOD_YEARS]) for i in range(0, len(years), WOD_YEARS)]
    return [[x for x in each if x[1] in group] for group in groups]


def _en4_download():
    from oceanval import en4

    return en4.fetch


def _en4_site():
    from oceanval import en4

    return en4.SITE


def _hansell_download():
    from oceanval import hansell

    return hansell.download_all


def _nsbs_download():
    from oceanval import nsbs

    return nsbs.download_all


def _iron_download():
    from oceanval import iron

    return iron.download_all


def _ices_waves():
    from oceanval import ices

    return ices.waves


def _ices_download():
    from oceanval import ices

    return ices._download_exports
