"""View the observational datastore's maps and plots (oceanval.store_viewer), and what the pages say is held of each dataset
(oceanval.store_view), on the made-up store of store_files.py. What is shown is checked against the values the files were
made of, read with xarray. tests/test_store_viewer_browser.py checks the pages."""

import base64
import json
import os
import re
import time

import numpy as np
import pandas as pd
import pytest
import store_files as made
import xarray as xr
from test_app import leftover_dir  # noqa: F401 (autouse)
from test_matchup_viewer import _sources

from oceanval import app as app_module
from oceanval import data_store, store_expand, store_view, store_viewer
from oceanval.app import App

COBE2, WOA23, GLODAPV3 = "temperature/cobe2", "nitrate/woa23", "nitrate/glodapv3"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    folder = tmp_path_factory.mktemp("store")
    made.fill(folder)
    return folder


def opened(folder, tmp_path, view=None):
    app = App(cwd=str(tmp_path))
    app.settings = {"data_store": str(folder)}
    if view is not None:
        assert app.choose("datastore") and app.open_store(view)
    return app


@pytest.fixture
def maps(store, tmp_path):
    app = opened(store, tmp_path, "gridded")
    yield app
    app.reset()


@pytest.fixture
def points(store, tmp_path):
    app = opened(store, tmp_path, "point")
    yield app
    app.reset()


def row_of(name, recipe):
    return next(row for row in app_module.BUILTIN_DATASETS if (row["name"], row["recipe"]) == (name, recipe))


def held_of(folder, name, recipe):
    reply = store_view.view(app_module.BUILTIN_DATASETS, {"data_store": str(folder)})
    return next(row for row in reply["rows"] if (row["name"], row["recipe"]) == (name, recipe))


def area_of(folder, name, recipe):
    return store_view.area(app_module.BUILTIN_DATASETS, {"data_store": str(folder)}, name, recipe)


def ask(app, call, **query):
    """What an endpoint answers a page with, which sends text."""
    reply = getattr(app, call)({key: str(value) for key, value in query.items()})
    assert reply["ok"], reply.get("error")
    return reply


def value_of(app, key, lon, lat, drawn):
    """What the page says is under the pointer, on the map of this number."""
    return ask(app, "store_values", key=key, x=lon, y=lat, drawn=json.dumps({"observation": drawn}))["values"]["observation"]


def column(item, model, name):
    """A column of a figure's data, by the names of its source and of it."""
    return np.asarray(_sources(item)[model][name], dtype="float64")


def plot(app, spot, kind, **query):
    """A plot of a click, once all of it is read."""
    seen = ""
    for _ in range(200):
        reply = ask(app, "store_point_plot", kind=kind, cell=json.dumps(spot["cell"]), page="p", seen=seen, **query)
        if reply["complete"] and reply["item"]:
            assert reply["error"] is None
            return reply
        seen = reply["seen"]
        time.sleep(0.02)
    raise AssertionError("the plot was never all read")


def files(folder):
    return sorted((str(path), path.stat().st_mtime_ns, path.stat().st_size) for path in folder.rglob("*"))


# ---- what is held ----

def test_a_dataset_is_empty_partial_or_complete(store):
    assert held_of(store, "phosphate", "woa23")["state"] == "empty"
    assert held_of(store, "nitrate", "nsbc")["state"] == "complete"
    assert held_of(store, "nitrate", "glodapv3")["state"] == "complete"
    row = held_of(store, "temperature", "cobe2")
    assert row["state"] == "partial" and row["missing_periods"].startswith("1850–1999, 2003–") and row["periods"] == "2000–2002"
    areas = area_of(store, "temperature", "cobe2")["areas"]
    assert [one["when"] for one in areas] == ["2000", "2001", "2002"]
    assert areas[1]["area"] == "lon 0.5 to 19.5, lat 50.5 to 64.5"
    assert any("not the same part for each time" in text for text in row["missing"])


