"""A dataset of the observational datastore in a panel of the simulation viewer (oceanval.viewer_store), over HTTP, on the
made-up store of store_files.py: what is shown is checked against the values its files were made of.
tests/test_viewer_store_browser.py checks the page."""

import json
import time

import numpy as np
import pandas as pd
import pytest
import store_files as made
from test_app import get_json, leftover_dir, post  # noqa: F401 (leftover_dir is autouse)
from test_store_viewer import column, files, ice
from test_viewer_app import _view, _wait_for, app, open_viewer  # noqa: F401 (app is a fixture)
from test_viewer_linked_point import months_of, run

from oceanval import data_store, store_viewer
from oceanval.cf_times import MONTHS

COBE2, WOA23, WOA23T, NSBC = "temperature/cobe2", "nitrate/woa23", "temperature/woa23", "nitrate/nsbc"
NITRATE, TEMPERATURE = "Nitrate concentration", "Temperature"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    folder = tmp_path_factory.mktemp("store")
    made.fill(folder)
    return folder


def _panel(app, folder, key, panel=2):
    """A panel with a dataset of the store in folder: what the page is told of it."""
    app.settings = dict(app.settings, data_store=str(folder))
    if app.view != "viewer":
        assert open_viewer(app) == (200, {"ok": True})
    while panel not in app.viewers:
        assert post(app, "/api/viewer/add") == (200, {"ok": True})
    if app.viewers[panel].source != "store":
        assert post(app, "/api/viewer/source", {"viewer": panel, "source": "store"})[0] == 200
    assert post(app, "/api/viewer/store_open", {"viewer": panel, "key": key}) == (200, {"ok": True})
    _wait_for(app, "viewer", panel=panel)
    return get_json(app, "/api/viewer/catalogue", viewer=panel)[1]


def _map(app, name, panel=2, **query):
    return get_json(app, "/api/viewer/plot", viewer=panel, stream=0, vars=json.dumps([name]), **{"step": 0, "level": 0, **query})[1]


def _value(app, name, lon, lat, panel=2, **query):
    """The value the map at a time and depth has at a place (None: it has none), by the viewer's own reading of it."""
    found = app.viewers[panel].catalogue
    data, _ = found.field(0, [name], query.get("step", 0), query.get("level", 0))
    cell = found.nearest(0, [name], lon, lat, 0.6)
    value = None if cell is None else float(data.isel(cell))
    return None if value is None or np.isnan(value) else value


def _click(app, name, lon, lat, panel=2, **query):
    reply = _map(app, name, panel, **query)
    return get_json(app, "/api/viewer/point", **{
        "viewer": panel, "stream": 0, "vars": json.dumps([name]), "step": 0, "level": 0, "x": lon, "y": lat, "drawn": reply["drawn"], **query,
    })[1]


def _plot(app, name, spot, kind, panel=2, **query):
    seen = ""
    for _ in range(300):
        reply = get_json(app, "/api/viewer/point/plot", **{
            "viewer": panel, "stream": 0, "vars": json.dumps([name]), "step": 0, "level": 0, "kind": kind, "cell": json.dumps(spot["cell"]),
            "page": "p", "seen": seen, **query,
        })[1]
        assert reply["ok"], reply
        if reply["complete"]:
            assert reply["error"] is None and reply["item"], reply
            return reply
        seen = reply["seen"]
    raise AssertionError("the plot was never all read")


# ---- what it is ----

