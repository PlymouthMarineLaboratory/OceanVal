"""What the window's View data store pages say of each built-in dataset the
data store can keep: whether it is empty, partial or complete, what is held of
it and what is missing. It only looks: see data_store.pieces. The maps are
oceanval.store_viewer's."""

import calendar
import datetime
import os

from oceanval import data_store, netcdf_lock, store_expand
from oceanval.create_recipes import _WOA23_PERIODS, POINT_RECIPE_CATALOGUE, RECIPE_CATALOGUE
from oceanval.parsers import find_recipe

NOT_SET = (
    "No data store is set, so nothing is kept. Set a folder in Tools & info, Preferences, "
    "to keep the observations OceanVal downloads."
)
EMPTY = "There is nothing in the data store yet."
NOT_DOWNLOADED = "Not downloaded"

# how much of a dataset the store holds
EMPTY_STATE, PARTIAL, COMPLETE = "empty", "partial", "complete"

_coverage = {(e["variable"], e["recipe"]): e["coverage"]["years"].split(",")[0] for e in RECIPE_CATALOGUE}
_point_coverage = {
    (e["variable"], e["recipe"]): e["coverage"]["years"].split(",")[0]
    for e in POINT_RECIPE_CATALOGUE if (e.get("coverage") or {}).get("years")
}
_recipes = {}
MONTHS = tuple(calendar.month_name[month] for month in range(1, 13))

# A dataset is complete when the store holds all of it: every year (or file) it
# has, its whole area and, for WOA23, the whole water column. Then the page shows
# Complete, not Expand, as expanding it would fetch nothing.
#
# the datasets whose past years keep gaining observations, so the store never
# holds all of them: ICES's, and the World Ocean Database's, whose files NCEI
# rewrites as data reach it
LIVE = ("ices", "wod")
LIVE_WORDS = {
    "ices": "ICES keeps adding observations to past years, so this is never marked complete.",
    "wod": "The World Ocean Database keeps gaining observations of past years, so this is never marked complete.",
}
# what the maps of a dataset are of, where that is not all that is held
MAPS_OF = {
    "en4": "The map shows EN4's profiles thinned: at most 5 in each 1° cell in each month, at standard depths. "
           "A matchup reads the whole files.",
}
# what is not a variable of its own but worked out from others, so the pages do not list it: ICES's stratification is made
# from the exports of its temperature and salinity (Expand can still be asked for it)
WORKED_OUT = ("stratification",)
# the years of a dataset kept a year at a time, (first, last), last None for "to
# the present" (the catalogue's range), by (variable, recipe): COBE2's sea ice
# ends before its sea surface temperature
_ranges = {
    (e["variable"], e["recipe"]): e["coverage"]["range"] for e in RECIPE_CATALOGUE if e["coverage"].get("range")
}
# the first year kept, where it is not the first of the range: a year without
# all 12 months is not kept, and OISST starts in September 1981
_FIRST_KEPT = {"oisst": 1982}


def _last_full_year():
    """The last year a dataset that runs to the present can have all 12 months
    of: the year now is never kept, as it has not got them yet."""
    return datetime.date.today().year - 1


def en4_years():
    """The years of EN4 the store can keep: to the last full one, as the year now has not got all of its months."""
    return list(range(store_expand.FIRST_POINT_YEAR, _last_full_year() + 1))


def _urls(name, recipe):
    """The server's files a gridded built-in is fetched from, every one (each
    decade's, for WOA23's temperature and salinity), and whether it is a
    climatology."""
    key = ("urls", name, recipe)
    if key not in _recipes:
        try:
            found = [find_recipe({name: recipe})]
        except ValueError:
            found = [find_recipe({name: recipe}, start=first, end=last) for first, last in _WOA23_PERIODS]
        urls = []
        for each in found:
            paths = each.get("obs_path")
            urls += [paths] if isinstance(paths, str) else list(paths or [])
        _recipes[key] = (urls, bool(found[0].get("climatology")), len(found) > 1)
    return _recipes[key]