def test_the_view_opens_no_stored_file(store, monkeypatch):
    """The page came seconds late when it read every dataset's area from its files."""
    def opened(path, kind):
        raise AssertionError(f"{path} was opened")
    monkeypatch.setattr(store_view, "_box_of_file", opened)
    row = held_of(store, "temperature", "cobe2")
    assert row["mappable"] and "extent" not in row and "areas" not in row


def test_the_area_is_read_from_the_files_of_that_dataset_alone(store, monkeypatch):
    read, really = [], store_view._box_of_file
    monkeypatch.setattr(store_view, "_box_of_file", lambda path, kind: read.append(path) or really(path, kind))
    before = files(store)
    assert area_of(store, "nitrate", "glodapv3") == {"ok": True, "extent": "lon -40 to -20, lat 40 to 50", "areas": []}
    assert len(read) == 1 and "glodapv3" in read[0]
    # a file for each year of ICES, as their stations are not in the same places
    assert area_of(store, "temperature", "ices")["extent"] == "lon -4 to 2, lat 50 to 56"
    assert len(read) == 3
    assert area_of(store, "phosphate", "woa23") == {"ok": True, "extent": "—", "areas": []}
    assert not area_of(store, "nitrate", "nothing")["ok"] and not area_of(store, "temperature", "en4")["ok"]
    assert len(read) == 3 and files(store) == before


def test_a_dataset_whose_area_is_widened_is_another_row(tmp_path, monkeypatch):
    """The page draws a dataset again when its row changes, and the row does not have its area."""
    root = data_store.prepare(str(tmp_path))
    made.cobe2(root, (2000,))
    before = held_of(tmp_path, "temperature", "cobe2")
    monkeypatch.setitem(made.AREAS, 2000, (-20, 10, 40, 65))
    monkeypatch.setattr(made, "keep", lambda root, entry, write, extension: data_store._save(root, entry, write, extension, lambda old: True))
    made.cobe2(root, (2000,))
    after = held_of(tmp_path, "temperature", "cobe2")
    assert before != after and {k: v for k, v in before.items() if k != "pieces"} == {k: v for k, v in after.items() if k != "pieces"}
    assert area_of(tmp_path, "temperature", "cobe2")["extent"] == "lon -19.5 to 9.5, lat 40.5 to 64.5"


def test_what_a_climatology_lacks_is_said(store):
    row = held_of(store, "nitrate", "woa23")
    assert row["state"] == "partial" and row["missing_periods"] == "June–December" and row["periods"] == "January–May"
    assert "Only the surface is held for April–May, not the water column." in row["missing"]
    decades = held_of(store, "temperature", "woa23")
    assert decades["missing_periods"] == "1955–1964, 1965–1974, 1975–1984, 1985–1994, 2015–2022"


@pytest.mark.parametrize("recipe", ["ices", "wod"])
def test_ices_and_wod_are_never_complete(recipe, tmp_path):
    root = data_store.prepare(str(tmp_path))
    if recipe == "ices":
        made.ices(root)
    else:
        rows = made.casts([(0.0, 50.0)], [2001], [3], [5.0])
        made.keep(root, dict(kind="wod", dataset="wod", url="u", variable="oxygen", year=2001, box=list(data_store.GLOBAL), rows=len(rows)),
                  lambda path: rows.to_csv(path, index=False), ".csv.gz")
    row = held_of(tmp_path, "temperature" if recipe == "ices" else "oxygen", recipe)
    assert row["state"] == "partial" and not row["complete"] and "never marked complete" in " ".join(row["missing"])


def test_the_counts_are_of_what_is_listed(store):
    reply = store_view.view(app_module.BUILTIN_DATASETS, {"data_store": str(store)})
    assert reply["counts"]["gridded"]["complete"] == 1 and reply["counts"]["gridded"]["partial"] == 3
    assert reply["counts"]["point"]["complete"] == 2 and reply["counts"]["point"]["partial"] == 2
    assert sum(sum(one.values()) for one in reply["counts"].values()) == len(reply["rows"])