def test_every_year_and_area_is_one_file_type(app, store):
    before = files(store)
    told = _panel(app, store, COBE2)
    (stream,), (entry,) = told["streams"], told["variables"][TEMPERATURE]["streams"]
    assert (stream["steps"], stream["has_times"], stream["months"], stream["resolution"]) == (36, True, None, "monthly")
    assert (stream["first"][:10], stream["last"][:10]) == ("2000-01-01", "2002-12-01")
    assert entry["shape"] == [36, 180, 360] and told["variables"][TEMPERATURE]["units"] == "°C"
    assert told["store"]["key"] == COBE2 and told["store"]["source"] == "COBE-SST 2"
    state = app.viewers[2].state()
    assert (state["source"], state["dataset"], state["title"]) == ("store", COBE2, "Temperature (COBE-SST 2)")
    # the longitudes of 2002's file go from 0 to 360, and the other years' from -180 to 180
    for step, year in ((0, 2000), (13, 2001), (26, 2002)):
        west, east, south, north = made.AREAS[year]
        for lon, lat in ((-7.5, 47.5), (2.5, 52.5), (12.5, 62.5), (-120.5, -33.5)):
            inside = west < lon < east and south < lat < north
            expected = pytest.approx(made.value_at(lon, lat, step % 12 + 1, 0, year), abs=1e-4) if inside else None
            assert _value(app, TEMPERATURE, lon, lat, step=step) == expected
    reply = _map(app, TEMPERATURE, step=13)
    assert reply["ok"] and reply["when"][:7] == "2001-02"
    assert len(reply["said"]) == 1 and reply["said"][0].startswith("February 2001 is held for ") and reply["said"][0].endswith("The area held is not the same at every time.")
    assert files(store) == before


def test_areas_that_do_not_meet_are_on_one_grid(app, tmp_path):
    (tmp_path / "store").mkdir()
    root = data_store.prepare(str(tmp_path / "store"))
    for year, area in ((2000, (-40, -30, 10, 20)), (2001, (5, 12, 50, 56))):
        when = pd.DatetimeIndex([f"{year}-{month:02d}-01" for month in range(1, 13)])
        made.gridded(root, "temperature", "cobe2", (None, year), made.field(area, when, "sst"), area)
    told = _panel(app, tmp_path / "store", COBE2)
    # a cell for each degree between them too, which has nothing
    assert told["variables"][TEMPERATURE]["streams"][0]["shape"] == [24, 46, 52]
    catalogue = app.viewers[2].catalogue
    np.testing.assert_allclose(catalogue.lon, np.arange(-39.5, 12)), np.testing.assert_allclose(catalogue.lat, np.arange(10.5, 56))
    assert _value(app, TEMPERATURE, -35.5, 15.5) == pytest.approx(made.value_at(-35.5, 15.5, 1, 0, 2000), abs=1e-4)
    assert _value(app, TEMPERATURE, 8.5, 53.5) is None and _value(app, TEMPERATURE, -10.5, 30.5) is None
    assert _value(app, TEMPERATURE, 8.5, 53.5, step=12) == pytest.approx(made.value_at(8.5, 53.5, 1, 0, 2001), abs=1e-4)


def test_the_months_of_a_climatology_have_no_year(app, store):
    told = _panel(app, store, WOA23)
    stream, entry = told["streams"][0], told["variables"][NITRATE]["streams"][0]
    # the five that are held
    assert stream["times"] == list(MONTHS[:5]) and stream["months"] == [1, 2, 3, 4, 5] and not stream["has_times"]
    assert entry["level_values"] == made.DEPTHS.tolist() and entry["surface_level"] == 0
    for level, depth in enumerate(made.DEPTHS):
        assert _value(app, NITRATE, -3.5, 50.5, step=2, level=level) == pytest.approx(made.value_at(-3.5, 50.5, 3, depth), abs=1e-4)
    # April has the surface alone
    assert _map(app, NITRATE, step=3)["ok"]
    assert _map(app, NITRATE, step=3, level=2) == {"ok": False, "error": "Only the surface is in the data store for April."}
    # an animation's scale is of the months that have the depth
    scale = get_json(app, "/api/viewer/limits", viewer=2, stream=0, vars=json.dumps([NITRATE]), level=4)[1]
    area = made.centres(made.WOA_AREA)
    lons, lats = np.meshgrid(*area)
    every = np.stack([made.value_at(lons, lats, month, 100) for month in made.DEEP])
    assert (scale["vmin"], scale["vmax"]) == pytest.approx((every.min(), every.max()), rel=0.05)