def _whole(piece, recipe):
    """Whether a piece has all of a dataset's area (and water column) in it."""
    box = piece.get("box")
    domain = data_store.DOMAINS.get(recipe, data_store.GLOBAL)
    return (
        isinstance(box, list) and len(box) == 4 and data_store.contains(box, domain)
        and (not store_expand.needs_levels(recipe) or piece.get("levels") == "all")
    )


def _gridded_state(name, recipe, mine):
    """What of a gridded dataset the store holds all of, as (years, complete):
    years is the text the page shows when every year (decade, month) is held,
    or None; complete is whether every one of them is held whole."""
    if recipe in data_store.BY_YEAR:
        first, last = _ranges[name, recipe]
        first = _FIRST_KEPT.get(recipe, first)
        last = _last_full_year() if last is None else last
        units = {(None, year) for year in range(first, last + 1)}
        label = "All years"
    else:
        urls, climatology, decadal = _urls(name, recipe)
        units = {(url, None) for url in urls}
        label = "All decades" if decadal else "All months" if climatology and len(urls) > 1 else "All years"
    held, whole = set(), set()
    for piece in mine:
        unit = (None, piece.get("year")) if recipe in data_store.BY_YEAR else (piece.get("url"), None)
        if unit in units:
            held.add(unit)
            if _whole(piece, recipe):
                whole.add(unit)
    if not units or held != units:
        return None, False
    return label, whole == units


def periods(name, recipe):
    """What a gridded dataset is made of, in order, as (what they are: "Years",
    "Decades", "Months" or None where it is one file, [(the period: a year, a
    decade's (first, last), a month or None, the units of it)]). A unit is what
    the store keeps a piece of: (url, year), one of the two None."""
    key = ("periods", name, recipe)
    if recipe in data_store.BY_YEAR:
        # (not kept: the last year moves)
        first, last = _ranges[name, recipe]
        first = _FIRST_KEPT.get(recipe, first)
        last = _last_full_year() if last is None else last
        return "Years", [(year, [(None, year)]) for year in range(first, last + 1)]
    if key not in _recipes:
        urls, climatology, decadal = _urls(name, recipe)
        if recipe == "occci":
            from oceanval.gridded import _occci_year_month

            years = {}
            for url in urls:
                years.setdefault(_occci_year_month(url)[0], []).append((url, None))
            made = "Years", sorted(years.items())
        elif decadal:
            each = len(urls) // len(_WOA23_PERIODS)
            made = "Decades", [
                ((first, last), [(url, None) for url in urls[number * each:(number + 1) * each]])
                for number, (first, last) in enumerate(_WOA23_PERIODS)
            ]
        elif len(urls) == 12 and climatology:
            made = "Months", [(month, [(url, None)]) for month, url in enumerate(urls, 1)]
        else:
            made = None, [(None, [(url, None) for url in urls])]
        _recipes[key] = made
    return _recipes[key]


def _periods_text(what, found):
    """Some of a dataset's periods (see periods) in words."""
    if what == "Years":
        return years_text(found)
    if what == "Decades":
        return ", ".join(f"{first}–{last}" for first, last in found)
    return ", ".join(MONTHS[a - 1] if a == b else f"{MONTHS[a - 1]}–{MONTHS[b - 1]}" for a, b in _runs(found))


def _by_period(name, recipe, mine):
    """The pieces of a gridded dataset by its periods, as (what those are (see
    periods), [(period, the widest piece of each of its units, every piece of
    each)] for the periods held, [(period, whether some of it is held)] for the
    others)."""
    what, every = periods(name, recipe)
    by_unit = {}
    for piece in mine:
        unit = (None, piece.get("year")) if recipe in data_store.BY_YEAR else (piece.get("url"), None)
        by_unit.setdefault(unit, []).append(piece)
    lacking, held = [], []
    for period, units in every:
        found = [by_unit.get(unit) for unit in units]
        if all(found):
            # the widest of a unit's, as the maps show it
            held.append((period, [max(pieces, key=lambda p: data_store.area_fraction(p["box"])) for pieces in found], found))
        else:
            lacking.append((period, any(found)))
    return what, held, lacking