def test_the_size_of_each_kind_is_that_of_its_files(store):
    reply = store_view.view(app_module.BUILTIN_DATASETS, {"data_store": str(store)})
    index = json.loads((store / "oceanval_datastore" / "oceanval_data_store.json").read_text())
    for kind, point in (("gridded", False), ("point", True)):
        files = [store / "oceanval_datastore" / entry["file"] for entry in index["entries"]
                 if entry["file"] and (entry["kind"] != "gridded") == point]
        assert reply["bytes"][kind] == sum(path.stat().st_size for path in files) > 0


def test_en4_is_not_the_stores_and_stratification_is_not_listed(store):
    reply = store_view.view(app_module.BUILTIN_DATASETS, {"data_store": str(store)})
    assert "en4" not in {row["recipe"] for row in reply["rows"] + reply["datasets"]}
    assert "stratification" not in {row["name"] for row in reply["rows"]}
    # (its casts can still be asked for)
    assert "stratification" in {row["name"] for row in reply["datasets"]}
    _, errors = store_expand.check(
        {"datasets": [{"name": "temperature", "recipe": "en4"}], "start": "2000", "end": "2000", "lon_min": "0", "lon_max": "5",
         "lat_min": "50", "lat_max": "55"}, app_module.BUILTIN_DATASETS)
    assert errors.get("datasets")


# ---- the gridded maps ----

def test_the_times_are_those_of_every_file_in_order(maps):
    found = ask(maps, "store_open", key=COBE2)
    assert len(found["times"]) == 36 and found["times"][0] == "January 2000" and found["times"][-1] == "December 2002"
    assert found["units"] == "°C" and [level["text"] for level in found["levels"]] == ["Surface"]
    months = ask(maps, "store_open", key=WOA23)
    assert months["times"] == ["January", "February", "March", "April", "May"]
    assert [level["text"] for level in months["levels"]] == ["Surface", "5 m", "10 m", "50 m", "100 m"]


@pytest.mark.parametrize("year", list(made.AREAS))
def test_a_map_is_its_own_files_and_every_one_is_in_the_same_frame(maps, year):
    lon, lat = 2.5, 52.5
    ask(maps, "store_open", key=COBE2)
    step = (year - 2000) * 12 + 6
    reply = ask(maps, "store_map", key=COBE2, step=step, level=0)
    drawn = reply["maps"]["observation"]
    # the globe, which 2002 is of
    assert drawn["item"]["extent"] == [-180, 180, -90, 90]
    value = value_of(maps, COBE2, lon, lat, drawn["drawn"])
    assert value == pytest.approx(made.value_at(lon, lat, 7, 0, year), abs=1e-4)
    # outside a year's area there is nothing
    beyond = value_of(maps, COBE2, -120.5, 10.5, drawn["drawn"])
    assert (beyond is None) == (year != 2002)
    # (the area is said as the list of them has it)
    area = next(one["area"] for one in area_of(maps.settings["data_store"], "temperature", "cobe2")["areas"] if one["when"] == str(year))
    assert f"July {year} is held for {area}. The area held is not the same at every time." in reply["notes"]


def test_two_areas_are_in_the_frame_of_both(tmp_path):
    root = data_store.prepare(str(tmp_path))
    made.cobe2(root, (2000, 2001))
    app = opened(tmp_path, tmp_path, "gridded")
    for step in (0, 12):
        item = ask(app, "store_map", key=COBE2, step=step, level=0)["maps"]["observation"]["item"]
        assert item["extent"] == [-10, 20, 45, 65]
        assert item["aspect"] == pytest.approx(20 / (30 * np.cos(np.radians(55))), rel=1e-6)
    app.reset()


def test_the_colours_are_of_every_area(maps):
    ask(maps, "store_open", key=COBE2)
    got = ask(maps, "store_limits", key=COBE2, level=0)
    lons, lats = np.meshgrid(*made.centres(made.AREAS[2002]))
    every = np.stack([made.value_at(lons, lats, month, 0, 2002) for month in range(1, 13)])
    assert got["vmax"] == pytest.approx(every.max(), rel=0.02) and got["vmin"] == pytest.approx(every.min(), abs=0.3)


