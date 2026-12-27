"""Edit the datastore: what the data store holds, listed so that it can be
removed, whole or a year (a decade, for WOA23's temperature and salinity) at a
time. The listing only looks. What is removed is asked for by the ids of its
pieces, never by a path, and data_store.remove does it, with its safety rules."""

import os

from oceanval import data_store, store_view

# what each ICES export is; one serves every variable that comes from it
ICES_NAMES = {"CTD": "ICES CTD data", "ICE": "ICES bottle data"}
# the land-sea mask kept with OISST's sea ice: of no use without it
_MASK = ("gridded", "oisst", "lsmask")


def _group(piece):
    """What a piece is listed with."""
    if piece["kind"] == "ices":
        return "ices", piece["dataset"], None
    if piece["kind"] == "en4":
        # a year's two pieces go together, and serve every variable
        return "en4", "en4", None
    return piece["kind"], piece["dataset"], piece["variable"]


def _names(datasets):
    """The rows of app.BUILTIN_DATASETS that each group is of."""
    names = {}
    for row in datasets:
        recipe = row["recipe"]
        if row["name"] in store_view.WORKED_OUT or not (recipe in data_store.GRIDDED or recipe in data_store.POINT_KINDS):
            continue
        if not row["point"]:
            groups = [("gridded", recipe, store_view._recipe(row["name"], recipe)[0])]
        elif recipe == "ices":
            groups = [("ices", code, None) for code in store_view._recipe(row["name"], recipe)[1]]
        elif recipe == "en4":
            groups = [("en4", "en4", None)]
        else:
            groups = [(recipe, recipe, row["name"])]
        for group in groups:
            names.setdefault(group, []).append(row)
    return names


def _periods(group, rows, pieces):
    """The pieces by what they can be removed by, as (what: "Years", "Decades"
    or None if only the whole can go, {period: its pieces}, in words)."""
    if all(isinstance(piece.get("year"), int) for piece in pieces):
        what, period_of = "Years", lambda piece: piece["year"]
    elif group[0] == "gridded" and rows:
        what, every = store_view.periods(rows[0]["name"], rows[0]["recipe"])
        units = {unit: period for period, some in every for unit in some}
        period_of = lambda piece: units.get((piece["url"], None))  # noqa: E731
    else:
        return None, {}, None
    if what is None or any(period_of(piece) is None for piece in pieces):
        return None, {}, None
    found = {}
    for piece in pieces:
        found.setdefault(period_of(piece), []).append(piece)
    found = dict(sorted(found.items()))
    words = store_view._periods_text(what, found)
    return (what if what in ("Years", "Decades") else None), found, words


def _bytes(pieces):
    return sum(p["bytes"] for p in pieces if isinstance(p.get("bytes"), (int, float)))


def _known(held):
    """The pieces that can be asked for: those with an id."""
    return [piece for piece in held if isinstance(piece.get("id"), str) and piece["id"]]


def held(datasets, settings):
    """What the dialog lists, as {"ok", "note" (why there is nothing, or None),
    "rows"}: a row for each dataset held, {"key", "variable", "source", "shared"
    (whether several variables lose it), "held" (in words), "bytes", "ids",
    "what" ("Years", "Decades" or None) and "periods" ([{"label", "ids",
    "bytes", "empty"}], none if only the whole of it can go)}."""
    pieces, _, note = store_view.store_of(settings)
    names, groups = _names(datasets), {}
    for piece in _known(pieces):
        groups.setdefault(_group(piece), []).append(piece)
    if any(group[:2] == _MASK[:2] and group[2] == _sea_ice() for group in groups):
        # it goes with the last of the sea ice (see remove)
        groups.pop(_MASK, None)
    rows = []
    for group, mine in groups.items():
        of = names.get(group, [])
        what, periods, words = _periods(group, of, mine)
        if group[0] == "ices":
            source = ICES_NAMES.get(group[1], f"ICES {group[1]}")
        else:
            source = of[0]["dataset"] if of else str(group[1]).upper()
        rows.append({
            "key": "/".join(str(x) for x in group if x is not None),
            "variable": ", ".join(dict.fromkeys(row["variable"] for row in of)) or str(group[2] or group[1]),
            "source": source,
            "shared": len({row["name"] for row in of}) > 1,
            "held": words or "All of it",
            "bytes": _bytes(mine),
            "ids": [piece["id"] for piece in mine],
            "what": what if len(periods) > 1 else None,
            "periods": [
                {"label": store_view._periods_text(what, [period]), "ids": [p["id"] for p in some], "bytes": _bytes(some),
                 "empty": all(p["path"] is None for p in some)}
                for period, some in periods.items()
            ] if what and len(periods) > 1 else [],
        })
    rows.sort(key=lambda row: (row["variable"].lower(), row["source"].lower()))
    return {"ok": True, "note": note, "rows": rows}


def _sea_ice():
    return store_view._recipe("siconc", "oisst")[0]


def remove(ids, settings):
    """Remove the pieces with these ids from the data store saved in settings
    (see data_store.remove, whose reply this is). Raises ValueError if that
    cannot be done."""
    if not isinstance(ids, list) or not ids or not all(isinstance(x, str) for x in ids):
        raise ValueError("Nothing was chosen to be removed.")
    folder = (settings or {}).get("data_store") or ""
    if not folder:
        raise ValueError(store_view.NOT_SET)
    root = data_store.root(folder)
    if not os.path.isdir(root):
        raise ValueError(store_view.EMPTY)
    pieces, problem = data_store.pieces(root)
    if problem:
        raise ValueError(f"The data store's index could not be read, so nothing was removed: {problem}")
    going = set(ids)
    ice = [p for p in pieces if _group(p) == ("gridded", "oisst", _sea_ice())]
    if ice and all(p["id"] in going for p in ice):
        going |= {p["id"] for p in _known(pieces) if _group(p) == _MASK}
    return data_store.remove(root, going)