def _by_area(held):
    """The (period, piece) of each area asked for, of the periods held (see
    _by_period)."""
    areas = {}
    for period, widest, _ in held:
        for piece in widest:
            areas.setdefault(tuple(piece["box"]), []).append((period, piece))
    return areas


def _area_of_each(name, recipe, mine):
    """The area of each period of a gridded dataset, [{"when", "area"}], where
    they are not the same for every one held, else []. A file of each is read."""
    what, held, _ = _by_period(name, recipe, mine)
    areas = _by_area(held)
    if len(areas) < 2 or what is None:
        return []
    return [
        {"when": _periods_text(what, list(dict.fromkeys(period for period, _ in members))), "area": _extent([members[0][1]])}
        for members in areas.values()
    ]


def _missing(name, recipe, mine):
    """What of a gridded dataset the pieces of the store lack: {"text" (a
    sentence for each thing), "periods" (the years or decades not held, in
    words, None if there are none), "held" (those that are, None if it is not
    made of any)}. No file is read."""
    what, held, lacking = _by_period(name, recipe, mine)
    text, not_held = [], None
    if lacking and what is not None:
        not_held = _periods_text(what, [period for period, _ in lacking])
        some = [period for period, part in lacking if part]
        text.append(f"{what} not in the data store: {not_held}." + (
            f" Only some months of {_periods_text(what, some)} are held." if some and what != "Months" else ""
        ))
    domain = data_store.DOMAINS.get(recipe, data_store.GLOBAL)
    areas = _by_area(held)
    if any(not data_store.contains(list(box), domain) for box in areas):
        whole = "the globe" if domain == data_store.GLOBAL else "its area"
        text.append(f"Only part of {whole} is held" + (", and not the same part for each time." if len(areas) > 1 else "."))
    if store_expand.needs_levels(recipe):
        top = [period for period, _, found in held if not all(any(p.get("levels") == "all" for p in pieces) for pieces in found)]
        if top:
            of = "" if len(top) == len(held) or what is None else f" for {_periods_text(what, top)}"
            text.append(f"Only the surface is held{of}, not the water column.")
    has = _periods_text(what, [period for period, _, _ in held]) if held and what is not None else None
    return {"text": text, "periods": not_held, "held": has}


def _missing_en4(held):
    """What of EN4 the store lacks, as _missing gives it."""
    years = data_store.en4_years(held)
    lacking = years_text(set(en4_years()) - set(years))
    return {"text": [f"Years not in the data store: {lacking}."], "periods": lacking, "held": years_text(years)}


def recipe_of(name, recipe):
    """What find_recipe says of a built-in (no network is used), kept. That of
    WOA23's temperature and salinity, which are published for each decade, is
    of the last."""
    key = ("recipe", name, recipe)
    if key not in _recipes:
        try:
            _recipes[key] = find_recipe({name: recipe})
        except ValueError:
            first, last = _WOA23_PERIODS[-1]
            _recipes[key] = find_recipe({name: recipe}, start=first, end=last)
    return _recipes[key]


def _recipe(name, recipe):
    """The variable in a built-in's files and, for ICES, the datasets it is
    from."""
    found = recipe_of(name, recipe)
    codes = found.get("ices_dataset")
    return found.get("obs_variable"), [codes] if isinstance(codes, str) else list(codes or [])


def _runs(numbers):
    """The [first, last] of each run of whole numbers."""
    runs = []
    for number in sorted(set(numbers)):
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return runs


def years_text(years):
    """Years as the runs of them: [1995, 1997, 1998, 1999] is "1995, 1997–1999"."""
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in _runs(years))


def extent_text(boxes):
    """The area the boxes (west, east, south, north) cover together, as text."""
    west = round(min(b[0] for b in boxes), 2)
    east = round(max(b[1] for b in boxes), 2)
    south = round(min(b[2] for b in boxes), 2)
    north = round(max(b[3] for b in boxes), 2)
    return f"lon {west:g} to {east:g}, lat {south:g} to {north:g}"