def test_a_depth_that_a_month_does_not_have_is_said(maps):
    levels = ask(maps, "store_open", key=WOA23)["levels"]
    at = levels[3]["level"]
    drawn = ask(maps, "store_map", key=WOA23, step=1, level=at)["maps"]["observation"]["drawn"]
    value = value_of(maps, WOA23, -3.5, 50.5, drawn)
    assert value == pytest.approx(made.value_at(-3.5, 50.5, 2, 50), abs=1e-4)
    reply = maps.store_map({"key": WOA23, "step": "3", "level": str(at)})
    assert not reply["ok"] and reply["error"] == "Only the surface is in the data store for April."
    # and the surface of that month is there
    drawn = ask(maps, "store_map", key=WOA23, step=3, level=levels[0]["level"])["maps"]["observation"]["drawn"]
    value = value_of(maps, WOA23, -3.5, 50.5, drawn)
    assert value == pytest.approx(made.value_at(-3.5, 50.5, 4, 0), abs=1e-4)


def test_a_decade_is_chosen_where_there_are_several(maps):
    found = ask(maps, "store_open", key="temperature/woa23")
    assert [one["text"] for one in found["decades"]] == ["1995–2004", "2005–2014"]
    # the last to start with
    assert found["key"] == "temperature/woa23/2005-2014" and len(found["times"]) == 12
    for decade in made.DECADES:
        key = "temperature/woa23/{}-{}".format(*decade)
        assert ask(maps, "store_open", key=key)["key"] == key
        drawn = ask(maps, "store_map", key=key, step=0, level=0)["maps"]["observation"]["drawn"]
        value = value_of(maps, key, -3.5, 50.5, drawn)
        assert value == pytest.approx(made.value_at(-3.5, 50.5, 1, 0, decade[0]), abs=1e-4)


# ---- a click on a map ----

def click(app, key, lon, lat, step=0, level=0):
    ask(app, "store_open", key=key)
    drawn = ask(app, "store_map", key=key, step=step, level=level)["maps"]["observation"]["drawn"]
    return ask(app, "store_point", key=key, step=step, level=level, x=lon, y=lat, drawn=drawn)


def test_a_time_series_has_every_year_that_has_the_place(maps):
    # 2000's, 2001's and 2002's areas all have it
    spot = click(maps, COBE2, 2.5, 52.5)
    assert [one["kind"] for one in spot["plots"]] == ["series", "seasonal"] and len(spot["cell"]) == 3
    drawn = plot(maps, spot, "series", key=COBE2, step=0, level=0)
    expected = [made.value_at(2.5, 52.5, month, 0, year) for year in made.AREAS for month in range(1, 13)]
    np.testing.assert_allclose(column(drawn["item"], "pt-line", "v0"), expected, atol=1e-4)


def test_a_time_series_has_a_gap_where_a_year_does_not_have_the_place(maps):
    # only 2000's and the globe's have it
    spot = click(maps, COBE2, -7.5, 47.5)
    assert len(spot["cell"]) == 2
    values = column(plot(maps, spot, "series", key=COBE2, step=0, level=0)["item"], "pt-line", "v0")
    # the line breaks in 2001 (a value that is not there), and does not cross it
    expected = [made.value_at(-7.5, 47.5, month, 0, year) if year != 2001 else np.nan for year in made.AREAS for month in range(1, 13)]
    np.testing.assert_allclose(values, expected, atol=1e-4)


def test_a_click_outside_the_area_of_the_time_finds_nothing(maps):
    ask(maps, "store_open", key=COBE2)
    drawn = ask(maps, "store_map", key=COBE2, step=0, level=0)["maps"]["observation"]["drawn"]
    assert not ask(maps, "store_point", key=COBE2, step=0, level=0, x=100, y=0, drawn=drawn)["found"]