def test_a_decade_is_one_dataset(app, store):
    told = _panel(app, store, WOA23T)
    # the last, if none is asked for
    assert told["store"]["key"] == f"{WOA23T}/2005-2014" and [one["text"] for one in told["store"]["decades"]] == ["1995–2004", "2005–2014"]
    assert app.viewers[2].title == "Temperature (World Ocean Atlas 2023, 2005–2014)"
    late = _value(app, TEMPERATURE, -3.5, 50.5)
    _panel(app, store, f"{WOA23T}/1995-2004")
    assert late - _value(app, TEMPERATURE, -3.5, 50.5) == pytest.approx(5, abs=1e-4)


def test_sea_ice_is_as_a_validation_has_it(app, tmp_path):
    (tmp_path / "store").mkdir()
    ice(data_store.prepare(str(tmp_path / "store")))
    told = _panel(app, tmp_path / "store", "siconc/oisst")
    name, = told["variables"]
    assert _value(app, name, 10.5, 65.5) == pytest.approx(0.4, abs=1e-6)
    # open water is 0, and land is not
    assert _value(app, name, 10.5, 55.5) == 0 and _value(app, name, 2.5, 55.5) is None
    spot = _click(app, name, 10.5, 55.5)
    assert spot["found"] and spot["value"] == "0"


# ---- a click ----

def test_a_time_series_is_of_every_file_that_has_the_place(app, store):
    _panel(app, store, COBE2)
    spot = _click(app, TEMPERATURE, 2.5, 52.5)
    assert spot["title"] == TEMPERATURE and spot["units"] == "°C" and [one["kind"] for one in spot["plots"]] == ["series", "seasonal", "monthyear"]
    drawn = _plot(app, TEMPERATURE, spot, "series")
    expected = [made.value_at(2.5, 52.5, month, 0, year) for year in made.AREAS for month in range(1, 13)]
    np.testing.assert_allclose(column(drawn["item"], "pt-line", "v0"), expected, atol=1e-4)


def test_a_time_series_has_a_gap_where_a_year_does_not_have_the_place(app, store):
    _panel(app, store, COBE2)
    spot = _click(app, TEMPERATURE, -7.5, 47.5)
    values = column(_plot(app, TEMPERATURE, spot, "series")["item"], "pt-line", "v0")
    expected = [made.value_at(-7.5, 47.5, month, 0, year) if year != 2001 else np.nan for year in made.AREAS for month in range(1, 13)]
    np.testing.assert_allclose(values, expected, atol=1e-4)
    # a place that only 2002 has is there to click on any map, as land is where there is nothing
    spot = _click(app, TEMPERATURE, 100.5, 0.5)
    assert spot["found"]
    values = column(_plot(app, TEMPERATURE, spot, "series")["item"], "pt-line", "v0")
    assert np.isnan(values[:24]).all()
    np.testing.assert_allclose(values[24:], [made.value_at(100.5, 0.5, month, 0, 2002) for month in range(1, 13)], atol=1e-4)


def test_the_profiles_of_a_climatology(app, store):
    _panel(app, store, WOA23)
    spot = _click(app, NITRATE, -3.5, 50.5, step=2)
    kinds = [one["kind"] for one in spot["plots"]]
    assert "profile" in kinds and "meanprofile" in kinds
    profile = _plot(app, NITRATE, spot, "profile", step=2)
    np.testing.assert_allclose(column(profile["item"], "pt-line", "x"), made.value_at(-3.5, 50.5, 3, made.DEPTHS), atol=1e-4)
    expected = np.mean([made.value_at(-3.5, 50.5, month, made.DEPTHS) for month in made.DEEP], axis=0)
    # (of the months with the water column, whichever month is shown: April has the surface alone, so no profile of its own)
    for step in (2, 3):
        spot = _click(app, NITRATE, -3.5, 50.5, step=step)
        drawn = _plot(app, NITRATE, spot, "meanprofile", step=step)
        mean = column(drawn["item"], "pt-line", "x")
        np.testing.assert_allclose(mean[1:], expected[1:], atol=1e-4)
    assert "profile" not in [one["kind"] for one in spot["plots"]]