def _wrapped(lon):
    """Longitudes as -180 to 180: the files of some datasets run 0 to 360, and
    OceanVal reads those above 180 as lon - 360."""
    import numpy as np

    lon = np.asarray(lon, dtype=float)
    return np.where(lon > 180, lon - 360, lon)


_looked_at = {}


def _stat(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size


def _box_of_file(path, kind):
    """The area a stored file holds data for, (west, east, south, north), from
    the file itself, or None if that cannot be told. Looked at once for each
    file as it is, as an ICES export is a few MB to read."""
    key = (path, _stat(path), kind)
    if key in _looked_at:
        return _looked_at[key]
    box = None
    try:
        if kind in ("glodapv3", "hansell", "nsbs", "geotraces", "wod"):
            import pandas as pd

            found = pd.read_csv(path, usecols=["lon", "lat"])
            if len(found):
                box = (float(found.lon.min()), float(found.lon.max()), float(found.lat.min()), float(found.lat.max()))
        elif kind == "ices":
            import pandas as pd

            found = pd.read_csv(
                path, usecols=lambda name: name.startswith(("Longitude", "Latitude")), low_memory=False
            )
            lon = [c for c in found.columns if c.startswith("Longitude")]
            lat = [c for c in found.columns if c.startswith("Latitude")]
            lons, lats = _wrapped(found[lon[0]].dropna()), found[lat[0]].dropna()
            if len(lons) and len(lats):
                box = (float(lons.min()), float(lons.max()), float(lats.min()), float(lats.max()))
        else:
            import xarray as xr

            # a read of a netCDF file in this process holds the lock all of them do
            with netcdf_lock.LOCK:
                with xr.open_dataset(path, decode_times=False, decode_cf=False) as ds:
                    names = {name.lower(): name for name in ds.variables}
                    lon = ds.variables[names["lon" if "lon" in names else "longitude"]].values
                    lat = ds.variables[names["lat" if "lat" in names else "latitude"]].values
            lon = _wrapped(lon)
            box = (float(lon.min()), float(lon.max()), float(lat.min()), float(lat.max()))
    except Exception:
        box = None
    if len(_looked_at) > 2000:
        _looked_at.clear()
    _looked_at[key] = box
    return box


def _extent(pieces):
    """The area the files of these pieces cover together, as text. Files that are
    the same grid (the same area asked for) are looked at once."""
    boxes, groups = [], {}
    for piece in pieces:
        if piece.get("path"):
            groups.setdefault((piece["kind"], tuple(piece.get("box") or ())), []).append(piece)
    for (kind, _), group in groups.items():
        # ICES and WOD files differ in where their stations are, so each is looked at
        for piece in (group if kind in ("ices", "wod") else group[:1]):
            box = _box_of_file(piece["path"], kind)
            if box is not None:
                boxes.append(box)
    return extent_text(boxes) if boxes else "Could not be read"


def pieces_of(row, held):
    """The pieces of the store (data_store.pieces) that are of a dataset (a row
    of app.BUILTIN_DATASETS)."""
    recipe = row["recipe"]
    if not row["point"]:
        variable = _recipe(row["name"], recipe)[0]
        return [p for p in held if p["kind"] == "gridded" and p["dataset"] == recipe and p["variable"] == variable]
    if recipe == "en4":
        # one zip of a year serves every variable. A year is held once both of its pieces are
        years = set(data_store.en4_years(held))
        return [p for p in held if p["kind"] == "en4" and p["year"] in years]
    if recipe == "ices":
        # one export of an ICES dataset and year serves every variable from it
        return [p for p in held if p["kind"] == "ices" and p["dataset"] in _recipe(row["name"], recipe)[1]]
    return [p for p in held if p["kind"] == recipe and p.get("variable") == row["name"]]


def _stored(row, held, extent=True):
    """How a dataset is held: the year, the water column, the extent (None if
    not extent, as the files are read for it), the text shown when all its years
    are held (None if they are not) and whether it is complete."""
    area = _extent if extent else (lambda pieces: None)
    if row["point"] and row["recipe"] in ("glodapv3", "hansell", "nsbs", "geotraces"):
        # the whole globe and every year of the variable, in one piece: complete once held
        mine = pieces_of(row, held)
        if not mine:
            return None, None, None, None, False
        if row["recipe"] in ("hansell", "nsbs", "geotraces"):
            from oceanval import hansell, iron, nsbs

            first, last = {"hansell": hansell, "nsbs": nsbs, "geotraces": iron}[row["recipe"]].YEARS[row["name"]]
            years = f"{first}–{last}" if first != last else str(first)
        else:
            years = "1972–2023"
        column = "Sea bed" if row["recipe"] == "nsbs" else "All depths"
        return years if mine[0].get("rows") else "No data found", column, area(mine), "All years", True
    if row["point"] and row["recipe"] == "en4":
        years = data_store.en4_years(held)
        if not years:
            return None, None, None, None, False
        whole = set(en4_years()) <= set(years)
        # (each file is of the whole ocean, so none is read to say where)
        return years_text(years), "All depths", "whole ocean" if extent else None, "All years" if whole else None, whole
    if row["point"] and row["recipe"] == "wod":
        # a piece for each variable and year; NCEI's files keep gaining bottle data,
        # so it is never complete (LIVE)
        mine = pieces_of(row, held)
        with_data = [p for p in mine if p.get("rows")]
        if not with_data:
            return ("No data found" if mine else None), None, None, None, False
        return years_text(p["year"] for p in with_data), "All depths", area(with_data), None, False
    if row["point"]:
        # one export of an ICES dataset and year serves every variable from it;
        # its years keep gaining observations, so it is never complete (LIVE)
        mine = pieces_of(row, held)
        with_data = [p for p in mine if p.get("rows")]
        if not with_data:
            return ("No data found" if mine else None), None, None, None, False
        return (
            years_text(p["year"] for p in with_data),
            "All depths",
            area(with_data),
            None,
            False,
        )
    mine = pieces_of(row, held)
    if not mine:
        return None, None, None, None, False
    years = [p["year"] for p in mine if isinstance(p.get("year"), int)]
    if years:
        year = years_text(years)
    else:
        year = f"{len(mine)} file" + ("" if len(mine) == 1 else "s")
    if all(p.get("levels") == "top" for p in mine) or not row["water_column"]:
        column = "Surface only"
    else:
        column = "All depths"
    all_years, complete = (None, False) if row["recipe"] in LIVE else _gridded_state(row["name"], row["recipe"], mine)
    return year, column, area(mine), all_years, complete


def complete(datasets, settings):
    """The (name, recipe) of each of datasets the data store saved in settings
    holds all of (see _stored), without reading its files."""
    folder = (settings or {}).get("data_store") or ""
    root = data_store.root(folder) if folder else None
    if not root or not os.path.isdir(root):
        return set()
    held, problem = data_store.pieces(root)
    if problem:
        return set()
    return {(row["name"], row["recipe"]) for row in datasets if _stored(row, held, extent=False)[4]}


def store_of(settings):
    """(the pieces of the data store saved in settings, its root, what to say
    of it: that none is set, or it is empty, or could not be read)."""
    folder = (settings or {}).get("data_store") or ""
    root = data_store.root(folder) if folder else None
    if not folder:
        return [], root, NOT_SET
    if not os.path.isdir(root):
        return [], root, EMPTY
    held, problem = data_store.pieces(root)
    if problem:
        return [], root, f"The data store's index could not be read, so nothing is shown of it: {problem}"
    return held, root, None if held else EMPTY


def view(datasets, settings):
    """The pages' reply, as {"ok", "has_store", "root", "note", "rows",
    "counts"}: a row for each of datasets (app.BUILTIN_DATASETS) the store
    keeps, whether in it or not (but for those of WORKED_OUT), with how much of
    it is held ("state") and what is not ("missing"); counts is how many of the
    gridded and of the point ones are in each state, and bytes the size of the
    files downloaded for each.
    No stored file is opened, so that the pages come at once: area says where a
    dataset is held, which only its files tell.
    The folder is the one saved in settings, never one the page names."""
    held, root, note = store_of(settings)
    datasets = [row for row in datasets if store_expand.kept(row["recipe"])]
    rows = []
    for row in datasets:
        if row["name"] in WORKED_OUT:
            continue
        year, column, _, all_years, whole = _stored(row, held, extent=False)
        covered = (_point_coverage if row["point"] else _coverage).get((row["name"], row["recipe"]))
        mine = pieces_of(row, held) if year is not None else []
        # (what is held whole has every period: its "years_complete")
        missing = {"text": [], "periods": None, "held": None}
        if mine and not whole:
            missing = (
                {"text": [LIVE_WORDS[row["recipe"]]], "periods": None, "held": year} if row["recipe"] in LIVE
                else _missing_en4(held) if row["recipe"] == "en4"
                else _missing(row["name"], row["recipe"], mine)
            )
        rows.append(
            {
                "name": row["name"],
                "recipe": row["recipe"],
                "point": row["point"],
                "variable": row["variable"],
                "source": row["dataset"],
                "region": row["region"],
                "url": row["url"],
                "year": year or NOT_DOWNLOADED,
                "year_covered": None if row["point"] else covered,
                "covers": covered,
                "downloaded": year is not None,
                "water_column": column or ("Yes" if row["water_column"] else "No"),
                "water_column_stored": column is not None,
                # "All years" (decades, months) when every one is held, else None
                "years_complete": all_years,
                "complete": whole,
                "state": COMPLETE if whole else PARTIAL if year is not None else EMPTY_STATE,
                # in sentences, and the years (decades) alone, for the Expand form
                "missing": missing["text"],
                "missing_periods": missing["periods"],
                # the years, decades or months held, of a dataset held in part
                "periods": missing["held"],
                # what its maps are of, if not of all that is held
                "maps_of": MAPS_OF.get(row["recipe"]) if mine else None,
                # what it is made of: another list means there is something else to show, such as a wider area
                "pieces": sorted(str(p.get("id")) for p in mine),
                # whether there is anything to map (a year can have been looked for and have nothing)
                "mappable": any(p.get("path") for p in mine),
            }
        )
    # what the Expand form can fetch: each dataset, and which of its boxes make a difference to it
    fetchable = [
        {
            "name": row["name"], "recipe": row["recipe"], "variable": row["variable"],
            "source": row["dataset"], "point": row["point"],
            "years": store_expand.needs_years(row["name"], row["recipe"]),
            "levels": store_expand.needs_levels(row["recipe"]),
            "area": store_expand.needs_area(row["recipe"]),
        }
        for row in datasets
    ]
    counts = {
        kind: {state: sum(row["point"] == point and row["state"] == state for row in rows)
               for state in (COMPLETE, PARTIAL, EMPTY_STATE)}
        for kind, point in (("gridded", False), ("point", True))
    }
    # what the downloaded files of each kind take on disk, each file once
    sizes = {
        kind: sum(p["bytes"] for p in held
                  if (p["kind"] in data_store.POINT_KINDS) == point and isinstance(p.get("bytes"), (int, float)))
        for kind, point in (("gridded", False), ("point", True))
    }
    return {
        "ok": True, "has_store": bool((settings or {}).get("data_store")), "root": root, "note": note, "rows": rows,
        "counts": counts, "bytes": sizes, "datasets": fetchable,
    }


def area(datasets, settings, name, recipe):
    """Where one of datasets is held, from its stored files themselves, as {"ok",
    "extent", "areas"}: the area they cover together ("—" if there is nothing),
    and that of each time where they are not the same ([{"when", "area"}]). Asked
    for the dataset on show alone, as reading every dataset's files takes
    seconds. The folder is the one saved in settings, as in view."""
    row = next((x for x in datasets if (x["name"], x["recipe"]) == (name, recipe)), None)
    if row is None or not store_expand.kept(recipe):
        return {"ok": False, "error": "The data store does not keep that dataset."}
    held, _, _ = store_of(settings)
    _, _, extent, _, whole = _stored(row, held)
    each = extent is not None and not whole and not row["point"]
    return {
        "ok": True, "extent": extent or "—",
        "areas": _area_of_each(name, recipe, pieces_of(row, held)) if each else [],
    }