def test_a_profile_and_the_seasonal_cycle_of_a_climatology(maps):
    spot = click(maps, WOA23, -3.5, 50.5)
    assert [one["kind"] for one in spot["plots"]] == ["seasonal", "profile", "meanprofile"]
    cycle = plot(maps, spot, "seasonal", key=WOA23, step=0, level=0)
    np.testing.assert_allclose(column(cycle["item"], "pt-line", "y"), [made.value_at(-3.5, 50.5, month) for month in range(1, 6)], atol=1e-4)
    profile = plot(maps, spot, "profile", key=WOA23, step=2, level=0)
    np.testing.assert_allclose(column(profile["item"], "pt-line", "x"), made.value_at(-3.5, 50.5, 3, made.DEPTHS), atol=1e-4)
    # April has the surface alone, so no profile
    assert "profile" not in [one["kind"] for one in click(maps, WOA23, -3.5, 50.5, step=3)["plots"]]


def test_the_mean_profile_is_of_the_months_with_the_water_column(maps):
    spot = click(maps, WOA23, -3.5, 50.5)
    drawn = plot(maps, spot, "meanprofile", key=WOA23, step=0, level=0)
    expected = np.mean([made.value_at(-3.5, 50.5, month, made.DEPTHS) for month in made.DEEP], axis=0)
    np.testing.assert_allclose(column(drawn["item"], "pt-line", "x"), expected, atol=1e-4)


# ---- sea ice ----

def ice(root, mask=True):
    """A month of OISST's sea ice, with none of it south of 60 N, where its file has no value; and its land-sea mask."""
    area = (0, 20, 50, 70)
    when = pd.DatetimeIndex(["2001-01-01"])
    ds = made.field(area, when, "icec", value=lambda lon, lat, month, depth, year: 0 * lon + 0.4, missing=lambda lon, lat: lat < 60)
    made.gridded(root, "siconc", "oisst", (None, 2001), ds, area)
    if mask:
        # land is west of 5 E
        sea = made.field((-180, 180, -90, 90), when, "lsmask", value=lambda lon, lat, month, depth, year: np.where(lon < 5, 0.0, 1.0))
        made.keep(root, dict(kind="gridded", dataset="oisst", url="mask", variable="lsmask", year=None, levels="all", box=list(data_store.GLOBAL)),
                  sea.to_netcdf, ".nc")


@pytest.mark.parametrize("mask", [True, False])
def test_open_water_is_0_as_a_validation_has_it_if_the_mask_is_there(mask, tmp_path):
    ice(data_store.prepare(str(tmp_path)), mask)
    app = opened(tmp_path, tmp_path, "gridded")
    ask(app, "store_open", key="siconc/oisst")
    reply = ask(app, "store_map", key="siconc/oisst", step=0, level=0)
    drawn = reply["maps"]["observation"]["drawn"]

    def at(lon, lat):
        return value_of(app, "siconc/oisst", lon, lat, drawn)

    assert at(10.5, 65.5) == pytest.approx(0.4)
    assert at(10.5, 55.5) == (0 if mask else None) and at(2.5, 55.5) is None
    assert (store_viewer.OPEN_WATER in reply["notes"]) is not mask
    app.reset()


# ---- the point maps ----

def index_of(app, reply):
    """The data of a point map, as its script gives them to the page."""
    with open(app.matchup_points_file(f"{reply['id']}.js"), encoding="utf-8") as file:
        text = file.read()
    return json.loads("[" + re.fullmatch(r"OceanValMap\.index\((.*)\);\n", text, re.S)[1] + "]")[1]


def unpacked(text, kind="f4"):
    return np.frombuffer(base64.b64decode(text), dtype=f"<{kind}")


def seen(index):
    view = index["views"]["0"]
    lon, lat = unpacked(index["lon"], "f8"), unpacked(index["lat"], "f8")
    at = unpacked(view["location"], "i4")
    return {(lon[one], lat[one]): (value, n) for one, value, n in zip(at, unpacked(view["bias"]), unpacked(view["rows"], "i4"))}