# ---- units ----

def test_a_dataset_is_in_its_own_units_until_others_are_asked_for(app, store):
    _panel(app, store, NSBC)
    reply = _map(app, NITRATE)
    assert reply["units_said"]["units"] == "mmol m⁻³" and not reply["units_said"]["changed"]
    maps = [{"viewer": 2, "label": "n", "stream": 0, "vars": [NITRATE]}]
    assert post(app, "/api/viewer/units", {"maps": maps, "units": "mg N m-3"})[0] == 200
    # milligrams of nitrogen
    assert _map(app, NITRATE)["clim"] == pytest.approx([14.007 * one for one in reply["clim"]], rel=1e-3)
    # the same dataset read again keeps them, and another does not
    _panel(app, store, NSBC)
    assert _map(app, NITRATE)["units_said"]["changed"]
    _panel(app, store, WOA23)
    assert not _map(app, NITRATE)["units_said"]["changed"]


# ---- beside a simulation ----

def _both(app, panel, name="thetao", step=0, other=0, level=0, labels=("model", "obs")):
    return json.dumps([
        {"viewer": 1, "label": labels[0], "stream": 0, "vars": ["thetao"], "step": step, "level": level},
        {"viewer": panel, "label": labels[1], "stream": 0, "vars": [name], "step": other, "level": level},
    ])


def test_it_is_subtracted_in_the_models_units(app, store, tmp_path):
    # the model's temperature in kelvin, on a 1 degree grid
    _view(app, run(tmp_path / "model", units="K", offset=273.15), ndown="0")
    _panel(app, store, COBE2)
    lon, lat = 2.5, 52.5
    model = app.viewers[1].catalogue
    reply = get_json(app, "/api/viewer/linked", maps=_both(app, 2, TEMPERATURE), difference="[1, 2]")[1]
    assert reply["ok"] and reply["units_text"] == "K" and "obs is converted from °C to K." in reply["notes"]
    assert reply["difference"]["ok"], reply["difference"]
    drawn = json.dumps({"1": reply["maps"]["1"]["drawn"], "2": reply["maps"]["2"]["drawn"], "difference": reply["difference"]["drawn"]})
    found = get_json(app, "/api/viewer/linked/values", x=lon, y=lat, drawn=drawn)[1]["values"]
    data, _ = model.field(0, ["thetao"], 0, 0)
    there = float(data.sel(lon=lon, lat=lat, method="nearest"))
    assert found["1"] == pytest.approx(there, abs=1e-3)
    assert found["2"] == pytest.approx(made.value_at(lon, lat, 1, 0, 2000) + 273.15, abs=1e-3)
    assert found["difference"] == pytest.approx(found["1"] - found["2"], abs=0.05)


def test_a_dataset_and_a_simulation_are_on_one_plot(app, store, tmp_path):
    folder = run(tmp_path / "model")
    _view(app, folder, ndown="0")
    _panel(app, store, WOA23T)
    ask = {"maps": json.dumps([
        {"viewer": 1, "label": "model", "stream": 0, "vars": ["thetao"], "step": 0, "level": 0, "first": "", "last": "", "colour": 0},
        {"viewer": 2, "label": "obs", "stream": 0, "vars": [TEMPERATURE], "step": 0, "level": 0, "first": "", "last": "", "colour": 1, "by_month": "By the month."},
    ])}
    spot = get_json(app, "/api/viewer/linked/point", **ask, x=-3.5, y=50.5, of=1)[1]
    assert spot["ok"] and set(spot["cell"]) == {"1", "2"}, spot
    seen = ""
    for _ in range(300):
        reply = get_json(app, "/api/viewer/linked/point/plot", **ask, kind="seasonal", cell=json.dumps(spot["cell"]), ref=spot["ref"], level=0, page="p", seen=seen, difference="[1, 2]")[1]
        if reply["complete"]:
            break
        seen = reply["seen"]
    assert reply["item"] and reply["error"] is None, reply
    text = json.dumps(reply["item"])
    assert "model" in text and "obs" in text and "By the month." in reply["notes"]