def test_the_map_starts_with_the_mean_of_all_depths(points):
    reply = ask(points, "store_points", key=GLODAPV3)
    assert tuple(reply["depths"]) == (0, None)
    index = index_of(points, reply)
    assert index["alone"] and index["where"] == "" and index["units"]
    rows = made.glodapv3_rows().groupby(["lon", "lat"]).observation.agg(["mean", "size"])
    got = seen(index)
    assert set(got) == set(rows.index) and len(got) == 4
    for place, (value, n) in got.items():
        assert value == pytest.approx(rows.loc[place, "mean"], rel=1e-5) and n == rows.loc[place, "size"]


def test_a_click_has_every_depth_whatever_the_maps_are(points):
    index = index_of(points, ask(points, "store_points", key=GLODAPV3, depths="[0, 5]"))
    assert index["where"] == " from 0 to 5 m" and len(seen(index)) == 3
    # but for the place with nothing in them, which is not there
    rows = made.glodapv3_rows()
    assert unpacked(index["count"], "i4").sum() == len(rows[rows.lon != -40])


@pytest.mark.parametrize("low, high", [(None, None), (0, 5), (4, 100), (50, None), (None, 50), (100, 100)])
def test_the_map_is_the_mean_of_the_values_between_the_depths(points, low, high):
    reply = ask(points, "store_points", key=GLODAPV3, depths=json.dumps([low, high]))
    assert tuple(reply["depths"]) == (low, high)
    rows = made.glodapv3_rows()
    rows = rows[(rows.depth >= (0 if low is None else low)) & (rows.depth <= (1e9 if high is None else high))]
    rows = rows.groupby(["lon", "lat"]).observation.agg(["mean", "size"])
    got = seen(index_of(points, reply))
    assert set(got) == set(rows.index)
    for place, (value, n) in got.items():
        assert value == pytest.approx(rows.loc[place, "mean"], rel=1e-5) and n == rows.loc[place, "size"]


def _bars(index):
    """The colour bars of a map: (its name, whether it is shown)."""
    found = []

    def look(node):
        if isinstance(node, dict):
            if node.get("name") == "ColorBar":
                has = node["attributes"]
                found.append((has["name"], has.get("visible", True)))
            for one in node.values():
                look(one)
        elif isinstance(node, list):
            for one in node:
                look(one)

    look(index["map"])
    return sorted(found)


@pytest.mark.parametrize("log", [False, True])
def test_a_map_of_values_has_a_regular_and_a_logarithmic_scale(points, monkeypatch, log):
    monkeypatch.setattr(store_viewer.skill, "is_log", lambda name: log)
    index = index_of(points, ask(points, "store_points", key="macrobenthos/nsbs"))
    values = np.concatenate([unpacked(view["bias"]) for view in index["views"].values()]).astype("float64")
    scales = index["scales"]
    assert scales["log"] is log
    assert scales["regular"] == pytest.approx(np.percentile(values, (1, 99)), rel=1e-5)
    assert scales["logarithmic"] == pytest.approx(np.percentile(values[values > 0], (1, 99)), rel=1e-5)
    assert _bars(index) == [("mm-bar", not log), ("mm-bar-log", log)]


def test_values_that_are_never_above_0_have_no_logarithmic_scale(points, monkeypatch):
    rows = made.nsbs_rows()
    monkeypatch.setattr(store_viewer, "stored_points", lambda *_: rows.assign(observation=-rows.observation.abs()))
    monkeypatch.setattr(store_viewer.skill, "is_log", lambda name: True)
    index = index_of(points, ask(points, "store_points", key="macrobenthos/nsbs"))
    assert index["scales"]["logarithmic"] is None and index["scales"]["log"] is False
    assert _bars(index) == [("mm-bar", True)]


def test_depths_with_nothing_at_them_are_said_and_can_be_changed(points):
    reply = points.store_points({"key": GLODAPV3, "depths": "[20, 30]"})
    assert reply == {"ok": False, "error": "There are no observations between 20 and 30 m.", "depths": (20, 30),
                     "years": (2001, 2003), "all_years": [2001, 2002, 2003]}