# ---- the panel ----

def test_what_is_asked_of_a_panel(app, store):
    app.settings = dict(app.settings, data_store=str(store))
    assert open_viewer(app) == (200, {"ok": True})
    # neither panel 1 nor one that is added shows anything until the user has said what
    assert post(app, "/api/viewer/add")[0] == 200 and [app.viewers[number].source for number in (1, 2)] == [None, None]
    assert post(app, "/api/viewer/store_open", {"viewer": 1, "key": COBE2})[0] == 409
    assert post(app, "/api/viewer/store_open", {"viewer": 2, "key": COBE2})[0] == 409
    assert post(app, "/api/viewer/source", {"viewer": 2, "source": "elsewhere"})[0] == 409
    assert post(app, "/api/viewer/source", {"viewer": 2, "source": "netcdf"})[0] == 200
    assert post(app, "/api/viewer/source", {"viewer": 2, "source": None})[0] == 200 and app.viewers[2].source is None
    assert post(app, "/api/viewer/source", {"viewer": 2, "source": "store"})[0] == 200
    # one that is not held, a point dataset and a path are said to be nothing that can be shown
    for key, said in (("phosphate/nsbc", "Nothing of this dataset"), ("nitrate/glodapv3", "not there"), ("../../etc/passwd", "not there")):
        assert post(app, "/api/viewer/store_open", {"viewer": 2, "key": key})[0] == 200
        for _ in range(100):
            if app.viewers[2].error:
                break
            time.sleep(0.02)
        assert said in app.viewers[2].error and app.viewers[2].view == "setup" and app.viewers[2].catalogue is None
    # a simulation is given to it as to any other
    assert _panel(app, store, COBE2)["ok"] and app.viewers[2].error is None


def test_the_first_panel_can_have_a_dataset(app, store):
    assert _panel(app, store, COBE2, panel=1)["ok"] and _map(app, TEMPERATURE, panel=1)["ok"]
    grid = app.viewers[1].catalogue.grid
    # closing it asks again what to show
    assert post(app, "/api/viewer/remove", {"viewer": 1})[0] == 200
    assert app.viewers[1].source is None and app.viewers[1].view == "setup" and not grid.catalogue._open
    assert post(app, "/api/viewer/remove", {"viewer": 1})[0] == 409


def test_back_keeps_the_dataset_and_its_files_are_let_go_of(app, store):
    _panel(app, store, COBE2)
    _panel(app, store, WOA23, panel=3)
    _map(app, TEMPERATURE)
    grids = [app.viewers[number].catalogue.grid for number in (2, 3)]
    assert grids[0].catalogue._open
    assert post(app, "/api/back")[0] == 200
    assert all(not grid.catalogue._open for grid in grids) and app.view == "viewer_menu"
    assert open_viewer(app) == (200, {"ok": True})
    kept = [app.viewers[number].state() for number in (1, 2, 3)]
    assert [(one["source"], one["dataset"], one["view"]) for one in kept] == [(None, None, "setup"), ("store", COBE2, "setup"), ("store", WOA23, "setup")]
    # a panel that is removed, and a store that something is removed from
    _panel(app, store, COBE2)
    grid = app.viewers[2].catalogue.grid
    _map(app, TEMPERATURE)
    assert post(app, "/api/viewer/remove", {"viewer": 2})[0] == 200 and not grid.catalogue._open
    _panel(app, store, WOA23, panel=3)
    _map(app, NITRATE, panel=3)
    grid = app.viewers[3].catalogue.grid
    app.store_remove([])
    assert not grid.catalogue._open and app.viewers[3].view == "setup"


def test_the_store_is_only_looked_at(app, store):
    before = files(store)
    _panel(app, store, WOA23)
    spot = _click(app, NITRATE, -3.5, 50.5)
    _plot(app, NITRATE, spot, "meanprofile")
    assert files(store) == before and store_viewer.VIEWS["gridded"] != app.view