@pytest.mark.parametrize("depths", ["[5, 1]", "[-1, 5]", '["a", 5]', "[1]", "x", "3", "[NaN, 5]", "[0, Infinity]"])
def test_depths_that_are_not_are_refused(points, depths):
    reply = points.store_points({"key": GLODAPV3, "depths": depths})
    assert not reply["ok"] and "depths" not in reply and ("epth" in reply["error"] or "deeper" in reply["error"])


def test_a_dataset_with_no_depths_has_no_choice_of_them(points):
    reply = ask(points, "store_points", key="macrobenthos/nsbs", depths="[0, 5]")
    assert reply["depths"] is None and index_of(points, reply)["where"] == ""


def test_ices_leaves_out_what_failed_its_checks_and_joins_the_years(points):
    for name, more in (("temperature", 0), ("salinity", 20)):
        index = index_of(points, ask(points, "store_points", key=f"{name}/ices", depths="[null, null]"))
        every = pd.concat([made.casts([(-4.0, 50.0), (2.0, 56.0)], [year], [3, 9], [1.0, 30.0]).iloc[1:] for year in (1999, 2001)])
        expected = every.groupby(["lon", "lat"]).observation.mean() + more
        got = seen(index)
        assert {place: value for place, (value, _) in got.items()} == {place: pytest.approx(expected[place], rel=1e-5) for place in expected.index}


def test_what_is_selected_is_saved(points, tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    asked = {"key": GLODAPV3, "depths": [0, 5], "months": [8], "lon": [-25, -15], "lat": [39, 41], "directory": str(folder), "name": "mine"}
    reply = points.store_points_save(asked)
    assert reply["ok"] and reply["rows"] == 4
    saved, rows = pd.read_csv(folder / "mine.csv"), made.glodapv3_rows()
    expected = rows[(rows.lat == 40) & (rows.month == 8) & (rows.depth <= 5)]
    pd.testing.assert_frame_equal(saved, expected.reset_index(drop=True), check_dtype=False)
    assert points.store_points_save(asked) == {"ok": False, "exists": "mine.csv"}


def test_nothing_is_saved_in_the_store(points, store):
    before = files(store)
    reply = points.store_points_save({
        "key": GLODAPV3, "months": None, "lon": [-180, 180], "lat": [-90, 90],
        "directory": data_store.root(str(store)), "name": "mine",
    })
    assert not reply["ok"] and "outside the data store" in reply["error"] and files(store) == before


@pytest.mark.parametrize("first, last", [(2001, 2001), (2002, 2003), (2001, 2003)])
def test_the_map_is_of_the_years_asked_for(points, first, last):
    reply = ask(points, "store_points", key=GLODAPV3, years=json.dumps([first, last]))
    assert tuple(reply["years"]) == (first, last) and reply["all_years"] == [2001, 2002, 2003]
    rows = made.glodapv3_rows()
    rows = rows[rows.year.between(first, last)].groupby(["lon", "lat"]).observation.agg(["mean", "size"])
    got = seen(index_of(points, reply))
    assert set(got) == set(rows.index)
    for place, (value, n) in got.items():
        assert value == pytest.approx(rows.loc[place, "mean"], rel=1e-5) and n == rows.loc[place, "size"]


def test_the_map_starts_with_every_year(points):
    reply = ask(points, "store_points", key=GLODAPV3)
    assert tuple(reply["years"]) == (2001, 2003) and reply["all_years"] == [2001, 2002, 2003]


def test_observations_with_no_year_have_no_choice_of_them(points, monkeypatch):
    rows = made.nsbs_rows().drop(columns="year")
    monkeypatch.setattr(store_viewer, "stored_points", lambda *_: rows)
    reply = ask(points, "store_points", key="macrobenthos/nsbs", years="[1990, 1991]")
    assert reply["years"] is None and reply["all_years"] == [] and len(seen(index_of(points, reply))) == 3


def test_nothing_at_the_depths_in_the_years_names_both(points):
    reply = points.store_points({"key": GLODAPV3, "depths": "[20, 30]", "years": "[2001, 2002]"})
    assert reply["error"] == "There are no observations in 2001 to 2002 between 20 and 30 m."
    assert reply["all_years"] == [2001, 2002, 2003] and tuple(reply["years"]) == (2001, 2002)


@pytest.mark.parametrize("years", ["[2003, 2001]", '["a", 2001]', "[2001]", "x", "2001"])
def test_years_that_are_not_are_refused(points, years):
    reply = points.store_points({"key": GLODAPV3, "years": years})
    assert not reply["ok"] and ("years" in reply["error"] or "From" in reply["error"])


def test_only_the_years_chosen_are_saved(points, tmp_path):
    folder = tmp_path / "saved"
    folder.mkdir()
    reply = points.store_points_save({
        "key": GLODAPV3, "years": [2002, 2002], "months": None, "lon": [-180, 180], "lat": [-90, 90],
        "directory": str(folder), "name": "mine",
    })
    rows = made.glodapv3_rows()
    expected = rows[rows.year == 2002]
    assert reply["ok"] and reply["rows"] == len(expected)
    pd.testing.assert_frame_equal(pd.read_csv(folder / "mine.csv"), expected.reset_index(drop=True), check_dtype=False)


# ---- it only looks, and only at the store ----

def test_looking_changes_nothing_in_the_store(store, tmp_path):
    before = files(store)
    app = opened(store, tmp_path, "gridded")
    spot = click(app, COBE2, 2.5, 52.5)
    plot(app, spot, "series", key=COBE2, step=0, level=0)
    assert app.back({}) and app.view == "datastore"
    assert app.open_store("point")
    ask(app, "store_points", key="temperature/ices")
    app.reset()
    assert files(store) == before


@pytest.mark.parametrize("key", ["", "nitrate", "nitrate/en4", "/etc/passwd", "../nitrate/woa23", "nitrate/glodapv3", "temperature/en4"])
def test_only_a_dataset_of_the_page_can_be_asked_for(maps, key):
    assert maps.store_open({"key": key}) == {"ok": False, "error": "That dataset is not there."}


def test_a_dataset_that_is_not_held_is_said(maps, points):
    assert maps.store_open({"key": "phosphate/woa23"}) == {"ok": False, "error": "Nothing of this dataset is in the data store."}
    assert not points.store_points({"key": "nitrate/hansell"})["ok"]


def test_the_pages_are_reached_from_the_one_with_the_tiles(store, tmp_path):
    app = opened(store, tmp_path)
    assert not app.open_store("gridded")
    assert app.choose("datastore") and not app.open_store("other")
    assert app.open_store("gridded") and app.view == "store_maps"
    assert app.back({}) and app.view == "datastore" and app.back({}) and app.view == "home"
    # with no folder for it there is nothing to open, but a way to the preferences
    app.settings = {"data_store": None}
    assert app.choose("datastore") and not app.open_store("gridded")
    assert app.choose("preferences") and app.back({}) and app.view == "datastore"


def test_what_is_added_is_there_when_a_dataset_is_opened_again(tmp_path):
    root = data_store.prepare(str(tmp_path))
    made.cobe2(root, (2000,))
    app = opened(tmp_path, tmp_path, "gridded")
    assert len(ask(app, "store_open", key=COBE2)["times"]) == 12
    made.cobe2(root, (2001,))
    assert len(ask(app, "store_open", key=COBE2)["times"]) == 24
    app.reset()


def test_the_values_are_those_of_the_files(store):
    """What the other tests take the files to hold, read from them."""
    held, _, _ = store_view.store_of({"data_store": str(store)})
    piece = next(p for p in held if p["dataset"] == "cobe2" and p["year"] == 2002)
    assert os.path.isfile(piece["path"])
    with xr.open_dataset(piece["path"]) as ds:
        assert float(ds.lon.max()) > 180
        value = float(ds.sst.sel(lon=357.5, lat=52.5).isel(time=6))
    assert value == pytest.approx(made.value_at(-2.5, 52.5, 7, 0, 2002), abs=1e-4)
